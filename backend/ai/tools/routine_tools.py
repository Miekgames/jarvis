"""The wake-up and goodnight routines by voice (3.0, the owner's list 74 and 75).

  "wake me up at 7", "wake me up at 6:30 on weekdays", "set my alarm for 7am", "wake me up with Here Comes the Sun"
  "what time's my alarm?", "turn off my alarm"; while it rings: "snooze", "I'm up" / "stop"
  "goodnight", "goodnight, wake me at 7", "goodnight, shut down"   (services/goodnight.py)

"Wrap up my day" stays the day's recap; "goodnight" is now the routine.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from ...services.wake_routine import days_words, describe, parse_days, parse_time
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis|thanks|thank\s+you))+$", re.I)
_WORD_HOUR = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_TIME = (r"(?P<time>(?:\d{1,2}(?:[:.]\d{2})?|" + _WORD_HOUR + r"(?:\s+(?:o'?clock|fifteen|thirty|forty[\s-]five|oh\s+five|"
         r"twenty|forty|fifty))?)\s*(?:a\.?\s?m\.?|p\.?\s?m\.?|in\s+the\s+morning)?|noon|"
         r"(?:half|quarter)\s+past\s+(?:\d{1,2}|" + _WORD_HOUR + r"))")
_DAYS = (r"(?P<days>(?:\s+(?:every\s*day|daily|every\s+morning|on\s+weekdays|weekdays|every\s+weekday|at\s+weekends|"
         r"on\s+weekends|weekends|(?:on\s+|every\s+)?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)days?(?:\s*(?:,|and)\s*)?)+)))?")
_SET = re.compile(r"(?:wake\s+me(?:\s+up)?|get\s+me\s+up|set\s+(?:an?\s+|my\s+|the\s+)?(?:wake[-\s]?up\s+)?alarm"
                  r"(?:\s+clock)?(?:\s+(?:for|to))?)\s+(?:at\s+|for\s+)?" + _TIME + r"(?:\s+tomorrow(?:\s+morning)?)?"
                  + _DAYS + r"(?:\s+(?:with|to)\s+(?P<song>.{2,80}))?", re.I)
_SONG = re.compile(r"(?:wake\s+me(?:\s+up)?\s+(?:with|to)|set\s+my\s+(?:wake[-\s]?up\s+|alarm\s+)?song\s+to|"
                   r"(?:use|play)\s+(?P<q>.{2,80}?)\s+(?:for|as)\s+my\s+(?:wake[-\s]?up\s+|alarm\s+)song)\s*"
                   r"(?P<song>.{0,80})", re.I)
_OFF = re.compile(r"(?:turn\s+off|cancel|delete|remove|disable|clear|switch\s+off)\s+(?:my\s+|the\s+)?(?:wake[-\s]?up\s+)?"
                  r"alarm(?:\s+for\s+tomorrow)?|no\s+alarm(?:\s+tomorrow)?|don'?t\s+wake\s+me(?:\s+up)?(?:\s+tomorrow)?",
                  re.I)
_STATUS = re.compile(r"(?:what\s+time\s+is|what\s+time'?s|when'?s|when\s+is|what'?s)\s+my\s+(?:wake[-\s]?up\s+)?alarm(?:\s+set\s+for)?|"
                     r"is\s+my\s+(?:wake[-\s]?up\s+)?alarm\s+(?:set|on)|did\s+you\s+set\s+my\s+alarm", re.I)
_SNOOZE = re.compile(r"snooze(?:\s+(?:it|that|the\s+alarm))?|(?:five|5|nine|9|ten|10)\s+more\s+minutes|let\s+me\s+sleep", re.I)
_UP = re.compile(r"(?:ok(?:ay)?[,\s]+)?i'?m\s+(?:up|awake)|(?:stop|turn\s+off|shut\s+off|switch\s+off|kill)\s+"
                 r"(?:the\s+|my\s+|that\s+)?(?:alarm|music)|stop(?:\s+it)?|good\s+morning(?:\s+jarvis)?", re.I)
_NIGHT = re.compile(r"(?:good\s*night|night\s+night|nighty\s+night|bed\s*time|time\s+for\s+bed)(?:\s+jarvis)?"
                    r"(?P<rest>(?:[\s,.;]+(?:and\s+)?(?:shut\s+(?:it\s+|everything\s+)?down(?:\s+(?:the\s+)?(?:pc|computer))?|"
                    r"turn\s+(?:the\s+)?(?:pc|computer)\s+off|wake\s+me(?:\s+up)?\s+at\s+[\w:. ]{1,20}?))*)", re.I)
_REST_SHUT = re.compile(r"shut\s+(?:it\s+|everything\s+)?down|turn\s+(?:the\s+)?(?:pc|computer)\s+off", re.I)
_REST_WAKE = re.compile(r"wake\s+me(?:\s+up)?\s+at\s+(?P<time>[\w:. ]{1,20}?)\s*(?:$|,|and)", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("’", "'").split()).strip().rstrip("?!.").strip()
    return _TAIL.sub("", _LEAD.sub("", said, count=1)).strip(" ,")


def routine_said(message: str, wake: Any = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _said(message)
    if not said:
        return None
    if wake is not None and (wake.ringing is not None or wake.snoozed_until is not None):
        if _SNOOZE.fullmatch(said):
            return "snooze_alarm", {}
        if _UP.fullmatch(said):
            return "stop_alarm", {}
    found = _NIGHT.fullmatch(said)
    if found:
        rest = found.group("rest") or ""
        wake_at = _REST_WAKE.search(rest + " ")
        when = parse_time(wake_at.group("time")) if wake_at else ""
        if wake_at and not when:
            return None
        return "goodnight", {"shutdown": bool(_REST_SHUT.search(rest)), "alarm_time": when or ""}
    if _STATUS.fullmatch(said):
        return "wake_alarm", {"action": "status"}
    if _OFF.fullmatch(said):
        return "wake_alarm", {"action": "off"}
    found = _SET.fullmatch(said)
    if found:
        when = parse_time(found.group("time"))
        if when:
            args: Dict[str, Any] = {"action": "set", "time": when}
            days = parse_days(found.group("days") or "")
            if days:
                args["days"] = days
            if found.group("song"):
                args["song"] = found.group("song").strip()
            return "wake_alarm", args
    found = _SONG.fullmatch(said)
    if found:
        song = (found.group("q") or found.group("song") or "").strip()
        if len(song) >= 2 and not re.match(r"(?:at|in|up|when|if|after|before)\b", song, re.I):
            return "wake_alarm", {"action": "song", "song": song}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "wake_alarm",
        "The wake-up alarm, which wakes the owner with the weather, their day and a song. action: set (time "
        "'HH:MM', days 0-6 with Monday 0 for a repeating one, song), song (just the song), off, status.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["set", "song", "off", "status"]},
            "time": {"type": "string", "description": "24-hour HH:MM"},
            "days": {"type": "array", "items": {"type": "integer"}},
            "song": {"type": "string"},
        }, "required": ["action"]},
        category="alarm wake up wake me morning alarm clock routine song snooze",
    )
    async def wake_alarm(ctx, action: str, time: str = "", days: Optional[list] = None, song: Optional[str] = None):
        wake = ctx.get("wake_routine")
        if wake is None:
            return fail("The wake-up alarm isn't available here.")
        if action == "status":
            return ok(await wake.alarm(), await wake.status())
        if action == "off":
            alarm = await wake.off()
            return ok(alarm, "Okay, no wake-up alarm." if alarm.get("time") else "There wasn't an alarm set.")
        if action == "song":
            alarm = await wake.set_song(song or "")
            spotify = ctx.get("spotify")
            note = "" if spotify is not None and await spotify.connected() else \
                " Spotify isn't connected yet, so until it is, the alarm plays a chime."
            return ok(alarm, f"The alarm will wake you with {alarm['song']}.{note}")
        when = parse_time(time) if time and not re.fullmatch(r"\d{2}:\d{2}", time) else time
        if not when:
            return fail("What time should I wake you?")
        alarm = await wake.set(when, [int(d) for d in days] if days else None, song)
        said = describe(alarm, wake.clock())
        if not alarm.get("song"):
            said += " Say “wake me up with” and a song to choose the music."
        return ok(alarm, said + " The PC needs to stay on (JARVIS's sleep keeps it on) for it to ring.")

    @registry.add("snooze_alarm", "Snooze the ringing wake-up alarm for nine minutes.",
                  {"type": "object", "properties": {}}, category="alarm snooze")
    async def snooze_alarm(ctx):
        wake = ctx.get("wake_routine")
        until = await wake.snooze() if wake is not None else None
        if until is None:
            return ok({}, "The alarm isn't ringing.")
        return ok({"until": until.isoformat()}, f"Snoozed till {until.strftime('%I:%M').lstrip('0')}.")

    @registry.add("stop_alarm", "Stop the wake-up alarm ('I'm up').",
                  {"type": "object", "properties": {}}, category="alarm stop up awake")
    async def stop_alarm(ctx):
        wake = ctx.get("wake_routine")
        if wake is None or not await wake.stop():
            return ok({}, "The alarm isn't ringing.")
        return ok({}, "Alarm off. Have a good day.")

    @registry.add(
        "goodnight",
        "The goodnight routine: save open work in editors, set the alarm (alarm_time HH:MM), dim the screen, and "
        "shut the PC down only if shutdown is true. Asks the owner first when it saves files or shuts down.",
        {"type": "object", "properties": {
            "shutdown": {"type": "boolean"},
            "alarm_time": {"type": "string", "description": "24-hour HH:MM, if the owner said when to wake them"},
        }},
        category="goodnight good night bed bedtime sleep routine save work shut down alarm dim",
        timeout=120.0,
    )
    async def goodnight(ctx, shutdown: bool = False, alarm_time: str = ""):
        from ...services.dictation import owner_speaking
        from ...services.goodnight import Goodnight
        from .app_tools import ask_owner

        routine: Goodnight = ctx.get("goodnight")
        if routine is None:
            return fail("The goodnight routine isn't available here.")
        if not owner_speaking():
            return fail("Only you can run the goodnight routine, at the PC or from a device allowed to control it.")
        plan = await routine.plan(shutdown=bool(shutdown), alarm_time=alarm_time or "")
        permissions = ctx.get("permissions")
        blocked = []
        if plan["save"] and permissions is not None and not permissions.allowed("apps.control"):
            blocked = [w.title for w in plan["save"]]
            plan["save"] = []
        if plan["save"] or plan["shutdown"]:
            if not await ask_owner(ctx, "goodnight", routine.summary(plan),
                                   risk=Risk.CRITICAL if plan["shutdown"] else Risk.HIGH):
                return fail("Okay, I left everything as it is.")
        result = await routine.run(plan)
        said = routine.say(result)
        if blocked:
            said += (" I didn't save " + ", ".join(blocked[:4]) + ": “Use other apps” is off in Settings > Permissions.")
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("routine.goodnight", subject="goodnight",
                                   detail={"saved": len(result["saved"]), "shutdown": result["shutdown"]})
            except Exception:
                pass
        return ok(result, said)


__all__ = ["routine_said", "days_words"]
