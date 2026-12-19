"""Timers and stopwatches: what's running, pausing, carrying on and stopping (2.4).

The timer command, the timers near the core and the timers widget all go through here, so a timer paused with
a tap is paused for "how long is left" too. A timer's "time's up" is an ordinary schedule: pausing or stopping
takes it away (it used to go off, out loud, for a timer that had been cancelled), and carrying on sets a new one.
Every change is announced as "timers.changed".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ..core.events import bus
from ..core.util import ahead, humanize_duration, iso, new_id, now_iso, parse_iso, utcnow


def timer_name(label: str) -> str:
    """"pasta" -> "Pasta timer"; "Timer", "Stopwatch" and "Focus session" as they are."""
    name = (label or "Timer").strip()
    if not re.search(r"timer|stopwatch|session", name, re.I):
        name = f"{name} timer"
    return name[:1].upper() + name[1:]


DONE_S = 60                       # how long one that has finished stays on the screen, with "again"
AGAIN_S = 60 * 60                 # "start the timer again" means one from the last hour


def changed() -> None:
    bus.publish("timers.changed", {}, source="timers")


async def rows(db: Any) -> List[Dict[str, Any]]:
    """The timers still going or paused. One whose time is up has finished: it used to stay "running" at 0 for good."""
    await db.execute("UPDATE timers SET status = 'finished' WHERE status = 'running' AND kind = 'timer'"
                     " AND ends_at IS NOT NULL AND ends_at <= ?", (iso(utcnow()),))
    return await db.fetch_all("SELECT * FROM timers WHERE status IN ('running', 'paused') ORDER BY started_at")


def shown(row: Dict[str, Any]) -> Dict[str, Any]:
    """One timer, for a screen: the page counts down by itself from `ends_at`, or shows `seconds` while paused."""
    now = utcnow()
    paused = parse_iso(row.get("paused_at")) if row["status"] == "paused" else None
    at = paused or now
    if row["kind"] == "stopwatch":
        started = parse_iso(row["started_at"])
        seconds = (at - started).total_seconds() if started else 0
    else:
        ends = parse_iso(row["ends_at"])
        seconds = (ends - at).total_seconds() if ends else 0
    return {"id": row["id"], "label": timer_name(row["label"]), "kind": row["kind"], "paused": row["status"] == "paused",
            "seconds": max(0, round(seconds)), "duration": row["duration"], "ends_at": row["ends_at"],
            "started_at": row["started_at"]}


async def running(db: Any) -> List[Dict[str, Any]]:
    """The ones that are going, the soonest to end first, stopwatches last."""
    return sorted((shown(row) for row in await rows(db)), key=lambda t: (t["kind"] != "timer", t["seconds"] if t["kind"] == "timer" else 0))


async def finished(db: Any, within: int = DONE_S) -> List[Dict[str, Any]]:
    """Timers whose time was up a moment ago (2.5), the latest first: they stay for a minute, to set again or put away."""
    await rows(db)                                   # marks the ones whose time is up
    found = await db.fetch_all("SELECT * FROM timers WHERE status = 'finished' AND kind = 'timer' AND ends_at > ?"
                               " ORDER BY ends_at DESC", (ahead(-within),))
    out = []
    for row in found:
        ends = parse_iso(row["ends_at"])
        ago = (utcnow() - ends).total_seconds() if ends else within
        out.append({"id": row["id"], "label": timer_name(row["label"]), "duration": row["duration"],
                    "stays": max(0, round(DONE_S - ago))})
    return out


async def _done_one(db: Any, timer_id: str, within: int) -> Dict[str, Any]:
    await rows(db)
    row = await db.fetch_one("SELECT * FROM timers WHERE id = ? AND status = 'finished' AND ends_at > ?", (timer_id, ahead(-within)))
    if row is None:
        raise KeyError("That timer isn't there any more.")
    return row


async def again(db: Any, scheduler: Any, timer_id: str) -> Dict[str, Any]:
    """The same timer once more: the same name, the same length."""
    row = await _done_one(db, timer_id, AGAIN_S)
    await db.execute("UPDATE timers SET status = 'put away' WHERE id = ?", (timer_id,))
    return {**await start(db, scheduler, int(row["duration"]), row["label"]), "label": timer_name(row["label"]), "duration": row["duration"]}


async def put_away(db: Any, scheduler: Any, timer_id: str) -> Dict[str, Any]:
    """The finished one off the screen, before its minute is over."""
    row = await _done_one(db, timer_id, AGAIN_S)
    await db.execute("UPDATE timers SET status = 'put away' WHERE id = ?", (timer_id,))
    changed()
    return row


async def _alarm(scheduler: Any, timer_id: str, label: str, seconds: float, ends: str) -> None:
    if scheduler is None:
        return
    await scheduler.create_once(
        name=f"Timer: {label}", run_at=ends,
        action={"kind": "notify", "timer_id": timer_id, "title": f"Timer finished: {label}",
                "body": f"{humanize_duration(seconds)} is up.", "priority": "high", "speak": True, "source": "timer"})


async def cancel_alarm(scheduler: Any, timer: Dict[str, Any]) -> None:
    """A stopped or paused timer's "time's up" goes too."""
    if scheduler is None or timer.get("kind") != "timer":
        return
    for schedule in await scheduler.list(enabled_only=True, limit=500):
        action = schedule.get("action") or {}
        if action.get("timer_id") == timer["id"] or (
                str(schedule.get("name", "")).startswith("Timer: ") and not action.get("timer_id")
                and schedule.get("run_at") == timer.get("ends_at")):
            await scheduler.delete(schedule["id"])


