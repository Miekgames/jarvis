"""3.0 (88, the owner's list): the Downloads cleaner -- the Downloads folder sorted by type, once a week.

Top-level files only go into folders by kind inside Downloads itself (Images, Video, Audio, Documents,
Spreadsheets, Archives, Installers, 3D models). Nothing is deleted, nothing leaves Downloads, and a file JARVIS doesn't have
a kind for stays where it is. Skipped: anything changed in the last day (it may still be in use), downloads
that haven't finished (.crdownload, .part, ...), hidden files and Office's "~$" lock files.

Every move is written down first, so "undo the Downloads clean-up" puts the last run's files back where they
were (unless something else is there now). Off until the owner turns it on ("tidy my Downloads every week");
"tidy my Downloads now" asks first.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.downloads_tidy")

SETTING = "downloads_tidy"
DEFAULT = {"on": False, "day": 6, "at": "10:00"}           # Sundays at 10 AM
FRESH_S = 24 * 3600
PARTIAL = (".crdownload", ".partial", ".part", ".tmp", ".download", ".opdownload")
# The same folder names as the one-off tidy (fileops.organise_plan), so the two never make different folders.
KINDS: Dict[str, Tuple[str, ...]] = {
    "Images": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".svg", ".tif", ".tiff", ".avif"),
    "Video": (".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv", ".m4v"),
    "Audio": (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".wma"),
    "Documents": (".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".epub", ".ppt", ".pptx", ".pages", ".key"),
    "Spreadsheets": (".xls", ".xlsx", ".csv", ".ods", ".numbers"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"),
    "Installers": (".exe", ".msi", ".msix", ".appx", ".appxbundle", ".msixbundle", ".dmg", ".pkg", ".deb", ".appimage"),
    "3D models": (".stl", ".3mf", ".obj", ".gcode", ".step", ".stp", ".blend", ".fbx"),
}
_KIND_OF = {ext: kind for kind, exts in KINDS.items() for ext in exts}
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def kind_of(name: str) -> Optional[str]:
    return _KIND_OF.get(os.path.splitext(name)[1].lower())


def _free(target: Path) -> Path:
    """target, or "name (2).ext" ... when something by that name is already there."""
    if not target.exists():
        return target
    for n in range(2, 1000):
        other = target.with_name(f"{target.stem} ({n}){target.suffix}")
        if not other.exists():
            return other
    raise OSError(f"too many files called {target.name}")


class DownloadsTidy:
    def __init__(self, settings_store: Any, notifications: Any = None, audit: Any = None,
                 folder: Optional[Path] = None, keep: Optional[Path] = None,
                 clock: Callable[[], datetime] = datetime.now, now_s: Callable[[], float] = time.time) -> None:
        self.store = settings_store
        self.notifications = notifications
        self.audit = audit
        self._folder = folder
        self.keep = keep                                   # where the last run's moves are written (for undo)
        self.clock = clock
        self.now_s = now_s
        self._fired = ""
        self._task: Optional[asyncio.Task] = None

    def folder(self) -> Path:
        if self._folder is not None:
            return self._folder
        from .download_watch import downloads_folder

        return downloads_folder()

    async def config(self) -> Dict[str, Any]:
        kept = await self.store.get(SETTING, None) if self.store is not None else None
        return {**DEFAULT, **(kept if isinstance(kept, dict) else {})}

    async def set(self, **changes: Any) -> Dict[str, Any]:
        config = {**await self.config(), **changes}
        await self.store.set(SETTING, config, actor="owner")
        return config

    # -- what would move -------------------------------------------------------------------------------------
    def plan(self) -> List[Tuple[Path, str]]:
        folder, now = self.folder(), self.now_s()
        moves: List[Tuple[Path, str]] = []
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return moves
        for entry in entries:
            name = entry.name
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                if name.startswith((".", "~$")) or name.lower().endswith(PARTIAL) or name.lower() == "desktop.ini":
                    continue
                if now - entry.stat().st_mtime < FRESH_S:
                    continue
            except OSError:
                continue
            kind = kind_of(name)
            if kind is not None:
                moves.append((Path(entry.path), kind))
        return sorted(moves, key=lambda m: m[0].name.lower())

    @staticmethod
    def counted(moves: List[Tuple[Path, str]]) -> str:
        counts: Dict[str, int] = {}
        for _, kind in moves:
            counts[kind] = counts.get(kind, 0) + 1
        return ", ".join(f"{n} to {kind}" for kind, n in sorted(counts.items(), key=lambda kv: -kv[1]))

    # -- doing it --------------------------------------------------------------------------------------------
    async def tidy(self, why: str = "asked") -> Dict[str, Any]:
        moves = self.plan()
        done: List[List[str]] = []
        failed = 0
        for path, kind in moves:
            try:
                target = _free(path.parent / kind / path.name)
                target.parent.mkdir(exist_ok=True)
                os.replace(path, target)                  # the same folder tree: a rename, never a copy
                done.append([str(path), str(target)])
            except OSError:
                failed += 1
        if self.keep is not None and done:
            part = self.keep.with_suffix(".part")
            part.write_text(json.dumps({"at": self.clock().isoformat(timespec="seconds"), "moves": done}),
                            encoding="utf-8")
            os.replace(part, self.keep)
        await self.set(last={"at": self.clock().isoformat(timespec="seconds"), "moved": len(done), "why": why})
        if self.audit is not None:
            try:
                await self.audit.record("downloads.tidied", f"{len(done)} files sorted ({why})")
            except Exception:
                pass
        return {"moved": len(done), "failed": failed, "summary": self.counted([(Path(b), Path(b).parent.name)
                                                                              for _, b in done])}

    async def undo(self) -> Dict[str, Any]:
        if self.keep is None or not self.keep.exists():
            return {"back": 0, "left": 0, "none": True}
        try:
            moves = json.loads(self.keep.read_text(encoding="utf-8")).get("moves") or []
        except (OSError, ValueError):
            return {"back": 0, "left": 0, "none": True}
        back = left = 0
        for before, after in moves:
            src, dst = Path(after), Path(before)
            if src.exists() and not dst.exists():
                try:
                    os.replace(src, dst)
                    back += 1
                    continue
                except OSError:
                    pass
            left += 1
        for kind in KINDS:                                # folders this left empty go too
            try:
                (self.folder() / kind).rmdir()
            except OSError:
                pass
        try:
            self.keep.unlink()
        except OSError:
            pass
        return {"back": back, "left": left, "none": False}

    # -- once a week -----------------------------------------------------------------------------------------
    async def tick(self) -> bool:
        config = await self.config()
        if not config.get("on"):
            return False
        now = self.clock()
        hour, minute = (int(x) for x in str(config.get("at") or "10:00").split(":")[:2])
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        key = due.date().isoformat()
        if now.weekday() != int(config.get("day", 6)) or not (due <= now < due + timedelta(minutes=30)):
            return False
        if key == self._fired or str((config.get("last") or {}).get("at", "")).startswith(key):
            self._fired = key
            return False
        self._fired = key
        done = await self.tidy(why="weekly")
        if done["moved"] and self.notifications is not None:
            try:
                await self.notifications.create(
                    "Downloads tidied", f"{done['moved']} files sorted by type ({done['summary']}). "
                    "Say “undo the Downloads clean-up” to put them back.", source="downloads_tidy")
            except Exception:
                logger.debug("couldn't notify", exc_info=True)
        return True

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("the weekly Downloads tidy failed")
            await asyncio.sleep(60)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(), name="downloads-tidy")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None


def when_said(config: Dict[str, Any]) -> str:
    hour, minute = (int(x) for x in str(config.get("at") or "10:00").split(":")[:2])
    clock = f"{(hour % 12) or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"
    return f"{DAYS[int(config.get('day', 6)) % 7]}s at {clock}"


__all__ = ["DownloadsTidy", "KINDS", "kind_of", "when_said", "SETTING"]
