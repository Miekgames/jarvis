"""ORION online by voice (3.0): "put ORION online" (asks first), "take ORION offline", "is ORION online?".
services/online.py does the work; the public link reaches only the connector door."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_ON = re.compile(
    r"^(?:put|get|bring)\s+(?:orion|yourself)\s+online$"
    r"|^(?:turn\s+on|switch\s+on|open|make|start)\s+(?:the\s+|a\s+)?(?:public\s+link|connector\s+door)$"
    r"|^(?:give\s+(?:orion|yourself)|make\s+(?:orion|yourself))\s+a\s+public\s+link$")
_OFF = re.compile(
    r"^(?:take|put)\s+(?:orion|yourself)\s+offline$"
    r"|^(?:turn\s+off|switch\s+off|close|shut|stop|end)\s+(?:the\s+)?(?:public\s+link|connector\s+door)$"
    r"|^(?:no\s+more\s+public\s+link)$")
_ASK = re.compile(
    r"^(?:is|are)\s+(?:orion|you)\s+online$"
    r"|^(?:is\s+)?(?:the\s+)?public\s+link\s+(?:on|open)$"
    r"|^what(?:'s|\s+is)\s+(?:my|your|orion's|the)\s+public\s+link$"
    r"|^how\s+can\s+i\s+reach\s+(?:you|orion)\s+from\s+(?:outside|anywhere|my\s+phone)$"
    r"|^(?:orion\s+)?online\s+status$|^who\s+can\s+reach\s+(?:you|orion)$")


def online_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").lower().replace("’", "'").split()).strip(" .!?")
    said = re.sub(r"^(?:orion,?\s+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?", "", said)
    said = re.sub(r",?\s+(?:please|now|for\s+me)$", "", said)
    if _ON.match(said):
        return "online_link_on", {}
    if _OFF.match(said):
        return "online_link_off", {}
    if _ASK.match(said):
        return "online_status", {}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "online_status",
        "Say how ORION can be reached: from this PC, from the owner's Tailscale devices, and whether the public "
        "link (for AI apps) is on. For 'is ORION online?', 'what's my public link?'.",
        {"type": "object", "properties": {}},
        category="online public link reach outside tailscale status offline",
    )
    async def online_status(ctx):
        online = ctx.get("online")
        if online is None:
            return fail("The online settings aren't available.")
        status = await online.status()
        return ok({"link": status["link"], "url": status["url"]}, await online.summary())

    @registry.add(
        "online_link_on",
        "Put ORION online: a public https link (Tailscale Funnel) to the connector door, which is the only part of "
        "ORION it reaches, for AI apps to connect to. For 'put ORION online', 'turn on the public link'. Asks first.",
        {"type": "object", "properties": {}},
        risk=Risk.HIGH,
        permission="online.link",
        confirm_summary=lambda _args: ("Put ORION online? A public internet address will lead to the connector door "
                                       "(only that, never the rest of ORION). You can turn it off at any time."),
        category="online public link funnel connector door internet",
    )
    async def online_link_on(ctx):
        online = ctx.get("online")
        if online is None:
            return fail("The online settings aren't available.")
        done, said = await online.link_on("voice")
        return ok({"link": True}, said) if done else fail(said)

    @registry.add(
        "online_link_off",
        "Take ORION offline: turn the public link off and shut the connector door. Always allowed. For 'take "
        "ORION offline', 'turn off the public link'.",
        {"type": "object", "properties": {}},
        category="online offline public link close stop funnel",
    )
    async def online_link_off(ctx):
        online = ctx.get("online")
        if online is None:
            return fail("The online settings aren't available.")
        _done, said = await online.link_off("voice")
        return ok({"link": False}, said)


__all__ = ["online_said", "register"]
