"""New downloads that could run something, checked as they land (2.0 security).

Every 30 seconds the Downloads folder (top level only) is listed. A new file whose kind can run
something when opened -- a program or script, a shortcut, a disk image, a zip, an Office file --
is checked by file_check once its size has stopped changing. A file that needs care is one
notification; one that's fine is just remembered (shown when asked). Files that were already
there when JARVIS started are left alone.

Nothing is opened, moved or deleted. Settings "download_check": {"on": true} by default;
"turn off download checks" switches it off.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import now_iso, truncate
from . import file_check

logger = logging.getLogger("jarvis.download_watch")

SETTING = "download_check"
POLL_SECONDS = 30
FIRST_LOOK_SECONDS = 45
KEEP = 20
PARTIAL = (".crdownload", ".partial", ".part", ".tmp", ".download", ".opdownload")


def downloads_folder() -> Path:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as key:
            return Path(winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
    except (OSError, ImportError):
        return Path.home() / "Downloads"


def _listing(folder: Path) -> Dict[str, Tuple[int, float]]:
    out: Dict[str, Tuple[int, float]] = {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if not entry.is_file() or entry.name.lower().endswith(PARTIAL) or entry.name.startswith("~$"):
                        continue
                    stat = entry.stat()
                    out[entry.name] = (stat.st_size, stat.st_mtime)
                except OSError:
                    continue
    except OSError:
        pass
    return out


class DownloadWatch:
    def __init__(self, settings_store, notifications=None, audit=None, folder: Optional[Path] = None):
        self.settings_store = settings_store
        self.notifications = notifications
        self.audit = audit
        self.folder = folder
        self.recent: List[Dict[str, Any]] = []
        self._seen: Dict[str, Tuple[int, float]] = {}
        self._waiting: Dict[str, Tuple[int, float]] = {}
        self._baseline = False
        self._task: Optional[asyncio.Task] = None

    async def is_on(self) -> bool:
        stored = await self.settings_store.get(SETTING, {}) if self.settings_store is not None else {}
        return (stored or {}).get("on", True) is not False

    async def switch(self, on: bool) -> bool:
        stored = dict(await self.settings_store.get(SETTING, {}) or {})
        stored["on"] = bool(on)
        await self.settings_store.set(SETTING, stored)
        if not on:
            self._baseline = False                 # when it's back on, what's there now is the new baseline
        return bool(on)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="download-watch")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_LOOK_SECONDS)
        while True:
            try:
                await self.poll()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("download watch pass failed")
            await asyncio.sleep(POLL_SECONDS)

    # ------------------------------------------------------------------
    async def poll(self) -> List[Dict[str, Any]]:
        """One look at the folder. Returns the checks made this time."""
        if not await self.is_on():
            return []
        folder = self.folder or downloads_folder()
        loop = asyncio.get_event_loop()
        now = await loop.run_in_executor(None, _listing, folder)
        if not self._baseline:
            self._seen, self._waiting, self._baseline = dict(now), {}, True
            return []
        checked: List[Dict[str, Any]] = []
        for name, state in now.items():
            if self._seen.get(name) == state:
                continue
            if self._waiting.get(name) != state:
                self._waiting[name] = state        # new or still growing: look again next time
                continue
            self._waiting.pop(name, None)
            self._seen[name] = state
            path = folder / name
            if not file_check.worth_checking(path):
                continue
            try:
                result = await loop.run_in_executor(None, file_check.check, path)
            except FileNotFoundError:
                continue
            except Exception:
                logger.exception("couldn't check %s", name)
                continue
            result["checked_at"] = now_iso()
            checked.append(result)
            await self._tell(result)
        for name in list(self._seen):
            if name not in now:
                self._seen.pop(name, None)
        for name in list(self._waiting):
            if name not in now:
                self._waiting.pop(name, None)
        return checked

    async def _tell(self, result: Dict[str, Any]) -> None:
        self.recent = ([result] + [r for r in self.recent if r.get("path") != result.get("path")])[:KEEP]
        if self.audit is not None:
            try:
                await self.audit.record("download.checked", subject=result["name"],
                                        detail={"verdict": result["verdict"], "kind": result["kind"]})
            except Exception:
                logger.debug("audit failed", exc_info=True)
        if result["verdict"] == "fine" or self.notifications is None:
            return
        try:
            await self.notifications.create(
                ("Don't open " if result["verdict"] == "danger" else "Careful with ") + result["name"],
                file_check.said(result), "high" if result["verdict"] == "danger" else "normal", source="security",
                action={"panel": "security"},
                say=f"Don't open {truncate(result['name'], 60)}. It looks dangerous." if result["verdict"] == "danger" else "")
        except Exception:
            logger.debug("notification failed", exc_info=True)

    def status(self) -> Dict[str, Any]:
        return {"folder": str(self.folder or downloads_folder()), "watching": self._baseline,
                "recent": [{k: r[k] for k in ("name", "verdict", "kind", "checked_at") if k in r} for r in self.recent]}
