""""Wake up, Orion" (2.4): awake, the monitor on, and ORION on this PC's screen, in the browser.

  * While ORION runs, its own wake word hears it (voice/hotword.py, voice/wake_phrase.py) and calls `show()`.
  * While ORION is closed, a small listener does (voice/wake_listener.py), and only when that's switched on. It
    starts ORION, which then opens in the browser.

Version 2.4.0 also made a program, JARVIS.exe. `tidy_240()` takes that off the PC again.
"""
from __future__ import annotations

import asyncio
import ctypes
import importlib.util
import json
import logging
import os
import re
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

logger = logging.getLogger("orion.wake_up")
ROOT = Path(__file__).resolve().parents[2]
IS_WINDOWS = os.name == "nt"
BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "librewolf", "zen")
SHORTCUT = "ORION wake-up.lnk"
OLD_SHORTCUT = "JARVIS wake-up.lnk"           # what it was called before the rename (3.0): same command
# ORION was started by the listener when the listener says so and did so this long ago, or less.
JUST_OPENED_S = 300.0
PAGE_OPENS_S = 20.0


# -- this PC (each replaced in tests and on test copies) ------------------------------------------------------------
def open_page(url: str) -> bool:
    return webbrowser.open(url)


def startup_folder() -> Optional[Path]:
    appdata = os.environ.get("APPDATA") if IS_WINDOWS else None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" if appdata else None


