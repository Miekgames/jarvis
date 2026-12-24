"""Nightly folder backups (3.0, the owner's list 77): backs up the folders the owner picks (like the JARVIS project)
every night, and says if one failed.

  * Each folder becomes a zip in the backup folder the owner chose: <backup folder>/<name>/<name>-YYYY-MM-DD.zip.
  * The last 7 are kept for each (the owner can change it); older ones are deleted, never anything else.
  * Things that are rebuilt rather than written aren't copied: node_modules, __pycache__, .venv/venv, dist,
    build caches. .git stays (a project's history matters). Key files (.env, .env.*) are left out: a backup
    disk or a synced folder is no place for secrets.
  * At 1:30 AM by default -- after the nightly restart at midnight -- or "back up my folders now".
  * A failure (a folder gone, the disk full, a file locked) is a notification and is said in the morning; the
    folders that worked are still kept.
  * The backup folder must not be inside a folder being backed up (that would copy backups into backups).

Nothing leaves the PC: the backup folder is wherever the owner points it (another drive, a USB disk, a folder
their own cloud app syncs).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("jarvis.folder_backups")

SETTING = "folder_backups"
# Folders by name ("back up my JARVIS folder every night"): JARVIS's own, and the usual ones in the owner's home.
NAMED = {"jarvis": "", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures",
         "photos": "Pictures", "music": "Music", "videos": "Videos", "downloads": "Downloads"}


def named_folder(words: str) -> Optional[Path]:
    """"my JARVIS folder" -> this JARVIS's folder; "documents folder" -> ~/Documents; anything else None."""
    key = re.sub(r"^(?:my|the)\s+|\s+folder$", "", " ".join((words or "").lower().split()))
    key = re.sub(r"\s+folder$", "", key)
    if key not in NAMED:
        return None
    return Path(__file__).resolve().parents[2] if key == "jarvis" else Path.home() / NAMED[key]
DEFAULT_TIME = "01:30"
DEFAULT_KEEP = 7
SKIP_DIRS = {"node_modules", "__pycache__", ".venv", "venv", "env", ".mypy_cache", ".pytest_cache", ".ruff_cache",
             ".cache", "dist", ".next", ".parcel-cache", ".turbo", ".gradle", "target", ".tox"}
SKIP_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}


class BackupError(Exception):
    """Words for the owner."""


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _label(folder: Path) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", folder.name or "drive").strip("-") or "folder"


