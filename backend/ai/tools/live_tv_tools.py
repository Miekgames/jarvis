"""Live TV by chat (3.0, idea 51): services/live_tv.py. "put on the news", "turn on NASA TV", "open YouTube TV",
"show my channels", "add a channel called Cooking at https://...", "my services are Netflix and Disney+",
"turn on Spider-Man 1"."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .registry import ToolRegistry, fail, ok

CATEGORY = "tv live television channel stream news watch movie film show netflix disney streaming"


_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me))+$", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    return _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")


_CHANNELS = re.compile(r"(?:show\s+(?:me\s+)?(?:my|the)\s+(?:tv\s+)?channels|"
                       r"(?:open\s+|show\s+(?:me\s+)?|turn\s+on\s+|put\s+on\s+|watch\s+|i\s+want\s+to\s+watch\s+)?(?:some\s+)?live\s+tv|"
                       r"what'?s\s+on\s+(?:live\s+)?tv|what\s+can\s+i\s+watch\s+live)", re.I)
_PUT_ON = re.compile(r"(?:put\s+on|turn\s+on|switch\s+to|watch|open)\s+(?P<what>.+?)", re.I)
# A film or show (the tester's list): "watch Dune", "put on The Office on Netflix". Not "watch my back", "watch
# this", "watch out" -- and a channel name (above) is never taken as a title.
_SERVICE = r"(?:netflix|hulu|disney\s*\+|disney\s+plus|prime(?:\s+video)?|amazon\s+prime|max|hbo(?:\s+max)?|apple\s+tv\+?|" \
           r"paramount\s*\+|paramount\s+plus|peacock|youtube)"
_TITLE_ON = re.compile(rf"(?:put\s+on|play|watch|turn\s+on|start|stream)\s+(?P<title>.{{2,60}}?)\s+on\s+{_SERVICE}", re.I)
_WATCH = re.compile(r"(?:i\s+want\s+to\s+|let'?s\s+|can\s+we\s+)?watch\s+(?P<title>.{2,60}?)(?:\s+tonight|\s+now)?", re.I)
_NOT_TITLES = re.compile(r"(?:my|me|this|that|it|for|out|over|the\s+(?:time|clock|door|kids|stove|oven)|your|him|her|them|us|"
                         r"something|anything|a\s+(?:movie|film|show)|tv|television|live\s+tv|the\s+news)\b", re.I)


def tv_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"show my channels", "put on the news", "turn on NASA TV" -- only JARVIS's own channel names, so "turn on the
    lights" is never TV."""
    from ...services.live_tv import channel_for

    said = _said(message)
    if _CHANNELS.fullmatch(said):
        return "tv_channels", {"action": "show"}
    put = _PUT_ON.fullmatch(said)
    if put and channel_for(put.group("what")):
        return "watch_tv", {"channel": put.group("what")}
    found = _TITLE_ON.fullmatch(said) or _WATCH.fullmatch(said)
    if found:
        title = found.group("title").strip(" ,")
        if title and not _NOT_TITLES.match(title) and not channel_for(title):
            return "watch_title", {"title": title}
    return None


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus
    from ...services.live_tv import LiveTvError, SERVICES

    def _tv(ctx):
        return ctx.get("live_tv")

    @registry.add(
        "watch_tv",
        "Put a live TV channel on in the owner's browser on the PC: official free news streams (ABC News Live, NBC "
        "News NOW, CBS News, Sky News, NASA TV, Bloomberg, LiveNOW from FOX, Al Jazeera, DW, France 24), Lofi Girl, "
        "Pluto TV, Tubi, YouTube TV's guide, or a channel the owner added. 'put on the news', 'turn on NASA TV'. "
        "Not for films or shows (watch_title).",
        {"type": "object", "properties": {"channel": {"type": "string", "description": "The channel, e.g. 'the news'"}},
         "required": ["channel"]},
        permission="apps.launch",
        category=CATEGORY,
    )
    async def watch_tv(ctx, channel: str):
        tv = _tv(ctx)
        if tv is None:
            return fail("Live TV isn't available.")
        try:
            return ok({"channel": channel}, await tv.watch_channel(channel))
        except LiveTvError as exc:
            return fail(str(exc))

    @registry.add(
        "tv_channels",
        "The owner's TV channel list on the screen: action 'show' ('show my channels', 'what can I watch live?'); "
        "'add' with name and https address adds the owner's own channel; 'remove' with name takes one off.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["show", "add", "remove"]},
            "name": {"type": "string"},
            "address": {"type": "string", "description": "For add: the channel's https web address"},
        }},
        category=CATEGORY,
    )
    async def tv_channels(ctx, action: str = "show", name: str = "", address: str = ""):
        tv = _tv(ctx)
        if tv is None:
            return fail("Live TV isn't available.")
        try:
            if action == "add":
                row = await tv.add_channel(name, address)
                bus.publish("tv.changed", {}, source="live_tv")
                return ok(row, f"Added {row['name']} to your channels. Say “put on {row['name']}” to watch it.")
            if action == "remove":
                row = await tv.remove_channel(name)
                bus.publish("tv.changed", {}, source="live_tv")
                return ok(row, f"Took {row['name']} off your channels.")
        except LiveTvError as exc:
            return fail(str(exc))
        bus.publish("tv.open", {}, source="live_tv")
        names = [c["name"] for c in await tv.channels()]
        return ok({"channels": names}, "Your channels are on the screen: " + ", ".join(names) + ".")

    @registry.add(
        "tv_services",
        "Which streaming services the owner has, so films and shows are looked for there: 'my services are Netflix, "
        "Disney+ and Hulu'. Replaces the list. Empty `services` with no change just says the list.",
        {"type": "object", "properties": {
            "services": {"type": "array", "items": {"type": "string"}},
        }},
        category=CATEGORY,
    )
    async def tv_services(ctx, services: List[str] = None):
        tv = _tv(ctx)
        if tv is None:
            return fail("Live TV isn't available.")
        try:
            keys = await tv.set_services(list(services)) if services else await tv.services()
        except LiveTvError as exc:
            return fail(str(exc))
        bus.publish("tv.changed", {}, source="live_tv")
        names = [SERVICES[k][0] for k in keys]
        if not names:
            return ok({"services": []}, "You haven't said which streaming services you have yet.")
        return ok({"services": keys}, ("Your services: " if services is None or not services else "Got it. Your "
                                       "services: ") + ", ".join(names) + ".")

    @registry.add(
        "watch_title",
        "Put on a film or show: finds which of the owner's streaming services has it (with the owner's TMDB key) and "
        "opens it there in their signed-in browser on the PC. 'turn on Spider-Man 1', 'watch The Office'. Never says "
        "it's playing: the owner presses play.",
        {"type": "object", "properties": {"title": {"type": "string", "description": "The film or show, as said"}},
         "required": ["title"]},
        permission="apps.launch",
        category=CATEGORY,
        timeout=40.0,
    )
    async def watch_title(ctx, title: str):
        tv = _tv(ctx)
        if tv is None:
            return fail("Live TV isn't available.")
        try:
            done: Dict[str, Any] = await tv.watch_title(title)
        except LiveTvError as exc:
            return fail(str(exc))
        except Exception as exc:                       # TMDB down or the network out: say so, open nothing
            return fail(f"I couldn't look that up just now ({type(exc).__name__}). Nothing was opened.")
        if done["search"]:
            bus.publish("tv.open", {"search": done["title"]}, source="live_tv")
        return ok(done, done["message"])


__all__ = ["register"]
