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
# 3.0: the hand as the PC's real mouse, in every app. Said however it comes out (the owner, 2026-12-24, "use the hand
# tracking as my cursor" went to the model, which came back empty): the hand, the hand tracking or the fingers, as the
# mouse, the cursor or the pointer.
_HANDS = r"(?:my\s+hands?|my\s+fingers?|(?:the\s+|my\s+)?hand\s+track(?:ing|er))"
_POINTER = r"(?:the\s+|a\s+|my\s+)?(?:mouse(?:\s+(?:pointer|cursor))?|cursor|pointer)"
_EVERYWHERE = r"(?:\s+(?:everywhere|in\s+every\s+app|on\s+(?:my|the)\s+(?:pc|computer|screen)))?"
_MOUSE_ON = re.compile(r"(?:use|make|turn|set\s+up)\s+" + _HANDS + r"\s+(?:as|into|for|like)?\s*" + _POINTER + _EVERYWHERE +
                       r"|(?:turn\s+on|switch\s+on|start|enable|activate)\s+(?:the\s+)?hand\s+(?:mouse|cursor|pointer)"
                       r"|hand\s+(?:mouse|cursor|pointer)\s+on"
                       r"|(?:let\s+me\s+)?(?:control|move|use)\s+(?:my|the)\s+(?:pc|computer|mouse|cursor|pointer)\s+"
                       r"(?:with|using)\s+" + _HANDS + _EVERYWHERE +
                       r"|control\s+(?:everything|all\s+my\s+apps|my\s+apps)\s+with\s+my\s+hands?", re.I)
_MOUSE_OFF = re.compile(r"stop\s+using\s+" + _HANDS + r"\s+(?:as|for)\s+" + _POINTER +
                        r"|(?:turn\s+off|switch\s+off|stop|disable|deactivate)\s+(?:the\s+)?hand\s+(?:mouse|cursor|pointer)"
                        r"|hand\s+(?:mouse|cursor|pointer)\s+off"
                        r"|stop\s+(?:controlling|moving)\s+(?:my|the)\s+(?:pc|computer|mouse|cursor|pointer)\s+with\s+" + _HANDS,
                        re.I)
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
    if _MOUSE_OFF.fullmatch(said):
        return "desk_mode", {"on": False, "everywhere": False}
    if _MOUSE_ON.fullmatch(said):
        return "desk_mode", {"on": True, "everywhere": True}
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


def _asking_screen(ctx) -> str:
    """The screen that asked (said out loud: the newest one on this PC), so only that one becomes the mouse."""
    from ...security import context as security_context

    asked = security_context.screen()
    pick = getattr(ctx.get("hub"), "pick_screen", None)
    return (pick(asked) or "") if callable(pick) else asked


def _menu_words(menu) -> str:
    return "; ".join(f"**{item['label']}** (“{item['say']}”)" for item in menu)


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "desk_mode",
        "Turn the virtual desk on or off on the PC's screen: the camera watches for a closed hand, which opens a circle "
        "menu of the owner's choices round the hand. Use for 'turn on the virtual desk', 'stop watching my hands'. With "
        "everywhere, the hand is the PC's real mouse in every app: 'use my hand as the mouse', 'stop using my hand as the "
        "mouse'.",
        {"type": "object", "properties": {
            "on": {"type": "boolean"},
            "everywhere": {"type": "boolean", "description": "true: the hand is the PC's real mouse in every app; "
                                                            "false: back to the JARVIS screen only"},
        }, "required": ["on"]},
        permission="camera.view",
        category="camera",
    )
    async def desk_mode(ctx, on: bool = True, everywhere: Optional[bool] = None):
        desk = ctx.get("desk")
        if desk is None:
            return fail("The virtual desk isn't available in this copy.")
        if on:
            from .ui_tools import _screens

            hub = ctx.get("hub")
            if hub is not None and _screens(hub) == 0:
                return fail("The virtual desk needs the JARVIS screen open on the PC: the camera is the screen's.")
        if everywhere is not None:
            result = await desk.set_everywhere(bool(on and everywhere), via="said", screen=_asking_screen(ctx))
        else:
            result = await desk.turn(on, via="said")
        return ok({"on": result.get("on"), "everywhere": result.get("everywhere")}, result["message"]) \
            if result.get("ok") else fail(result["message"])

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
