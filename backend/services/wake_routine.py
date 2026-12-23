"""The wake-up routine (3.0, the owner's list 74): an alarm that wakes the owner with the weather, their day and a
song. "Wake me up at 7", "wake me up at 6:30 on weekdays", "wake me up with Here Comes the Sun", "snooze", "I'm up".

When it rings: the screen wakes (JARVIS's sleep ends and the monitor comes on), the song plays on Spotify if it's
connected -- otherwise the screen plays a soft chime and says why there's no song -- and JARVIS says good morning,
the time, the weather and what's on today, from the PC's speakers. Quiet hours don't apply: it's an alarm.
"Snooze" gives nine more minutes; "I'm up" (or "stop") ends it. Unanswered, it stops by itself after 10 minutes.

It rings only while the PC is on (JARVIS's sleep keeps the PC on with the screen off): shut down, nothing can ring,
and the goodnight routine says so.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from ..core.events import bus

logger = logging.getLogger("jarvis.wake_routine")

SETTING = "wake_alarm"
SNOOZE_MIN = 9
RING_FOR_S = 10 * 60
DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
EVERY_DAY = list(range(7))
WEEKDAYS = [0, 1, 2, 3, 4]
WEEKENDS = [5, 6]

_TIME = re.compile(r"(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?\s*(?P<ap>a\.?\s?m\.?|p\.?\s?m\.?|in\s+the\s+morning|tonight)?", re.I)


_HOURS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10, "eleven": 11, "twelve": 12}
_MINUTES = {"o'clock": 0, "oclock": 0, "fifteen": 15, "thirty": 30, "forty five": 45, "forty-five": 45, "oh five": 5,
            "ten": 10, "twenty": 20, "forty": 40, "fifty": 50}


def _numbers(text: str) -> str:
    """"seven thirty am" -> "7:30 am", "half past six" -> "half past 6"."""
    hours = "|".join(_HOURS)
    minutes = "|".join(sorted((re.escape(m) for m in _MINUTES), key=len, reverse=True))
    found = re.match(rf"^({hours})(?:\s+({minutes}))?\b(.*)$", text)
    if found:
        minute = _MINUTES.get(found.group(2) or "o'clock", 0)
        return f"{_HOURS[found.group(1)]}:{minute:02d}{found.group(3)}"
    return re.sub(rf"\b(half|quarter)\s+past\s+({hours})\b", lambda m: f"{m.group(1)} past {_HOURS[m.group(2)]}", text)


def parse_time(words: str) -> Optional[str]:
    """"7", "7am", "6:30", "6.45 pm", "noon", "seven thirty", "half past six" -> "HH:MM" (a bare hour under 12 is
    the morning)."""
    text = _numbers(" ".join((words or "").lower().replace("’", "'").split()))
    if text in ("noon", "midday"):
        return "12:00"
    half = re.fullmatch(r"(half|quarter)\s+past\s+(\d{1,2})", text)
    if half:
        hour = int(half.group(2))
        return f"{hour % 24:02d}:{30 if half.group(1) == 'half' else 15:02d}" if hour < 24 else None
    found = _TIME.fullmatch(text)
    if not found:
        return None
    hour, minute = int(found.group("h")), int(found.group("m") or 0)
    if hour > 23 or minute > 59:
        return None
    ap = (found.group("ap") or "").replace(".", "").replace(" ", "")
    if ap.startswith("pm") or ap == "tonight":
        hour = hour + 12 if hour < 12 else hour
    elif ap.startswith("am") or ap == "inthemorning":
        hour = 0 if hour == 12 else hour
    return f"{hour:02d}:{minute:02d}"


def parse_days(words: str) -> Optional[List[int]]:
    """"every day", "weekdays", "on weekends", "mondays and thursdays" -> day numbers (Monday 0), or None."""
    text = (words or "").lower()
    if re.search(r"\b(?:every\s*day|daily|each\s+day|every\s+morning)\b", text):
        return EVERY_DAY
    if re.search(r"\bweek\s*days?\b|\bmonday\s+(?:to|through|-)\s+friday\b", text):
        return WEEKDAYS
    if re.search(r"\bweek\s*ends?\b", text):
        return WEEKENDS
    days = [i for i, name in enumerate(DAY_NAMES) if re.search(rf"\b{name}s?\b", text)]
    return days or None


def _clock(hhmm: str) -> str:
    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime(2000, 1, 1, hour, minute).strftime("%I:%M %p").lstrip("0")


def days_words(days: List[int]) -> str:
    days = sorted(set(days))
    if days == EVERY_DAY:
        return "every day"
    if days == WEEKDAYS:
        return "on weekdays"
    if days == WEEKENDS:
        return "at weekends"
    names = [DAY_NAMES[d].capitalize() + "s" for d in days]
    return "on " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0])


def next_ring(alarm: Dict[str, Any], now: datetime) -> Optional[datetime]:
    if not alarm.get("on") or not alarm.get("time"):
        return None
    hour, minute = (int(x) for x in alarm["time"].split(":"))
    if alarm.get("once"):
        when = datetime.combine(date.fromisoformat(alarm["once"]), datetime.min.time()).replace(
            hour=hour, minute=minute, tzinfo=now.tzinfo)
        return when if when > now - timedelta(minutes=1) else None
    days = alarm.get("days") or EVERY_DAY
    for ahead in range(0, 8):
        day = (now + timedelta(days=ahead)).date()
        if day.weekday() not in days:
            continue
        when = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute, tzinfo=now.tzinfo)
        if when > now:
            return when
    return None


def describe(alarm: Dict[str, Any], now: datetime) -> str:
    when = next_ring(alarm, now)
    if when is None:
        return "No wake-up alarm is set."
    if alarm.get("once"):
        day = "today" if when.date() == now.date() else "tomorrow" if when.date() == now.date() + timedelta(days=1) \
            else when.strftime("%A")
        line = f"{_clock(alarm['time'])} {day}"
    else:
        line = f"{_clock(alarm['time'])} {days_words(alarm.get('days') or EVERY_DAY)}"
    song = f", with {alarm['song']}" if alarm.get("song") else ""
    return f"Your wake-up alarm is set for {line}{song}."


class WakeRoutine:
    def __init__(self, settings_store: Any, services: Any, clock: Callable[[], datetime] = None):
        self.settings_store = settings_store
        self.services = services
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.ringing: Optional[Dict[str, Any]] = None
        self.snoozed_until: Optional[datetime] = None
        self._fired: str = ""
        self._task: Optional[asyncio.Task] = None

    def _get(self, name: str) -> Any:
        getter = getattr(self.services, "get", None)
        return getter(name) if getter else None

    # -- the setting ------------------------------------------------------
    async def alarm(self) -> Dict[str, Any]:
        stored = await self.settings_store.get(SETTING, None)
        return dict(stored) if isinstance(stored, dict) else {"on": False, "time": "", "days": [], "once": "", "song": ""}

    async def set(self, time_hhmm: str, days: Optional[List[int]] = None, song: Optional[str] = None) -> Dict[str, Any]:
        now = self.clock()
        alarm = await self.alarm()
        alarm.update({"on": True, "time": time_hhmm})
        if days:
            alarm.update({"days": sorted(set(days)), "once": ""})
        else:
            hour, minute = (int(x) for x in time_hhmm.split(":"))
            today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            alarm.update({"once": (today if today > now else today + timedelta(days=1)).date().isoformat()})
        if song is not None:
            alarm["song"] = song.strip()[:120]
        await self.settings_store.set(SETTING, alarm, actor="wake_routine")
        return alarm

    async def set_song(self, song: str) -> Dict[str, Any]:
        alarm = await self.alarm()
        alarm["song"] = (song or "").strip()[:120]
        await self.settings_store.set(SETTING, alarm, actor="wake_routine")
        return alarm

    async def off(self) -> Dict[str, Any]:
        alarm = await self.alarm()
        alarm["on"] = False
        await self.settings_store.set(SETTING, alarm, actor="wake_routine")
        return alarm

    async def status(self) -> str:
        return describe(await self.alarm(), self.clock())

    # -- ringing ------------------------------------------------------------
    async def tick(self) -> bool:
        """Rings when it's time (called every 15 seconds). True if it rang."""
        now = self.clock()
        if self.ringing is not None:
            if (now - self.ringing["since"]).total_seconds() > RING_FOR_S:
                await self.stop(why="unanswered")
            return False
        if self.snoozed_until is not None:
            if now >= self.snoozed_until:
                self.snoozed_until = None
                await self.ring(now, again=True)
                return True
            return False
        alarm = await self.alarm()
        when = next_ring(alarm, now - timedelta(minutes=2))       # a busy moment can't skip it
        key = when.isoformat() if when else ""
        if when is None or key == self._fired or not (when <= now < when + timedelta(minutes=2)):
            return False
        self._fired = key
        if alarm.get("once"):
            alarm["on"] = False                   # a one-off rings once
            await self.settings_store.set(SETTING, alarm, actor="wake_routine")
        await self.ring(now)
        return True

    async def morning_lines(self, now: datetime) -> List[str]:
        lines = [f"Good morning. It's {now.strftime('%I:%M').lstrip('0')}."]
        weather = self._get("weather")
        if weather is not None:
            try:
                found = await weather.current()
                if found.get("ok"):
                    today = (found.get("forecast") or [{}])[0]
                    high = f", up to {round(today['high'])}{found.get('unit', '')}" if today.get("high") is not None else ""
                    lines.append(f"It's {round(found['temperature'])}{found.get('unit', '')} and "
                                 f"{found.get('conditions', '')} out{high}.")
            except Exception:
                logger.debug("no weather for the alarm", exc_info=True)
        calendar = self._get("calendar")
        if calendar is not None:
            try:
                events = await calendar.today()
                if events:
                    first = events[0]
                    title = first.get("title") or first.get("summary") or "something"
                    lines.append(f"You've got {len(events)} thing{'s' if len(events) != 1 else ''} today, starting "
                                 f"with {title}." if len(events) > 1 else f"Today you've got {title}.")
                else:
                    lines.append("Nothing's on your calendar today.")
            except Exception:
                logger.debug("no calendar for the alarm", exc_info=True)
        return lines

    async def _song(self, alarm: Dict[str, Any]) -> Dict[str, Any]:
        spotify = self._get("spotify")
        wanted = alarm.get("song") or ""
        if not wanted:
            return {"playing": False, "why": "No song is set: say “wake me up with” and a song."}
        if spotify is None or not await spotify.connected():
            return {"playing": False, "why": "Spotify isn't connected, so the chime plays instead of your song."}
        try:
            uri = wanted
            if not wanted.startswith("spotify:"):
                found = (await spotify.search(wanted, "track")).get("track") or []
                if not found:
                    return {"playing": False, "why": f"Spotify didn't find {wanted}."}
                uri = found[0].get("uri", "")
            await spotify.play_uris([uri])
            return {"playing": True, "song": wanted}
        except Exception as exc:
            return {"playing": False, "why": f"Spotify couldn't play it ({exc})."}

    async def ring(self, now: Optional[datetime] = None, again: bool = False) -> Dict[str, Any]:
        now = now or self.clock()
        presence = self._get("presence")
        if presence is not None:
            try:
                await presence.wake(reason="alarm", greeting=False)
            except Exception:
                logger.debug("couldn't wake the screen for the alarm", exc_info=True)
        alarm = await self.alarm()
        song = await self._song(alarm)
        lines = await self.morning_lines(now)
        self.ringing = {"since": now, "lines": lines, "song": song, "snoozed": again}
        speaker = self._get("pc_speaker")
        spoken = speaker is not None and bool(getattr(speaker, "enabled", False))
        bus.publish("wake.ring", {"time": now.strftime("%I:%M %p").lstrip("0"), "lines": lines, "song": song,
                                  "chime": not song.get("playing"), "snooze_min": SNOOZE_MIN,
                                  "spoken": spoken}, source="wake_routine")   # else the screen reads them out
        if spoken:
            try:
                await speaker.say(" ".join(lines))
            except Exception:
                logger.debug("couldn't say good morning", exc_info=True)
        return self.ringing

    async def snooze(self) -> Optional[datetime]:
        if self.ringing is None:
            return None
        self.ringing = None
        self.snoozed_until = self.clock() + timedelta(minutes=SNOOZE_MIN)
        bus.publish("wake.stop", {"snoozed_until": self.snoozed_until.strftime("%I:%M %p").lstrip("0")},
                    source="wake_routine")
        return self.snoozed_until

    async def stop(self, why: str = "up") -> bool:
        was = self.ringing is not None or self.snoozed_until is not None
        self.ringing = None
        self.snoozed_until = None
        if was:
            bus.publish("wake.stop", {"why": why}, source="wake_routine")
        return was

    # -- the loop -------------------------------------------------------------
    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("the wake-up alarm check failed")
            await asyncio.sleep(15)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(), name="wake-routine")


__all__ = ["WakeRoutine", "parse_time", "parse_days", "describe", "next_ring", "days_words", "SNOOZE_MIN"]
