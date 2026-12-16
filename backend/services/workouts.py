"""Workouts by voice: a session, the sets logged in it, and what was done last time.

"Jarvis, it's time to work out" starts a session. "Did 10 at 50" logs a set of
the exercise in hand ("chest press 3 sets of 10 at 50" names it). A logged
exercise on the Workout checklist is ticked off there. "Last time you did 50"
comes from what was logged, never a guess.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ..core.util import new_id, now_iso

# A session nobody ended is over after this long.
SESSION_HOURS = 4

_UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
          "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}


def digits(text: str) -> str:
    """Spoken numbers as digits: "ten at fifty five" -> "10 at 55", "one hundred and five" -> "105".

    Speech-to-text usually writes digits already; this is for when it doesn't."""
    tokens = re.findall(r"[a-z]+|\d+(?:\.\d+)?|[^a-z\d\s]+|\s+", (text or "").lower())
    out: List[str] = []
    value: Optional[int] = None
    last = ""

    def flush() -> None:
        nonlocal value
        if value is not None:
            out.append(f" {value} ")
            value = None

    for token in tokens:
        if token.isspace():
            if value is None:
                out.append(token)
            continue
        if token in _UNITS:
            number = _UNITS[token]
            if value is not None and (value % 100 == 0 or (last == "tens" and number < 10)):
                value += number
            else:
                flush()
                value = number
            last = "unit"
        elif token in _TENS:
            if value is not None and value % 100 == 0:
                value += _TENS[token]
            else:
                flush()
                value = _TENS[token]
            last = "tens"
        elif token == "hundred" and value is not None and value < 10:
            value *= 100
            last = "hundred"
        elif token == "and" and value is not None and value >= 100 and value % 100 == 0:
            continue
        else:
            flush()
            out.append(token)
            last = ""
    flush()
    return re.sub(r"\s+", " ", "".join(out)).strip()


_UNIT = r"(?P<unit>pounds?|lbs?|kilos?|kgs?|kilograms?)"
_SET_FORMS = [
    # "chest press 3 sets of 10 at 50"   "3 sets of 10 at 50 on chest press"
    ("sets", re.compile(rf"(?:(?P<ex>[a-z][a-z \-']*?)\s*[:,\-]?\s+)?(?P<sets>\d+)\s+sets?\s+of\s+(?P<reps>\d+)"
                        rf"(?:\s+reps?)?(?:\s+(?:at|with|of|using)\s+(?P<weight>\d+(?:\.\d+)?)\s*{_UNIT}?)?"
                        rf"(?:\s+(?:on|for)\s+(?:the\s+)?(?P<ex2>[a-z][a-z \-']*))?", re.I)),
    # "10 at 50"   "chest press 10 at 50 pounds"   "10 reps at 50 on leg curl"
    ("weight", re.compile(rf"(?:(?P<ex>[a-z][a-z \-']*?)\s*[:,\-]?\s+)?(?P<reps>\d+)(?:\s+reps?)?\s+"
                          rf"(?:at|with|of|using)\s+(?P<weight>\d+(?:\.\d+)?)\s*{_UNIT}?"
                          rf"(?:\s+(?:on|for)\s+(?:the\s+)?(?P<ex2>[a-z][a-z \-']*))?", re.I)),
    # "12 pull ups"   "15 reps" -- only counted as a set during a workout (see `plain`).
    ("reps", re.compile(r"(?P<reps>\d+)\s+(?:reps?(?:\s+(?:on|of)\s+(?:the\s+)?(?P<ex2>[a-z][a-z \-']*))?"
                        r"|(?P<ex>[a-z][a-z \-']*))", re.I)),
]


def set_said(text: str) -> Optional[Dict[str, Any]]:
    """A set described out loud, or None: {"exercise", "reps", "weight", "unit", "sets"}."""
    said = " ".join(digits(" ".join((text or "").strip().rstrip(".!").split())).split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:ok(?:ay)?|so|alright)[,\s]+", "", said, flags=re.I)
    did = bool(re.match(r"(?:i\s+)?(?:just\s+)?(?:did|done|finished)\s+", said, re.I))
    said = re.sub(r"^(?:i\s+)?(?:just\s+)?(?:did|done|finished)\s+", "", said, flags=re.I)
    for form, pattern in _SET_FORMS:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = m.groupdict()
        exercise = (g.get("ex2") or g.get("ex") or "").strip(" -,:'")
        exercise = re.sub(r"^(?:the|on|for)\s+", "", exercise, flags=re.I).strip()
        if exercise.lower() in ("i", "just", "reps", "rep", "a set", "set", "sets", "it", "that"):
            exercise = ""
        unit = (g.get("unit") or "").lower()
        unit = "kg" if unit.startswith("k") else ("lb" if unit else "")
        return {"exercise": exercise, "reps": int(g["reps"]) if g.get("reps") else None,
                "weight": float(g["weight"]) if g.get("weight") else None, "unit": unit,
                "sets": int(g["sets"]) if g.get("sets") else 1, "form": form,
                # Clearly a lift, even outside a workout: not "table for 4 at 7".
                "clear": did or form == "sets" or bool(unit)}
    return None


