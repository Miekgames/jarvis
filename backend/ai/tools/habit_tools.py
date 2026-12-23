"""Habit streaks (3.0, the owner's list 49): "add a habit: read 20 minutes", "I meditated today", "mark reading done",
"what are my streaks?", "how's my reading streak?", "remind me about my reading habit at 8pm", "stop tracking the
reading habit". The habits are services/focus.py's; reminders are services/habit_nudges.py's.

Said with the word "habit" (or "streaks") it's understood at once. Said without it ("mark reading done", "I read
today"), it's a habit only when it names one the owner tracks -- "mark buy milk done" is left alone."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_NOT_A_HABIT = re.compile(r"^(?:app|page|tracker|tracking\s+app|website|site|list|chart)$", re.I)
_ADD = re.compile(r"(?:add|create|start|new|track)\s+(?:a\s+|me\s+a\s+)?(?:new\s+)?(?P<cadence>weekly\s+|daily\s+)?habit"
                  r"(?:\s+(?:called|named|to|of|for))?\s*[:\-]?\s+(?P<name>.+)", re.I)
_LIST = re.compile(r"(?:(?:what\s+are|show(?:\s+me)?|list|tell\s+me|how\s+are)\s+)?my\s+(?:habit\s+)?streaks(?:\s+going)?"
                   r"|habit\s+streaks|what\s+habits\s+am\s+i\s+tracking|(?:show|list)\s+(?:me\s+)?my\s+tracked\s+habits",
                   re.I)
_STOP = re.compile(r"(?:stop|quit)\s+tracking\s+(?:my\s+|the\s+)?(?P<name>.+?)\s+habit"
                   r"|(?:delete|remove|drop|archive)\s+(?:my\s+|the\s+)?(?P<name2>.+?)\s+habit", re.I)
_REMIND = re.compile(r"remind\s+me\s+(?:about\s+|of\s+)?(?:my\s+|the\s+)?(?P<name>.+?)\s+habit\s+(?:at|by|around)\s+(?P<at>.+)",
                     re.I)
_UNREMIND = re.compile(r"(?:turn\s+off|stop|cancel|remove)\s+(?:the\s+)?(?:my\s+)?(?P<name>.+?)\s+habit\s+reminders?", re.I)
_DONE_HABIT = re.compile(r"(?:mark|check\s+off|tick\s+off)\s+(?:my\s+|the\s+)?(?P<name>.+?)\s+habit"
                         r"(?:\s+(?:as\s+)?(?:done|complete|completed|finished))?(?:\s+(?:today|for\s+today))?", re.I)
# Without "habit": only for a habit the owner tracks.
_DONE = re.compile(r"(?:mark|check\s+off|tick\s+off)\s+(?:my\s+|the\s+)?(?P<a>.+?)(?:\s+(?:as\s+)?(?:done|complete|completed|"
                   r"finished))?(?:\s+(?:today|for\s+today))?"
                   r"|i\s+(?:did|finished|completed|did\s+all)\s+(?:my\s+|the\s+)?(?P<b>.+?)(?:\s+(?:today|already))?"
                   r"|(?:done|finished)\s+(?:with\s+)?(?:my\s+|the\s+)?(?P<c>.+?)(?:\s+(?:today|for\s+today))?"
                   r"|i\s+(?P<d>(?!did\b|finished\b|completed\b)\w+(?:\s+\w+){0,3}?)\s+today", re.I)
_ONE = re.compile(r"how(?:'s|\s+is)\s+my\s+(?P<a>.+?)\s+streak(?:\s+going)?|what(?:'s|\s+is)\s+my\s+(?P<b>.+?)\s+streak(?:\s+at)?",
                  re.I)
_IF_NOT = re.compile(r"remind\s+me\s+(?:at|by|around)\s+(?P<at>.+?)\s+if\s+i\s+haven'?t\s+(?:done\s+)?(?:my\s+|the\s+)?(?P<name>.+)",
                     re.I)


def _clean(message: str) -> str:
    said = " ".join((message or "").strip().replace("’", "'").split()).rstrip("?!.")
    return re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)


def _stems(text: str) -> List[str]:
    return [w[:4] for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) >= 3 and w not in ("the", "and", "for", "my")]


def pick_habit(habits: List[Dict[str, Any]], said: str) -> Optional[Dict[str, Any]]:
    """The tracked habit meant: "reading" is "read 20 minutes", "meditated" is "meditate"."""
    said = re.sub(r"^(?:my|the)\s+|\s+habit$", "", (said or "").strip().lower())
    if not said:
        return None
    for habit in habits:
        if habit["name"].lower() == said:
            return habit
    inside = [h for h in habits if said in h["name"].lower()]
    if len(inside) == 1:
        return inside[0]
    wanted = set(_stems(said))
    if not wanted:
        return None
    close = [h for h in habits if wanted & set(_stems(h["name"]))]
    return close[0] if len(close) == 1 else None


def habit_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """What's clear from the words alone."""
    said = _clean(message)
    found = _ADD.fullmatch(said)
    if found and not _NOT_A_HABIT.match(found.group("name").strip()):
        cadence = (found.group("cadence") or "daily").strip().lower()
        return "habits", {"action": "add", "name": found.group("name").strip(), "cadence": cadence}
    if _LIST.fullmatch(said):
        return "habits", {"action": "streaks"}
    found = _STOP.fullmatch(said)
    if found:
        return "habits", {"action": "stop", "name": (found.group("name") or found.group("name2")).strip()}
    found = _UNREMIND.fullmatch(said)
    if found:
        return "habits", {"action": "remind", "name": found.group("name").strip(), "at": "off"}
    found = _REMIND.fullmatch(said)
    if found:
        return "habits", {"action": "remind", "name": found.group("name").strip(), "at": found.group("at").strip()}
    found = _DONE_HABIT.fullmatch(said)
    if found:
        return "habits", {"action": "done", "name": found.group("name").strip()}
    return None


