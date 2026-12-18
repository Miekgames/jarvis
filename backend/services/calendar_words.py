"""Reading calendar requests the way people say them, on this PC (no model arithmetic):

  "dentist on Friday at 3pm", "lunch with Sam at Nando's tomorrow at 1 for 90 minutes",
  "football every Tuesday and Thursday at 7pm until June", "holiday from the 24th to the 28th",
  "Mum's birthday on 12 June every year", "team call 2-3pm on the 14th with a reminder an hour before",

and the days a question is about: "today", "tomorrow", "Friday", "this weekend", "next week", "the 14th".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Tuple

from . import calendar_repeat, event_dates

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_SHORT_DAYS = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
_EVENING = re.compile(r"\b(?:dinner|supper|drinks?|party|tonight|evening|night|football|game|match|concert|gig|"
                      r"movie|film|show|date|pub|bar|club|training|practice|rehearsal)\b", re.I)
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10, "fifteen": 15,
            "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "ninety": 90, "half an": 0.5}
_UNIT_MIN = {"minute": 1, "min": 1, "mins": 1, "hour": 60, "hr": 60, "hrs": 60, "day": 1440, "week": 10080}

# Where the name stops and the when begins.
_WHEN_START = re.compile(
    r"\s+(?=(?:on|at|every|each|from|tomorrow|today|tonight|yesterday|last|this|next|in\s+\d|in\s+(?:a|an|two|three)\s+(?:day|week)|"
    r"for\s+(?:\d|an?\b|half|one|two|three|ninety)|with\s+(?:a|an|no)\s+(?:reminder|alert|alarm|notification)|"
    r"remind\s+me|alert\s+me|until|till|daily|weekly|monthly|yearly|annually|fortnightly|weekdays|weekends|"
    r"all\s+day|between|starting|the\s+(?:\d{1,2}(?:st|nd|rd|th)|day\s+after)|"
    r"the\s+(?:first|second|third|fourth|last|1st|2nd|3rd|4th)\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*-\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)|(?:" + "|".join(WEEKDAYS) + r")\b|"
    r"\d{1,2}(?::\d{2})?\s*(?:-|to|till|until)\s*\d{1,2}(?::\d{2})?(?=\s+(?:every|each|on|tomorrow|today|tonight|this|next|daily|"
    r"weekdays?|weekends?|mondays?|tuesdays?|wednesdays?|thursdays?|fridays?|saturdays?|sundays?)\b|\s*$)|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d|\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|"
    r"\d{1,2}/\d{1,2}\b|\d{4}-\d{2}-\d{2})\b)", re.I)


@dataclass
class NewEvent:
    title: str
    start: datetime                       # where the PC is; midnight for a whole day
    end: datetime
    all_day: bool = False
    repeat: Optional[Dict[str, Any]] = None
    alert: Optional[int] = None
    location: str = ""
    assumed: List[str] = field(default_factory=list)

    def args(self) -> Dict[str, Any]:
        from ..core.util import iso

        return {"title": self.title, "start_at": self.start.date().isoformat() if self.all_day else iso(self.start),
                # A plain-date end is the day after the last one, as calendar files write it.
                "end_at": self.end.date().isoformat() if self.all_day else iso(self.end),
                "all_day": self.all_day, "repeat": self.repeat, "alert": self.alert, "location": self.location}


def _tidy(text: str) -> str:
    return " ".join((text or "").replace("’", "'").replace("–", "-").replace("—", "-").split())


def _ordinal_day(text: str, today: date) -> Optional[date]:
    """"the 14th" / "on the 3rd": the next time that day of the month comes round (today counts)."""
    m = re.search(r"\b(?:on\s+)?the\s+(\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?:of\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))",
                  text, re.I)
    if not m:
        return None
    day = int(m.group(1))
    year, month = today.year, today.month
    for _ in range(13):
        try:
            found = date(year, month, day)
            if found >= today:
                return found
        except ValueError:
            pass
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return None


def _numeric_day(text: str, today: date, day_first: bool) -> Optional[date]:
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", text)
    if not m:
        return None
    a, b = int(m.group(1)), int(m.group(2))
    day, month = (a, b) if day_first or a > 12 else (b, a)
    year = int(m.group(3)) if m.group(3) else today.year
    year += 2000 if year < 100 else 0
    try:
        found = date(year, month, day)
    except ValueError:
        return None
    if not m.group(3) and found < today:
        found = found.replace(year=found.year + 1)
    return found


def _weekday(text: str, today: date) -> Optional[date]:
    """A weekday named on its own ("Friday"): the next one, today included."""
    for n, name in enumerate(WEEKDAYS):
        if re.search(rf"\b{name}\b", text, re.I):
            return today + timedelta(days=(n - today.weekday()) % 7)
    for short, n in _SHORT_DAYS.items():
        if re.search(rf"\b{short}\b", text, re.I):
            return today + timedelta(days=(n - today.weekday()) % 7)
    return None


def day_in(text: str, today: date, day_first: bool = False) -> Optional[date]:
    said = _tidy(text).lower()
    if re.search(r"\btoday\b|\btonight\b|\bthis\s+(?:morning|afternoon|evening)\b", said):
        return today
    if re.search(r"\byesterday\b", said):
        return today - timedelta(days=1)
    found = event_dates.date_in_words(said, today, day_first=day_first)
    if found is not None:
        return found
    return _ordinal_day(said, today) or _numeric_day(said, today, day_first) or _weekday(said, today)


def _hour_guess(hour: int, minute: int, text: str) -> Tuple[time, str]:
    """"at 7": a time with no am or pm. The same guess reminders make (event_dates.likely_hour), plus the
    calendar's own clue: dinner, a game or a party is in the evening. A coin flip is said back."""
    shown = f"{hour}:{minute:02d}" if minute else f"{hour}"
    if hour == 0 or hour > 12:
        return time(hour % 24, minute), ""
    guess, either = event_dates.likely_hour(hour, evening=bool(_EVENING.search(text)))
    if not either:
        return time(guess, minute), ""
    if guess >= 12:
        return time(guess, minute), f"in the evening (say “{shown}am” if you meant the morning)"
    return time(guess, minute), f"in the morning (say “{shown}pm” if you meant the evening)"


