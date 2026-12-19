"""Opening, showing and closing JARVIS on the PC it runs on (2.4).

  * JARVIS.exe (scripts/launcher/JARVIS.cs, made on this PC by scripts/build_exe.py) starts JARVIS when it isn't
    running and then asks it, from this PC only, to show itself.
  * "Wake up, Jarvis": while JARVIS runs, its own wake word hears it (voice/hotword.py); while it's closed, a small
    listener does (voice/wake_listener.py), and only when that's switched on. Both end up in `show()`.
  * "Close JARVIS" stops JARVIS and the program that would start it again.
"""
from __future__ import annotations

import asyncio
import ctypes
import importlib.util
import json
import logging
import os
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..core.events import bus
from ..core.ws import hub
from ..systemmon import control

logger = logging.getLogger("jarvis.launcher")
ROOT = Path(__file__).resolve().parents[2]
IS_WINDOWS = os.name == "nt"
SHORTCUT = "JARVIS wake-up.lnk"
BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "librewolf", "zen")
# A page left open from before JARVIS was started joins again within a few seconds: no second one for it.
JOIN_AGAIN_S = 5.0
STARTED = time.monotonic()


# -- this PC (each replaced in tests and on test copies) ------------------------------------------------------------
def _autostart():
    """scripts/autostart.py: the Startup folder, the shortcut maker and the windowless Python."""
    spec = importlib.util.spec_from_file_location("jarvis_autostart_script", str(ROOT / "scripts" / "autostart.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def startup_folder() -> Optional[Path]:
    return _autostart().startup_dir()


def make_shortcut(target: Path, arguments: str, destination: Path) -> bool:
    return _autostart().create_shortcut(target, arguments, destination)


def start_detached(command: List[str]) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(command, cwd=str(ROOT), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def app_browser() -> Optional[str]:
    """Edge or Chrome, for a window of JARVIS's own (no tabs, no address bar)."""
    if not IS_WINDOWS:
        return None
    import winreg

    for name in ("msedge.exe", "chrome.exe"):
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}") as key:
                    path = winreg.QueryValue(key, None).strip('"')
                    if path and Path(path).exists():
                        return path
            except OSError:
                continue
    return None


def open_page(url: str, window: str = "browser") -> bool:
    """JARVIS on screen: the owner's own browser, or (if they chose it) a window of its own."""
    if window == "app":
        browser = app_browser()
        if browser:
            start_detached([browser, f"--app={url}"])
            return True
    return webbrowser.open(url)


def to_front() -> bool:
    """Bring JARVIS's browser window forward. False when it isn't the tab on show (then a page is opened instead)."""
    if not IS_WINDOWS:
        return False
    user32 = ctypes.windll.user32
    found: List[int] = []

    def look(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(hwnd, title, 300)
            if title.value.split(" ")[0].strip() == "JARVIS" and _program(hwnd) in BROWSERS:
                found.append(hwnd)
        return True

    kind = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows(kind(look), 0)
    if not found:
        return False
    if user32.IsIconic(found[0]):
        user32.ShowWindow(found[0], 9)                    # SW_RESTORE
    user32.SwitchToThisWindow(found[0], True)
    return True


def _program(hwnd) -> str:
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        import psutil

        return psutil.Process(pid.value).name().rsplit(".", 1)[0].lower()
    except Exception:
        return ""


def greeting(now: Optional[datetime] = None) -> str:
    hour = (now or datetime.now()).hour
    part = "morning" if 4 <= hour < 12 else "afternoon" if 12 <= hour < 18 else "evening"
    return f"Good {part}. I'm up."


# -------------------------------------------------------------------------------------------------------------------
class Launcher:
    def __init__(self, settings, settings_store, presence, activity=None, audit=None,
                 speaker: Callable[[], Any] = lambda: None):
        self.settings = settings
        self.settings_store = settings_store
        self.presence = presence
        self.activity, self.audit = activity, audit
        self.speaker = speaker
        self.config_path = Path(settings.DATA_DIR) / "wake_listener.json"
        self._unsubscribe = None
        self._shown_at = -60.0

    # -- settings -----------------------------------------------------------------------------------
    async def prefs(self) -> Dict[str, Any]:
        return {"wake_launch": False, "window": "browser", **(await self.settings_store.get("launcher", {}) or {})}

    def can_listen(self) -> Dict[str, Any]:
        """Can "wake up, Jarvis" work while JARVIS is closed, and if not, why."""
        if not IS_WINDOWS:
            return {"ok": False, "why": "This works on Windows only."}
        for name, what in (("openwakeword", "the wake word"), ("sounddevice", "the microphone"),
                           ("faster_whisper", "offline speech recognition")):
            if importlib.util.find_spec(name) is None:
                return {"ok": False, "why": f"The package for {what} isn't installed: start JARVIS with "
                                            "“start.bat --setup” once."}
        return {"ok": True, "why": ""}

    def listener_state(self) -> Dict[str, Any]:
        """What the listener last said about itself; nothing when it hasn't for a while (it isn't running)."""
        try:
            said = json.loads(self.config_path.with_suffix(".status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"running": False, "state": "", "detail": ""}
        fresh = time.time() - float(said.get("at") or 0) < 90 and said.get("state") != "off"
        return {"running": fresh, "state": said.get("state", "") if fresh else "", "detail": said.get("detail", "")}

    async def status(self) -> Dict[str, Any]:
        prefs = await self.prefs()
        return {**prefs, "exe": str(ROOT / "JARVIS.exe") if (ROOT / "JARVIS.exe").exists() else "",
                "can": self.can_listen(), "listener": self.listener_state(), "own_window": app_browser() is not None}

    async def change(self, wake_launch: Optional[bool] = None, window: Optional[str] = None) -> Dict[str, Any]:
        prefs = await self.prefs()
        if window is not None:
            if window not in ("browser", "app"):
                raise ValueError("JARVIS opens in the browser or in a window of its own.")
            if window == "app" and app_browser() is None:
                raise ValueError("A window of its own needs Edge or Chrome on this PC.")
            prefs["window"] = window
        if wake_launch is not None:
            if wake_launch:
                can = self.can_listen()
                if not can["ok"]:
                    raise ValueError(can["why"])
            prefs["wake_launch"] = bool(wake_launch)
        await self.settings_store.set("launcher", prefs, actor="user")
        if wake_launch is not None:
            await self._apply(prefs["wake_launch"])
            if self.audit is not None:
                await self.audit.record("launcher.wake_launch", "on" if wake_launch else "off")
        return await self.status()

    # -- the listener for when JARVIS is closed -------------------------------------------------------
    async def write_config(self) -> None:
        """What the listener needs to know. It has no other way in: it never touches the database or the .env."""
        prefs, voice = await self.prefs(), await self.settings_store.get("voice", {}) or {}
        config = {
            "on": bool(prefs["wake_launch"]), "port": self.settings.PORT, "exe": str(ROOT / "JARVIS.exe"),
            "model": voice.get("wake_model") or "hey_jarvis", "whisper": self.settings.WHISPER_MODEL,
            "device": voice.get("wake_device"), "device_proven": voice.get("wake_device_proven"),
            "hold_until": voice.get("wake_hold_until") or 0, "pause_calls": voice.get("auto_pause_calls", True),
        }
        fresh = self.config_path.with_suffix(".new")
        fresh.write_text(json.dumps(config, indent=1), encoding="utf-8")
        os.replace(fresh, self.config_path)

    async def _apply(self, on: bool) -> None:
        await self.write_config()
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._shortcut, on)
        if on:
            self._start_listener()

    def _command(self) -> List[str]:
        windowless = Path(sys.executable).with_name("pythonw.exe")
        return [str(windowless if windowless.exists() else sys.executable), "-m", "backend.voice.wake_listener",
                "--config", str(self.config_path)]

    def _start_listener(self) -> None:
        """One that's already there keeps going, and this one leaves again."""
        start_detached(self._command())

    def _shortcut(self, on: bool) -> None:
        folder = startup_folder()
        if folder is None:
            return
        link = folder / SHORTCUT
        if on:
            command = self._command()
            make_shortcut(Path(command[0]), subprocess.list2cmdline(command[1:]), link)
        elif link.exists():
            link.unlink()

    async def start(self) -> None:
        """At start-up: the listener knows this JARVIS, and is there for when it closes."""
        self._unsubscribe = bus.subscribe("settings.changed", self._on_settings)
        await self.write_config()
        if (await self.prefs())["wake_launch"] and self.can_listen()["ok"]:
            self._start_listener()

    async def stop(self) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None

    async def _on_settings(self, event) -> None:
        if (event.data or {}).get("key") in ("voice", "launcher"):
            await self.write_config()

    # -- showing JARVIS ----------------------------------------------------------------------------------
    async def show(self, source: str = "exe") -> Dict[str, Any]:
        """Awake, the monitor on, and JARVIS on screen on this PC -- for JARVIS.exe and "wake up, Jarvis"."""
        if time.monotonic() - self._shown_at < 3.0:
            return {"shown": True, "again": True}
        self._shown_at = time.monotonic()
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, control.display_on)
        said = ""
        asleep = self.presence is not None and await self.presence.is_sleeping()
        if asleep:
            said = (await self.presence.wake(reason=source)).get("message", "")

        until = time.monotonic() + JOIN_AGAIN_S
        while not hub.open_here() and time.monotonic() - STARTED < 45.0 and time.monotonic() < until:
            await asyncio.sleep(0.25)
        here = hub.open_here() and await loop.run_in_executor(None, to_front)
        if here:
            if not asleep:
                bus.publish("screen.open", {"source": source}, source="launcher")      # the page opens up again
        else:
            url = f"http://127.0.0.1:{self.settings.PORT}"
            await loop.run_in_executor(None, open_page, url, (await self.prefs())["window"])
        if self.activity is not None:
            await self.activity.record("Opened by “wake up, Jarvis”." if source == "voice" else "Opened with JARVIS.exe.",
                                       source="launcher")
        speaker = self.speaker()
        if source == "voice" and speaker is not None:
            await speaker.say(said or greeting())
        return {"shown": True, "woke": asleep, "opened": not here}

    # -- closing it ----------------------------------------------------------------------------------------
    async def close(self) -> str:
        """Stop JARVIS for real: the supervisor (scripts/autostart.py) sees this note and doesn't start it again."""
        from ..systemmon.restore import shut_down_soon

        note = os.environ.get("JARVIS_CLOSE_NOTE")
        if note:
            Path(note).write_text(str(os.getpid()), encoding="utf-8")
        prefs = await self.prefs()
        if self.audit is not None:
            await self.audit.record("launcher.close", "closed by the owner")
        bus.publish("screen.closing", {}, source="launcher")
        shut_down_soon(4.0)
        how = "Double-click JARVIS.exe" if (ROOT / "JARVIS.exe").exists() else "Double-click start.bat"
        if prefs["wake_launch"] and self.can_listen()["ok"]:
            self._start_listener()
            how = "Say “wake up, Jarvis”, or double-click JARVIS.exe,"
        return f"Closing. {how} to open me again."
