"""The brain view by chat (3.0, idea 57): "brain view", "show me your brain map", "hide the brain view".
The view itself is the screen's (components/BrainView.tsx); what lights it is real (orchestrator's
"brain.recalled", and the listening / thinking / speaking / working state the screen already has)."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me))+$", re.I)
# "Show me your brain" is the second brain's (my notes), so the view has its own words: "brain view", "brain map".
_OPEN = re.compile(r"(?:show\s+(?:me\s+)?|open\s+|turn\s+on\s+)?(?:the\s+|your\s+)?brain\s+(?:view|map)|"
                   r"show\s+(?:me\s+)?(?:how|what)\s+your\s+brain\s+(?:is\s+doing|looks\s+like)", re.I)
_CLOSE = re.compile(r"(?:hide|close|turn\s+off)\s+(?:the\s+|your\s+)?brain(?:\s+(?:view|map))?", re.I)


def brain_view_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")
    if _CLOSE.fullmatch(said):
        return "brain_view", {"open": False}
    if _OPEN.fullmatch(said):
        return "brain_view", {"open": True}
    return None


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus

    @registry.add(
        "brain_view",
        "Show or hide the brain view: a glowing map of JARVIS whose parts light up as it listens, thinks, does, "
        "speaks, sees and remembers. 'brain view', 'show me your brain map', 'hide the brain view'.",
        {"type": "object", "properties": {"open": {"type": "boolean"}}},
        category="brain view map how you think memory listening screen",
    )
    async def brain_view(ctx, open: bool = True):
        bus.publish("brainview.open", {"open": bool(open)}, source="brain_view")
        return ok({"open": bool(open)}, "The brain view is on the screen: each part lights up as it happens."
                  if open else "Brain view closed.")


__all__ = ["register", "brain_view_said"]