def _end_after(start: time, hour: int, minute: int) -> Optional[time]:
    """"from 5 to 7": the end with no am or pm is the first one after the start (7 after 5pm is 7pm)."""
    for h in (hour % 12, hour % 12 + 12):
        if (h, minute) > (start.hour, start.minute):
            return time(h, minute)
    return None


def times_in(text: str, context: str = "") -> Tuple[Optional[time], Optional[time], str]:
    """(start, end, what was assumed) from "at 3pm", "2-4pm", "from 2 to 4", "until 5pm", "at noon". `context` (the
    whole request) helps with "at 7": dinner is in the evening."""
    said = _tidy(text).lower()
    rng = re.search(r"\b(from\s+|between\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*"
                    r"(?:-|to|until|till|and)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?![\d:/])", said)
    if rng and not (rng.group(4) or rng.group(7)):
        # No am or pm either end: only "from 5 to 7", "between 2 and 4" or "9 to 5" -- never "jan 5 to 7",
        # "the 5th to the 7th" or "2 to 3 days".
        before = said[:rng.start()].split()[-1:] if rng.start() else []
        after = said[rng.end():]
        if (before and re.match(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*$|the$|ages?$|chapters?$|pages?$",
                                before[0])) or re.match(r"\s*(?:st|nd|rd|th|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|"
                                                        r"people|players|of\b|/)", after):
            rng = None
        elif not rng.group(1) and rng.group(0).split()[1:2] == ["and"]:
            rng = None                                       # "2 and 4" with no "between"
    if rng and not re.search(r"\d\s*(?:-|to)\s*\d+\s*(?:minutes|mins|hours)", said):
        start_h, start_m, start_ap = int(rng.group(2)), int(rng.group(3) or 0), rng.group(4)
        end_h, end_m, end_ap = int(rng.group(5)), int(rng.group(6) or 0), rng.group(7)
        if 1 <= start_h <= 12 and 1 <= end_h <= 12 and start_m < 60 and end_m < 60:
            if end_ap:
                start_ap = start_ap or end_ap
                s = time(start_h % 12 + (12 if start_ap == "pm" else 0), start_m)
                e = time(end_h % 12 + (12 if end_ap == "pm" else 0), end_m)
                if not rng.group(4) and s > e:                   # "11-1pm": 11am to 1pm
                    s = time(start_h % 12, start_m)
                return s, e, ""
            if start_ap:
                s = time(start_h % 12 + (12 if start_ap == "pm" else 0), start_m)
                assumed = ""
            else:
                # "from 5 to 7", "work 9 to 5": both ends guessed, the end after the start.
                s, assumed = _hour_guess(start_h, start_m, said + " " + (context or "").lower())
            e = _end_after(s, end_h, end_m)
            if e is not None:
                return s, e, assumed
    found = event_dates.read_clock(said)
    assumed = ""
    clock = ""
    if found is not None and found.sure:
        clock = found.text            # "3pm", "15:30", "at 6 tomorrow morning", "at 10 tonight", "noon"
    elif found is not None:
        start, assumed = _hour_guess(found.hour, found.minute, said + " " + (context or "").lower())
        clock = start.strftime("%H:%M")
    start = time(int(clock[:2]), int(clock[3:5])) if clock else None
    end = None
    until = re.search(r"\b(?:until|till|to)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?![\d:])", said)
    if until and start is not None and (until.group(3) or re.match(r"(?:until|till)", until.group(0))):
        if until.group(3):
            end = time(int(until.group(1)) % 12 + (12 if until.group(3) == "pm" else 0), int(until.group(2) or 0))
        elif 1 <= int(until.group(1)) <= 12:
            end = _end_after(start, int(until.group(1)), int(until.group(2) or 0))
    return start, end, assumed


