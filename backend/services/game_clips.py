"""Clip that (3.0, the owner's list 73): "Jarvis, clip that" saves the last 30 seconds of the game.

JARVIS doesn't record the screen itself. Windows already can: the Xbox Game Bar's "Record what happened" keeps the
last moments of a game in memory, and Win+Alt+G ("Record that") saves them. NVIDIA's app does the same with Instant
Replay and Alt+F10. So "clip that" presses the shortcut of whichever is on, then watches the folder that one saves
to and says where the clip went -- or, if no clip appears, says so plainly instead of claiming it worked.

How much is kept is Windows' (or NVIDIA's) setting: 30 seconds unless the owner changed it, and JARVIS says the
length Windows has set. Nothing here turns recording on: that's the owner's choice in Settings > Gaming > Captures.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("jarvis.game_clips")

GAMEDVR_KEY = r"Software\Microsoft\Windows\CurrentVersion\GameDVR"
SHELL_FOLDERS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
CAPTURES_ID = "{EDC0FE71-98D8-4F4A-B920-C8DC133CB165}"
VIDEOS_ID = "My Video"
WAIT_S = 15.0
NVIDIA_PROCESSES = {"nvidia overlay", "nvidia share"}
VIDEO_TYPES = {".mp4", ".mkv", ".mov"}

TURN_ON = ("Windows isn't keeping the last moments of games yet. Turn on Settings > Gaming > Captures > “Record "
           "what happened” (or NVIDIA's Instant Replay with Alt+Z), then say “clip that” again.")


def _registry(key: str, name: str) -> Any:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except Exception:
        return None


def _processes() -> List[str]:
    try:
        import psutil

        return [p.info.get("name") or "" for p in psutil.process_iter(["name"])]
    except Exception:
        return []


def _press(keys: List[str]) -> None:
    from ..systemmon.uia import send_keys

    send_keys(keys)


class GameClips:
    def __init__(self, registry_read: Callable[[str, str], Any] = _registry,
                 processes: Callable[[], List[str]] = _processes, press: Callable[[List[str]], None] = _press,
                 clock: Callable[[], float] = time.time, sleep=asyncio.sleep, wait_s: float = WAIT_S):
        self.read = registry_read
        self.processes = processes
        self.press = press
        self.clock = clock
        self.sleep = sleep
        self.wait_s = wait_s
        self.last: Optional[Dict[str, Any]] = None

    # -- what's on --------------------------------------------------------
    def windows_recording(self) -> Dict[str, Any]:
        on = self.read(GAMEDVR_KEY, "HistoricalCaptureEnabled") == 1 and self.read(GAMEDVR_KEY, "AppCaptureEnabled") != 0
        length = self.read(GAMEDVR_KEY, "HistoricalBufferLength")
        unit = self.read(GAMEDVR_KEY, "HistoricalBufferLengthUnit")
        seconds = int(length) * (60 if unit == 2 else 1) if isinstance(length, int) and length > 0 else 30
        return {"on": bool(on), "seconds": seconds}

    def nvidia_running(self) -> bool:
        names = {os.path.splitext(n)[0].lower() for n in self.processes()}
        return bool(names & NVIDIA_PROCESSES)

    def folder(self, how: str) -> Path:
        name = CAPTURES_ID if how == "xbox" else VIDEOS_ID
        stored = self.read(SHELL_FOLDERS, name)
        if isinstance(stored, str) and stored.strip():
            return Path(os.path.expandvars(stored))
        home = Path(os.path.expanduser("~")) / "Videos"
        return home / "Captures" if how == "xbox" else home

    def _videos(self, folder: Path, since: float) -> List[Path]:
        found: List[Path] = []
        if not folder.is_dir():
            return found
        levels = [folder] + [p for p in folder.iterdir() if p.is_dir()][:40]       # NVIDIA: one folder per game
        for place in levels:
            try:
                for item in place.iterdir():
                    if item.is_file() and item.suffix.lower() in VIDEO_TYPES and item.stat().st_mtime >= since:
                        found.append(item)
            except OSError:
                continue
        return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)

    # -- clip ----------------------------------------------------------------
    async def clip(self) -> Dict[str, Any]:
        """{"ok", "file", "folder", "seconds", "how", "message"}."""
        windows = self.windows_recording()
        if windows["on"]:
            how, keys, seconds = "xbox", ["win", "alt", "g"], windows["seconds"]
        elif self.nvidia_running():
            how, keys, seconds = "nvidia", ["alt", "f10"], 0
        else:
            return {"ok": False, "how": "", "message": TURN_ON}
        folder = self.folder(how)
        started = self.clock() - 1.0
        self.press(keys)
        waited = 0.0
        found: List[Path] = []
        while waited < self.wait_s:
            await self.sleep(1.0)
            waited += 1.0
            found = self._videos(folder, started)
            if found:
                size = found[0].stat().st_size
                await self.sleep(1.0)                             # still being written? wait for it to settle
                if found[0].exists() and found[0].stat().st_size == size:
                    break
        if not found:
            which = "Win+Alt+G (Game Bar's “Record that”)" if how == "xbox" else "Alt+F10 (NVIDIA Instant Replay)"
            return {"ok": False, "how": how, "folder": str(folder),
                    "message": f"I pressed {which}, but no clip showed up in {folder}. Game Bar only records a game "
                               "or app window that's in front; if Instant Replay is off, NVIDIA saves nothing."}
        clip = found[0]
        length = f"the last {seconds} seconds" if seconds else "the last moments"
        self.last = {"file": str(clip), "folder": str(clip.parent), "at": self.clock()}
        return {"ok": True, "how": how, "file": str(clip), "name": clip.name, "folder": str(clip.parent),
                "seconds": seconds, "message": f"Clipped {length}: {clip.name}, in {clip.parent}."}


__all__ = ["GameClips", "TURN_ON"]
