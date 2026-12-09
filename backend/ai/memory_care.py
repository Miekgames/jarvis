"""Keeping memory true: what replaced what, what was only for a while, what's assumed.

The owner's answers (stage 4):

* **Outdated** -- "I moved to Denver" after JARVIS remembered "I live in
  Chicago": the new one replaces the old, the owner is told in one line, and
  the old one is kept as history ("put it back" undoes it).
* **Assumptions** -- what JARVIS picked up on its own is assumed until the
  owner confirms it, and it asks in a short batch now and then (the evening
  wrap-up), never mid-conversation: "I picked up 2 things today -- right?"
* **Temporary facts** -- "I'm in Paris this week" stops being used when the
  week ends, and moves to history.

Everything here is plain code except one question to the model -- which
earlier fact a new one makes untrue -- and that answer is only ever a number
pointing at a real row, checked before anything changes.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .memory import _tokens

MAX_CANDIDATES = 20

# -- how long a temporary fact lasts -----------------------------------------------------------------
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _end_of(day: date, tz) -> datetime:
    return datetime.combine(day, dtime(23, 59, 59), tzinfo=tz)


def until_from(lasts: str, now: Optional[datetime] = None) -> Optional[str]:
    """When a temporary fact stops being true, as UTC ISO -- from "today", "this week",
    "until 2026-12-10", "3 days", "until friday"... None when it lasts (or can't be read)."""
    said = " ".join((lasts or "").lower().replace("_", " ").split()).strip(" .")
    if not said or said in ("lasting", "permanent", "forever", "none", "durable", "long term"):
        return None
    now = (now or datetime.now().astimezone())
    tz = now.tzinfo
    today = now.date()
    said = re.sub(r"^(?:until|till|til|through|for)\s+", "", said)
    end: Optional[date] = None
    if said in ("today", "tonight", "now", "right now", "at the moment"):
        end = today
    elif said == "tomorrow":
        end = today + timedelta(days=1)
    elif said in ("this week", "the week", "the rest of the week"):
        end = today + timedelta(days=6 - today.weekday())
    elif said in ("this weekend", "the weekend"):
        end = today + timedelta(days=(6 - today.weekday()))
    elif said == "next week":
        end = today + timedelta(days=13 - today.weekday())
    elif said in ("this month", "the month", "the rest of the month"):
        end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    elif said == "next month":
        first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        end = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    elif said in _WEEKDAYS:
        ahead = (_WEEKDAYS.index(said) - today.weekday()) % 7
        end = today + timedelta(days=ahead)
    else:
        match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", said)
        if match:
            try:
                end = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                return None
        match = match or re.fullmatch(r"(?:the\s+next\s+|a\s+few\s+|)(\d+|a|one|two|three|four|five|six|seven)\s+"
                                      r"(day|days|week|weeks|month|months)", said)
        if end is None and match:
            words = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
            count = int(match.group(1)) if match.group(1).isdigit() else words[match.group(1)]
            unit = match.group(2)
            days = count * (30 if unit.startswith("month") else 7 if unit.startswith("week") else 1)
            end = today + timedelta(days=days)
    if end is None or end < today or end > today + timedelta(days=400):
        return None
    return _end_of(end, tz).astimezone(timezone.utc).isoformat()


# -- when something happened (the timeline) ----------------------------------------------------------
_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): number for number, name in enumerate(calendar.month_abbr) if name})


def day_from(when: str, now: Optional[datetime] = None) -> str:
    """The local date something happened, as YYYY-MM-DD: "today", "yesterday", "last
    week", "3 days ago", "in March", "2026-03-04", "March 4". Today when it can't be read."""
    now = now or datetime.now().astimezone()
    today = now.date()
    said = " ".join((when or "").lower().split()).strip(" .")
    said = re.sub(r"^(?:on|in|at|back in)\s+", "", said)
    if not said or said in ("today", "now", "just now", "this morning", "tonight", "this evening", "earlier"):
        return today.isoformat()
    if said in ("yesterday", "last night"):
        return (today - timedelta(days=1)).isoformat()
    if said == "last week":
        return (today - timedelta(days=7)).isoformat()
    if said == "last month":
        return (today.replace(day=1) - timedelta(days=1)).replace(day=1).isoformat()
    match = re.fullmatch(r"(\d+|a|one|two|three|four|five|six)\s+(day|days|week|weeks|month|months|year|years)\s+ago",
                         said)
    if match:
        words = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
        count = int(match.group(1)) if match.group(1).isdigit() else words[match.group(1)]
        unit = match.group(2)
        days = count * (365 if unit.startswith("year") else 30 if unit.startswith("month")
                        else 7 if unit.startswith("week") else 1)
        return (today - timedelta(days=days)).isoformat()
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", said)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            return today.isoformat()
    match = re.fullmatch(r"([a-z]+)(?:\s+(\d{1,2})(?:st|nd|rd|th)?)?(?:,?\s+(\d{4}))?", said) or \
        re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]+)(?:,?\s+(\d{4}))?", said)
    if match:
        groups = match.groups()
        if groups[0].isdigit():
            day_part, month_word, year_part = groups
        else:
            month_word, day_part, year_part = groups
        month = _MONTHS.get(month_word or "")
        if month:
            year = int(year_part) if year_part else today.year
            if not year_part and date(year, month, 1) > today:
                year -= 1                       # "in March", said in December, is this past March
            try:
                return date(year, month, int(day_part) if day_part else 1).isoformat()
            except ValueError:
                return date(year, month, 1).isoformat()
    return today.isoformat()


