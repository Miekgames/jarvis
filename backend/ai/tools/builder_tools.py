"""Automations from a sentence: "when I open Spotify, set the volume to 30%".

The sentence is read into a trigger and an action (automations/builder.py);
the owner is shown exactly what was understood and says yes before it's saved.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...automations import builder
from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok


def automation_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """A plainly worded automation: 'when(ever) X, Y', or 'make an automation ...'."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    asked = re.match(r"(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:make|create|set\s+up|add)\s+(?:me\s+)?(?:an?\s+)?"
                     r"(?:new\s+)?(?:automation|rule|routine)\b", said, re.I)
    # "Every Sunday at 6pm, ask me first, then ...": a loop can't wait for a yes, an automation can.
    if not asked and not re.match(r"(?:when(?:ever)?|each\s+time|every\s+time)\s+.+,|(?:every|each)\s+.+?,\s*ask\s+me\s+first\b", said, re.I):
        return None
    if builder.parse(said) is None:
        return None
    return "build_automation", {"description": said}


def _prepare(context, arguments: Dict[str, Any]):
    plan = builder.parse(arguments.get("description") or "")
    if plan is None:
        return fail("I couldn't turn that into an automation. Say it like “when I open Spotify, set the "
                    "volume to 30%”, “whenever I start playing a game, switch to gaming mode”, or "
                    "“make an automation: every weekday at 8, tell me the weather”.")
    return {**arguments, "plan": plan.as_dict()}


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "build_automation",
        "Make an automation from a plain sentence: 'when I open Spotify, set the volume to 30%', "
        "'whenever I start playing a game, switch to gaming mode', 'when the internet drops, tell me', "
        "'when a file lands in my Downloads, tell me', 'every weekday at 8, tell me the weather'. "
        "Shows the owner what it understood and asks before saving.",
        {"type": "object", "properties": {
            "description": {"type": "string", "description": "The owner's sentence, as said"},
        }, "required": ["description"]},
        risk=Risk.HIGH,                # it acts later, unattended: shown and agreed first
        confirm_summary=lambda a: f"Save this automation: {a.get('plan', {}).get('says', a.get('description', ''))}",
        prepare=_prepare,
        category="automation automate rule routine when whenever every trigger workflow build make",
    )
    async def build_automation(ctx, description: str, plan: Optional[Dict[str, Any]] = None):
        if not plan:
            parsed = builder.parse(description)
            if parsed is None:
                return fail("I couldn't turn that into an automation.")
            plan = parsed.as_dict()
        services = {name: ctx.get(name) for name in ("scheduler", "automations", "watchers")}
        if services["automations"] is None and plan["kind"] == "automation":
            return fail("Automations aren't available here.")
        made = await builder.save(builder.Plan(**plan), services)
        where = "a schedule" if plan["kind"] == "schedule" else "an automation"
        extra = ""
        if any(a.get("kind") == "command" for a in plan["actions"]):
            extra = " The answer will come as a notification."
        return ok({"plan": plan, "saved": made},
                  f"⚙️ Made {where}: **{plan['says']}**.{extra} “What automations do I have?” lists them.")
