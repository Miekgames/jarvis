"""The real desktop, through Windows itself: mouse, keyboard, screens, windows, clipboard.

Everything here acts on the owner's actual PC -- the same mouse pointer and
keyboard they use -- so nothing here is called directly by the model: the
control engine (engine.py) gates every call, and the tools that reach it go
through the Security Guardian first.

Coordinates are physical pixels on the whole virtual desktop (every monitor;
the primary one starts at 0,0, others may be negative). The process is made
DPI-aware once, so screenshots, UI Automation rectangles and mouse positions
all use the same pixels.
"""
from __future__ import annotations

import ctypes
import io
import logging
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.remote.desktop")

IS_WINDOWS = sys.platform == "win32"
_DPI_DONE = False


def _dpi_aware() -> None:
    """Physical pixels everywhere (screens at 125%/150% scaling included)."""
    global _DPI_DONE
    if _DPI_DONE or not IS_WINDOWS:
        return
    _DPI_DONE = True
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # per-monitor v2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


# -- input structures --------------------------------------------------------------------------
_ULONG_PTR = ctypes.c_size_t


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


_MOVE, _LEFTDOWN, _LEFTUP, _RIGHTDOWN, _RIGHTUP = 0x0001, 0x0002, 0x0004, 0x0008, 0x0010
_MIDDLEDOWN, _MIDDLEUP, _WHEEL, _HWHEEL, _ABSOLUTE, _VIRTUALDESK = 0x0020, 0x0040, 0x0800, 0x1000, 0x8000, 0x4000
_BUTTONS = {"left": (_LEFTDOWN, _LEFTUP), "right": (_RIGHTDOWN, _RIGHTUP), "middle": (_MIDDLEDOWN, _MIDDLEUP)}


def _mouse(flags: int, data: int = 0) -> _INPUT:
    item = _INPUT()
    item.type = 0                                    # INPUT_MOUSE
    item.u.mi = _MOUSEINPUT(0, 0, ctypes.c_ulong(data & 0xFFFFFFFF).value, flags, 0, 0)
    return item


def _send(inputs: List[_INPUT]) -> int:
    array = (_INPUT * len(inputs))(*inputs)
    return ctypes.windll.user32.SendInput(len(inputs), array, ctypes.sizeof(_INPUT))


# -- screens -----------------------------------------------------------------------------------
class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def monitors() -> List[Dict[str, Any]]:
    """Every screen: {index, left, top, width, height, primary}. Primary first."""
    _dpi_aware()
    found: List[Dict[str, Any]] = []
    if not IS_WINDOWS:
        return found
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                              wintypes.LPARAM)

    def visit(handle, _dc, _rect, _data):
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if ctypes.windll.user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            r = info.rcMonitor
            found.append({"left": r.left, "top": r.top, "width": r.right - r.left, "height": r.bottom - r.top,
                          "primary": bool(info.dwFlags & 1)})
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(None, None, proc(visit), 0)
    found.sort(key=lambda m: (not m["primary"], m["left"], m["top"]))
    for index, monitor in enumerate(found):
        monitor["index"] = index
    return found


def screen_bounds(monitor: Optional[int] = None) -> Tuple[int, int, int, int]:
    """(left, top, right, bottom) of one screen, or of all of them together."""
    screens = monitors()
    if not screens:
        return (0, 0, 1920, 1080)
    if monitor is not None and 0 <= monitor < len(screens):
        m = screens[monitor]
        return (m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"])
    return (min(m["left"] for m in screens), min(m["top"] for m in screens),
            max(m["left"] + m["width"] for m in screens), max(m["top"] + m["height"] for m in screens))


def screenshot(monitor: Optional[int] = None, max_edge: int = 0):
    """A PIL image of one screen (or all of them), optionally shrunk so its longest side is max_edge."""
    _dpi_aware()
    from PIL import ImageGrab

    bounds = screen_bounds(monitor)
    image = ImageGrab.grab(bbox=bounds, all_screens=True)
    if max_edge and max(image.size) > max_edge:
        image.thumbnail((max_edge, max_edge))
    return image


def jpeg(image, quality: int = 70) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


# -- the pointer ---------------------------------------------------------------------------------
def cursor() -> Tuple[int, int]:
    point = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def on_a_screen(x: int, y: int) -> bool:
    return any(m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]
               for m in monitors())


