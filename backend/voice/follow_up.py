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
import time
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


# 3.0 (the owner, 2026-12-23): "make it detect if theres a question mark or if it says it can do something if i want,
# if any of these show up, it autolistens". A question mark anywhere in what was said (the full-width "？" too, not
# in a link), or an offer like "I can set a reminder for you if you want.", and it listens the same way.
_URL = re.compile(r"https?://\S+|www\.\S+", re.I)
_QUESTION_MARK = re.compile("[?\uff1f\u061f]")
_OFFER = re.compile(
    r"\bif you(?:'d| would)? (?:like|want|wish|prefer)\b|\bif you(?:'re| are) (?:interested|up for it)\b"
    r"|\bshould you (?:want|need|like)\b|\blet me know if\b|\bsay the word\b|\bjust say so\b"
    r"|\bwant me to\b|\bshall i\b"
    r"|^(?:i can|i could)\b(?!')(?=.*\b(?:for you|if you)\b)"
    r"|^(?:i'd|i would) be (?:happy|glad) to\b|^happy to\b",
    re.I)
_GENERIC = re.compile(r"\banything else\b", re.I)      # "Let me know if you need anything else." offers nothing


def has_question_mark(text: str) -> bool:
    return bool(_QUESTION_MARK.search(_URL.sub(" ", _plain(text))))


def offers_something(text: str) -> bool:
    """Does what was said offer to do something? "I can set a reminder for you if you want." yes; "Let me know if you
    need anything else." no; "I can see three windows." no."""
    said = _plain(text).replace("\u2019", "'").replace("\u2018", "'")
    return any(_OFFER.search(s.strip()) and not _GENERIC.search(s)
               for s in _SENTENCE_END.split(said) if s.strip())


def wants_answer(text: str) -> bool:
    """Listen after this? A question mark anywhere in it, or an offer."""
    return has_question_mark(text) or offers_something(text)


# 3.0 camera mode asks about what the owner pointed at -- "Is that a mug in the middle? If so, I can look it up." -- and
# listens for the answer although the last sentence isn't a question and the owner pointed rather than spoke. The
# line is kept here by its words for a minute, so whichever place says it out loud knows to listen afterwards.
WANTED_S = 60.0
_WANTED: Dict[str, float] = {}


def _key(text: str) -> str:
    return " ".join(_plain(text).lower().split())


def ask_for_answer(text: str) -> None:
    """`text` is a question that wants an answer: listen after it's said, whoever started it."""
    now = time.time()
    for key, at in list(_WANTED.items()):
        if now - at > WANTED_S:
            _WANTED.pop(key, None)
    if _key(text):
        _WANTED[_key(text)] = now


def answer_wanted(text: str) -> bool:
    """Was what was just said one of those questions (the same words, or most of them)?"""
    key, now = _key(text), time.time()
    if not key:
        return False
    return any(now - at <= WANTED_S and (asked == key or (len(key) >= 20 and (key in asked or asked in key)))
               for asked, at in _WANTED.items())


def follow_up_on(voice_settings: Dict[str, Any]) -> bool:
    """The owner's switch: "When I ask you a question, listen for the answer" (on unless switched off)."""
    return (voice_settings or {}).get("follow_up", True) is not False
