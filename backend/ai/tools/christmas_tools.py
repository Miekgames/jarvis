"""Christmas mode by voice: "Christmas mode", "let's get festive", "take off your Santa hat" (services/christmas.py),
and the answer to "Want some Christmas music?" ("yes", "sure", "with iHeart", "no thanks") while it's waiting.

"It's Christmas" stays a chat, and "play Christmas music" stays a music request: neither turns the mode on."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_MUSIC = (r"(?:\s*,?\s+(?:with|using|on|and\s+use)\s+(?:the\s+)?(?P<music>spotify|i\s*heart(?:\s*radio)?|no\s+music)"
          r"|\s+(?P<without>without\s+(?:any\s+)?music))?")
_ON = re.compile(
    r"(?:(?:(?:turn|switch)\s+on|activate|start|enable|enter|go\s+(?:in)?to|switch\s+to|put\s+on)\s+(?:the\s+)?"
    r"christmas\s+mode|(?:turn|switch)\s+christmas\s+mode\s+on|christmas\s+mode(?:\s+on)?|"
    r"make\s+it\s+(?:feel\s+like\s+)?christmas|let'?s\s+get\s+festive|"
    r"put\s+(?:on\s+)?(?:your|the)\s+santa\s+hat(?:\s+on)?)" + _MUSIC, re.I)
_OFF = re.compile(
    r"(?:(?:turn|switch)\s+off|stop|end|exit|leave|quit|disable|deactivate|cancel|close)\s+(?:the\s+)?christmas\s+mode|"
    r"(?:turn|switch)\s+christmas\s+mode\s+off|christmas\s+mode\s+off|christmas\s+is\s+over|"
    r"no\s+more\s+christmas(?:\s+mode)?|take\s+off\s+(?:your|the)\s+santa\s+hat|take\s+(?:your|the)\s+santa\s+hat\s+off",
    re.I)
_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)\s+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?)?",
                   re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me))+$", re.I)
# Answers to "Want some Christmas music?" -- only while it's waiting (two minutes).
_YES = re.compile(r"(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|go\s+(?:ahead|for\s+it)|do\s+it|sounds\s+good|why\s+not|of\s+course|"
                  r"absolutely|definitely|play\s+(?:it|some|music|the\s+music|(?:some\s+)?christmas\s+music|some\s+music))"
                  r"(?:[\s,!.]+(?:please|thanks|thank\s+you|jarvis|play\s+(?:it|some(?:\s+(?:christmas\s+)?music)?)|go\s+ahead))*", re.I)
_WHICH = re.compile(r"(?:(?:yes|yeah|sure|ok(?:ay)?)[\s,!.]+)?(?:(?:with|on|use|using|play\s+it\s+on|put\s+on)\s+)?(?:the\s+)?"
                    r"(?P<music>spotify|i\s*heart(?:\s*radio)?)", re.I)
_NO = re.compile(r"(?:no|nope|nah|no\s+thanks?|no\s+thank\s+you|not\s+now|maybe\s+later|no\s+music|without\s+music|"
                 r"skip\s+(?:it|the\s+music)|i'?m\s+good|not\s+right\s+now)(?:[\s,!.]+(?:thanks|thank\s+you|jarvis))*", re.I)


def christmas_said(message: str, settings_store: Any = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The on and off phrases, with "with Spotify", "with iHeart" or "with no music" if said; and, with the settings
    (where "Want some Christmas music?" is kept), the answer to that."""
    said = " ".join((message or "").replace("’", "'").split()).strip().rstrip("?!.").strip()
    answer = _LEAD.sub("", said).strip(" ,")             # "not now" keeps its "now" here
    said = _TAIL.sub("", answer).strip(" ,")
    if settings_store is not None:
        from ...services import christmas

        if christmas.offer_open(settings_store):
            for words in (answer, said):
                which = _WHICH.fullmatch(words)
                if which:
                    return "christmas_music", {"play": True,
                                               "music": "spotify" if which.group("music").lower() == "spotify" else "iheart"}
                if _YES.fullmatch(words):
                    return "christmas_music", {"play": True, "music": "auto"}
                if _NO.fullmatch(words):
                    return "christmas_music", {"play": False}
    if _OFF.fullmatch(said):
        return "christmas_mode", {"on": False}
    found = _ON.fullmatch(said)
    if not found:
        return None
    asked = (found.group("music") or "").lower().replace(" ", "")
    music = ("none" if found.group("without") or asked == "nomusic" else "spotify" if asked == "spotify"
             else "iheart" if asked.startswith("iheart") else "ask")
    return "christmas_mode", {"on": True, "music": music}


def register(registry: ToolRegistry) -> None:

    async def open_page(url: str) -> Tuple[bool, str]:
        # Through the tool runner, like asking for it: "Launch applications", the device switch and the content
        # filter all apply.
        result = await registry.dispatch("open_site", {"address": url})
        return bool(result.ok), result.message or ""

    @registry.add(
        "christmas_mode",
        "Turn Christmas mode on or off. On: JARVIS wears a Santa hat, lights and snow, then asks whether to play "
        "Christmas music (music: ask, the default; or auto = Spotify, else iHeart's Christmas station; spotify, "
        "iheart, none when they said which). Use for "
        "'Christmas mode', 'let's get festive', 'put on your Santa hat'; off for 'turn off Christmas mode', "
        "'Christmas is over'. Not for 'play Christmas music' (that's a music request) or 'it's Christmas'.",
        {"type": "object", "properties": {"on": {"type": "boolean"},
                                          "music": {"type": "string", "enum": ["ask", "auto", "spotify", "iheart", "none"]}},
         "required": ["on"]},
        category="christmas mode santa hat snow festive holiday xmas",
    )
    async def christmas_mode(ctx, on: bool = True, music: str = "ask"):
        from ...services import christmas

        services = {key: ctx.get(key) for key in ("settings_store", "spotify", "permissions", "widgets")}
        if services["settings_store"] is None:
            return fail("Settings are not available, so Christmas mode can't be switched.")
        result = await christmas.switch(services, bool(on), music or "ask", open_page)
        return ok({"on": result["on"], "playing": result["playing"], "asked": bool(result.get("asked"))},
                  result["message"])

    @registry.add(
        "christmas_music",
        "The answer to JARVIS's \"Want some Christmas music?\" after Christmas mode was turned on: play true plays it "
        "(music auto = Spotify, else iHeart; or spotify, iheart), play false doesn't. Only right after that question.",
        {"type": "object", "properties": {"play": {"type": "boolean"},
                                          "music": {"type": "string", "enum": ["auto", "spotify", "iheart"]}},
         "required": ["play"]},
        category="christmas mode music answer",
    )
    async def christmas_music(ctx, play: bool = True, music: str = "auto"):
        from ...services import christmas

        services = {key: ctx.get(key) for key in ("settings_store", "spotify", "permissions", "widgets")}
        if services["settings_store"] is None:
            return fail("Settings are not available.")
        result = await christmas.answer(services, bool(play), music or "auto", open_page)
        if not result["ok"]:
            return fail(result["message"])
        return ok({"on": result["on"], "playing": result["playing"]}, result["message"])


__all__ = ["christmas_said", "register"]
