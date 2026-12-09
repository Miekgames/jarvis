"""Driving directions and live navigation on the phone (services/directions.py).

"Directions to X" always asks where from first (the owner's rule): "from
here" means the asking device's GPS, anything else is a place to look up.
A route found here is sent to the screen that asked, which shows the map and
speaks each turn once the owner taps Start. Nothing about a route is stored.
"""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from ...core.events import bus
from ...services import directions as dirs
from .registry import ToolRegistry, fail, ok

# The question JARVIS asks; its answer is recognised by it.
WHERE_FROM = "Driving directions to"
_OPEN_EVENT = "directions.open"
_STOP_EVENT = "directions.stop"


def _service(ctx) -> dirs.DirectionsService:
    return ctx.get("directions") or dirs.shared()


def _screens(hub) -> int:
    count = getattr(hub, "client_count", None)
    return int(count() if callable(count) else count or 0)


def _source() -> str:
    try:
        from ...security import context as security_context

        return str((security_context.current() or {}).get("source") or "")
    except Exception:
        return ""


def where_from_question(destination: str) -> str:
    return (f"{WHERE_FROM} {destination}. Where are you starting from: here (this device's GPS), "
            "or another place?")


def _clean_place(text: str) -> str:
    place = " ".join((text or "").split()).strip(" .,!?;:\"'“”‘’")
    place = re.sub(r"\s+(?:please|now|right now|by car|driving|for me|thanks|thank you)$", "", place, flags=re.I)
    place = re.sub(r"^(?:the\s+address\s+)", "", place, flags=re.I)
    return place.strip(" .,!?;:")


_LEAD = (r"^(?:(?:hey|ok|okay)\s+)?(?:jarvis[,:]?\s+)?(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+)?"
         r"(?:please\s+)?")
_WANT = r"(?:(?:give|get|show|find|send)\s+me\s+|i\s+(?:need|want|would\s+like)\s+|get\s+|show\s+|find\s+|start\s+)?"
_ASK_TO = re.compile(_LEAD + _WANT + r"(?:the\s+|some\s+)?(?:driving\s+)?(?:directions|a\s+route|the\s+route|route)"
                     r"\s+(?:to|for)\s+(?P<to>.+)$", re.I)
_ASK_FROM_TO = re.compile(_LEAD + _WANT + r"(?:the\s+|some\s+)?(?:driving\s+)?(?:directions|a\s+route|the\s+route|route)"
                          r"\s+from\s+(?P<start>.+?)\s+to\s+(?P<to>.+)$", re.I)
_GO_TO = re.compile(_LEAD + r"(?:navigate(?:\s+me)?\s+to|(?:take|drive|route)\s+me\s+to|"
                    r"(?:start\s+|begin\s+)?navigation\s+to|navigate\s+me\s+to|how\s+do\s+i\s+drive\s+to)"
                    r"\s+(?P<to>.+)$", re.I)
_OPEN = re.compile(_LEAD + r"(?:open|show)(?:\s+me)?\s+(?:the\s+)?(?:directions|navigation|maps?|the\s+map)"
                   r"(?:\s+(?:panel|view|screen|page))?(?:\s+(?:please|now))?$", re.I)
_STOP = re.compile(_LEAD + r"(?:stop|end|cancel|exit|close|quit|finish)\s+(?:the\s+)?"
                   r"(?:navigation|navigating|directions|the\s+route|route\s+guidance|guidance)(?:\s+(?:please|now))?$", re.I)
_CANCEL = re.compile(r"^(?:no|nope|cancel|stop|never\s*mind|nevermind|forget\s+it|don'?t\s+bother|not\s+now|"
                     r"no\s+thanks|nothing)[.! ]*$", re.I)
# A reply to "where from?" that is clearly something else.
_NOT_A_PLACE = re.compile(r"^(?:what|why|how|who|when|which|is|are|do|does|did|can|could|would|will|should|"
                          r"tell|show|open|close|turn|set|remind|play|send|search|look|find|make|add|"
                          r"delete|remove|check|read|write|call|text)\b", re.I)
_VAGUE = {"it", "there", "that", "this", "them", "here", "somewhere", "anywhere"}
def _not_a_destination(place: str) -> bool:
    if not place or place.lower() in _VAGUE or re.search(r"[/\\<>{}=]", place):
        return True
    try:
        from .ui_tools import which_panel

        # "Take me to settings": a part of JARVIS, not a place.
        return which_panel(place, exact=True) is not None
    except Exception:
        return False


def _split_from(text: str) -> Tuple[str, str]:
    """'the airport from here' -> ('the airport', 'here')."""
    m = re.match(r"^(?P<to>.+?)\s+from\s+(?P<start>.+)$", text, re.I)
    if m:
        return m.group("to"), m.group("start")
    return text, ""


