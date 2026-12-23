"""The weekly JARVIS report (3.0, the owner's list 80): what the owner used JARVIS for most that week, their top
commands, and anything that failed.

  * Counting: each time a command (tool) runs for the owner -- not for an automation, an AI app or someone
    texting -- the day's count for it goes up by one, and its failed count too if it didn't work (tool_tally,
    schema v30). Only the counts are kept: never what was asked or what came back.
  * The top asks come from the owner's own command history (already kept, encrypted), counted on this PC.
  * "Weekly report" / "what did I use you for this week?" shows the card; on Sunday evening (6 PM by default) it
    arrives as a notification by itself. "Turn off the weekly report" stops that.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from ..core.util import iso
from .command_history import NOT_OWNER, again_said

logger = logging.getLogger("jarvis.weekly_report")

SETTING = "weekly_report"
DEFAULT_DAY = 6                  # Sunday
DEFAULT_TIME = "18:00"
_PENDING: "set[asyncio.Task]" = set()
_NAMES = {"play_music": "music", "spotify_play": "music", "weather": "the weather", "get_weather": "the weather",
          "calculate": "maths", "quick_math": "quick maths", "convert_units": "unit conversions",
          "convert_currency": "currency conversions", "set_timer": "timers", "add_reminder": "reminders",
          "web_search": "web searches", "open_app": "opening apps", "dictate": "dictation", "clip_that": "game clips",
          "wake_alarm": "the alarm", "goodnight": "goodnight", "song_finder": "finding songs"}


def friendly(tool: str) -> str:
    return _NAMES.get(tool) or tool.replace("_", " ")


def _upsert_sql() -> str:
    return ("INSERT INTO tool_tally(day, tool, ran, failed) VALUES (?, ?, 1, ?) "
            "ON CONFLICT(day, tool) DO UPDATE SET ran = ran + 1, failed = failed + excluded.failed")


async def add(db: Any, tool: str, worked: bool, day: Optional[date] = None) -> None:
    await db.execute(_upsert_sql(), ((day or date.today()).isoformat(), tool[:80], 0 if worked else 1))


def count(context: Any, tool: str, worked: bool, task_id: Optional[str]) -> None:
    """Called by the registry after a command runs. Counts only the owner's own requests; never slows them down."""
    if task_id is not None:
        return
    from ..security.context import current

    request = current()
    if request is None or str(request.get("source") or "") in NOT_OWNER:
        return
    db = context.get("db") if context is not None else None
    if db is None:
        return
    try:
        task = asyncio.get_running_loop().create_task(add(db, tool, worked))
    except RuntimeError:
        return
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)


def _normal(text: str) -> str:
    text = " ".join((text or "").lower().replace("’", "'").split()).strip(" ?!.,")
    return re.sub(r"^(?:hey\s+|ok(?:ay)?\s+)?(?:jarvis[,\s]+)?(?:please\s+|can\s+you\s+|could\s+you\s+)?", "", text)


async def build(db: Any, today: Optional[date] = None) -> Dict[str, Any]:
    today = today or date.today()
    start = today - timedelta(days=6)
    rows = await db.fetch_all("SELECT day, tool, ran, failed FROM tool_tally WHERE day >= ? AND day <= ?",
                              (start.isoformat(), today.isoformat()))
    ran: Counter = Counter()
    failed: Counter = Counter()
    by_day: Counter = Counter()
    for row in rows:
        ran[row["tool"]] += int(row["ran"])
        failed[row["tool"]] += int(row["failed"])
        by_day[row["day"]] += int(row["ran"])
    since = iso(datetime.combine(start, datetime.min.time()).astimezone())
    owner = "source NOT IN (" + ",".join("?" * len(NOT_OWNER)) + ")"
    asked = await db.fetch_all(f"SELECT text FROM commands WHERE {owner} AND ts >= ? "
                               f"ORDER BY id DESC LIMIT 3000", list(NOT_OWNER) + [since])
    asks = Counter(_normal(r.get("text") or "") for r in asked if r.get("text") and not again_said(r["text"]))
    asks.pop("", None)
    busiest = max(by_day.items(), key=lambda kv: kv[1]) if by_day else None
    return {
        "from": start.isoformat(), "to": today.isoformat(),
        "requests": len(asked),
        "runs": sum(ran.values()),
        "top": [{"tool": t, "name": friendly(t), "ran": n, "failed": failed[t]} for t, n in ran.most_common(8)],
        "asks": [{"text": text[:120], "times": n} for text, n in asks.most_common(10) if n > 1][:6],
        "failed": [{"tool": t, "name": friendly(t), "failed": n, "ran": ran[t]}
                   for t, n in failed.most_common() if n][:8],
        "busiest": {"day": busiest[0], "name": date.fromisoformat(busiest[0]).strftime("%A"), "runs": busiest[1]}
        if busiest else None,
    }


def say(report: Dict[str, Any]) -> str:
    if not report["requests"] and not report["runs"]:
        return "You didn't ask me for anything this week, so there's nothing to report."
    parts = [f"This week you asked me {report['requests']} thing{'s' if report['requests'] != 1 else ''}."]
    if report["top"]:
        names = [t["name"] for t in report["top"][:3]]
        parts.append("Most of it was " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]) + ".")
    if report["asks"]:
        top = report["asks"][0]
        parts.append(f"Your top command was “{top['text']}” ({top['times']} times).")
    if report["busiest"]:
        parts.append(f"{report['busiest']['name']} was the busiest day.")
    if report["failed"]:
        bad = report["failed"][:3]
        parts.append("What failed: " + ", ".join(f"{b['name']} ({b['failed']} of {b['ran']})" for b in bad) + ".")
    else:
        parts.append("Nothing failed.")
    return " ".join(parts)


class WeeklyReport:
    def __init__(self, db: Any, settings_store: Any, notifications: Any = None,
                 clock: Callable[[], datetime] = None):
        self.db = db
        self.store = settings_store
        self.notifications = notifications
        self.clock = clock or (lambda: datetime.now().astimezone())
        self._task: Optional[asyncio.Task] = None

    async def config(self) -> Dict[str, Any]:
        stored = await self.store.get(SETTING, None) or {}
        return {"on": stored.get("on", True) is not False, "day": int(stored.get("day", DEFAULT_DAY)),
                "time": stored.get("time") or DEFAULT_TIME, "sent": stored.get("sent") or ""}

    async def set_on(self, on: bool) -> Dict[str, Any]:
        config = await self.config()
        config["on"] = bool(on)
        await self.store.set(SETTING, config, actor="owner")
        return config

    async def report(self) -> Dict[str, Any]:
        return await build(self.db, self.clock().date())

    async def tick(self) -> bool:
        config = await self.config()
        now = self.clock()
        if not config["on"] or now.weekday() != config["day"] or config["sent"] == now.date().isoformat():
            return False
        hour, minute = (int(x) for x in config["time"].split(":"))
        if (now.hour, now.minute) < (hour, minute):
            return False
        config["sent"] = now.date().isoformat()
        await self.store.set(SETTING, config, actor="weekly_report")
        report = await self.report()
        if self.notifications is not None and (report["requests"] or report["runs"]):
            await self.notifications.create("Your week with JARVIS", say(report), source="weekly_report",
                                            action={"ask": "weekly report"})
        return True

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("the weekly report check failed")
            await asyncio.sleep(300)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(), name="weekly-report")


__all__ = ["WeeklyReport", "build", "say", "count", "add", "friendly"]
