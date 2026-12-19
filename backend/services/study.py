"""Study mode (2.5): "study mode for 45 minutes".

A timer with a name, a quiet screen and nothing that interrupts, for as long as it was asked for:
  * the timer is an ordinary one (services/timers.py), so it can be paused, and "how long is left" works.
  * the other widgets and the cards that slide in are off the screen until it ends (html.studying, on the screen).
  * notifications wait and come together afterwards. What you set for a time yourself still comes: reminders, other
    timers, something on your calendar. So does a critical one.
  * a playlist starts if one was asked for, or chosen before ("my study playlist is Lo-fi Beats").

It ends when its timer does, or with "done studying". Cancelling the timer ends it too. It's kept as a setting, so a
restart in the middle changes nothing.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from ..core.util import now_iso, parse_iso, utcnow
from . import timers

logger = logging.getLogger("jarvis.study")

SETTING = "study"                    # {"on", "timer_id", "minutes", "label", "since"}
PLAYLIST = "study_playlist"
WHY = "studying"
USUAL_MINUTES = 45                   # "study mode", with no time said and none used before
LEAST, MOST_MINUTES = 1, 8 * 60
LOOK_EVERY_S = 10.0


class Study:
    def __init__(self, services: Dict[str, Any]):
        self.services = services
        self._watching: Optional["asyncio.Task"] = None

    @property
    def store(self) -> Any:
        return self.services["settings_store"]

    def state(self) -> Dict[str, Any]:
        found = self.store.get_cached(SETTING, {})
        return found if isinstance(found, dict) else {}

    @property
    def on(self) -> bool:
        return self.state().get("on") is True

    # ------------------------------------------------------------------
    async def start(self, minutes: int = 0, label: str = "") -> Dict[str, Any]:
        """Begin, or begin again with another length while it's on."""
        before = self.state()
        minutes = int(minutes or before.get("minutes") or USUAL_MINUTES)
        minutes = max(LEAST, min(MOST_MINUTES, minutes))
        db, scheduler = self.services["db"], self.services.get("scheduler")
        if before.get("on"):
            await self._stop_timer(before.get("timer_id"))
        name = " ".join((label or "").split())[:40] or "Study"
        started = await timers.start(db, scheduler, minutes * 60, name)
        await self.store.set(SETTING, {"on": True, "timer_id": started["timer_id"], "minutes": minutes, "label": name,
                                       "since": now_iso()}, actor="owner")
        self.watch()
        return {"minutes": minutes, "label": name, "ends_at": started["ends_at"], "again": bool(before.get("on"))}

    async def stop(self, early: bool = True) -> Optional[Dict[str, Any]]:
        """End it: the screen comes back, and what waited comes in. None when it wasn't on."""
        was = self.state()
        if not was.get("on"):
            return None
        await self.store.set(SETTING, {**was, "on": False}, actor="owner")
        if early:
            await self._stop_timer(was.get("timer_id"))
        if self._watching is not None and self._watching is not asyncio.current_task():
            self._watching.cancel()
        self._watching = None
        began = parse_iso(was.get("since"))
        seconds = (utcnow() - began).total_seconds() if began else 0
        notifications = self.services.get("notifications")
        waited = await notifications.release_held() if notifications is not None else None
        logger.info("study mode ended (%s)", "early" if early else "time's up")
        return {"studied": max(1, min(MOST_MINUTES, round(seconds / 60))), "label": was.get("label", ""),
                "waited": (waited or {}).get("count", 0)}

    async def _stop_timer(self, timer_id: Optional[str]) -> None:
        try:
            await timers.stop(self.services["db"], self.services.get("scheduler"), timer_id or "")
        except KeyError:
            pass                                                      # it had ended, or was cancelled

    # -- noticing that the timer ended ------------------------------------------------------------------
    def watch(self) -> None:
        """Also at the start of JARVIS, when study mode was on as it closed."""
        if self.on and (self._watching is None or self._watching.done()):
            self._watching = asyncio.ensure_future(self._watch())

    async def _watch(self) -> None:
        while self.on:
            try:
                left = await self.look()
            except Exception:
                logger.debug("couldn't look at the study timer", exc_info=True)
                left = LOOK_EVERY_S
            if left is None:
                return
            await asyncio.sleep(min(LOOK_EVERY_S, max(0.2, left)))

    async def look(self) -> Optional[float]:
        """Seconds until it's worth looking again; None when it has ended (and then it's been put away)."""
        timer = next((t for t in await timers.running(self.services["db"]) if t["id"] == self.state().get("timer_id")), None)
        if timer is None:
            await self.stop(early=False)
            return None
        return LOOK_EVERY_S if timer["paused"] else float(timer["seconds"])

    async def close(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            self._watching = None

    # -- music --------------------------------------------------------------------------------------------
    async def playlist(self) -> str:
        return str(await self.store.get(PLAYLIST, "") or "")

    async def choose_playlist(self, name: str) -> None:
        await self.store.set(PLAYLIST, " ".join((name or "").split())[:100], actor="owner")
