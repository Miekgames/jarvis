"""The screen's layout (3.0, idea 61): where the core sits, with the conversation beside it.
"move the core to the left", "put the core on the right", "core in the middle". Kept as the "screen_layout"
setting ("middle", "left" or "right"); the screen arranges itself from it (App.tsx, global.css)."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

SETTING = "screen_layout"
LAYOUTS = ("middle", "left", "right")

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me|again|of\s+the\s+screen))+$", re.I)
_THING = r"(?:the\s+core|yourself|you|the\s+circle|the\s+rings|the\s+sphere|jarvis)"
_SIDE = re.compile(rf"(?:move|put|shift|slide)\s+{_THING}\s+(?:back\s+)?(?:to\s+the\s+|on\s+the\s+|in\s+the\s+|"
                   r"over\s+to\s+the\s+)?"
                   r"(left|right|middle|centre|center)(?:\s+side)?|(?:centre|center)\s+the\s+core|"
                   r"(?:core|layout)\s+(?:on\s+the\s+|in\s+the\s+)?(left|right|middle|centre|center)", re.I)


def layout_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")
    found = _SIDE.fullmatch(said)
    if not found:
        return None
    side = (found.group(1) or found.group(2) or "middle").lower()
    return "screen_layout", {"layout": "middle" if side in ("middle", "centre", "center") else side}


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "screen_layout",
        "Arrange the main screen: the core in the middle (the conversation under it), or on the left or right "
        "with the conversation beside it. 'move the core to the left', 'core in the middle'.",
        {"type": "object", "properties": {"layout": {"type": "string", "enum": list(LAYOUTS)}}, "required": ["layout"]},
        category="layout arrange screen core left right middle move appearance theme",
    )
    async def screen_layout(ctx, layout: str = "middle"):
        layout = str(layout or "").strip().lower()
        if layout not in LAYOUTS:
            return fail("Say left, right or middle.")
        store = ctx.get("settings_store")
        if store is None:
            return fail("Settings aren't available right now.")
        await store.set(SETTING, layout, actor="screen_layout")
        return ok({"layout": layout}, "Core in the middle, the conversation under it." if layout == "middle"
                  else f"Core on the {layout}, the conversation beside it. Widgets stay where you put them.")


__all__ = ["register", "layout_said", "SETTING", "LAYOUTS"]
