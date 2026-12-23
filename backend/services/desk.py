"""The virtual desk (3.0, idea 53; its own button on a PC's top bar, beside camera mode's).

From the owner's v3 list: the camera tracks hands but does nothing until a pinch. Then a circle menu opens round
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
* **The owner's menu.** Up to MAX_ITEMS choices, each a short label and the words it says: anything JARVIS
  understands, routines included. A choice is the same as saying it, so whatever asks first still asks.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from ..core.events import bus

logger = logging.getLogger("jarvis.desk")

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


class Desk:
    def __init__(self, services: Dict[str, Any]):
        self.services = services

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
        await self._record("desk.on" if on else "desk.off", {"via": via})
        if on:
            return {"ok": True, "on": True, "message": "The virtual desk is on: pinch to open your menu, and move "
                    "your hand onto a choice. The camera is only looked at on this PC; click the sign to stop."}
        return {"ok": True, "on": False, "message": "The virtual desk is off, and the camera's let go."}

    async def _record(self, event: str, detail: Dict[str, Any]) -> None:
        audit = self.services.get("audit")
        if audit is None:
            return
        try:
            await audit.record(event, subject="desk", detail=detail)
        except Exception:
            logger.debug("couldn't write %s to the audit log", event, exc_info=True)