def length_in(text: str) -> Optional[timedelta]:
    """"for an hour", "for 90 minutes", "for half an hour", "for 2 hours"."""
    said = _tidy(text).lower()
    m = re.search(r"\bfor\s+(\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|ten|fifteen|twenty|thirty|forty-five|ninety|half an)"
                  r"\s+(minute|min|mins|hour|hr|hrs)s?\b", said)
    if not m:
        return None
    n = _NUMBERS.get(m.group(1)) if not m.group(1)[0].isdigit() else float(m.group(1))
    if not n:
        return None
    return timedelta(minutes=n * _UNIT_MIN[m.group(2)])


def alert_in(text: str) -> Optional[int]:
    """Minutes before to say so: "with a reminder 30 minutes before", "remind me an hour before",
    "alert me the day before", "with no reminder" (0)."""
    said = _tidy(text).lower()
    if re.search(r"\b(?:with\s+)?no\s+(?:reminder|alert|alarm|notification)s?\b|\bdon'?t\s+remind\s+me\b", said):
        return 0
    m = re.search(r"\b(?:(?:with\s+)?an?\s+)?(?:reminder|alert|alarm|notification|remind\s+me|alert\s+me|warn\s+me|tell\s+me)"
                  r"\s+(?:of\s+)?(\d+|a|an|one|two|three|ten|fifteen|twenty|thirty|forty-five|half an|the)\s*"
                  r"(minute|min|mins|hour|hr|hrs|day|week)s?\s+(?:before|ahead|beforehand|earlier)\b", said)
    if not m:
        m2 = re.search(r"\b(\d+|an?|one|two|ten|fifteen|twenty|thirty|half an)\s+(minute|min|mins|hour|hr|day)s?\s+before\s*hand?\b"
                       r"|\b(\d+|an?|one|two|ten|fifteen|twenty|thirty|half an)\s+(minute|min|mins|hour|hr|day)s?\s+before\b(?=.*\bremind)", said)
        if not m2:
            return None
        amount, unit = (m2.group(1), m2.group(2)) if m2.group(1) else (m2.group(3), m2.group(4))
    else:
        amount, unit = m.group(1), m.group(2)
    n = 1 if amount == "the" else _NUMBERS.get(amount) if not amount[0].isdigit() else int(amount)
    if not n:
        return None
    return int(n * _UNIT_MIN[unit])


def _strip_alert(text: str) -> str:
    return re.sub(r"\s*,?\s*(?:and\s+)?(?:with\s+)?(?:an?\s+|no\s+)?(?:reminder|alert|alarm|notification|remind\s+me|alert\s+me|"
                  r"warn\s+me|tell\s+me)\b.*?(?:before|ahead|beforehand|earlier)\b|\s*,?\s*with\s+no\s+(?:reminder|alert)s?\b",
                  "", text, flags=re.I)


