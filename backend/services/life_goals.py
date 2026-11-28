"""Medium- and long-term goals, and how they're really going.

"My goal is to save $5,000 by December", "I want to read 24 books this year",
"long-term goal: learn Spanish by next summer", "medium-term goal: run a 5k
by March". A goal with a number is measured by it; one without gets a few
milestones (suggested once, editable) and is measured by those.

Progress is checked in by saying it -- "I saved $300 toward my savings goal",
"I'm at 9 books", "finished the first Spanish course" -- and "how are my
goals going?" compares what's done with how much of the time has passed:
ahead, on track or behind, and the pace needed from here. Goals that behind
or quiet come up in the morning brief and the weekly review.
"""
from __future__ import annotations

import calendar
import json
import logging
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso, parse_iso, truncate

logger = logging.getLogger("jarvis.life_goals")

MEDIUM_DAYS = 183               # up to about six months is medium-term; beyond, long-term
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_SEASONS = {"spring": (5, 31), "summer": (8, 31), "fall": (11, 30), "autumn": (11, 30), "winter": (2, 28)}
_UNITS = {
    "$": "$", "dollars": "$", "dollar": "$", "usd": "$", "bucks": "$", "£": "£", "pounds sterling": "£", "€": "€",
    "euros": "€", "books": "books", "book": "books", "pounds": "lbs", "lbs": "lbs", "lb": "lbs", "kg": "kg",
    "kilos": "kg", "miles": "miles", "mile": "miles", "km": "km", "kilometers": "km", "kilometres": "km",
    "hours": "hours", "hour": "hours", "pages": "pages", "workouts": "workouts", "workout": "workouts",
    "videos": "videos", "video": "videos", "songs": "songs", "subscribers": "subscribers", "followers": "followers",
    "clients": "clients", "sales": "sales", "apps": "apps", "games": "games", "days": "days", "times": "times",
    "steps": "steps", "words": "words", "lessons": "lessons", "courses": "courses", "%": "%", "percent": "%",
}
_NUMBER = r"(?:[$£€]\s?)?\d[\d,]*(?:\.\d+)?\s*(?:k|K)?"


def _number(text: str) -> Optional[float]:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", text or "")
    if not m:
        return None
    value = float(m.group(0).replace(",", ""))
    if re.search(r"\d\s*[kK]\b", text):
        value *= 1000
    return value


def measure_of(text: str) -> Tuple[Optional[float], str]:
    """(target, unit) when the goal names a number to reach: "$5,000", "24 books", "lose 10 pounds"."""
    low = (text or "").lower()
    m = re.search(r"([$£€])\s?(\d[\d,]*(?:\.\d+)?\s*k?)\b", low)
    if m:
        return _number(m.group(2)), m.group(1)
    for m in re.finditer(r"(?<![\w.])(?<!\ba\s)(\d[\d,]*(?:\.\d+)?\s*k?)\s*(%|[a-z]+(?:\s+sterling)?)", low):
        unit = _UNITS.get(m.group(2))
        before = low[max(0, m.start() - 2):m.start()]
        if unit and not before.endswith("a "):                # "run a 5k" is a race, not 5,000 of something
            return _number(m.group(1)), unit
    return None, ""


def deadline_of(text: str, today: Optional[date] = None) -> Optional[date]:
    """'by March', 'by the end of the year', 'this year', 'in 6 months', 'by next summer', 'by June 15', 'by 2027'."""
    today = today or date.today()
    low = (text or "").lower()
    m = re.search(r"\bin\s+(\d+|a|an|one|two|three|six|twelve)\s+(week|month|year)s?\b", low)
    if m:
        n = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "six": 6, "twelve": 12}.get(m.group(1))
        n = int(m.group(1)) if n is None else n
        if m.group(2) == "week":
            return today + timedelta(weeks=n)
        months = n * (12 if m.group(2) == "year" else 1)
        year, month = today.year + (today.month - 1 + months) // 12, (today.month - 1 + months) % 12 + 1
        return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
    if re.search(r"\b(?:end\s+of\s+(?:the\s+|this\s+)?year|this\s+year|by\s+new\s+year'?s?)\b", low):
        return date(today.year, 12, 31)
    if re.search(r"\b(?:end\s+of\s+)?next\s+year\b", low):
        return date(today.year + 1, 12, 31)
    m = re.search(r"\bby\s+(?:the\s+end\s+of\s+)?(20\d\d)\b", low)
    if m:
        return date(int(m.group(1)), 12, 31)
    m = re.search(r"\b(?:by|before|until|in)\s+(?:the\s+)?(?:(next)\s+)?(spring|summer|fall|autumn|winter)\b", low)
    if m:
        month, day = _SEASONS[m.group(2)]
        year = today.year + (1 if m.group(1) or date(today.year, month, day) <= today else 0)
        return date(year, month, day)
    m = re.search(r"\b(?:by|before|until|end\s+of)\s+(?:the\s+end\s+of\s+)?(?:next\s+)?([a-z]{3,9})(?:\s+(\d{1,2})(?:st|nd|rd|th)?)?(?:,?\s+(20\d\d))?\b", low)
    if m and m.group(1) in _MONTHS:
        month = _MONTHS[m.group(1)]
        year = int(m.group(3)) if m.group(3) else today.year
        day = int(m.group(2)) if m.group(2) else calendar.monthrange(year, month)[1]
        found = date(year, month, min(day, calendar.monthrange(year, month)[1]))
        if found <= today and not m.group(3):
            found = date(year + 1, month, min(day, calendar.monthrange(year + 1, month)[1]))
        return found
    return None