def period_range(period: str, now: Optional[datetime] = None) -> Tuple[Optional[str], Optional[str]]:
    """(first day, last day) for "March", "last month", "this year", "2025", "last week",
    "this week", "last 30 days"; (None, None) for everything."""
    now = now or datetime.now().astimezone()
    today = now.date()
    said = " ".join((period or "").lower().split()).strip(" .?")
    said = re.sub(r"^(?:in|during|from|for|over)\s+(?:the\s+)?", "", said)
    if not said or said in ("all", "everything", "ever", "all time"):
        return None, None
    if said in ("this week", "the week"):
        start = today - timedelta(days=today.weekday())
        return start.isoformat(), today.isoformat()
    if said == "last week":
        start = today - timedelta(days=today.weekday() + 7)
        return start.isoformat(), (start + timedelta(days=6)).isoformat()
    if said in ("this month", "the month"):
        return today.replace(day=1).isoformat(), today.isoformat()
    if said == "last month":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1).isoformat(), last.isoformat()
    if said in ("this year", "the year"):
        return date(today.year, 1, 1).isoformat(), today.isoformat()
    if said == "last year":
        return date(today.year - 1, 1, 1).isoformat(), date(today.year - 1, 12, 31).isoformat()
    match = re.fullmatch(r"(?:last|past)\s+(\d+)\s+(day|days|week|weeks|month|months)", said)
    if match:
        count, unit = int(match.group(1)), match.group(2)
        days = count * (30 if unit.startswith("month") else 7 if unit.startswith("week") else 1)
        return (today - timedelta(days=days)).isoformat(), today.isoformat()
    match = re.fullmatch(r"(\d{4})", said)
    if match:
        year = int(match.group(1))
        return date(year, 1, 1).isoformat(), date(year, 12, 31).isoformat()
    match = re.fullmatch(r"([a-z]+)(?:\s+(\d{4}))?", said)
    if match and _MONTHS.get(match.group(1)):
        month = _MONTHS[match.group(1)]
        year = int(match.group(2)) if match.group(2) else today.year
        if not match.group(2) and date(year, month, 1) > today:
            year -= 1
        return (date(year, month, 1).isoformat(),
                date(year, month, calendar.monthrange(year, month)[1]).isoformat())
    return None, None


# -- what a new fact replaces -----------------------------------------------------------------------
REPLACES_PROMPT = (
    "A new fact about the user was just learned. Below are facts remembered earlier.\n"
    "Which ONE earlier fact does the new fact make no longer true? That is: the same thing has "
    "changed -- where they live, their job, a preference, a person's name, a routine, a plan. "
    "A fact that only adds detail, or is about something else, is NOT replaced.\n"
    "Reply with only the number of the replaced fact. If the new fact only says the same as an "
    "earlier fact in other words, reply with that number and the word same, like: 2 same. "
    "Reply 0 if neither.\n\n"
    "New fact: {new}\n\nEarlier facts:\n{earlier}\n\nNumber:")


def candidates_for(new: Dict[str, Any], current: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Earlier current memories the new one might replace: the same kind of fact, or
    sharing words with it. Never itself, never a pinned memory the owner set up."""
    words = set(_tokens(new.get("value", "")))
    picked = []
    for memory in current:
        if (memory.get("id") == new.get("id") or memory.get("status", "current") != "current"
                or memory.get("pinned")):
            continue
        shared = words & set(_tokens(memory.get("value", "")))
        if memory.get("category") == new.get("category") or len(shared - {"user", "user's"}) >= 1:
            picked.append(memory)
    return picked[:MAX_CANDIDATES]


def judged(answer: str, count: int) -> Tuple[int, bool]:
    """The model's answer: (fact number 1..count or 0, whether it's the same fact said again)."""
    text = (answer or "").strip().lower()
    match = re.search(r"\d+", text)
    if len(text) > 30 or not match:       # not an answer to this question
        return 0, False
    number = int(match.group(0))
    if not 1 <= number <= count:
        return 0, False
    return number, bool(re.search(r"\bsame\b", text))


def replaced_number(answer: str, count: int) -> int:
    """The model's answer, as the number of the fact replaced (1..count), or 0."""
    number, same = judged(answer, count)
    return 0 if same else number


