"""Said naturally (3.0; the owner, 2026-12-24: "lets also make it so i can speak more naturally").

Speech isn't typed. "Um, can you go ahead and turn off the lamp for me, thanks" is "turn off the lamp" with an um, a
lead-in and a thanks around it, and "turn on, turn on the lamp" is a word said twice. When what was said isn't one of
the ways JARVIS knows, it's tried once more without them (orchestrator._plain_chain).

Only the wrapping comes off: never a word that changes what's asked ("don't", "not", a time, a name). The model, when
it's needed, still gets exactly what was said.
"""
from __future__ import annotations

import re

# Sounds, not words: "um", "uhh", "erm", "hmm".
_UM = re.compile(r"(?:,\s*)?(?<![\w'])(?:u+m+|u+h+m*|e+r+m+|e+r+|h+m+|m{2,}|a+h+)(?![\w'])[,.]?", re.I)
# ", like," and ", you know," in the middle of a sentence.
_ASIDE = re.compile(r",\s*(?:like|you\s+know|i\s+mean|basically|kind\s+of|sort\s+of)\s*,", re.I)
# A word or a few said twice: "turn on, turn on the lamp", "the the lamp".
_TWICE = re.compile(r"\b((?:[\w']+\s+){0,2}[\w']+)(?:[\s,]+\1\b)+", re.I)
# What's said before the request.
_LEAD = re.compile(
    r"^(?:"
    r"(?:okay|ok|alright|all\s+right|so|well|hey|yo|right|now|and|like|actually|oh|uh|um|yeah|yes|cool)\b[,.!\s]*"
    r"|(?:hey\s+)?jarvis\b[,:.!\s]*"
    r"|(?:can|could|would|will)\s+you\s+(?:please\s+)?(?:just\s+)?(?:go\s+ahead\s+and\s+)?(?:please\s+)?"
    r"|(?:can|could)\s+i\s+get\s+you\s+to\s+"
    r"|(?:please\s+)?(?:go\s+ahead\s+and|just)\s+"
    r"|please\s+"
    r"|i\s+(?:want|need|would\s+like|'d\s+like|wanna)\s+you\s+to\s+"
    r"|(?:i\s+(?:would|'d)\s+(?:love|like)\s+(?:it\s+)?)?if\s+you\s+(?:could|can|would)\s+"
    r"|do\s+me\s+a\s+favou?r\s+and\s+"
    r"|(?:is\s+it\s+possible|any\s+chance)\s+(?:for\s+you\s+)?(?:to\s+|you\s+(?:could|can)\s+)"
    r")", re.I)
# What's said after it.
_TAIL = re.compile(
    r"(?:[\s,]+(?:please|for\s+me|thanks|thank\s+you(?:\s+(?:so|very)\s+much)?|thx|cheers|if\s+you\s+(?:can|could|would|"
    r"don'?t\s+mind)|real\s+quick|quickly|jarvis|okay|ok|would\s+you|will\s+you|could\s+you|can\s+you|right\s+now|now|"
    r"(?:and\s+)?that'?s\s+it|buddy|man|bro|mate|yeah|(?:that\s+would|that'?d|it\s+would|it'?d)\s+be\s+(?:great|nice|"
    r"awesome|perfect|amazing|cool|good)))+[\s?.!,]*$", re.I)


def tidy(said: str) -> str:
    """What was said without the ums, the lead-in and the thanks; "" if nothing is left."""
    text = " ".join((said or "").replace("’", "'").split())
    text = _UM.sub(" ", text)
    text = _ASIDE.sub(" ", text)
    text = " ".join(text.split())
    text = _TWICE.sub(r"\1", text)
    for _ in range(5):
        trimmed = _LEAD.sub("", text, count=1).lstrip(" ,.!")
        trimmed = _TAIL.sub("", trimmed).rstrip(" ,")
        if trimmed == text:
            break
        text = trimmed
    return " ".join(text.strip(" ,.!?").split())


__all__ = ["tidy"]
