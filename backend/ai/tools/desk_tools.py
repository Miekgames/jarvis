"""The virtual desk said (3.0): "turn on the virtual desk", "stop watching my hands", "what's on my desk menu?",
"add play my study playlist to my desk menu", "take weather off my desk menu".

The hand tracking itself is on the PC's screen (services/desk.py says how); these turn it on and off and change
the menu.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_DESK = r"(?:the\s+|my\s+)?(?:virtual\s+desk|desk\s+mode|hand\s+tracking)"
_ON = re.compile(r"(?:(?:please\s+)?(?:turn\s+on|switch\s+on|start|activate|open|enable)\s+" + _DESK +
                 r"|" + _DESK + r"\s+on|watch\s+(?:for\s+)?my\s+hands?)(?:\s+please)?", re.I)
_OFF = re.compile(r"(?:(?:please\s+)?(?:turn\s+off|switch\s+off|stop|close|end|exit|disable)\s+" + _DESK +
                  r"|" + _DESK + r"\s+off|stop\s+watching\s+(?:for\s+)?my\s+hands?)(?:\s+please)?", re.I)
_MENU = r"(?:virtual\s+)?desk\s+menu"
_LIST = re.compile(r"(?:what(?:'s|\s+is|\s+are)\s+(?:in|on)\s+my\s+" + _MENU + r"|show\s+(?:me\s+)?my\s+" + _MENU +
                   r"|(?:my\s+)?" + _MENU + r")", re.I)
_ADD = re.compile(r"(?:add|put)\s+[\"“]?(?P<say>.{2,120}?)[\"”]?\s+(?:to|on|in|into)\s+my\s+" + _MENU +
                  r"(?:\s+(?:as|called)\s+[\"“]?(?P<label>.{1,24}?)[\"”]?)?", re.I)
_REMOVE = re.compile(r"(?:take|remove|drop)\s+[\"“]?(?P<label>.{1,60}?)[\"”]?\s+(?:off|from|out\s+of)\s+my\s+" +
                     _MENU, re.I)
_RESET = re.compile(r"(?:reset|put\s+back)\s+my\s+" + _MENU + r"|put\s+(?:back\s+)?the\s+usual\s+(?:ones\s+)?"
                    r"(?:back\s+)?on\s+my\s+" + _MENU, re.I)


def desk_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    if _OFF.fullmatch(said):
        return "desk_mode", {"on": False}
    if _ON.fullmatch(said):
        return "desk_mode", {"on": True}
    if _LIST.fullmatch(said):
        return "desk_menu", {}
    if _RESET.fullmatch(said):
        return "desk_menu_reset", {}
    found = _ADD.fullmatch(said)
    if found:
        args = {"say": found.group("say").strip()}
        if found.group("label"):
            args["label"] = found.group("label").strip()
        return "desk_menu_add", args
    found = _REMOVE.fullmatch(said)
    if found:
        return "desk_menu_remove", {"label": found.group("label").strip()}
    return None


def _menu_words(menu) -> str:
    return "; ".join(f"**{item['label']}** (“{item['say']}”)" for item in menu)


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "desk_mode",
        "Turn the virtual desk on or off on the PC's screen: the camera watches for a pinch, which opens a circle "
        "menu of the owner's choices round the hand. Use for 'turn on the virtual desk', 'stop watching my hands'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        permission="camera.view",
        category="camera",
    )
    async def desk_mode(ctx, on: bool = True):
        desk = ctx.get("desk")
        if desk is None:
            return fail("The virtual desk isn't available in this copy.")
        if on:
            from .ui_tools import _screens

            hub = ctx.get("hub")
            if hub is not None and _screens(hub) == 0:
                return fail("The virtual desk needs the JARVIS screen open on the PC: the camera is the screen's.")
        result = await desk.turn(on, via="said")
        return ok({"on": result.get("on")}, result["message"]) if result.get("ok") else fail(result["message"])

    @registry.add(
        "desk_menu",
        "What's on the virtual desk's circle menu: each choice's label and the words it says.",
        {"type": "object", "properties": {}},
        category="camera",
    )
    async def desk_menu(ctx):
        desk = ctx.get("desk")
        if desk is None:
            return fail("The virtual desk isn't available in this copy.")
        menu = desk.menu()
        return ok({"menu": menu}, f"Your desk menu: {_menu_words(menu)}. “Add … to my desk menu” or “take … off "
                                  "my desk menu” changes it, and so does Settings.")

    @registry.add(
        "desk_menu_add",
        "Add a choice to the virtual desk's circle menu. say is the words it says when picked (anything JARVIS "
        "understands); label is the short name on the menu (optional).",
        {"type": "object", "properties": {"say": {"type": "string"}, "label": {"type": "string"}},
         "required": ["say"]},
        category="camera",
    )
    async def desk_menu_add(ctx, say: str = "", label: str = ""):
        desk = ctx.get("desk")
        if desk is None:
            return fail("The virtual desk isn't available in this copy.")
        try:
            added = await desk.add(say, label)
        except ValueError as error:
            return fail(str(error))
        item = added["item"]
        return ok(added, f"Added **{item['label']}** to your desk menu: picking it says “{item['say']}”.")

    @registry.add(
        "desk_menu_remove",
        "Take a choice off the virtual desk's circle menu, by its label or its words.",
        {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]},
        category="camera",
    )
    async def desk_menu_remove(ctx, label: str = ""):
        desk = ctx.get("desk")
        if desk is None:
            return fail("The virtual desk isn't available in this copy.")
        try:
            removed = await desk.remove(label)
        except ValueError as error:
            return fail(str(error))
        return ok(removed, f"Took **{removed['item']['label']}** off your desk menu.")

    @registry.add(
        "desk_menu_reset",
        "Put the virtual desk's circle menu back to the usual choices.",
        {"type": "object", "properties": {}},
        category="camera",
    )
    async def desk_menu_reset(ctx):
        desk = ctx.get("desk")
        if desk is None:
            return fail("The virtual desk isn't available in this copy.")
        menu = await desk.reset()
        return ok({"menu": menu}, f"Your desk menu has the usual choices again: {_menu_words(menu)}.")