def _key(name: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower()).split()
    return "".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words)


# The words that finish an exercise's name: "bench" is short for "Bench Press", "lat" for "Lat Pulldown".
# Only these, so "how's my morning going" isn't "Morning Run" and "my day" isn't "Leg Day Stretches".
_MOVES = {"press", "row", "curl", "raise", "extension", "fly", "flye", "pulldown", "pushdown", "pullover",
          "squat", "deadlift", "lunge", "dip", "up", "down", "machine", "kickback", "shrug", "thrust", "crunch",
          "bridge", "pull", "push", "walk", "hold"}


def _words(name: str) -> List[str]:
    words = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower()).split()
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words]


def short_for(said: str, name: str) -> bool:
    """ "bench" names "Bench Press"; "incline bench" names "Incline Bench Press"; "press" alone names nothing."""
    short, full = _words(said), _words(name)
    if not short or len(short) >= len(full) or full[:len(short)] != short:
        return False
    rest = full[len(short):]
    return all(word in _MOVES for word in rest) and not all(word in _MOVES for word in short)


def describe_set(row: Dict[str, Any]) -> str:
    """"3 sets of 10 at 50 lb", "10 at 50 lb", "12 reps"."""
    weight = row.get("weight")
    amount = (f"{int(weight) if float(weight).is_integer() else weight} {row.get('unit') or 'lb'}"
              if weight is not None else "")
    reps = row.get("reps")
    core = f"{reps} at {amount}" if reps and amount else (f"{reps} reps" if reps else amount)
    sets = int(row.get("sets") or 1)
    return f"{sets} sets of {core}" if sets > 1 else core