async def compare(ask, new: Dict[str, Any], candidates: Sequence[Dict[str, Any]]
                  ) -> Tuple[Optional[Dict[str, Any]], bool]:
    """(the earlier memory the new one is about, whether it only says it again).
    (old, False): the new fact replaces old. (old, True): a repeat. (None, False): new."""
    if not candidates:
        return None, False
    earlier = "\n".join(f"{n}. {c['value']}" for n, c in enumerate(candidates, 1))
    try:
        answer = await ask(REPLACES_PROMPT.format(new=new["value"], earlier=earlier))
    except Exception:
        return None, False
    number, same = judged(answer, len(candidates))
    return (candidates[number - 1] if number else None), same


async def find_replaced(ask, new: Dict[str, Any], candidates: Sequence[Dict[str, Any]]
                        ) -> Optional[Dict[str, Any]]:
    """Which earlier memory the new one makes untrue, if any. `ask(prompt) -> str`."""
    old, same = await compare(ask, new, candidates)
    return None if same else old


# -- saying a memory to the owner ----------------------------------------------------------------------
_VERB_FIX = {"is": "are", "was": "were", "has": "have", "does": "do", "doesn't": "don't", "isn't": "aren't",
             "hasn't": "haven't", "wasn't": "weren't"}


def said_back(fact: str) -> str:
    """as_you, starting with a capital: "You live in Denver"."""
    text = as_you(fact)
    return text[:1].upper() + text[1:]


def as_you(fact: str) -> str:
    """ "The user lives in Denver" -> "you live in Denver": how a memory reads to the owner."""
    text = " ".join((fact or "").split()).rstrip(".")

    def verb(match: "re.Match[str]") -> str:
        word = match.group(2)
        lower = word.lower()
        if lower in _VERB_FIX:
            fixed = _VERB_FIX[lower]
        elif re.search(r"(?:ss|sh|ch|x|o)es$", lower):
            fixed = word[:-2]
        elif re.search(r"[^aeiou]ies$", lower):
            fixed = word[:-3] + "y"
        elif lower.endswith("s") and not lower.endswith("ss"):
            fixed = word[:-1]
        else:
            fixed = word
        return f"{match.group(1)} {fixed}"

    about_them = bool(re.match(r"(?:the\s+)?user\b(?!')", text, re.I))
    text = re.sub(r"\b(?:the\s+)?user's\b", "your", text, flags=re.I)
    text = re.sub(r"\b((?:T|t)he\s+user)\s+([a-z']+)", lambda m: verb(m).replace(m.group(1), "you", 1), text)
    text = re.sub(r"\b(?:the\s+)?user\b", "you", text, flags=re.I)
    if about_them and not re.search(r"\b(?:they|them)\b", text, re.I):
        # "The user wants to tidy their desk": their = the user's. (Not when someone
        # else is in it -- "their kids... with them".)
        text = re.sub(r"\btheir\b", "your", text)
        text = re.sub(r"\bthemsel(?:f|ves)\b", "yourself", text)
    return text[:1].lower() + text[1:] if text.lower().startswith("you") else text


def replaced_note(old: Dict[str, Any], new: Dict[str, Any]) -> str:
    return (f"📝 Updated what I remember: {as_you(new['value'])} (it was: {as_you(old['value'])} -- "
            "kept in history). Say “put it back” to undo that.")


def batch_text(memories: Sequence[Dict[str, Any]]) -> str:
    """The evening wrap-up's question about what JARVIS assumed."""
    count = len(memories)
    lines = [f"🤔 I picked up {count} thing{'s' if count != 1 else ''} about you — "
             f"{'are these' if count != 1 else 'is this'} right?"]
    lines += [f"{n}. {as_you(m['value'])[:1].upper()}{as_you(m['value'])[1:]}" for n, m in enumerate(memories, 1)]
    lines.append("Say “those are right”, or tell me which is wrong (“2 is wrong”)." if count > 1
                 else "Say “that's right” or “that's wrong”.")
    return "\n".join(lines)


# -- the owner's answer to that batch ----------------------------------------------------------------
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1,
             "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
