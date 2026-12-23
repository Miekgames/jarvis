"""Quick buttons on the phone (3.0, idea 12): a row of the owner's own one-tap phrases above the message bar.

Each button is a label and what it says. Tapped, it's sent as if typed -- the same path, the same permissions and
cards. One that ends with "…" is put in the message bar to be finished instead ("Remind me to …").
Saved on JARVIS (setting quick_buttons), so every phone has the same row; edited from the row itself.
"""
from __future__ import annotations

from typing import Any, Dict, List

SETTING = "quick_buttons"
MAX_BUTTONS = 8
MAX_LABEL, MAX_SAY = 24, 200
DEFAULTS: List[Dict[str, str]] = [
    {"label": "My plate", "say": "What's on my plate?"},
    {"label": "Today", "say": "What's on my calendar today?"},
    {"label": "Weather", "say": "What's the weather?"},
    {"label": "Remind me…", "say": "Remind me to …"},
]


def finishes_in_bar(say: str) -> bool:
    """Whether the button fills the message bar to be finished, rather than sending."""
    return say.rstrip().endswith(("…", "..."))


def buttons_of(stored: Any) -> List[Dict[str, Any]]:
    """What's saved (an empty row too, when the owner removed them all), or the starting row when nothing was ever
    saved; each with whether it fills the bar."""
    rows = stored if isinstance(stored, list) else DEFAULTS
    out = []
    for row in rows[:MAX_BUTTONS]:
        if isinstance(row, dict) and str(row.get("label", "")).strip() and str(row.get("say", "")).strip():
            say = str(row["say"])
            out.append({"label": str(row["label"]).strip()[:MAX_LABEL], "say": say[:MAX_SAY], "fill": finishes_in_bar(say)})
    return out


def validate(rows: Any) -> List[Dict[str, str]]:
    """What the screen sent, checked. ValueError says what's wrong, in words."""
    if not isinstance(rows, list):
        raise ValueError("The buttons should be a list.")
    if len(rows) > MAX_BUTTONS:
        raise ValueError(f"There's room for {MAX_BUTTONS} quick buttons.")
    out = []
    for row in rows:
        label = str((row or {}).get("label", "")).strip()
        say = str((row or {}).get("say", "")).strip()
        if not label or not say.strip():
            raise ValueError("Each button needs a name and what it says.")
        if len(label) > MAX_LABEL:
            raise ValueError(f"“{label[:30]}” is a long name for a button: {MAX_LABEL} letters at most.")
        if len(say) > MAX_SAY:
            raise ValueError(f"What “{label}” says is too long: {MAX_SAY} letters at most.")
        out.append({"label": label, "say": say})
    return out


__all__ = ["DEFAULTS", "MAX_BUTTONS", "SETTING", "buttons_of", "finishes_in_bar", "validate"]
