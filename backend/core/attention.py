"""What the owner is doing right now, for deciding whether to interrupt.

Read by the notification centre: in a game, a full-screen video or
presentation, a Discord call or a focus session, routine notifications wait
and arrive together afterwards; when the owner has walked away, nothing is
held (there's no one to interrupt). Every input is something JARVIS can see
directly -- nothing here is guessed by a model.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from typing import Any, Dict, Optional

logger = logging.getLogger("jarvis.attention")

AWAY_AFTER_S = 600


def fullscreen_app() -> Optional[str]:
    """The app filling the whole screen (a video, a game, slides), if any."""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd or hwnd in (user32.GetDesktopWindow(), user32.GetShellWindow()):
            return None
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        monitor = user32.MonitorFromWindow(hwnd, 2)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", ctypes.c_ulong)]

        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        m = info.rcMonitor
        if (rect.left, rect.top, rect.right, rect.bottom) != (m.left, m.top, m.right, m.bottom):
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.strip()
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd") or not title:
            return None
        return title
    except Exception:
        return None


async def attention(services: Dict[str, Any]) -> Dict[str, Any]:
    """{'busy': why or '', 'away': bool, ...} -- what would make an interruption unwelcome."""
    state: Dict[str, Any] = {"busy": "", "away": False}
    # Asked for (2.5), so it counts however still the mouse is: "all" waits but a critical one, "most" lets through
    # what was set for a time as well.
    from ..services import show_mode
    from ..services.study import WHY as STUDYING

    if show_mode.is_on(services.get("settings_store")):
        return {**state, "busy": show_mode.WHY, "holds": "all"}
    if getattr(services.get("study"), "on", False) is True:
        return {**state, "busy": STUDYING, "holds": "most"}
    try:
        from ..intelligence.awareness import idle_seconds

        idle = idle_seconds()
        state["idle_seconds"] = int(idle)
        state["away"] = idle >= AWAY_AFTER_S
    except Exception:
        pass
    leaving = services.get("leaving")
    if getattr(leaving, "out", False):
        state["away"] = True               # they said they're leaving: there's no one to interrupt
    if state["away"]:
        return state
    gaming = services.get("gaming")
    if gaming is not None:
        try:
            current = await gaming.current()
            if current:
                state["busy"] = f"playing {current.get('game') or 'a game'}"
                return state
        except Exception:
            pass
    discord = services.get("discord")
    calls = getattr(discord, "calls", None)
    if calls is not None and getattr(calls, "active", False):
        state["busy"] = "on a call"
        return state
    focus = services.get("focus")
    if focus is not None:
        try:
            session = await focus.current_session()
            if session:
                state["busy"] = "in a focus session"
                return state
        except Exception:
            pass
    full = fullscreen_app()
    if full:
        state["busy"] = f"full screen in {full[:40]}"
    return state
