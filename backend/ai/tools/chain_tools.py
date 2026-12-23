"""Routines said (3.0, multi-step actions): "when I say set up for homework, open Google Classroom, start study mode
for 45 minutes and play my study playlist" makes one (shown first, saved on a yes); "set up for homework" runs it;
"what routines do I have?", "stop the routine", "delete the movie night routine"."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from ...core.util import truncate
from ...services import chains as chain_rules
from .registry import ToolRegistry, fail, ok

_WORD = r"(?:routines?|chains?|shortcuts?|multi-?step\s+(?:actions?|commands?))"
_LIST = re.compile(rf"(?:what|which)\s+{_WORD}\s+(?:do\s+i\s+have|have\s+i\s+(?:got|made)|are\s+there|did\s+i\s+make)"
                   rf"|(?:list|show)\s+(?:me\s+)?(?:all\s+)?(?:my\s+|the\s+)?{_WORD}", re.I)
_STOP = re.compile(rf"(?:stop|cancel|end|abort|halt)\s+(?:the\s+|my\s+|that\s+|this\s+)?(?:{_WORD}|steps)", re.I)
_DELETE = re.compile(rf"(?:delete|remove|forget|get\s+rid\s+of)\s+(?:the\s+|my\s+)?[" + chain_rules._QUOTE
                     + rf"]?(?P<name>[^" + chain_rules._QUOTE + rf"]+?)[" + chain_rules._QUOTE + rf"]?\s+{_WORD}", re.I)
_WHAT = re.compile(rf"what\s+does\s+(?:the\s+|my\s+)?[" + chain_rules._QUOTE + r"]?(?P<name>[^" + chain_rules._QUOTE
                   + rf"]+?)[" + chain_rules._QUOTE + rf"]?(?:\s+{_WORD})?\s+do", re.I)


def _plain(message: str) -> str:
    return " ".join((message or "").strip().rstrip("?.!").replace("’", "'").split())


async def chain_said(message: str, context) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _plain(message)
    if not said:
        return None
    made = chain_rules.understood(said)
    if made is not None:
        return "make_chain", {"phrase": made[0], "steps": made[1]}
    if _LIST.fullmatch(said):
        return "list_chains", {}
    if _STOP.fullmatch(said):
        return "stop_chain", {}
    found = _DELETE.fullmatch(said)
    if found:
        return "delete_chain", {"name": chain_rules.normal(found.group("name"))}
    chains = context.get("chains") if context is not None else None
    if chains is None:
        return None
    found = _WHAT.fullmatch(said)
    if found:
        named = await chains.find(found.group("name"))
        return ("list_chains", {"name": named["name"]}) if named else None
    stop = re.fullmatch(r"(?:stop|cancel)\s+(?P<name>.+)", said, re.I)
    if stop:
        named = await chains.find(stop.group("name"))
        if named and any(r["automation_id"] == named["id"] for r in chains.engine.live()):
            return "stop_chain", {"name": named["name"]}
    named = await chains.find(said)
    if named is not None:
        return "run_chain", {"name": named["name"]}
    return None


def _steps_of(chain: Dict[str, Any]) -> List[str]:
    return [a.get("text") or a.get("kind", "") for a in chain.get("actions") or []]


def _numbered(steps: List[str]) -> str:
    return "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps))


def register(registry: ToolRegistry) -> None:

    def _prepare(context, arguments: Dict[str, Any]):
        phrase = chain_rules.normal(arguments.get("phrase", ""))
        steps = [s.strip() for s in arguments.get("steps") or [] if str(s).strip()]
        if len(phrase) < 3 or not steps:
            return fail("A routine needs words to say and at least one step: “when I say set up for homework, "
                        "open Google Classroom and start study mode for 45 minutes”.")
        if len(steps) > chain_rules.MAX_STEPS:
            return fail(f"A routine can have up to {chain_rules.MAX_STEPS} steps.")
        return {**arguments, "phrase": phrase, "steps": steps}

    @registry.add(
        "make_chain",
        "Save a routine: words the owner will say, and the steps to do, in order, when they say them. 'When I say set "
        "up for homework, open Google Classroom, start study mode for 45 minutes and play my study playlist'. Shows "
        "the steps and asks before saving.",
        {"type": "object", "properties": {
            "phrase": {"type": "string", "description": "What the owner will say, e.g. 'set up for homework'"},
            "steps": {"type": "array", "items": {"type": "string"},
                      "description": "Each step as the owner would say it, in order"},
        }, "required": ["phrase", "steps"]},
        permission="automation.manage",
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: "Save this routine: " + chain_rules.says(a.get("phrase", ""), a.get("steps") or []),
        prepare=_prepare,
        category="routine chain multi-step steps shortcut when i say set up sequence",
    )
    async def make_chain(ctx, phrase: str, steps: List[str]):
        chains = ctx.get("chains")
        if chains is None:
            return fail("Routines aren't available here.")
        made = await chains.make(phrase, steps)
        return ok({"chain": made},
                  f"🔗 Saved. When you say “{chain_rules.normal(phrase)}”, I'll do:\n{_numbered(steps)}\n\nEach step "
                  "asks for anything it needs, the same as it would on its own. It's in Automations too.")

    @registry.add(
        "run_chain",
        "Run one of the owner's routines (a named list of steps they saved), e.g. 'set up for homework'.",
        {"type": "object", "properties": {
            "name": {"type": "string", "description": "The routine's words or name"},
        }, "required": ["name"]},
        permission="automation.manage",
        category="routine chain run do steps",
    )
    async def run_chain(ctx, name: str):
        chains = ctx.get("chains")
        if chains is None:
            return fail("Routines aren't available here.")
        chain = await chains.find(name)
        if chain is None:
            return fail(f"I don't have a routine called “{truncate(name, 60)}”. “What routines do I have?” lists them.")
        started = await chains.run(chain, ctx.get("conversation_id"))
        return ok({"run_id": started["run_id"]},
                  f"Doing “{chain['name']}”:\n{_numbered(started['steps'])}\n\nI'll say here what each step did. "
                  "“Stop the routine” stops it.")

    @registry.add(
        "list_chains",
        "The owner's routines: the words of each and its steps.",
        {"type": "object", "properties": {
            "name": {"type": "string", "description": "Only this routine (optional)"},
        }},
        permission="automation.manage",
        category="routine chain list routines shortcuts",
    )
    async def list_chains(ctx, name: str = ""):
        chains = ctx.get("chains")
        if chains is None:
            return fail("Routines aren't available here.")
        every = await chains.all()
        if name:
            every = [c for c in every if chain_rules.normal(c["name"]) == chain_rules.normal(name)]
        if not every:
            return ok({"chains": []}, "You don't have any routines yet. Say something like “when I say set up for "
                                      "homework, open Google Classroom and start study mode for 45 minutes”.")
        parts = []
        for chain in every:
            words = " or ".join(f"“{p}”" for p in chain["trigger"].get("phrases") or [chain["name"]])
            off = "" if chain.get("enabled", True) else " (turned off)"
            parts.append(f"**{words}**{off}\n{_numbered(_steps_of(chain))}")
        return ok({"chains": [{"name": c["name"], "steps": _steps_of(c)} for c in every]}, "\n\n".join(parts))

    @registry.add(
        "stop_chain",
        "Stop a routine that's running now (all of them, or the one named).",
        {"type": "object", "properties": {"name": {"type": "string"}}},
        permission="automation.manage",
        category="routine chain stop cancel",
    )
    async def stop_chain(ctx, name: str = ""):
        chains = ctx.get("chains")
        if chains is None:
            return fail("Routines aren't available here.")
        if name:
            chain = await chains.find(name)
            stopped = chains.engine.stop_automation(chain["id"]) if chain else 0
        else:
            stopped = await chains.stop_chains()
        if not stopped:
            return ok({"stopped": 0}, "No routine is running.")
        return ok({"stopped": stopped}, "Stopped. The steps already done stay done; I'll say which ones they were.")

    @registry.add(
        "delete_chain",
        "Delete one of the owner's routines.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        permission="automation.manage",
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: f"Delete the routine “{a.get('name', '')}”",
        category="routine chain delete remove forget",
    )
    async def delete_chain(ctx, name: str):
        chains = ctx.get("chains")
        if chains is None:
            return fail("Routines aren't available here.")
        chain = await chains.find(name, any_state=True)
        if chain is None:
            return fail(f"I don't have a routine called “{truncate(name, 60)}”.")
        await chains.engine.delete(chain["id"])
        activity = ctx.get("activity")
        if activity is not None:
            await activity.record(f"Routine deleted: {chain['name']}", source="automations")
        return ok({"deleted": chain["name"]}, f"Deleted the “{chain['name']}” routine.")
