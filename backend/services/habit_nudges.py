"""Habit streaks (3.0, the owner's list 49): the reminder part. "remind me about my reading habit at 8pm".

The habits themselves, their days and streaks are services/focus.py's (since 2.x; the panel's Habits list and
"mark reading done" use it). This adds only an opt-in reminder per habit: at the time the owner chose, if that
habit isn't done yet today, one notification -- at most once a day, and never for a habit that's done.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("jarvis.habit_nudges")

SETTING = "habit_reminders"              # {habit_id: {"at": "HH:MM", "told": "YYYY-MM-DD"}}
EVERY_S = 5 * 60


def clock_time(said: str) -> Optional[str]:
    """"8pm", "8:30 pm", "20:00", "noon" -> "HH:MM"; None when it isn't a time."""
    said = (said or "").strip().lower().replace(".", "")
    if said in ("noon", "midday"):
        return "12:00"
    found = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a|p)?", said)
    if not found:
        return None
    hour, minute, half = int(found.group(1)), int(found.group(2) or 0), (found.group(3) or "")[:1]
    if half == "p" and hour < 12:
        hour += 12
    elif half == "a" and hour == 12:
        hour = 0
    elif not half and found.group(2) is None and 1 <= hour <= 11:
        hour += 12                                   # "remind me at 9": a habit's reminder is for the evening (said back)
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def said_time(at: str) -> str:
    hour, minute = (int(x) for x in at.split(":"))
    shown = f"{(hour % 12) or 12}{f':{minute:02d}' if minute else ''}"
    return shown + (" AM" if hour < 12 else " PM")


class HabitNudges:
    def __init__(self, services: Dict[str, Any], now: Callable[[], datetime] = datetime.now, sleep=asyncio.sleep) -> None:
        self.services = services
        self._now = now
        self._sleep = sleep
        self._task: Optional[asyncio.Task] = None

    async def reminders(self) -> Dict[str, Dict[str, str]]:
        return dict(await self.services["settings_store"].get(SETTING, {}) or {})

    async def set(self, habit_id: str, at: Optional[str]) -> None:
        kept = await self.reminders()
        if at:
            kept[habit_id] = {"at": at, "told": kept.get(habit_id, {}).get("told", "")}
        else:
            kept.pop(habit_id, None)
        await self.services["settings_store"].set(SETTING, kept, actor="owner")

    async def check(self) -> List[str]:
        """The reminders due now, sent; their words."""
        kept = await self.reminders()
        focus = self.services.get("focus")
        if not kept or focus is None:
            return []
        now = self._now()
        today, clock = now.date().isoformat(), now.strftime("%H:%M")
        habits = {h["id"]: h for h in await focus.habits()}
        said, changed = [], False
        for habit_id, reminder in list(kept.items()):
            habit = habits.get(habit_id)
            if habit is None:                            # stopped tracking it
                kept.pop(habit_id)
                changed = True
                continue
            if reminder.get("told") == today or habit.get("done_today") or clock < reminder.get("at", "99:99"):
                continue
            reminder["told"] = today
            changed = True
            streak = int(habit.get("streak_days") or 0)
            keep = f" to keep your {streak}-day streak" if streak else ""
            words = f"You haven't done “{habit['name']}” yet today{keep}."
            said.append(words)
            notes = self.services.get("notifications")
            if notes is not None:
                try:
                    await notes.create("🔁 " + words, f"Say “mark {habit['name']} done” when it is.", source="habits",
                                       say=words)
                except Exception:
                    logger.debug("couldn't send a habit reminder", exc_info=True)
        if changed:
            await self.services["settings_store"].set(SETTING, kept, actor="jarvis")
        return said

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await self._sleep(90)
        while True:
            try:
                await self.check()
            except Exception:
                logger.debug("habit reminders failed", exc_info=True)
            await self._sleep(EVERY_S)
