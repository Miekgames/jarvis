"""Stage 4 memory: what's current and what's history, assumptions, and the timeline.

* restore_memory   -- "put it back": a replaced or expired memory is current again
                      (whatever had replaced it goes to history; nothing is deleted).
* confirm_memories -- the owner's answer to the evening "are these right?" batch.
* memory_history   -- what JARVIS used to remember and why it stopped.
* timeline / add_to_timeline -- the owner's important events.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ...core.util import truncate
from ..memory import CURRENT, OUTDATED, REJECTED, _tokens
from ..memory_care import period_range, said_back
from .registry import ToolRegistry, fail, ok

_WHY = {"outdated": "replaced", "expired": "ran out", "rejected": "you said it was wrong"}


def _best(rows: List[Dict[str, Any]], what: str) -> Optional[Dict[str, Any]]:
    words = set(_tokens(what))
    scored = [(len(words & set(_tokens(r["value"]))), r) for r in rows]
    scored = [pair for pair in scored if pair[0]]
    return max(scored, key=lambda pair: pair[0])[1] if scored else None


async def answer_batch(memory, batch: List[Dict[str, Any]], right: List[int], wrong: List[int]) -> str:
    """Confirm and reject by the numbers shown in the batch; the reply in words."""
    def pick(numbers: List[int]) -> List[Dict[str, Any]]:
        return [batch[n - 1] for n in sorted(set(numbers)) if 1 <= n <= len(batch)
                and batch[n - 1]["status"] == CURRENT and not batch[n - 1]["confirmed"]]

    wrong_rows = pick(wrong)
    right_rows = [r for r in pick(right) if r not in wrong_rows]
    await memory.confirm([r["id"] for r in right_rows])
    await memory.reject([r["id"] for r in wrong_rows])
    lines = []
    if right_rows:
        lines.append(f"👍 Thanks — I'll treat {'that' if len(right_rows) == 1 else 'those'} as confirmed.")
    if wrong_rows:
        lines.append("🗑️ Dropped as wrong (and I won't pick it up again): "
                     + "; ".join(said_back(r["value"]) for r in wrong_rows) + ".")
    left = [r for r in batch if r["status"] == CURRENT and not r["confirmed"]
            and r not in right_rows and r not in wrong_rows]
    if left:
        lines.append(f"Still unsure about {len(left)}: "
                     + "; ".join(f"{batch.index(r) + 1}. {said_back(r['value'])}" for r in left))
    return "\n".join(lines) or "Those were already answered."


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "restore_memory",
        "Put back a memory that was replaced by a newer one or ran out: 'put it back', 'undo that memory "
        "change', 'I do still live in Chicago, restore that'. With no words, the one replaced most recently.",
        {"type": "object", "properties": {
            "what": {"type": "string", "description": "Words from the old memory; leave empty for the latest one"},
        }},
        permission="memory.write",
        category="memory history restore undo put back",
    )
    async def restore_memory(ctx, what: str = ""):
        memory = ctx.get("memory")
        history = await memory.list(limit=300, status="history")
        if what:
            chosen = _best(history, what)
        else:
            chosen = next((r for r in history if r["status"] == OUTDATED), None) or \
                next((r for r in history if r["status"] != REJECTED), None)
        if chosen is None:
            return fail("I couldn't find that in my memory's history." if what else "There's nothing to put back.")
        restored, demoted = await memory.restore(chosen["id"])
        if restored is None:
            return fail("That memory is gone.")
        message = f"Put back: {said_back(restored['value'])}."
        if demoted:
            message += f" (“{said_back(demoted['value'])}” is in history now.)"
        return ok({"restored": restored["id"], "demoted": (demoted or {}).get("id", "")}, message)

    @registry.add(
        "confirm_memories",
        "The owner's answer to JARVIS's question \"I picked up N things about you — are these right?\": "
        "which numbers are right and which are wrong. 'those are right' = all_right; '2 is wrong' = wrong [2] "
        "(the rest are then right).",
        {"type": "object", "properties": {
            "all_right": {"type": "boolean"},
            "right": {"type": "array", "items": {"type": "integer"}},
            "wrong": {"type": "array", "items": {"type": "integer"}},
        }},
        permission="memory.write",
        category="memory confirm assumptions right wrong",
    )
    async def confirm_memories(ctx, all_right: bool = False, right: Optional[List[int]] = None,
                               wrong: Optional[List[int]] = None):
        memory = ctx.get("memory")
        batch = await memory.awaiting_answer()
        if not batch:
            return fail("There's nothing waiting for your answer — I haven't asked about anything lately.")
        wrong = [int(n) for n in (wrong or [])]
        right = [int(n) for n in (right or [])]
        if all_right or (wrong and not right):
            right = [n for n in range(1, len(batch) + 1) if n not in wrong]
        if not right and not wrong:
            return fail("Which ones are right, and which are wrong?")
        message = await answer_batch(memory, batch, right, wrong)
        return ok({"right": right, "wrong": wrong}, message)

    @registry.add(
        "memory_history",
        "What JARVIS used to remember and why it stopped: facts replaced by newer ones, temporary ones that "
        "ran out, and assumptions the owner said were wrong. 'what did you used to know about me', "
        "'what did you forget', 'where did I used to live'.",
        {"type": "object", "properties": {
            "about": {"type": "string", "description": "Words to look for; empty for everything"},
        }},
        category="memory history outdated expired old",
    )
    async def memory_history(ctx, about: str = ""):
        memory = ctx.get("memory")
        history = await memory.list(limit=300, status="history")
        if about:
            words = set(_tokens(about))
            history = [r for r in history if words & set(_tokens(r["value"]))]
        if not history:
            return ok({"history": []}, "Nothing about that in my memory's history." if about
                      else "Nothing in my memory's history yet.")
        lines = [f"• {said_back(r['value'])} — {_WHY.get(r['status'], r['status'])}"
                 + (f" {r['ended_at'][:10]}" if r.get("ended_at") else "") for r in history[:20]]
        if len(history) > 20:
            lines.append(f"…and {len(history) - 20} more in the Memory panel's History.")
        return ok({"history": [{"id": r["id"], "value": r["value"], "status": r["status"],
                                "ended_at": r.get("ended_at", "")} for r in history[:50]]},
                  "\n".join(lines))

    @registry.add(
        "timeline",
        "The owner's timeline of important events: life events they mentioned, finished goals and projects, "
        "calendar events that happened, and each day's journal highlights. 'what happened in March', "
        "'show my timeline', 'when did I start my job'. What was talked about on a day is earlier_days.",
        {"type": "object", "properties": {
            "period": {"type": "string",
                       "description": "e.g. 'March', 'last month', 'this year', '2025', 'last 30 days'; empty = all"},
            "about": {"type": "string", "description": "Words to look for; empty for everything"},
        }},
        category="timeline events history life journal what happened",
    )
    async def timeline(ctx, period: str = "", about: str = ""):
        events_of = ctx.get("timeline")
        if events_of is None:
            return fail("The timeline isn't available.")
        start, end = period_range(period) if period else (None, None)
        events = await events_of.events(start, end, about=about, limit=200)
        if not events:
            asked = " ".join(part for part in (f"about {about}" if about else "", f"for {period}" if period else "")
                             if part)
            return ok({"events": [], "from": start, "to": end},
                      f"Nothing on your timeline {asked}." if asked else "Your timeline is empty so far.")
        heading = f"Your timeline{f' for {period}' if period and start else ''}:"
        return ok({"events": events[:60], "from": start, "to": end}, events_of.said(events, heading))

    @registry.add(
        "add_to_timeline",
        "Put an important event on the owner's timeline when they ask: 'add to my timeline that I graduated "
        "in June', 'mark today as the day I started running'.",
        {"type": "object", "properties": {
            "title": {"type": "string", "description": "What happened, short"},
            "when": {"type": "string", "description": "today, yesterday, 'March 4', 'in June', or YYYY-MM-DD"},
            "detail": {"type": "string"},
        }, "required": ["title"]},
        permission="memory.write",
        category="timeline add event life",
    )
    async def add_to_timeline(ctx, title: str, when: str = "", detail: str = ""):
        events_of = ctx.get("timeline")
        if events_of is None:
            return fail("The timeline isn't available.")
        try:
            event = await events_of.add(title, when, detail, kind="life", source="said")
        except ValueError as exc:
            return fail(str(exc))
        return ok(event, f"🌟 On your timeline for {event['date']}: {truncate(event['title'], 120)}.")
