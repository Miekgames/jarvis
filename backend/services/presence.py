"""
Sleep / wake.

Sleep is not a black overlay on a still-rendering dashboard. The frontend tears
down its WebGL context and stops its animation loop; the backend slows its
sampling and stops pushing chatty events. What keeps running is exactly what
should: the scheduler, task workers, reminders, calendar watching and critical
alerts.

Wake restores the previous state, replays what happened, and reports it.

On Windows, sleep also turns the monitor off (the PC stays on), and the next
key press or mouse move -- which turns the monitor back on by itself -- wakes
JARVIS too. Sleep is remembered: after a restart (services/night_restart.py)
JARVIS starts asleep, and the monitor goes off again.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from ..core.events import Events, bus
from datetime import timedelta

from ..core.util import humanize_duration, now_iso, parse_iso, utcnow

logger = logging.getLogger("jarvis.presence")

GRACE_SECONDS = 3.0        # after the monitor goes off, before a key counts (the one that asked for sleep)
POLL_SECONDS = 1.0
# "Activate sleep mode" said out loud: the monitor waits for JARVIS to answer. The sound can come out of the
# monitor's own speakers, and turning it off took them away mid-reply ("There is no driver installed" in the log
# while it said goodbye). Never longer than this.
HOLD_MAX_SECONDS = 40.0


class WindowsScreen:
    """The real display (systemmon/control.py) and the seconds since the last key or mouse move."""

    def off(self) -> Dict[str, Any]:
        from ..systemmon import control

        return control.display_off()

    def idle(self) -> float:
        from ..intelligence.awareness import idle_seconds

        return idle_seconds()


class PresenceService:
    def __init__(self, db, settings, settings_store, activity, orchestrator=None, metrics=None, screen=None):
        self.db = db
        self.settings = settings
        self.settings_store = settings_store
        self.activity = activity
        self.orchestrator = orchestrator
        self.metrics = metrics
        self._slept_at: Optional[str] = None
        self._previous_interval: Optional[int] = None
        # Turns the monitor off and reads idle time (WindowsScreen); None leaves the display alone.
        self.screen = screen
        self._watch: Optional[asyncio.Task] = None
        self._holds = 0                            # spoken replies being made or said: the monitor waits for them

    # ==================================================================
    async def is_sleeping(self) -> bool:
        return bool(await self.settings_store.get("sleeping", False))

    # ==================================================================
    async def sleep(self, reason: str = "user", greeting: bool = True) -> Dict[str, Any]:
        if await self.is_sleeping():
            return {"sleeping": True, "message": "Already asleep."}

        self._slept_at = now_iso()
        await self.settings_store.set("sleeping", True, actor=reason)
        await self.settings_store.set("slept_at", self._slept_at, actor=reason)

        self._quieten()
        self.dark_soon()

        message = "Going to sleep. Background services stay running -- say the wake word, press the wake key, or click anywhere to bring me back."
        if self.screen is not None:
            message = ("Going to sleep: the screen's going off, and the PC stays on. "
                       "Press any key or move the mouse to bring me back.")
        bus.publish(
            Events.SLEEP,
            {"reason": reason, "at": self._slept_at, "message": message if greeting else ""},
            source="presence",
        )
        await self.activity.record(f"Entered sleep mode ({reason}).", source="presence")
        logger.info("sleep mode entered (%s)", reason)
        return {"sleeping": True, "at": self._slept_at, "message": message}

    # ==================================================================
    async def wake(self, reason: str = "user", greeting: bool = True) -> Dict[str, Any]:
        if not await self.is_sleeping():
            return {"sleeping": False, "message": "Already awake."}

        slept_at = await self.settings_store.get("slept_at", self._slept_at)
        await self.settings_store.set("sleeping", False, actor=reason)
        if self._watch is not None and self._watch is not asyncio.current_task():
            self._watch.cancel()
        self._watch = None

        if self.metrics is not None and self._previous_interval:
            self.settings.METRICS_INTERVAL_SECONDS = self._previous_interval
            self._previous_interval = None

        summary = await self._while_you_were_out(slept_at)
        if self.orchestrator is not None:
            self.orchestrator.set_state("idle")

        follow_up = ""
        if greeting:
            try:
                from . import followups

                follow_up = await followups.greeting_line(self.settings_store)
            except Exception:
                logger.debug("follow-up for the greeting failed", exc_info=True)
        greeting_text = self._greeting(summary, follow_up)
        bus.publish(
            Events.WAKE,
            {"reason": reason, "at": now_iso(), "summary": summary,
             "message": greeting_text if greeting else ""},
            source="presence",
        )
        await self.activity.record(f"Woke from sleep ({reason}).", source="presence")
        logger.info("woke from sleep (%s)", reason)
        return {"sleeping": False, "summary": summary, "message": greeting_text}

    async def toggle(self, reason: str = "user") -> Dict[str, Any]:
        return await self.wake(reason) if await self.is_sleeping() else await self.sleep(reason)

    async def resume(self, after: float = 20.0) -> bool:
        """At start-up: asleep before (a restart overnight), asleep again -- the monitor
        goes off once Windows has settled, and a key press wakes JARVIS as usual."""
        if not await self.is_sleeping():
            return False
        self._slept_at = await self.settings_store.get("slept_at", None) or now_iso()
        self._quieten()
        self.dark_soon(after)
        await self.activity.record("Started up still in sleep mode: the screen goes off again.", source="presence")
        logger.info("started asleep: display off in %.0f s", after)
        return True

    def _quieten(self) -> None:
        # Back off sampling: still monitoring, just not 3-second granularity.
        if self.metrics is not None and not self._previous_interval:
            self._previous_interval = self.settings.METRICS_INTERVAL_SECONDS
            self.settings.METRICS_INTERVAL_SECONDS = max(30, self._previous_interval * 10)
        if self.orchestrator is not None:
            self.orchestrator.set_state("sleep")

    # ==================================================================
    def hold(self) -> None:
        """A reply to something said out loud is on its way: the monitor stays on until release()."""
        self._holds += 1

    def release(self) -> None:
        self._holds = max(0, self._holds - 1)

    async def _let_it_be_said(self) -> None:
        waited = 0.0
        while self._holds and waited < HOLD_MAX_SECONDS:
            await asyncio.sleep(0.25)
            waited += 0.25
        if waited:
            await asyncio.sleep(0.5)               # the last word out of the speakers

    # ==================================================================
    def dark_soon(self, after: float = 2.0) -> None:
        """Turn the monitor off in a moment, then wake at the next key press or mouse move."""
        if self.screen is None:
            return
        if self._watch is not None and not self._watch.done():
            self._watch.cancel()
        self._watch = asyncio.create_task(self._dark(after), name="sleep-display")

    async def _dark(self, after: float) -> None:
        loop = asyncio.get_running_loop()
        try:
            await asyncio.sleep(after)            # the click or key that asked for sleep is over
            await self._let_it_be_said()
            if not await self.is_sleeping():
                return
            result = await loop.run_in_executor(None, self.screen.off)
            if not result.get("ok"):
                logger.warning("sleep: %s", result.get("message"))
                return
            await asyncio.sleep(GRACE_SECONDS)
            last = await loop.run_in_executor(None, self.screen.idle)
            while await self.is_sleeping():
                await asyncio.sleep(POLL_SECONDS)
                idle = await loop.run_in_executor(None, self.screen.idle)
                if idle + 0.5 < last:             # the idle clock went back: a key or the mouse
                    await self.wake(reason="key")
                    return
                last = idle
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("sleep: watching for a key press failed")

    # ==================================================================
    async def _while_you_were_out(self, slept_at: Optional[str]) -> Dict[str, Any]:
        if not slept_at:
            return {}
        completed = await self.db.fetch_all(
            "SELECT name, status FROM tasks WHERE finished_at > ? ORDER BY finished_at DESC LIMIT 10",
            (slept_at,),
        )
        notifications = await self.db.fetch_all(
            "SELECT title, priority FROM notifications WHERE ts > ? AND dismissed = 0"
            " ORDER BY ts DESC LIMIT 20",
            (slept_at,),
        )
        events = await self.db.fetch_all(
            "SELECT title, start_at FROM calendar_events WHERE start_at >= ? ORDER BY start_at LIMIT 3",
            (now_iso(),),
        )
        slept = parse_iso(slept_at)
        duration = (utcnow() - slept).total_seconds() if slept else 0

        return {
            "asleep_for": humanize_duration(duration),
            "asleep_seconds": int(duration),
            "tasks_finished": [dict(t) for t in completed],
            "notifications": [dict(n) for n in notifications],
            "next_events": [dict(e) for e in events],
            "critical_count": sum(1 for n in notifications if n["priority"] == "critical"),
        }

    def _greeting(self, summary: Dict[str, Any], follow_up: str = "") -> str:
        """2.2: hello like a person -- what's next today, how something they mentioned went -- instead of
        "Good evening, I'm back online." """
        from ..core.util import clock

        hour = utcnow().astimezone().hour
        part = "Morning" if 5 <= hour < 12 else "Afternoon" if 12 <= hour < 18 else "Evening"
        owner = self.settings.OWNER_NAME
        line = f"{part}, {owner}!" if owner else f"{part}!"

        pieces: List[str] = []
        events = summary.get("next_events") or []
        if events:
            start = parse_iso(events[0].get("start_at"))
            today = utcnow().astimezone().date()
            if start is not None and start.astimezone().date() == today:
                pieces.append(f"Next up: {events[0]['title']} at {clock(start.astimezone())}.")
            elif start is not None and start.astimezone().date() == today + timedelta(days=1):
                pieces.append(f"Tomorrow starts with {events[0]['title']} at {clock(start.astimezone())}.")
        finished = summary.get("tasks_finished") or []
        if finished:
            pieces.append(f"{len(finished)} task{'s' if len(finished) != 1 else ''} finished while you were away.")
        notifications = summary.get("notifications") or []
        critical = summary.get("critical_count", 0)
        if critical:
            pieces.append(f"{critical} important notification{'s' if critical != 1 else ''} to look at.")
        elif notifications:
            pieces.append(f"{len(notifications)} new notification{'s' if len(notifications) != 1 else ''}.")
        if follow_up:
            pieces.append(follow_up)
        if not pieces:
            pieces.append("Nothing new while you were away.")
        return " ".join([line, *pieces])

    # ==================================================================
    async def status(self) -> Dict[str, Any]:
        sleeping = await self.is_sleeping()
        return {
            "sleeping": sleeping,
            "since": await self.settings_store.get("slept_at", None) if sleeping else None,
            "state": self.orchestrator.state if self.orchestrator else "unknown",
            "mode": await self.settings_store.get("active_mode", "normal"),
        }