def _location(when_part: str) -> str:
    """"at Nando's" / "at the gym" / "in Room 4" in what follows the name (not "at 3pm")."""
    m = re.search(r"\b(?:at|in)\s+(?!\d|noon|midday|midnight|lunchtime|half\b|quarter\b|the\s+(?:morning|afternoon|evening|"
                  r"weekend|end)\b|(?:a|an|two|three)\s+(?:day|week|hour|minute)s?\b)"
                  r"((?:the\s+)?[\w'&.-]+(?:\s+(?!on\b|at\b|every\b|from\b|tomorrow\b|today\b|tonight\b|this\b|next\b|for\b|"
                  r"with\b|until\b|till\b|and\b|in\b|remind\b|" + r"\b|".join(WEEKDAYS) + r"\b)[\w'&.-]+){0,4})", when_part, re.I)
    if not m:
        return ""
    place = m.group(1).strip(" ,.")
    if re.fullmatch(r"(?:the\s+)?(?:" + "|".join(WEEKDAYS) + r"|weekend|morning|afternoon|evening|night)", place, re.I):
        return ""
    return place


def _title(head: str) -> str:
    head = re.sub(r"^(?:a|an|my|the)\s+", "", head.strip(" ,.-"), flags=re.I)
    head = re.sub(r"\s+(?:to|in|on|into)\s+(?:my|the)\s+(?:calendar|diary|schedule)$", "", head, flags=re.I)
    return (head[:1].upper() + head[1:])[:120] if head else ""


def new_event(text: str, now: Optional[datetime] = None, day_first: bool = False) -> Optional[NewEvent]:
    """The event in "dentist on Friday at 3pm" (the words after "add"/"put"/"schedule"), or None when there's
    no name or no day and time to go on."""
    now = (now or datetime.now()).astimezone()
    today = now.date()
    said = _tidy(text)
    said = re.sub(r"\s+(?:to|in|on|into)\s+(?:my|the)\s+(?:calendar|diary|schedule)\b", "", said, flags=re.I).strip(" ,.")
    if not said:
        return None
    split = _WHEN_START.search(" " + said)
    head, when_part = (said[:split.start()].strip(), said[split.start():].strip()) if split else (said, "")
    if not head and when_part:
        # "Friday drinks at 6": the day is part of the name.
        lead = re.match(r"(.+?)(?=\s+(?:at|on|from|every|for|with|until|till|tomorrow|today|tonight)\b)", when_part, re.I)
        if (lead and len(lead.group(1).split()) >= 2 and not re.match(
                r"(?:on|at|from|every|each|this|next|in|the|for|with|until|till|tomorrow|today|tonight|starting|between)\b",
                lead.group(1), re.I)):
            head = lead.group(1)
    if not when_part:
        return None
    alert = alert_in(when_part)
    when_part = _strip_alert(when_part)
    location = _location(when_part)
    lower = when_part.lower()
    assumed: List[str] = []

    rule_first = today
    rule = calendar_repeat.from_words(lower, today)
    start_t, end_t, guess = times_in(lower, said)
    if guess:
        assumed.append(guess)

    # Days: a range for a stay ("from the 24th to the 28th"), or one day.
    first_day: Optional[date] = None
    last_day: Optional[date] = None
    mentions = [m for m in event_dates.find_dates(lower, today, day_first=day_first)]
    ords = re.findall(r"\bthe\s+(\d{1,2})(?:st|nd|rd|th)\b", lower)
    if len(mentions) >= 2 and mentions[-1].ends_a_range:
        first_day, last_day = mentions[0].day, mentions[-1].day
    elif len(ords) == 2 and re.search(r"\b(?:to|until|till|-)\s+the\s+\d", lower):
        first_day = _ordinal_day(f"the {ords[0]}th", today)
        if first_day is not None:
            last_day = first_day.replace(day=1)
            try:
                last_day = date(first_day.year, first_day.month, int(ords[1]))
            except ValueError:
                last_day = None
            if last_day is not None and last_day < first_day:
                nxt = date(first_day.year + (first_day.month == 12), first_day.month % 12 + 1, 1)
                last_day = date(nxt.year, nxt.month, min(int(ords[1]), 28))
    until_cut = re.split(r"\b(?:until|till)\b", lower)[0]
    if first_day is None and rule:
        # A repeat starts on a day given as a date ("on 12 June every year", "starting the 14th"), never on a
        # weekday named as part of the repeat ("every Tuesday").
        dated = [m for m in event_dates.find_dates(until_cut, today, day_first=day_first) if not m.ends_a_range]
        first_day = (dated[0].day if dated else _ordinal_day(until_cut, today) or _numeric_day(until_cut, today, day_first)
                     or (event_dates.date_in_words(until_cut, today) if re.search(r"\b(?:starting|from)\b", until_cut) else None))
    elif first_day is None:
        first_day = day_in(until_cut, today, day_first)
    if rule and first_day is None:
        # "every Tuesday at 7pm": the first one that hasn't been yet.
        for day in calendar_repeat.dates(rule, today, today + timedelta(days=400)):
            at = datetime.combine(day, start_t or time(0)).astimezone()
            if start_t is None or at > now:
                first_day = day
                break
        rule_first = first_day or today
        rule = calendar_repeat.from_words(lower, rule_first)          # "every week" means that weekday
    if first_day is None:
        if start_t is None:
            return None
        at = datetime.combine(today, start_t).astimezone()
        first_day = today if at > now else today + timedelta(days=1)
    elif rule:
        rule = calendar_repeat.from_words(lower, first_day)

    title = _title(head)
    if not title:
        return None
    all_day = start_t is None or bool(re.search(r"\ball\s+day\b", lower))
    if all_day:
        start = datetime.combine(first_day, time(0)).astimezone()
        end = datetime.combine((last_day or first_day) + timedelta(days=1), time(0)).astimezone()
    else:
        start = datetime.combine(first_day, start_t).astimezone()
        if end_t is not None:
            end = datetime.combine(first_day, end_t).astimezone()
            if end <= start:
                end += timedelta(days=1)
        else:
            end = start + (length_in(lower) or timedelta(hours=1))
        if start <= now and not rule:
            return None                                   # in the past: let it be asked about
    return NewEvent(title=title, start=start, end=end, all_day=all_day, repeat=rule, alert=alert,
                    location=location, assumed=assumed)


