"""Window layouts (3.0, the owner's list 33): "put Chrome on the left", "VS Code and Chrome side by side",
"save this layout as coding", "set up my coding layout", "put them back".

A layout is where each app's window sits, kept as parts of the screen (left half, top-right quarter...), so it
still fits after the resolution changes. Setting one up moves the windows that are open, opens the apps that
aren't (as "open Spotify" would) and places them when their window shows up, and says what it couldn't do.
"Put them back" undoes the last move. Windows are only moved and resized: nothing is typed or clicked in them.
"""
from __future__ import annotations

import asyncio
import ctypes
import difflib
import logging
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("jarvis.window_layouts")

SETTING = "window_layouts"
MOST_WINDOWS = 12
OPEN_WAIT_S = 12.0

Box = Tuple[float, float, float, float]        # left, top, right, bottom as parts of the screen's work area
SPOTS: Dict[str, Box] = {
    "left": (0, 0, .5, 1), "right": (.5, 0, 1, 1), "top": (0, 0, 1, .5), "bottom": (0, .5, 1, 1),
    "top-left": (0, 0, .5, .5), "top-right": (.5, 0, 1, .5), "bottom-left": (0, .5, .5, 1), "bottom-right": (.5, .5, 1, 1),
    "left-third": (0, 0, 1 / 3, 1), "middle-third": (1 / 3, 0, 2 / 3, 1), "right-third": (2 / 3, 0, 1, 1),
    "left-two-thirds": (0, 0, 2 / 3, 1), "right-two-thirds": (1 / 3, 0, 1, 1), "center": (.15, .08, .85, .92),
    "full": (0, 0, 1, 1),
}
SAY_SPOT = {"left": "on the left", "right": "on the right", "top": "at the top", "bottom": "at the bottom",
            "top-left": "top left", "top-right": "top right", "bottom-left": "bottom left", "bottom-right": "bottom right",
            "left-third": "in the left third", "middle-third": "in the middle third", "right-third": "in the right third",
            "left-two-thirds": "in the left two thirds", "right-two-thirds": "in the right two thirds",
            "center": "in the middle", "full": "full screen"}
# What people call the apps, for what Windows calls their process.
APP_NAMES = {"code": "VS Code", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "spotify": "Spotify",
             "discord": "Discord", "explorer": "File Explorer", "winword": "Word", "excel": "Excel",
             "powerpnt": "PowerPoint", "outlook": "Outlook", "notepad": "Notepad", "windowsterminal": "Terminal",
             "slack": "Slack", "obs64": "OBS", "steam": "Steam", "teams": "Teams", "ms-teams": "Teams"}
_ALIASES = {"vs code": "code", "vscode": "code", "visual studio code": "code", "edge": "msedge", "word": "winword",
            "powerpoint": "powerpnt", "file explorer": "explorer", "files": "explorer", "terminal": "windowsterminal",
            "obs": "obs64", "google chrome": "chrome", "the browser": "chrome", "browser": "chrome"}


def app_name(process: str) -> str:
    return APP_NAMES.get((process or "").lower(), process or "that app")


def label(item: Dict[str, Any]) -> str:
    """A saved window's app, as people say it: "VS Code", else the name Windows gave it ("Obsidian")."""
    return APP_NAMES.get(item.get("app", ""), item.get("name") or item.get("app") or "that app")


def process_for(said: str) -> str:
    key = " ".join((said or "").lower().split())
    key = re.sub(r"^(?:the|my)\s+", "", key)
    key = re.sub(r"\s+(?:window|app)$", "", key)
    return _ALIASES.get(key, key)


def box_on(area: Sequence[int], box: Box) -> Tuple[int, int, int, int]:
    """A box (parts of the screen) on a work area (left, top, right, bottom in pixels) -> left, top, width, height."""
    left, top, right, bottom = area
    width, height = right - left, bottom - top
    x0, y0 = left + round(box[0] * width), top + round(box[1] * height)
    x1, y1 = left + round(box[2] * width), top + round(box[3] * height)
    return x0, y0, x1 - x0, y1 - y0


