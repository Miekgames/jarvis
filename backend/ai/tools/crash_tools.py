"""Crash recovery (3.0, the owner's list 36): "did you crash?", "why did you restart?". "Pick up where you left off"
is handled where a reply starts (ai/orchestrator.py): it becomes the question JARVIS was cut off on. The mark
itself is services/crash_recovery.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_ASKED = re.compile(r"(?:did|have)\s+you\s+(?:just\s+)?(?:crash(?:ed)?|restart(?:ed)?|go\s+down|break|die)"
                    r"|why\s+did\s+you\s+(?:just\s+)?(?:crash|restart|go\s+(?:down|offline)|stop)"
                    r"|were\s+you\s+(?:just\s+)?(?:down|offline|restarting)|what\s+happened\s+to\s+you"
                    r"|when\s+did\s+you\s+(?:last\s+)?(?:crash|restart|start)", re.I)


def crash_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:so|wait|hey)[,\s]+", "", said, flags=re.I)
    said = re.sub(r",?\s+(?:jarvis|earlier|today|just\s+now)$", "", said, flags=re.I)
    return ("restart_info", {}) if _ASKED.fullmatch(said) else None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "restart_info",
        "Whether JARVIS stopped unexpectedly (crashed) or the PC restarted, when it came back, and whether it was "
        "cut off answering something: 'did you crash?', 'why did you restart?'.",
        {"type": "object", "properties": {}},
        permission="system.info",
        risk=Risk.LOW,
        category="crash restart stopped down offline uptime",
    )
    async def restart_info(ctx):
        crash = ctx.get("crash_recovery")
        if crash is None:
            return fail("I can't tell from here.")
        last = crash.last or {}
        return ok({"crashed": bool(last) and not last.get("pc_restarted"), "pc_restarted": bool(last.get("pc_restarted")),
                   "cut_off": len(crash.cut_off)}, crash.answer())
