"""The virtual desk (3.0, idea 53; its own button on a PC's top bar, beside camera mode's).

From the owner's v3 list: the camera tracks hands but does nothing until a hand closes (a pinch before 2026-12-23). Then a circle menu opens round
the hand, holding the things the owner chose, and moving the hand onto one picks it. A small sign shows while the
camera is watching, and there's a quick way to turn it off.

How it works:

* **On the screen, not here.** The hand tracking runs in the PC's JARVIS screen (MediaPipe Hands, its code and
  model served by JARVIS itself, so nothing is fetched from anywhere else). No picture, video or hand position
  leaves the screen. All JARVIS hears is the choice, as if it was said.
* **Per screen.** It's a PC thing: a phone never opens its camera for it. "Turn on the desk" tells the open PC
  screens; each one remembers, and comes back watching after a reload, sign showing.
* **Off quickly.** Click the sign, or say "stop watching my hands". Sleep, or the page being hidden, lets go of
  the camera.
* **The camera permission** ("Camera mode", camera.view) covers it, like camera mode.
* **The hand as the mouse, in every app** (the owner, 2026-12-23: "then we need to work on connecting it to all the
  apps i use day to day"). With it on, the screen sends where the hand is (0..1 of all the screens together) and
  when it closes, and `pointer` moves and clicks the real mouse. Only the PC's own screen may (camera_routes
  checks), only while it's on (it's never on after a restart), and only with "Remote control" allowed too. Clicks
  go in the audit log. If the real mouse is moved by hand it stops following until the screen sees an open hand
  held up again.
* **The owner's menu.** Up to MAX_ITEMS choices, each a short label and the words it says: anything JARVIS
  understands, routines included. A choice is the same as saying it, so whatever asks first still asks.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from ..core.events import bus

logger = logging.getLogger("jarvis.desk")

MOUSE_PERMISSION = "remote.control"  # the hand as the mouse: the same permission as the phone's remote control
MOVED_PX = 24                       # the real pointer this far from where the hand put it: someone used the mouse
SETTING = "desk"                    # {"menu": [{"label": "Time", "say": "what time is it"}, ...]}
MAX_ITEMS = 8
LABEL_MAX = 24
SAY_MAX = 120
# The usual choices are all words JARVIS answers by itself, so the desk works while the model is busy or off.
DEFAULT_MENU: List[Dict[str, str]] = [
    {"label": "Time", "say": "what time is it"},
    {"label": "Today", "say": "what's on my calendar today"},
    {"label": "My plate", "say": "what's on my plate"},
    {"label": "Clear", "say": "clear the view"},
    {"label": "Look", "say": "activate camera mode"},
    {"label": "Music", "say": "music controls"},     # 3.0: the floating music player (VirtualDesk.tsx)
]


def _clean(text: Any) -> str:
    return " ".join(str(text or "").replace("\u201c", "").replace("\u201d", "").split()).strip(" \"'")


def label_for(say: str) -> str:
    """A short label from the words: "what's the weather" -> "What's the weather", cut at a word."""
    words = _clean(say)
    if len(words) > LABEL_MAX:
        words = words[:LABEL_MAX + 1].rsplit(" ", 1)[0] or words[:LABEL_MAX]
    return words[:1].upper() + words[1:]


def checked(items: Any) -> List[Dict[str, str]]:
    """The menu as it may be saved, or a ValueError saying what's wrong."""
    if not isinstance(items, list):
        raise ValueError("The menu is a list of choices.")
    if not items:
        raise ValueError("The menu needs at least one choice.")
    if len(items) > MAX_ITEMS:
        raise ValueError(f"The menu holds up to {MAX_ITEMS} choices, so they stay easy to reach.")
    menu: List[Dict[str, str]] = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each choice has a label and the words it says.")
        say = _clean(item.get("say"))
        label = _clean(item.get("label")) or label_for(say)
        if len(say) < 2:
            raise ValueError(f"“{label or 'A choice'}” needs the words it says.")
        if len(say) > SAY_MAX:
            raise ValueError(f"“{label}” says too much: up to {SAY_MAX} characters.")
        if len(label) > LABEL_MAX:
            raise ValueError(f"“{label}” is a long label: up to {LABEL_MAX} characters.")
        if label.lower() in seen:
            raise ValueError(f"There are two “{label}” choices.")
        seen.add(label.lower())
        menu.append({"label": label, "say": say})
    return menu


