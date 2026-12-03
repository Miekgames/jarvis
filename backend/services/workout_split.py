"""Splitting one workout list into days -- leg day, arm day, chest, back -- with a few new exercises.

"Split my workout into leg day, arm day, chest and back, and add some more
workouts to each": every exercise on the list goes to the day its muscle group
belongs to, each day gets a few exercises it didn't have, and workout mode
follows the split ("it's leg day", or the next day in turn).

Sorting is by the exercise's own name, deterministic and explainable -- "Leg
Curl" is legs, not biceps; "Rear Deltoid" is back; "Triceps Press" is triceps.
An exercise whose group has no day of its own (shoulders, abs on a
legs/arms/chest/back split) goes to the closest day, and the reply says where.
New exercises come from a fixed list of standard ones, never a duplicate of
something already on any of the days.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

# Most specific first: "upright row" is shoulders though "row" is back,
# "rear delt" is back though "delt" is shoulders, "leg curl" is legs.
_GROUP_PATTERNS: List[Tuple[str, "re.Pattern"]] = [(group, re.compile(pattern, re.I)) for group, pattern in (
    ("shoulders", r"\bupright\s+rows?\b"),
    ("back", r"\brear\s+delt\w*\b|\breverse\s+fl(?:y|ies|yes)\b"),
    ("core", r"\b(?:abs?|abdominals?|crunch\w*|planks?|sit[- ]?ups?|core|obliques?|leg\s+raises?|knee\s+raises?|"
             r"russian\s+twists?|ab\s+wheel)\b"),
    ("legs", r"\b(?:legs?|squats?|lunges?|calf|calves|hamstrings?|quads?|glutes?|hip\s+thrusts?|step[- ]?ups?|"
             r"adductors?|abductors?|romanian|split\s+squats?|hack)\b"),
    ("triceps", r"\b(?:triceps?|pushdowns?|push[- ]downs?|skull\s*crushers?|kickbacks?|overhead\s+(?:triceps?\s+)?"
                r"extensions?|close[- ]grip)\b"),
    ("back", r"\b(?:pull[- ]?downs?|pulldowns?|pull[- ]?ups?|chin[- ]?ups?|rows?|lats?|deadlifts?|back|face\s+pulls?|"
             r"shrugs?)\b"),
    ("shoulders", r"\b(?:shoulders?|overhead\s+press|military|lateral\s+raises?|front\s+raises?|arnold|delts?|"
                  r"deltoids?)\b"),
    ("chest", r"\b(?:chest|bench|pecs?|fly|flyes?|flies|push[- ]?ups?|dips?|cable\s+cross\w*)\b"),
    ("biceps", r"\b(?:biceps?|curls?|preacher|hammer)\b"),
)]

# What each kind of day covers.
DAY_GROUPS: Dict[str, Tuple[str, ...]] = {
    "leg": ("legs",), "legs": ("legs",), "lower": ("legs", "core"), "lower body": ("legs", "core"),
    "glute": ("legs",), "glutes": ("legs",),
    "arm": ("biceps", "triceps"), "arms": ("biceps", "triceps"),
    "bicep": ("biceps",), "biceps": ("biceps",), "tricep": ("triceps",), "triceps": ("triceps",),
    "chest": ("chest",), "back": ("back",), "shoulder": ("shoulders",), "shoulders": ("shoulders",),
    "core": ("core",), "abs": ("core",), "ab": ("core",),
    "push": ("chest", "shoulders", "triceps"), "pull": ("back", "biceps"),
    "upper": ("chest", "back", "shoulders", "biceps", "triceps"),
    "upper body": ("chest", "back", "shoulders", "biceps", "triceps"),
    "full body": ("legs", "chest", "back", "shoulders", "biceps", "triceps", "core"),
}

# Where a group goes when no day is its own, closest first.
_FALLBACK: Dict[str, Tuple[str, ...]] = {
    "shoulders": ("triceps", "chest", "back"), "core": ("legs", "back", "chest"),
    "biceps": ("back", "triceps"), "triceps": ("chest", "biceps"), "chest": ("triceps", "shoulders"),
    "back": ("biceps", "shoulders"), "legs": ("core", "back"),
}
# "legs" -> "Leg Day", "arms" -> "Arm Day".
_TITLE_WORD = {"legs": "leg", "arms": "arm", "shoulders": "shoulder", "glutes": "glute", "biceps": "bicep",
               "triceps": "tricep"}

# Standard exercises a day can gain, by group: the common gym ones.
LIBRARY: Dict[str, Tuple[str, ...]] = {
    "legs": ("Squats", "Walking Lunges", "Leg Extensions", "Romanian Deadlifts", "Hip Thrusts", "Goblet Squats",
             "Bulgarian Split Squats"),
    "chest": ("Incline Dumbbell Press", "Cable Crossovers", "Push-ups", "Dips", "Decline Bench Press"),
    "back": ("Seated Cable Rows", "Bent-over Rows", "Single-arm Dumbbell Rows", "Face Pulls", "T-Bar Rows",
             "Lat Pulldowns"),
    "shoulders": ("Lateral Raises", "Arnold Press", "Front Raises", "Upright Rows"),
    "biceps": ("Hammer Curls", "Dumbbell Bicep Curls", "Cable Curls", "Concentration Curls"),
    "triceps": ("Triceps Pushdowns", "Skull Crushers", "Overhead Triceps Extensions", "Close-grip Bench Press"),
    "core": ("Planks", "Hanging Leg Raises", "Russian Twists", "Cable Crunches"),
}

GROUP_NAMES = {"legs": "legs", "chest": "chest", "back": "back", "shoulders": "shoulders", "biceps": "biceps",
               "triceps": "triceps", "core": "abs"}


def group_of(exercise: str) -> Optional[str]:
    """The muscle group an exercise works, from its name; None if it can't be told."""
    for group, pattern in _GROUP_PATTERNS:
        if pattern.search(exercise or ""):
            return group
    return None


