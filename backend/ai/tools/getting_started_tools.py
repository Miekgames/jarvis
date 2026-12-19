"""For somebody new to JARVIS, or to this version of it (2.5).

  "what's new?", "show me what's new in this version"     the tour: one new thing at a time
  "is everything set up?", "check my setup"                what works, what's off, and how to turn it on
  "my city is Chicago", "set my weather to Leeds"          so "what's the weather" needs no place
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from .registry import ToolRegistry, fail, ok

_NUMBER = r"(?:v(?:ersion)?\s*)?\d+\.\d+(?:\.\d+)?"
_NEWS = re.compile(
    r"(?:so\s+)?what(?:'?s|\s+is)\s+new(?:\s+(?:in\s+(?:(?:this|the\s+(?:latest|new|newest|last)|your(?:\s+latest)?|the\s+current)\s+(?:version|update|release|one)"
    rf"|(?:jarvis\s+)?(?P<version>{_NUMBER})|jarvis|you)))?"
    r"|(?:show|tell|give)\s+me\s+(?:what(?:'?s|\s+is)\s+new(?:\s+(?:in\s+(?:this\s+(?:version|update)|jarvis|you)))?"
    r"|(?:a|the)\s+(?:(?:what'?s\s+new|new\s+(?:features?|things|stuff))\s+)?tour(?:\s+of\s+(?:the\s+)?(?:new\s+(?:things|features?|stuff|version)))?"
    r"|(?:the|your)\s+new\s+(?:things|features?|stuff))"
    r"|(?:start|open|play)\s+the\s+(?:what'?s\s+new\s+)?tour"
    r"|what\s+did\s+(?:the\s+)?(?:last\s+|latest\s+|new\s+)?update\s+(?:add|change|bring|do)"
    r"|what\s+can\s+you\s+do\s+now\s+that\s+you\s+couldn'?t\s+before", re.I)
_SETUP = re.compile(
    r"(?:is|are)\s+(?:everything|we|you|i|it|jarvis|all(?:\s+of\s+it)?)\s+(?:all\s+|fully\s+|completely\s+)?set\s*-?\s*up(?:\s+(?:right|correctly|properly|ok(?:ay)?|yet|now|for\s+me))?"
    r"|am\s+i\s+(?:all\s+|fully\s+)?set\s*-?\s*up(?:\s+(?:right|correctly|properly|yet))?"
    r"|(?:have|did)\s+i\s+set\s+(?:everything|it\s+all|you|jarvis)\s+up(?:\s+(?:right|correctly|properly))?"
    r"|(?:have|did)\s+i\s+set\s+up\s+(?:everything|you|jarvis)(?:\s+(?:right|correctly|properly))?"
    r"|(?:check|go\s+over|look\s+over)\s+(?:my|the|this)\s+(?:jarvis\s+)?set\s*-?\s*up"
    r"|(?:what(?:'?s|\s+is)|is\s+(?:there\s+)?anything)\s+(?:left|still|not)\s+(?:to\s+(?:be\s+)?)?set\s*-?\s*up(?:\s+yet)?"
    r"|what(?:'?s|\s+is)\s+(?:switched|turned)\s+off(?:\s+(?:in\s+(?:you|jarvis)|right\s+now))?"
    r"|what\s+(?:still\s+needs|do\s+i\s+(?:still\s+)?(?:need|have))\s+(?:to\s+(?:be\s+)?)?set(?:ting)?\s*-?\s*up"
    r"|what\s+(?:haven'?t|have\s+i\s+not)\s+i?\s*set\s+up(?:\s+yet)?"
    r"|(?:open|show(?:\s+me)?|run)\s+(?:the\s+|a\s+)?set\s*-?\s*up\s+check(?:list)?", re.I)
_PLACE = re.compile(
    r"(?:my\s+(?:city|town|weather\s+(?:place|city|town|location))\s+is|i\s+want\s+(?:the|my)\s+weather\s+for"
    r"|(?:set|change|switch)\s+(?:my|the)\s+(?:city|town|weather(?:\s+(?:place|city|town|location))?)\s+to|use)\s+"
    r"(?P<place>[^\d?!.]{2,60}?)(?:\s+(?P<as>(?:for|as)\s+(?:my|the)\s+(?:weather|city|town|weather\s+(?:place|city|location))))?", re.I)


def started_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay|so)[,\s]+)?(?:jarvis[,:]?\s+)?", "", said, flags=re.I)
    said = re.sub(r"^(?:(?:please|can\s+you|could\s+you|would\s+you)\s+)+|(?:,?\s+(?:please|jarvis))$", "", said, flags=re.I)
    news = _NEWS.fullmatch(said)
    if news:
        version = re.search(r"\d+\.\d+(?:\.\d+)?", news.group("version") or "")
        return "whats_new", {"version": version.group(0)} if version else {}
    if _SETUP.fullmatch(said):
        return "check_setup", {}
    place = _PLACE.fullmatch(said)
    if place and (place.group("as") or not re.match(r"use\b", said, re.I)):
        return "weather_place", {"place": place.group("place").strip()}
    return None


def _no_screen(ctx) -> bool:
    from ...security import context as security_context
    from .ui_tools import _screens

    hub = ctx.get("hub")
    return (hub is not None and _screens(hub) == 0) or security_context.device_key() == "discord"


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "whats_new",
        "What this version of JARVIS added, shown one new thing at a time. Use for 'what's new?', 'what did the update "
        "add?', 'show me the new things'. Not the news ('what's new in the news') and not mail.",
        {"type": "object", "properties": {"version": {"type": "string", "description": "An older version they named, like 2.4"}}},
        category="what's new version update tour features added changed",
    )
    async def whats_new(ctx, version: str = ""):
        from ... import __version__
        from ...services import whats_new as news
        from .self_tools import whats_new as listed

        service = ctx.get("self_release")
        root = getattr(service, "root", None)
        here = ".".join(__version__.split(".")[:2])
        wanted = version if version and not version.startswith(here) else __version__
        found = news.read(root, wanted) if root is not None else {"items": []}
        if not found["items"]:
            return fail(f"I don't have a list of what was new in {wanted}.")
        if wanted != __version__ or _no_screen(ctx):
            return ok({"version": found["version"], "on_screen": False}, listed(root, wanted))
        bus.publish("ui.open_panel", {"panel": "whatsnew"}, source="ui")
        count = len(found["items"])
        return ok({"version": found["version"], "on_screen": True},
                  f"JARVIS {found['version']} has {count} new thing{'' if count == 1 else 's'}. They're on the screen, one at a time.")

    @registry.add(
        "check_setup",
        "Is JARVIS set up? Looks at the AI, the microphone, email, Spotify, the phone and what's switched off, and says "
        "how to turn each on. Use for 'is everything set up?', 'check my setup', 'what's switched off?'. For finding "
        "out why something is broken use run_diagnostics.",
        {"type": "object", "properties": {}},
        category="setup set up check checklist everything working switched off connected new",
        timeout=40.0,
    )
    async def check_setup(ctx):
        from ...services import setup_check

        names = ("orchestrator", "settings_store", "hotword", "email", "spotify", "weather", "devices", "web_push", "permissions")
        looked = await setup_check.look({name: ctx.get(name) for name in names})
        states = {i["id"]: i["state"] for i in looked["items"]}
        if _no_screen(ctx):
            return ok({"on_screen": False, "states": states}, setup_check.in_words(looked))
        bus.publish("ui.open_panel", {"panel": "setupcheck"}, source="ui")
        return ok({"on_screen": True, "states": states}, looked["said"] + " It's all on the screen.")

    @registry.add(
        "weather_place",
        "Remember which city the owner's weather is for, so 'what's the weather' needs no place. For the weather somewhere "
        "once, use the weather tool with a location instead.",
        {"type": "object", "properties": {"place": {"type": "string", "description": "The city, with the state or country if they said it"}},
         "required": ["place"]},
        permission="web.fetch",
        category="weather city town place location set my",
        timeout=20.0,
    )
    async def weather_place(ctx, place: str):
        from ...services.weather import place_name

        service = ctx.get("weather")
        if service is None:
            return fail("The weather isn't available here.")
        found = await service.set_place(place)
        if found is None:
            return fail(f"I couldn't find “{place}”. Try it with the state or country: “my city is Portland, Oregon”.")
        bus.publish("weather.place", {}, source="weather")           # a weather widget for home looks again
        return ok({"place": found}, f"The weather is for {place_name(found)} from now on.")
