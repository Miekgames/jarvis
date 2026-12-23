"""Loops by saying it: any task, again and again.

"Remind me to drink water every hour", "every morning at 8, summarise my
unread emails", "check if my website is up every 2 hours", "every 30
minutes, check my email and tell me if anything is urgent", "take a
screenshot every 10 minutes until 5pm", "every Friday at 5, tell me what I
got done this week"; "what loops do I have?", "pause the water loop",
"resume it", "stop the website loop".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...services.loops import HOURS_CLAUSE, UNTIL_CLAUSE, describe, every_said, hours_said, nickname, until_said
from .registry import ToolRegistry, fail, ok

_DAYS = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekday|weekend|day|morning|evening|night|afternoon|week|month)s?"
_AT = r"(?:\s+(?:at|around)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?)?"
_INTERVAL = (r"every\s+(?:\d+(?:\.\d+)?\s+|a\s+|an\s+|one\s+|two\s+|three\s+|four\s+|five\s+|six\s+|eight\s+|ten\s+|"
             r"twelve\s+|fifteen\s+|twenty\s+|thirty\s+|forty[- ]five\s+|half\s+an\s+|ninety\s+)?(?:second|sec|minute|min|hour|hr)s?")
_CALENDAR = (rf"(?:every|each)\s+{_DAYS}(?:\s+and\s+{_DAYS})*{_AT}|(?:daily|nightly|weekly){_AT}"
             rf"|(?:on\s+)?(?:mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays|weekdays|weekends){_AT}")
_CADENCE = rf"(?P<every>{_INTERVAL}|{_CALENDAR})"
_EXTRAS = rf"(?P<extras>(?:\s*,?\s+(?:{HOURS_CLAUSE}|{UNTIL_CLAUSE}))*)"
_REMIND = r"(?:remind\s+me|tell\s+me|notify\s+me|ping\s+me|nudge\s+me|alert\s+me)\s+(?:to|that|about)\s+"

_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    ("list", re.compile(r"what\s+loops\s+(?:do\s+i\s+have|are\s+(?:running|on))|(?:list|show)\s+(?:me\s+)?(?:my\s+)?loops", re.I)),
    ("pause", re.compile(r"(?:pause|hold|mute|snooze)\s+(?:the\s+|my\s+)?(?P<what>.*?)\s*loop", re.I)),
    ("resume", re.compile(r"(?:resume|unpause|restart|turn\s+back\s+on)\s+(?:the\s+|my\s+)?(?P<what>.*?)\s*loop", re.I)),
    ("stop", re.compile(r"(?:stop|end|cancel|delete|remove)\s+(?:the\s+|my\s+)?(?P<what>.+?)\s+loop|"
                        r"stop\s+(?:reminding|telling|nudging|pinging)\s+me\s+(?:to\s+|about\s+)?(?P<what2>.+)", re.I)),
    # "every hour, remind me to drink water" / "every morning at 8, summarise my emails"
    ("first", re.compile(rf"{_CADENCE}\s*,?\s+(?P<what>.+?){_EXTRAS}", re.I)),
    # "remind me every hour to drink water"
    ("middle", re.compile(rf"(?:remind|tell|notify|ping|nudge|alert)\s+me\s+{_CADENCE}\s+(?:to|that|about)\s+(?P<what>.+?){_EXTRAS}", re.I)),
    # "check if my website is up every 2 hours until 5pm"
    ("last", re.compile(rf"(?P<what>.+?)\s*,?\s+{_CADENCE}{_EXTRAS}", re.I)),
]
# Not a request to do something: a question, or something the owner does.
_NOT_ASKING = re.compile(r"^(?:what|how|why|when|who|where|which|is|are|was|were|do|does|did|can|could|should|will|"
                         r"would|i|i'm|i'd|we|you|he|she|they|it|there|my|our|his|her|their)\b", re.I)
# Better handled elsewhere: scheduled research reports what changed.
_RESEARCH = re.compile(r"^(?:research|keep\s+(?:an\s+)?eye\s+on|keep\s+track\s+of|follow|watch)\b", re.I)


def loop_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    raw = " ".join((message or "").strip().replace("’", "'").split())
    if raw.endswith("?"):
        return None if not re.match(r"(?:what\s+loops|list|show)", raw, re.I) else loop_said(raw.rstrip("?"))
    said = raw.rstrip("!.")
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    said = re.sub(r"^(?:start\s+a\s+loop|make\s+(?:a|me\s+a)\s+loop|loop)\s*(?::|to|that)?\s*", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = {k: (v or "").strip() for k, v in m.groupdict().items()}
        if action == "list":
            return "list_loops", {}
        if action in ("pause", "resume"):
            return "pause_loop", {"what": g.get("what", ""), "paused": action == "pause"}
        if action == "stop":
            # "Stop telling me when my PC is full", "stop telling me about homework": proactive mode's, not a loop.
            if g.get("what2"):
                from .personal_assistant_tools import announce_kind

                if re.match(r"(?:when|if|that)\b", g["what2"], re.I) or announce_kind(g["what2"]):
                    return None
            return "stop_loop", {"what": g.get("what") or g.get("what2", "")}
        what = g["what"].strip(" ,")
        if not what or _NOT_ASKING.match(what) or _RESEARCH.match(what):
            return None
        if re.match(r"ask\s+me\s+first\b", what, re.I):
            return None                      # a loop can't wait for a yes; an automation can (builder_tools)
        nudge = re.match(_REMIND, what, re.I)
        kind = "notify" if (nudge or action == "middle") else "command"
        if nudge:
            what = what[nudge.end():]
        interval = every_said(g["every"])
        if not interval and kind == "notify":
            # "every weekday at 7:30 remind me to stretch": a repeating reminder, kept with the reminders.
            return None
        args: Dict[str, Any] = {"what": what, "kind": kind, "when": g["every"]}
        extras = g.get("extras", "")
        hours = hours_said(extras)
        if hours is not None:
            args["between"] = f"{hours[0]}-{hours[1]}" if hours[0] else "all day"
        if re.search(UNTIL_CLAUSE, extras, re.I):
            args["until"] = re.search(UNTIL_CLAUSE, extras, re.I).group(0)
        return "start_loop", args
    return None


def _loops(ctx):
    return ctx.get("loops")


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "start_loop",
        "Start a loop: any task JARVIS can do (kind 'command'), or a nudge (kind 'notify'), repeated on a "
        "schedule until stopped. 'remind me to drink water every hour', 'every morning at 8, summarise my "
        "unread emails', 'check if my website is up every 2 hours', 'take a screenshot every 10 minutes until "
        "5pm'. Frequent loops run 8am-10pm unless told otherwise; job loops only report when there's "
        "something to say.",
        {"type": "object", "properties": {
            "what": {"type": "string", "description": "The task, or what to be reminded of, in the owner's words"},
            "when": {"type": "string", "description": "How often: 'every hour', 'every 30 minutes', 'every morning at 8', 'every Friday at 5pm'"},
            "kind": {"type": "string", "enum": ["command", "notify"]},
            "between": {"type": "string", "description": "Hours as HH:MM-HH:MM, or 'all day'"},
            "until": {"type": "string", "description": "'until 5pm', 'for the next 3 hours', '10 times'"},
        }, "required": ["what", "when"]},
        category="loop repeat recurring every hour minutes daily weekly routine task job reminder",
    )
    async def start_loop(ctx, what: str, when: str, kind: str = "command", between: str = "", until: str = ""):
        from ...scheduler.phrases import parse

        loops = _loops(ctx)
        if loops is None:
            return fail("Loops aren't available here.")
        every_s = every_said(when) or 0
        cron, says = "", ""
        if not every_s:
            parsed = parse(when)
            if parsed is None or parsed.kind not in ("cron", "interval"):
                return fail(f"I couldn't tell how often from “{when}”. Try “every hour”, “every morning at 8” "
                            "or “every Friday at 5pm”.")
            if parsed.kind == "interval":
                every_s = parsed.interval_seconds
            else:
                cron, says = parsed.cron, parsed.says or when
        hours = None
        if between:
            if between.strip().lower() in ("all day", "always", "24/7"):
                hours = ("", "")
            else:
                m = re.fullmatch(r"(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2})", between.strip())
                hours = (m.group(1), m.group(2)) if m else hours_said(f"between {between}")
        until_at, times = until_said(until) if until else ("", -1)
        try:
            loop = await loops.create(what, every_s, kind, hours, cron, says, until_at, times)
        except ValueError as exc:
            return fail(str(exc))
        name = nickname(loop["what"])
        notes = []
        if every_s and hours is None:
            notes.append("8am to 10pm only; say “all day” to include the night")
        if kind == "command":
            notes.append("I'll only tell you when there's something worth saying")
        extra = f" ({'; '.join(notes)})" if notes else ""
        return ok(loop, f"🔁 Loop started: I'll {describe(loop)}{extra}. “Pause the {name} loop” or "
                        f"“stop the {name} loop” whenever you like.")

    @registry.add(
        "list_loops",
        "The owner's loops: what each does, how often, and whether it's paused.",
        {"type": "object", "properties": {}},
        category="loop loops list repeating recurring running",
    )
    async def list_loops(ctx):
        loops = _loops(ctx)
        if loops is None:
            return fail("Loops aren't available here.")
        items = await loops.list()
        if not items:
            return ok({"loops": []}, "No loops running. Try “remind me to drink water every hour” or “every "
                                     "morning at 8, summarise my unread emails”.")
        rows = [f"- I'll {describe(l)}; done {l['runs']} time{'' if l['runs'] == 1 else 's'}" for l in items]
        return ok({"loops": items}, "Your loops:\n" + "\n".join(rows))

    async def _pick(ctx, what: str):
        loops = _loops(ctx)
        if loops is None:
            return None, fail("Loops aren't available here.")
        found = await loops.find(what)
        if found is None:
            items = await loops.list()
            if not items:
                return None, fail("There aren't any loops.")
            names = "; ".join(f"“{l['what']}”" for l in items)
            return None, fail(f"Which loop? You have: {names}.")
        return found, None

    @registry.add(
        "pause_loop",
        "Pause or resume a loop: 'pause the water loop', 'resume the website loop'.",
        {"type": "object", "properties": {
            "what": {"type": "string"}, "paused": {"type": "boolean"},
        }, "required": ["paused"]},
        category="loop pause resume hold snooze",
    )
    async def pause_loop(ctx, paused: bool, what: str = ""):
        found, problem = await _pick(ctx, what)
        if problem:
            return problem
        loop = await _loops(ctx).set_paused(found["id"], bool(paused))
        name = nickname(loop["what"])
        return ok(loop, (f"Paused: “{loop['what']}”. “Resume the {name} loop” starts it again."
                         if paused else f"Resumed: I'll {describe(loop)}."))

    @registry.add(
        "stop_loop",
        "Stop a loop for good: 'stop the water loop', 'stop reminding me to drink water'.",
        {"type": "object", "properties": {"what": {"type": "string"}}},
        category="loop stop end cancel delete remove",
    )
    async def stop_loop(ctx, what: str = ""):
        found, problem = await _pick(ctx, what)
        if problem:
            return problem
        await _loops(ctx).stop(found["id"])
        return ok(found, f"Stopped the loop “{found['what']}” (it ran {found['runs']} time{'' if found['runs'] == 1 else 's'}).")