def goal_said(text: str) -> Optional[Dict[str, Any]]:
    """The goal in "my goal is to save $5,000 by December", or None."""
    said = " ".join((text or "").strip().rstrip(".!").split())
    m = re.fullmatch(r"(?:(?P<h1>long|medium|short)[- ]term\s+goal\s*[:\-]\s*|new\s+goal\s*[:\-]\s*|"
                     r"(?:set|add|make)\s+(?:a\s+|me\s+a\s+)?(?:new\s+)?(?:(?P<h2>long|medium)[- ]term\s+)?goal\s*(?:to|:|-)\s*|"
                     r"my\s+(?:(?P<h3>long|medium)[- ]term\s+)?goal\s+is\s+(?:to\s+)?|"
                     r"i\s+want\s+to\s+(?=.*\b(?:by|this\s+year|next\s+year|in\s+\d+\s+(?:months?|years?)|end\s+of)\b)|"
                     r"i'?m\s+going\s+to\s+(?=.*\b(?:by|this\s+year|next\s+year|in\s+\d+\s+(?:months?|years?))\b))"
                     r"(?P<goal>.+)", said, re.I)
    if not m:
        return None
    goal = m.group("goal").strip()
    horizon = (m.group("h1") or m.group("h2") or m.group("h3") or "").lower()
    return {"title": goal[:1].upper() + goal[1:], "horizon": horizon}


