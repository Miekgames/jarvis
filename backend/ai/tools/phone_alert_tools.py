"""3.0 (87, the owner's list): "show my phone notifications on the screen" -- services/phone_alerts.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_PHONE = r"(?:my\s+)?phone(?:'s)?\s+(?:notifications|alerts|texts|messages)"
_ON = re.compile(rf"(?:show|pop\s+up|put|send)\s+{_PHONE}\s+(?:on|to)\s+(?:the|my|this)\s+(?:jarvis\s+)?(?:screen|pc|computer)"
                 rf"|(?:turn|switch)\s+on\s+phone\s+(?:alerts|notifications)|phone\s+(?:alerts|notifications)\s+on"
                 rf"|(?:let\s+me\s+)?see\s+{_PHONE}\s+on\s+(?:the|my|this)\s+(?:screen|pc|computer)", re.I)
_OFF = re.compile(rf"(?:stop|don'?t)\s+(?:showing|show|popping\s+up)\s+{_PHONE}(?:\s+on\s+(?:the|my|this)\s+(?:screen|pc|computer))?"
                  rf"|(?:turn|switch)\s+off\s+phone\s+(?:alerts|notifications)|phone\s+(?:alerts|notifications)\s+off"
                  rf"|hide\s+{_PHONE}", re.I)


def phone_alert_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you)\s+)?", "", said,
                  flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)
    if _OFF.fullmatch(said):
        return "phone_alerts", {"on": False}
    if _ON.fullmatch(said):
        return "phone_alerts", {"on": True}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "phone_alerts",
        "Turn phone alerts on the PC on or off: the phone's notifications (through Windows' Phone Link) pop up on "
        "the JARVIS screen for a few seconds, never saved. 'show my phone notifications on the screen', 'stop "
        "showing my phone notifications'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        category="phone notifications alerts texts messages pop up screen phone link",
    )
    async def phone_alerts(ctx, on: bool):
        service = ctx.get("phone_alerts")
        if service is None:
            return fail("Phone alerts aren't available here.")
        done = await service.turn(bool(on))
        return ok({"on": done["on"], "reading": done["reading"]}, done["said"])


__all__ = ["phone_alert_said", "register"]
