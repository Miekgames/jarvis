"""Telling JARVIS you're leaving (2.0.2), and what it does while you're gone.

  "I'm leaving", "I'm heading out for 2 hours", "bye Jarvis, I'm off", "leaving now"
      -> pause what's playing and lock the PC, a backup, checking itself for bugs, research
         watches, GitHub, the next thing on the leaving list, alerts to the phone.
  "I'm leaving, build me a habit tracker" -> the same, building that instead.
  "next time I leave, build me a budgeting app" / "add X to my leaving list"
  "what's on my leaving list?" / "take X off my leaving list" / "clear my leaving list"
  "don't lock the PC when I leave" / "lock the PC when I leave"
  "I'm back" / "I'm home" -> what happened while you were out (welcome_back, autonomy_tools.py).

The work is services/leaving.py. Only "I'm leaving" said about now counts: "I'm leaving for
Paris next week" or "I'm going out tonight" are left to the conversation.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

from ...services.leaving import PART_NAMES, PARTS, LeavingError
from .registry import ToolRegistry, fail, ok

_NUMBER = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
           "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_DURATION = (r"(?:about\s+|around\s+|roughly\s+|maybe\s+)?(?:\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|"
             r"eight|nine|ten|eleven|twelve|half\s+an|a\s+couple\s+of|a\s+few)\s*(?:hours?|hrs?|h|minutes?|mins?)"
             r"|a\s+(?:bit|while|little\s+while)|the\s+(?:day|night|evening|afternoon|morning)")
_GOING = (r"(?:(?:going|off|heading)\s+to\s+(?:work|school|college|uni|class|the\s+gym|the\s+store|the\s+shops?|"
          r"run\s+(?:some\s+)?errands)|"
          r"leaving|heading\s+out|going\s+out|stepping\s+out|popping\s+out|nipping\s+out|taking\s+off|"
          r"off\s+out|out\s+of\s+here|off|out)")
_LEAVE = re.compile(r"^(?:(?:ok(?:ay)?|alright|right|well|so|hey)[,\s]+)?(?:jarvis[,\s]+)?"
                    r"(?:i'?m|i\s+am|we'?re|we\s+are)\s+" + _GOING +
                    r"(?:\s+now)?(?:\s+for\s+(?P<duration>" + _DURATION + r"))?(?:\s+now)?(?P<rest>.*)$", re.I | re.S)
_LEAVING_NOW = re.compile(r"^(?:(?:ok(?:ay)?|alright|right)[,\s]+)?(?:leaving|heading\s+out|off\s+out|off)\s+now"
                          r"(?:\s+for\s+(?P<duration>" + _DURATION + r"))?(?P<rest>.*)$", re.I | re.S)
# "..., back in an hour" / "back at 6" / "be back by 5:30pm": how long they'll be out, said after.
_BACK_WHEN = re.compile(r"^[\s,.;:!-]*(?:and\s+)?(?:i'?ll\s+be\s+|i\s+will\s+be\s+|i\s+should\s+be\s+|should\s+be\s+|"
                        r"be\s+)?back\s+(?:in\s+(?P<in>" + _DURATION + r")|(?:at|by|around|about|for)\s+"
                        r"(?P<at>\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?|noon|midday|midnight|lunch|dinner(?:\s*time)?))",
                        re.I)


def _now() -> datetime:
    return datetime.now()


def _until(at: str) -> int:
    """Minutes from now until "6", "5:30pm", "noon" -- the next time it comes round."""
    text = at.lower().replace(".", "").replace(" ", "")
    named = {"noon": (12, 0), "midday": (12, 0), "midnight": (0, 0), "lunch": (12, 30), "dinner": (18, 0),
             "dinnertime": (18, 0)}
    if text in named:
        hour, minute = named[text]
        candidates = [(hour, minute)]
    else:
        clock = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?([ap]m)?", text)
        if not clock:
            return 0
        hour, minute, half = int(clock.group(1)), int(clock.group(2) or 0), clock.group(3)
        if hour > 23 or minute > 59:
            return 0
        if half:
            if hour > 12 or hour == 0:
                return 0
            candidates = [((hour % 12) + (12 if half == "pm" else 0), minute)]
        elif hour > 12:
            candidates = [(hour, minute)]
        else:
            candidates = [(hour % 12, minute), (hour % 12 + 12, minute)]   # "back at 6": whichever comes next
    now = _now()
    best = None
    for hour, minute in candidates:
        when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if when <= now:
            when += timedelta(days=1)
        if best is None or when < best:
            best = when
    return max(1, int((best - now).total_seconds() // 60)) if best else 0


_BYE_FIRST = re.compile(r"^(?:bye|goodbye|see\s+(?:you|ya)(?:\s+later|\s+soon)?|later)(?:\s+jarvis)?[,.!\s]+", re.I)
_FAREWELL = re.compile(r"^[\s,.!-]*(?:(?:bye|goodbye|see\s+(?:you|ya)(?:\s+later|\s+soon|\s+in\s+a\s+bit)?|later|"
                       r"cya|ttyl|take\s+care)(?:\s+jarvis)?[\s,.!]*)*$", re.I)
_TASK = re.compile(r"^[\s,.;:!-]*(?:and\s+)?(?:(?:can|could|would|will)\s+you\s+|please\s+|"
                   r"while\s+i'?m\s+(?:gone|out|away)[,\s]+(?:can\s+you\s+|please\s+)?)?"
                   r"(?P<task>(?:build|make|create|code|write|design|put\s+together|work\s+on|finish)\s+.{3,}?)"
                   r"[\s?.!]*(?:please)?[\s?.!]*$", re.I | re.S)

_BACK = re.compile(r"^(?:(?:ok(?:ay)?|hey|hi|hello|right|so)[,\s]+)?(?:jarvis[,\s]+)?"
                   r"(?:(?:i'?m|i\s+am|we'?re|we\s+are)\s+(?:back|home|back\s+home)(?:\s+now)?"
                   r"|(?:i'?ve|i\s+have)\s+(?:returned|got\s+back|come\s+back|got\s+home))(?:[,\s]+jarvis)?[.!]*$", re.I)

_CALL_OFF = re.compile(
    r"^(?:(?:never\s*mind|actually|nope|no|oh|ok(?:ay)?|wait|sorry|scratch\s+that|change\s+of\s+plans?)[,.!\s]+)*"
    r"(?:jarvis[,\s]+)?(?:"
    r"(?:i'?m|i\s+am|we'?re|we\s+are)\s+(?:not\s+(?:leaving|going\s+(?:out|anywhere)|heading\s+out)"
    r"|staying(?:\s+(?:in|home|here|put))?)(?:\s+after\s+all)?(?:\s+now)?"
    r"|(?:i|we)\s+(?:changed\s+(?:my|our)\s+minds?|decided\s+to\s+stay)(?:[,.\s]+(?:i'?m|we'?re)\s+staying)?"
    r"|(?:cancel|call\s+off|forget)\s+(?:the\s+|my\s+)?(?:leaving|i'?m\s+leaving|away\s+mode|trip))"
    r"(?:[,\s]+jarvis)?[.!]*$", re.I)

_WHAT_HAPPENED = re.compile(r"^(?:(?:ok(?:ay)?|so|hey|right)[,\s]+)?(?:jarvis[,\s]+)?(?:what\s+(?:happened|did\s+you\s+do|"
                            r"went\s+on|did\s+i\s+miss|came\s+in)|anything\s+(?:happen|new))\s+(?:while|when)\s+i\s+(?:was|were)\s+"
                            r"(?:out|gone|away)(?:[,\s]+jarvis)?\??$", re.I)

_NEXT_TIME = re.compile(r"^(?:(?:the\s+)?next\s+time\s+(?:i\s+(?:leave|go\s+out|head\s+out)|i'?m\s+(?:out|gone|away|"
                        r"leaving))|when\s+i\s+(?:next\s+leave|leave\s+next))[,\s]+(?:(?:can|could|would)\s+you\s+|"
                        r"please\s+)?(?P<task>.{3,}?)[\s?.!]*$", re.I | re.S)
_ADD = re.compile(r"^(?:add|put)\s+(?P<task>.{3,}?)\s+(?:to|on)\s+(?:my|the)\s+(?:leaving|away)\s+list[.!]*$", re.I | re.S)
_LIST = re.compile(r"^(?:what'?s|what\s+is|show(?:\s+me)?|read(?:\s+me)?|list|open)\s+(?:on\s+)?(?:my|the)\s+"
                   r"(?:leaving|away)\s+list\??$|^what\s+(?:will|do|would)\s+you\s+do\s+(?:when|while|after)\s+"
                   r"i(?:'m|\s+am)?\s+(?:leave|gone|away|out)\??$", re.I)
_REMOVE = re.compile(r"^(?:take|remove|delete|drop|cross)\s+(?P<which>.+?)\s+(?:off|from)\s+(?:my|the)\s+"
                     r"(?:leaving|away)\s+list[.!]*$", re.I | re.S)
_REMIND_BACK = re.compile(r"^(?:(?:can|could|would)\s+you\s+|please\s+)?(?:(?:when|once|as\s+soon\s+as)\s+(?:i'?m|i\s+am|i\s+get|i\s+come)\s+"
                          r"(?:back|home)(?:\s+home)?[,\s]+(?:(?:can|could|would)\s+you\s+|please\s+)?remind\s+me\s+(?:to\s+)?"
                          r"(?P<a>.{2,}?)|remind\s+me\s+(?:to\s+)?(?P<b>.{2,}?)\s+(?:when|once|as\s+soon\s+as)\s+"
                          r"(?:i'?m|i\s+am|i\s+get|i\s+come)\s+(?:back|home)(?:\s+home)?)[\s?.!]*(?:please)?[\s?.!]*$", re.I | re.S)
_FORGET_BACK = re.compile(r"^(?:don'?t|do\s+not|no\s+need\s+to)\s+remind\s+me\s+(?:to\s+|about\s+)?(?P<which>.{2,}?)\s+when\s+"
                          r"(?:i'?m|i\s+am|i\s+get|i\s+come)\s+(?:back|home)[.!]*$", re.I | re.S)
_CLEAR = re.compile(r"^(?:clear|empty|wipe)\s+(?:my|the)\s+(?:leaving|away)\s+list[.!]*$", re.I)
_LOCK_SETTING = re.compile(r"^(?P<no>(?:don'?t|do\s+not|stop)\s+)?(?:lock(?:ing)?|pause|pausing)\s+(?:the\s+|my\s+)?"
                           r"(?:pc|computer|music|media)(?:\s+(?:or|and)\s+(?:the\s+|my\s+)?(?:pc|computer|music|"
                           r"media))?\s+when\s+i\s+(?:leave|go\s+out|head\s+out)[.!]*$", re.I)


def _minutes(duration: str) -> int:
    text = (duration or "").lower().strip()
    if not text:
        return 0
    if re.search(r"\b(?:bit|while)\b", text):
        return 0
    named = {"the day": 8 * 60, "the night": 12 * 60, "the evening": 4 * 60, "the afternoon": 4 * 60,
             "the morning": 4 * 60}
    if text in named:
        return named[text]
    if "half an" in text:
        return 30
    if "couple of" in text:
        amount = 2.0
    elif "a few" in text:
        amount = 3.0
    else:
        found = re.search(r"\d+(?:\.\d+)?", text)
        word = re.search(r"\b(" + "|".join(_NUMBER) + r")\b", text)
        amount = float(found.group()) if found else float(_NUMBER.get(word.group(1), 1) if word else 1)
    return int(amount * (60 if re.search(r"\bh(?:ours?|rs?)?\b", text) else 1))


def leave_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = re.sub(r"[’‘]", "'", (message or "").strip())
    if not said or len(said) > 300:
        return None
    if _CALL_OFF.match(said):
        return "leaving_call_off", {}
    if _BACK.match(said) or _WHAT_HAPPENED.match(said):
        return "welcome_back", {}
    if _LIST.match(said):
        return "leaving_list", {}
    m = _FORGET_BACK.match(said)
    if m:
        return "leaving_forget_reminder", {"which": m.group("which").strip()}
    m = _REMIND_BACK.match(said)
    if m:
        return "leaving_remind", {"text": (m.group("a") or m.group("b")).strip()}
    if _CLEAR.match(said):
        return "leaving_remove", {"which": "everything"}
    m = _REMOVE.match(said)
    if m:
        return "leaving_remove", {"which": m.group("which").strip()}
    m = _ADD.match(said) or _NEXT_TIME.match(said)
    if m:
        return "leaving_add", {"task": m.group("task").strip()}
    m = _LOCK_SETTING.match(said)
    if m:
        return "leaving_setting", {"part": "secure", "on": not m.group("no")}

    said = _BYE_FIRST.sub("", said)
    m = _LEAVE.match(said) or _LEAVING_NOW.match(said)
    if not m:
        return None
    rest = m.group("rest") or ""
    arguments: Dict[str, Any] = {}
    minutes = _minutes(m.group("duration") or "")
    back = _BACK_WHEN.match(rest)
    if back:
        minutes = minutes or (_minutes(back.group("in")) if back.group("in") else _until(back.group("at")))
        rest = rest[back.end():]
    if minutes:
        arguments["minutes"] = minutes
    if _FAREWELL.match(rest):
        return "im_leaving", arguments
    task = _TASK.match(rest)
    if task:
        return "im_leaving", {**arguments, "task": task.group("task").strip()}
    return None                                # "I'm leaving for Paris next week": not now


def _to(text: str) -> str:
    """"to call the bank", but "about the parcel" / "that the shop shuts at 6" as they were said."""
    return text if re.match(r"(?:about|that|of)\s", text, re.I) else "to " + text


def describe_overview(view: Dict[str, Any]) -> str:
    options, queue = view["options"], view["queue"]
    on = [PART_NAMES[p] for p in PARTS if options.get(p)]
    off = [PART_NAMES[p] for p in PARTS if not options.get(p)]
    lines = []
    lines.append(("When you say “I'm leaving” I'll do " + "; ".join(on) + ".") if on
                 else "When you say “I'm leaving” I won't do anything: every part is switched off.")
    if off:
        lines.append("Switched off: " + "; ".join(off) + ".")
    if view.get("reminders"):
        lines.append("When you're back I'll remind you: " + "; ".join(r["text"] for r in view["reminders"]) + ".")
    if queue:
        lines.append("On the leaving list, next first: " + "; ".join(f"“{i['task']}”" for i in queue) + ".")
    elif options.get("todo"):
        lines.append("The leaving list is empty: say “next time I leave, build me …” to add something.")
    return " ".join(lines)


def register(registry: ToolRegistry) -> None:
    def _service(ctx):
        return ctx.get("leaving")

    @registry.add(
        "im_leaving",
        "The owner is leaving now ('I'm leaving', 'I'm heading out for 2 hours', 'bye, I'm off'): pause what's "
        "playing and lock the PC, do JARVIS's upkeep (backup, test itself, research watches, GitHub), build "
        "the next thing on the leaving list (or `task` if they said one), and send alerts to their phone. "
        "Not for leaving at some later time.",
        {"type": "object", "properties": {
            "task": {"type": "string", "description": "Something to build while they're out, if they said one"},
            "minutes": {"type": "integer", "description": "How long they'll be out, if they said"},
        }},
        category="leaving leave going out away bye lock upkeep while gone",
    )
    async def im_leaving(ctx, task: str = "", minutes: int = 0):
        service = _service(ctx)
        if service is None:
            return fail("I can't do anything while you're out here.")
        try:
            done = await service.leave(task=(task or "").strip(), minutes=int(minutes or 0))
        except LeavingError as exc:
            return fail(str(exc))
        return ok({"left_at": done["record"]["left_at"], "todo": done["record"].get("todo")}, done["said"])

    @registry.add(
        "leaving_list",
        "What JARVIS will do when the owner says they're leaving, and the leaving list of things to build "
        "then.",
        {"type": "object", "properties": {}},
        category="leaving list away todo queue",
    )
    async def leaving_list(ctx):
        service = _service(ctx)
        if service is None:
            return fail("There's no leaving list here.")
        view = await service.overview()
        return ok({"options": view["options"], "queue": view["queue"]}, describe_overview(view))

    @registry.add(
        "leaving_add",
        "Add something to build next time the owner leaves: 'next time I leave, build me a habit tracker'.",
        {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]},
        category="leaving list add queue away todo next time",
    )
    async def leaving_add(ctx, task: str):
        service = _service(ctx)
        if service is None:
            return fail("There's no leaving list here.")
        try:
            item = await service.add(task)
        except LeavingError as exc:
            return fail(str(exc))
        count = len(await service.queue())
        options = await service.options()
        note = "" if options.get("todo") else " (Building from the list is switched off for now.)"
        return ok(item, f"Added to your leaving list: “{item['task']}”"
                        + (f" ({count} on it, next first)." if count > 1 else ". I'll build it next time you leave.")
                        + note)

    @registry.add(
        "leaving_remove",
        "Take something off the leaving list ('take the habit tracker off my leaving list'), or `everything` to "
        "clear it.",
        {"type": "object", "properties": {"which": {"type": "string"}}, "required": ["which"]},
        category="leaving list remove clear queue",
    )
    async def leaving_remove(ctx, which: str):
        service = _service(ctx)
        if service is None:
            return fail("There's no leaving list here.")
        if re.fullmatch(r"\s*(?:everything|all|it all|the lot|the whole list)\s*", which or "", re.I):
            count = await service.clear()
            return ok({"cleared": count}, f"Cleared the leaving list ({count} thing{'s' if count != 1 else ''}).")
        try:
            item = await service.remove(which)
        except LeavingError as exc:
            return fail(str(exc))
        return ok(item, f"Took “{item['task']}” off your leaving list.")

    @registry.add(
        "leaving_call_off",
        "The owner said they were leaving but isn't going after all ('never mind, I'm staying', 'I'm not "
        "leaving after all'): out of away mode now, and a lock still to come is skipped. Nothing already "
        "started is undone.",
        {"type": "object", "properties": {}},
        category="leaving cancel stay staying not leaving never mind call off away mode",
    )
    async def leaving_call_off(ctx):
        service = _service(ctx)
        if service is None:
            return fail("I can't call off leaving here.")
        done = await service.call_off()
        if done is None:
            return ok({"out": False}, "You're not out, so there's nothing to call off.")
        return ok({"out": False, "called_off": True}, done["said"])

    @registry.add(
        "leaving_remind",
        "Remind the owner of something when they're back: 'when I'm back, remind me to call the bank', 'remind "
        "me to take the bins in when I get home'. Said in the welcome-back note and the 'I'm back' account. Not "
        "for a reminder at a set time (that's a normal reminder).",
        {"type": "object", "properties": {"text": {"type": "string", "description": "What to remind them of"}},
         "required": ["text"]},
        category="leaving remind reminder when back home return",
    )
    async def leaving_remind(ctx, text: str):
        service = _service(ctx)
        if service is None:
            return fail("I can't keep a reminder for when you're back here.")
        try:
            item = await service.remind(text)
        except LeavingError as exc:
            return fail(str(exc))
        return ok(item, f"I'll remind you {_to(item['text'])} when you're back.")

    @registry.add(
        "leaving_forget_reminder",
        "Drop a reminder kept for when the owner is back ('don't remind me to call the bank when I'm back').",
        {"type": "object", "properties": {"which": {"type": "string"}}, "required": ["which"]},
        category="leaving remind reminder forget cancel",
    )
    async def leaving_forget_reminder(ctx, which: str):
        service = _service(ctx)
        if service is None:
            return fail("There are no reminders for when you're back here.")
        try:
            item = await service.forget_reminder(which)
        except LeavingError as exc:
            return fail(str(exc))
        return ok(item, f"Okay, I won't remind you {_to(item['text'])}.")

    @registry.add(
        "leaving_setting",
        "Switch a part of what JARVIS does when the owner leaves on or off. part: secure (lock the PC, pause "
        "what's playing), upkeep (backup, testing itself, research watches, GitHub), todo (build from the "
        "leaving list), watch (alerts to the phone, catch-up on return).",
        {"type": "object", "properties": {
            "part": {"type": "string", "enum": list(PARTS)},
            "on": {"type": "boolean"},
        }, "required": ["part", "on"]},
        category="leaving setting lock upkeep away",
    )
    async def leaving_setting(ctx, part: str, on: bool = True):
        service = _service(ctx)
        if service is None:
            return fail("There's nothing to set here.")
        try:
            await service.set_options({part: bool(on)})
        except LeavingError as exc:
            return fail(str(exc))
        return ok({"part": part, "on": bool(on)},
                  f"{'Done' if on else 'Okay'}: when you leave I'll {'' if on else 'no longer '}do {PART_NAMES[part]}.")
