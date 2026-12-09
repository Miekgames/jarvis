"""Hearing Windows shut down, and holding it a moment while JARVIS saves its work (2.0).

JARVIS runs under pythonw (no console), so the only way to hear a shutdown is the way
any desktop app does: a hidden top-level window. Windows asks every window whether it may
end the session (WM_QUERYENDSESSION) and then tells it that it's ending (WM_ENDSESSION).
On the second, JARVIS hands what it's working on to the cloud (if that's set up) and
texts the owner, while the shutdown screen shows "JARVIS is saving your work…". It waits
at most WAIT_SECONDS; the owner can always press "Shut down anyway".

It never stops a shutdown: it only asks for a little time.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import threading
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger("jarvis.shutdown_watch")

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WAIT_SECONDS = 110
REASON = "JARVIS is saving your work…"
CLASS_NAME = "JarvisShutdownWatch"


class ShutdownWatch:
    def __init__(self, loop: asyncio.AbstractEventLoop, on_shutdown: Callable[[], Awaitable[Any]],
                 wait_seconds: float = WAIT_SECONDS) -> None:
        self.loop = loop
        self.on_shutdown = on_shutdown
        self.wait_seconds = wait_seconds
        self.hwnd = 0
        self.heard: list = []                  # what happened, newest last (for the panel and tests)
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._proc = None                       # keep the callback alive
        self._user32 = None

    @property
    def running(self) -> bool:
        return bool(self.hwnd) and self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if sys.platform != "win32" or self._thread is not None:
            return False
        self._thread = threading.Thread(target=self._run, name="shutdown-watch", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self.running

    async def stop(self) -> None:
        if self.hwnd:
            import ctypes

            user32 = self._user32 or ctypes.windll.user32
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None:
            await asyncio.get_running_loop().run_in_executor(None, self._thread.join, 3)
        self._thread = None

    # -- the window's thread --------------------------------------------------------------
    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")          # its own copy: these argtypes don't touch anyone else's
        kernel32 = ctypes.WinDLL("kernel32")
        self._user32 = user32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                           wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.ShutdownBlockReasonCreate.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
        user32.ShutdownBlockReasonDestroy.argtypes = [wintypes.HWND]
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

        def proc(hwnd, message, wparam, lparam):
            try:
                if message == WM_QUERYENDSESSION:
                    self.heard.append("query")
                    user32.ShutdownBlockReasonCreate(hwnd, REASON)
                    return 1                                  # yes, it may end -- after WM_ENDSESSION
                if message == WM_ENDSESSION:
                    if wparam:
                        self.heard.append("ending")
                        self._save_work()
                    else:
                        self.heard.append("cancelled")
                    user32.ShutdownBlockReasonDestroy(hwnd)
                    return 0
                if message == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                if message == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                logger.exception("shutdown watch message failed")
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        self._proc = WNDPROC(proc)
        instance = kernel32.GetModuleHandleW(None)
        window_class = WNDCLASSW()
        window_class.lpfnWndProc = self._proc
        window_class.hInstance = instance
        name = f"{CLASS_NAME}{id(self)}"                     # its own class: never another watcher's callback
        window_class.lpszClassName = name
        user32.RegisterClassW(ctypes.byref(window_class))
        # A real (hidden) top-level window: message-only windows aren't told about shutdowns.
        self.hwnd = user32.CreateWindowExW(0, name, "JARVIS", 0, 0, 0, 0, 0, None, None, instance, None) or 0
        self._ready.set()
        if not self.hwnd:
            logger.warning("couldn't make the shutdown-watch window")
            return
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        self.hwnd = 0
        user32.UnregisterClassW(name, instance)

    def _save_work(self) -> None:
        """On the window's thread: run the save on JARVIS's loop and wait for it (bounded)."""
        try:
            future = asyncio.run_coroutine_threadsafe(self.on_shutdown(), self.loop)
            outcome = future.result(timeout=self.wait_seconds)
            self.heard.append(f"saved: {outcome}")
        except Exception as exc:
            self.heard.append(f"save failed: {type(exc).__name__}")
            logger.warning("saving work at shutdown failed: %s", exc)
