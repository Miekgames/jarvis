"""The morning card on the phone (3.0, idea 11): the morning brief as a card at the top of the phone's screen.

The brief is the same one JARVIS already writes (services/brain.py, morning()): the weather, the calendar, what's
due, what's on the owner's plate. Here it's cut into lines for the card. The card shows on a phone in the morning
until it's put away ("Got it", for that day, on that phone), and a tap on the "Good morning" notification opens it.
Nothing new is looked up for it, and looking at it isn't the brief itself (no journal entry).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List

MORNING_FROM, MORNING_UNTIL = 4, 12          # 4 AM until noon
_TIP = "Say “note: …”"
_ICON = re.compile(r"^([\u2300-\u23ff\u2600-\u27bf\u2b00-\u2bff\U0001F300-\U0001FAFF][\ufe0f\u200d\U0001F300-\U0001FAFF]*)\s*")


def is_morning(now: datetime) -> bool:
    return MORNING_FROM <= now.hour < MORNING_UNTIL


def _plain(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"\1", text).strip()


def card_from(brief: str) -> Dict[str, Any]:
    """{"title": "Good morning. Wednesday 23 December", "lines": [{"icon": "🌤️", "text": "..."}]}."""
    parts = [p.strip() for p in (brief or "").split("\n\n") if p.strip()]
    title = "Good morning"
    if parts and "Good morning" in parts[0]:
        title = _plain(_ICON.sub("", parts.pop(0)))
    lines: List[Dict[str, str]] = []
    for part in parts:
        if part.startswith(_TIP):
            continue
        found = _ICON.match(part)
        icon = found.group(1) if found else ""
        lines.append({"icon": icon, "text": _plain(part[found.end():] if found else part)})
    return {"title": title, "lines": lines}


def spoken(card: Dict[str, Any]) -> str:
    """The card read out: the title, then each line, lists as sentences."""
    said = [card.get("title", "Good morning") + "."]
    for line in card.get("lines", []):
        text = re.sub(r":\s*\n- ", ": ", line["text"])            # "On your plate (3): Finish the essay; Buy..."
        text = text.replace("\n- ", "; ").replace("\n", " ")
        said.append(text if text.endswith((".", "!", "?", "”")) else text + ".")
    return " ".join(said)


__all__ = ["MORNING_FROM", "MORNING_UNTIL", "card_from", "is_morning", "spoken"]
