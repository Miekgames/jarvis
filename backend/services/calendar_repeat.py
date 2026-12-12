"""Repeating calendar events: "every Tuesday", "every 2 weeks on Monday and Thursday", "every weekday",
"on the 15th of every month", "the first Monday of every month", "every year on 12 June", until a day or
for a number of times.

A rule is a small dict, kept as JSON with the event:

    {"every": "day" | "week" | "month" | "year", "interval": 1,
     "days": [0, 3],        # weeks: Monday = 0 (none = the first event's weekday)
     "nth": 1, "weekday": 0, # months: "the first Monday" (nth -1 = the last); none = the first event's day of the month
     "until": "2027-06-30",  # the last day it can fall on ("" = no end)
     "count": 10}            # or how many times in all (0 = no limit)

The days come from this, in the PC's own time, never from a model's arithmetic. It also reads and writes the
RRULE lines of calendar files (.ics), the parts that matter.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, Iterator, List, Optional

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_ICS_DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
_NTH_WORDS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "last": -1}
_NTH_SAY = {1: "first", 2: "second", 3: "third", 4: "fourth", -1: "last"}
_SHORT = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
_MONTHS = {name: n for n, name in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                              "september", "october", "november", "december"], 1)}
_MONTHS.update({name[:3]: n for name, n in list(_MONTHS.items())})
_MONTHS["sept"] = 9
MOST = 5000                          # occurrences looked at for one event in one go


def clean(rule: Any) -> Optional[Dict[str, Any]]:
    """A rule that can be trusted, or None (no repeat)."""
    if not isinstance(rule, dict) or rule.get("every") not in ("day", "week", "month", "year"):
        return None
    out: Dict[str, Any] = {"every": rule["every"], "interval": max(1, min(int(rule.get("interval") or 1), 99))}
    if rule["every"] == "week":
        days = sorted({int(d) for d in rule.get("days") or [] if 0 <= int(d) <= 6})
        if days:
            out["days"] = days
    if rule["every"] == "month" and rule.get("nth") in (1, 2, 3, 4, -1) and 0 <= int(rule.get("weekday", -1)) <= 6:
        out["nth"], out["weekday"] = int(rule["nth"]), int(rule["weekday"])
    until = str(rule.get("until") or "")[:10]
    if until:
        try:
            out["until"] = date.fromisoformat(until).isoformat()
        except ValueError:
            pass
    count = int(rule.get("count") or 0)
    if count > 0:
        out["count"] = min(count, 999)
    return out


def _nth_weekday(year: int, month: int, nth: int, weekday: int) -> Optional[date]:
    if nth > 0:
        first = date(year, month, 1)
        day = first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))
        return day if day.month == month else None
    following = date(year + (month == 12), month % 12 + 1, 1)
    last = following - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _month_day(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year, month, day)
    except ValueError:
        return None                                       # 31 April: that month is skipped


def dates(rule: Dict[str, Any], first: date, last: date) -> Iterator[date]:
    """Every day it falls on, from the first event's day up to `last`, in order (the first event is one)."""
    rule = clean(rule) or {}
    if not rule:
        if first <= last:
            yield first
        return
    until = date.fromisoformat(rule["until"]) if rule.get("until") else None
    end = min(last, until) if until else last
    count, made, looked = rule.get("count", 0), 0, 0
    step = rule["interval"]

    def candidates() -> Iterator[date]:
        if rule["every"] == "day":
            day = first
            while True:
                yield day
                day += timedelta(days=step)
        elif rule["every"] == "week":
            days = rule.get("days") or [first.weekday()]
            monday = first - timedelta(days=first.weekday())
            while True:
                for weekday in days:
                    yield monday + timedelta(days=weekday)
                monday += timedelta(weeks=step)
        elif rule["every"] == "month":
            year, month = first.year, first.month
            while True:
                found = (_nth_weekday(year, month, rule["nth"], rule["weekday"]) if "nth" in rule
                         else _month_day(year, month, first.day))
                if found is not None:
                    yield found
                month += step
                year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
        else:
            year = first.year
            while True:
                found = _month_day(year, first.month, first.day)
                if found is not None:
                    yield found
                year += step

    for day in candidates():
        looked += 1
        if day > end or looked > MOST * 4:
            return
        if day < first:
            continue
        made += 1
        if count and made > count:
            return
        yield day


