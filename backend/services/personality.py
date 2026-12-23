"""Personality styles (3.0): ready-made ways for JARVIS to talk, and plain words that nudge it a step.

From the v3 plan: "Personality settings: adjust how JARVIS talks." Every part of a style was already a setting
(the tone, how formal, how much humour, how long the answers are, emojis); a style sets them together, and
"be more playful" / "talk less" / "be more casual" move one of them a step. A style changes how JARVIS talks,
never what it may do: the rules, the confirmations and the permissions are the same in every one.

The examples are fixed lines written for each style, shown in Settings as examples -- not something the model
said.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

KNOBS = ("tone", "formality", "humour", "response_length", "emojis")

STYLES: Dict[str, Dict[str, Any]] = {
    "usual": {
        "label": "JARVIS (the usual)",
        "blurb": "Composed and polite, short answers, a dry joke now and then.",
        "example": "Your call with Sam is in twenty minutes. I've put the notes on the screen.",
        "set": {"tone": "composed", "formality": "formal", "humour": 0.2, "response_length": "concise",
                "emojis": True},
    },
    "friend": {
        "label": "Friend",
        "blurb": "Warm and casual, a little chattier, happy to joke.",
        "example": "Heads up, your call with Sam's in twenty minutes! The notes are up whenever you want them.",
        "set": {"tone": "warm", "formality": "casual", "humour": 0.6, "response_length": "balanced",
                "emojis": True},
    },
    "coach": {
        "label": "Coach",
        "blurb": "Upbeat and encouraging, and keeps you moving to the next step.",
        "example": "Twenty minutes to your call with Sam, and the notes are up, so you're ready. Next: a quick "
                   "look through them.",
        "set": {"tone": "encouraging", "formality": "neutral", "humour": 0.3, "response_length": "concise",
                "emojis": True},
    },
    "straight": {
        "label": "Straight to the point",
        "blurb": "The answer, and nothing else.",
        "example": "Call with Sam in 20 minutes. Notes on screen.",
        "set": {"tone": "terse", "formality": "neutral", "humour": 0.0, "response_length": "concise",
                "emojis": False},
    },
}

# The words for each style. ("friendly", "warm" and "blunt" are tones already, so they stay tones.)
_NAMES = {
    "usual": ("usual", "the usual", "jarvis", "normal", "default", "yourself", "your usual self", "regular",
              "standard", "butler", "usual self", "normal self"),
    "friend": ("friend", "a friend", "buddy", "pal", "mate", "my friend"),
    "coach": ("coach", "a coach", "my coach", "trainer", "motivator", "cheerleader"),
    "straight": ("straight", "straight to the point", "to the point", "direct", "no nonsense", "no-nonsense",
                 "straight-to-the-point", "brief"),
}

FORMALITY = ("casual", "neutral", "formal")
LENGTH = ("concise", "balanced", "detailed")
HUMOUR_STEP = 0.2


def _words(text: str) -> str:
    said = " ".join((text or "").lower().replace("’", "'").split()).strip(" .!?,")
    return said


def style_named(words: str) -> Optional[str]:
    """The style these words name ("coach", "the friend style", "straight to the point"), or None."""
    said = _words(words)
    said = re.sub(r"^(?:the|a|an|my|your)\s+", "", said)
    said = re.sub(r"\s+(?:style|personality|one|mode|voice)$", "", said)
    for key, names in _NAMES.items():
        if said in names or said == key:
            return key
    return None


def style_of(personality: Dict[str, Any]) -> str:
    """The style the settings are in right now, or "" (the owner's own mix, or their own description)."""
    if " ".join((personality.get("description") or "").split()):
        return ""
    for key, style in STYLES.items():
        wanted = style["set"]
        if all(_same(personality.get(knob, _default(knob)), wanted[knob]) for knob in KNOBS):
            return key
    return ""


def _default(knob: str) -> Any:
    return STYLES["usual"]["set"][knob]


def _same(have: Any, want: Any) -> bool:
    if isinstance(want, bool):
        return bool(have) is want
    if isinstance(want, float):
        try:
            return abs(float(have) - want) < 0.05
        except (TypeError, ValueError):
            return False
    return str(have or "") == want


def humour_words(value: Any) -> str:
    try:
        humour = float(value)
    except (TypeError, ValueError):
        humour = 0.2
    if humour <= 0.05:
        return "no jokes"
    if humour < 0.35:
        return "a little humour"
    if humour < 0.65:
        return "some humour"
    return "plenty of humour"


def summary(personality: Dict[str, Any]) -> str:
    """How JARVIS talks right now, in a sentence."""
    described = " ".join((personality.get("description") or "").split())
    if described:
        return f"In your own words: “{described}”."
    key = style_of(personality)
    if key:
        return f"The {STYLES[key]['label']} style: {STYLES[key]['blurb']}"
    tone = personality.get("tone") or "composed"
    return (f"Your own mix: {'an' if tone[:1] in 'aeiou' else 'a'} {tone} tone, {personality.get('formality') or 'formal'}, "
            f"{humour_words(personality.get('humour', 0.2))}, {personality.get('response_length') or 'concise'} "
            f"answers, emojis {'on' if personality.get('emojis', True) is not False else 'off'}.")


def listed() -> List[Dict[str, Any]]:
    return [{"key": key, "label": s["label"], "blurb": s["blurb"], "example": s["example"], "set": dict(s["set"])}
            for key, s in STYLES.items()]


def names_said() -> str:
    labels = [s["label"] for s in STYLES.values()]
    return ", ".join(labels[:-1]) + " or " + labels[-1]


async def _remember(store) -> None:
    """So "undo that" puts the last change back (the same undo as every other setting changed by asking)."""
    from ..ai.tools.control_tools import PERSONALITY_STYLE, _remember as remember

    await remember(store, "personality", PERSONALITY_STYLE)


async def apply_style(store, key: str) -> Tuple[bool, str]:
    """Talk in this style from now on. Returns (done, what to say)."""
    found = key if key in STYLES else style_named(key)
    if not found:
        return False, f"There's no “{key}” style. The styles are {names_said()}."
    style = STYLES[found]
    current = (await store.get("personality", {})) or {}
    if style_of(current) == found:
        return True, f"I'm already in the {style['label']} style."
    changes: Dict[str, Any] = dict(style["set"])
    put_aside = bool(" ".join((current.get("description") or "").split()))
    if put_aside:
        changes["description"] = ""                    # a description wins over the tone, so it steps aside
    await _remember(store)
    await store.patch("personality", changes)
    said = f"{style['label']} from now on: {style['blurb']}"
    if put_aside:
        said += " Your own description is put aside for it."
    return True, said + " Say “undo that” to go back."


async def adjust(store, knob: str, direction: str) -> Tuple[bool, str]:
    """One step: knob is humour, formality or length; direction is more or less."""
    more = direction == "more"
    current = (await store.get("personality", {})) or {}
    if knob == "humour":
        try:
            have = float(current.get("humour", 0.2))
        except (TypeError, ValueError):
            have = 0.2
        if more and have >= 0.95:
            return True, "That's already as much humour as I do."
        if not more and have <= 0.05:
            return True, "No jokes already."
        new = round(min(1.0, have + HUMOUR_STEP) if more else max(0.0, have - HUMOUR_STEP), 1)
        changes: Dict[str, Any] = {"humour": new}
        said = (f"A bit more humour from now on ({humour_words(new)})." if more
                else ("No jokes from now on." if new <= 0.05 else f"Fewer jokes from now on ({humour_words(new)})."))
    elif knob in ("formality", "length"):
        ladder, field = (FORMALITY, "formality") if knob == "formality" else (LENGTH, "response_length")
        have = current.get(field) or _default(field)
        at = ladder.index(have) if have in ladder else len(ladder) - 1 if knob == "formality" else 0
        step = at + (1 if more else -1)
        if step < 0 or step >= len(ladder):
            return True, {("formality", True): "I'm already as formal as I get.",
                          ("formality", False): "I'm already as casual as I get.",
                          ("length", True): "My answers are already as detailed as they go.",
                          ("length", False): "My answers are already as short as they go; for the answer and "
                                             "nothing else, say “be straight to the point”."}[(knob, more)]
        new_value = ladder[step]
        changes = {field: new_value}
        said = ({True: f"A bit more formal from now on ({new_value}).",
                 False: f"A bit more casual from now on ({new_value})."}[more] if knob == "formality"
                else {True: f"Longer answers from now on ({new_value}).",
                      False: f"Shorter answers from now on ({new_value})."}[more])
    else:
        return False, "I can turn up or down the humour, how formal I am, or how much I say."
    await _remember(store)
    await store.patch("personality", changes)
    return True, said + " Say “undo that” to put it back."


__all__ = ["STYLES", "KNOBS", "FORMALITY", "LENGTH", "style_named", "style_of", "summary", "listed", "names_said",
           "apply_style", "adjust", "humour_words"]
