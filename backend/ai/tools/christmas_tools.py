"""Christmas mode by voice: "Christmas mode", "let's get festive", "take off your Santa hat" (services/christmas.py),
and the answer to "Want some Christmas music?" ("yes", "sure", "with iHeart", "no thanks") while it's waiting.
"Where's Santa?" asks Google's Santa Tracker and says where he is (services/santa.py); "show me the Santa tracker"
is the widget (widget_tools.py).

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

# "Where's Santa?", "where is Santa right now", "has Santa left yet?", "check the Santa tracker": said, from Google's
# Santa Tracker. "Show me the Santa tracker" and "track Santa" are the widget.
_WHO = r"(?:santa(?:\s+claus)?|father\s+christmas|saint\s+nick|st\.?\s+nick)(?:'s\s+sleigh)?"
_NOW = r"(?:\s+(?:right\s+now|now|right\s+this\s+(?:minute|second)|at\s+the\s+moment|currently|tonight|today))?"
_BY = r"(?:\s+(?:on|according\s+to)\s+(?:google(?:'?s)?(?:\s+santa\s+tracker)?|the\s+santa\s+tracker|the\s+tracker))?"
_SANTA_ASKED = re.compile(
    rf"(?:where\s+in\s+the\s+world\s+is|where(?:'s|\s+is))\s+{_WHO}(?:\s+at)?{_NOW}{_BY}{_NOW}"
    rf"|(?:(?:can|could)\s+you\s+)?(?:tell\s+me|do\s+you\s+know|check|find\s+out|look\s+up|see)\s+where\s+{_WHO}\s+is"
    rf"(?:\s+at)?{_NOW}{_BY}"
    rf"|check\s+(?:google'?s\s+|the\s+)?santa\s+tracker"
    rf"|(?:has|did)\s+{_WHO}\s+(?:left|leave|taken\s+(?:off|flight)|take\s+(?:off|flight)|set\s+off|started|start)"
    rf"(?:\s+(?:the\s+north\s+pole|his\s+(?:trip|journey|route)))?(?:\s+yet)?"
    rf"|is\s+{_WHO}\s+(?:on\s+his\s+way|flying|out\s+delivering(?:\s+presents)?|delivering\s+presents)(?:\s+yet)?{_NOW}"
    rf"|(?:when|what\s+time)\s+(?:does|will|is)\s+{_WHO}\s+(?:take\s+(?:off|flight)|taking\s+(?:off|flight)|leave|leaving"
    rf"|set\s+off|fly|flying|start(?:\s+delivering)?)"
    rf"(?:\s+(?:today|tonight|this\s+year))?"
    rf"|how\s+many\s+(?:presents|gifts)\s+(?:has|did)\s+{_WHO}\s+deliver(?:ed)?(?:\s+(?:so\s+far|yet|today|tonight))?",
    re.I)
_SANTA_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?|alright|so|um+)[,!]?\s+)*(?:jarvis[,:!]?\s+)?"
                         r"(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?)?", re.I)
_SANTA_TAIL = re.compile(r"(?:[\s,]+(?:please|for\s+me|jarvis))+$", re.I)


def santa_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"Where's Santa?" and the like: santa_where, said from Google's Santa Tracker."""
    said = " ".join((message or "").replace("’", "'").split()).strip().rstrip("?!.").strip()
    said = _SANTA_TAIL.sub("", _SANTA_LEAD.sub("", said).strip(" ,")).strip(" ,")
    return ("santa_where", {}) if _SANTA_ASKED.fullmatch(said) else None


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

    @registry.add(
        "santa_where",
        "Where Santa is right now, from Google's Santa Tracker: not left yet (and when he takes off), the city he's "
        "in or flying to, the presents delivered so far, or home again. Use for 'where's Santa?', 'has Santa left "
        "yet?', 'how many presents has Santa delivered?', 'check the Santa tracker'. To watch him on the map, the "
        "Santa tracker widget instead ('show me the Santa tracker').",
        {"type": "object", "properties": {}},
        permission="web.fetch",
        category="christmas santa tracker where is santa presents north pole sleigh",
    )
    async def santa_where(ctx):
        from ...services import santa

        found = await (ctx.get("santa") or santa.default()).where()
        if not found.get("ok"):
            return fail(found.get("message") or santa.UNREACHABLE)
        return ok({key: value for key, value in found.items() if key not in ("ok", "message")}, found["message"])


__all__ = ["christmas_said", "santa_said", "register"]
