"""Everyday words that went to the AI (the tester's hand-test of 3.0.0-alpha1, 2026-12-23): timers, countdowns,
gaming mode, the double clap, "remember that ...", the alarm, the PC's state, updates, the weather. Each is a tool
JARVIS already has; these only catch the plain ways of saying them, so they're answered at once, model or no model.
They come after JARVIS's other words (tools/assist_phrases.py), so nothing already understood is taken from them.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would|will)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis))+$", re.I)

_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45,
          "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "half an": 0.5, "half a": 0.5}
_AMOUNT = r"(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|forty[- ]five|" \
          r"forty|fifty|sixty|ninety|half\s+an?)"
_UNIT = r"(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)"
_DUR = rf"{_AMOUNT}\s*-?\s*{_UNIT}(?:\s+(?:and\s+)?{_AMOUNT}\s*-?\s*{_UNIT})?"

_TIMER_START = re.compile(
    rf"(?:(?:set|start|make|put\s+on|give\s+me)\s+)?(?:a\s+|an\s+|the\s+|my\s+)?(?:(?P<l1>[a-z][a-z ]{{1,20}}?)\s+)?timer\s+"
    rf"(?:for\s+)?(?P<d1>{_DUR})(?:\s+(?:for|called|named)\s+(?:the\s+|my\s+)?(?P<l2>[\w' ]{{2,30}}))?"
    rf"|(?:(?:set|start|make|put\s+on|give\s+me)\s+)?(?:a\s+|an\s+)?(?P<d2>{_DUR})\s+(?:(?P<l3>[a-z][a-z ]{{1,20}}?)\s+)?timer"
    rf"(?:\s+(?:for|called|named)\s+(?:the\s+|my\s+)?(?P<l4>[\w' ]{{2,30}}))?", re.I)
_TIMER_LIST = re.compile(
    r"(?:what|which)\s+timers\s+(?:do\s+i\s+have|are\s+(?:on|running|going|set))|(?:list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?timers"
    r"|how\s+(?:much\s+time|long)\s+(?:is\s+)?left\s+on\s+(?:my\s+|the\s+)?(?:[a-z ]{2,20}?\s+)?timers?"
    r"|(?:check|how'?s)\s+(?:on\s+)?(?:my\s+|the\s+)?timers?|time\s+left\s+on\s+(?:my\s+|the\s+)?timers?|(?:my\s+)?timers", re.I)
_TIMER_STOP = re.compile(r"(?:stop|cancel|end|kill|delete|turn\s+off|clear)\s+(?:my\s+|the\s+|that\s+)?"
                         r"(?:(?P<label>[a-z][a-z ]{1,20}?)\s+)?timers?", re.I)

_CD_ADD = re.compile(r"(?:(?:add|start|make|create|put\s+up|set\s+up|set)\s+(?:a\s+|the\s+)?count\s*-?\s*down\s+(?:for|to|till|until)"
                     r"|count\s*-?\s*down\s+(?:the\s+days\s+)?(?:to|till|until|for))\s+(?P<event>.{2,80})", re.I)
# "how long to get to the airport" is directions: \"how long\" takes until/till/before only.
_CD_HOW = re.compile(r"how\s+many\s+(?:days|weeks|months|hours|sleeps)\s+(?:is\s+it\s+|are\s+there\s+|left\s+)?"
                     r"(?:until|till|til|to|before)\s+(?P<event>.{2,80})"
                     r"|how\s+long\s+(?:is\s+it\s+|is\s+there\s+)?(?:until|till|til|before)\s+(?P<event2>.{2,80})", re.I)
_CD_LIST = re.compile(r"(?:what|which)\s+countdowns\s+(?:do\s+i\s+have|are\s+(?:there|on|up|running))"
                      r"|(?:list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?countdowns|(?:my\s+)?countdowns", re.I)

_GAME_ON = re.compile(r"(?:turn\s+on|switch\s+on|start|enable|activate|enter|go\s+(?:in)?to|switch\s+to|put\s+on)\s+(?:the\s+)?"
                      r"gam(?:ing|e)\s+mode|gam(?:ing|e)\s+mode(?:\s+on)?|i'?m\s+(?:going\s+to\s+(?:play|game)|about\s+to\s+"
                      r"(?:play|game)|gaming)(?:\s+now)?|time\s+to\s+game", re.I)
_GAME_OFF = re.compile(r"(?:turn\s+off|switch\s+off|stop|end|disable|exit|leave|quit)\s+(?:the\s+)?gam(?:ing|e)\s+mode"
                       r"|gam(?:ing|e)\s+mode\s+off|(?:i'?m\s+)?(?:done|finished)\s+gaming", re.I)

_CLAP = r"(?:double[\s-]?clap(?:s|ping)?|two\s+claps|the\s+claps?|clap(?:ping)?)"
_CLAP_ON = re.compile(rf"(?:turn\s+on|switch\s+on|enable|start)\s+(?:the\s+)?{_CLAP}(?:\s+(?:wake(?:\s+up)?|to\s+wake|mode|start|opening))?"
                      rf"|{_CLAP}\s+(?:wake\s+)?on|only\s+(?:open|wake(?:\s+up)?|start)\s+(?:after|when\s+i\s+clap)"
                      rf"(?:\s+(?:two\s+claps|twice|i\s+clap(?:\s+twice)?))?", re.I)
_CLAP_OFF = re.compile(rf"(?:turn\s+off|switch\s+off|disable|stop)\s+(?:the\s+)?{_CLAP}(?:\s+(?:wake(?:\s+up)?|to\s+wake|mode|"
                       rf"start|opening))?|{_CLAP}\s+(?:wake\s+)?off|(?:don'?t\s+wait\s+for|no\s+more)\s+(?:the\s+)?claps", re.I)

_REMEMBER = re.compile(r"remember\s+that\s+(?P<a>.{6,300})|remember\s+(?P<b>(?:my|our)\s+.{2,100}?\s+(?:is|are)\s+.{1,200})", re.I)

_ALARMS = re.compile(r"(?:what|which)\s+alarms?\s+(?:do\s+i\s+have|are\s+(?:set|on))|(?:list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?alarms?"
                     r"|(?:do\s+i\s+have|is\s+there)\s+an?\s+alarm(?:\s+set)?(?:\s+for\s+tomorrow)?"
                     r"|(?:when|what\s+time)\s+is\s+my\s+alarm(?:\s+set)?(?:\s+for)?|(?:my\s+)?alarms?", re.I)

_PC = re.compile(r"how(?:'?s|\s+is)\s+(?:my\s+|the\s+)?(?:pc|computer|system|machine)(?:\s+doing)?"
                 r"|(?:pc|computer|system)\s+(?:status|health|stats)|check\s+(?:on\s+)?(?:my\s+|the\s+)?(?:pc|computer|system)"
                 r"|(?:what'?s|what\s+is)\s+(?:my\s+|the\s+)?(?:cpu|processor|ram|memory|gpu)(?:\s+(?:usage|at|load|use))?"
                 # "tell me my CPU usage.", "My CPU usage." (the owner, 2026-12-23, said again and again)
                 r"|(?:(?:tell|show|give)\s+me\s+)?(?:my\s+|the\s+)?(?:cpu|processor|ram|memory|gpu)\s+(?:usage|load|use)"
                 r"|how\s+much\s+(?:cpu|processor)\s+(?:am\s+i\s+using|is\s+(?:in\s+use|being\s+used))"
                 r"|how\s+much\s+(?:ram|memory)\s+(?:am\s+i\s+using|is\s+"
                 r"(?:free|used|left|in\s+use))|how\s+hot\s+is\s+(?:my\s+)?(?:pc|computer|cpu|gpu)", re.I)

_APP_UPDATES = re.compile(r"(?:check\s+for|look\s+for)\s+(?:app\s+|software\s+)?updates|(?:are\s+there\s+)?any\s+(?:app\s+|software\s+)?"
                          r"updates|what\s+(?:apps\s+)?needs?\s+updating|do\s+(?:any\s+of\s+)?my\s+apps\s+need\s+updat(?:ing|es?)", re.I)
_JARVIS_UPDATE = re.compile(r"is\s+there\s+an?\s+(?:new\s+)?(?:update|version)(?:\s+(?:for|of)\s+(?:you|jarvis))?"
                            r"|(?:is\s+there|are\s+there)\s+(?:any\s+)?(?:new\s+)?(?:updates|versions)\s+(?:for|of)\s+(?:you|jarvis)", re.I)

_PLACE = r"(?P<place>[a-z][a-z .,'-]{1,40})"
_WEATHER = re.compile(
    rf"(?:(?:what'?s|what\s+is|how'?s|how\s+is)\s+the\s+weather(?:\s+like)?|weather|(?:what'?s|what\s+is)\s+the\s+(?P<f>forecast|temperature))"
    rf"(?:\s+(?P<when>today|now|right\s+now|outside|tonight|tomorrow|this\s+(?:morning|afternoon|evening|week|weekend)|for\s+the\s+week|forecast|report))?"
    rf"(?:\s+(?:in|for|at)\s+{_PLACE})?(?:\s+(?P<when2>today|now|tonight|tomorrow|this\s+week))?"
    r"|is\s+it\s+(?:going\s+to|gonna)\s+(?P<r>rain|snow)(?:\s+(?:today|tomorrow|tonight|later|this\s+week))?"
    r"|(?:do\s+i\s+need|should\s+i\s+(?:bring|take))\s+an?\s+(?P<u>umbrella|jacket|coat)(?:\s+today)?"
    r"|how\s+(?:hot|cold|warm)\s+is\s+it(?:\s+(?:outside|today|right\s+now))?", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    return _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")


def minutes_in(text: str) -> float:
    """"1 hour 30 minutes" -> 90, "half an hour" -> 30, "90 seconds" -> 1.5."""
    total = 0.0
    for amount, unit in re.findall(rf"({_AMOUNT})\s*-?\s*({_UNIT})\b", text or "", re.I):
        key = " ".join(amount.lower().replace("-", " ").split())
        number = float(amount) if amount[:1].isdigit() else float(_WORDS.get(key, _WORDS.get(key.replace(" ", "-"), 0)))
        unit = unit.lower()
        total += number * (60 if unit.startswith("h") else 1 if unit.startswith("m") else 1 / 60)
    return round(total, 2)


def _owner_words(fact: str) -> str:
    """"my locker code is 1234" -> "The owner's locker code is 1234": it makes sense on its own later."""
    text = re.sub(r"\bmy\b", "the owner's", fact.strip(), flags=re.I)
    text = re.sub(r"\bi\s+am\b|\bi'm\b", "the owner is", text, flags=re.I)
    text = re.sub(r"\bi\b", "the owner", text, flags=re.I)
    text = re.sub(r"\bme\b", "the owner", text, flags=re.I)
    return text[:1].upper() + text[1:]


# "press F11." (the owner, 2026-12-20; it went to the model): a key on the real keyboard, through pc_keys -- which
# needs Remote control allowed and asks first for closing or deleting keys. Only plain keys and shortcuts here.
_KEY = (r"(?:f(?:1[0-2]|[1-9])|esc(?:ape)?|enter|return|space(?:\s*bar)?|tab|page\s*up|page\s*down|home|end|"
        r"(?:up|down|left|right)(?:\s+arrow)?|[a-z0-9])")
_PRESS = re.compile(r"(?:press|hit|tap|push)\s+(?:the\s+)?(?P<keys>(?:(?:ctrl|control|alt|shift|win(?:dows)?)\s*(?:\+|\s|plus)\s*)*"
                    + _KEY + r")(?:\s+(?:key|button))?(?:\s+(?:on\s+my\s+(?:pc|computer|keyboard)|for\s+me))?", re.I)


# "do i have any scheduled notifications?" (the owner, 2026-12-20; it went to the model), "what reminders do I have?":
# list_reminders. Plain "notifications" (the ones waiting now) stay check_notifications'.
_SCHEDULED = r"(?:reminders|scheduled\s+notifications|notifications\s+(?:scheduled|coming\s+up))"
_REMINDERS = re.compile(r"(?:what|which)\s+(?:reminders|notifications)\s+(?:do\s+i\s+have(?:\s+(?:set|scheduled|coming\s+up))?|"
                        r"have\s+i\s+(?:got|set)|are\s+(?:set|scheduled|coming\s+up))|"
                        r"(?:do|have)\s+i\s+(?:have|got)\s+any\s+" + _SCHEDULED + r"(?:\s+set)?|"
                        r"(?:show|list|read|tell)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?(?:my|the)\s+" + _SCHEDULED + r"|"
                        r"(?:any|my)\s+" + _SCHEDULED + r"|"
                        r"what\s+(?:notifications\s+)?(?:have\s+i|did\s+i)\s+(?:scheduled|set)",
                        re.I)


# "any new emails." (the owner, 2026-12-19..23, again and again), "Is there anything new in my email?", "What are my
# latest emails?": check_email. One about something ("…about that order") is a search, left to the model.
_MAILS = r"(?:e-?mails?|mail|messages\s+in\s+my\s+inbox)"
_EMAIL = re.compile(r"(?:(?:do|have)\s+i\s+(?:have|got)\s+|(?:are|is)\s+there\s+|got\s+)?any\s+(?:new|unread)\s+" + _MAILS +
                    r"|(?:is\s+there\s+)?anything\s+new\s+in\s+my\s+(?:e-?mail|inbox|mail)"
                    r"|(?:what\s+are|show\s+me|read\s+me|tell\s+me)\s+my\s+(?:latest|newest|new|recent|unread)\s+" + _MAILS +
                    r"|(?:check|open)\s+my\s+(?:e-?mails?|inbox|mail)|what'?s\s+in\s+my\s+inbox|did\s+(?:anyone|anybody)\s+e-?mail\s+me"
                    r"(?:\s+today)?|new\s+e-?mails", re.I)


# "restart my pc." (the owner, 2026-12-12: "couldn't work out which command"), "shut down my PC.", and "Cancel the
# restart on my pc." (which the model took as turning the nightly restart off for good): power_control, which asks
# first for a restart or shutdown and gives 30 seconds to cancel. Every night / tonight are night_restart's.
_POWER_PC = r"(?:my|the|this)\s+(?:pc|computer|laptop|desktop)"
_RESTART_PC = re.compile(r"(?:restart|reboot)\s+" + _POWER_PC + r"(?:\s+now)?", re.I)
_SHUTDOWN_PC = re.compile(r"(?:shut\s*down|turn\s+off|power\s+(?:off|down)|switch\s+off)\s+" + _POWER_PC + r"(?:\s+now)?", re.I)
_CANCEL_POWER = re.compile(r"(?:cancel|stop|abort|call\s+off)\s+(?:the\s+)?(?:restart|reboot|shut\s*down|shutting\s+down|restarting)"
                           r"(?:\s+(?:on|of)\s+" + _POWER_PC + r")?|(?:don'?t|do\s+not)\s+(?:restart|reboot|shut\s*down)\s+"
                           r"(?:" + _POWER_PC + r")?(?:\s+now)?|cancel\s+(?:the\s+)?(?:pending\s+)?shutdown", re.I)


def _keys_of(said: str) -> str:
    """"Ctrl plus S" -> "ctrl+s", "the space bar" -> "space", "page down" -> "pagedown", "up arrow" -> "up"."""
    text = re.sub(r"\s+(?:arrow)$", "", said.lower().strip())
    text = re.sub(r"page\s*(up|down)", r"page\1", text)
    text = re.sub(r"space\s*bar", "space", text)
    parts = [p for p in re.split(r"\s*\+\s*|\s+plus\s+|\s+", text) if p]
    return "+".join(parts)


def everyday_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    if (message or "").strip().endswith("?") and re.match(r"\s*remember\b", message or "", re.I):
        return None                                      # "remember that?": a question, not a fact to keep
    said = _said(message)
    if not said or len(said) > 200:
        return None
    if _RESTART_PC.fullmatch(said):
        return "power_control", {"action": "restart"}
    if _SHUTDOWN_PC.fullmatch(said):
        return "power_control", {"action": "shutdown"}
    if _CANCEL_POWER.fullmatch(said):
        return "power_control", {"action": "cancel"}
    if _EMAIL.fullmatch(said):
        return "check_email", {}
    if _REMINDERS.fullmatch(re.sub(r"\s+(?:today|tomorrow|this\s+week|for\s+(?:today|tomorrow))$", "", said, flags=re.I)):
        return "list_reminders", {}
    found = _PRESS.fullmatch(said)
    if found and not re.fullmatch(r"(?:press|hit|tap|push)\s+(?:the\s+)?(?:play|pause|[a-z0-9])", said, re.I):
        return "pc_keys", {"keys": _keys_of(found.group("keys"))}
    found = _TIMER_START.fullmatch(said)
    if found:
        minutes = minutes_in(found.group("d1") or found.group("d2") or "")
        label = next((g for g in (found.group("l2"), found.group("l4"), found.group("l1"), found.group("l3")) if g), "")
        if minutes > 0 and label.lower() not in ("a", "an", "the", "new"):
            return "timer", {"action": "start", "minutes": minutes, **({"label": label.strip().title()} if label else {})}
    if _TIMER_LIST.fullmatch(said):
        return "timer", {"action": "list"}
    found = _TIMER_STOP.fullmatch(said)
    if found:
        label = (found.group("label") or "").strip()
        return "timer", {"action": "stop", **({"label": label.title()} if label and label not in ("all", "all the", "every") else {})}
    found = _CD_ADD.fullmatch(said)
    if found and not re.search(r"\bwidget\b", said, re.I):
        return "add_countdown", {"event": found.group("event").strip()}
    found = _CD_HOW.fullmatch(said)
    if found:
        return "how_long_until", {"event": (found.group("event") or found.group("event2")).strip()}
    if _CD_LIST.fullmatch(said):
        return "list_countdowns", {}
    if _GAME_OFF.fullmatch(said):
        return "set_mode", {"mode": "normal"}
    if _GAME_ON.fullmatch(said):
        return "set_mode", {"mode": "gaming"}
    if _CLAP_OFF.fullmatch(said):
        return "wake_launch", {"action": "claps_off"}
    if _CLAP_ON.fullmatch(said):
        return "wake_launch", {"action": "claps_on"}
    found = _REMEMBER.fullmatch(said)
    if found:
        return "remember", {"value": _owner_words(found.group("a") or found.group("b")), "category": "general"}
    if _ALARMS.fullmatch(said):
        return "wake_alarm", {"action": "status"}
    if _PC.fullmatch(said):
        return "system_status", {"detail": "summary"}
    if _JARVIS_UPDATE.fullmatch(said):
        return "check_jarvis_update", {}
    if _APP_UPDATES.fullmatch(said):
        return "check_updates", {}
    found = _WEATHER.fullmatch(said)
    if found:
        args: Dict[str, Any] = {}
        place = (found.group("place") or "").strip(" ,")
        if place and place.lower() not in ("here", "my area", "my city", "my town", "today", "tomorrow", "the week"):
            args["location"] = place
        when = " ".join(x for x in (found.group("when"), found.group("when2")) if x).lower()
        if found.group("f") == "forecast" or found.group("r") or found.group("u") or any(
                w in when for w in ("tomorrow", "week", "forecast", "tonight")) or re.search(r"\b(?:rain|snow)\b", said, re.I):
            args["include_forecast"] = True
        return "weather", args
    return None


__all__ = ["everyday_said", "minutes_in"]