def onto_a_screen(x: int, y: int, screens: List[Dict[str, Any]]) -> Tuple[int, int]:
    """The point, or the nearest one on a screen: screens of different sizes leave gaps in the space round them."""
    best: Optional[Tuple[int, int, int]] = None
    for m in screens:
        nx = min(max(x, m["left"]), m["left"] + m["width"] - 1)
        ny = min(max(y, m["top"]), m["top"] + m["height"] - 1)
        far = (nx - x) ** 2 + (ny - y) ** 2
        if best is None or far < best[0]:
            best = (far, nx, ny)
    return (best[1], best[2]) if best is not None else (x, y)


class Desk:
    def __init__(self, services: Dict[str, Any]):
        self.services = services
        self.everywhere = False                                # the hand as the real mouse: off after a restart
        self.mouse_screen = ""                                 # the screen that asked: only that one is the mouse
        self._placed: Optional[Tuple[int, int]] = None          # where the hand last put the pointer
        self._screens: Tuple[float, List[Dict[str, Any]]] = (0.0, [])

    # -- the menu ------------------------------------------------------------------------------------------
    def menu(self) -> List[Dict[str, str]]:
        store = self.services.get("settings_store")
        saved = store.get_cached(SETTING, {}) if store is not None else {}
        try:
            return checked((saved or {}).get("menu")) if isinstance(saved, dict) and saved.get("menu") else \
                [dict(item) for item in DEFAULT_MENU]
        except ValueError:
            return [dict(item) for item in DEFAULT_MENU]

    async def set_menu(self, items: Any, actor: str = "owner") -> List[Dict[str, str]]:
        menu = checked(items)
        store = self.services.get("settings_store")
        if store is None:
            raise ValueError("Settings can't be saved right now.")
        saved = store.get_cached(SETTING, {}) or {}
        await store.set(SETTING, {**(saved if isinstance(saved, dict) else {}), "menu": menu}, actor=actor)
        bus.publish("desk.menu", {"menu": menu}, source="desk")
        await self._record("desk.menu", {"labels": [item["label"] for item in menu]})
        return menu

    def find(self, words: str) -> Optional[Dict[str, str]]:
        said = _clean(words).lower()
        bare = re.sub(r"^(?:the|my)\s+", "", said)          # "the weather", but "my plate" is a label as it is
        for wanted in (said, bare):
            for item in self.menu():
                if wanted in (item["label"].lower(), item["say"].lower()):
                    return item
        return None

    async def add(self, say: str, label: str = "") -> Dict[str, Any]:
        menu = self.menu()
        item = {"label": _clean(label) or label_for(say), "say": _clean(say)}
        if len(menu) >= MAX_ITEMS:
            raise ValueError(f"The desk menu is full ({MAX_ITEMS} choices). Take one off first.")
        menu = await self.set_menu(menu + [item])
        return {"item": menu[-1], "menu": menu}

    async def remove(self, words: str) -> Dict[str, Any]:
        item = self.find(words)
        if item is None:
            raise ValueError(f"“{_clean(words)}” isn't on the desk menu.")
        menu = [i for i in self.menu() if i["label"] != item["label"]]
        if not menu:
            raise ValueError("That's the last choice on the menu: the desk needs at least one.")
        return {"item": item, "menu": await self.set_menu(menu)}

    async def reset(self) -> List[Dict[str, str]]:
        return await self.set_menu([dict(item) for item in DEFAULT_MENU])

    # -- on and off ----------------------------------------------------------------------------------------
    def allowed(self) -> bool:
        permissions = self.services.get("permissions")
        return permissions is None or permissions.allowed("camera.view")

    async def turn(self, on: bool, via: str = "") -> Dict[str, Any]:
        if on and not self.allowed():
            return {"ok": False, "message": "The virtual desk uses the camera, and “Camera mode” is off in "
                                            "Permissions. Turn it on there if you want it."}
        bus.publish("desk.mode", {"on": bool(on)}, source="desk")
        if not on and self.everywhere:                          # the desk off: the hand isn't the mouse either
            self.everywhere = False
            self.mouse_screen = ""
            self._placed = None
            bus.publish("desk.mouse", {"everywhere": False}, source="desk")
        await self._record("desk.on" if on else "desk.off", {"via": via})
        if on:
            return {"ok": True, "on": True, "message": "The virtual desk is on: close your hand to open your menu, and move "
                    "your hand onto a choice. Over a button, closing your hand clicks it. The camera is only looked at on "
                    "this PC; click the sign to stop."}
        return {"ok": True, "on": False, "message": "The virtual desk is off, and the camera's let go."}

    # -- 3.0 the hand as the mouse, in every app ---------------------------------------------------------------------
    def mouse_allowed(self) -> bool:
        permissions = self.services.get("permissions")
        return permissions is None or (permissions.allowed("camera.view") and permissions.allowed(MOUSE_PERMISSION))

    async def set_everywhere(self, on: bool, via: str = "", screen: str = "") -> Dict[str, Any]:
        if on and not self.mouse_allowed():
            return {"ok": False, "message": "Using your hand as the mouse needs “Camera mode” and “Remote control” "
                                            "on in Permissions. Turn them on there if you want it."}
        self.everywhere = bool(on)
        self.mouse_screen = (screen or "") if on else ""
        self._placed = None
        if on:
            bus.publish("desk.mode", {"on": True}, source="desk")
        bus.publish("desk.mouse", {"everywhere": self.everywhere,
                                    **({"screen": self.mouse_screen} if self.mouse_screen else {})}, source="desk")
        await self._record("desk.mouse.on" if on else "desk.mouse.off", {"via": via})
        if on:
            return {"ok": True, "on": True, "everywhere": True, "message": "Your hand is the mouse now, in every "
                    "app: hold up an open hand to start, move it to move the pointer, and close it to click. Touching "
                    "the real mouse takes it back. Say “stop using my hand as the mouse” to stop."}
        return {"ok": True, "everywhere": False, "message": "Your hand isn't the mouse any more. The desk is still on "
                                                            "for the JARVIS screen."}

    def _monitors(self, desktop: Any) -> List[Dict[str, Any]]:
        now = time.monotonic()
        if now - self._screens[0] > 5 or not self._screens[1]:
            self._screens = (now, list(desktop.monitors()))
        return self._screens[1]

    async def pointer(self, x: float, y: float, click: bool = False, engage: bool = False,
                      desktop: Any = None, screen: str = "") -> Dict[str, Any]:
        """The hand's place (0..1 of all the screens together): the real pointer goes there, and clicks if asked.
        Nothing moves unless the hand mouse is on; after the real mouse is moved by hand it waits for the screen to
        start again (`engage`: an open hand held up)."""
        if not self.everywhere:
            return {"ok": False, "off": True, "message": "Your hand isn't the mouse right now."}
        if self.mouse_screen and screen != self.mouse_screen:
            return {"ok": False, "elsewhere": True, "message": "Another JARVIS screen is the mouse."}
        if desktop is None:
            from ..remote import desktop
        screens = self._monitors(desktop)
        if screens:
            left, top = min(m["left"] for m in screens), min(m["top"] for m in screens)
            right = max(m["left"] + m["width"] for m in screens)
            bottom = max(m["top"] + m["height"] for m in screens)
        else:
            left, top, right, bottom = desktop.screen_bounds()
        px = int(left + max(0.0, min(float(x), 1.0)) * (right - left - 1))
        py = int(top + max(0.0, min(float(y), 1.0)) * (bottom - top - 1))
        px, py = onto_a_screen(px, py, screens)
        if engage:
            self._placed = None
        elif self._placed is None:
            return {"ok": True, "paused": True}
        else:
            cx, cy = desktop.cursor()
            if abs(cx - self._placed[0]) > MOVED_PX or abs(cy - self._placed[1]) > MOVED_PX:
                self._placed = None                             # moved by hand: the mouse is the owner's again
                return {"ok": True, "paused": True}
        try:
            if click:
                desktop.click(px, py)
            else:
                desktop.move(px, py)
        except Exception as exc:
            return {"ok": False, "message": str(exc)}
        self._placed = (px, py)
        if click:
            await self._record("desk.click", {"x": px, "y": py})
        return {"ok": True, "x": px, "y": py}

    async def _record(self, event: str, detail: Dict[str, Any]) -> None:
        audit = self.services.get("audit")
        if audit is None:
            return
        try:
            await audit.record(event, subject="desk", detail=detail)
        except Exception:
            logger.debug("couldn't write %s to the audit log", event, exc_info=True)
