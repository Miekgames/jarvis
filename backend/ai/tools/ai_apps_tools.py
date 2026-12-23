"""AI apps by voice (3.0): "which AI apps are connected?", "disconnect the AI apps". services/ai_apps.py does the
work; connecting one is done from the AI app itself, and the owner says yes on their own screen."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_STATUS = re.compile(r"^(?:which|what)\s+ai\s+apps\s+(?:are\s+)?(?:connected|can\s+use\s+(?:you|jarvis))"
                     r"|^(?:show|list)\s+(?:me\s+)?(?:the\s+)?(?:connected\s+)?ai\s+apps$")
_OFF = re.compile(r"^disconnect\s+(?:all\s+)?(?:the\s+|my\s+)?ai\s+apps$|^(?:cut\s+off|kick\s+out)\s+(?:the\s+)?ai\s+apps$")


def ai_apps_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").lower().replace("’", "'").split()).strip(" .!?")
    said = re.sub(r"^(?:jarvis,?\s+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?", "", said)
    if _STATUS.match(said):
        return "ai_apps_status", {}
    if _OFF.match(said):
        return "ai_apps_disconnect", {}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "ai_apps_status",
        "Say which AI apps (like Claude) are connected to JARVIS as a connector, and which cloud AI, if any, JARVIS "
        "thinks with. For 'which AI apps are connected?'.",
        {"type": "object", "properties": {}},
        category="ai apps connector mcp claude duet brain connected",
    )
    async def ai_apps_status(ctx):
        apps = ctx.get("ai_apps")
        if apps is None:
            return fail("AI apps aren't available.")
        shown = await apps.shown()
        names = [c["name"] for c in shown["clients"]]
        parts = [("Connected: " + ", ".join(names) + ".") if names else "No AI apps are connected."]
        if not shown["allowed"]:
            parts.append("The “AI app connector” permission is off, so none can connect.")
        elif not shown["link"]:
            parts.append("The public link is off, so AI apps can't reach JARVIS (Settings, Online).")
        else:
            parts.append(f"The connector's address is {shown['address']}.")
        brain = shown["brain"]
        if brain.get("elsewhere"):
            parts.append(f"I think with {brain['provider']} (chosen in Setup)." if brain["provider"]
                         and brain["provider"] != "ollama" else "I think with the local model.")
        else:
            label = next((c["label"] for c in brain["choices"] if c["id"] == brain["provider"]), "")
            parts.append(f"I think with {label}." if label and brain["has_key"] else "I think with the local model.")
        return ok({"connected": names}, " ".join(parts))

    @registry.add(
        "ai_apps_disconnect",
        "Disconnect every AI app from JARVIS's connector: their sign-ins stop working at once. Always allowed.",
        {"type": "object", "properties": {}},
        category="ai apps connector disconnect revoke",
    )
    async def ai_apps_disconnect(ctx):
        apps = ctx.get("ai_apps")
        if apps is None:
            return fail("AI apps aren't available.")
        gone = await apps.disconnect(via="voice")
        return ok({"disconnected": gone}, f"Disconnected {gone} AI app{'s' if gone != 1 else ''}." if gone
                  else "No AI apps were connected.")


__all__ = ["ai_apps_said", "register"]
