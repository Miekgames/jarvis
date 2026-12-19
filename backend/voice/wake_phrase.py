""""Wake up, Jarvis" / "Jarvis, wake up" (2.4): what counts as saying it.

Two steps, both on this PC. The wake-word model ("Hey Jarvis") gives a name on its own a lower score, and a very
different one from voice to voice (0.04 to 1.0, measured), while ordinary talk scores 0.000. So a low score is only
a reason to look closer: the last few seconds are turned into words, and only the phrase itself counts.
"""
from __future__ import annotations

import re

# How Whisper writes the name when it mishears it.
NAMES = ("jarvis", "jarvus", "jervis", "travis", "javis", "jarvas", "jervus", "jarviss")

# A score worth looking closer at, and one that says the name was certainly said.
CANDIDATE = 0.04
NAME_HEARD = 0.5
# How much is listened back to, and how long to keep listening after the name ("Jarvis, wake up").
BEFORE_S = 2.4
AFTER_S = 1.3
# The PC isn't asked to look closer more often than this.
EVERY_S = 4.0

_NAME = r"(?:%s)" % "|".join(NAMES)
_POLITE = r"(?:\s+(?:please|now|buddy|man|for\s+me|already|come\s+on|rise\s+and\s+shine))*"
_WAKE = r"(?:wake\s*up|wakeup|time\s+to\s+wake\s*up|get\s+up)"
_PHRASE = re.compile(
    rf"(?:(?:hey|hi|ok|okay|yo|alright|all\s+right|come\s+on|please)\s+)*"
    rf"(?:{_WAKE}{_POLITE}\s+{_NAME}(?:\s+{_WAKE})?|{_NAME}\s+(?:please\s+)?(?:it's\s+)?{_WAKE}(?:\s+{_NAME})?){_POLITE}", re.I)


_ALONE = re.compile(rf"{_WAKE}{_POLITE}", re.I)


def is_wake_phrase(text: str, score: float = 0.0) -> bool:
    """Is this -- or the last sentence of it -- "wake up, Jarvis"? Not "I had to wake up Jarvis at six".

    `score` is the wake-word model's own: when it's certain the name was said, "wake up" by itself is enough
    (Whisper sometimes leaves the name out of "Jarvis, wake up")."""
    plain = (text or "").replace("\u2019", "'")
    whole = " ".join(re.sub(r"[^\w' ]+", " ", plain).split())
    if _PHRASE.fullmatch(whole) or (score >= NAME_HEARD and _ALONE.fullmatch(whole)):
        return True
    # "Wake up. Jarvis!" is one phrase written as two sentences, so the last two are tried together too.
    parts = [" ".join(re.sub(r"[^\w' ]+", " ", p).split()) for p in re.split(r"[.!?\n]+", plain)]
    parts = [p for p in parts if p]
    return any(_PHRASE.fullmatch(" ".join(parts[-n:])) for n in (1, 2) if len(parts) >= n)
