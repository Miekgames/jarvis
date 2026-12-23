"""3.0 (the owner's list 81): room memory and the lost-item finder, by voice (services/room_memory.py).

"Where are my keys?", "have you seen my wallet?", "where did I leave my glasses?" -- answered from what camera mode
has seen, with the picture and the thing marked on the PC's screen. Only taken here when camera mode is on or the
thing is in a kept picture; otherwise these go to the AI as before (it may remember "I put my passport in the
drawer"), which can still ask the finder.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from ...services.dictation import NOT_OWNER, owner_speaking
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?|so|um)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis|thanks|thank\s+you|again|anywhere|today|at\s+all))+$", re.I)
_ITEM = r"(?P<item>[a-z][a-z' -]{1,30}?)"
_FIND = re.compile(
    r"(?:where\s+(?:are|is|'re|'s)|where'?s|where\s+did\s+i\s+(?:leave|put|drop|set\s+down)|have\s+you\s+seen|"
    r"did\s+you\s+see|(?:help\s+me\s+)?find|i\s+can'?t\s+find|i\s+lost|i'?ve\s+lost|i\s+don'?t\s+know\s+where\s+i\s+"
    r"(?:left|put))\s+my\s+" + _ITEM + r"(?:\s+(?:is|are|went|at))?", re.I)
# Things that aren't lying about the room: other parts of JARVIS answer these.
_NOT_THINGS = re.compile(
    r"\b(?:files?|documents?|docs?|pdfs?|folders?|downloads?|photos?|pictures?|screenshots?|videos?|songs?|music|"
    r"playlists?|notes?|reminders?|emails?|mail|messages?|texts?|passwords?|accounts?|orders?|packages?|parcels?|"
    r"deliver(?:y|ies)|money|refunds?|flights?|tickets?|friends?|family|kids?|wife|husband|mom|dad|car|location|"
    r"place|way|drafts?|resume|cv|spreadsheets?|presentations?|homework|essay|work|code|repo|project|settings?|"
    r"cursor|window|tab|tabs|game|games|save)\b", re.I)
_ON = re.compile(r"(?:turn|switch)\s+on\s+(?:the\s+)?room\s+memory|enable\s+room\s+memory|remember\s+(?:my|the)\s+room|"
                 r"keep\s+track\s+of\s+(?:my|the)\s+(?:room|stuff|things)", re.I)
_OFF = re.compile(r"(?:turn|switch)\s+off\s+(?:the\s+)?room\s+memory|disable\s+room\s+memory|"
                  r"stop\s+remembering\s+(?:my|the)\s+room", re.I)
_FORGET = re.compile(r"forget\s+(?:what\s+you\s+saw\s+(?:in\s+)?)?(?:my|the)\s+room|delete\s+(?:the\s+|my\s+)?room\s+"
                     r"(?:pictures|photos|memory)|clear\s+(?:the\s+)?room\s+memory", re.I)
_STATUS = re.compile(r"is\s+room\s+memory\s+on|(?:what'?s|what\s+is)\s+(?:in\s+)?room\s+memory|room\s+memory\s+status",
                     re.I)
_REMEMBER = re.compile(r"remember\s+(?:where\s+(?:my|the)\s+.{2,30}?\s+(?:is|are)|where\s+i\s+(?:put|left)\s+.{2,30}|"
                       r"this\s+(?:room|spot|place)|what'?s\s+here|what\s+you\s+see)", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("’", "'").split()).strip().rstrip("?!.").strip()
    return _TAIL.sub("", _LEAD.sub("", said, count=1)).strip(" ,")


def _camera_on(camera: Any) -> bool:
    return bool(camera is not None and getattr(camera, "on", False))


def room_said(message: str, room: Any = None, camera: Any = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The room phrases, at once (tools/assist_phrases.py). The finder only while it has something to go on."""
    said = _said(message)
    if not said or room is None:
        return None
    for pattern, action in ((_OFF, "off"), (_FORGET, "forget"), (_STATUS, "status"), (_ON, "on")):
        if pattern.fullmatch(said):
            return "room_memory", {"action": action}
    # "Remember where I put my keys" is the memory's, unless there's a camera to look through.
    if _camera_on(camera) and _REMEMBER.fullmatch(said):
        return "room_memory", {"action": "remember"}
    found = _FIND.fullmatch(said)
    if found and not _NOT_THINGS.search(found.group("item")):
        item = found.group("item").strip()
        # Only when there's something to go on: in view, or seen in a kept picture. Otherwise the AI answers as
        # before (it may know "the spare key is under the blue pot"), and can still ask the finder itself.
        if _camera_on(camera) or room.find(item).get("found"):
            return "find_item", {"item": item}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "room_memory",
        "Room memory: while camera mode is on, keep a still now and then (on this PC only) so lost things can be "
        "found later. action: on, off, forget (delete every kept picture), status, remember (keep the still in "
        "view now).",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["on", "off", "forget", "status", "remember"]}},
         "required": ["action"]},
        permission="camera.view",
        category="room memory camera remember room lost things pictures",
    )
    async def room_memory(ctx, action: str = "status"):
        room = ctx.get("room_memory")
        if room is None:
            return fail("Room memory isn't available here.")
        if action == "status":
            state = room.status()
            if not state["on"]:
                return ok(state, "Room memory is off." + (f" {state['pictures']} pictures are still kept."
                                                          if state["pictures"] else ""))
            return ok(state, f"Room memory is on: {state['pictures']} pictures from the last {state['keep_days']} "
                             "days, all on this PC.")
        if not owner_speaking():
            return fail("Only you can change room memory, at the PC or from your own phone.")
        if action == "on":
            state = await room.set_on(True)
            camera = ctx.get("camera")
            note = "" if _camera_on(camera) else " It works while camera mode is on."
            return ok(state, f"Room memory on. While camera mode is on, I'll keep a picture every "
                             f"{state['every_min']} minutes, and when something new comes into view, so I can tell "
                             f"you where things are. They stay on this PC for {state['keep_days']} days.{note}")
        if action == "off":
            state = await room.set_on(False)
            kept = state["pictures"]
            return ok(state, "Room memory off." + (
                f" The {kept} picture{'s' if kept != 1 else ''} already kept stay until they're {state['keep_days']} "
                "days old; say “forget my room” to delete them now." if kept else ""))
        if action == "forget":
            gone = room.forget()
            if ctx.get("audit") is not None:
                await ctx.get("audit").record("room.forget", f"{gone} pictures")
            return ok({"deleted": gone}, f"Done: {gone} room picture{'s' if gone != 1 else ''} deleted."
                      if gone else "There weren't any room pictures to delete.")
        kept = room.remember_now()
        if not kept["ok"]:
            if kept.get("why") == "nothing":
                return fail("I can't make out anything in view right now to remember.")
            return fail("Camera mode is off, so there's nothing in view to remember. Turn it on, show me, and ask "
                        "again.")
        return ok(kept, "Got it, I'll remember this: " + ", ".join(kept["things"][:5]) + ".")

    @registry.add(
        "find_item",
        "Where a thing in the room was last seen (keys, wallet, glasses, phone...), from camera mode and room memory: "
        "in view now, else the newest kept picture with it, shown with the thing marked.",
        {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]},
        permission="camera.view",
        category="find lost item where are my keys wallet glasses room memory camera seen",
    )
    async def find_item(ctx, item: str = ""):
        from ...security import context as security_context

        item = " ".join(str(item or "").split()).strip(" .?!")
        room = ctx.get("room_memory")
        if room is None:
            return fail("Room memory isn't available here.")
        if not item:
            return fail("What are you looking for?")
        request = security_context.current() or {}
        if str(request.get("source") or "text") in NOT_OWNER:
            return fail("I only tell you where things are in your room, not others.")
        camera = ctx.get("camera")
        in_view = list(getattr(camera, "in_view", []) or []) if _camera_on(camera) else []
        found = room.find(item, in_view)
        said = room.say(item, found, _camera_on(camera))
        if found.get("found") and found.get("now") and camera is not None:
            try:
                camera._highlight({"name": found["name"], "box": found["box"], "rough": found["rough"]}, item)
            except Exception:
                pass
        elif found.get("found"):
            # The picture only on the PC's own screen; elsewhere, the words alone.
            at_pc = security_context.is_local()
            bus.publish("room.found", {"item": item, "name": found["name"], "where": found.get("where", ""),
                                       "when": found["when"], "box": found["box"], "rough": found["rough"],
                                       "file": found["file"] if at_pc else ""}, source="room")
            if not at_pc:
                said += " The picture is on the PC."
        return ok(found, said)


__all__ = ["register", "room_said"]