# -- the days a question is about --------------------------------------------------------------------------
def days_asked(text: str, today: date, day_first: bool = False) -> Optional[Tuple[date, date, str]]:
    """(first day, last day, how to say it) for "today", "tomorrow", "Friday", "this weekend", "next week",
    "this week", "the 14th", "this month"; None if no day is named."""
    said = _tidy(text).lower()
    monday = today - timedelta(days=today.weekday())
    if re.search(r"\bnext\s+week(?:end)?\b", said):
        if "weekend" in said:
            sat = monday + timedelta(days=12)
            return sat, sat + timedelta(days=1), "next weekend"
        return monday + timedelta(days=7), monday + timedelta(days=13), "next week"
    if re.search(r"\b(?:this\s+|the\s+)?weekend\b", said):
        sat = monday + timedelta(days=5)
        if today.weekday() == 6:
            sat = today - timedelta(days=1)
        return max(sat, today), sat + timedelta(days=1), "this weekend"
    if re.search(r"\b(?:this|the)\s+week\b|\bmy\s+week\b|\bweek\s+ahead\b|\brest\s+of\s+the\s+week\b", said):
        return today, monday + timedelta(days=6), "this week"
    if re.search(r"\b(?:this|the)\s+month\b", said):
        nxt = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        return today, nxt - timedelta(days=1), "this month"
    if re.search(r"\btoday\b|\btonight\b|\bthis\s+(?:morning|afternoon|evening)\b|\bmy\s+day\b", said):
        return today, today, "today"
    day = day_in(said, today, day_first)
    if day is None:
        return None
    if day == today + timedelta(days=1):
        return day, day, "tomorrow"
    if today < day < today + timedelta(days=7):
        return day, day, day.strftime("%A")
    return day, day, f"{day.strftime('%A')} {day.day} {day.strftime('%B')}"


__all__ = ["NewEvent", "new_event", "days_asked", "day_in", "times_in", "alert_in", "length_in"]
