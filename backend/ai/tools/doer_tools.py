"""Getting things done, and following up (2.2).

* "Plan my evening" / "plan my day" / "plan tomorrow": looks at the calendar,
  the weather, the reminders and the open to-dos, sets the reminders that help
  (a "leave for..." before anything with a place; one for the top to-do in the
  longest free gap), and says what it did and which defaults it picked
  (services/plan_time.py).
* Follow-ups: "what are you going to ask me about?", "don't ask about the
  quiz", "stop following up" / "follow up on things again"
  (services/followups.py).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_LIST = re.compile(r"(?:what|which\s+things)\s+(?:are\s+you|will\s+you|were\s+you)\s+(?:going\s+to\s+)?"
                   r"(?:ask|follow(?:ing)?\s+up)\s+(?:me\s+)?(?:about|on)|what\s+are\s+you\s+following\s+up\s+on|"
                   r"(?:show|list)\s+(?:me\s+)?(?:my|your|the)\s+follow[\s-]?ups", re.I)
_FORGET = re.compile(r"(?:don'?t|do\s+not|no\s+need\s+to)\s+(?:ask|follow\s+up)\s+(?:me\s+)?(?:about|on)\s+(?P<what>.+)|"
                     r"forget\s+(?:the\s+)?follow[\s-]?ups?\s+(?:about|on|for)\s+(?P<what2>.+)|"
                     r"forget\s+(?:all\s+)?(?:the\s+|my\s+)?follow[\s-]?ups", re.I)
_OFF = re.compile(r"stop\s+(?:following\s+up(?:\s+on\s+things)?|asking\s+(?:me\s+)?how\s+things\s+went)|"
                  r"(?:turn|switch)\s+off\s+(?:the\s+)?follow[\s-]?ups", re.I)
_ON = re.compile(r"(?:start|keep)\s+(?:following\s+up(?:\s+on\s+things)?|asking\s+(?:me\s+)?how\s+things\s+went)(?:\s+again)?|"
                 r"follow\s+up\s+on\s+things\s+again|(?:turn|switch)\s+on\s+(?:the\s+)?follow[\s-]?ups", re.I)


def doer_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Plainly worded: "plan my evening", "what are you going to ask me about", "don't ask about the quiz"."""
    from ...services.plan_time import plan_said

    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    which = plan_said(said)
    if which is not None:
        return "plan_my_time", {"which": which}
    if _LIST.fullmatch(said):
        return "follow_ups", {"action": "list"}
    forget = _FORGET.fullmatch(said)
    if forget:
        what = (forget.group("what") or forget.group("what2") or "all").strip()
        return "follow_ups", {"action": "forget", "what": what}
    if _OFF.fullmatch(said):
        return "follow_ups", {"action": "off"}
    if _ON.fullmatch(said):
        return "follow_ups", {"action": "on"}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "plan_my_time",
        "Plan the owner's evening, day, morning, afternoon or tomorrow AND do it: checks the calendar, weather, "
        "reminders and to-dos, then sets helpful reminders (leave-by times, a slot for the top to-do) and says "
        "what it did. Use for 'plan my evening', 'plan my day', 'plan tomorrow', 'sort out my afternoon'.",
        {"type": "object", "properties": {
            "which": {"type": "string", "enum": ["evening", "day", "morning", "afternoon", "tomorrow"]},
            "lead_minutes": {"type": "integer", "description": "Minutes to allow to get somewhere (default 30)"},
        }},
        permission="tasks.create",
        category="planning",
    )
    async def plan_my_time(ctx, which: str = "evening", lead_minutes: int = 30):
        from ...services import plan_time

        if ctx.get("calendar") is None and ctx.get("reminders") is None:
            return fail("Planning needs the calendar and reminders, and neither is running.")
        result = await plan_time.plan(
            which or "evening", calendar=ctx.get("calendar"), reminders=ctx.get("reminders"),
            weather=ctx.get("weather"), brain=ctx.get("brain"),
            lead_minutes=max(5, min(int(lead_minutes or 30), 180)))
        data = {**result, "set": [{**m, "at": m["at"].isoformat()} for m in result["set"]],
                "events": [{**e, "start": e["start"].isoformat(), "end": e["end"].isoformat()} for e in result["events"]],
                "kept": [{**k, "at": k["at"].isoformat()} for k in result["kept"]]}
        return ok(data, result["said"])

    @registry.add(
        "follow_ups",
        "What JARVIS plans to ask the owner about later ('how did the quiz go?'): list them, forget one, or turn "
        "following up off or on. Use for 'what are you going to ask me about', 'don't ask about the quiz', "
        "'stop following up'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "forget", "off", "on"]},
            "what": {"type": "string", "description": "For forget: which one ('the quiz'), or 'all'"},
        }, "required": ["action"]},
        permission="memory.write",
        category="memory",
    )
    async def follow_ups(ctx, action: str = "list", what: str = ""):
        from ...services import followups

        store = ctx.get("settings_store")
        if store is None:
            return fail("Follow-ups aren't available.")
        if action == "off":
            await followups.switch(store, False)
            return ok({"on": False}, "Okay, I'll stop asking how things went. Say “follow up on things again” "
                                     "to turn it back on.")
        if action == "on":
            await followups.switch(store, True)
            return ok({"on": True}, "Okay, I'll ask how things went again.")
        if action == "forget":
            gone = await followups.forget(store, what or "all")
            if not gone:
                return ok({"forgot": []}, f"I wasn't going to ask about {what or 'anything'}.")
            names = ", ".join(sorted({g["what"] for g in gone}))
            return ok({"forgot": gone}, f"Forgotten -- I won't ask about {names}.")
        waiting = followups.listing(store)
        if not followups.is_on(store):
            return ok({"items": waiting, "on": False}, "Following up is off. Say “follow up on things again” to turn "
                                                       "it on.")
        if not waiting:
            return ok({"items": []}, "Nothing right now. When you mention something like a quiz or an interview, "
                                     "I'll ask how it went afterwards.")
        listed = "; ".join(f"{followups.question(i)} (after {i['day']})" for i in waiting[:6])
        return ok({"items": waiting}, f"I'll ask: {listed}. Say “don't ask about …” to drop one.")
