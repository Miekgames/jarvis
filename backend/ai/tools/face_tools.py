"""The speaking face (3.0, idea 59): "show your face", "show your face when you talk", "hide your face".
The face itself is the screen's (components/SpeakingFace.tsx, inside the core); this keeps the owner's choice
as the "speaking_face" setting: "on", "talking" (only while JARVIS speaks) or "off"."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

SETTING = "speaking_face"
MODES = ("on", "talking", "off")

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me|again))+$", re.I)
_FACE = r"(?:your|the|a|jarvis'?s?)\s+(?:speaking\s+|particle\s+|talking\s+)?face"
_TALKING = re.compile(rf"(?:show|use|put\s+on)\s+(?:me\s+)?{_FACE}\s+(?:only\s+)?(?:when|while)\s+you(?:'re|\s+are)?\s+"
                      r"(?:talk(?:ing)?|speak(?:ing)?)", re.I)
_ON = re.compile(rf"(?:show|use|put\s+on|turn\s+on)\s+(?:me\s+)?{_FACE}|(?:turn\s+on\s+)?(?:the\s+)?speaking\s+face(?:\s+on)?",
                 re.I)
_OFF = re.compile(rf"(?:hide|turn\s+off|take\s+off|lose|remove)\s+{_FACE}|no\s+(?:more\s+)?face|"
                  r"(?:turn\s+)?(?:the\s+)?speaking\s+face\s+off|bring\s+back\s+the\s+hexagon", re.I)


def face_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")
    if _OFF.fullmatch(said):
        return "speaking_face", {"mode": "off"}
    if _TALKING.fullmatch(said):
        return "speaking_face", {"mode": "talking"}
    if _ON.fullmatch(said):
        return "speaking_face", {"mode": "on"}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "speaking_face",
        "Show JARVIS's speaking face, a face of particles inside the core whose mouth moves with JARVIS's voice. "
        "mode: on (always), talking (only while speaking) or off (the hexagon). 'show your face', "
        "'show your face when you talk', 'hide your face'.",
        {"type": "object", "properties": {"mode": {"type": "string", "enum": list(MODES)}}, "required": ["mode"]},
        category="face speaking face particles core look screen appearance",
    )
    async def speaking_face(ctx, mode: str = "on"):
        mode = str(mode or "").strip().lower()
        if mode not in MODES:
            return fail("Say on, when talking, or off.")
        store = ctx.get("settings_store")
        if store is None:
            return fail("Settings aren't available right now.")
        await store.set(SETTING, mode, actor="speaking_face")
        said = {"on": "My face is in the core now: its mouth moves with my voice.",
                "talking": "My face shows in the core only while I'm talking.",
                "off": "Face off: the core's back to the hexagon."}[mode]
        return ok({"mode": mode}, said)


__all__ = ["register", "face_said", "SETTING", "MODES"]