async def start(db: Any, scheduler: Any, seconds: int, label: str = "Timer") -> Dict[str, Any]:
    timer_id, ends = new_id("tmr"), ahead(seconds)
    await db.execute("INSERT INTO timers (id, label, kind, duration, started_at, ends_at, status) VALUES (?,?,?,?,?,?,'running')",
                     (timer_id, label, "timer", seconds, now_iso(), ends))
    await _alarm(scheduler, timer_id, label, seconds, ends)
    changed()
    return {"timer_id": timer_id, "ends_at": ends}


async def stopwatch(db: Any, label: str = "Stopwatch") -> Dict[str, Any]:
    timer_id = new_id("tmr")
    await db.execute("INSERT INTO timers (id, label, kind, duration, started_at, status) VALUES (?,?,?,0,?,'running')",
                     (timer_id, label or "Stopwatch", "stopwatch", now_iso()))
    changed()
    return {"timer_id": timer_id}


async def _one(db: Any, timer_id: str) -> Dict[str, Any]:
    row = next((r for r in await rows(db) if r["id"] == timer_id), None)
    if row is None:
        raise KeyError("That timer isn't running any more.")
    return row


async def pause(db: Any, scheduler: Any, timer_id: str) -> Dict[str, Any]:
    row = await _one(db, timer_id)
    if row["status"] != "paused":
        await cancel_alarm(scheduler, row)
        await db.execute("UPDATE timers SET status = 'paused', paused_at = ? WHERE id = ?", (iso(utcnow()), timer_id))
        changed()
    return shown(await _one(db, timer_id))


async def carry_on(db: Any, scheduler: Any, timer_id: str) -> Dict[str, Any]:
    row = await _one(db, timer_id)
    if row["status"] == "paused":
        left = shown(row)["seconds"]
        if row["kind"] == "stopwatch":
            await db.execute("UPDATE timers SET status = 'running', paused_at = NULL, started_at = ? WHERE id = ?",
                             (ahead(-left), timer_id))
        else:
            ends = ahead(max(1, left))
            await db.execute("UPDATE timers SET status = 'running', paused_at = NULL, ends_at = ? WHERE id = ?", (ends, timer_id))
            await _alarm(scheduler, timer_id, row["label"], row["duration"] or left, ends)
        changed()
    return shown(await _one(db, timer_id))


async def stop(db: Any, scheduler: Any, timer_id: str) -> Dict[str, Any]:
    row = await _one(db, timer_id)
    await db.execute("UPDATE timers SET status = 'stopped' WHERE id = ?", (timer_id,))
    await cancel_alarm(scheduler, row)
    changed()
    return row


def named(found: List[Dict[str, Any]], timer_id: str = "", label: str = "") -> List[Dict[str, Any]]:
    """By its id, else by its name. An id that isn't one of them (the model makes them up) means the timer that's
    running: this said "Timer stopped." with nothing stopped."""
    words = [w for w in re.findall(r"\w+", f"{timer_id} {label}".lower()) if w not in ("timer", "the", "my", "stopwatch")]
    return ([r for r in found if r["id"] == timer_id]
            or [r for r in found if set(words) & set(re.findall(r"\w+", (r["label"] or "").lower()))]
            or found)
