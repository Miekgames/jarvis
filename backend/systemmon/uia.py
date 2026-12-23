"""Using other apps the way a person does: read their windows, click, type.

Windows UI Automation -- the interface screen readers use -- exposes almost
every app's buttons, menus, fields and text: Office, Explorer, Settings,
Notepad, Discord, Spotify, most Electron and web-view apps. That's how this
works, rather than guessing at pixels: a button is found by its name, and
pressed the way a screen reader presses it.

What it can't reach, and says so: games and other apps that draw their own
interface, and apps running as administrator while JARVIS isn't.

Safety, in this module rather than left to the model:

  * Password fields are never typed into or read.
  * A click on anything that sends, deletes, buys, posts or confirms asks
    the owner first (`risky_target`), as does typing into a terminal.
  * Everything runs on one thread of its own, because UI Automation is COM
    and COM objects belong to the thread that made them.
"""
from __future__ import annotations

import asyncio
import ctypes
import difflib
import logging
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.uia")

IS_WINDOWS = sys.platform == "win32"

# Control type ids (UIA_*ControlTypeId) -> a plain word.
CONTROL_NAMES = {
    50000: "button", 50001: "calendar", 50002: "checkbox", 50003: "combo box", 50004: "text field",
    50005: "link", 50006: "image", 50007: "list item", 50008: "list", 50009: "menu",
    50010: "menu bar", 50011: "menu item", 50012: "progress bar", 50013: "radio button",
    50014: "scroll bar", 50015: "slider", 50016: "spinner", 50017: "status bar", 50018: "tab",
    50019: "tab item", 50020: "text", 50021: "toolbar", 50022: "tooltip", 50023: "tree",
    50024: "tree item", 50025: "custom", 50026: "group", 50027: "thumb", 50028: "data grid",
    50029: "data item", 50030: "document", 50031: "split button", 50032: "window", 50033: "pane",
    50034: "header", 50035: "header item", 50036: "table", 50037: "title bar", 50038: "separator",
}
CLICKABLE = {50000, 50002, 50005, 50007, 50011, 50013, 50019, 50024, 50031, 50029, 50035, 50003}
TYPEABLE = {50004, 50030, 50003}
TEXTUAL = {50020, 50004, 50030, 50005, 50007, 50024, 50029}

# Pressing these does something that can't be taken back, or speaks for the
# owner: the owner says yes first.
_RISKY = re.compile(
    r"\b(?:send|delete|remove|erase|trash|uninstall|buy|purchase|pay|checkout|check\s+out|order|"
    r"place\s+order|submit|post|publish|tweet|share|transfer|confirm|sign\s+out|log\s+out|"
    r"format|reset|discard|overwrite|replace\s+all|empty|don'?t\s+save|accept|agree|install|"
    r"allow|grant|approve|yes|ok|okay|apply|end\s+task|shut\s*down|restart|sign\s+in|log\s+in)\b",
    re.I)
TERMINALS = {"windowsterminal", "cmd", "powershell", "pwsh", "conhost", "wt", "openconsole",
             "bash", "wsl", "mintty", "putty"}
RISKY_KEYS = re.compile(r"^(?:alt\+f4|ctrl\+w|ctrl\+shift\+w|ctrl\+d|shift\+delete|delete|"
                        r"ctrl\+shift\+delete|win\+l|ctrl\+alt\+delete)$", re.I)

MAX_ELEMENTS = 500
TIME_BUDGET_S = 3.0


def risky_target(name: str) -> bool:
    return bool(_RISKY.search(name or ""))


@dataclass
class Control:
    name: str
    kind: int
    automation_id: str = ""
    value: str = ""
    enabled: bool = True
    password: bool = False
    rect: Tuple[int, int, int, int] = (0, 0, 0, 0)
    depth: int = 0
    element: Any = field(default=None, repr=False, compare=False)

    @property
    def kind_name(self) -> str:
        return CONTROL_NAMES.get(self.kind, "control")

    def label(self) -> str:
        return self.name or self.automation_id or ""