def _norm(name: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower().replace("-", "")).split()
    return "".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words)


def same_exercise(a: str, b: str) -> bool:
    """'Pull-down' and 'Lat Pulldowns', 'Deadlifts' and 'Romanian Deadlifts': close enough to be one."""
    x, y = _norm(a), _norm(b)
    return bool(x and y) and (x == y or x in y or y in x)


# -- the days the owner named ----------------------------------------------------------------
_INTO = re.compile(r"\b(?:into|in\s+to|as|up\s+into)\b\s+(?P<days>.+)$", re.I)
_ADD_TAIL = re.compile(r"[,.;]?\s*(?:and\s+(?:then\s+)?|then\s+|also\s+|plus\s+|with\s+)?(?:add|put\s+in|throw\s+in|include|"
                       r"give\s+(?:me|each|them)|more|new|extra|some\s+(?:more|new|extra))\b.*$", re.I)


def days_named(said: str) -> List[str]:
    """'leg day, arm day, chest and back' -> ['Leg Day', 'Arm Day', 'Chest Day', 'Back Day']."""
    found = _INTO.search(said or "")
    text = found.group("days") if found else (said or "")
    text = _ADD_TAIL.sub("", text)
    titles: List[str] = []
    for piece in re.split(r",|\band\b|&|/|\+|\bthen\b", text, flags=re.I):
        words = re.sub(r"\b(?:a|an|the|my|one|for|days?|workouts?|splits?|sessions?)\b", " ", piece.lower())
        key = " ".join(re.sub(r"[^a-z ]", " ", words).split())
        if key in DAY_GROUPS:
            title = " ".join(w.capitalize() for w in _TITLE_WORD.get(key, key).split()) + " Day"
            if title not in titles:
                titles.append(title)
    return titles


def wants_more(said: str) -> int:
    """How many new exercises a day: 'add 3 more' -> 3, 'add some more' -> 2, nothing said -> 0."""
    text = said or ""
    number = re.search(r"\b(?:add|with|plus|another)\s+(\d|one|two|three|four)\b", text, re.I)
    if number:
        value = number.group(1).lower()
        return min(5, int(value) if value.isdigit() else {"one": 1, "two": 2, "three": 3, "four": 4}[value])
    if re.search(r"\b(?:add|more|new|extra|other)\b.*\b(?:workouts?|exercises?|ones?|moves?|lifts?)\b"
                 r"|\b(?:add|throw\s+in|include)\s+(?:some|a\s+few|a\s+couple)\b", text, re.I):
        return 2
    return 0


def day_key(title: str) -> str:
    """'Leg Day' -> 'leg', 'Upper Body Day' -> 'upper body'."""
    words = title.lower().split()
    return " ".join(words[:-1] if words and words[-1] == "day" else words)


def plan_split(exercises: Sequence[str], day_titles: Sequence[str], add: int = 0) -> Dict[str, object]:
    """Which exercises go on which day, what's added, and what had to be placed by judgement."""
    days = {title: list(DAY_GROUPS.get(day_key(title), ())) for title in day_titles}
    plan: Dict[str, List[str]] = {title: [] for title in day_titles}
    notes: List[str] = []

    def home_for(group: Optional[str]) -> Optional[str]:
        if group is None:
            return None
        for title, groups in days.items():
            if group in groups:
                return title
        for nearest in _FALLBACK.get(group, ()):
            for title, groups in days.items():
                if nearest in groups:
                    return title
        return None

    for exercise in exercises:
        group = group_of(exercise)
        title = home_for(group)
        if title is None:
            title = day_titles[0]
            notes.append(f"{exercise} → {title} (I couldn't tell what it works; move it if that's wrong)")
        elif group not in days[title]:
            notes.append(f"{exercise} → {title} (no {GROUP_NAMES.get(group, group)} day of its own)")
        plan[title].append(exercise)

    added: Dict[str, List[str]] = {title: [] for title in day_titles}
    if add > 0:
        everything = [e for items in plan.values() for e in items]
        for title in day_titles:
            groups = days[title] or []
            picks = [[c for c in LIBRARY.get(g, ()) if not any(same_exercise(c, e) for e in everything)] for g in groups]
            turn = 0
            while len(added[title]) < add and any(picks):
                choice = picks[turn % len(picks)]
                if choice:
                    pick = choice.pop(0)
                    if not any(same_exercise(pick, e) for e in everything):
                        added[title].append(pick)
                        everything.append(pick)
                turn += 1
    return {"days": plan, "added": added, "notes": notes}
