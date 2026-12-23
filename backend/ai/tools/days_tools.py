"""Earlier days (3.0): "what did we talk about yesterday?", "when did we last talk about the printer?",
"forget what we talked about on Monday". See services/days.py."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, Optional, Tuple

from ...core.util import truncate
from ...services.days import spoken_day, which_days
from .registry import ToolRegistry, fail, ok

_WHEN = r"(?P<when>(?:on\s+|from\s+|over\s+|during\s+|in\s+)?(?:the\s+)?[a-z0-9' ,-]{3,30}?)"
_LEAD = r"^(?:(?:hey|ok|okay|so)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you|remind\s+me|tell\s+me)\s+)*"
_ASK = re.compile(
    _LEAD + r"(?:what|which\s+things|what\s+all|what\s+stuff)\s+(?:did|have)\s+(?:we|i|you)\s+"
    r"(?:talk(?:ed)?|chat(?:ted)?|speak|spoke|say|said|do|done|get\s+done|work(?:ed)?\s+on|go\s+over|discuss(?:ed)?)"
    r"(?:\s+(?:about|together|with\s+you))?\s+" + _WHEN, re.I)
_WERE = re.compile(_LEAD + r"what\s+(?:(?:were|was)\s+(?:we|i)|(?:we|i)\s+(?:were|was))\s+(?:talking\s+about|doing|working\s+on)\s+"
                   + _WHEN, re.I)
# "Remind me what we talked about yesterday", "tell me what I did on Monday".
_TOLD = re.compile(_LEAD + r"what\s+(?:we|i|you)\s+(?:talked|chatted|spoke|said|did|got\s+done|worked\s+on|went\s+over|"
                   r"discussed)(?:\s+(?:about|together))?\s+" + _WHEN, re.I)
_HAPPENED = re.compile(_LEAD + r"(?:what\s+happened|how\s+did\s+(?:it|things|my\s+day)\s+go)\s+" + _WHEN, re.I)
_SINCE = re.compile(
    _LEAD + r"(?:when\s+(?:did|was\s+it)\s+(?:we|i)\s+(?:last\s+)?|when\s+was\s+the\s+last\s+time\s+(?:we|i)\s+)"
    r"(?:talk(?:ed)?|chat(?:ted)?|speak|spoke|ask(?:ed)?(?:\s+you)?|mention(?:ed)?|bring|brought\s+up|bring\s+up)"
    r"(?:\s+(?:about|up))?\s+(?P<about>.{2,60}?)(?:\s+last)?", re.I)
_FORGET = re.compile(
    _LEAD + r"(?:forget|delete|erase|wipe)\s+(?:what\s+(?:we|i)\s+(?:talked\s+about|said|did|discussed)|"
    r"(?:everything|all)\s+(?:we\s+(?:talked\s+about|said|did)|from)|the\s+(?:summary|diary|write-?up)\s+(?:of|for|from))\s+"
    + _WHEN, re.I)
# A day only: "what happened in March" is the timeline's.
_DAY_ONLY = re.compile(r"\b(?:yesterday|today|tonight|this\s+morning|earlier|last\s+night|(?:last\s+|on\s+)?(?:mon|tues|wednes|"
                       r"thurs|fri|satur|sun)day|\d+\s+days?\s+ago)\b", re.I)


def _clean(message: str) -> str:
    said = " ".join((message or "").strip().replace("’", "'").split())
    return re.sub(r"[\s?!.]+$", "", said)


def days_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _clean(message)
    if not said or len(said) > 140:
        return None
    for pattern, tool in ((_ASK, "earlier_days"), (_WERE, "earlier_days"), (_TOLD, "earlier_days"), (_HAPPENED, "earlier_days"),
                          (_FORGET, "forget_days")):
        found = pattern.fullmatch(said)
        if not found:
            continue
        when = found.group("when").strip(" ,")
        if pattern is _HAPPENED and not _DAY_ONLY.search(when):
            return None
        if _today(when) or which_days(when)[0]:
            if tool == "earlier_days" and re.search(r"\bwork(?:ed|ing)?\s+on\b", said, re.I):
                return "worked_on", {"when": when}     # the documents and projects, not the whole day (3.0)
            return tool, {"when": when}
        return None
    found = _SINCE.fullmatch(said)
    if found:
        about = re.sub(r"^(?:the\s+|my\s+|a\s+|an\s+)", "", found.group("about").strip(" ,"), flags=re.I)
        if about:
            return "when_we_talked", {"about": about}
    return None


def _today(when: str) -> bool:
    return bool(re.fullmatch(r"(?:today|earlier(?:\s+today)?|this\s+(?:morning|afternoon|evening)|tonight|so\s+far(?:\s+today)?)",
                             (when or "").strip().lower()))


def _said_day(found: Dict[str, Any], today: date) -> str:
    when = spoken_day(found["day"], today)
    head = when[0].upper() + when[1:]
    lines = []
    if found["summary"]:
        lines.append(f"{head}:" if found["by_model"] else f"{head}, going by the conversations' names:")
        lines.append(found["summary"])
    if found["done"]:
        lines.append(("What I did:" if found["summary"] else f"{head}, what I did:"))
        lines.extend(f"- {d}" for d in found["done"][:8])
        if len(found["done"]) > 8:
            lines.append(f"…and {len(found['done']) - 8} more in the History.")
    return "\n".join(lines)


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "earlier_days",
        "What was talked about and done on an earlier day, from JARVIS's own write-up of it. Use for 'what did we "
        "talk about yesterday?', 'what did I do on Monday?', 'what were we working on last week?'. Not life events "
        "('what happened in March' is the timeline) and not notes.",
        {"type": "object", "properties": {
            "when": {"type": "string", "description": "yesterday, Monday, last Friday, last week, 3 days ago, December 18"},
        }, "required": ["when"]},
        category="earlier days yesterday talked said did done day before history remember diary",
        timeout=90.0,
    )
    async def earlier_days(ctx, when: str = "yesterday"):
        days = ctx.get("days")
        if days is None:
            return fail("Earlier days aren't available.")
        if not await days.on():
            return fail("Memory is switched off, so I don't keep track of earlier days. Turn it on in Memory.")
        today = datetime.now().astimezone().date()
        if _today(when):
            first = last = today.isoformat()
        else:
            first, last = which_days(when, today)
        if not first:
            return fail(f"I couldn't tell which day \"{truncate(when, 40)}\" is. Try yesterday, Monday or December 18.")
        found = await days.between(first, last)
        if not found:
            span = spoken_day(first, today) if first == last else f"between {spoken_day(first, today)} and {spoken_day(last, today)}"
            return ok({"days": [], "from": first, "to": last}, f"I have nothing from {span.replace('on ', '', 1) if span.startswith('on ') else span}: "
                      "we didn't talk, or it was forgotten.")
        text = "\n\n".join(_said_day(day, today) for day in found[-7:])
        if len(found) > 7:
            text = f"(The last 7 of {len(found)} days.)\n\n" + text
        return ok({"days": found, "from": first, "to": last}, text)

    @registry.add(
        "when_we_talked",
        "The days something came up in conversation with JARVIS, newest first, with the first thing said about it "
        "each day. Use for 'when did we last talk about the printer?', 'when did I ask you about flights?'.",
        {"type": "object", "properties": {"about": {"type": "string", "description": "What came up, a few words"}},
         "required": ["about"]},
        category="when last time talked mentioned asked about earlier days history",
    )
    async def when_we_talked(ctx, about: str):
        days = ctx.get("days")
        if days is None:
            return fail("Earlier days aren't available.")
        if not await days.on():
            return fail("Memory is switched off, so I don't look back through earlier days.")
        found = await days.when_said(about)
        if not found:
            return ok({"found": []}, f"I can't find us talking about {truncate(about, 60)} in the last four months.")
        today = datetime.now().astimezone().date()
        lines = [f"The last time was {spoken_day(found[0]['day'], today)} at {found[0]['at']}: "
                 f"{found[0]['who']} said \"{found[0]['text']}\""]
        if len(found) > 1:
            lines.append("Before that: " + ", ".join(spoken_day(f["day"], today) for f in found[1:]) + ".")
        return ok({"found": found}, "\n".join(lines))

    @registry.add(
        "forget_days",
        "Forget JARVIS's write-up of an earlier day, so it's never told to the AI or said back again. The "
        "conversations themselves stay (delete those in History). Use only when they ask: 'forget what we talked "
        "about yesterday'.",
        {"type": "object", "properties": {"when": {"type": "string"}}, "required": ["when"]},
        permission="memory.write",
        category="forget earlier day yesterday write-up diary delete",
    )
    async def forget_days(ctx, when: str):
        days = ctx.get("days")
        if days is None:
            return fail("Earlier days aren't available.")
        today = datetime.now().astimezone().date()
        first, last = (today.isoformat(),) * 2 if _today(when) else which_days(when, today)
        if not first:
            return fail(f"I couldn't tell which day \"{truncate(when, 40)}\" is.")
        count = await days.forget(first, last)
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("days.forget", subject=f"{first}..{last}", detail={"days": count})
            except Exception:
                pass
        span = spoken_day(first, today) if first == last else f"{count} days, {spoken_day(first, today)} to {spoken_day(last, today)}"
        return ok({"forgotten": count, "from": first, "to": last},
                  f"Forgotten: {span}. I won't bring it up again. The conversations are still in History if you want them.")