@dataclass
class Window:
    handle: int
    title: str
    process: str
    pid: int

    def describe(self) -> Dict[str, Any]:
        return {"title": self.title, "app": self.process, "pid": self.pid}


# ---------------------------------------------------------------------------
# picking things by name: pure functions, tested without Windows

def _norm(text: str) -> str:
    text = (text or "").lower().replace("&", "")
    text = re.sub(r"\s*\(ctrl\+[^)]*\)|\s*ctrl\+\S+$", "", text)       # "Save (Ctrl+S)"
    return " ".join(re.sub(r"[^\w\s+#.-]", " ", text).split())


def best_match(wanted: str, things: List[Any], name_of, prefer=None) -> Optional[Any]:
    """The one thing these words name: exact, then starts-with, then
    contained, then a near spelling. `prefer` breaks ties (e.g. buttons
    before plain text). None when nothing fits."""
    target = _norm(wanted)
    if not target:
        return None
    scored: List[Tuple[float, int, Any]] = []
    for index, thing in enumerate(things):
        name = _norm(name_of(thing))
        if not name:
            continue
        if name == target:
            score = 4.0
        elif name.startswith(target) or target.startswith(name) and len(name) >= 3:
            score = 3.0
        elif target in name:
            score = 2.0
        else:
            ratio = difflib.SequenceMatcher(None, target, name).ratio()
            if ratio < 0.75:
                continue
            score = 1.0 + ratio / 2
        if prefer is not None and prefer(thing):
            score += 0.5
        scored.append((score, -index, thing))
    if not scored:
        return None
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    return scored[0][2]


def pick_window(wanted: str, windows: List[Window]) -> Optional[Window]:
    """'notepad', 'spotify', 'the excel one', 'budget.xlsx' -> a window."""
    wanted = re.sub(r"^(?:the\s+|my\s+)|\s+(?:window|app|one)$", "", (wanted or "").strip(), flags=re.I)
    if not wanted:
        return None
    by_process = best_match(wanted, windows, lambda w: w.process)
    by_title = best_match(wanted, windows, lambda w: w.title)
    if by_process is not None and _norm(by_process.process) == _norm(wanted):
        return by_process
    return by_title or by_process


def parse_keys(keys: str) -> List[str]:
    """'Ctrl + S', 'ctrl s', 'enter' -> ['ctrl', 's']."""
    parts = re.split(r"\s*\+\s*|\s+", (keys or "").strip().lower())
    return [p for p in parts if p]


def summarise(controls: List[Control], limit: int = 60) -> Dict[str, Any]:
    """What a window has, for a person: what you can press, the fields and
    what's in them, and the text it shows."""
    buttons, fields, text = [], [], []
    seen = set()
    for c in controls:
        label = c.label()
        if not label or (label, c.kind) in seen:
            continue
        seen.add((label, c.kind))
        if c.kind in TYPEABLE:
            value = "(password, not read)" if c.password else (c.value or "")[:300]
            fields.append({"field": label, "kind": c.kind_name, "value": value})
        elif c.kind in CLICKABLE:
            buttons.append(f"{label} ({c.kind_name})" + ("" if c.enabled else " [disabled]"))
        elif c.kind in TEXTUAL and len(label) > 1:
            text.append(label[:300])
    return {"can_press": buttons[:limit], "fields": fields[:20], "text": text[:limit]}


# ---------------------------------------------------------------------------
# the Windows side

