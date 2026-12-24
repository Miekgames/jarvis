"""Restarting the PC once a night: "restart my pc every night at 12 am".

At the time set (12 AM unless changed), JARVIS restarts Windows with two
minutes' warning ("cancel shutdown" stops it), but only when:

  * nobody has touched the PC for 10 minutes, or JARVIS is in sleep mode;
  * JARVIS isn't in the middle of a job;
  * the restart permission (system.power) is still on.

Until then it waits; three hours after the time set, it gives that night up.

It restarts with `shutdown /g` (systemmon/control.py). When Windows' "Use my
sign-in info to automatically finish setting up after an update" is on, that
signs the owner back in afterwards, locked, so JARVIS starts again with nobody
at the PC; when it's off, JARVIS starts at the next sign-in. Sleep mode is
remembered across the restart (services/presence.py, resume).
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, time as clock, timedelta
from typing import Any, Callable, Dict, Optional

from ..core.util import clock as say_clock

logger = logging.getLogger("jarvis.night_restart")

SETTING = "night_restart"
STATE = "night_restart_state"          # {"last": the night's date, "restarted_at": ISO, "skip": a night's date}
DEFAULTS: Dict[str, Any] = {"on": False, "at": "00:00"}
IDLE_NEEDED = 10 * 60
GIVE_UP_AFTER = timedelta(hours=3)
WARNING_SECONDS = 120
CHECK_EVERY = 30
NOTE = ("JARVIS: the nightly restart is in 2 minutes. Tell JARVIS \"cancel shutdown\", "
        "or run shutdown /a, to stop it.")
TURN_ON_SIGN_IN = ("Settings > Accounts > Sign-in options: turn on \"Use my sign-in info to "
                   "automatically finish setting up after an update\"")


# -- times ------------------------------------------------------------------------------------
def clock_of(value: str) -> clock:
    hours, minutes = (value or DEFAULTS["at"]).split(":")
    return clock(int(hours), int(minutes))


def say_time(value: str) -> str:
    """"00:00" -> "12 AM", "01:30" -> "1:30 AM", "23:00" -> "11 PM"."""
    at = clock_of(value)
    hour = at.hour % 12 or 12
    return f"{hour}{f':{at.minute:02d}' if at.minute else ''} {'AM' if at.hour < 12 else 'PM'}"


def parse_time(text: str) -> Optional[str]:
    """A time as said for a night restart -> "HH:MM", or None.

    "12 am", "midnight", "1:30 am", "3 in the morning", "11 at night", "00:30".
    Without AM or PM it's the night: 12 is midnight, 1 to 6 the early morning,
    7 to 11 the evening."""
    said = " ".join((text or "").lower().replace(".", "").split())
    if not said:
        return None
    if re.search(r"\bmidnight\b", said):
        return "00:00"
    if re.search(r"\bnoon\b|\bmidday\b", said):
        return "12:00"
    m = re.search(r"\b(\d{1,2})(?::|\s?h\s?)?(\d{2})?\s*(am|pm|a\s?m|p\s?m)?\b"
                  r"(?:\s+(in\s+the\s+morning|at\s+night|tonight|in\s+the\s+evening))?", said)
    if m is None:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    half = (m.group(3) or "").replace(" ", "")
    part = m.group(4) or ""
    if hour > 23 or minute > 59:
        return None
    if half == "am" or "morning" in part:
        hour = 0 if hour == 12 else hour
    elif half == "pm" or "evening" in part:
        hour = hour if hour == 12 or hour > 12 else hour + 12
    elif "night" in part:
        hour = 0 if hour == 12 else (hour + 12 if 7 <= hour <= 11 else hour)
    elif m.group(2) is None or hour <= 12:
        if hour == 12:
            hour = 0
        elif 7 <= hour <= 11 and m.group(2) is None:
            hour += 12
    if hour > 23:
        return None
    return f"{hour:02d}:{minute:02d}"


def night_of(at: str, now: datetime) -> datetime:
    """The latest time this restart was due, at or before now."""
    due = datetime.combine(now.date(), clock_of(at))
    return due if due <= now else due - timedelta(days=1)


# -- the service ------------------------------------------------------------------------------
class NightRestart:
    def __init__(self, settings_store, *, activity=None, audit=None, permissions=None, presence=None,
                 tasks=None, restart: Optional[Callable[[int, str], Dict[str, Any]]] = None,
                 idle: Optional[Callable[[], float]] = None, signs_in: Optional[Callable[[], Optional[bool]]] = None,
                 booted: Optional[Callable[[], Optional[datetime]]] = None):
        self.settings_store = settings_store
        self.activity = activity
        self.audit = audit
        self.permissions = permissions
        self.presence = presence
        self.tasks = tasks
        self.restart = restart                 # (delay_seconds, note) -> {"ok", "message"}: control.restart_signed_in
        self.idle = idle                       # () -> seconds since the last key or mouse move
        self.signs_in = signs_in               # () -> True / False / None: control.signs_back_in
        self.booted = booted                   # () -> when Windows last started (psutil.boot_time)
        self._task: Optional[asyncio.Task] = None
        self.waiting = ""                      # why tonight's restart is waiting, for "when does my pc restart?"

    def start(self) -> None:
        if self._task is None and self.restart is not None:
            self._task = asyncio.create_task(self._loop(), name="night-restart")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        await self.came_back()
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("night restart check failed")
            await asyncio.sleep(CHECK_EVERY)

    # -- settings ---------------------------------------------------------------------------
    async def settings(self) -> Dict[str, Any]:
        stored = await self.settings_store.get(SETTING, {}) or {}
        return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}

    async def change(self, on: Optional[bool] = None, at: Optional[str] = None) -> Dict[str, Any]:
        clean: Dict[str, Any] = {}
        if at is not None and str(at).strip():
            parsed = at if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(at)) else parse_time(str(at))
            if parsed is None:
                raise ValueError(f"“{at}” isn't a time I can use. Try “12 AM” or “1:30 AM”.")
            clean["at"] = parsed
        if on is not None:
            clean["on"] = bool(on)
        if clean:
            await self.settings_store.patch(SETTING, clean, actor="user")
            if self.audit is not None:
                await self.audit.record("night_restart.changed", subject="night restart", detail=clean)
            # Set during tonight's window: tonight counts, it isn't a restart a minute from now.
            if clean.get("on") or "at" in clean:
                await self._mark(night_of((await self.settings())["at"], datetime.now()).date().isoformat(),
                                 keep_restarted=True)
        return await self.settings()

    async def _state(self) -> Dict[str, Any]:
        return dict(await self.settings_store.get(STATE, {}) or {})

    def _upcoming(self, at: str, state: Dict[str, Any], now: datetime) -> datetime:
        """The next restart that hasn't happened (or been given up on) yet."""
        due = night_of(at, now)
        done = state.get("last") == due.date().isoformat() or now - due >= GIVE_UP_AFTER
        return due + timedelta(days=1) if done else due

    async def skip_next(self, skip: bool = True, now: Optional[datetime] = None) -> datetime:
        """3.0 (the owner, 2026-12-23: "cancel the reset tonight"): skip only the next one; later nights are as
        set. Kept apart from "last", which tick() rewrites. Returns the night skipped (or not any more)."""
        now = now or datetime.now()
        state = await self._state()
        upcoming = self._upcoming((await self.settings())["at"], state, now)
        if skip:
            state["skip"] = upcoming.date().isoformat()
        elif state.get("skip") == upcoming.date().isoformat():
            state.pop("skip", None)
        await self.settings_store.set(STATE, state, actor="user")
        if self.audit is not None:
            await self.audit.record("night_restart.skip" if skip else "night_restart.unskip", subject="night restart",
                                    detail={"night": upcoming.date().isoformat()})
        return upcoming

    async def _mark(self, night: str, restarted_at: str = "", keep_restarted: bool = False) -> None:
        state = await self._state()
        state["last"] = night
        if not keep_restarted:
            state["restarted_at"] = restarted_at
        await self.settings_store.set(STATE, state, actor="night_restart")

    # -- the night ---------------------------------------------------------------------------
    async def tick(self, now: Optional[datetime] = None) -> str:
        """What happened: "off", "done", "not yet", "too late", "waiting", "restarting" or "failed"."""
        now = now or datetime.now()
        settings = await self.settings()
        if not settings["on"]:
            self.waiting = ""
            return "off"
        due = night_of(settings["at"], now)
        night = due.date().isoformat()
        state = await self._state()
        if state.get("last") == night:
            self.waiting = ""
            return "done"
        if state.get("skip") == night:                       # "skip tonight's restart": this night only
            await self._mark(night)
            self.waiting = ""
            if self.activity is not None:
                await self.activity.record("Skipped tonight's restart, as you asked. Tomorrow night's is as set.",
                                           source="night_restart")
            return "skipped"
        if now - due >= GIVE_UP_AFTER:
            await self._mark(night)
            self.waiting = ""
            if self._why and self.activity is not None:      # it waited all night (not: JARVIS wasn't running)
                await self.activity.record(f"Skipped the nightly restart: {self._why} until "
                                           f"{say_clock(due + GIVE_UP_AFTER)}.", source="night_restart")
            self._why = ""
            return "too late"
        why = await self._why_not()
        if why:
            self._why = why
            self.waiting = why
            return "waiting"
        await self._mark(night, restarted_at=now.isoformat(timespec="seconds"))
        self.waiting = ""
        result = await asyncio.get_running_loop().run_in_executor(None, self.restart, WARNING_SECONDS, NOTE)
        if self.audit is not None:
            await self.audit.record("night_restart.restart", subject="this PC", result="ok" if result.get("ok") else "failed",
                                    detail={"at": settings["at"], "message": result.get("message", "")})
        if self.activity is not None:
            await self.activity.record(
                "Nightly restart: Windows restarts in 2 minutes." if result.get("ok")
                else f"The nightly restart didn't happen: {result.get('message', '')}", source="night_restart")
        logger.info("night restart: %s", result.get("message"))
        return "restarting" if result.get("ok") else "failed"

    _why = ""

    async def _why_not(self) -> str:
        if self.permissions is not None and not self.permissions.allowed("system.power"):
            return "restarting the PC isn't allowed (Power control is off in Security)"
        sleeping = False
        if self.presence is not None:
            try:
                sleeping = await self.presence.is_sleeping()
            except Exception:
                sleeping = False
        if not sleeping and self.idle is not None:
            idle = await asyncio.get_running_loop().run_in_executor(None, self.idle)
            if idle < IDLE_NEEDED:
                return "the PC is in use"
        if self.tasks is not None:
            try:
                running = int(((await self.tasks.stats()).get("counts") or {}).get("running", 0))
            except Exception:
                running = 0
            if running:
                return f"JARVIS is in the middle of {running} job{'s' if running != 1 else ''}"
        return ""

    async def came_back(self) -> bool:
        """At start-up, after a restart of ours: a line in the activity log, the proof it worked."""
        restarted = (await self._state()).get("restarted_at") or ""
        try:
            when = datetime.fromisoformat(restarted)
        except ValueError:
            return False
        away = datetime.now() - when
        if not timedelta(0) <= away <= timedelta(minutes=45):
            return False
        booted = self.booted() if self.booted is not None else None
        if booted is not None and booted < when:
            return False                       # the restart was cancelled; JARVIS restarted on its own
        state = await self._state()
        state["restarted_at"] = ""
        state["back_at"] = datetime.now().isoformat(timespec="seconds")
        await self.settings_store.set(STATE, state, actor="night_restart")
        if self.activity is not None:
            await self.activity.record(f"Back after the nightly restart ({max(1, int(away.total_seconds() // 60))} "
                                       f"minutes).", source="night_restart")
        return True

    # -- saying it ---------------------------------------------------------------------------
    async def status(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        now = now or datetime.now()
        settings = await self.settings()
        state = await self._state()
        upcoming = self._upcoming(settings["at"], state, now)
        skipped = state.get("skip") == upcoming.date().isoformat()
        signs_in = None
        if self.signs_in is not None:
            signs_in = await asyncio.get_running_loop().run_in_executor(None, self.signs_in)
        return {**settings, "say": say_time(settings["at"]), "next": upcoming.isoformat(timespec="minutes"),
                "waiting": self.waiting if settings["on"] else "", "signs_in": signs_in, "skipped": skipped,
                "back_at": state.get("back_at", ""), "turn_on_sign_in": TURN_ON_SIGN_IN}

    async def describe(self) -> str:
        status = await self.status()
        if not status["on"]:
            return "The nightly restart is off."
        line = f"Your PC restarts every night at {status['say']}, once nobody's used it for 10 minutes."
        if status.get("skipped"):
            line += " The next one is skipped, as you asked; the night after is as usual."
        if status["waiting"]:
            line += f" Tonight's is waiting: {status['waiting']}."
        if status["signs_in"] is False:
            line += (" Windows won't sign you back in afterwards, so I'll start again when you sign in. "
                     f"To change that: {TURN_ON_SIGN_IN}.")
        elif status["signs_in"] is None:
            line += (" If Windows doesn't sign you back in afterwards, I'll start again when you sign in. "
                     f"To make sure it does: {TURN_ON_SIGN_IN}.")
        return line
