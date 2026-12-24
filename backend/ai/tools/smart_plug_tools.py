"""Smart plugs (Smart Life / Tuya: Aoycocr and other Wi-Fi plugs) -- services/smart_plugs.py.

"turn off the desk lamp", "turn the lamp off in 30 minutes", "turn on the fan for an hour", "turn off the lamp every
night at 11", "turn off the lamp when I leave", "save this as movie time", "movie time", "how much power is the
heater using". Plug words are only taken here when they name one of the owner's own plugs (as named in the Smart
Life app, from the list JARVIS keeps), say "plug", or name a scene they saved; anything else goes on to the rest of
JARVIS (kitchen timers, "turn on christmas mode", Home Assistant lights ...).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from .app_tools import ask_owner
from .registry import Risk, ToolRegistry, fail, ok

_THE = r"(?:the\s+|my\s+)?"
_ONOFF = [
    re.compile(rf"(?:turn|switch|flip|power)\s+(?P<on>on|off)\s+{_THE}(?P<name>.+)", re.I),
    re.compile(rf"(?:turn|switch|flip|power)\s+{_THE}(?P<name>.+?)\s+(?P<on>on|off)", re.I),
    re.compile(rf"(?:toggle|flip)\s+{_THE}(?P<name>.+)", re.I),
]
_STATE = re.compile(rf"is\s+{_THE}(?P<name>.+?)\s+(?:plug\s+)?(?:on|off|still\s+on)", re.I)
_POWER = re.compile(rf"(?:how\s+much\s+(?:power|electricity|energy)|how\s+many\s+watts)\s+(?:is|does)\s+{_THE}(?P<name>.+?)\s+"
                    r"(?:using|use|drawing|draw|pulling|pull|consuming)(?:\s+right\s+now|\s+now)?"
                    rf"|what(?:'s|\s+is)\s+{_THE}(?P<name2>.+?)\s+(?:drawing|pulling|using)(?:\s+right\s+now|\s+now)?", re.I)
_LIST = re.compile(r"(?:list|show)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?my\s+(?:smart\s+)?plugs|what\s+(?:smart\s+)?plugs\s+(?:do\s+i\s+have|"
                   r"have\s+i\s+got)|(?:my\s+)?smart\s+plugs|which\s+plugs\s+are\s+on", re.I)
_SETUP = re.compile(r"(?:connect|set\s+up|add|link|hook\s+up)\s+(?:to\s+)?(?:my\s+|the\s+)?(?:smart\s+(?:plugs?|home|outlets?)|"
                    r"aoyc\w*|smart\s*life|tuya)(?:\s+(?:smart\s+)?(?:plugs?|outlets?|account|app))?"
                    r"(?:\s+(?:to|with)\s+(?:you|jarvis))?", re.I)
_ALL = re.compile(r"(?:all|every|each)\s+(?:of\s+)?(?:my\s+|the\s+)?(?:smart\s+)?plugs|everything\s+plugged\s+in", re.I)
_PLUGWORD = re.compile(r"\b(?:smart\s+)?(?:plug|outlet|socket)\b", re.I)
from ...services.smart_plugs import HOT as _HOT  # noqa: E402  (things that heat: asked about first)
_ANYTHING_ON = re.compile(r"(?:is\s+)?(?:there\s+)?any(?:thing|\s+plugs?)\s+(?:still\s+|left\s+)?on|what(?:'s|\s+is)\s+(?:still\s+|left\s+)on"
                          r"|did\s+i\s+leave\s+any(?:thing|\s+plugs?)\s+on", re.I)
_EVERYTHING = ("all", "everything", "every plug", "all plugs")

# -- when ---------------------------------------------------------------------------------------------------------
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
        "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45,
        "forty-five": 45, "sixty": 60, "ninety": 90}
_AMOUNT = (r"(?P<n>\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty[- ]five|forty|"
           r"sixty|ninety|half\s+an?)\s*(?P<unit>minutes?|mins?|hours?|hrs?)")


def _c(group: str) -> str:
    return rf"(?P<{group}>\d{{1,2}}(?::\d{{2}})?\s*(?:a\.?m\.?|p\.?m\.?)?|noon|midnight)"


def _e(group: str) -> str:
    return rf"(?P<{group}>day|night|morning|evening|afternoon|weekday|weeknight|weekend(?:\s+day)?)"


_DAYPART = (r"(?P<part>tonight|tomorrow(?:\s+(?:morning|night|evening|afternoon))?|in\s+the\s+(?:morning|evening|afternoon)|"
            r"this\s+(?:evening|morning|afternoon)|at\s+night)")
_CLAUSES = [
    ("in", re.compile(rf"in\s+{_AMOUNT}", re.I)),
    ("for", re.compile(rf"for\s+(?:the\s+next\s+)?{_AMOUNT}", re.I)),
    ("every", re.compile(rf"(?:every|each)\s+{_e('every')}\s+at\s+{_c('clock')}|at\s+{_c('clock2')}\s+(?:every|each)\s+{_e('every2')}"
                         rf"|daily\s+at\s+{_c('clock3')}|at\s+{_c('clock4')}\s+daily", re.I)),
    ("at", re.compile(rf"(?:(?P<before>tomorrow|tonight)\s+)?at\s+{_c('clock')}(?:\s+{_DAYPART})?", re.I)),
]


def _amount(n: str, unit: str) -> int:
    n = re.sub(r"\s+", " ", n.lower())
    hours = unit.lower().startswith("h")
    if n.startswith("half"):
        return 30 if hours else 1
    value = int(n) if n.isdigit() else _NUM.get(n, 1)
    return value * 60 if hours else value


def _clock(word: str, hint: str = "", now: Optional[datetime] = None, repeat: bool = False) -> Optional[str]:
    """'7', '7:30pm', 'noon' -> 'HH:MM'. Without am/pm: night/evening words mean pm, morning words am; else the next
    time it's that o'clock (or, repeating, 6-11 in the morning and 12-5 in the afternoon)."""
    word = word.strip().lower().replace(".", "")
    if word in ("noon", "midnight"):
        return "12:00" if word == "noon" else "00:00"
    found = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", word)
    if not found:
        return None
    hour, minute, half = int(found.group(1)), int(found.group(2) or 0), found.group(3) or ""
    if hour > 23 or minute > 59 or (half and not 1 <= hour <= 12):
        return None
    hint = (hint or "").lower()
    if half == "pm" and hour < 12:
        hour += 12
    elif half == "am" and hour == 12:
        hour = 0
    elif not half and 1 <= hour <= 11:
        if re.search(r"night|evening|tonight|afternoon", hint):
            hour += 12
        elif "morning" in hint:
            pass
        elif repeat:
            hour += 12 if hour <= 5 else 0
        else:
            now = now or datetime.now()
            morning = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            evening = morning.replace(hour=hour + 12)
            hour += 12 if morning <= now < evening else 0
    return f"{hour:02d}:{minute:02d}"


def _when(kind: str, found: "re.Match", now: datetime) -> Optional[Dict[str, Any]]:
    g = {k: v for k, v in found.groupdict().items() if v}
    if kind == "in":
        return {"minutes": _amount(g["n"], g["unit"])}
    if kind == "for":
        return {"for_minutes": _amount(g["n"], g["unit"])}
    if kind == "every":
        every = (g.get("every") or g.get("every2") or "day").lower()
        clock = g.get("clock") or g.get("clock2") or g.get("clock3") or g.get("clock4") or ""
        repeat = ("weekdays" if every in ("weekday", "weeknight") else
                  "weekends" if every.startswith("weekend") else "daily")
        hint = every if every in ("night", "evening", "afternoon", "morning", "weeknight") else ""
        made = _clock(clock, hint, now, repeat=True)
        return {"at": made, "repeat": repeat} if made else None
    part = " ".join(filter(None, (g.get("before"), g.get("part")))).lower()
    made = _clock(g["clock"], part, now)
    if made is None:
        return None
    return {"at": made, **({"day": "tomorrow"} if "tomorrow" in part else {})}


def _timing(said: str, now: datetime) -> Tuple[Optional[Dict[str, Any]], str]:
    """The when, taken off the end or the front of what was said: ({'minutes': 30}, 'turn off the lamp')."""
    for kind, pattern in _CLAUSES:
        for shape in (rf"(?P<rest>.+?)\s+(?:{pattern.pattern})", rf"(?:{pattern.pattern})[,\s]+(?P<rest>.+)"):
            found = re.fullmatch(shape, said, re.I)
            if found:
                when = _when(kind, found, now)
                if when:
                    return when, found.group("rest").strip()
    return None, said


# -- routines -----------------------------------------------------------------------------------------------------
_ROUTINE_WHEN = (r"when(?:ever)?\s+(?P<when>i\s+(?:leave|go\s+out|head\s+out|go\s+to\s+(?:bed|sleep)|say\s+good\s*night|"
                 r"wake\s+up|get\s+up)|my\s+alarm\s+goes\s+off|the\s+alarm\s+goes\s+off)")
_ROUTINE_SET = [
    re.compile(rf"(?:turn|switch)\s+(?P<on>on|off)\s+{_THE}(?P<name>.+?)\s+{_ROUTINE_WHEN}", re.I),
    re.compile(rf"(?:turn|switch)\s+{_THE}(?P<name>.+?)\s+(?P<on>on|off)\s+{_ROUTINE_WHEN}", re.I),
]
_ROUTINE_STOP = re.compile(rf"(?:stop|don'?t|do\s+not|quit)\s+(?:turning|turn|switching|switch)\s+(?:on|off)\s+{_THE}(?P<name>.+?)\s+"
                           rf"{_ROUTINE_WHEN}", re.I)
_ROUTINE_LIST = re.compile(r"(?:what|which)\s+(?:smart\s+)?plugs\s+(?:do\s+you\s+)?(?:turn|switch)\s+(?:on|off)\s+when\s+.+"
                           r"|(?:list|show)\s+(?:me\s+)?my\s+plug\s+routines|my\s+plug\s+routines", re.I)


def _routine(when: str) -> str:
    when = when.lower()
    if re.search(r"leave|go\s+out|head\s+out", when):
        return "leaving"
    if re.search(r"bed|sleep|night", when):
        return "goodnight"
    return "wake"


# -- scenes -------------------------------------------------------------------------------------------------------
_SCENE_SAVE = [
    re.compile(r"(?:save|remember|keep)\s+(?:this|these|the\s+plugs|my\s+plugs|how\s+the\s+plugs\s+are(?:\s+now)?)\s+as\s+"
               r"(?:a\s+|the\s+)?(?:scene\s+)?(?:called\s+|named\s+)?(?P<name>.+?)(?:\s+scene)?", re.I),
    re.compile(r"(?:save|make|create)\s+(?:a\s+)?(?:plug\s+)?scene\s+(?:called|named)\s+(?P<name>.+)", re.I),
]
_SCENE_LIST = re.compile(r"(?:list|show)\s+(?:me\s+)?my\s+(?:plug\s+)?scenes|what\s+(?:plug\s+)?scenes\s+do\s+i\s+have|my\s+(?:plug\s+)?scenes", re.I)
_SCENE_DELETE = re.compile(r"(?:delete|remove|forget)\s+(?:the\s+|my\s+)?(?P<name>.+?)\s+scene", re.I)
_SCENE_RUN = re.compile(r"(?:(?:turn\s+on|start|run|activate|set|go\s+to|switch\s+to|put\s+on)\s+)?(?:the\s+|my\s+)?(?P<name>.+?)"
                        r"(?:\s+(?:scene|mode))?", re.I)

# -- plug timers by name ------------------------------------------------------------------------------------------
_TIMER_LIST = re.compile(r"(?:what|which|list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:smart\s+)?plug\s+timers(?:\s+are\s+(?:set|on))?"
                         r"|(?:my\s+)?plug\s+timers|what\s+timers\s+do\s+my\s+plugs\s+have", re.I)
_TIMER_CANCEL = re.compile(r"(?:cancel|stop|remove|delete|clear)\s+(?:the\s+|my\s+|all\s+(?:of\s+)?(?:my\s+|the\s+)?)?(?P<name>.*?)\s*"
                           r"(?:plug\s+)?timers?", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you)\s+)?", "", said,
                  flags=re.I)
    return re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I).strip()


def _clean(name: str) -> str:
    return name.strip(" .,\"'“”")


async def plug_match(message: str, service: Any, now: Optional[datetime] = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Plug words, only for the owner's own plugs and scenes (no network: the kept list)."""
    from ...services.smart_plugs import named

    said = _said(message)
    if not said or len(said) > 100:
        return None
    if _SETUP.fullmatch(said):
        return "smart_plug", {"action": "setup"}
    if service is None or not await service.connected():
        return None
    now = now or datetime.now()
    plugs = await service.known()

    def plug_or_word(name: str) -> bool:
        return bool(named(name, plugs)) or bool(_PLUGWORD.search(name))

    if _LIST.fullmatch(said):
        return "smart_plug", {"action": "list"}
    if _ANYTHING_ON.fullmatch(said):
        return "smart_plug", {"action": "on_now"}
    if _TIMER_LIST.fullmatch(said):
        return "smart_plug_timer", {"action": "list"}
    found = _TIMER_CANCEL.fullmatch(said)
    if found:
        name = _clean(found.group("name") or "")
        if not name and re.search(r"\bplug\b", said, re.I):
            return "smart_plug_timer", {"action": "cancel", "plug": "all"}
        jobs = await service.timers() if name else []
        if jobs and named(name, [{"id": j["plug_id"], "name": j["plug"]} for j in jobs]):
            return "smart_plug_timer", {"action": "cancel", "plug": name}
    if _ROUTINE_LIST.fullmatch(said):
        return "smart_plug_routine", {"action": "list"}
    found = _ROUTINE_STOP.fullmatch(said)
    if found and plug_or_word(found.group("name")):
        return "smart_plug_routine", {"action": "remove", "plug": _clean(found.group("name")),
                                      "routine": _routine(found.group("when"))}
    for pattern in _ROUTINE_SET:
        found = pattern.fullmatch(said)
        if found and plug_or_word(found.group("name")):
            return "smart_plug_routine", {"action": "set", "plug": _clean(found.group("name")),
                                          "switch": found.group("on").lower(), "routine": _routine(found.group("when"))}
    if _SCENE_LIST.fullmatch(said):
        return "smart_plug_scene", {"action": "list"}
    for pattern in _SCENE_SAVE:
        found = pattern.fullmatch(said)
        if found and _clean(found.group("name")):
            return "smart_plug_scene", {"action": "save", "name": _clean(found.group("name"))}
    found = _SCENE_DELETE.fullmatch(said)
    scene = await service.find_scene(found.group("name")) if found else None
    if scene is not None:
        return "smart_plug_scene", {"action": "delete", "name": scene["name"]}
    found = _POWER.fullmatch(said)
    if found:
        name = _clean(found.group("name") or found.group("name2") or "")
        if named(name, plugs):
            return "smart_plug", {"action": "power", "plug": name}

    when, rest = _timing(said, now)
    for pattern in _ONOFF:
        found = pattern.fullmatch(rest)
        if found is None:
            continue
        name = _clean(found.group("name"))
        action = (found.groupdict().get("on") or "toggle").lower()
        everything = bool(_ALL.fullmatch(name))
        if everything or plug_or_word(name):
            plug = "all" if everything else name
            if when is None:
                return "smart_plug", {"action": action, "plug": plug}
            if action == "toggle" or everything:
                return None                               # a timer is for one plug, on or off: left to the model
            return "smart_plug_timer", {"action": "add", "plug": plug, "switch": action, **when}
        scene = await service.find_scene(name) if when is None and action == "on" else None
        if scene is not None:
            return "smart_plug_scene", {"action": "run", "name": scene["name"]}
        return None
    if when is None:
        found = _STATE.fullmatch(said)
        if found and named(found.group("name"), plugs):
            return "smart_plug", {"action": "status", "plug": _clean(found.group("name"))}
        found = _SCENE_RUN.fullmatch(said)
        for candidate in (said, found.group("name") if found else ""):
            scene = await service.find_scene(candidate) if candidate else None
            if scene is not None:
                return "smart_plug_scene", {"action": "run", "name": scene["name"]}
    return None


