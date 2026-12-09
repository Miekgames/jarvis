"""The stop hotkey: Ctrl+Alt+End, registered with Windows itself while JARVIS is in control.

Windows delivers it whatever app is in front -- a frozen JARVIS window, a game,
anything -- so stopping never depends on JARVIS's own screen. It's registered
only while JARVIS is in control, so the key is never taken from other apps
the rest of the time.
"""
from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes
from typing import Callable, Optional

logger = logging.getLogger("jarvis.remote.hotkey")

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x0001, 0x0002, 0x4000
VK_END = 0x23
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
LABEL = "Ctrl+Alt+End"


class StopHotkey:
    def __init__(self, on_press: Callable[[], None]):
        self.on_press = on_press
        self._thread: Optional[threading.Thread] = None
        self._thread_id = 0
        self.registered = False
        self._ready = threading.Event()

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return self.registered
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-stop-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(2)
        return self.registered

    def _run(self) -> None:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        self.registered = bool(user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_END))
        if not self.registered:
            logger.warning("couldn't register %s (another app may have it)", LABEL)
        self._ready.set()
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY:
                    try:
                        self.on_press()
                    except Exception:
                        logger.exception("the stop hotkey's handler failed")
        finally:
            if self.registered:
                user32.UnregisterHotKey(None, 1)
            self.registered = False

    def stop(self) -> None:
        if self._thread is None:
            return
        ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self._thread.join(timeout=2)
        self._thread = None
