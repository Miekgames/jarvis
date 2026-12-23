"""The task board and the helper team chart (3.0, ideas 63 and 64).
"show my task board": checklists, goals with a number and JARVIS's planned jobs, each with its own count.
"show my helper team": JARVIS's agents as a chart -- the coordinator, its specialists and the guardian -- with
what each is doing now (from the agent runs; the Agents screen has the same roster)."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me))+$", re.I)
_BOARD = re.compile(r"(?:show|open|bring\s+up|pull\s+up)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:task\s*board|progress\s+board)|"
                    r"(?:my\s+|the\s+)?task\s*board|how\s+far\s+along\s+am\s+i(?:\s+with\s+(?:everything|my\s+tasks))?",
                    re.I)
_TEAM = re.compile(r"(?:show|open|bring\s+up|pull\s+up)\s+(?:me\s+)?(?:my\s+|your\s+|the\s+)?(?:helper\s+team|helpers|"
                   r"agents?\s+team|team\s+of\s+helpers|helper\s+(?:team\s+)?chart|team\s+chart)|"
                   r"who(?:'s|\s+is)\s+helping\s+you|(?:the\s+)?helper\s+team(?:\s+chart)?", re.I)


def board_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")
    if _BOARD.fullmatch(said):
        return "task_board", {}
    if _TEAM.fullmatch(said):
        return "helper_team", {}
    return None


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus
    from ...services import task_board

    @registry.add(
        "task_board",
        "Show the task board: checklists, goals with a number and JARVIS's planned jobs, each with a progress bar "
        "and its count ('52 of 130 done'). 'show my task board', 'how far along am I'.",
        {"type": "object", "properties": {}},
        category="task board progress checklists goals jobs how far along done",
    )
    async def task_board_tool(ctx):
        view = await task_board.board(ctx)
        bus.publish("taskboard.open", {}, source="task_board")
        return ok(view, task_board.say(view))

    @registry.add(
        "helper_team",
        "Show JARVIS's helper team as a chart: JARVIS Core, its specialist agents and the security guardian, "
        "with what each is doing now. 'show my helper team', 'who's helping you'.",
        {"type": "object", "properties": {}},
        category="helpers agents team chart who is helping workers",
    )
    async def helper_team(ctx):
        agents = ctx.get("agent_orchestrator")
        bus.publish("team.open", {}, source="helper_team")
        if agents is None:
            return ok({}, "The helper team chart is on the screen.")
        active = [a for a in await agents.active() if not a.get("parent_id")]
        helpers = len(agents.catalogue()) - 1
        if not active:
            return ok({"active": 0}, f"The helper team chart is on the screen: JARVIS Core, {helpers} specialists "
                                     "and the security guardian. Nobody's working on anything right now.")
        doing = "; ".join(f"{a['agent']}: {a.get('current_step') or a.get('objective') or 'starting'}" for a in active[:3])
        return ok({"active": len(active)}, f"The helper team chart is on the screen. Working now: {doing}.")



__all__ = ["register", "board_said"]
