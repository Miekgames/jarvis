"""Following up (2.2): "how did the quiz go?"

From the owner: JARVIS should be warm and curious -- remember the plans and
things they mention and follow up later, like a good assistant friend would.

How it works:

* **Noticing.** "I have a chem quiz tomorrow", "my interview is on Friday",
  "I've got a game tonight": when a message mentions one of the kinds of
  things people care how they went (a quiz, an exam, an interview, a game, a
  date, a trip...) with a day, it's kept -- what it was, and when to ask.
* **Asking, once.** After that day, the next greeting on wake asks ("How did
  the chem quiz go?"), and the model is told about it for a turn or two so it
  can ask when it fits. Never more than once a day, never more than one at a
  time, and never more than a week late.
* **Seeing and forgetting.** "What are you going to ask me about?" lists them;
  "don't ask about the quiz" forgets one; "stop following up" turns it off
  ("follow up on things again" turns it back on).

Kept in the settings store (key "followups"): a short list, on this PC only.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

KEY = "followups"
MAX_KEPT = 30
LATE_DAYS = 7               # asking about last month's quiz is odd
CONTEXT_TURNS = 2           # how many replies the model is reminded in

# The kinds of things people care how they went -- not everyday ones like class or a meeting.
KINDS = (r"quiz|test|exam|midterm|finals?|interview|game|match|tryouts?|audition|recital|concert|"
         r"performance|presentation|speech|date|trip|flight|appointment|surgery|race|tournament|"
         r"competition|party|wedding|first\s+day|checkup|check-up|game\s+night")
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WHEN = (r"today|tonight|tomorrow(?:\s+(?:morning|afternoon|evening|night))?|this\s+(?:morning|afternoon|evening)|"
         r"(?:on\s+|this\s+|next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|next\s+week|"
         r"this\s+weekend|on\s+the\s+weekend")
_LEAD = (r"(?:i\s+(?:have|'ve\s+got|got|had)|i've\s+got|i\s+am\s+(?:having|doing|taking|going\s+to)|"
         r"i'm\s+(?:having|doing|taking|going\s+to|going\s+on)|i\s+(?:will\s+)?(?:take|do)|we\s+(?:have|'ve\s+got)|"
         r"we're\s+(?:having|going\s+to)|my|our)")
_NOTICE = re.compile(
    rf"\b{_LEAD}\s+(?:an?\s+|the\s+|my\s+|our\s+|a\s+big\s+|another\s+)?(?P<what>(?:[\w'-]+\s+){{0,3}}?(?:{KINDS}))"
    rf"(?:\s+(?:is|are|'s))?(?:\s+(?:at|in|with)\s+[\w' -]{{1,30}}?)?\s+(?P<when>{_WHEN})\b", re.I)
_NOT = re.compile(r"\b(?:no|not|don'?t|didn'?t|never|cancel(?:l?ed)?|forget)\b", re.I)


def _items(store) -> List[Dict[str, Any]]:
    data = store.get_cached(KEY, None) if store is not None else None
    if not isinstance(data, dict):
        return []
    return [dict(i) for i in data.get("items") or [] if isinstance(i, dict)]


def is_on(store) -> bool:
    data = store.get_cached(KEY, None) if store is not None else None
    return not (isinstance(data, dict) and data.get("on") is False)


async def _save(store, items: List[Dict[str, Any]], on: Optional[bool] = None) -> None:
    current = store.get_cached(KEY, None)
    current = current if isinstance(current, dict) else {}
    await store.set(KEY, {"on": current.get("on", True) if on is None else on, "items": items[-MAX_KEPT:]},
                    actor="jarvis")


def when_day(when: str, today: date) -> date:
    """The day a "when" phrase is about."""
    said = " ".join(when.lower().split())
    if said.startswith("tomorrow"):
        return today + timedelta(days=1)
    if said.startswith(("today", "tonight", "this morning", "this afternoon", "this evening")):
        return today
    if said == "next week":
        return today + timedelta(days=7 - today.weekday())        # next Monday
    if "weekend" in said:
        return today + timedelta(days=(5 - today.weekday()) % 7)
    for index, name in enumerate(_DAYS):
        if name in said:
            ahead = (index - today.weekday()) % 7
            if said.startswith("next ") and ahead < 7:
                ahead = ahead + 7 if ahead else 7
            return today + timedelta(days=ahead or 7)
    return today


def noticed(text: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The thing worth asking about later in a message, or None."""
    said = " ".join((text or "").replace("’", "'").split())
    found = _NOTICE.search(said)
    if found is None or len(said) > 400:
        return None
    if _NOT.search(said[:found.start()] + " " + said[found.start():found.end()]):
        return None                                   # "I don't have a quiz tomorrow"
    now = now or datetime.now()
    what = " ".join(found.group("what").lower().split())
    what = re.sub(r"^(?:really|big|huge|important|little|stupid|annoying)\s+", "", what)
    day = when_day(found.group("when"), now.date())
    when = found.group("when").lower()
    if day == now.date() and not when.startswith("tonight") and now.hour < 17:
        ask_from = datetime.combine(day, datetime.min.time()).replace(hour=17)   # later today
    else:
        ask_from = datetime.combine(day + timedelta(days=1), datetime.min.time()).replace(hour=7)
    return {"what": what, "day": day.isoformat(), "ask_from": ask_from.isoformat(timespec="minutes")}


