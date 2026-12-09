"""What JARVIS learned from being corrected: listed, and forgotten on request (ai/lessons.py)."""
from __future__ import annotations

from ...core.permissions import Risk
from ...core.util import truncate
from .registry import ToolRegistry, fail, ok


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "list_lessons",
        "What JARVIS has learned from the owner's corrections ('no, I meant …'): what their words mean, and "
        "standing rules. 'what have you learned from me', 'show your lessons'.",
        {"type": "object", "properties": {}},
        category="lessons learned corrections mistakes memory",
    )
    async def list_lessons(ctx):
        lessons = ctx.get("lessons")
        if lessons is None:
            return fail("Lessons aren't available.")
        return ok({"lessons": await lessons.all()}, await lessons.listing())

    @registry.add(
        "forget_lesson",
        "Forget something JARVIS learned from a correction: 'forget that lesson' (the newest), 'forget lesson 2', "
        "or every lesson with all=true.",
        {"type": "object", "properties": {
            "number": {"type": "integer", "description": "Which lesson, as listed (1 = oldest); none = the newest"},
            "all": {"type": "boolean"},
        }},
        # Forgetting one is easy to redo by correcting again; forgetting all of them asks first.
        risk=Risk.LOW,
        risk_for=lambda ctx, a: Risk.HIGH if a.get("all") else Risk.LOW,
        confirm_summary=lambda a: "Forget everything JARVIS learned from your corrections?",
        category="lessons forget unlearn delete corrections",
    )
    async def forget_lesson(ctx, number: int = 0, all: bool = False):  # noqa: A002 -- the parameter's name
        lessons = ctx.get("lessons")
        if lessons is None:
            return fail("Lessons aren't available.")
        if all:
            count = await lessons.forget_all()
            return ok({"forgotten": count}, f"Forgot all {count} lesson{'s' if count != 1 else ''}." if count
                      else "There were no lessons to forget.")
        lesson = await lessons.forget(int(number) if number else None)
        if lesson is None:
            return fail("There's no lesson by that number. Say “what have you learned from me” to see them."
                        if number else "There are no lessons to forget.")
        what = (f"“{truncate(lesson['said'], 80)}” means “{truncate(lesson['meant'], 80)}”"
                if lesson["kind"] == "meaning" else truncate(lesson["meant"], 160))
        return ok({"forgotten": lesson["id"]}, f"Forgotten: {what}.")
