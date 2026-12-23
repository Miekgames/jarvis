"""Clip that (3.0, the owner's list 73): "Jarvis, clip that" -- services/game_clips.py presses Windows' (or
NVIDIA's) own "save the last 30 seconds" shortcut and says where the clip went."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...services.dictation import owner_speaking
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis|now|quick|real\s+quick))+$", re.I)
_SECONDS = r"(?:\d{1,3}|thirty|fifteen|sixty|few)\s+(?:seconds?|secs?)"
_CLIP = re.compile(r"clip\s+(?:that|it|this)(?:\s+(?:moment|play|bit))?|"
                   r"clip\s+(?:the\s+)?last\s+(?:" + _SECONDS + r"|bit|moment|minute)|"
                   r"save\s+(?:the\s+)?last\s+" + _SECONDS + r"(?:\s+of\s+(?:the\s+)?(?:game|gameplay))?|"
                   r"(?:save|make|grab|take)\s+(?:a|that|the)\s+clip(?:\s+of\s+(?:that|this|it))?|"
                   r"record\s+that\s+clip", re.I)


def clip_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("’", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said, count=1)).strip(" ,")
    return ("clip_that", {}) if _CLIP.fullmatch(said) else None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "clip_that",
        "Save the last 30 seconds of the game being played (Windows Game Bar's 'Record that', or NVIDIA Instant "
        "Replay), and say where the clip went. 'clip that', 'save the last 30 seconds'.",
        {"type": "object", "properties": {}},
        category="clip that record gameplay game save last 30 seconds replay capture video",
        timeout=40.0,
    )
    async def clip_that(ctx):
        clips = ctx.get("game_clips")
        if clips is None:
            return fail("Clipping only works on the PC running JARVIS (Windows).")
        if not owner_speaking():
            return fail("Only you can clip on your PC, at it or from a device allowed to control it.")
        result = await clips.clip()
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("game.clip", subject=result.get("how") or "none",
                                   detail={"saved": bool(result.get("ok")), "file": result.get("name", "")},
                                   result="ok" if result.get("ok") else "error")
            except Exception:
                pass
        if not result.get("ok"):
            return fail(result["message"], result)
        return ok(result, result["message"])