def might_be_habit(message: str) -> bool:
    said = _clean(message)
    return bool(_DONE.fullmatch(said) or _ONE.fullmatch(said) or _IF_NOT.fullmatch(said))


def habit_did(message: str, habits: List[Dict[str, Any]]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"mark reading done", "I meditated today", "how's my reading streak": only for a tracked habit."""
    said = _clean(message)
    found = _IF_NOT.fullmatch(said)
    if found:
        habit = pick_habit(habits, found.group("name"))
        return ("habits", {"action": "remind", "name": habit["name"], "at": found.group("at").strip()}) if habit else None
    found = _ONE.fullmatch(said)
    if found:
        habit = pick_habit(habits, found.group("a") or found.group("b"))
        return ("habits", {"action": "streaks", "name": habit["name"]}) if habit else None
    found = _DONE.fullmatch(said)
    if found and found.group("d"):
        # "I meditated today", "I worked out today", "I read today" -- a past tense of the habit's own first word;
        # "I work today" isn't "work out".
        words = found.group("d").lower().split()
        bases = _bases(words[0])
        for habit in habits:
            first = (re.findall(r"[a-z]+", habit["name"].lower()) or [""])[0]
            if first in bases:
                return "habits", {"action": "done", "name": habit["name"]}
        return None
    if found:
        habit = pick_habit(habits, next(g for g in found.groups() if g))
        return ("habits", {"action": "done", "name": habit["name"]}) if habit else None
    return None


_IRREGULAR = {"read": "read", "ran": "run", "swam": "swim", "wrote": "write", "drew": "draw", "went": "go", "ate": "eat",
              "drank": "drink", "slept": "sleep", "rode": "ride", "sang": "sing", "spoke": "speak", "took": "take"}


def _bases(word: str) -> set:
    """What a past tense can come from: "meditated" -> meditate, "jogged" -> jog, "studied" -> study."""
    if word in _IRREGULAR:
        return {_IRREGULAR[word]}
    if word.endswith("ied"):
        return {word[:-3] + "y"}
    if word.endswith("ed") and len(word) > 4:
        found = {word[:-2], word[:-1]}
        if len(word) > 5 and word[-3] == word[-4]:
            found.add(word[:-3])                      # jogged -> jog
        return found
    return set()


def _streak_words(habit: Dict[str, Any]) -> str:
    days, best = int(habit.get("streak_days") or 0), int(habit.get("best_streak") or 0)
    run = f"{days} day{'s' if days != 1 else ''}" if days else "no streak yet"
    return run + (f" (best {best})" if best > days else "")


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "habits",
        "The owner's habits and their streaks (days in a row): action add (a new habit, daily or weekly), done "
        "(today's done: 'mark reading done', 'I meditated today'), undo (not done today after all), streaks (all, or "
        "one by `name`), stop (stop tracking it), remind (`at` a time like '8pm' to be reminded if it isn't done, "
        "'off' for none).",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["add", "done", "undo", "streaks", "stop", "remind"]},
            "name": {"type": "string"},
            "cadence": {"type": "string", "enum": ["daily", "weekly"]},
            "at": {"type": "string"},
        }, "required": ["action"]},
        category="habit habits streak streaks daily routine track done",
    )
    async def habits(ctx, action: str, name: str = "", cadence: str = "daily", at: str = ""):
        from ...services.habit_nudges import clock_time, said_time

        focus = ctx.get("focus")
        if focus is None:
            return fail("Habits aren't available.")
        name = (name or "").strip().strip("\"“”")
        if action == "add":
            try:
                habit = await focus.add_habit(name, cadence if cadence in ("daily", "weekly") else "daily")
            except ValueError as exc:
                return fail(str(exc))
            every = "every week" if habit["cadence"] == "weekly" else "every day"
            return ok({"habit": habit}, f"Tracking “{habit['name']}” {every}. Say “mark {habit['name']} done” when "
                                        "you've done it, or tick it in the Habits list in the Assist panel.")
        tracked = await focus.habits()
        if action == "streaks" and not name:
            if not tracked:
                return ok({"habits": []}, "You're not tracking any habits. Say “add a habit:” and its name.")
            lines = [f"- {h['name']}: {_streak_words(h)}" + (" · done today" if h.get("done_today") else "")
                     for h in tracked]
            return ok({"habits": tracked}, "Your habits:\n" + "\n".join(lines))
        habit = pick_habit(tracked, name)
        if habit is None:
            return fail(f"You're not tracking a habit called “{name}”." if name else "Which habit?")
        if action == "streaks":
            today = "Done today." if habit.get("done_today") else "Not done yet today."
            return ok({"habit": habit}, f"Your “{habit['name']}” streak: {_streak_words(habit)}. {today}")
        if action in ("done", "undo"):
            result = await focus.check_in(habit["id"], 1 if action == "done" else 0)
            if action == "undo":
                return ok(result, f"Okay: “{habit['name']}” isn't done today after all.")
            days = int(result.get("streak_days") or 0)
            run = "Day one of a new streak." if days <= 1 else f"That's {days} days in a row."
            return ok(result, f"Done: “{habit['name']}”. {run}")
        if action == "stop":
            await focus.archive_habit(habit["id"])
            nudges = ctx.get("habit_nudges")
            if nudges is not None:
                await nudges.set(habit["id"], None)
            return ok({"stopped": habit["id"]}, f"I've stopped tracking “{habit['name']}”. Its days are kept.")
        if action == "remind":
            nudges = ctx.get("habit_nudges")
            if nudges is None:
                return fail("Habit reminders aren't available.")
            if (at or "").strip().lower() in ("off", "none", "never", ""):
                await nudges.set(habit["id"], None)
                return ok({"habit": habit["id"]}, f"No more reminders for “{habit['name']}”.")
            when = clock_time(re.sub(r"\s+(?:tonight|today|every\s+day|each\s+day)$", "", at.strip(), flags=re.I))
            if when is None:
                return fail(f"I didn't catch the time in “{at}”. Say it like “8pm” or “20:30”.")
            await nudges.set(habit["id"], when)
            return ok({"habit": habit["id"], "at": when},
                      f"I'll remind you at {said_time(when)} if “{habit['name']}” isn't done yet that day.")
        return fail("I can add a habit, mark it done, show streaks, remind you, or stop tracking one.")