class Workouts:
    def __init__(self, db, checklists=None):
        self.db = db
        self.checklists = checklists
        self._exercise: Dict[str, str] = {}        # session -> the exercise in hand
        self._skipped: Dict[str, set] = {}          # session -> exercises skipped today

    # -- sessions ---------------------------------------------------------------------
    async def current(self) -> Optional[Dict[str, Any]]:
        since = (datetime.now(timezone.utc) - timedelta(hours=SESSION_HOURS)).isoformat()
        return await self.db.fetch_one(
            "SELECT * FROM workout_sessions WHERE ended_at = '' AND started_at >= ? ORDER BY started_at DESC LIMIT 1",
            (since,))

    async def start(self, checklist: str = "Workout") -> Dict[str, Any]:
        running = await self.current()
        if running is not None:
            return running
        session_id = new_id("wkt")
        await self.db.execute("INSERT INTO workout_sessions (id, started_at, checklist) VALUES (?,?,?)",
                              (session_id, now_iso(), checklist))
        return await self.db.fetch_one("SELECT * FROM workout_sessions WHERE id = ?", (session_id,))

    async def switch(self, session_id: str, checklist: str) -> None:
        """Work through another list in this session ("actually, it's chest day")."""
        await self.db.execute("UPDATE workout_sessions SET checklist = ? WHERE id = ?", (checklist, session_id))
        self._exercise.pop(session_id, None)

    async def end(self) -> Optional[Dict[str, Any]]:
        running = await self.current()
        if running is None:
            return None
        await self.db.execute("UPDATE workout_sessions SET ended_at = ? WHERE id = ?", (now_iso(), running["id"]))
        return await self.summary(running["id"])

    async def summary(self, session_id: str) -> Dict[str, Any]:
        session = await self.db.fetch_one("SELECT * FROM workout_sessions WHERE id = ?", (session_id,))
        sets = await self.db.fetch_all(
            "SELECT * FROM workout_sets WHERE session_id = ? ORDER BY created_at", (session_id,))
        minutes = 0
        if session:
            end = session.get("ended_at") or now_iso()
            minutes = int((datetime.fromisoformat(end) - datetime.fromisoformat(session["started_at"])).total_seconds() // 60)
        return {"session": session, "sets": [dict(s) for s in sets], "minutes": minutes}

    async def last_session(self) -> Optional[Dict[str, Any]]:
        row = await self.db.fetch_one(
            "SELECT s.* FROM workout_sessions s WHERE EXISTS (SELECT 1 FROM workout_sets w WHERE w.session_id = s.id)"
            " ORDER BY s.started_at DESC LIMIT 1")
        return await self.summary(row["id"]) if row else None

    # -- exercises -------------------------------------------------------------------
    async def _checklist(self, name: str = "Workout") -> Optional[Dict[str, Any]]:
        if self.checklists is None:
            return None
        found = await self.checklists.find(name)
        return await self.checklists.get(found["id"]) if found else None

    async def canonical(self, exercise: str, checklist: str = "Workout") -> str:
        """The exercise as named on the Workout checklist ("pullups" -> "Pull Ups")."""
        listed = await self._checklist(checklist)
        if listed is not None and exercise:
            item = self.checklists.find_item(listed, exercise)
            if item is not None:
                return item["text"]
        full = await self.full_name(exercise) if exercise else None
        if full:
            return full                       # "bench" -> "Bench Press", logged or on a workout day's list
        return " ".join(w.capitalize() if w.islower() else w for w in exercise.split())

    async def _names(self) -> List[str]:
        """Every exercise JARVIS knows: on the Workout list or a day's list, or logged before."""
        names: List[str] = []
        if self.checklists is not None:
            for listed in await self.checklists.all():
                title = (listed.get("title") or "").lower()
                if "workout" in title or title.endswith(" day"):
                    full = await self.checklists.get(listed["id"])
                    names += [item.get("text") or "" for item in (full or {}).get("items") or []]
        rows = await self.db.fetch_all("SELECT DISTINCT exercise FROM workout_sets")
        names += [row["exercise"] or "" for row in rows]
        return [name for name in names if name.strip()]

    async def full_name(self, exercise: str) -> Optional[str]:
        """The exercise's full name: the same name, or the one name it's short for ("bench" -> "Bench Press").
        None when it's none of them, or short for more than one ("leg" -> Leg Press or Leg Curl: ask)."""
        wanted = _key(exercise)
        if not wanted:
            return None
        names = await self._names()
        same = next((name for name in names if _key(name) == wanted), None)
        if same:
            return same
        short = {}
        for name in names:
            if short_for(exercise, name):
                short.setdefault(_key(name), name)
        return next(iter(short.values())) if len(short) == 1 else None

    async def next_exercise(self, checklist: str = "Workout") -> Optional[str]:
        listed = await self._checklist(checklist)
        if listed is None:
            return None
        left = [i["text"] for i in listed["items"] if not i["done"]]
        return left[0] if left else None

    async def last_time(self, exercise: str, before_session: str = "") -> Optional[Dict[str, Any]]:
        """The heaviest set of this exercise in the latest earlier session that had it."""
        exercise = await self.full_name(exercise) or exercise
        rows = await self.db.fetch_all(
            "SELECT * FROM workout_sets WHERE session_id != ? ORDER BY created_at DESC LIMIT 400", (before_session,))
        wanted = _key(exercise)
        same = [r for r in rows if _key(r["exercise"]) == wanted]
        if not same:
            return None
        latest = same[0]["session_id"]
        of_it = [r for r in same if r["session_id"] == latest]
        return dict(max(of_it, key=lambda r: ((r["weight"] or 0), (r["reps"] or 0))))

    # -- logging ---------------------------------------------------------------------
    async def log(self, exercise: str, reps: Optional[int], weight: Optional[float], unit: str = "",
                  sets: int = 1) -> Dict[str, Any]:
        session = await self.start()
        named = exercise or self._exercise.get(session["id"], "")
        if not named:
            raise ValueError("Which exercise was that? Say it with the name, like “chest press 10 at 50”.")
        named = await self.canonical(named, session.get("checklist") or "Workout")
        if not unit and weight is not None:
            before = await self.last_time(named, "")
            unit = (before or {}).get("unit") or "lb"
        previous = await self.last_time(named, session["id"])
        row = {"id": new_id("set"), "session_id": session["id"], "exercise": named, "reps": reps,
               "weight": weight, "unit": unit, "sets": max(1, int(sets or 1)), "created_at": now_iso()}
        await self.db.execute(
            "INSERT INTO workout_sets (id, session_id, exercise, reps, weight, unit, sets, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            tuple(row[k] for k in ("id", "session_id", "exercise", "reps", "weight", "unit", "sets", "created_at")))
        self._exercise[session["id"]] = named
        ticked = await self._tick(named, session.get("checklist") or "Workout")
        return {"set": row, "previous": previous, "ticked": ticked, "session": session}

    async def _tick(self, exercise: str, checklist: str) -> bool:
        listed = await self._checklist(checklist)
        if listed is None:
            return False
        item = self.checklists.find_item(listed, exercise)
        if item is None or item["done"]:
            return False
        await self.checklists.set_done(listed["id"], item["id"], True)
        return True

    def choose(self, session_id: str, exercise: str) -> None:
        """The exercise in hand, for "did 10 at 50" without a name."""
        self._exercise[session_id] = exercise

    def in_hand(self, session_id: str) -> str:
        return self._exercise.get(session_id, "")

    # -- skipping ----------------------------------------------------------------------
    def skip(self, session_id: str, exercise: str) -> None:
        self._skipped.setdefault(session_id, set()).add(_key(exercise))

    def skipped(self, session_id: str) -> set:
        return self._skipped.get(session_id, set())

    async def next_for(self, session: Dict[str, Any]) -> Optional[str]:
        """The next exercise on the list: not done, not skipped, not the one in hand."""
        listed = await self._checklist(session.get("checklist") or "Workout")
        if listed is None:
            return None
        in_hand, skipped = self.in_hand(session["id"]), self.skipped(session["id"])
        left = [i["text"] for i in listed["items"]
                if not i["done"] and i["text"] != in_hand and _key(i["text"]) not in skipped]
        return left[0] if left else None

    # -- how it's going ------------------------------------------------------------------
    async def known(self, exercise: str) -> bool:
        """On the Workout list or one of its days, or logged before -- so "how's my savings
        goal going" isn't one. The whole name has to match: "how's my day looking" isn't "Leg day
        stretches", and "my morning" isn't "Morning run" (part of a name was enough before 2.1)."""
        # "bench" is known when it's short for one exercise: "Bench Press" (2.1, first time asked).
        return await self.full_name(exercise) is not None

    async def best_before(self, exercise: str, set_id: str) -> Optional[Dict[str, Any]]:
        """The heaviest set of this exercise ever, before this one."""
        rows = await self.db.fetch_all("SELECT * FROM workout_sets WHERE id != ?", (set_id,))
        same = [r for r in rows if _key(r["exercise"]) == _key(exercise) and r["weight"] is not None]
        return dict(max(same, key=lambda r: (r["weight"], r["reps"] or 0))) if same else None

    async def progress(self, exercise: str, sessions: int = 8) -> List[Dict[str, Any]]:
        """The best set of each of the last few sessions with this exercise, oldest first."""
        exercise = await self.full_name(exercise) or exercise
        rows = await self.db.fetch_all("SELECT * FROM workout_sets ORDER BY created_at DESC LIMIT 2000")
        best: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        for row in rows:
            if _key(row["exercise"]) != _key(exercise):
                continue
            sid = row["session_id"]
            if sid not in best:
                order.append(sid)
                best[sid] = dict(row)
            elif ((row["weight"] or 0), (row["reps"] or 0)) > ((best[sid]["weight"] or 0), (best[sid]["reps"] or 0)):
                best[sid] = dict(row)
        return [best[sid] for sid in reversed(order[:sessions])]

    async def count_since(self, days: int) -> int:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        row = await self.db.fetch_one(
            "SELECT COUNT(*) AS n FROM workout_sessions s WHERE s.started_at >= ?"
            " AND EXISTS (SELECT 1 FROM workout_sets w WHERE w.session_id = s.id)", (since,))
        return int((row or {}).get("n") or 0)


def suggestion(last: Optional[Dict[str, Any]]) -> str:
    """What to aim for today, from last time: more weight once the reps were there."""
    if not last or last.get("weight") is None:
        return ""
    weight, reps, unit = float(last["weight"]), int(last.get("reps") or 0), last.get("unit") or "lb"
    step = 2.5 if unit == "kg" else 5.0
    shown = lambda w: f"{w:g} {unit}"
    if reps >= 10:
        return f"try {shown(weight + step)} today"
    if reps and reps < 6:
        return f"stay at {shown(weight)} and aim for {reps + 2} reps"
    return f"aim for {reps + 1}+ reps at {shown(weight)}" if reps else ""