def phrase(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """What a plainly worded directions request asks for, or None."""
    said = " ".join((message or "").replace("’", "'").split()).strip()
    if not said or "\n" in said or len(said) > 240:
        return None
    if _STOP.match(said):
        return "navigation_view", {"action": "stop"}
    if _OPEN.match(said):
        return "navigation_view", {"action": "open"}
    m = _ASK_FROM_TO.match(said)
    if m:
        start, to = _clean_place(m.group("start")), _clean_place(m.group("to"))
        if _not_a_destination(to) or not start:
            return None
        return "get_directions", {"destination": to, "start": start}
    m = _ASK_TO.match(said) or _GO_TO.match(said)
    if m:
        to, start = _split_from(m.group("to"))
        to, start = _clean_place(to), _clean_place(start)
        if _not_a_destination(to):
            return None
        args: Dict[str, Any] = {"destination": to}
        if start:
            args["start"] = start
        return "get_directions", args
    return None


async def directions_said(message: str, conversation_id: Optional[str],
                          last_reply: Callable[[], Awaitable[str]],
                          service: Optional[dirs.DirectionsService] = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """A directions request, or the answer to "where are you starting from?"."""
    service = service or dirs.shared()
    found = phrase(message)
    if found is not None:
        return found
    destination = service.pending(conversation_id)
    if destination is None:
        return None
    if not (await last_reply()).startswith(WHERE_FROM):
        service.drop_pending(conversation_id)       # the conversation moved on
        return None
    said = " ".join((message or "").replace("’", "'").split()).strip()
    if _CANCEL.match(said):
        return "navigation_view", {"action": "stop"}
    answer = re.sub(r"^(?:i'?m\s+)?(?:starting\s+|leaving\s+|coming\s+|going\s+)?from\s+", "", said, flags=re.I)
    answer = re.sub(r"^(?:start\s+(?:at|from)|i'?m\s+(?:at|in))\s+", "", answer, flags=re.I)
    answer = _clean_place(answer)
    if dirs.is_here(answer) or dirs.is_here(said):
        return "get_directions", {"destination": destination, "start": "here"}
    if (not answer or said.endswith("?") or len(answer.split()) > 8 or _NOT_A_PLACE.match(answer)):
        service.drop_pending(conversation_id)       # something else entirely: not an answer
        return None
    return "get_directions", {"destination": destination, "start": answer}


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "get_directions",
        "Driving directions with live turn-by-turn navigation on the owner's screen (OpenStreetMap). Use for "
        "'directions to X', 'navigate to X', 'how do I drive to X', 'take me to X'. Always needs a start: if the "
        "owner didn't say where from, call it without start and it asks them. start='here' means this device's "
        "GPS. Driving only.",
        {"type": "object", "properties": {
            "destination": {"type": "string", "description": "Where to: a place name or address"},
            "start": {"type": "string", "description": "Where from: a place name or address, or 'here' for "
                                                       "the device's GPS. Leave out if the owner didn't say."},
        }, "required": ["destination"]},
        permission="web.fetch",
        category="directions navigate navigation route drive driving map maps gps turn by turn how far "
                 "how long to get to travel time",
        timeout=60.0,
    )
    async def get_directions(ctx, destination: str, start: str = ""):
        service = _service(ctx)
        conversation_id = ctx.get("conversation_id")
        destination = _clean_place(destination)
        if not destination:
            return fail("Where to?")
        start = _clean_place(start or "")
        if not start:
            service.ask_where_from(conversation_id, destination)
            return ok({"asking": "start", "destination": destination}, where_from_question(destination))
        service.drop_pending(conversation_id)
        for which, place in (("start", start), ("destination", destination)):
            if dirs.personal_place(place) and not dirs.is_here(place):
                return fail(f"I don't send what I know about you to the map servers, so I won't look up "
                            f"“{place}” from memory. Tell me the address or a nearby landmark"
                            + (", or say “from here” if you're there." if which == "start" else "."))

        from_discord = _source().startswith("discord")
        screens = _screens(ctx.get("hub")) if ctx.get("hub") is not None else 0

        if dirs.is_here(start):
            if from_discord:
                return fail("“From here” needs your phone's GPS, which Discord can't give me. Ask in the JARVIS "
                            "app on your phone, or tell me a start place.")
            if screens == 0:
                return fail("No JARVIS screen is open to read a GPS position from. Open JARVIS on your phone and "
                            "ask there, or tell me a start place.")
            bus.publish(_OPEN_EVENT, {"to": {"query": destination}, "from": "gps"}, source="directions")
            return ok({"destination": destination, "start": "gps"},
                      f"Opening navigation to {destination} from your location. The route appears once this "
                      "device shares its GPS position, then tap Start to hear each turn. If it can't (phones only "
                      "give GPS to https pages), the screen says so and you can type a start instead.")

        try:
            route = await service.directions(start, destination)
        except dirs.DirectionsError as exc:
            return fail(str(exc))
        text = dirs.summary(route, start_name=route["start"].get("name") or start)
        if from_discord or screens == 0:
            text += " Say “open directions” in the JARVIS app to see the map."
        else:
            bus.publish(_OPEN_EVENT, {"route": route}, source="directions")
            text += " The map and every turn are open on the screen you asked from; tap Start to follow it."
        return ok({"distance": route["distance_text"], "duration": route["duration_text"],
                   "from": route["start"].get("name"), "to": route["end"].get("name"),
                   "turns": len(route["steps"])}, text)

    @registry.add(
        "navigation_view",
        "Open the Directions view (map, typed start and end points) on screen, or stop live navigation. "
        "'open directions', 'stop navigation'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["open", "stop"]},
        }, "required": ["action"]},
        category="directions navigation map stop navigation open directions",
    )
    async def navigation_view(ctx, action: str = "open"):
        service = _service(ctx)
        hub = ctx.get("hub")
        screens = _screens(hub) if hub is not None else 0
        if (action or "").lower() == "stop":
            waiting = service.drop_pending(ctx.get("conversation_id"))
            bus.publish(_STOP_EVENT, {}, source="directions")
            if waiting:
                return ok({"stopped": True}, "OK, no directions.")
            return ok({"stopped": True}, "Navigation stopped." if screens else "There's no navigation running.")
        if screens == 0 or _source().startswith("discord"):
            return fail("Directions open in the JARVIS app: open it on your phone and say “open directions” there.")
        bus.publish(_OPEN_EVENT, {}, source="directions")
        return ok({"opened": True}, "Directions is open: type where from and where to, or say “directions to …”.")
