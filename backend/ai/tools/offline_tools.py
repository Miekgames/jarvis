"""Offline mode (3.0, the owner's list 37): "is the internet down?", "what still works offline?", "forget what's
waiting". The service is services/offline.py; the tool registry asks it before anything that needs the internet."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_STATUS = re.compile(r"(?:is|are)\s+(?:the\s+|my\s+)?(?:internet|wi-?fi|connection|network)\s+(?:down|out|working|up|back|ok(?:ay)?)"
                     r"|(?:are\s+we|am\s+i|are\s+you)\s+(?:offline|online|connected)"
                     r"|(?:do\s+)?(?:we|i|you)\s+have\s+(?:the\s+)?internet"
                     r"|what\s+(?:still\s+)?works\s+(?:when\s+(?:i'?m|we'?re|you'?re)\s+)?offline"
                     r"|what\s+(?:can|could)\s+you\s+(?:still\s+)?do\s+(?:offline|without\s+(?:the\s+)?internet)", re.I)
_FORGET = re.compile(r"(?:forget|drop|clear|cancel)\s+(?:what'?s|what\s+is|everything|the\s+(?:questions?|things?))\s+"
                     r"(?:waiting|queued)(?:\s+for\s+(?:the\s+)?internet)?", re.I)


def offline_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r",?\s+(?:jarvis|right\s+now|now)$", "", said, flags=re.I)
    if _FORGET.fullmatch(said):
        return "offline_status", {"action": "forget"}
    if _STATUS.fullmatch(said):
        return "offline_status", {"action": "status"}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "offline_status",
        "Whether the internet is up, what still works without it, and the questions waiting to be answered when it's "
        "back; 'forget' drops them. 'is the internet down?', 'what still works offline?', 'forget what's waiting'.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["status", "forget"]}}},
        permission="system.info",
        risk=Risk.LOW,
        category="offline online internet connection network wifi down",
    )
    async def offline_status(ctx, action: str = "status"):
        offline = ctx.get("offline")
        if offline is None:
            return fail("I can't tell from here.")
        if action == "forget":
            count = offline.forget()
            return ok({"forgotten": count}, f"Dropped {count} waiting question{'s' if count != 1 else ''}." if count
                      else "Nothing was waiting.")
        return ok(offline.status(), offline.answer())