# -- how careful to be ---------------------------------------------------------------------------------------------
def _risk(ctx, a: Dict[str, Any]) -> str:
    action, plug = (a.get("action") or "").lower(), (a.get("plug") or "").strip().lower()
    if action in ("status", "list", "setup", "power", "off"):
        return Risk.MEDIUM if action == "off" and plug in _EVERYTHING else Risk.LOW
    if _HOT.search(plug):
        return Risk.HIGH
    return Risk.MEDIUM if plug in _EVERYTHING else Risk.LOW


def _summary(a: Dict[str, Any]) -> str:
    plug = (a.get("plug") or "").strip()
    verb = {"on": "Turn on", "off": "Turn off"}.get((a.get("action") or "").lower(), "Flip")
    if plug.lower() in _EVERYTHING:
        return f"{verb} all of your smart plugs?"
    warn = " It sounds like something that heats up: only if it's safe to leave on." if _HOT.search(plug) else ""
    return f"{verb} the “{plug}” smart plug?{warn}"


def _switching_on(a: Dict[str, Any]) -> bool:
    """A timer or routine that turns something on, now or later ("off for an hour" turns it back on)."""
    return (a.get("switch") or "").lower() == "on" or bool(a.get("for_minutes"))


def _later_risk(ctx, a: Dict[str, Any]) -> str:
    return Risk.HIGH if a.get("action") in ("add", "set") and _switching_on(a) and _HOT.search(a.get("plug") or "") else Risk.LOW


