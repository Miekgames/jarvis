"""Window layouts (3.0, the owner's list 33): "put Chrome on the left", "VS Code and Chrome side by side",
"move Spotify to my other screen", "save this layout as coding", "set up my coding layout", "put them back".
The moving itself is services/window_layouts.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_SPOT = (r"(?P<spot>top[\s-]?left|top[\s-]?right|bottom[\s-]?left|bottom[\s-]?right|left\s+two[\s-]thirds|right\s+two[\s-]thirds"
         r"|left\s+third|right\s+third|middle\s+third|left|right|top|bottom|middle|cent(?:er|re)|full\s*screen)")
_SCREEN = r"(?P<screen>(?:my|the)\s+(?:other|second|2nd|main|first|primary|left|right|\d)\s+(?:screen|monitor|display))"
_SNAP = re.compile(r"(?:put|move|snap|stick|throw|drag|send)\s+(?P<app>.+?)\s+(?:to|on|onto|in|into|at)\s+(?:the\s+)?" + _SPOT
                   + r"(?:\s+(?:half|side|corner|of\s+(?:the|my)\s+screen))?(?:\s+(?:of|on)\s+" + _SCREEN + r")?", re.I)
_ELSEWHERE = re.compile(r"(?:put|move|send|throw|drag)\s+(?P<app>.+?)\s+(?:to|on|onto)\s+" + _SCREEN, re.I)
_SIDE = re.compile(r"(?:put\s+)?(?P<a>.+?)\s+and\s+(?P<b>.+?)\s+side\s+by\s+side"
                   r"|(?:put\s+)?side\s+by\s+side\s+(?P<a2>.+?)\s+and\s+(?P<b2>.+?)"
                   r"|split\s+(?:the\s+|my\s+)?screen\s+(?:between\s+)?(?P<a3>.+?)\s+and\s+(?P<b3>.+?)", re.I)
_SAVE = re.compile(r"(?:save|remember|keep)\s+(?:this|my|the)?\s*(?:window\s+)?(?:layout|setup|windows|window\s+setup)\s+as\s+"
                   r"(?:my\s+|the\s+)?(?P<name>.+?)(?:\s+(?:layout|setup))?"
                   r"|(?:save|remember)\s+this\s+as\s+(?:my\s+|the\s+)?(?P<name2>.+?)\s+(?:layout|setup)", re.I)
_RESTORE = re.compile(r"(?:set\s*up|load|restore|open|switch\s+to|go\s+to|bring\s+(?:up|back)|use|do)\s+(?:my|the)\s+"
                      r"(?P<name>.+?)\s+(?:window\s+)?(?:layout|setup|windows)", re.I)
_LIST = re.compile(r"(?:what|which)\s+(?:window\s+)?layouts\s+do\s+i\s+have|(?:list|show)\s+(?:me\s+)?my\s+(?:window\s+)?layouts"
                   r"|my\s+(?:window\s+)?layouts", re.I)
_DELETE = re.compile(r"(?:delete|remove|forget)\s+(?:my|the)\s+(?P<name>.+?)\s+(?:window\s+)?layout", re.I)
_BACK = re.compile(r"put\s+(?:them|those|the\s+windows?|that\s+window|my\s+windows|everything)\s+back(?:\s+(?:where\s+(?:they|it)\s+(?:were|was)))?"
                   r"|undo\s+(?:that\s+|the\s+)?(?:window\s+(?:move|layout)|layout)", re.I)
# The cards on JARVIS's own screen move by their own words ("move the clock to the left").
_WIDGETS = re.compile(r"^(?:the\s+|my\s+|that\s+)?(?:checklist|clock|countdowns?|counter|due|event|music|note|notes|page|stats|"
                      r"timers?|weather|widget|card|calendar)(?:\s+(?:widget|card))?$|\b(?:widget|card)\b", re.I)


def _spot(word: str) -> str:
    word = re.sub(r"[\s-]+", "-", (word or "").lower())
    return {"middle": "center", "centre": "center", "fullscreen": "full", "full-screen": "full",
            "topleft": "top-left", "topright": "top-right", "bottomleft": "bottom-left",
            "bottomright": "bottom-right"}.get(word, word)


def _app(text: str) -> str:
    return " ".join((text or "").split()).strip(" ,.'\"")


_PRONOUN = re.compile(r"(?:it|this|that|them|these|those|this\s+window|that\s+window|this\s+one|that\s+one)", re.I)


def layout_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)
    said = re.sub(r",?\s+(?:please|jarvis|for\s+me)$", "", said, flags=re.I)
    if not said:
        return None
    if _BACK.fullmatch(said):
        return "windows_put_back", {}
    if _LIST.fullmatch(said):
        return "window_layout", {"action": "list"}
    found = _SAVE.fullmatch(said)
    if found:
        return "window_layout", {"action": "save", "name": _app(found.group("name") or found.group("name2"))}
    found = _DELETE.fullmatch(said)
    if found:
        return "window_layout", {"action": "delete", "name": _app(found.group("name"))}
    found = _RESTORE.fullmatch(said)
    if found and not _WIDGETS.search(found.group("name")):
        return "window_layout", {"action": "restore", "name": _app(found.group("name"))}
    found = _SIDE.fullmatch(said)
    if found:
        first = _app(found.group("a") or found.group("a2") or found.group("a3"))
        second = _app(found.group("b") or found.group("b2") or found.group("b3"))
        if first and second and not (_WIDGETS.search(first) or _WIDGETS.search(second)):
            return "side_by_side", {"first": first, "second": second}
    found = _SNAP.fullmatch(said)
    if found and not _WIDGETS.search(found.group("app")) and not _PRONOUN.fullmatch(_app(found.group("app"))):
        return "snap_window", {"app": _app(found.group("app")), "spot": _spot(found.group("spot")),
                               "screen": (found.group("screen") or "").lower()}
    found = _ELSEWHERE.fullmatch(said)
    if found and not _WIDGETS.search(found.group("app")) and not _PRONOUN.fullmatch(_app(found.group("app"))):
        return "snap_window", {"app": _app(found.group("app")), "spot": "", "screen": found.group("screen").lower()}
    return None


def register(registry: ToolRegistry) -> None:
    from ...services.window_layouts import SAY_SPOT, SPOTS

    def _layouts(ctx):
        return ctx.get("window_layouts")

    @registry.add(
        "snap_window",
        "Move an app's window to part of the screen: left or right half, top or bottom, a corner, a third, two "
        "thirds, the middle, or full screen; or onto another screen (spot empty, screen 'my other screen'). "
        "'put Chrome on the left', 'Spotify in the top right corner', 'move Discord to my other screen'.",
        {"type": "object", "properties": {
            "app": {"type": "string"},
            "spot": {"type": "string", "enum": [""] + list(SPOTS)},
            "screen": {"type": "string", "description": "'my other screen', 'screen 2'; empty for the one it's on"},
        }, "required": ["app"]},
        permission="system.control",
        risk=Risk.LOW,
        category="window windows move snap layout left right half screen monitor",
    )
    async def snap_window(ctx, app: str, spot: str = "", screen: str = ""):
        layouts = _layouts(ctx)
        if layouts is None:
            return fail("Moving windows isn't available here.")
        try:
            done = await layouts.snap(app, spot, screen)
        except (LookupError, ValueError, RuntimeError) as exc:
            return fail(str(exc))
        if not done["spot"]:
            return ok(done, f"{done['app']} is on screen {done['screen']}. Say “put the window back” to undo.")
        on = f" on screen {done['screen']}" if done["screens"] > 1 and screen else ""
        return ok(done, f"{done['app']} is {SAY_SPOT.get(done['spot'], '')}{on}. Say “put the window back” to undo.")

    @registry.add(
        "side_by_side",
        "Two app windows side by side, the first on the left half and the second on the right: 'VS Code and "
        "Chrome side by side', 'split the screen between Word and Edge'.",
        {"type": "object", "properties": {"first": {"type": "string"}, "second": {"type": "string"}},
         "required": ["first", "second"]},
        permission="system.control",
        risk=Risk.LOW,
        category="window windows side by side split screen layout",
    )
    async def side_by_side(ctx, first: str, second: str):
        layouts = _layouts(ctx)
        if layouts is None:
            return fail("Moving windows isn't available here.")
        try:
            done = await layouts.side_by_side(first, second)
        except (LookupError, RuntimeError) as exc:
            return fail(str(exc))
        return ok(done, f"{done['left']} on the left, {done['right']} on the right. Say “put them back” to undo.")

    @registry.add(
        "window_layout",
        "The owner's saved window layouts: 'save' where every app window is now under a name ('save this layout "
        "as coding'); 'restore' puts them back there, opening apps that aren't open ('set up my coding layout'); "
        "'list'; 'delete'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["save", "restore", "list", "delete"]},
            "name": {"type": "string"},
        }, "required": ["action"]},
        permission="system.control",
        risk=Risk.LOW,
        category="window windows layout setup save restore arrange",
        timeout=60.0,
    )
    async def window_layout(ctx, action: str = "list", name: str = ""):
        layouts = _layouts(ctx)
        if layouts is None:
            return fail("Moving windows isn't available here.")
        try:
            if action == "save":
                saved = await layouts.save(name)
                apps = list(dict.fromkeys(_name(w["app"]) for w in saved["windows"]))
                return ok(saved, f"Saved your {saved['name']} layout: {_list(apps)}. Say “set up my {saved['name']} "
                                 "layout” to put them back like this.")
            if action == "restore":
                done = await layouts.restore(name)
                if not done["placed"]:
                    return fail(f"None of the apps in your {done['name']} layout could be opened: "
                                f"{_list(done['missing'])}.")
                said = [f"Your {done['name']} layout is set up: " + _list(
                    [f"{p['app']} {SAY_SPOT.get(p['spot'], '')}".strip() for p in done["placed"]]) + "."]
                if done["opened"]:
                    said.append(f"I opened {_list(done['opened'])}.")
                if done["missing"]:
                    said.append(f"{_list(done['missing'])} didn't open in time, so {'its' if len(done['missing']) == 1 else 'their'} "
                                "spot is empty.")
                said.append("Say “put them back” to undo.")
                return ok(done, " ".join(said))
            if action == "delete":
                if await layouts.delete(name):
                    return ok({"deleted": name}, f"Deleted your {name} layout.")
                return fail(f"There's no layout called “{name}”.")
            saved = await layouts.all()
            if not saved:
                return ok({"layouts": []}, "No saved layouts yet. Arrange your windows, then say “save this layout as "
                                           "coding” (or any name).")
            return ok({"layouts": sorted(saved)}, "Your layouts: " + _list(sorted(saved)) + ".")
        except (LookupError, ValueError, RuntimeError) as exc:
            return fail(str(exc))

    @registry.add(
        "windows_put_back",
        "Undo the last window move or layout: every window back where it was. 'put them back', 'undo that layout'.",
        {"type": "object", "properties": {}},
        permission="system.control",
        risk=Risk.LOW,
        category="window windows undo put back layout",
    )
    async def windows_put_back(ctx):
        layouts = _layouts(ctx)
        if layouts is None:
            return fail("Moving windows isn't available here.")
        moved = await layouts.put_back()
        return ok({"moved": moved}, f"Put {moved} window{'s' if moved != 1 else ''} back." if moved
                  else "There's nothing to put back.")


def _name(process: str) -> str:
    from ...services.window_layouts import app_name

    return app_name(process)


def _list(items) -> str:
    items = [str(i) for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]