async def notice(store, text: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Keep it if a message mentions something to ask about later. Returns what was kept."""
    if store is None or not is_on(store):
        return None
    found = noticed(text, now)
    if found is None:
        return None
    items = _items(store)
    for item in items:
        if item["what"] == found["what"] and item["day"] == found["day"]:
            return None                               # said twice: still one question
    item = {"id": uuid.uuid4().hex[:8], **found, "asked": False, "offered": 0,
            "said": " ".join(text.split())[:160], "at": (now or datetime.now()).isoformat(timespec="minutes")}
    items.append(item)
    await _save(store, items)
    return item


def question(item: Dict[str, Any]) -> str:
    """"How did your chem quiz go?" """
    what = re.sub(r"^(?:the|my|your|our)\s+", "", item["what"])
    return f"How did your {what} go?"


def due(store, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The one thing to ask about now, if any."""
    if store is None or not is_on(store):
        return None
    now = now or datetime.now()
    waiting = []
    for item in _items(store):
        if item.get("asked"):
            continue
        try:
            ask_from = datetime.fromisoformat(item["ask_from"])
        except (KeyError, ValueError):
            continue
        if ask_from <= now <= ask_from + timedelta(days=LATE_DAYS):
            waiting.append((ask_from, item))
    return sorted(waiting, key=lambda pair: pair[0])[-1][1] if waiting else None


async def mark_asked(store, item_id: str) -> None:
    items = _items(store)
    for item in items:
        if item["id"] == item_id:
            item["asked"] = True
    await _save(store, items)


async def for_context(store, now: Optional[datetime] = None) -> str:
    """One line for the model, for a turn or two: something to ask about when it fits."""
    item = due(store, now)
    if item is None:
        return ""
    items = _items(store)
    for kept in items:
        if kept["id"] == item["id"]:
            kept["offered"] = int(kept.get("offered") or 0) + 1
            if kept["offered"] >= CONTEXT_TURNS:
                kept["asked"] = True
    await _save(store, items)
    return (f"- Follow up (ask once, briefly, when it fits -- not if they're busy with something else): "
            f"“{question(item)}” They mentioned it: “{item.get('said', '')}”")


async def greeting_line(store, now: Optional[datetime] = None) -> str:
    """For a greeting: the question, asked -- so it isn't asked again."""
    item = due(store, now)
    if item is None:
        return ""
    await mark_asked(store, item["id"])
    return question(item)


def listing(store) -> List[Dict[str, Any]]:
    """What JARVIS will ask about, soonest first (asked ones left out)."""
    return sorted((i for i in _items(store) if not i.get("asked")), key=lambda i: i.get("ask_from", ""))


async def forget(store, words: str) -> List[Dict[str, Any]]:
    """Forget the ones that match ("the quiz"); "all"/"everything" forgets them all. Returns what went."""
    items = _items(store)
    wanted = {w for w in re.findall(r"[a-z']+", (words or "").lower()) if w not in ("the", "my", "a", "an", "about")}
    if wanted & {"all", "everything", "them"}:
        gone, kept = items, []
    else:
        gone = [i for i in items if wanted & set(re.findall(r"[a-z']+", i["what"]))]
        kept = [i for i in items if i not in gone]
    if gone:
        await _save(store, kept)
    return gone


async def switch(store, on: bool) -> None:
    await _save(store, _items(store), on=on)
