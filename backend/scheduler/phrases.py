"""When a reminder should go off, from the way people say it.

"Remind me at 7pm", "in 20 minutes", "tomorrow morning", "every Monday at 9",
"every weekday at 7:30", "every 2 hours", "on the 1st of every month".

The schedule comes from these words, never from a model's arithmetic: a small
model asked for "every weekday at 7:30" writes cron that fires on Sundays.
Anything this can't read is returned as None, and the owner is asked.

The time of day comes from event_dates.read_clock, the one reader the calendar
uses too, so "at 2:30", "every night at 10" and "at 6 tomorrow morning" mean the
same thing in both. When am or pm is a guess, the guess is said back ("2:30 in
the afternoon, right?").
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple

from ..services import event_dates

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_SHORT = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4,
          "sat": 5, "sun": 6}
_CRON_DAY = {0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: 0}     # Python weekday -> cron
_PARTS = {"noon": "12:00", "midday": "12:00", "midnight": "00:00", "morning": "09:00",
          "afternoon": "15:00", "evening": "18:00", "tonight": "20:00", "night": "21:00"}
_COUNT = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
          "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
          "fifty": 50, "sixty": 60, "ninety": 90, "half an": 0.5, "half a": 0.5, "a couple of": 2, "couple of": 2,
          "a couple": 2, "a few": 3, "few": 3}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_ONES = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
# "25", "twenty five", "twenty-five", "a couple of", "half an"
_AMOUNT = (r"(\d+(?:\.\d+)?|(?:twenty|thirty|forty|fifty)[\s-](?:one|two|three|four|five|six|seven|eight|nine)|"
           r"a\s+couple\s+of|couple\s+of|a\s+couple|a\s+few|few|half\s+an|half\s+a|"
           + "|".join(sorted((w for w in _COUNT if " " not in w), key=len, reverse=True)) + r")")
_UNIT_S = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600,
           "day": 86400, "week": 604800}
_UNIT = r"(second|sec|minute|min|hour|hr|day|week)s?"
# Words this reader doesn't handle in a repeat: better to ask than to guess.
_UNHANDLED_REPEAT = re.compile(r"\b(?:first|second|third|fourth|fifth|last)\s+(?:" + "|".join(_DAYS) + r"|weekday|weekend)\b"
                               r"|\buntil\b|\btill\b|\bfor\s+(?:\d+|a|an|one|two|three)\s+(?:days?|weeks?|months?)\b")
_EXCEPT = re.compile(r"\b(?:except(?:\s+(?:on|for))?|but\s+not(?:\s+on)?|apart\s+from|other\s+than|excluding|not\s+on)\b")


@dataclass
class When:
    kind: str                         # once | cron | interval
    run_at: Optional[datetime] = None  # first (or only) time, local
    cron: str = ""
    interval_seconds: int = 0
    says: str = ""                    # how to say it back
    assumed: str = ""                 # what was filled in, to mention


def _clock(text: str, repeating: bool = False) -> Tuple[Optional[str], str]:
    """(the time of day as HH:MM -- "HH:MM?" when it could be either am or pm --, the guess to check with the
    owner, or "")."""
    found = event_dates.read_clock(text)
    if found is not None:
        if found.sure:
            return found.text, ""
        # 1 to 5 is the afternoon and 12 is noon; 6 to 11 could be either (a one-off takes whichever comes
        # next, "?"; a repeat leans morning), so that guess is said back.
        hour, either = event_dates.likely_hour(found.hour, repeating=repeating)
        return f"{hour:02d}:{found.minute:02d}" + ("?" if either else ""), "guess" if either else ""
    for word, clock in _PARTS.items():
        if re.search(rf"\b{word}\b", text):
            return clock, ""
    return None, ""


def _hm(clock: str):
    hour, minute = clock.rstrip("?").split(":")
    return int(hour), int(minute)


def _soonest(now: datetime, clock: str) -> datetime:
    """The next time a clock reading comes round: "7" with no am/pm is either."""
    h, mi = _hm(clock)
    hours = sorted({h % 12, h % 12 + 12}) if clock.endswith("?") else [h]
    options = []
    for hour in hours:
        at = now.replace(hour=hour, minute=mi)
        options.append(at if at > now else at + timedelta(days=1))
    return min(options)


def _checked(guess: str, hour: int, minute: int) -> str:
    """The am/pm guess said back, so the owner can put it right."""
    return f"That's {event_dates.check_clock(hour, minute)}" if guess else ""


def _days_named(text: str) -> List[int]:
    found = []
    for n, day in enumerate(_DAYS):
        if re.search(rf"\b{day}s?\b", text):
            found.append(n)
    for short, n in _SHORT.items():
        if re.search(rf"\b{short}\b", text) and n not in found:
            found.append(n)
    return sorted(found)


def _amount(word: str) -> Optional[float]:
    word = " ".join((word or "").replace("-", " ").split())
    if re.fullmatch(r"\d+(?:\.\d+)?", word):
        return float(word)
    tens, _, ones = word.partition(" ")
    if tens in _TENS and ones in _ONES:
        return float(_TENS[tens] + _ONES[ones])
    return _COUNT.get(word)


def _span(seconds: int, exact: bool = False) -> str:
    """How long, said back: "30 seconds", "45 minutes", "1 hour", "1 hour 15 minutes", "1.5 hours" ("3 hours 40
    minutes" when the minutes were said: `exact`)."""
    def plural(n: int, unit: str) -> str:
        return f"{n} {unit}{'s' if n != 1 else ''}"

    if seconds < 60:
        return plural(seconds, "second")
    if seconds < 3600:
        mins, secs = divmod(seconds, 60)
        return plural(mins, "minute") + (f" {plural(secs, 'second')}" if secs else "")
    hours, rest = divmod(seconds, 3600)
    if rest and seconds >= 5400 and not exact:
        return f"{round(seconds / 3600, 1):g} hours"
    return plural(hours, "hour") + (f" {plural(rest // 60, 'minute')}" if rest // 60 else "")


def _nice_time(moment: datetime) -> str:
    return event_dates.short_clock(moment.hour, moment.minute)


def _nice_day(day: date, today: date) -> str:
    if day == today:
        return "today"
    if day == today + timedelta(days=1):
        return "tomorrow"
    return day.strftime("%A %d %B").replace(" 0", " ")


def _next_at(now: datetime, clock: str, weekday: Optional[int] = None) -> datetime:
    """The next time `clock` comes round (on `weekday`, if given)."""
    h, mi = _hm(clock)
    at = now.replace(hour=h, minute=mi)
    if weekday is not None:
        at += timedelta(days=(weekday - now.weekday()) % 7)
    if at <= now:
        at += timedelta(days=7 if weekday is not None else 1)
    return at


def _repeating(said: str, now: datetime, clock: Optional[str], guess: str) -> Optional[When]:
    today = now.date()
    days = _days_named(said)
    # "every 2 hours from 9 to 5": only within those hours.
    window = re.search(r"\bevery\s+(?:" + _AMOUNT + r"\s+)?(hour|hr)s?\s+(?:from|between)\s+(.+?)\s+(?:to|and|until|till|-)\s+"
                       r"(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b", said)
    if window:
        n = int(_amount(window.group(1) or "1") or 1)
        start = event_dates.read_clock("at " + window.group(3))
        end = event_dates.read_clock("at " + window.group(4))
        if start is None or end is None or start.minute or end.minute or n < 1:
            return None
        first = start.hour if start.sure else event_dates.likely_hour(start.hour)[0]
        last = end.hour if end.sure else event_dates.likely_hour(end.hour)[0]
        if last <= first and last < 12:
            last += 12
        if not 0 <= first < last <= 23:
            return None
        on = "1-5" if re.search(r"\bweekdays?\b", said) else ",".join(str(_CRON_DAY[d]) for d in days) or "*"
        step = f"/{n}" if n > 1 else ""
        every = "every hour" if n == 1 else f"every {n} hours"
        return When("cron", cron=f"0 {first}-{last}{step} * * {on}",
                    says=f"{every} from {event_dates.short_clock(first, 0)} to {event_dates.short_clock(last, 0)}"
                         + (" on weekdays" if on == "1-5" else ""))
    # every N minutes / hours / days / weeks; "every other day"
    m = re.search(r"\bevery\s+(?:(other|second)\s+|" + _AMOUNT + r"\s+)?" + _UNIT + r"\b", said)
    if m:
        unit = m.group(3)
        n = 2 if m.group(1) else (_amount(m.group(2)) if m.group(2) else 1) or 1
        if not (unit in ("day", "week") and n == 1):
            seconds = int(n * _UNIT_S[unit])
            if seconds < 60:
                return None
            first = now + timedelta(seconds=seconds)
            starting = re.search(r"\bstarting\s+(?:at\s+|from\s+)?(.+)$", said)
            if starting and unit in ("minute", "min", "hour", "hr"):
                at, at_guess = _clock("at " + starting.group(1))
                if at is None:
                    return None
                first = _soonest(now, at) if at.endswith("?") else _next_at(now, at)
            elif unit in ("day", "week"):
                if days and unit == "week":
                    first = _next_at(now, (clock or "09:00").rstrip("?"), days[0])
                elif clock:
                    first = _next_at(now, clock.rstrip("?"))
            elif re.search(r"\b(?:from|starting|between)\b", said):
                return None                    # a window or a start this doesn't read: ask
            name = {"sec": "second", "min": "minute", "hr": "hour"}.get(unit, unit)
            n_text = ("other " + name if m.group(1) else
                      f"{int(n) if n == int(n) else n} {name}s" if n != 1 else name)
            if unit in ("day", "week"):
                says = f"every {n_text} from {_nice_day(first.date(), today)} at {_nice_time(first)}"
            else:
                says = f"every {n_text}" + (f" from {_nice_time(first)}" if seconds >= 3600 or starting else "")
            return When("interval", run_at=first, interval_seconds=seconds, says=says,
                        assumed=_checked(guess, first.hour, first.minute) if unit in ("day", "week") and clock else "")
    if re.search(r"\bhourly\b|\bevery hour\b", said):
        if re.search(r"\b(?:from|starting|between)\b", said):
            return None
        return When("interval", run_at=now + timedelta(hours=1), interval_seconds=3600, says="every hour")
    if _UNHANDLED_REPEAT.search(said):
        return None                        # "every first monday of the month": ask rather than guess

    assumed = ""
    if not clock:
        clock, assumed = "09:00", "You didn't say a time, so it's set for 9 AM."
    h, mi = _hm(clock)
    assumed = assumed or _checked(guess, h, mi)
    at = event_dates.short_clock(h, mi)

    # "every day except sunday", "every weekday except friday"
    excluded: List[int] = []
    cut = _EXCEPT.search(said)
    if cut:
        excluded = _days_named(said[cut.end():])
        if not excluded:
            return None
        days = _days_named(said[:cut.start()])
        if not days:
            days = list(range(5)) if re.search(r"\bweekdays?\b|\bwork ?days?\b", said[:cut.start()]) else list(range(7))
        days = [d for d in days if d not in excluded]
        if not days:
            return None
    elif re.search(r"\bweekdays?\b|\bwork ?days?\b", said) and not re.search(r"\bweekends?\b", said):
        return When("cron", cron=f"{mi} {h} * * 1-5", says=f"every weekday at {at}", assumed=assumed)
    elif re.search(r"\bweekends?\b", said):
        return When("cron", cron=f"{mi} {h} * * 0,6", says=f"every weekend day at {at}", assumed=assumed)
    if days:
        names = [_DAYS[d].capitalize() for d in days]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return When("cron", cron=f"{mi} {h} * * {','.join(str(_CRON_DAY[d]) for d in days)}",
                    says=f"every {listed} at {at}", assumed=assumed)
    if re.search(r"\bmonth(?:ly)?\b", said):
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", said)
        day = int(m.group(1)) if m else today.day
        if not 1 <= day <= 31:
            return None
        note = assumed + (" Months without that day are skipped." if day > 28 else "")
        return When("cron", cron=f"{mi} {h} {day} * *",
                    says=f"on the {day}{_ordinal(day)} of every month at {at}", assumed=note.strip())
    if re.search(r"\byear(?:ly)?\b|\bannually\b", said):
        mentions = event_dates.find_dates(said, today)
        if not mentions:
            return None
        d = mentions[0].day
        return When("cron", cron=f"{mi} {h} {d.day} {d.month} *",
                    says=f"every year on {d.strftime('%d %B').lstrip('0')} at {at}", assumed=assumed)
    if re.search(r"\bweek(?:ly)?\b", said):
        d = today.weekday()
        return When("cron", cron=f"{mi} {h} * * {_CRON_DAY[d]}", says=f"every {_DAYS[d].capitalize()} at {at}",
                    assumed=assumed)
    if re.search(r"\bday\b|\bdaily\b|\bmorning\b|\bevening\b|\bnight\b|\bafternoon\b", said):
        return When("cron", cron=f"{mi} {h} * * *", says=f"every day at {at}", assumed=assumed)
    return None


def parse(text: str, now: Optional[datetime] = None) -> Optional[When]:
    """The schedule a phrase describes, or None if it doesn't describe one."""
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    today = now.date()
    said = " ".join((text or "").lower().replace("’", "'").split())
    if not said:
        return None
    repeats = bool(re.search(r"\bevery\b|\beach\b|\bdaily\b|\bweekly\b|\bhourly\b|\bmonthly\b|"
                             r"\bweekdays\b|\bweekends\b|\byearly\b|\bannually\b", said))
    clock, guess = _clock(said, repeating=repeats)

    if repeats:
        return _repeating(said, now, clock, guess)

    # -- once --------------------------------------------------------------------
    # "in 3h40", "in 3h 40m", "in 2h", "in 45m": how a print time or a timer is written.
    said = re.sub(r"\bin\s+(\d+)\s*h(?:rs?)?\s*(\d{1,2})\s*(?:m|mins?|minutes?)?\b", r"in \1 hours \2 minutes", said)
    said = re.sub(r"\bin\s+(\d+(?:\.\d+)?)\s*h\b", r"in \1 hours", said)
    said = re.sub(r"\bin\s+(\d+)\s*m\b", r"in \1 minutes", said)
    said = re.sub(r"\bin\s+(\d+)\s*s\b", r"in \1 seconds", said)
    # "in 2 and a half hours", "in an hour and a half"
    m = re.search(r"\bin\s+" + _AMOUNT + r"(\s+and\s+a\s+half)?\s+" + _UNIT + r"(\s+and\s+a\s+half)?\b", said)
    if m and m.group(3) not in ("day", "week"):
        unit = m.group(3)
        amount = (_amount(m.group(1)) or 0) + (0.5 if (m.group(2) or m.group(4)) else 0)
        seconds = int(amount * _UNIT_S[unit])
        # "in 3 hours and 40 minutes": the minutes too, not just the hours.
        more = None if m.group(4) else re.match(r"\s*(?:and\s+|,\s*)?(\d+|" + "|".join(_COUNT) + r")\s+(minute|min|second|sec)s?\b",
                                                said[m.end():])
        if more and _UNIT_S[more.group(2)] < _UNIT_S[unit]:
            seconds += int((_amount(more.group(1)) or 0) * _UNIT_S[more.group(2)])
        if seconds < 30:
            return None
        at = now + timedelta(seconds=seconds)
        shown = event_dates.short_clock(at.hour, at.minute, at.second) if seconds < 60 else _nice_time(at)
        return When("once", run_at=at, says=f"in {_span(seconds, exact=bool(more))} (at {shown})")
    if m and not clock and not re.search(r"\b(?:morning|afternoon|evening|night|tonight|noon|midday|midnight)\b", said):
        # "remind me in a week" / "in 3 days": that long from now, at the time it is now -- not 9 AM (2.1.1).
        unit = m.group(3)
        amount = (_amount(m.group(1)) or 0) + (0.5 if (m.group(2) or m.group(4)) else 0)
        if amount > 0:
            at = (now + timedelta(seconds=int(amount * _UNIT_S[unit]))).replace(second=0, microsecond=0)
            days = amount * _UNIT_S[unit] / 86400
            how_long = (f"{amount:g} week{'s' if amount != 1 else ''}" if unit == "week"
                        else f"{days:g} day{'s' if days != 1 else ''}")
            return When("once", run_at=at, says=f"in {how_long} ({_nice_day(at.date(), today)} at {_nice_time(at)})",
                        assumed=f"You didn't say a time, so it's at this time of day, {_nice_time(at)}.")
    if re.search(r"\bin\s+half\s+an\s+hour\b", said):
        at = now + timedelta(minutes=30)
        return When("once", run_at=at, says=f"in 30 minutes (at {_nice_time(at)})")

    day = event_dates.date_in_words(said, today) or event_dates.ordinal_day(said, today)
    if day is None:
        named = _days_named(said)
        if named:
            ahead = (named[0] - today.weekday()) % 7 or 7
            day = today + timedelta(days=ahead)
    assumed = ""
    if day is not None:
        if not clock:
            if day == today:
                return None                  # "today" with no time: ask
            clock, assumed = "09:00", "You didn't say a time, so it's set for 9 AM."
        h, mi = _hm(clock)
        at = datetime.combine(day, datetime.min.time()).replace(hour=h, minute=mi)
        if at <= now:
            return None
        return When("once", run_at=at, says=f"{_nice_day(day, today)} at {event_dates.short_clock(h, mi)}",
                    assumed=assumed or _checked(guess, h, mi))
    if clock:
        at = _soonest(now, clock)
        return When("once", run_at=at, says=f"{_nice_day(at.date(), today)} at {_nice_time(at)}",
                    assumed=_checked(guess, at.hour, at.minute))
    return None


def _ordinal(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