def _later_summary(a: Dict[str, Any]) -> str:
    return (f"Set the “{a.get('plug')}” plug to turn on by itself? It sounds like something that heats up: only if "
            "it's safe to have it come on when you may not be watching.")


async def _hot_ok(ctx, plug: Dict[str, Any], words: str, said_hot: bool) -> bool:
    """The name in the app says it heats though the words didn't: ask now that that's known."""
    if said_hot or not _HOT.search(plug["name"]):
        return True
    return await ask_owner(ctx, "smart_plug", f"{words} It sounds like something that heats up: only if it's safe.",
                           risk=Risk.HIGH)


def _span(minutes: int) -> str:
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hour{'s' * (hours != 1)}"
    if minutes > 60:
        return f"{minutes // 60} h {minutes % 60} min"
    return f"{minutes} minute{'s' * (minutes != 1)}"


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus

    async def _not_connected(service) -> Optional[Any]:
        if service is None:
            return fail("Smart plugs aren't available here.")
        if not await service.connected():
            bus.publish("ui.open_panel", {"panel": "integrations"}, source="ui")
            return ok({"connected": False},
                      "To connect your smart plugs (Aoycocr and other Smart Life plugs), open Integrations → Smart "
                      "plugs: it has the steps. In short, you make a free cloud project at iot.tuya.com, link your "
                      "Smart Life app to it, and paste its Access ID and Secret there. I've opened it for you.")
        return None

    @registry.add(
        "smart_plug",
        "The owner's smart plugs (Smart Life / Tuya, e.g. Aoycocr): turn one on or off by its name in the app, "
        "flip it, say whether it's on, how much power it's drawing, list them, or say which are on (on_now: \"is "
        "anything still on?\"). action: on, off, toggle, status, power, list, on_now, setup. plug: its name, or 'all'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["on", "off", "toggle", "status", "power", "list", "on_now", "setup"]},
            "plug": {"type": "string", "description": "The plug's name as in the Smart Life app, or 'all'"},
        }, "required": ["action"]},
        permission="smarthome.control",
        risk=Risk.LOW,
        risk_for=_risk,
        confirm_summary=_summary,
        category="smart plug plugs outlet socket smart life tuya aoycocr lamp turn on off power watts switch smart home",
        timeout=40.0,
    )
    async def smart_plug(ctx, action: str = "list", plug: str = ""):
        from ...services.smart_plugs import PlugError, named

        service = ctx.get("smart_plugs")
        action = (action or "list").lower()
        if action == "setup" and service is not None and await service.connected():
            bus.publish("ui.open_panel", {"panel": "integrations"}, source="ui")
            return ok({"connected": True}, "Your smart plugs are connected: they're in Integrations → Smart plugs.")
        missing = await _not_connected(service)
        if missing is not None:
            return missing
        try:
            plugs = await service.known() or await service.refresh()
            if action == "on_now":
                on = await service.on_now()
                return ok({"on": on}, ("🔌 On right now: " + ", ".join(on) + ".") if on else "🔌 All your plugs are off.")
            if action == "list":
                listing = (await service.overview())["plugs"]
                if not listing:
                    return ok({"plugs": []}, "Your Smart Life account has no plugs I can see yet.")
                rows = [f"- {p['name']}: " + ("offline" if not p.get("online", True) else
                                              "on" if p.get("on") else "off" if p.get("on") is False else "?")
                        + (f" ({p['watts']:g} W)" if p.get("watts") is not None else "")
                        for p in listing]
                return ok({"plugs": listing}, "Your smart plugs:\n" + "\n".join(rows))
            everything = (plug or "").strip().lower() in _EVERYTHING
            if everything:
                chosen = [p for p in plugs if p.get("online", True)]
            else:
                chosen = named(plug, plugs)
                if not chosen:
                    plugs = await service.refresh()                 # named since the list was kept?
                    chosen = named(plug, plugs)
            if not chosen:
                names = ", ".join(p["name"] for p in plugs) or "none yet"
                return fail(f"I don't have a plug called “{plug}”. Yours: {names}.")
            if action in ("status", "power"):
                lines = []
                for p in chosen:
                    if not p.get("online", True):
                        lines.append(f"{p['name']} is offline")
                    elif action == "status":
                        on = await service.state(p)
                        lines.append(f"{p['name']} is " + ("on" if on else "off" if on is False else "in a state I can't read"))
                    else:
                        read = await service.readings(p)
                        lines.append(f"{p['name']} is drawing {read['watts']:g} watts" if "watts" in read else
                                     f"{p['name']} doesn't measure its power")
                return ok({"plugs": chosen}, ". ".join(lines) + ".")
            if len(chosen) > 1 and not everything:
                return fail("Which one? " + ", ".join(p["name"] for p in chosen) + ".")
            if action != "off":
                for p in chosen:
                    if not await _hot_ok(ctx, p, f"{'Turn on' if action == 'on' else 'Flip'} {p['name']}?",
                                         bool(_HOT.search(plug or ""))):
                        return fail("Okay, I left it as it is.")
            said, done = [], []
            for p in chosen:
                if not p.get("online", True):
                    said.append(f"{p['name']} is offline (unplugged, or off the Wi-Fi), so I couldn't switch it")
                    continue
                result = await service.switch(p, {"on": True, "off": False}.get(action))
                done.append(result)
                said.append(service.result_words(result))
        except PlugError as exc:
            return fail(str(exc))
        good = all(r["changed"] or r["already"] for r in done) and len(done) == len(chosen)
        message = "🔌 " + "; ".join(said) + "."
        return ok({"results": done}, message) if good or done else fail(message)

    @registry.add(
        "smart_plug_timer",
        "Timers for the owner's smart plugs: turn a plug on or off in N minutes, at a time of day (today, or "
        "tomorrow), or every day/weekday/weekend at a time; or switch it now and back after N minutes (for_minutes); "
        "list or cancel them. at is 24-hour HH:MM.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["add", "list", "cancel"]},
            "plug": {"type": "string", "description": "The plug's name, or 'all' to cancel every timer"},
            "switch": {"type": "string", "enum": ["on", "off"]},
            "minutes": {"type": "integer", "description": "From now"},
            "at": {"type": "string", "description": "24-hour HH:MM"},
            "day": {"type": "string", "enum": ["", "today", "tomorrow"]},
            "repeat": {"type": "string", "enum": ["", "daily", "weekdays", "weekends"]},
            "for_minutes": {"type": "integer", "description": "Switch it now, and back after this many minutes"},
        }, "required": ["action"]},
        permission="smarthome.control",
        risk=Risk.LOW,
        risk_for=_later_risk,
        confirm_summary=_later_summary,
        category="smart plug timer schedule later every night morning minutes lamp turn off on at",
        timeout=40.0,
    )
    async def smart_plug_timer(ctx, action: str = "list", plug: str = "", switch: str = "off", minutes: int = 0,
                               at: str = "", day: str = "", repeat: str = "", for_minutes: int = 0):
        from ...services.smart_plugs import PlugError, timer_says

        service = ctx.get("smart_plugs")
        missing = await _not_connected(service)
        if missing is not None:
            return missing
        action = (action or "list").lower()
        said_hot = bool(_HOT.search(plug or ""))
        try:
            if action == "list":
                jobs = await service.timers()
                if not jobs:
                    return ok({"timers": []}, "No plug timers are set.")
                return ok({"timers": jobs}, "Plug timers:\n" + "\n".join(f"- {j['says']}" for j in jobs))
            if action == "cancel":
                gone = await service.cancel_timers(plug or "all")
                if not gone:
                    return fail(f"There's no plug timer for “{plug}”." if plug and plug != "all" else "No plug timers are set.")
                now = service.clock()
                return ok({"cancelled": gone}, "Cancelled: " + "; ".join(timer_says(j, now) for j in gone) + ".")
            target = await service.find(plug)
            if for_minutes:
                now_on = (switch or "on").lower() != "off"
                if not await _hot_ok(ctx, target, f"Switch {target['name']} {'on now' if now_on else 'off, and back on later'}?", said_hot):
                    return fail("Okay, I left it as it is.")
                result = await service.switch(target, now_on)
                job = await service.add_timer(target["name"], not now_on, minutes=int(for_minutes))
                return ok({"result": result, "timer": job},
                          f"🔌 {service.result_words(result)}; it goes {'off' if now_on else 'back on'} in "
                          f"{_span(int(for_minutes))} (at {job['says'].split(' at ', 1)[1]}).")
            on = (switch or "off").lower() == "on"
            if on and not await _hot_ok(ctx, target, f"Set {target['name']} to turn on by itself later?", said_hot):
                return fail("Okay, no timer.")
            job = await service.add_timer(target["name"], on, minutes=int(minutes or 0), at=at, day=day, repeat=repeat)
        except PlugError as exc:
            return fail(str(exc))
        if job.get("already"):
            return ok({"timer": job}, f"That timer's already set: {job['says']}.")
        return ok({"timer": job}, f"⏲️ Okay: {job['says']}. Say “cancel the {job['plug']} timer” to stop it.")

    @registry.add(
        "smart_plug_routine",
        "Make a smart plug part of a routine: turned on or off when the owner leaves (\"I'm leaving\"), says "
        "goodnight, or when their wake-up alarm goes off. action: set, remove, list. routine: leaving, goodnight, wake.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["set", "remove", "list"]},
            "routine": {"type": "string", "enum": ["leaving", "goodnight", "wake"]},
            "plug": {"type": "string"},
            "switch": {"type": "string", "enum": ["on", "off"]},
        }, "required": ["action"]},
        permission="smarthome.control",
        risk=Risk.LOW,
        risk_for=_later_risk,
        confirm_summary=_later_summary,
        category="smart plug routine leaving goodnight wake up alarm when i leave lamp",
        timeout=40.0,
    )
    async def smart_plug_routine(ctx, action: str = "list", routine: str = "", plug: str = "", switch: str = "off"):
        from ...services.smart_plugs import ROUTINES, PlugError

        service = ctx.get("smart_plugs")
        missing = await _not_connected(service)
        if missing is not None:
            return missing
        action = (action or "list").lower()
        try:
            if action == "list":
                kept = await service.routines()
                rows = [f"- {ROUTINES[r]}: " + ", ".join(f"{p['name']} {'on' if p['on'] else 'off'}" for p in items)
                        for r, items in kept.items() if items]
                if not rows:
                    return ok({"routines": kept}, "None of your plugs are part of a routine yet. Try “turn off the "
                                                  "lamp when I leave”.")
                return ok({"routines": kept}, "Your plugs in routines:\n" + "\n".join(rows))
            if routine not in ROUTINES:
                return fail("Plugs can be part of leaving, goodnight, or your wake-up alarm.")
            if action == "remove":
                return ok({}, await service.set_routine(routine, plug, None))
            on = (switch or "off").lower() == "on"
            if on:
                target = await service.find(plug)
                if not await _hot_ok(ctx, target, f"Turn {target['name']} on {ROUTINES[routine]}?", bool(_HOT.search(plug or ""))):
                    return fail("Okay, I left it out.")
            return ok({}, "🔌 " + await service.set_routine(routine, plug, on))
        except PlugError as exc:
            return fail(str(exc))

    @registry.add(
        "smart_plug_scene",
        "Scenes for the owner's smart plugs: save how every plug is right now under a name (\"save this as movie "
        "time\"), put them back that way later (\"movie time\"), list or delete scenes.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["save", "run", "delete", "list"]},
            "name": {"type": "string"},
        }, "required": ["action"]},
        permission="smarthome.control",
        risk=Risk.LOW,
        category="smart plug scene movie time mode save plugs lamp",
        timeout=60.0,
    )
    async def smart_plug_scene(ctx, action: str = "list", name: str = ""):
        from ...services.smart_plugs import PlugError

        service = ctx.get("smart_plugs")
        missing = await _not_connected(service)
        if missing is not None:
            return missing
        action = (action or "list").lower()
        try:
            if action == "list":
                scenes = await service.scenes()
                if not scenes:
                    return ok({"scenes": []}, "No plug scenes yet. Set the plugs how you like them, then say “save "
                                              "this as movie time”.")
                return ok({"scenes": scenes}, "Your plug scenes:\n" + "\n".join(
                    f"- {s['name']}: " + ", ".join(f"{p['name']} {'on' if p['on'] else 'off'}" for p in s["plugs"])
                    for s in scenes))
            if action == "save":
                scene = await service.save_scene(name)
                return ok({"scene": scene}, f"🔌 Saved “{scene['name']}”: " + ", ".join(
                    f"{p['name']} {'on' if p['on'] else 'off'}" for p in scene["plugs"])
                    + f". Say “{scene['name']}” to put them back like this.")
            if action == "delete":
                return ok({}, f"Deleted the “{await service.delete_scene(name)}” scene.")
            scene = await service.find_scene(name)
            if scene is not None:
                hot = [p for p in scene["plugs"] if p["on"] and _HOT.search(p["name"])]
                if hot and not await ask_owner(ctx, "smart_plug_scene", f"“{scene['name']}” turns on "
                                               + ", ".join(p["name"] for p in hot)
                                               + ". It sounds like something that heats up: only if it's safe.",
                                               risk=Risk.HIGH):
                    return fail("Okay, I left the plugs as they are.")
            done = await service.run_scene(name)
        except PlugError as exc:
            return fail(str(exc))
        return ok(done, f"🔌 {done['scene']['name']}: " + "; ".join(done["done"]) + ".")


__all__ = ["plug_match", "register"]