class AppControl:
    """One thread, one UI Automation object, every call queued onto it."""

    def __init__(self):
        self._pool: Optional[ThreadPoolExecutor] = None
        self._uia = None
        self._module = None

    # -- plumbing --------------------------------------------------------
    def available(self) -> Dict[str, Any]:
        if not IS_WINDOWS:
            return {"ok": False, "reason": "Controlling other apps works on Windows only."}
        try:
            import comtypes.client  # noqa: F401
        except ImportError:
            return {"ok": False, "reason": "The comtypes package isn't installed."}
        return {"ok": True}

    def _start_thread(self) -> None:
        import comtypes

        comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)

    async def _run(self, fn, *args):
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uia",
                                            initializer=self._start_thread)
        return await asyncio.get_event_loop().run_in_executor(self._pool, fn, *args)

    def _automation(self):
        if self._uia is None:
            import comtypes.client

            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as U

            self._module = U
            self._uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        return self._uia

    # -- windows ---------------------------------------------------------
    def _windows(self) -> List[Window]:
        import psutil

        user32 = ctypes.windll.user32
        found: List[Window] = []
        own = {psutil.Process().pid}        # apps JARVIS opened are fair game; JARVIS isn't

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def visit(hwnd, _):
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):      # GW_OWNER
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value.strip()
            style = user32.GetWindowLongW(hwnd, -20)                                # GWL_EXSTYLE
            if not title or style & 0x80 or title in ("Program Manager", "Windows Input Experience"):
                return True                                                         # tool windows
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in own:
                return True
            try:
                process = psutil.Process(pid.value).name().rsplit(".", 1)[0]
            except Exception:
                process = ""
            found.append(Window(int(hwnd), title, process, int(pid.value)))
            return True

        user32.EnumWindows(visit, 0)
        return found

    async def windows(self) -> List[Window]:
        return await self._run(self._windows)

    async def find_window(self, wanted: str) -> Optional[Window]:
        return pick_window(wanted, await self.windows())

    def _foreground(self) -> Optional[Window]:
        import psutil

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            process = psutil.Process(pid.value).name().rsplit(".", 1)[0]
        except Exception:
            process = ""
        return Window(int(hwnd), buffer.value.strip(), process, int(pid.value))

    async def foreground(self) -> Optional[Window]:
        if not IS_WINDOWS:
            return None
        return await self._run(self._foreground)

    def _focus(self, window: Window) -> bool:
        user32 = ctypes.windll.user32
        if user32.IsIconic(window.handle):
            user32.ShowWindow(window.handle, 9)                                     # SW_RESTORE
        # Windows only hands focus to the app the user last touched; a tap
        # of Alt counts as touching it, which is the documented way round.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(window.handle)
        time.sleep(0.15)
        return user32.GetForegroundWindow() == window.handle

    async def focus(self, window: Window) -> bool:
        return await self._run(self._focus, window)

    # -- reading ---------------------------------------------------------
    def _controls(self, window: Window) -> List[Control]:
        uia = self._automation()
        root = uia.ElementFromHandle(window.handle)
        walker = uia.ControlViewWalker
        found: List[Control] = []
        started = time.monotonic()
        queue: List[Tuple[Any, int]] = [(root, 0)]
        while queue and len(found) < MAX_ELEMENTS and time.monotonic() - started < TIME_BUDGET_S:
            element, depth = queue.pop(0)
            try:
                child = walker.GetFirstChildElement(element)
            except Exception:
                child = None
            while child is not None and len(found) < MAX_ELEMENTS:
                control = self._describe(child, depth + 1)
                if control is not None:
                    found.append(control)
                    if depth < 30:
                        queue.append((child, depth + 1))
                try:
                    child = walker.GetNextSiblingElement(child)
                except Exception:
                    child = None
        return found

    def _describe(self, element, depth: int) -> Optional[Control]:
        try:
            if element.CurrentIsOffscreen and element.CurrentControlType not in (50032, 50033, 50026):
                kind = element.CurrentControlType
                return Control("", kind, depth=depth, element=element)        # walk through it
            kind = int(element.CurrentControlType)
            password = bool(element.CurrentIsPassword)
            value = ""
            if kind in TYPEABLE and not password:
                value = self._value(element)
            rect = element.CurrentBoundingRectangle
            return Control(
                name=(element.CurrentName or "").strip(), kind=kind,
                automation_id=(element.CurrentAutomationId or "").strip(),
                value=value, enabled=bool(element.CurrentIsEnabled), password=password,
                rect=(rect.left, rect.top, rect.right, rect.bottom), depth=depth, element=element)
        except Exception:
            return None

    def _pattern(self, element, pattern_id: int, interface):
        try:
            pattern = element.GetCurrentPattern(pattern_id)
            return pattern.QueryInterface(interface) if pattern else None
        except Exception:
            return None

    def _value(self, element) -> str:
        U = self._module
        value = self._pattern(element, U.UIA_ValuePatternId, U.IUIAutomationValuePattern)
        if value is not None:
            try:
                return value.CurrentValue or ""
            except Exception:
                pass
        text = self._pattern(element, U.UIA_TextPatternId, U.IUIAutomationTextPattern)
        if text is not None:
            try:
                return text.DocumentRange.GetText(20000) or ""
            except Exception:
                pass
        return ""

    async def read(self, window: Window) -> Dict[str, Any]:
        controls = await self._run(self._controls, window)
        return {**window.describe(), **summarise(controls)}

    # -- acting ----------------------------------------------------------
    def _find(self, window: Window, target: str, kinds) -> Optional[Control]:
        controls = [c for c in self._controls(window) if c.label()]
        return best_match(target, controls, lambda c: c.label(), prefer=lambda c: c.kind in kinds)

    def _press(self, window: Window, control: Control) -> str:
        U = self._module
        element = control.element
        for pattern_id, interface, call in (
            (U.UIA_InvokePatternId, U.IUIAutomationInvokePattern, lambda p: p.Invoke()),
            (U.UIA_TogglePatternId, U.IUIAutomationTogglePattern, lambda p: p.Toggle()),
            (U.UIA_SelectionItemPatternId, U.IUIAutomationSelectionItemPattern, lambda p: p.Select()),
            (U.UIA_ExpandCollapsePatternId, U.IUIAutomationExpandCollapsePattern, lambda p: p.Expand()),
            (U.UIA_LegacyIAccessiblePatternId, U.IUIAutomationLegacyIAccessiblePattern,
             lambda p: p.DoDefaultAction()),
        ):
            pattern = self._pattern(element, pattern_id, interface)
            if pattern is not None:
                try:
                    call(pattern)
                    return "pressed"
                except Exception:
                    continue
        # Nothing to press it with: click its middle, as a person would.
        left, top, right, bottom = control.rect
        if right <= left or bottom <= top:
            raise RuntimeError(f"“{control.label()}” can't be pressed and isn't on screen to click.")
        self._focus(window)
        user32 = ctypes.windll.user32
        user32.SetCursorPos((left + right) // 2, (top + bottom) // 2)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        user32.mouse_event(0x0004, 0, 0, 0, 0)
        return "clicked"

    def _click(self, window: Window, target: str) -> Dict[str, Any]:
        control = self._find(window, target, CLICKABLE)
        if control is None:
            raise LookupError(f"There's nothing called “{target}” in {window.title}.")
        if not control.enabled:
            raise RuntimeError(f"“{control.label()}” is greyed out in {window.title} right now.")
        how = self._press(window, control)
        return {"pressed": control.label(), "kind": control.kind_name, "how": how, **window.describe()}

    def _field(self, window: Window, target: str) -> Optional[Control]:
        if target:
            return self._find(window, target, TYPEABLE)
        controls = self._controls(window)
        fields = [c for c in controls if c.kind in TYPEABLE and c.enabled]
        documents = [c for c in fields if c.kind == 50030] or [c for c in fields if c.kind == 50004]
        return documents[0] if documents else None

    def _type(self, window: Window, text: str, target: str = "", replace: bool = False) -> Dict[str, Any]:
        U = self._automation() and self._module
        control = self._field(window, target)
        if control is not None and control.password:
            raise PermissionError("That's a password field. JARVIS never types passwords.")
        self._focus(window)
        if control is not None:
            try:
                control.element.SetFocus()
            except Exception:
                pass
            time.sleep(0.15)                   # the first key went missing without this
            value = self._pattern(control.element, U.UIA_ValuePatternId, U.IUIAutomationValuePattern)
            if value is not None and replace:
                try:
                    if not value.CurrentIsReadOnly:
                        value.SetValue(text)
                        return {"typed": len(text), "into": control.label() or control.kind_name,
                                **window.describe()}
                except Exception:
                    pass
            if replace:
                send_keys(["ctrl", "a"])
        send_text(text)
        return {"typed": len(text), "into": (control.label() or control.kind_name) if control else "the focused field",
                **window.describe()}

    def _keys(self, window: Window, keys: List[str]) -> Dict[str, Any]:
        self._focus(window)
        send_keys(keys)
        return {"pressed": "+".join(keys), **window.describe()}

    def _selection(self, window: Window) -> str:
        """What's selected in the window, through the clipboard (put back after)."""
        import pyperclip

        before = ""
        try:
            before = pyperclip.paste()
        except Exception:
            pass
        marker = f"⁣jarvis-{time.time()}"
        try:
            pyperclip.copy(marker)
        except Exception:
            pass
        self._focus(window)
        send_keys(["ctrl", "c"])
        time.sleep(0.3)
        try:
            copied = pyperclip.paste()
        except Exception:
            copied = marker
        try:
            pyperclip.copy(before)
        except Exception:
            pass
        return "" if copied == marker else copied

    def _paste(self, window: Window, text: str, target: str = "") -> Dict[str, Any]:
        import pyperclip

        control = self._field(window, target) if target else None
        if control is not None and control.password:
            raise PermissionError("That's a password field. JARVIS never types passwords.")
        before = ""
        try:
            before = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy(text)
        self._focus(window)
        if control is not None:
            try:
                control.element.SetFocus()
            except Exception:
                pass
        time.sleep(0.15)
        send_keys(["ctrl", "v"])
        time.sleep(0.3)
        try:
            pyperclip.copy(before)
        except Exception:
            pass
        return {"pasted": len(text), "into": (control.label() if control else "the focused field"),
                **window.describe()}

    def _type_here(self, window: Window, text: str) -> Dict[str, Any]:
        """Typed where the cursor already is in the window -- whatever box has the focus there -- without moving
        it (3.0, dictation: the owner's list 71). Never into a password field, and never anywhere but that
        window: if it can't be brought to the front, nothing is typed."""
        if not self._focus(window):
            raise LookupError(f"I couldn't bring {window.title or 'that window'} to the front, so I didn't type.")
        into = "the box you were in"
        try:
            focused = self._automation().GetFocusedElement()
        except Exception:
            focused = None
        if focused is not None:
            try:
                password = bool(focused.CurrentIsPassword)
            except Exception:
                password = False
            if password:
                raise PermissionError("That's a password field. JARVIS never types passwords.")
            try:
                into = focused.CurrentName or into
            except Exception:
                pass
        # Lines become spaces: a new line is Enter, and Enter sends a chat message.
        send_text(text.replace("\r", " ").replace("\n", " "))
        return {"typed": len(text), "into": into, **window.describe()}

    def _highlighted(self, window: Window) -> str:
        """The text highlighted in the window, read through UI Automation (3.0, "explain this": the owner's list
        72). Only looks: no keys are pressed and the clipboard isn't touched, so apps that don't share their
        selection this way give "" and the whole window is read instead."""
        U = self._automation() and self._module
        candidates = []
        try:
            focused = self._uia.GetFocusedElement()
            if focused is not None:
                candidates.append(focused)
        except Exception:
            pass
        for control in self._controls(window):
            if control.kind in (50030, 50004) and control.element is not None and not control.password:
                candidates.append(control.element)
        for element in candidates[:12]:
            try:
                if element.CurrentIsPassword:
                    continue
            except Exception:
                pass
            pattern = self._pattern(element, U.UIA_TextPatternId, U.IUIAutomationTextPattern)
            if pattern is None:
                continue
            try:
                ranges = pattern.GetSelection()
                parts = [ranges.GetElement(i).GetText(4000) for i in range(min(ranges.Length, 8))]
            except Exception:
                continue
            text = "\n".join(part for part in parts if part and part.strip())
            if text.strip():
                return text[:4000]
        return ""

    async def type_here(self, window: Window, text: str) -> Dict[str, Any]:
        return await self._run(self._type_here, window, text)

    async def highlighted(self, window: Window) -> str:
        return await self._run(self._highlighted, window)

    async def click(self, window: Window, target: str) -> Dict[str, Any]:
        return await self._run(self._click, window, target)

    async def type_text(self, window: Window, text: str, target: str = "", replace: bool = False):
        return await self._run(self._type, window, text, target, replace)

    async def keys(self, window: Window, keys: List[str]) -> Dict[str, Any]:
        return await self._run(self._keys, window, keys)

    async def selection(self, window: Window) -> str:
        return await self._run(self._selection, window)

    async def paste(self, window: Window, text: str, target: str = "") -> Dict[str, Any]:
        return await self._run(self._paste, window, text, target)

    async def screen_text(self, window: Window, limit: int = 4000) -> str:
        """A window's readable text the way a screen reader says it, in order (services/screen_sense.py, 3.0).
        Only looks: nothing is pressed or typed, and password fields are skipped."""
        from ..services.screen_sense import screen_lines

        return screen_lines(await self._run(self._controls, window), limit)

    async def text_of(self, window: Window) -> str:
        """All the readable text in a window, documents first."""
        controls = await self._run(self._controls, window)
        documents = [c.value for c in controls if c.kind in (50030, 50004) and c.value and not c.password]
        if documents:
            return "\n".join(documents)
        return "\n".join(c.label() for c in controls if c.kind in TEXTUAL and c.label())

    def is_terminal(self, window: Window) -> bool:
        return window.process.lower() in TERMINALS


# ---------------------------------------------------------------------------
# keyboard input

_VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}
_MODIFIERS = {"ctrl", "control", "shift", "alt", "win", "windows"}