def make_shortcut(target: Path, arguments: str, destination: Path) -> bool:
    """With scripts/autostart.py, which makes the one ORION itself starts from."""
    spec = importlib.util.spec_from_file_location("orion_autostart_script", str(ROOT / "scripts" / "autostart.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.create_shortcut(target, arguments, destination)


def start_detached(command: List[str]) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(command, cwd=str(ROOT), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# The page puts "(2) " and "✓ " before its name while something new is waiting and the tab isn't on show.
_OURS = re.compile(r"(?:\(\d+\)\s+|✓\s+)*ORION\b(?!\.)")


def to_front() -> bool:
    """Bring ORION's browser window forward. False when it isn't the tab on show (then a page is opened instead)."""
    if not IS_WINDOWS:
        return False
    user32 = ctypes.windll.user32
    found: List[int] = []

    def look(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(hwnd, title, 300)
            if _OURS.match(title.value) and _program(hwnd) in BROWSERS:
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
class WakeUp:
    def __init__(self, settings, settings_store, presence, activity=None, audit=None,
                 speaker: Callable[[], Any] = lambda: None):
        self.settings = settings
        self.settings_store = settings_store
        self.presence = presence
        self.activity, self.audit = activity, audit
        self.speaker = speaker
        self.config_path = Path(settings.DATA_DIR) / "wake_listener.json"
        self._unsubscribe = None
        self._greeting: Optional[asyncio.Task] = None
        self._shown_at = -60.0

    # -- the listener for when ORION is closed ------------------------------------------------------
    async def switched_on(self) -> bool:
        return bool((await self.settings_store.get("launcher", {}) or {}).get("wake_launch"))

    def can_listen(self) -> Dict[str, Any]:
        """Can "wake up, Orion" work while ORION is closed, and if not, why."""
        if not IS_WINDOWS:
            return {"ok": False, "why": "This works on Windows only."}
        for name, what in (("openwakeword", "the wake word"), ("sounddevice", "the microphone"),
                           ("faster_whisper", "offline speech recognition")):
            if importlib.util.find_spec(name) is None:
                return {"ok": False, "why": f"The package for {what} isn't installed: start ORION with "
                                            "“start.bat --setup” once."}
        return {"ok": True, "why": ""}

    def _last_said(self) -> Dict[str, Any]:
        try:
            said = json.loads(self.config_path.with_suffix(".status.json").read_text(encoding="utf-8"))
            return said if isinstance(said, dict) else {}
        except (OSError, ValueError):
            return {}

    def listener_state(self) -> Dict[str, Any]:
        """What the listener last said about itself; nothing when it hasn't for a while (it isn't running)."""
        said = self._last_said()
        fresh = time.time() - float(said.get("at") or 0) < 90 and said.get("state") != "off"
        return {"running": fresh, "state": said.get("state", "") if fresh else "", "detail": said.get("detail", "")}

    async def status(self) -> Dict[str, Any]:
        voice = await self.settings_store.get("voice", {}) or {}
        return {"wake_launch": await self.switched_on(), "can": self.can_listen(), "listener": self.listener_state(),
                "clap_only": bool(voice.get("wake_clap_only"))}

    async def set_clap_only(self, on: bool) -> Dict[str, Any]:
        """3.0 (82): open ORION only when two claps came first ("clap clap, wake up, Orion")."""
        voice = await self.settings_store.get("voice", {}) or {}
        await self.settings_store.set("voice", {**voice, "wake_clap_only": bool(on)}, actor="user")
        await self.write_config()
        if self.audit is not None:
            await self.audit.record("launcher.wake_clap_only", "on" if on else "off")
        return await self.status()

    async def change(self, wake_launch: bool) -> Dict[str, Any]:
        if wake_launch:
            can = self.can_listen()
            if not can["ok"]:
                raise ValueError(can["why"])
        await self.settings_store.set("launcher", {"wake_launch": bool(wake_launch)}, actor="user")
        await self.write_config()
        await asyncio.get_running_loop().run_in_executor(None, self._shortcut, bool(wake_launch))
        if wake_launch:
            self._start_listener()
        if self.audit is not None:
            await self.audit.record("launcher.wake_launch", "on" if wake_launch else "off")
        return await self.status()

    async def write_config(self) -> None:
        """What the listener needs to know. It has no other way in: it never touches the database or the .env."""
        voice = await self.settings_store.get("voice", {}) or {}
        config = {
            "on": await self.switched_on(), "port": self.settings.PORT,
            "model": voice.get("wake_model") or "orion", "whisper": self.settings.WHISPER_MODEL,
            "device": voice.get("wake_device"), "device_proven": voice.get("wake_device_proven"),
            "hold_until": voice.get("wake_hold_until") or 0, "pause_calls": voice.get("auto_pause_calls", True),
            "clap_only": bool(voice.get("wake_clap_only")),          # 3.0 (82): only after two claps
        }
        fresh = self.config_path.with_suffix(".new")
        fresh.write_text(json.dumps(config, indent=1), encoding="utf-8")
        os.replace(fresh, self.config_path)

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
        old = folder / OLD_SHORTCUT
        if old.exists():                          # made while it was JARVIS: it starts the same listener
            try:
                if on and not link.exists():
                    old.rename(link)
                else:
                    old.unlink()
            except OSError:
                pass
        if on:
            command = self._command()
            make_shortcut(Path(command[0]), subprocess.list2cmdline(command[1:]), link)
        elif link.exists():
            link.unlink()

    async def start(self) -> None:
        """At start-up: the listener knows this ORION and is there for when it closes. If it was the one that
        started it just now, ORION is awake and says so."""
        said = self._last_said()
        if said.get("state") == "opening" and 0 <= time.time() - float(said.get("at") or 0) < JUST_OPENED_S:
            self._greeting = asyncio.create_task(self._opened_by_voice(), name="wake-up-greeting")
        self._unsubscribe = bus.subscribe("settings.changed", self._on_settings)
        await self.write_config()
        if await self.switched_on() and self.can_listen()["ok"]:
            self._start_listener()

    async def stop(self) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        if self._greeting is not None and not self._greeting.done():
            self._greeting.cancel()

    async def _on_settings(self, event) -> None:
        if (event.data or {}).get("key") in ("voice", "launcher"):
            await self.write_config()

    async def _opened_by_voice(self) -> None:
        """The browser is opened by what started ORION; this is the rest of `show()`, once that page is there."""
        self._shown_at = time.monotonic()
        await asyncio.get_running_loop().run_in_executor(None, control.display_on)
        said = ""
        if self.presence is not None and await self.presence.is_sleeping():
            said = (await self.presence.wake(reason="voice")).get("message", "")
        until = time.monotonic() + PAGE_OPENS_S
        while not hub.open_here() and time.monotonic() < until:
            await asyncio.sleep(0.25)
        await self._say_hello(said)

    async def _say_hello(self, said: str) -> None:
        if self.activity is not None:
            await self.activity.record("Opened by “wake up, Orion”.", source="wake_up")
        speaker = self.speaker()
        if speaker is not None:
            await speaker.say(said or greeting())

    # -- while it runs ---------------------------------------------------------------------------------
    async def show(self) -> Dict[str, Any]:
        if time.monotonic() - self._shown_at < 3.0:
            return {"shown": True, "again": True}
        self._shown_at = time.monotonic()
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, control.display_on)
        said = ""
        asleep = self.presence is not None and await self.presence.is_sleeping()
        if asleep:
            said = (await self.presence.wake(reason="voice")).get("message", "")
        here = hub.open_here() and await loop.run_in_executor(None, to_front)
        if not here:
            await loop.run_in_executor(None, open_page, f"http://127.0.0.1:{self.settings.PORT}")
        elif not asleep:
            bus.publish("screen.open", {"source": "voice"}, source="wake_up")      # the page opens up again
        await self._say_hello(said)
        return {"shown": True, "woke": asleep, "opened": not here}


# -- what 2.4.0 left behind -----------------------------------------------------------------------------------------
def tidy_240(root: Path = ROOT) -> List[str]:
    """JARVIS.exe: gone. Only the one 2.4.0 made itself, and once."""
    made, gone = root / "data" / "jarvis-exe.txt", []       # 2.4.0 wrote this when it made the program
    if not made.exists():
        return gone
    for path in (root / "JARVIS.exe", root / "JARVIS.old.exe", made):
        try:
            if path.exists():
                path.unlink()
                gone.append(path.name)
        except OSError:
            break                                         # in use: the next start tries again
    if gone:
        logger.info("took away what 2.4.0 had made: %s", ", ".join(gone))
    return gone