class LifeGoals:
    def __init__(self, db, orchestrator=None):
        self.db = db
        self.orchestrator = orchestrator

    # -- setting ------------------------------------------------------------------
    async def create(self, title: str, horizon: str = "", why: str = "", today: Optional[date] = None) -> Dict[str, Any]:
        title = " ".join((title or "").split()).strip(" .")
        if len(title) < 3:
            raise ValueError("What's the goal?")
        today = today or date.today()
        due = deadline_of(title, today)
        if due is None and horizon in ("long", "medium", "short"):
            due = today + timedelta(days={"long": 365, "medium": 120, "short": 30}[horizon])
        if not horizon:
            horizon = "long" if due and (due - today).days > MEDIUM_DAYS else "medium"
        target, unit = measure_of(title)
        goal_id = new_id("goal")
        stamp = now_iso()
        await self.db.execute(
            "INSERT INTO life_goals (id, title, horizon, unit, target_value, deadline, why, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (goal_id, title, horizon if horizon != "short" else "medium", unit, target,
             due.isoformat() if due else "", why, stamp, stamp))
        if target is None:
            await self._suggest_milestones(goal_id, title, today, due)
        return await self.get(goal_id)

    async def _suggest_milestones(self, goal_id: str, title: str, today: date, due: Optional[date]) -> None:
        """A few steps on the way, spread across the time -- suggested once, the owner's to change."""
        steps: List[str] = []
        if self.orchestrator is not None:
            try:
                answer = await self.orchestrator.ask(
                    "Break this personal goal into 3 to 5 concrete milestones, in order, each a short phrase a "
                    f"person could tick off. Reply with a JSON list of strings only.\n\nGoal: {title}", purpose="fast")
                found = re.search(r"\[.*\]", answer or "", re.S)
                steps = [str(s).strip() for s in json.loads(found.group(0))] if found else []
            except Exception:
                steps = []
        steps = [s for s in steps if 2 < len(s) < 120][:5]
        span = ((due or today + timedelta(days=120)) - today).days
        for i, step in enumerate(steps):
            when = today + timedelta(days=round(span * (i + 1) / len(steps)))
            await self.add_milestone(goal_id, step, when.isoformat(), position=i)

    async def add_milestone(self, goal_id: str, title: str, due: str = "", position: Optional[int] = None) -> Dict[str, Any]:
        if position is None:
            position = int(await self.db.fetch_value("SELECT COUNT(*) FROM goal_milestones WHERE goal_id = ?",
                                                     (goal_id,), default=0) or 0)
        await self.db.execute("INSERT INTO goal_milestones (id, goal_id, title, due, position) VALUES (?,?,?,?,?)",
                              (new_id("ms"), goal_id, title.strip()[:120], due, position))
        return await self.get(goal_id)

    # -- reading --------------------------------------------------------------------
    async def get(self, goal_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM life_goals WHERE id = ?", (goal_id,))
        if not row:
            return {}
        goal = dict(row)
        goal["milestones"] = [dict(r) for r in await self.db.fetch_all(
            "SELECT * FROM goal_milestones WHERE goal_id = ? ORDER BY position", (goal_id,))]
        goal.update(progress_of(goal))
        return goal

    async def all(self, status: str = "active") -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT id FROM life_goals WHERE status = ? ORDER BY (deadline = ''), deadline, created_at", (status,))
        return [await self.get(r["id"]) for r in rows]

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        goals = await self.all()
        if len(goals) == 1 and not (words or "").strip():
            return goals[0]
        wanted = [w for w in re.findall(r"[a-z0-9]+", (words or "").lower())
                  if w not in {"my", "the", "goal", "goals", "on", "to", "for", "toward", "towards", "a", "an", "of"}]
        unit_hint = measure_of(words)[1]
        def same(a: str, b: str) -> bool:      # "savings" ~ "save", "books" ~ "book"
            if a == b:
                return True
            shared = len(os.path.commonprefix([a, b]))
            return min(len(a), len(b)) >= 4 and shared >= max(3, min(len(a), len(b)) - 2)

        scored = []
        for goal in goals:
            have = set(re.findall(r"[a-z0-9]+", goal["title"].lower()))
            hits = sum(1 for w in wanted if any(same(w, h) for h in have))
            if unit_hint and goal["unit"] == unit_hint:
                hits += 1
            if hits:
                scored.append((hits, goal))
        scored.sort(key=lambda s: -s[0])
        if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][1]
        return None

    # -- progress ---------------------------------------------------------------------
    async def check_in(self, goal_id: str, text: str) -> Dict[str, Any]:
        """'I saved $300' (adds), 'I'm at 9 books' (sets), 'finished the first course' (a milestone, or a note)."""
        goal = await self.get(goal_id)
        if not goal:
            raise ValueError("There's no such goal.")
        low = (text or "").lower()
        value: Optional[float] = None
        ticked = ""
        if goal["target_value"] is not None:
            amount = _number(re.sub(r"\b20\d\d\b", "", low))
            if amount is None and re.search(r"\b(?:another|one\s+more|an?\s+(?:extra|other))\b", low):
                amount = 1.0
            if amount is not None:
                absolute = re.search(r"\b(?:i'?m\s+(?:now\s+)?at|now\s+at|up\s+to|total|so\s+far|in\s+total|reached|i\s+have\s+(?:now\s+)?)\b", low)
                value = amount if absolute else float(goal["current_value"]) + amount
                await self.db.execute("UPDATE life_goals SET current_value = ? WHERE id = ?", (value, goal_id))
        else:
            open_steps = [m for m in goal["milestones"] if not m["done"]]
            words = set(re.findall(r"[a-z0-9]+", low))
            best = max(open_steps, default=None,
                       key=lambda m: len(words & set(re.findall(r"[a-z0-9]+", m["title"].lower()))))
            if best is not None and len(words & set(re.findall(r"[a-z0-9]+", best["title"].lower()))) >= 2:
                await self.tick(best["id"])
                ticked = best["title"]
        stamp = now_iso()
        await self.db.execute("INSERT INTO goal_checkins (id, goal_id, value, note, created_at) VALUES (?,?,?,?,?)",
                              (new_id("chk"), goal_id, value, truncate(text, 500), stamp))
        await self.db.execute("UPDATE life_goals SET last_checkin = ?, updated_at = ? WHERE id = ?", (stamp, stamp, goal_id))
        updated = await self.get(goal_id)
        if updated["percent"] >= 100 and updated["status"] == "active":
            await self.set_status(goal_id, "done")
            updated = await self.get(goal_id)
        return {**updated, "ticked": ticked, "recorded_value": value}

    async def tick(self, milestone_id: str, done: bool = True) -> None:
        await self.db.execute("UPDATE goal_milestones SET done = ?, done_at = ? WHERE id = ?",
                              (1 if done else 0, now_iso() if done else "", milestone_id))

    async def set_status(self, goal_id: str, status: str) -> Dict[str, Any]:
        await self.db.execute("UPDATE life_goals SET status = ?, updated_at = ? WHERE id = ?", (status, now_iso(), goal_id))
        return await self.get(goal_id)

    async def recent_change(self, goal_id: str, days: int = 7) -> float:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        rows = await self.db.fetch_all("SELECT value FROM goal_checkins WHERE goal_id = ? AND created_at >= ? "
                                       "AND value IS NOT NULL ORDER BY created_at", (goal_id, since))
        return float(rows[-1]["value"] - (rows[0]["value"] if len(rows) > 1 else 0)) if rows else 0.0

    # -- for the briefs -------------------------------------------------------------------
    async def needing_attention(self) -> List[Dict[str, Any]]:
        out = []
        for goal in await self.all():
            quiet = _days_since(goal["last_checkin"] or goal["created_at"])
            if goal["state"] in ("behind", "overdue") or quiet >= 14:
                out.append({**goal, "quiet_days": quiet})
        return out


