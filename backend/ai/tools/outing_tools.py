"""The outing planner by chat (3.0, idea 68): services/outings.py.

"plan a night out in Leeds", "plan my night", "find somewhere for dinner near York", "where should I go for drinks
in Bath", and "show me more" (the photos) for a quarter of an hour after a plan."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis))+$", re.I)
_PLACE = r"(?:\s+(?:in|near|around|at)\s+(?P<where>[^?!.]{2,80}?))?"
_NIGHT = re.compile(r"plan\s+(?:me\s+|us\s+)?(?:a\s+|my\s+|our\s+|an\s+)?(?:night\s+out|nite\s+out|evening\s+out|date\s+night)"
                    + _PLACE + r"(?:\s+tonight)?", re.I)
# "Plan my evening" plans the owner's time (plan_my_time); an evening somewhere is an outing.
_EVENING_IN = re.compile(r"plan\s+(?:me\s+|us\s+)?(?:a\s+|my\s+|our\s+|an\s+)?(?:night|evening)(?:\s+plans?)?"
                         r"\s+(?:in|near|around|at)\s+(?P<where>[^?!.]{2,80}?)(?:\s+tonight)?", re.I)
_FIND = re.compile(r"(?:find\s+(?:me\s+|us\s+)?|where\s+(?:should|can|could)\s+(?:i|we)\s+go\s+|suggest\s+)"
                   r"(?:somewhere\s+|a\s+place\s+|a\s+spot\s+)?(?:to|for)\s+(?:get\s+|have\s+|grab\s+|go\s+for\s+)?"
                   r"(?P<what>dinner|lunch|food|eat|a\s+meal|drinks?|a\s+drink|coffee|brunch|a\s+film|a\s+movie|"
                   r"a\s+show|dessert|ice\s+cream|dancing)" + _PLACE + r"(?:\s+tonight)?", re.I)
_MORE = re.compile(r"show\s+me\s+more(?:\s+(?:photos|pictures|of\s+it|of\s+(?:the\s+)?(?:place|area)))?|"
                   r"more\s+(?:photos|pictures)(?:\s+of\s+it)?|show\s+(?:me\s+)?(?:the\s+)?(?:photos|pictures)", re.I)


def outing_said(message: str, outings: Any = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")
    found = _NIGHT.fullmatch(said) or _EVENING_IN.fullmatch(said)
    if found:
        return "plan_outing", {"where": (found.group("where") or "").strip()}
    found = _FIND.fullmatch(said)
    if found:
        return "plan_outing", {"where": (found.group("where") or "").strip(), "what": found.group("what").strip()}
    if outings is not None and outings.recent() is not None and _MORE.fullmatch(said):
        return "outing_photos", {}
    return None


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus
    from ...services.outings import OutingError, say

    @registry.add(
        "plan_outing",
        "Plan a night out, or find one kind of place, from OpenStreetMap: dinner, then drinks nearby, then a film "
        "or show, with the walks between and suggested times, on a map with photos from Wikimedia Commons. "
        "where: a town or area (blank: the owner's city). what: dinner, drinks, coffee, a film, a show... "
        "(blank: a whole night out). Nothing is booked.",
        {"type": "object", "properties": {"where": {"type": "string"}, "what": {"type": "string"}}},
        category="night out outing plan evening date dinner drinks restaurant bar pub cinema theatre places near",
    )
    async def plan_outing(ctx, where: str = "", what: str = ""):
        outings = ctx.get("outings")
        if outings is None:
            return fail("The outing planner isn't available here.")
        try:
            plan = await outings.plan(where, what)
        except OutingError as exc:
            return fail(str(exc))
        bus.publish("outing.open", plan, source="outings")
        return ok({"stops": [s["name"] for s in plan["stops"]], "count": plan["count"]}, say(plan))

    @registry.add(
        "outing_photos",
        "Show more photos of the area of the outing just planned (Wikimedia Commons, near the first stop).",
        {"type": "object", "properties": {}},
        category="photos pictures show me more outing place",
    )
    async def outing_photos(ctx):
        outings = ctx.get("outings")
        plan = outings.recent() if outings is not None else None
        if plan is None:
            return fail("There's no outing on the screen. Say “plan a night out in …” first.")
        bus.publish("outing.more", {}, source="outings")
        if not plan["photos"]:
            return ok({"photos": 0}, "Wikimedia Commons has no photos taken near there, so there's nothing more to show.")
        return ok({"photos": len(plan["photos"])}, f"{len(plan['photos'])} photos taken near {plan['stops'][0]['name']}, "
                                                   "from Wikimedia Commons. They're of the area: they may not show the place itself.")


__all__ = ["register", "outing_said"]