def describe(rule: Optional[Dict[str, Any]], first: date) -> str:
    """"every Tuesday", "every 2 weeks on Monday and Thursday", "every weekday until 30 June 2027"."""
    rule = clean(rule)
    if not rule:
        return ""
    n, every = rule["interval"], rule["every"]
    unit = f"{n} {every}s" if n > 1 else every
    if every == "day":
        said = "every day" if n == 1 else f"every {n} days"
    elif every == "week":
        days = rule.get("days") or [first.weekday()]
        if days == [0, 1, 2, 3, 4] and n == 1:
            said = "every weekday"
        elif days == [5, 6] and n == 1:
            said = "every Saturday and Sunday"
        else:
            names = [WEEKDAYS[d] for d in days]
            listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            said = f"every {listed}" if n == 1 else f"every {unit} on {listed}"
    elif every == "month":
        on = (f"the {_NTH_SAY[rule['nth']]} {WEEKDAYS[rule['weekday']]}" if "nth" in rule
              else f"the {first.day}{_ordinal(first.day)}")
        said = f"{on} of every month" if n == 1 else f"{on} of every {n} months"
    else:
        said = (f"every year on {first.day} {first.strftime('%B')}" if n == 1
                else f"every {n} years on {first.day} {first.strftime('%B')}")
    if rule.get("until"):
        end = date.fromisoformat(rule["until"])
        said += f" until {end.day} {end.strftime('%B %Y')}"
    elif rule.get("count"):
        said += f", {rule['count']} times"
    return said


def _ordinal(n: int) -> str:
    return "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _days_named(text: str) -> List[int]:
    found = [n for n, name in enumerate(WEEKDAYS) if re.search(rf"\b{name.lower()}s?\b", text)]
    found += [n for short, n in _SHORT.items() if re.search(rf"\b{short}\b", text) and n not in found]
    return sorted(set(found))


def from_words(text: str, first: date) -> Optional[Dict[str, Any]]:
    """The repeat in "every Tuesday", "every other week", "every weekday", "monthly", "every year", "on the first
    Monday of every month", "every 2 weeks until June", "for 10 weeks"; None if it doesn't repeat."""
    said = " ".join((text or "").lower().replace("’", "'").split())
    if not re.search(r"\bevery\b|\beach\b|\bdaily\b|\bweekly\b|\bmonthly\b|\byearly\b|\bannually\b|\bfortnightly\b|"
                     r"\bweekdays\b|\bweeknights\b|\bweekends\b", said):
        return None
    rule: Dict[str, Any]
    other = 2 if re.search(r"\bevery\s+other\b|\bfortnightly\b|\balternate\b", said) else 1
    many = re.search(r"\bevery\s+(\d{1,2}|two|three|four|six)\s+(day|week|month|year)s?\b", said)
    if many:
        other = {"two": 2, "three": 3, "four": 4, "six": 6}.get(many.group(1)) or int(many.group(1))
    nth = re.search(r"\b(first|1st|second|2nd|third|3rd|fourth|4th|last)\s+(monday|tuesday|wednesday|thursday|friday|"
                    r"saturday|sunday)\s+(?:of\s+)?(?:every|each|the)\s+month\b", said)
    if nth:
        rule = {"every": "month", "interval": 1, "nth": _NTH_WORDS[nth.group(1)],
                "weekday": WEEKDAYS.index(nth.group(2).capitalize())}
    elif re.search(r"\bweekdays?\b|\bweeknights?\b|\bwork ?days?\b", said):
        rule = {"every": "week", "interval": 1, "days": [0, 1, 2, 3, 4]}
    elif re.search(r"\bweekends?\b", said):
        rule = {"every": "week", "interval": 1, "days": [5, 6]}
    elif re.search(r"\b(?:daily|every\s+(?:\d+\s+|other\s+)?days?)\b", said):
        rule = {"every": "day", "interval": other}
    elif re.search(r"\b(?:yearly|annually|every\s+(?:\d+\s+|other\s+)?years?)\b", said):
        rule = {"every": "year", "interval": other}
    elif re.search(r"\b(?:monthly|every\s+(?:\d+\s+|other\s+)?months?)\b|\bof\s+every\s+month\b", said):
        rule = {"every": "month", "interval": other}
    else:
        days = _days_named(said)
        if not days and not re.search(r"\b(?:weekly|fortnightly|every\s+(?:\d+\s+|other\s+)?weeks?)\b", said):
            return None
        rule = {"every": "week", "interval": other, "days": days or [first.weekday()]}
    until = re.search(r"\b(?:until|till|til|through)\s+(.+?)(?=$|\s+(?:at|from)\b)", said)
    if until:
        from . import event_dates

        words = until.group(1).strip(" .")
        month = re.fullmatch(r"(?:the\s+end\s+of\s+)?([a-z]+)(?:\s+(\d{4}))?", words)
        found = event_dates.date_in_words(words, first)
        if found is None and month and month.group(1) in _MONTHS:          # "until June": through the end of June
            number = _MONTHS[month.group(1)]
            year = int(month.group(2)) if month.group(2) else first.year + (number < first.month)
            found = date(year + (number == 12), number % 12 + 1, 1) - timedelta(days=1)
        if found is not None:
            rule["until"] = found.isoformat()
    times = re.search(r"\bfor\s+(\d{1,3})\s+(times|weeks|days|months|years)\b", said)
    if times:
        rule["count"] = int(times.group(1)) * (len(rule.get("days") or [1]) if times.group(2) == "weeks" else 1)
    return clean(rule)