def move(x: int, y: int) -> None:
    _dpi_aware()
    if not on_a_screen(x, y):
        raise ValueError(f"({x}, {y}) isn't on any screen.")
    ctypes.windll.user32.SetCursorPos(int(x), int(y))


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    move(x, y)
    time.sleep(0.03)
    presses = [_mouse(down), _mouse(up)] * (2 if double else 1)
    _send(presses)


def drag(x1: int, y1: int, x2: int, y2: int, steps: int = 12) -> None:
    move(x1, y1)
    _send([_mouse(_LEFTDOWN)])
    try:
        for n in range(1, steps + 1):
            ctypes.windll.user32.SetCursorPos(int(x1 + (x2 - x1) * n / steps), int(y1 + (y2 - y1) * n / steps))
            time.sleep(0.015)
    finally:
        _send([_mouse(_LEFTUP)])


def scroll(clicks: int, x: Optional[int] = None, y: Optional[int] = None, horizontal: bool = False) -> None:
    """Positive scrolls up (or right), negative down (or left); 120 units a click."""
    if x is not None and y is not None:
        move(x, y)
    _send([_mouse(_HWHEEL if horizontal else _WHEEL, int(clicks) * 120)])


# -- the keyboard (the sender already proven in systemmon/uia.py) ---------------------------------
def type_text(text: str) -> None:
    from ..systemmon.uia import send_text

    send_text(text)


def press(keys: str) -> None:
    from ..systemmon.uia import parse_keys, send_keys

    send_keys(parse_keys(keys))


# -- windows -----------------------------------------------------------------------------------
_SW = {"minimize": 6, "maximize": 3, "restore": 9}


def window_rect(handle: int) -> Tuple[int, int, int, int]:
    rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(int(handle), ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def show_window(handle: int, how: str) -> None:
    ctypes.windll.user32.ShowWindow(int(handle), _SW[how])


def close_window(handle: int) -> None:
    """Asks the window to close (WM_CLOSE): the app can still ask to save first."""
    ctypes.windll.user32.PostMessageW(int(handle), 0x0010, 0, 0)


def place_window(handle: int, left: int, top: int, width: int, height: int) -> None:
    ctypes.windll.user32.SetWindowPos(int(handle), None, int(left), int(top), int(width), int(height), 0x0004 | 0x0040)


def foreground_handle() -> int:
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


# -- the clipboard -------------------------------------------------------------------------------
_CF_UNICODETEXT = 13


def clipboard_text() -> str:
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    kernel32.GlobalLock.restype = ctypes.c_void_p
    user32.GetClipboardData.restype = ctypes.c_void_p
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(ctypes.c_void_p(handle))
        try:
            return ctypes.wstring_at(pointer) if pointer else ""
        finally:
            kernel32.GlobalUnlock(ctypes.c_void_p(handle))
    finally:
        user32.CloseClipboard()


def set_clipboard(text: str) -> bool:
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    data = (text or "").encode("utf-16-le") + b"\x00\x00"
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
        pointer = kernel32.GlobalLock(ctypes.c_void_p(handle))
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(ctypes.c_void_p(handle))
        return bool(user32.SetClipboardData(_CF_UNICODETEXT, ctypes.c_void_p(handle)))
    finally:
        user32.CloseClipboard()


# -- who touched it last ------------------------------------------------------------------------
class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def last_input_tick() -> int:
    """Windows' tick count of the last input from anyone (JARVIS's SendInput included)."""
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return int(info.dwTime)


def tick() -> int:
    return int(ctypes.windll.kernel32.GetTickCount())


def save_shot(image, folder: Path, name: str, quality: int = 70) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jpg"
    path.write_bytes(jpeg(image, quality))
    return path
