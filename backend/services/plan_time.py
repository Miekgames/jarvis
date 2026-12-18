"""Plan my evening (2.2): a job done, not a plan described.

From the owner: JARVIS should be a doer -- "plan my evening" checks the
calendar, the weather and the reminders, then sets the reminders, picks
sensible defaults and says which, and ends with a short summary.

What it does for a stretch of time ("this evening", "tonight", "my day",
"tomorrow", "this morning", "this afternoon"):

1. Looks: what's on the calendar, which reminders already fall in it, the
   weather (rain chance), and the open to-dos from the second brain.
2. Acts -- only where it helps, and never twice:
   * a "leave for X" reminder before each event that has a place, 30 minutes
     ahead by default (the calendar already announces the event itself, so
     no reminder for the event as such), with "take an umbrella" when rain
     is likely;
   * one reminder at the start of the longest free gap, for the top to-do.
3. Says it in a few lines: what's on, the weather, what it set, what was
   already set, and the default it picked (so it can be changed).

Reminders are easy to undo ("cancel the leave reminder"), so it doesn't ask
first; nothing here sends, spends or deletes anything.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import clock, clock_span, parse_iso

LEAD_MINUTES = 30            # to get somewhere, unless said otherwise
MIN_GAP_MINUTES = 45         # a gap worth putting a to-do in
RAINY = 50                   # % chance that earns an umbrella

_WHICH = re.compile(r"\b(?P<which>evening|tonight|night|morning|afternoon|day|today|tomorrow)\b", re.I)
PLAN_SAID = re.compile(
    r"(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+|help\s+me\s+)?"
    r"(?:plan|organi[sz]e|sort\s+out|set\s+up)\s+(?:out\s+)?(?:my|the|for)\s+"
    r"(?P<which>evening|night|morning|afternoon|day|tomorrow)(?:\s+(?:for\s+me|please))?"
    r"|(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+|help\s+me\s+)?"
    r"plan\s+(?:out\s+)?(?P<which2>tonight|today|tomorrow)(?:\s+(?:for\s+me|please))?"
    r"|(?:(?:hey\s+)?jarvis[,:]?\s+)?plan\s+(?:out\s+)?(?:my|the)\s+(?P<which3>day|evening|morning|afternoon)\s+"
    r"(?:for\s+)?tomorrow", re.I)


@dataclass
class Window:
    start: datetime
    end: datetime
    label: str              # "this evening", "tomorrow"
    day_word: str           # "today" / "tomorrow", for the reminders


def plan_said(message: str) -> Optional[str]:
    """"plan my evening" -> "evening"; "plan tomorrow" -> "tomorrow". None: not this."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    found = PLAN_SAID.fullmatch(said)
    if found is None:
        return None
    if found.group("which3"):
        return "tomorrow"
    which = (found.group("which") or found.group("which2") or "day").lower()
    return {"night": "evening", "tonight": "evening", "today": "day"}.get(which, which)


def window(which: str, now: datetime) -> Window:
    """The stretch of time asked about, from now (local, naive) -- never in the past."""
    today = now.replace(second=0, microsecond=0)
    at = lambda hour, day=today: day.replace(hour=hour, minute=0)  # noqa: E731
    which = (which or "day").lower()
    if which == "tomorrow":
        day = today + timedelta(days=1)
        return Window(at(7, day), at(22, day), "tomorrow", "tomorrow")
    if which == "morning":
        start, end, label = at(6), at(12), "this morning"
    elif which == "afternoon":
        start, end, label = at(12), at(17, ), "this afternoon"
    elif which == "evening":
        start, end, label = at(17), at(23), "this evening"
    else:
        start, end, label = today, at(23), "the rest of today"
    if end <= today:
        # Asked after it's over: the same stretch tomorrow.
        day = today + timedelta(days=1)
        return Window(start + timedelta(days=1), end + timedelta(days=1),
                      label.replace("this ", "tomorrow ").replace("the rest of today", "tomorrow"), "tomorrow")
    return Window(max(start, today), end, label, "today")


def when_words(moment: datetime, day_word: str) -> str:
    """A time the reminder parser reads the same in 12- or 24-hour mode: "today at 6:30pm"."""
    hour = moment.hour % 12 or 12
    return f"{day_word} at {hour}:{moment.minute:02d}{'am' if moment.hour < 12 else 'pm'}"


def free_gaps(events: List[Tuple[datetime, datetime]], start: datetime, end: datetime) -> List[Tuple[datetime, datetime]]:
    """The stretches with nothing on, longest first."""
    gaps: List[Tuple[datetime, datetime]] = []
    cursor = start
    for begin, finish in sorted(events):
        if begin > cursor:
            gaps.append((cursor, min(begin, end)))
        cursor = max(cursor, finish)
        if cursor >= end:
            break
    if cursor < end:
        gaps.append((cursor, end))
    gaps = [(a, b) for a, b in gaps if (b - a).total_seconds() >= MIN_GAP_MINUTES * 60]
    return sorted(gaps, key=lambda g: (g[1] - g[0]), reverse=True)


def _local(value: Any) -> Optional[datetime]:
    moment = parse_iso(value) if isinstance(value, str) else value
    if moment is None:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2}


