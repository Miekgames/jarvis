"""Listening for the answer when JARVIS ends with a question (2.1).

JARVIS asked "Want me to add it to your calendar?" and stopped -- and the owner had to say "Jarvis" again
before answering. Now, when what was said out loud ends with a question, the microphone opens for the answer
by itself: the listening chime plays, and if nothing is said within a few seconds it closes again quietly
(the closing tone, no "sorry").

It only follows up:
  * when the whole reply was spoken (not cut short, not talked over) and its last sentence is a question;
  * when the owner spoke to JARVIS to begin with (a typed question gets a typed answer);
  * when the wake word is listening on this PC and isn't paused (by the owner, a call or a game);
  * up to three times in a row, so a chain of questions can't keep the microphone open for ever;
  * with "When I ask you a question, listen for the answer" on (Voice settings; on by default).
"""
from __future__ import annotations

import re
from typing import Any, Dict

MAX_IN_A_ROW = 3            # follow-ups before it waits for the wake word again
LEAD_IN_S = 6.0             # how long it waits for the answer to start
SETTLE_S = 0.4              # after the reply stops, before listening: the speakers' tail isn't the answer
HEARD_LATELY_S = 180.0      # a reply this soon after a spoken command was an answer to it

_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MARKS = re.compile(r"[*_`#>~|]+")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]+")
_CLOSERS = " \t\r\n\"'”’)]}».…"
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _plain(text: str) -> str:
    said = _LINK.sub(r"\1", text or "")
    said = _MARKS.sub("", said)
    said = _EMOJI.sub("", said)
    return " ".join(said.split())


def last_sentence(text: str) -> str:
    """The last sentence of a reply, without the markdown, emoji or closing quotes around it."""
    said = _plain(text)
    if not said:
        return ""
    parts = [p for p in _SENTENCE_END.split(said) if p.strip()]
    return parts[-1].strip() if parts else ""


def ends_with_question(text: str) -> bool:
    """Does what was said end by asking the owner something? "Want me to add it?" yes; "Done." no;
    "Should I? I'll check." no (the question isn't last); "Want me to add it? 🙂" yes."""
    last = last_sentence(text)
    if not last:
        return False
    # Closing quotes and brackets after the "?" ("...called “Lunch?”") still end on the question; a "."
    # after it doesn't, but an ellipsis-free "?" followed only by closers does.
    trimmed = last.rstrip(" \t\"'”’)]}»")
    return trimmed.endswith("?")


def follow_up_on(voice_settings: Dict[str, Any]) -> bool:
    """The owner's switch: "When I ask you a question, listen for the answer" (on unless switched off)."""
    return (voice_settings or {}).get("follow_up", True) is not False