def _vk(key: str) -> int:
    if key in _VK:
        return _VK[key]
    if len(key) == 1:
        code = ctypes.windll.user32.VkKeyScanW(ord(key))
        return code & 0xFF
    raise ValueError(f"I don't know the key “{key}”.")


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("padding", ctypes.c_byte * 32)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUTUNION)]


def _send(inputs: List[_INPUT]) -> None:
    array = (_INPUT * len(inputs))(*inputs)
    ctypes.windll.user32.SendInput(len(inputs), array, ctypes.sizeof(_INPUT))


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
    item = _INPUT()
    item.type = 1                                                                   # INPUT_KEYBOARD
    item.union.ki = _KEYBDINPUT(vk, scan, flags, 0, None)
    return item


def send_keys(keys: List[str]) -> None:
    """A combination: modifiers held, the last key pressed, all released."""
    codes = [_vk(k) for k in keys]
    down = [_key_input(vk=c) for c in codes]
    up = [_key_input(vk=c, flags=0x0002) for c in reversed(codes)]
    _send(down + up)


def send_text(text: str) -> None:
    """Typed as characters (KEYEVENTF_UNICODE), so any language and symbol works."""
    for chunk_start in range(0, len(text), 200):
        inputs: List[_INPUT] = []
        for ch in text[chunk_start:chunk_start + 200]:
            if ch == "\n":
                inputs += [_key_input(vk=0x0D), _key_input(vk=0x0D, flags=0x0002)]
                continue
            data = ch.encode("utf-16-le")                      # an emoji is two code units
            for i in range(0, len(data), 2):
                code = int.from_bytes(data[i:i + 2], "little")
                inputs += [_key_input(scan=code, flags=0x0004), _key_input(scan=code, flags=0x0004 | 0x0002)]
        _send(inputs)
        time.sleep(0.02)
