"""Self-review: "what went wrong lately?" -- failures, corrections and claims, with fixes."""
from __future__ import annotations

from .registry import ToolRegistry, fail, ok


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "what_went_wrong",
        "Look back at what went wrong lately: failed requests, tools that errored, replies that claimed "
        "something happened when nothing ran, steps never done, and times the owner corrected JARVIS -- "
        "with what would fix each. 'what went wrong lately?', 'what mistakes have you made this week?'.",
        {"type": "object", "properties": {
            "days": {"type": "integer", "description": "How many days back to look (default 7)"},
        }},
        permission="system.info",
        category="review mistakes errors failures wrong went self improve diagnose",
    )
    async def what_went_wrong(ctx, days: int = 7):
        from ...intelligence.self_review import report, review

        db = ctx.get("db")
        if db is None:
            return fail("The conversation history isn't available here.")
        found = await review(db, int(days or 7))
        return ok(found, report(found))
