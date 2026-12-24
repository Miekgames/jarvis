"""PC health and the live stats panel (3.0, the owner's list 22): "how's my PC's health?", "why is my PC slow?",
"show my PC stats", "hide the stats". systemmon/pc_health.py does the checking; it only reads."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from .registry import ToolRegistry, ok

CATEGORY = "system pc computer health check slow stats statistics"

_PC = r"(?:(?:my|the)\s+)?(?:pc|computer|laptop|system)(?:'s)?"
_SHOW = re.compile(r"^(?:show|open|bring\s+up|put\s+up)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:" + _PC
                   + r"\s+)?(?:live\s+)?stats(?:\s+panel)?(?:\s+on\s+the\s+(?:side|screen))?$")
_HIDE = re.compile(r"^(?:hide|close|put\s+away|take\s+away)\s+(?:my\s+|the\s+)?(?:" + _PC
                   + r"\s+)?(?:live\s+)?stats(?:\s+panel)?$")
_HEALTH = re.compile(r"^(?:how(?:'s|\s+is)\s+" + _PC + r"\s+health|(?:check|run\s+a\s+health\s+check\s+on)\s+"
                     + _PC + r"(?:\s+health)?|" + _PC + r"\s+health(?:\s+check)?|is\s+" + _PC
                     + r"\s+(?:ok|okay|alright|all\s+right|healthy|fine))$")
# "why is my pc going so slow right now?" (the owner, 2026-12-20; it went to the model): troubleshoot, which reads
# what's heavy, frozen or crashing -- the same as the help list's "why is my PC slow?".
_SLOW = re.compile(r"^(?:why\s+is|why'?s|how\s+come)\s+" + _PC + r"(?:\s+is)?\s+(?:(?:going|running|being|getting|so|this|really|"
                   r"super)\s+)*(?:slow|sluggish|laggy|lagging|slow\s+today)(?:\s+right(?:\s+now)?|\s+now|\s+today|\s+lately)?$|"
                   r"^" + _PC + r"\s+is\s+(?:(?:going|running|being|so|really|super)\s+)*(?:slow|sluggish|laggy|lagging)"
                   r"(?:\s+right(?:\s+now)?|\s+now|\s+today|\s+lately)?$")


def pc_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The plain ways of asking, run straight away (tools/assist_phrases.py)."""
    said = " ".join((message or "").lower().replace("’", "'").split()).strip(" .!?")
    said = re.sub(r"^(?:jarvis,?\s+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?", "", said)
    said = re.sub(r",?\s+(?:please|now|for\s+me|jarvis)$", "", said)
    if _SHOW.match(said):
        return "pc_stats_panel", {"on": True}
    if _HIDE.match(said):
        return "pc_stats_panel", {"on": False}
    if _HEALTH.match(said):
        return "pc_health", {}
    if _SLOW.match(said):          # what's heavy, frozen or crashing right now (the help list's "why is my PC slow?")
        return "troubleshoot", {}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "pc_health",
        "Check the PC's health and say what needs doing: 'how's my PC's health?', 'is my PC ok?', 'why is my PC "
        "slow?', 'check my PC'. Looks at drive space, memory and processor use over the last few minutes (and which "
        "apps use the most), graphics card heat, Windows waiting to restart for an update, drive health and the "
        "battery. Only reads: nothing is closed or changed. For the bare numbers right now, use system_status.",
        {"type": "object", "properties": {}},
        permission="system.info",
        category=CATEGORY,
    )
    async def pc_health(ctx):
        from ...systemmon.pc_health import check

        result = await check(ctx._services)
        lines = [result["summary"]]
        lines += [f"- {f['what']} {f['do']}" for f in result["findings"]]
        if result.get("now"):
            lines.append(f"Right now: {result['now']}.")
        return ok(result, "\n".join(lines))

    @registry.add(
        "pc_stats_panel",
        "Show or hide the live PC stats panel on the side of the PC's screen (processor, graphics card, video "
        "memory, memory, drive, temperatures, uptime, JARVIS's version): 'show my PC stats', 'open the stats "
        "panel', 'hide the stats'. on=false hides it.",
        {"type": "object", "properties": {"on": {"type": "boolean", "description": "true shows it, false hides it"}}},
        permission="system.info",
        category=CATEGORY,
    )
    async def pc_stats_panel(ctx, on: bool = True):
        bus.publish("ui.open_panel", {"panel": "pcstats", "on": bool(on)}, source="ui")
        return ok({"on": bool(on)}, "The PC stats are on the side of the screen." if on else "The PC stats are hidden.")
