"""A tool's note, as something to say to the owner.

A command said plainly runs straight away and its note is the reply. Some notes end with a word for the
model ("Say exactly this result.", "Ask the owner which date to use."), and the owner was read those out
too: "10 miles = 16.0934 km Say exactly this result." Here the words meant for the model are left out, or
turned round to face the owner. The model itself still gets the note as written.
"""
from __future__ import annotations

import re

_SENTENCE = re.compile(r"(?<=[.!?])[ \t]+")

# Whole sentences that only tell the model how to say it.
_ONLY_FOR_THE_MODEL = re.compile(
    r"(?:(?:say|report|repeat|give|state)\s+(?:exactly\s+)?(?:this|it)(?:\s+result)?(?:\s+exactly)?"
    r"|(?:quote|use)\s+the\s+[‘'\"“]?\w+[’'\"”]?\s+(?:times?|values?|numbers?|words?)\s+exactly(?:\s+as\s+given)?"
    r"|tell\s+(?:the\s+owner|them)\s+(?:that|this|so)(?:\s+(?:plainly|briefly|exactly))?"
    r"|say\s+so(?:\s+plainly)?(?:,?\s+(?:and|rather)\s+(?!ask\b)[^.!?]*)?"
    r"|do\s+not\s+suggest\s+[^.!?]*"
    r"|tell\s+(?:the\s+owner|them)\s+(?:that|this|so)\b[^.!?]*\bdo\s+not\b[^.!?]*)[.!]?", re.I)

# A sentence that names a command by its inside name ("call read_email with its id", "use action='list'") is for the
# model; tacked on after a comma, only that part goes.
_A_TOOL = r"(?:\b(?:call|use|with|run)\s+[a-z]+(?:_[a-z0-9]+)+\b|\b(?:action|kind|mode)=)"
_INSIDE_NAME = re.compile(_A_TOOL)
_TAIL_WITH_NAME = re.compile(r",?\s+(?:or|and|then)\s+(?:(?!\b(?:or|and|then)\b)[^.!?])*" + _A_TOOL + r"[^.!?]*(?=[.!?]?$)")

# "Say so, and ask the owner for the date if they know it." -- the part that's a question for the owner.
_LEAD_IN = re.compile(r"^(?:say\s+so(?:\s+plainly)?|tell\s+(?:the\s+owner|them)\s+(?:exactly\s+)?(?:this|that))"
                      r"(?:\s+plainly)?\s*,?\s+and\s+(?=ask\b)", re.I)
_ASK = re.compile(r"^ask\s+(?:(?:the\s+owner|them)\s+|(?=which\b|what\b|when\b|where\b|who\b|how\b))(?P<rest>.+)$",
                  re.I | re.S)
# "... = 16.0934 km Say exactly this result." -- tacked on with no full stop before it.
_TACKED_ON = re.compile(r"\s+(?:say|report)\s+exactly\s+this(?:\s+result)?[.!]?$", re.I)
_THEY = ((re.compile(r"\b(they)\s+(are|were)\b", re.I), r"you \2"), (re.compile(r"\bthey're\b", re.I), "you're"),
         (re.compile(r"\bthey\b", re.I), "you"), (re.compile(r"\bthem\b", re.I), "you"),
         (re.compile(r"\btheir\b", re.I), "your"))


def _to_you(text: str) -> str:
    for pattern, word in _THEY:
        text = pattern.sub(word, text)
    return text


def _turned(sentence: str) -> str:
    """One sentence as it's said to the owner; "" for one that was only for the model."""
    said = sentence.strip()
    if _ONLY_FOR_THE_MODEL.fullmatch(said):
        return ""
    if _INSIDE_NAME.search(said):
        sentence = said = _TAIL_WITH_NAME.sub("", said).strip()
        if _INSIDE_NAME.search(said):
            return ""
    said = _LEAD_IN.sub("", said)
    asking = _ASK.match(said)
    if asking:
        rest = asking.group("rest")
        wanted = re.match(r"for\s+(.+)$", rest, re.I | re.S)
        if wanted:
            rest = wanted.group(1)
            return _to_you(("Tell me " if re.search(r"\bif\s+(?:they|you)\b", rest, re.I) else "I need ") + rest)
        return _to_you("Tell me " + rest)
    if re.match(r"the\s+owner\s+(?:can|could|has|needs?|should|must)\b", said, re.I):
        # "The owner can add folders..., or ask you to index one."
        sentence = re.sub(r"\bask\s+you\b", "ask me", re.sub(r"^\s*the\s+owner\b", "You", sentence, flags=re.I), flags=re.I)
        sentence = re.sub(r"^You\s+(has|needs)\b", lambda m: "You " + {"has": "have", "needs": "need"}[m.group(1).lower()], sentence)
    return re.sub(r"\bonly\s+the\s+owner\s+knows\b", "Only you know", sentence, flags=re.I)


def for_owner(message: str) -> str:
    """The note without its asides to the model ("" when there was nothing else in it)."""
    if not message or not (re.search(r"owner|them\b|exactly|\bsay\s+so\b|do not suggest", message, re.I)
                           or _INSIDE_NAME.search(message)):
        return message or ""
    lines = []
    for line in _TACKED_ON.sub("", message).split("\n"):
        kept = [t for t in (_turned(s) for s in _SENTENCE.split(line)) if t.strip()]
        if kept or not line.strip():
            lines.append(" ".join(kept))
    return "\n".join(lines).strip()


_A_COUNT = re.compile(r"(?:there\s+(?:is|are)\s+)?\d[\d,]*(?:\s+of\s+\d+)?\s+[a-z][\w ()/'-]{2,60}?"
                      r"(?:\s+in\s+the\s+last\s+\d+\s*\w+)?[.!]?", re.I)


def only_a_count(message: str) -> bool:
    """"3 automation(s)." -- how many, and not a word about which ("4 minutes left." is an answer)."""
    said = for_owner(message).strip()
    if re.match(r"\d[\d,]*\s+[\w -]{2,40}\(s\)", said) and len(said) < 120:
        return True
    return bool(_A_COUNT.fullmatch(said)) and not re.search(
        r"\b(?:left|ago|seconds?|minutes?|hours?|days?|weeks?|months?|years?)\b(?!\.?$)|\b(?:left|ago|minutes?|hours?|"
        r"days?|weeks?|months?|years?)[.!]?$", re.sub(r"\s+in\s+the\s+last\s+\d+.*$", "", said), re.I)


def listed(noun: str, items, empty: str = "", limit: int = 8) -> str:
    """"You have 2 reminders:" and a line for each; `empty` (or "You have no reminders.") when there are none."""
    items = [str(i) for i in items if str(i).strip()]
    plural = noun[:-1] + "ies" if noun.endswith("y") and noun[-2:-1] not in "aeiou" else noun + "s"
    if not items:
        return empty or f"You have no {plural}."
    more = len(items) - limit
    lines = [f"You have {len(items)} {noun if len(items) == 1 else plural}:"] + [f"- {i}" for i in items[:limit]]
    if more > 0:
        lines.append(f"- and {more} more")
    return "\n".join(lines)