async def plan(which: str, *, calendar=None, reminders=None, weather=None, brain=None,
               now: Optional[datetime] = None, lead_minutes: int = LEAD_MINUTES, act: bool = True) -> Dict[str, Any]:
    """Look, set what helps, and say it. Returns {"said", "set", "events", "kept", "weather", "picked"}."""
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    span = window(which, now)
    lines: List[str] = []
    looked: List[str] = []

    # -- look -----------------------------------------------------------------------------------------
    events: List[Dict[str, Any]] = []
    if calendar is not None:
        looked.append("calendar")
        from ..core.util import iso

        start_utc = span.start.astimezone()
        end_utc = span.end.astimezone()
        for event in await calendar.range(iso(start_utc), iso(end_utc)):
            begin, finish = _local(event.get("start_at")), _local(event.get("end_at"))
            if begin is None or event.get("all_day"):
                continue
            events.append({"title": event.get("title") or "Event", "start": begin,
                           "end": finish if finish and finish > begin else begin + timedelta(hours=1),
                           "where": (event.get("location") or "").strip()})
    already: List[Dict[str, Any]] = []
    if reminders is not None:
        looked.append("reminders")
        for item in await reminders.list():
            moment = _local(item.get("next"))
            if moment is not None and span.start <= moment <= span.end:
                already.append({"message": item.get("message") or "", "at": moment})
    rain: Optional[int] = None
    sky = ""
    if weather is not None:
        looked.append("weather")
        try:
            report = await weather.current()
        except Exception:
            report = {"ok": False}
        if report.get("ok"):
            forecast = report.get("forecast") or []
            index = 1 if span.day_word == "tomorrow" and len(forecast) > 1 else 0
            day = forecast[index] if forecast else {}
            rain = day.get("precipitation_chance")
            sky = (day.get("conditions") if span.day_word == "tomorrow" else report.get("conditions")) or ""
    todos: List[str] = []
    if brain is not None:
        try:
            todos = [loop["text"] for loop in await brain.open_loops(limit=5) if loop.get("text")]
        except Exception:
            todos = []

    # -- act ------------------------------------------------------------------------------------------
    rainy = rain is not None and rain >= RAINY
    made: List[Dict[str, Any]] = []
    wanted: List[Tuple[datetime, str]] = []
    for event in events:
        if not event["where"]:
            continue
        leave = event["start"] - timedelta(minutes=lead_minutes)
        if leave <= now + timedelta(minutes=2):
            continue
        message = f"Leave for {event['title']} ({event['where']})" + (" -- take an umbrella" if rainy else "")
        wanted.append((leave, message))
    gaps = free_gaps([(e["start"], e["end"]) for e in events], max(span.start, now + timedelta(minutes=10)), span.end)
    if todos and gaps:
        begin, finish = gaps[0]
        wanted.append((begin, f"Free until {clock(finish)}: a good time for “{todos[0]}”"))

    for moment, message in wanted:
        words = _words(message.split("(")[0])
        if any(abs((r["at"] - moment).total_seconds()) <= 45 * 60 and (_words(r["message"]) & words)
               for r in already):
            continue                                  # already reminded about it
        if not act or reminders is None:
            made.append({"message": message, "at": moment, "id": None})
            continue
        try:
            record = await reminders.add(message, when_words(moment, span.day_word), now=now)
        except Exception as exc:                       # an unreadable time: say so, don't pretend
            lines.append(f"(Couldn't set “{message}”: {exc})")
            continue
        made.append({"message": message, "at": moment, "id": record.get("id")})

    made.sort(key=lambda m: m["at"])

    # -- say it ---------------------------------------------------------------------------------------
    if events:
        shown = "; ".join(
            f"{e['title']} {clock_span(e['start'], e['end'])}" + (f" at {e['where']}" if e["where"] else "")
            for e in events[:4])
        more = f" (+{len(events) - 4} more)" if len(events) > 4 else ""
        lines.insert(0, f"{span.label[0].upper()}{span.label[1:]}: {shown}{more}.")
    else:
        lines.insert(0, f"Nothing on the calendar {span.label}.")
    if gaps and events:
        begin, finish = gaps[0]
        lines.append(f"You're free {clock_span(begin, finish)}.")
    elif not events:
        pass
    if rain is not None or sky:
        weather_line = (sky[:1].upper() + sky[1:]) if sky else "Weather"
        if rain is not None:
            weather_line += f", {rain}% chance of rain" + (" -- bring an umbrella" if rainy else "")
        lines.append(weather_line + ".")
    elif weather is not None:
        lines.append("I couldn't check the weather.")
    if made:
        verb = "I set" if act else "I'd set"
        listed = "; ".join(f"{clock(m['at'])} “{m['message']}”" for m in made)
        lines.append(f"{verb} {len(made)} reminder{'s' if len(made) != 1 else ''}: {listed}.")
    if already:
        kept = "; ".join(f"{clock(r['at'])} {r['message']}" for r in already[:3])
        lines.append(f"Already set: {kept}.")
    if not made and not already and not events:
        lines.append("No reminders needed." if not todos else "Nothing to remind you about yet.")
    picked = []
    if any(m["message"].startswith("Leave for") for m in made):
        picked.append(f"{lead_minutes} minutes to get there")
        lines.append(f"I allowed {lead_minutes} minutes to get there; say “make it 45” or “cancel the leave "
                     "reminder” to change it.")
    return {"said": " ".join(lines), "set": made, "events": events, "kept": already, "rain": rain,
            "looked": looked, "picked": picked, "window": {"label": span.label, "start": span.start.isoformat(),
                                                           "end": span.end.isoformat()}}