def progress_of(goal: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    """Percent done, percent of the time gone, and what that adds up to."""
    today = today or date.today()
    milestones = goal.get("milestones") or []
    if goal.get("target_value") not in (None, ""):
        target, start = float(goal["target_value"]), float(goal.get("start_value") or 0)
        done = (float(goal.get("current_value") or 0) - start) / (target - start) if target != start else 1.0
    elif milestones:
        done = sum(1 for m in milestones if m["done"]) / len(milestones)
    else:
        done = 1.0 if goal.get("status") == "done" else 0.0
    done = max(0.0, min(1.0, done))
    created = (parse_iso(goal.get("created_at") or "") or datetime.now(timezone.utc)).date()
    due = date.fromisoformat(goal["deadline"]) if goal.get("deadline") else None
    time_gone, state, pace = None, "no deadline", ""
    if due is not None:
        span = max(1, (due - created).days)
        time_gone = max(0.0, min(1.0, (today - created).days / span))
        if done >= 1.0:
            state = "done"
        elif today > due:
            state = "overdue"
        elif done >= time_gone + 0.10:
            state = "ahead"
        elif done >= time_gone - 0.10:
            state = "on track"
        else:
            state = "behind"
        weeks_left = max(1.0, (due - today).days / 7)
        if goal.get("target_value") not in (None, "") and done < 1.0:
            left = float(goal["target_value"]) - float(goal.get("current_value") or 0)
            per = left / weeks_left
            unit = goal.get("unit") or ""
            pace = (f"{unit}{per:,.0f} a week" if unit in "$£€" and unit else f"{per:,.1f} {unit} a week".replace(".0 ", " "))
        elif milestones and done < 1.0:
            remaining = sum(1 for m in milestones if not m["done"])
            pace = f"{remaining} milestone{'s' if remaining != 1 else ''} in {int(weeks_left)} week{'s' if int(weeks_left) != 1 else ''}"
    elif done >= 1.0:
        state = "done"
    return {"percent": round(done * 100), "time_percent": None if time_gone is None else round(time_gone * 100),
            "state": state, "pace": pace}


def describe(goal: Dict[str, Any]) -> str:
    icon = {"ahead": "🚀", "on track": "🟢", "behind": "🟠", "overdue": "🔴", "done": "✅"}.get(goal["state"], "🎯")
    bits = [f"{icon} **{goal['title']}**: {goal['percent']}%"]
    if goal.get("target_value") is not None:
        unit = goal["unit"]
        money = unit in ("$", "£", "€")
        current = f"{unit}{goal['current_value']:,.0f}" if money else f"{goal['current_value']:g} {unit}"
        target = f"{unit}{goal['target_value']:,.0f}" if money else f"{goal['target_value']:g} {unit}"
        bits.append(f"({current} of {target})")
    elif goal.get("milestones"):
        done = sum(1 for m in goal["milestones"] if m["done"])
        bits.append(f"({done} of {len(goal['milestones'])} milestones)")
    if goal["state"] not in ("no deadline", "done"):
        bits.append(f"· {goal['state']}" + (f", {goal['time_percent']}% of the time gone" if goal["time_percent"] is not None else ""))
    if goal.get("deadline"):
        bits.append(f"· due {date.fromisoformat(goal['deadline']).strftime('%d %b %Y')}")
    if goal.get("pace") and goal["state"] in ("behind", "on track", "ahead"):
        bits.append(f"· needs {goal['pace']}")
    return " ".join(bits)


def _days_since(when: str) -> int:
    moment = parse_iso(when or "")
    return (datetime.now(timezone.utc) - moment).days if moment else 0
