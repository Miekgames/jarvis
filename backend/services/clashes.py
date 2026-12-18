"""Calendar clashes (2.0, personal assistant).

Two events clash when they overlap, or when one ends less than 15 minutes
before the next starts somewhere else (both have a place, and the places
differ). All-day events never clash: they're days, not appointments.

ClashWatch looks a week ahead every half hour and puts up ONE notification
per clash; the morning brief and "any clashes this week?" read the same list.
Only opaque keys (event ids) are kept, to tell each clash once.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ..core.util import clock as say_clock, truncate

logger = logging.getLogger("jarvis.clashes")

SETTING = "clash_watch"
GAP_MINUTES = 15
LOOK_DAYS = 7
EVERY_SECONDS = 30 * 60
FIRST_SECONDS = 150


def _when(value: Any) -> Optional[datetime]:
    try:
        found = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def _place(event: Dict[str, Any]) -> str:
    return " ".join(str(event.get("location") or "").lower().split())


def find_clashes(events: List[Dict[str, Any]], gap_minutes: int = GAP_MINUTES) -> List[Dict[str, Any]]:
    timed = []
    for event in events:
        if event.get("all_day"):
            continue
        start, end = _when(event.get("start_at")), _when(event.get("end_at"))
        if start is None:
            continue
        if end is None or end <= start:
            end = start + timedelta(minutes=30)
        timed.append((start, end, event))
    timed.sort(key=lambda t: t[0])
    out: List[Dict[str, Any]] = []
    for i, (a_start, a_end, a) in enumerate(timed):
        for b_start, b_end, b in timed[i + 1:]:
            if b_start >= a_end + timedelta(minutes=gap_minutes):
                break
            if b_start < a_end:
                kind, minutes = "overlap", int((min(a_end, b_end) - b_start).total_seconds() // 60)
            else:
                pa, pb = _place(a), _place(b)
                if not pa or not pb or pa == pb:
                    continue
                kind, minutes = "tight", int((b_start - a_end).total_seconds() // 60)
            out.append({"key": f"{a.get('id')}|{b.get('id')}", "kind": kind, "minutes": minutes,
                        "first": _brief(a), "second": _brief(b)})
    return out


def _brief(event: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": event.get("id"), "title": event.get("title") or "(untitled)", "start_at": event.get("start_at"),
            "end_at": event.get("end_at"), "location": event.get("location") or ""}


def _clock(value: Any) -> str:
    found = _when(value)
    return f"{found.astimezone():%a} {say_clock(found.astimezone())}" if found else "?"


def said(clash: Dict[str, Any]) -> str:
    a, b = clash["first"], clash["second"]
    if clash["kind"] == "overlap":
        return (f"“{truncate(a['title'], 50)}” ({_clock(a['start_at'])}) overlaps “{truncate(b['title'], 50)}” "
                f"({_clock(b['start_at'])}) by {clash['minutes']} min")
    return (f"only {clash['minutes']} min from “{truncate(a['title'], 50)}” ({a['location']}) to "
            f"“{truncate(b['title'], 50)}” at {_clock(b['start_at'])} ({b['location']})")


class ClashWatch:
    def __init__(self, services: Dict[str, Any], settings_store) -> None:
        self.services = services
        self.settings_store = settings_store
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="clash-watch")

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_SECONDS)
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("clash check failed", exc_info=True)
            await asyncio.sleep(EVERY_SECONDS)

    async def upcoming(self, days: int = LOOK_DAYS) -> List[Dict[str, Any]]:
        calendar = self.services.get("calendar")
        if calendar is None:
            return []
        now = datetime.now(timezone.utc)
        events = await calendar.range((now - timedelta(hours=12)).isoformat(),
                                      (now + timedelta(days=max(1, min(int(days or LOOK_DAYS), 31)))).isoformat())
        return [c for c in find_clashes(events)
                if (_when(c["second"]["start_at"]) or now) >= now]

    async def check(self) -> List[Dict[str, Any]]:
        """A notification for each clash not told before."""
        clashes = await self.upcoming()
        state = await self.settings_store.get(SETTING, {}) or {}
        told = list(state.get("told") or [])
        new = [c for c in clashes if c["key"] not in told]
        if not new:
            return []
        await self.settings_store.patch(SETTING, {"told": (told + [c["key"] for c in new])[-300:]}, actor="jarvis")
        notifications = self.services.get("notifications")
        if notifications is not None:
            for clash in new[:5]:
                try:
                    await notifications.create(title="📅 Calendar clash", body=said(clash)[:1].upper() + said(clash)[1:],
                                               priority="normal", source="calendar", action={"panel": "calendar"})
                except Exception:
                    logger.debug("couldn't put up a clash notification", exc_info=True)
        return new