# -- calendar files ---------------------------------------------------------------------------------
def to_rrule(rule: Optional[Dict[str, Any]], first: date) -> str:
    rule = clean(rule)
    if not rule:
        return ""
    freq = {"day": "DAILY", "week": "WEEKLY", "month": "MONTHLY", "year": "YEARLY"}[rule["every"]]
    parts = [f"FREQ={freq}"]
    if rule["interval"] > 1:
        parts.append(f"INTERVAL={rule['interval']}")
    if rule["every"] == "week":
        parts.append("BYDAY=" + ",".join(_ICS_DAYS[d] for d in rule.get("days") or [first.weekday()]))
    if "nth" in rule:
        parts.append(f"BYDAY={rule['nth']}{_ICS_DAYS[rule['weekday']]}")
    if rule.get("until"):
        parts.append("UNTIL=" + rule["until"].replace("-", "") + "T235959Z")
    elif rule.get("count"):
        parts.append(f"COUNT={rule['count']}")
    return ";".join(parts)


def from_rrule(text: str, first: date) -> Optional[Dict[str, Any]]:
    """The rule in an RRULE ("FREQ=WEEKLY;BYDAY=MO,TH;UNTIL=20270630T235959Z"); None for what it can't follow
    exactly (hourly, BYSETPOS and the like), so nothing is shown on the wrong days."""
    fields = dict(part.split("=", 1) for part in (text or "").upper().replace("RRULE:", "").split(";") if "=" in part)
    every = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}.get(fields.get("FREQ", ""))
    if every is None or set(fields) - {"FREQ", "INTERVAL", "BYDAY", "UNTIL", "COUNT", "WKST", "BYMONTHDAY", "BYMONTH"}:
        return None
    rule: Dict[str, Any] = {"every": every, "interval": int(fields.get("INTERVAL") or 1)}
    days = [d for d in fields.get("BYDAY", "").split(",") if d]
    if days:
        if every == "week" and all(d in _ICS_DAYS for d in days):
            rule["days"] = [_ICS_DAYS.index(d) for d in days]
        elif every == "month" and len(days) == 1 and re.fullmatch(r"(-?\d)(MO|TU|WE|TH|FR|SA|SU)", days[0]):
            m = re.fullmatch(r"(-?\d)(MO|TU|WE|TH|FR|SA|SU)", days[0])
            if int(m.group(1)) not in (1, 2, 3, 4, -1):
                return None
            rule["nth"], rule["weekday"] = int(m.group(1)), _ICS_DAYS.index(m.group(2))
        else:
            return None
    if fields.get("BYMONTHDAY") and int(fields["BYMONTHDAY"]) != first.day:
        return None
    if fields.get("BYMONTH") and int(fields["BYMONTH"]) != first.month:
        return None
    if fields.get("UNTIL"):
        digits = re.match(r"(\d{4})(\d{2})(\d{2})", fields["UNTIL"])
        if digits:
            rule["until"] = f"{digits.group(1)}-{digits.group(2)}-{digits.group(3)}"
    if fields.get("COUNT"):
        rule["count"] = int(fields["COUNT"])
    return clean(rule)


__all__ = ["WEEKDAYS", "clean", "dates", "describe", "from_words", "to_rrule", "from_rrule"]
