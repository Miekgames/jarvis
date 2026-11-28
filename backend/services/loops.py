"""Loops: anything JARVIS can do, done again and again until told to stop.

"Remind me to drink water every hour", "every morning at 8, summarise my
unread emails", "check if my website is up every 2 hours", "every 30
minutes, check my email and tell me if anything is urgent", "take a
screenshot every 10 minutes until 5pm", "every Friday at 5, send me my week
on Discord". A loop is a repeating job -- anything JARVIS understands when
said, run as if said -- or simply a repeating nudge. It behaves the way a
person would:

  * Frequent loops (every so many minutes or hours) run only during waking
    hours unless told otherwise (8am to 10pm), or the hours given ("between
    9 and 5"). Nobody wants "drink water" at 3am.
  * Quiet while JARVIS is asleep; skipped rounds are counted, not piled up.
  * A job loop says something only when there's something worth saying:
    "check my email and tell me if anything is urgent" stays silent when
    nothing is.
  * It can end by itself: "until 5pm", "for the next 3 hours", "10 times".
  * Paused, resumed and stopped by name: "pause the water loop".
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso, parse_iso, truncate

logger = logging.getLogger("jarvis.loops")

DEFAULT_HOURS = ("08:00", "22:00")
MIN_NOTIFY_S = 5 * 60
MIN_COMMAND_S = 10 * 60
NOTHING = "NOTHING TO REPORT"
QUIET_ASK = (f"\n\n(This is a repeating check. If there's nothing worth telling me this time, reply "
             f"exactly {NOTHING}.)")
_UNIT = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600}
_NUMBER = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10,
           "fifteen": 15, "twenty": 20, "thirty": 30, "forty-five": 45, "forty five": 45, "half an": 0.5,
           "ninety": 90, "twelve": 12, "eight": 8}


def every_said(text: str) -> Optional[int]:
    """'every hour' -> 3600, 'every 45 minutes' -> 2700, 'every half an hour' -> 1800."""
    m = re.search(r"\bevery\s+(?:(\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|eight|ten|twelve|fifteen|twenty|"
                  r"thirty|forty[- ]five|half\s+an|ninety)\s+)?(second|sec|minute|min|hour|hr)s?\b", text or "", re.I)
    if not m:
        return None
    raw = re.sub(r"\s+", " ", (m.group(1) or "1").lower())
    n = float(raw) if re.match(r"\d", raw) else _NUMBER.get(raw, 1)
    return int(n * _UNIT[m.group(2).lower()])


def _clock(word: str, pm_hint: bool = False) -> Optional[str]:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", (word or "").strip().lower())
    if not m:
        return {"noon": "12:00", "midday": "12:00", "midnight": "00:00"}.get((word or "").strip().lower())
    hour, minute, half = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if half == "pm" and hour < 12:
        hour += 12
    elif half == "am" and hour == 12:
        hour = 0
    elif not half and pm_hint and hour < 12:
        hour += 12
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


HOURS_CLAUSE = (r"(?:between|from)\s+\S+(?:\s*[ap]\.?m\.?)?\s+(?:and|to|till|until|-)\s+\S+(?:\s*[ap]\.?m\.?)?"
                r"|(?:during\s+)?work(?:ing)?\s+hours|all\s+day(?:\s+and\s+night)?|around\s+the\s+clock|24/7|day\s+and\s+night")
UNTIL_CLAUSE = (r"until\s+\S+(?:\s*[ap]\.?m\.?)?(?:\s+tomorrow|\s+tonight)?|till\s+\S+(?:\s*[ap]\.?m\.?)?"
                r"|for\s+(?:the\s+next\s+)?(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|eight|ten|twelve|half\s+an)\s+(?:minutes?|mins?|hours?|hrs?|days?)"
                r"|(?:\d+|two|three|four|five|six|seven|eight|nine|ten|twelve|twenty)\s+times(?:\s+in\s+total)?")


def hours_said(text: str) -> Optional[Tuple[str, str]]:
    """'between 9 and 5', 'from 9am to 6pm', 'during work hours', 'all day' -> (start, end) or ('', '')."""
    low = (text or "").lower()
    if re.search(r"\b(?:all\s+day(?:\s+and\s+night)?|around\s+the\s+clock|24/7|day\s+and\s+night|even\s+at\s+night)\b", low):
        return ("", "")
    if re.search(r"\b(?:during\s+)?work(?:ing)?\s+hours\b", low):
        return ("09:00", "17:00")
    m = re.search(r"\b(?:between|from)\s+(\S+(?:\s*[ap]\.?m\.?)?)\s+(?:and|to|till|until|-)\s+(\S+(?:\s*[ap]\.?m\.?)?)", low)
    if not m:
        return None
    start = _clock(m.group(1))
    second = m.group(2).strip()
    end = _clock(second, pm_hint=bool(start) and bool(re.fullmatch(r"\d{1,2}", second)) and int(second) <= int(start[:2]))
    if not start or not end:
        return None
    return (start, end)


def until_said(text: str, now: Optional[datetime] = None) -> Tuple[str, int]:
    """'until 5pm' / 'for the next 3 hours' -> (end time, -1); '10 times' -> ('', 10); nothing -> ('', -1)."""
    now = now or datetime.now()
    low = (text or "").lower()
    m = re.search(r"\b(\d+|two|three|four|five|six|seven|eight|nine|ten|twelve|twenty)\s+times\b", low)
    if m:
        words = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                 "ten": 10, "twelve": 12, "twenty": 20}
        return "", int(m.group(1)) if m.group(1).isdigit() else words[m.group(1)]
    m = re.search(r"\bfor\s+(?:the\s+next\s+)?(\d+(?:\.\d+)?|an?|one|two|three|four|five|six|eight|ten|twelve|half\s+an)\s+"
                  r"(minute|min|hour|hr|day)s?\b", low)
    if m:
        raw = re.sub(r"\s+", " ", m.group(1))
        n = float(raw) if re.match(r"\d", raw) else _NUMBER.get(raw, 1)
        seconds = n * {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}[m.group(2)]
        return (now + timedelta(seconds=seconds)).isoformat(timespec="minutes"), -1
    m = re.search(r"\b(?:until|till)\s+(\S+(?:\s*[ap]\.?m\.?)?)(\s+tomorrow)?", low)
    if m:
        clock = _clock(m.group(1), pm_hint=bool(re.fullmatch(r"\d{1,2}", m.group(1).strip())) and int(m.group(1)) < 8)
        if clock:
            end = now.replace(hour=int(clock[:2]), minute=int(clock[3:]), second=0, microsecond=0)
            if m.group(2) or end <= now:
                end += timedelta(days=1)
            return end.isoformat(timespec="minutes"), -1
    return "", -1


def within(now: datetime, start: str, end: str) -> bool:
    if not start or not end:
        return True
    current = now.strftime("%H:%M")
    if start <= end:
        return start <= current < end
    return current >= start or current < end           # over midnight: 22:00-06:00


def describe_every(seconds: int) -> str:
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return "every hour" if hours == 1 else f"every {hours} hours"
    if seconds >= 3600 and seconds % 1800 == 0:
        return f"every {seconds / 3600:g} hours"
    minutes = round(seconds / 60)
    return "every minute" if minutes == 1 else f"every {minutes} minutes"


def _nice(hhmm: str) -> str:
    hour, minute = int(hhmm[:2]), int(hhmm[3:])
    return f"{hour % 12 or 12}{f':{minute:02d}' if minute else ''}{'am' if hour < 12 else 'pm'}"


_PLAIN = {"check", "if", "is", "up", "my", "the", "a", "an", "to", "and", "or", "of", "for", "me", "tell", "remind",
          "it", "on", "in", "at", "with", "anything", "something", "whether", "any", "are", "there", "do", "get"}


def nickname(what: str) -> str:
    """What to call a loop: its last real word. "drink water" -> "water"."""
    words = [w for w in re.findall(r"[\w.'-]+", (what or "").lower()) if w not in _PLAIN and len(w) > 2]
    return words[-1] if words else (what or "loop").split()[0].lower()


def describe(loop: Dict[str, Any]) -> str:
    when = describe_every(int(loop["every_s"])) if loop.get("every_s") else (loop.get("says") or "on its schedule")
    hours = ""
    if loop.get("every_s"):
        hours = (f", {_nice(loop['start_hhmm'])} to {_nice(loop['end_hhmm'])}" if loop.get("start_hhmm") else ", day and night")
    end = ""
    if loop.get("until_at"):
        try:
            end = f", until {datetime.fromisoformat(loop['until_at']).strftime('%a %H:%M')}"
        except ValueError:
            end = ""
    elif int(loop.get("times_left", -1)) >= 0:
        end = f", {loop['times_left']} more time{'' if loop['times_left'] == 1 else 's'}"
    state = " (paused)" if loop.get("paused") else ""
    verb = "do" if loop["kind"] == "command" else "remind you to"
    return f"{verb} “{loop['what']}” {when}{hours}{end}{state}"


class Loops:
    def __init__(self, db, scheduler, settings_store=None):
        self.db = db
        self.scheduler = scheduler
        self.settings_store = settings_store

    async def create(self, what: str, every_s: int = 0, kind: str = "command", hours: Optional[tuple] = None,
                     cron: str = "", says: str = "", until_at: str = "", times: int = -1) -> Dict[str, Any]:
        what = " ".join((what or "").split()).strip(" .,")
        if len(what) < 2:
            raise ValueError("What should the loop do?")
        kind = "notify" if kind == "notify" else "command"
        if not every_s and not cron:
            raise ValueError("How often? Say “every hour”, “every morning at 8” or similar.")
        if every_s:
            floor = MIN_COMMAND_S if kind == "command" else MIN_NOTIFY_S
            if every_s < floor:
                raise ValueError(f"That's too often: at most {describe_every(floor)} for "
                                 + ("a loop that does a job (each run uses the AI)." if kind == "command" else "a reminder."))
            start, end = hours if hours is not None else DEFAULT_HOURS
        else:
            start, end = hours if hours is not None else ("", "")      # "every morning at 8" says its own time
        loop_id = new_id("loop")
        action = {"kind": "loop", "loop_id": loop_id}
        if every_s:
            schedule = await self.scheduler.create(f"Loop: {truncate(what, 60)}", action, kind="interval",
                                                   interval_seconds=int(every_s), misfire_grace=60)
        else:
            schedule = await self.scheduler.create(f"Loop: {truncate(what, 60)}", action, kind="cron", cron=cron,
                                                   misfire_grace=600)
        await self.db.execute(
            "INSERT INTO loops (id, what, kind, every_s, cron, says, until_at, times_left, start_hhmm, end_hhmm, "
            "schedule_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (loop_id, what, kind, int(every_s or 0), cron, says, until_at, int(times), start, end,
             schedule["id"], now_iso()))
        return {**await self.get(loop_id), "next_run": schedule.get("next_run")}

    async def get(self, loop_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM loops WHERE id = ?", (loop_id,))
        return dict(row) if row else {}

    async def list(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in await self.db.fetch_all("SELECT * FROM loops ORDER BY created_at")]

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        loops = await self.list()
        said = set(re.findall(r"[a-z0-9]+", (words or "").lower())) - {
            "the", "my", "loop", "loops", "reminder", "reminders", "reminding", "me", "to", "about", "a", "that",
            "it", "this", "one", "job", "task"}
        if not said:
            return loops[-1] if loops else None              # "pause it": the newest
        scored = []
        for loop in loops:
            have = set(re.findall(r"[a-z0-9]+", loop["what"].lower()))
            hits = sum(1 for w in said if any(h.startswith(w[:4]) for h in have))
            if hits:
                scored.append((hits / len(said), loop))
        scored.sort(key=lambda s: -s[0])
        if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][1]
        return None

    async def set_paused(self, loop_id: str, paused: bool) -> Dict[str, Any]:
        loop = await self.get(loop_id)
        await self.db.execute("UPDATE loops SET paused = ? WHERE id = ?", (1 if paused else 0, loop_id))
        try:
            await self.scheduler.update(loop["schedule_id"], enabled=not paused)
        except Exception:
            logger.debug("schedule not updated", exc_info=True)
        return await self.get(loop_id)

    async def stop(self, loop_id: str) -> Dict[str, Any]:
        loop = await self.get(loop_id)
        if not loop:
            raise ValueError("There's no such loop.")
        try:
            await self.scheduler.delete(loop["schedule_id"])
        except Exception:
            logger.debug("schedule already gone", exc_info=True)
        await self.db.execute("DELETE FROM loops WHERE id = ?", (loop_id,))
        return loop

    async def due(self, loop_id: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """The loop, if this round should happen; None (and counted, or ended) if not."""
        loop = await self.get(loop_id)
        if not loop or loop["paused"]:
            return None
        now = now or datetime.now()
        if loop["until_at"]:
            try:
                if now >= datetime.fromisoformat(loop["until_at"]):
                    await self.stop(loop_id)                     # its time is up
                    return None
            except ValueError:
                pass
        asleep = bool(self.settings_store is not None and await self.settings_store.get("sleeping", False))
        if asleep or not within(now, loop["start_hhmm"], loop["end_hhmm"]):
            await self.db.execute("UPDATE loops SET skipped = skipped + 1 WHERE id = ?", (loop_id,))
            return None
        await self.db.execute("UPDATE loops SET runs = runs + 1, last_run = ?, "
                              "times_left = CASE WHEN times_left > 0 THEN times_left - 1 ELSE times_left END "
                              "WHERE id = ?", (now_iso(), loop_id))
        loop = await self.get(loop_id)
        if int(loop["times_left"]) == 0:
            await self.stop(loop_id)                             # that was the last one
            loop["last_round"] = True
        return loop
