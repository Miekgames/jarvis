"""The hologram home look (3.0, idea 60): "switch to the hologram home screen", "back to the rings".
The look itself is the screen's (components/HoloSphere.tsx, inside the core); this keeps the owner's choice as
the "home_look" setting: "hologram" or "rings" (the usual core)."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

SETTING = "home_look"
LOOKS = ("hologram", "rings")

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me|again))+$", re.I)
_HOLO = re.compile(r"(?:(?:switch|change|go)\s+to|use|show(?:\s+me)?|turn\s+on|put\s+on)\s+(?:the\s+|a\s+)?"
                   r"(?:hologram(?:\s+(?:home(?:\s+screen)?|look|sphere|globe))?|sphere\s+(?:look|home(?:\s+screen)?)|"
                   r"home\s+screen\s+hologram)|(?:the\s+)?home\s+screen\s+hologram", re.I)
_RINGS = re.compile(r"(?:(?:switch|change|go)\s+back\s+to|back\s+to|use|bring\s+back)\s+(?:the\s+)?"
                    r"(?:rings|normal\s+(?:home\s+screen|look|core)|usual\s+(?:home\s+screen|look|core))|"
                    r"(?:turn\s+off|hide|lose)\s+the\s+hologram(?:\s+(?:home(?:\s+screen)?|look|sphere))?", re.I)


def look_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")
    if _RINGS.fullmatch(said):
        return "home_look", {"look": "rings"}
    if _HOLO.fullmatch(said):
        return "home_look", {"look": "hologram"}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "home_look",
        "Change the home screen's look. hologram: a sphere of light on a glowing ring, inside the "
        "usual rings; rings: the usual core with the hexagon in the middle. 'switch to the hologram home screen', 'back to the rings'.",
        {"type": "object", "properties": {"look": {"type": "string", "enum": list(LOOKS)}}, "required": ["look"]},
        category="home screen look hologram sphere rings core appearance",
    )
    async def home_look(ctx, look: str = "hologram"):
        look = str(look or "").strip().lower()
        if look not in LOOKS:
            return fail("Say hologram or rings.")
        store = ctx.get("settings_store")
        if store is None:
            return fail("Settings aren't available right now.")
        await store.set(SETTING, look, actor="home_look")
        return ok({"look": look}, "Hologram home screen on: the sphere, on its ring."
                  if look == "hologram" else "Back to the rings.")


__all__ = ["register", "look_said", "SETTING", "LOOKS"]