class FolderBackups:
    def __init__(self, settings_store: Any, notifications: Any = None,
                 clock: Callable[[], datetime] = None):
        self.store = settings_store
        self.notifications = notifications
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.running = False
        self.progress: Dict[str, Any] = {}
        self._fired = ""
        self._task: Optional[asyncio.Task] = None

    async def config(self) -> Dict[str, Any]:
        stored = await self.store.get(SETTING, None) or {}
        return {"folders": list(stored.get("folders") or []), "to": stored.get("to") or "",
                "time": stored.get("time") or DEFAULT_TIME, "keep": int(stored.get("keep") or DEFAULT_KEEP),
                "on": bool(stored.get("on", True)), "last": stored.get("last") or {}}

    async def _save(self, config: Dict[str, Any]) -> None:
        await self.store.set(SETTING, config, actor="owner")

    async def set_destination(self, path: str) -> Dict[str, Any]:
        to = Path(os.path.expandvars(os.path.expanduser((path or "").strip().strip('"'))))
        if not str(to).strip() or not to.is_absolute():
            raise BackupError("Give the backup folder as a full path, like D:\\Backups.")
        config = await self.config()
        for folder in config["folders"]:
            if _inside(to, Path(folder)):
                raise BackupError(f"The backup folder can't be inside {folder}, which is being backed up.")
        to.mkdir(parents=True, exist_ok=True)
        config["to"] = str(to)
        await self._save(config)
        return config

    async def add(self, path: str) -> Dict[str, Any]:
        folder = named_folder(path) or Path(os.path.expandvars(os.path.expanduser((path or "").strip().strip('"'))))
        if not folder.is_absolute() or not folder.is_dir():
            raise BackupError(f"There's no folder at {path}.")
        config = await self.config()
        if config["to"] and _inside(Path(config["to"]), folder):
            raise BackupError("That folder holds the backup folder; pick a backup folder somewhere else first.")
        if str(folder) not in config["folders"]:
            config["folders"].append(str(folder))
        await self._save(config)
        return {**config, "added": str(folder)}

    async def remove(self, path: str) -> Dict[str, Any]:
        config = await self.config()
        wanted = os.path.normcase(os.path.normpath(path.strip().strip('"')))
        config["folders"] = [f for f in config["folders"] if os.path.normcase(os.path.normpath(f)) != wanted
                             and Path(f).name.lower() != path.strip().lower()]
        await self._save(config)
        return config

    async def set_options(self, time_hhmm: Optional[str] = None, keep: Optional[int] = None,
                          on: Optional[bool] = None) -> Dict[str, Any]:
        config = await self.config()
        if time_hhmm:
            if not re.fullmatch(r"\d{2}:\d{2}", time_hhmm):
                raise BackupError("Give the time as HH:MM.")
            config["time"] = time_hhmm
        if keep is not None:
            config["keep"] = max(1, min(60, int(keep)))
        if on is not None:
            config["on"] = bool(on)
        await self._save(config)
        return config

    # -- doing it -----------------------------------------------------------------
    def _zip(self, folder: Path, target: Path) -> Dict[str, Any]:
        partial = target.with_suffix(".zip.partial")
        files = 0
        size = 0
        skipped: List[str] = []
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for root, dirs, names in os.walk(folder):
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
                for name in names:
                    if name.lower() in SKIP_FILES or name.lower() == ".env" or name.lower().startswith(".env."):
                        continue
                    path = Path(root) / name
                    try:
                        archive.write(path, path.relative_to(folder))
                        files += 1
                        size += path.stat().st_size
                    except (PermissionError, OSError):
                        skipped.append(str(path.relative_to(folder)))     # locked or gone mid-way
        os.replace(partial, target)
        return {"files": files, "bytes": size, "skipped": skipped[:20], "skipped_count": len(skipped)}

    def _trim(self, place: Path, label: str, keep: int) -> int:
        old = sorted(place.glob(f"{label}-????-??-??.zip"), reverse=True)[keep:]
        for path in old:
            try:
                path.unlink()
            except OSError:
                pass
        return len(old)

    async def run_now(self, why: str = "asked") -> Dict[str, Any]:
        if self.running:
            raise BackupError("A backup is already running.")
        config = await self.config()
        if not config["folders"]:
            raise BackupError("No folders are picked to back up yet. Say “back up my JARVIS folder” or add one in "
                              "System → Upkeep.")
        if not config["to"]:
            raise BackupError("Where should the backups go? Say “put my backups in D:\\Backups” (another drive is safest).")
        to = Path(config["to"])
        stamp = self.clock().strftime("%Y-%m-%d")
        results: List[Dict[str, Any]] = []
        self.running = True
        try:
            for index, name in enumerate(config["folders"]):
                folder = Path(name)
                label = _label(folder)
                self.progress = {"folder": name, "index": index + 1, "of": len(config["folders"])}
                entry: Dict[str, Any] = {"folder": name}
                try:
                    if not folder.is_dir():
                        raise BackupError("the folder isn't there any more")
                    place = to / label
                    place.mkdir(parents=True, exist_ok=True)
                    done = await asyncio.to_thread(self._zip, folder, place / f"{label}-{stamp}.zip")
                    entry.update({"ok": True, "zip": str(place / f"{label}-{stamp}.zip"), **done,
                                  "removed_old": self._trim(place, label, config["keep"])})
                except BackupError as exc:
                    entry.update({"ok": False, "error": str(exc)})
                except OSError as exc:
                    entry.update({"ok": False, "error": "the disk is full" if getattr(exc, "errno", 0) == 28
                                  else f"{type(exc).__name__}: {exc.strerror or exc}"})
                results.append(entry)
        finally:
            self.running = False
            self.progress = {}
        failed = [r for r in results if not r.get("ok")]
        config["last"] = {"at": self.clock().isoformat(timespec="seconds"), "why": why,
                          "ok": not failed, "results": results}
        await self._save(config)
        if failed and self.notifications is not None:
            names = ", ".join(f"{Path(r['folder']).name} ({r['error']})" for r in failed)
            try:
                await self.notifications.create("A backup failed", f"Not backed up last night: {names}.",
                                                priority="high", source="backups", action={"panel": "settings"})
            except Exception:
                logger.debug("couldn't notify", exc_info=True)
        return config["last"]

    @staticmethod
    def say(last: Dict[str, Any]) -> str:
        results = last.get("results") or []
        good = [r for r in results if r.get("ok")]
        bad = [r for r in results if not r.get("ok")]
        parts = []
        if good:
            files = sum(r.get("files", 0) for r in good)
            parts.append(f"Backed up {len(good)} folder{'s' if len(good) != 1 else ''} ({files:,} files)")
            locked = sum(r.get("skipped_count", 0) for r in good)
            if locked:
                parts.append(f"{locked} file{'s were' if locked != 1 else ' was'} in use and skipped")
        if bad:
            parts.append("failed: " + ", ".join(f"{Path(r['folder']).name} ({r['error']})" for r in bad))
        return ("; ".join(parts) + ".") if parts else "Nothing was backed up."

    # -- every night --------------------------------------------------------------
    async def tick(self) -> bool:
        config = await self.config()
        if not config["on"] or not config["folders"] or not config["to"] or self.running:
            return False
        now = self.clock()
        hour, minute = (int(x) for x in config["time"].split(":"))
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        key = due.date().isoformat()
        if not (due <= now < due + timedelta(minutes=30)) or key == self._fired:
            return False
        if (config.get("last") or {}).get("at", "").startswith(key) and (config["last"].get("why") == "nightly"):
            self._fired = key
            return False
        self._fired = key
        try:
            await self.run_now(why="nightly")
        except BackupError as exc:
            logger.info("nightly backup skipped: %s", exc)
        return True

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("the nightly backup check failed")
            await asyncio.sleep(60)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(), name="folder-backups")


__all__ = ["FolderBackups", "BackupError", "SKIP_DIRS"]
