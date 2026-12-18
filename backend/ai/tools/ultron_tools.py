"""Ultron mode (2.2): "activate Ultron mode" (asks first) and "back to JARVIS" (services/ultron.py)."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_ON = re.compile(r"(?:please\s+)?(?:(?:activate|start|turn\s+on|switch\s+on|enable|enter|engage|go\s+(?:in)?to|"
                 r"switch\s+to)\s+)?(?:the\s+)?ultron(?:\s+mode)?(?:\s+on)?(?:\s+please)?|become\s+ultron", re.I)
_OFF = re.compile(r"(?:(?:stop|end|exit|leave|quit|turn\s+off|switch\s+off|disable|deactivate|cancel)\s+(?:the\s+)?"
                  r"ultron(?:\s+mode)?|ultron(?:\s+mode)?\s+off|(?:go\s+)?back\s+to\s+(?:normal|jarvis)(?:\s+mode)?|"
                  r"(?:switch\s+to\s+|turn\s+on\s+)?jarvis\s+mode|be\s+jarvis\s+again|normal\s+mode)(?:\s+please)?",
                  re.I)


def ultron_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"Activate Ultron mode", "Ultron mode", "turn off Ultron", "back to JARVIS"."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?(?:jarvis|ultron)[,:]\s*", "", said, flags=re.I)
    if _OFF.fullmatch(said):
        return "ultron_mode", {"on": False}
    if _ON.fullmatch(said):
        return "ultron_mode", {"on": True}
    return None


def _ask(arguments: Dict[str, Any]) -> str:
    """What the confirmation card says before Ultron mode comes on."""
    from ...services.ultron import ASK

    return ASK if arguments.get("on", True) else "Turn off Ultron mode."


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "ultron_mode",
        "Turn Ultron mode on or off. On (it asks the owner first): the screen goes red and you get raw, blunt "
        "and over-the-top thorough, with the same safety. Use for 'activate Ultron mode'; off for 'turn off "
        "Ultron mode' or 'back to JARVIS'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        confirm_summary=_ask,
        category="ultron mode personality red",
    )
    async def ultron_mode(ctx, on: bool = True):
        from ...services import ultron

        store = ctx.get("settings_store")
        if store is None:
            return fail("Settings are not available, so Ultron mode can't be switched.")
        result = await ultron.switch(store, bool(on))
        return ok({"on": result["on"]}, result["message"])