# Said plainly about the batch -- never a bare "yes", which could be answering anything.
_ALL_RIGHT = re.compile(
    r"^\W*(?:(?:yes|yeah|yep|yup)\W+)?(?:those|they|these|that|it|all\s+of\s+(?:them|those)|both(?:\s+of\s+them)?|"
    r"they'?re\s+all|those\s+are\s+all|all\s+(?:three|four|five))\s*(?:are|is|'re|'s)?\s*(?:all\s+)?"
    r"(?:right|correct|true|accurate|spot\s+on)(?:\W+(?:thanks|thank\s+you))?\W*$"
    r"|^\W*(?:yes|yeah|yep|yup)\W*(?:to\s+all|all\s+of\s+them|all\s+(?:of\s+)?(?:them|those)|both(?:\s+of\s+them)?)\W*$",
    re.I)
_ALL_WRONG = re.compile(
    r"^\W*(?:no\W+)?(?:those|they|these|that|it|all\s+of\s+them|both)\s*(?:are|is|'re|'s)?\s*(?:all\s+)?"
    r"(?:wrong|not\s+(?:right|true|correct)|false)\W*$|^\W*(?:none\s+of\s+(?:them|those)|neither)\s+(?:are|is)\s+"
    r"(?:right|correct|true)\W*$", re.I)
_NUMBER = r"(?:#\s*)?(\d|first|second|third|fourth|fifth|last|one|two|three|four|five)"
_WRONG = re.compile(
    rf"(?:number\s+|the\s+|no\.?\s*)?{_NUMBER}(?:\s+one)?\s+(?:is|'s|isn't|is\s+not|was)?\s*(?:wrong|not\s+(?:right|true|"
    rf"correct)|false|incorrect|isn'?t\s+(?:right|true))|(?:forget|drop|remove|not)\s+(?:number\s+|the\s+)?{_NUMBER}"
    rf"(?:\s+one)?|(?:wrong|incorrect)\s*(?::|-|is|are)?\s*(?:number\s+|the\s+)?{_NUMBER}", re.I)
_RIGHT = re.compile(
    rf"(?:number\s+|the\s+)?{_NUMBER}(?:\s+one)?\s+(?:is|'s|was)?\s*(?:right|correct|true|good|fine)|"
    rf"(?:keep|confirm)\s+(?:number\s+|the\s+)?{_NUMBER}", re.I)


def _number_of(word: str, count: int) -> int:
    word = (word or "").lower()
    number = int(word) if word.isdigit() else _ORDINALS.get(word, 0)
    if number == -1:
        number = count
    return number if 1 <= number <= count else 0


def batch_answer(text: str, count: int) -> Optional[Tuple[Set[int], Set[int]]]:
    """(numbers confirmed, numbers wrong) from the owner's answer, or None when it isn't one.

    "those are right" -> all confirmed; "2 is wrong" -> 2 wrong, the rest confirmed;
    "1 is right, 3 is wrong" -> as said, the rest left for later."""
    said = " ".join((text or "").replace("’", "'").replace("“", '"').replace("”", '"').split())
    if not said or count <= 0 or len(said) > 200:
        return None
    everything = set(range(1, count + 1))
    if _ALL_RIGHT.match(said):
        return everything, set()
    if _ALL_WRONG.match(said):
        return set(), everything
    wrong = {n for m in _WRONG.finditer(said) for n in [_number_of(next(g for g in m.groups() if g), count)] if n}
    right = {n for m in _RIGHT.finditer(said) for n in [_number_of(next(g for g in m.groups() if g), count)] if n}
    right -= wrong
    if not wrong and not right:
        return None
    if wrong and not right and re.search(r"\b(?:rest|others|other\s+ones?|the\s+rest)\b.*\b(?:right|correct|fine|good)\b|"
                                         r"\bonly\b", said, re.I):
        right = everything - wrong
    elif wrong and not right:
        # "2 is wrong" answers the whole batch: the ones not called wrong are right.
        right = everything - wrong
    return right, wrong


_PUT_BACK = re.compile(
    r"^\W*(?:no\W+|wait\W+)?(?:put\s+(?:it|that|the\s+old\s+one|the\s+old\s+memory)\s+back|undo\s+(?:that|the)\s+"
    r"(?:memory\s+)?(?:change|update)|undo\s+that\s+memory|that\s+(?:update|change)\s+(?:was|is)\s+wrong,?\s*put\s+it\s+back|"
    r"restore\s+the\s+old\s+(?:one|memory))\W*$", re.I)


def put_back_said(text: str) -> bool:
    return bool(_PUT_BACK.match(" ".join((text or "").replace("’", "'").split())))