def box_of(rect: Sequence[int], area: Sequence[int]) -> Box:
    """Where a window (left, top, right, bottom) sits on a work area, as parts of it."""
    left, top, right, bottom = area
    width, height = max(1, right - left), max(1, bottom - top)
    clamp = lambda v: round(min(1.0, max(0.0, v)), 4)
    return (clamp((rect[0] - left) / width), clamp((rect[1] - top) / height),
            clamp((rect[2] - left) / width), clamp((rect[3] - top) / height))


def spot_name(box: Box) -> str:
    """The spot a box is (or is closest to): "left", "top-right"..."""
    return min(SPOTS, key=lambda name: sum(abs(a - b) for a, b in zip(SPOTS[name], box)))


class Desk:
    """The real Windows calls. Tests use a pretend one with the same methods."""

    def monitors(self) -> List[Tuple[int, int, int, int]]:
        """Each screen's work area (without the taskbar), the main screen first."""
        if sys.platform != "win32":
            return []
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        found: List[Tuple[bool, Tuple[int, int, int, int]]] = []
        Proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                  wintypes.LPARAM)

        def visit(monitor, dc, rect, data):
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                work = info.rcWork
                found.append((bool(info.dwFlags & 1), (work.left, work.top, work.right, work.bottom)))
            return True

        user32.EnumDisplayMonitors(None, None, Proc(visit), 0)
        found.sort(key=lambda item: (not item[0], item[1][0], item[1][1]))
        return [area for _, area in found]

    def rect(self, handle: int) -> Tuple[int, int, int, int]:
        """Where the window looks to be (its visible frame, without Windows' invisible resize border)."""
        from ctypes import wintypes

        rect = wintypes.RECT()
        try:
            if ctypes.windll.dwmapi.DwmGetWindowAttribute(int(handle), 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
                return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
        ctypes.windll.user32.GetWindowRect(int(handle), ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom

    def _outer(self, handle: int) -> Tuple[int, int, int, int]:
        from ctypes import wintypes

        rect = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(int(handle), ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom

    def state(self, handle: int) -> str:
        user32 = ctypes.windll.user32
        return "min" if user32.IsIconic(int(handle)) else "max" if user32.IsZoomed(int(handle)) else "normal"

    def place(self, handle: int, left: int, top: int, width: int, height: int) -> None:
        """Put the window's visible frame exactly there (Windows 10/11 windows have an invisible border round
        them, which is added back so they meet edge to edge)."""
        user32 = ctypes.windll.user32
        if user32.IsIconic(int(handle)) or user32.IsZoomed(int(handle)):
            user32.ShowWindow(int(handle), 9)                                   # SW_RESTORE
        outer, seen = self._outer(handle), self.rect(handle)
        pad_left, pad_top = seen[0] - outer[0], seen[1] - outer[1]
        pad_right, pad_bottom = outer[2] - seen[2], outer[3] - seen[3]
        user32.SetWindowPos(int(handle), None, int(left - pad_left), int(top - pad_top),
                            int(width + pad_left + pad_right), int(height + pad_top + pad_bottom), 0x0004 | 0x0010)

    def maximize(self, handle: int) -> None:
        ctypes.windll.user32.ShowWindow(int(handle), 3)

    def minimize(self, handle: int) -> None:
        ctypes.windll.user32.ShowWindow(int(handle), 6)


class WindowLayouts:
    def __init__(self, services: Dict[str, Any], desk: Optional[Desk] = None, launch=None, sleep=asyncio.sleep):
        self.services = services
        self.desk = desk or Desk()
        self._launch = launch
        self._sleep = sleep
        self.undo_to: List[Dict[str, Any]] = []

    # -- helpers ------------------------------------------------------------------------------------
    def _apps(self):
        apps = self.services.get("apps_ui")
        if apps is None:
            raise RuntimeError("Moving windows isn't available on this PC.")
        return apps

    async def _run(self, fn, *args):
        return await asyncio.get_event_loop().run_in_executor(None, fn, *args)

    def _monitor_of(self, rect: Sequence[int], monitors: List[Tuple[int, int, int, int]]) -> int:
        middle_x, middle_y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        for index, area in enumerate(monitors):
            if area[0] <= middle_x < area[2] and area[1] <= middle_y < area[3]:
                return index
        return 0

    async def _remember(self, windows) -> None:
        """Where these windows are now, for "put them back"."""
        undo = []
        for window in windows:
            try:
                undo.append({"handle": window.handle, "rect": await self._run(self.desk.rect, window.handle),
                             "state": await self._run(self.desk.state, window.handle)})
            except Exception:
                continue
        self.undo_to = undo

    async def _find(self, app: str, taken: Sequence[int] = (), title: str = ""):
        wanted = process_for(app)
        windows = [w for w in await self._apps().windows() if w.handle not in taken]
        same = [w for w in windows if (w.process or "").lower() == wanted]
        if not same:
            same = [w for w in windows if wanted and (wanted in (w.process or "").lower()
                                                       or wanted in (w.title or "").lower())]
        if not same:
            return None
        if title:
            same.sort(key=lambda w: -difflib.SequenceMatcher(None, title.lower(), (w.title or "").lower()).ratio())
        return same[0]

    async def _put(self, window, box: Box, monitor: int, monitors) -> None:
        area = monitors[min(max(0, monitor), len(monitors) - 1)]
        if box == SPOTS["full"]:
            await self._run(self.desk.place, window.handle, *box_on(area, SPOTS["center"]))   # onto that screen first
            await self._run(self.desk.maximize, window.handle)
            return
        await self._run(self.desk.place, window.handle, *box_on(area, box))

    def _which_monitor(self, said: str, current: int, count: int) -> int:
        text = (said or "").lower()
        if not text or count <= 1:
            return current
        number = re.search(r"(\d)", text)
        if number:
            return min(count - 1, max(0, int(number.group(1)) - 1))
        if re.search(r"\b(?:first|main|primary|left)\b", text):
            return 0
        if re.search(r"\b(?:second|other|right|next)\b", text):
            return 1 if current == 0 else 0
        return current

    # -- one window --------------------------------------------------------------------------------
    async def snap(self, app: str, spot: str, screen: str = "") -> Dict[str, Any]:
        """`spot` "" with a `screen`: the same place on another screen ("move Discord to my other screen")."""
        if spot and spot not in SPOTS:
            raise ValueError("Left, right, top, bottom, a corner, a third, the middle or full screen?")
        window = await self._find(app)
        if window is None:
            raise LookupError(f"There's no {app} window open.")
        monitors = await self._run(self.desk.monitors)
        if not monitors:
            raise RuntimeError("Moving windows isn't available on this PC.")
        if not spot and len(monitors) < 2:
            raise ValueError("This PC has one screen, so there's nowhere else to move it.")
        await self._remember([window])
        rect = await self._run(self.desk.rect, window.handle)
        current = self._monitor_of(rect, monitors)
        monitor = self._which_monitor(screen, current, len(monitors))
        if spot:
            box = SPOTS[spot]
        else:
            if monitor == current:
                monitor = 1 if current == 0 else 0
            maximized = await self._run(self.desk.state, window.handle) == "max"
            box = SPOTS["full"] if maximized else box_of(rect, monitors[current])
        await self._put(window, box, monitor, monitors)
        return {"app": app_name(window.process), "spot": spot, "screen": monitor + 1, "screens": len(monitors)}

    async def side_by_side(self, first: str, second: str) -> Dict[str, Any]:
        one, other = await self._find(first), None
        if one is not None:
            other = await self._find(second, taken=[one.handle])
        missing = [name for name, window in ((first, one), (second, other)) if window is None]
        if missing:
            raise LookupError(f"There's no {missing[0]} window open.")
        monitors = await self._run(self.desk.monitors)
        if not monitors:
            raise RuntimeError("Moving windows isn't available on this PC.")
        await self._remember([one, other])
        monitor = self._monitor_of(await self._run(self.desk.rect, one.handle), monitors)
        await self._put(one, SPOTS["left"], monitor, monitors)
        await self._put(other, SPOTS["right"], monitor, monitors)
        return {"left": app_name(one.process), "right": app_name(other.process)}

    async def put_back(self) -> int:
        """Undo the last move: each window back where it was."""
        moved = 0
        for item in self.undo_to:
            try:
                left, top, right, bottom = item["rect"]
                await self._run(self.desk.place, item["handle"], left, top, right - left, bottom - top)
                if item["state"] == "max":
                    await self._run(self.desk.maximize, item["handle"])
                elif item["state"] == "min":
                    await self._run(self.desk.minimize, item["handle"])
                moved += 1
            except Exception:
                logger.debug("a window couldn't go back", exc_info=True)
        self.undo_to = []
        return moved

    # -- whole layouts -----------------------------------------------------------------------------------
    async def all(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        saved = (await store.get(SETTING, {}) or {}) if store is not None else {}
        return saved if isinstance(saved, dict) else {}

    async def save(self, name: str) -> Dict[str, Any]:
        name = " ".join((name or "").lower().split())[:40]
        if not name:
            raise ValueError("What should I call this layout?")
        monitors = await self._run(self.desk.monitors)
        if not monitors:
            raise RuntimeError("Moving windows isn't available on this PC.")
        kept, seen = [], set()
        for window in await self._apps().windows():
            if len(kept) >= MOST_WINDOWS:
                break
            state = await self._run(self.desk.state, window.handle)
            if state == "min" or not (window.process or "").strip():
                continue
            rect = await self._run(self.desk.rect, window.handle)
            monitor = self._monitor_of(rect, monitors)
            box = SPOTS["full"] if state == "max" else box_of(rect, monitors[monitor])
            key = (window.process.lower(), window.title)
            if key in seen:
                continue
            seen.add(key)
            kept.append({"app": window.process.lower(), "name": window.process, "title": window.title[:120], "screen": monitor,
                         "box": list(box)})
        if not kept:
            raise LookupError("There are no app windows open to save.")
        layouts = await self.all()
        layouts[name] = {"windows": kept, "saved_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        await self.services["settings_store"].set(SETTING, layouts, actor="owner")
        return {"name": name, "windows": kept}

    async def delete(self, name: str) -> bool:
        layouts = await self.all()
        key = self.named(name, layouts)
        if key is None:
            return False
        layouts.pop(key)
        await self.services["settings_store"].set(SETTING, layouts, actor="owner")
        return True

    @staticmethod
    def named(name: str, layouts: Dict[str, Any]) -> Optional[str]:
        key = " ".join((name or "").lower().split())
        key = re.sub(r"\s+(?:layout|setup|set-up)$", "", key)
        if key in layouts:
            return key
        close = difflib.get_close_matches(key, list(layouts), n=1, cutoff=0.75)
        return close[0] if close else None

    async def restore(self, name: str, open_missing: bool = True) -> Dict[str, Any]:
        layouts = await self.all()
        key = self.named(name, layouts)
        if key is None:
            raise LookupError(f"There's no layout called “{name}”." + (
                f" Yours: {', '.join(sorted(layouts))}." if layouts else " Say “save this layout as …” to make one."))
        monitors = await self._run(self.desk.monitors)
        if not monitors:
            raise RuntimeError("Moving windows isn't available on this PC.")
        plan, taken, missing = [], [], []
        for item in layouts[key]["windows"]:
            window = await self._find(item["app"], taken=taken, title=item.get("title", ""))
            if window is None:
                missing.append(item)
                continue
            taken.append(window.handle)
            plan.append((window, item))
        opened, never = [], []
        if missing and open_missing:
            for app, item in {item["app"]: item for item in missing}.items():
                if await self._open(label(item)):
                    opened.append(app)
                else:
                    never.append(app)
            waited = 0.0
            while waited < OPEN_WAIT_S and any(item["app"] in opened for item in missing):
                await self._sleep(1.0)
                waited += 1.0
                for item in list(missing):
                    if item["app"] not in opened:
                        continue
                    window = await self._find(item["app"], taken=taken, title=item.get("title", ""))
                    if window is not None:
                        taken.append(window.handle)
                        plan.append((window, item))
                        missing.remove(item)
        await self._remember([window for window, _ in plan])
        placed = []
        for window, item in plan:
            try:
                await self._put(window, tuple(item["box"]), int(item.get("screen", 0)), monitors)
                placed.append({"app": label(item), "spot": spot_name(tuple(item["box"]))})
            except Exception:
                logger.info("a window couldn't be placed", exc_info=True)
        still = list(dict.fromkeys(label(item) for item in missing))
        names = {item["app"]: label(item) for item in layouts[key]["windows"]}
        return {"name": key, "placed": placed, "missing": still, "opened": [names.get(a, a) for a in opened]}

    async def _open(self, name: str) -> bool:
        launch = self._launch
        if launch is None:
            from ..systemmon.apps import AppLauncher

            launch = AppLauncher().launch
        try:
            result = await self._run(launch, name)
            return bool(result.get("ok"))
        except Exception:
            return False
