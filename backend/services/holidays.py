"""Holiday themes (3.0, the owner's list 78): beyond Christmas mode, the screen dresses up by itself on the day --
Halloween week (bats and embers), New Year's Eve and Day (confetti and fireworks), Valentine's Day (pink hearts),
St Patrick's Day (shamrocks), Easter weekend (eggs), the Fourth of July (fireworks), Thanksgiving (falling
leaves) and the owner's birthday (balloons and confetti).

The drawing is the screen's (frontend/src/lib/holidays.ts has the same dates); this keeps the setting and answers
"what theme is on?", "turn off holiday themes", "show me the Halloween theme" (a ten-minute preview) and "set my
birthday theme for March 3". The core stays blue: red is only for Ultron mode, so Valentine's is pink. Christmas
keeps its own mode; while it's on, no other theme shows.

The birthday is its own setting here, not read from "get to know me": those answers are the owner's to give.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

SETTING = "holiday_themes"
PREVIEW_MIN = 10
NAMES = {"newyear": "New Year", "valentine": "Valentine's Day", "stpatrick": "St Patrick's Day", "easter": "Easter",
         "july4": "the Fourth of July", "halloween": "Halloween", "thanksgiving": "Thanksgiving", "birthday": "your birthday"}
_SAID = {"new year": "newyear", "new years": "newyear", "new year's": "newyear", "nye": "newyear",
         "valentine": "valentine", "valentines": "valentine", "valentine's": "valentine",
         "st patrick": "stpatrick", "st patricks": "stpatrick", "st patrick's": "stpatrick", "saint patrick's": "stpatrick",
         "saint patricks": "stpatrick", "st paddy's": "stpatrick", "easter": "easter", "fourth of july": "july4",
         "4th of july": "july4", "july 4th": "july4", "july fourth": "july4", "independence day": "july4",
         "halloween": "halloween", "thanksgiving": "thanksgiving", "birthday": "birthday"}
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]


def easter_sunday(year: int) -> date:
    """The Anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month = (h + el - 7 * m + 114) // 31
    day = (h + el - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def thanksgiving(year: int) -> date:
    first = date(year, 11, 1)
    first_thursday = first + timedelta(days=(3 - first.weekday()) % 7)
    return first_thursday + timedelta(weeks=3)


def holiday_on(day: date, birthday: str = "") -> Optional[str]:
    if birthday and day.strftime("%m-%d") == birthday:
        return "birthday"
    md = (day.month, day.day)
    if md in ((12, 31), (1, 1)):
        return "newyear"
    if md == (2, 14):
        return "valentine"
    if md == (3, 17):
        return "stpatrick"
    sunday = easter_sunday(day.year)
    if day in (sunday - timedelta(days=1), sunday):
        return "easter"
    if md == (7, 4):
        return "july4"
    if day.month == 10 and day.day >= 24:
        return "halloween"
    if day == thanksgiving(day.year):
        return "thanksgiving"
    return None


def birthday_from(words: str) -> Optional[str]:
    """"March 3", "3rd of March", "3/3" (month first) -> "03-03"."""
    text = (words or "").lower().replace(",", " ")
    for index, name in enumerate(MONTHS):
        for pattern in (rf"\b{name[:3]}[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b",
                        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{name[:3]}[a-z]*\b"):
            found = re.search(pattern, text)
            if found:
                day = int(found.group(1))
                try:
                    date(2000, index + 1, day)
                except ValueError:
                    return None
                return f"{index + 1:02d}-{day:02d}"
    found = re.search(r"\b(\d{1,2})[/-](\d{1,2})\b", text)
    if found:
        month, day = int(found.group(1)), int(found.group(2))
        try:
            date(2000, month, day)
        except ValueError:
            return None
        return f"{month:02d}-{day:02d}"
    return None


def theme_said(name: str) -> Optional[str]:
    key = re.sub(r"\s+", " ", (name or "").lower().replace("’", "'").replace("saint", "st").strip(" ."))
    key = re.sub(r"^the\s+", "", key)
    return _SAID.get(key) or (key if key in NAMES else None)


class Holidays:
    def __init__(self, settings_store: Any, clock=None):
        self.store = settings_store
        self.clock = clock or (lambda: datetime.now().astimezone())

    async def config(self) -> Dict[str, Any]:
        stored = await self.store.get(SETTING, None) or {}
        return {"on": stored.get("on", True) is not False, "birthday": stored.get("birthday") or "",
                "preview": stored.get("preview") or None}

    async def _save(self, config: Dict[str, Any]) -> None:
        await self.store.set(SETTING, config, actor="owner")

    async def now(self) -> Optional[str]:
        config = await self.config()
        christmas = await self.store.get("christmas", None) or {}
        if christmas.get("on"):
            return None
        preview = config.get("preview") or {}
        if preview.get("name") and preview.get("until", "") > self.clock().isoformat():
            return preview["name"]
        if not config["on"]:
            return None
        return holiday_on(self.clock().date(), config["birthday"])

    async def set_on(self, on: bool) -> Dict[str, Any]:
        config = await self.config()
        config["on"] = bool(on)
        config["preview"] = None
        await self._save(config)
        return config

    async def set_birthday(self, words: str) -> str:
        found = birthday_from(words) if words else ""
        if words and not found:
            raise ValueError("Say the day like “March 3”.")
        config = await self.config()
        config["birthday"] = found or ""
        await self._save(config)
        return found or ""

    async def preview(self, name: Optional[str]) -> Dict[str, Any]:
        config = await self.config()
        config["preview"] = ({"name": name, "until": (self.clock() + timedelta(minutes=PREVIEW_MIN)).isoformat()}
                             if name else None)
        await self._save(config)
        return config

    async def say(self) -> str:
        config = await self.config()
        christmas = await self.store.get("christmas", None) or {}
        if christmas.get("on"):
            return "Christmas mode is on, so that's the theme. Holiday themes come back when it's off."
        theme = await self.now()
        today = self.clock().date()
        upcoming = next(((today + timedelta(days=n)), holiday_on(today + timedelta(days=n), config["birthday"]))
                        for n in range(1, 400) if holiday_on(today + timedelta(days=n), config["birthday"]))
        nxt = f" Next: {NAMES[upcoming[1]]}, {upcoming[0].strftime('%B')} {upcoming[0].day}."
        preview = config.get("preview") or {}
        if theme and preview.get("name") == theme and preview.get("until", "") > self.clock().isoformat():
            left = max(1, round((datetime.fromisoformat(preview["until"]) - self.clock()).total_seconds() / 60))
            own = holiday_on(today, config["birthday"]) if config["on"] else None
            return (f"You're previewing the {NAMES[theme]} theme, for about {left} more minute{'s' if left != 1 else ''}. "
                    + (f"Today's own theme is {NAMES[own]}." if own else "There's no holiday theme today.")
                    + ("" if config["on"] else " Holiday themes are off."))
        if not config["on"]:
            return "Holiday themes are off. Say “turn on holiday themes” to have them back."
        if theme == "birthday":
            return "Happy birthday! It's your birthday theme today."
        if theme:
            return f"It's the {NAMES[theme]} theme today." + nxt
        return "No holiday today, so no theme." + nxt


__all__ = ["Holidays", "holiday_on", "easter_sunday", "thanksgiving", "birthday_from", "theme_said", "NAMES"]
