"""Small shared helpers: ids, timestamps, text, safe coercion."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional


# ---------------------------------------------------------------------------
# identifiers
# ---------------------------------------------------------------------------

def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:12]
    return f"{prefix}_{raw}" if prefix else raw


# ---------------------------------------------------------------------------
# time -- everything is stored as ISO-8601 UTC text
# ---------------------------------------------------------------------------

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return utcnow().isoformat()


def iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_iso(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# the clock in replies (2.1.1): 12-hour or 24-hour, as the owner likes it
# ---------------------------------------------------------------------------
_CLOCK = {"format": ""}                 # "12", "24", or "" -- follow the system's own setting


def system_clock_format() -> str:
    """The system's own way: Windows' region settings (iTime: 1 = 24-hour), elsewhere the locale's time format.
    12-hour when it can't be told (the US default)."""
    global _SYSTEM_CLOCK
    if _SYSTEM_CLOCK:
        return _SYSTEM_CLOCK
    found = "12"
    try:
        import sys

        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as key:
                short = str(winreg.QueryValueEx(key, "sShortTime")[0] or "")
                found = "24" if "H" in short else "12" if short else \
                    ("24" if str(winreg.QueryValueEx(key, "iTime")[0]) == "1" else "12")
        else:
            import locale

            shown = locale.nl_langinfo(locale.T_FMT) if hasattr(locale, "nl_langinfo") else ""
            found = "12" if (not shown or "%p" in shown or "%I" in shown or "%r" in shown) else "24"
    except Exception:
        found = "12"
    _SYSTEM_CLOCK = found
    return found


_SYSTEM_CLOCK = ""


def clock_format() -> str:
    """"12" or "24": the owner's setting (settings → clock → format), else the system's."""
    return _CLOCK["format"] or system_clock_format()


def set_clock_format(value: Any) -> str:
    """Follow the owner's setting ("12", "24", or "" for the system's). Returns the format now in use."""
    text = str(value or "").strip().lower()
    _CLOCK["format"] = "24" if text.startswith("24") else "12" if text.startswith("12") else ""
    return clock_format()


def clock_hm(hour: int, minute: int, second: Optional[int] = None) -> str:
    """A time of day as replies say it. 12-hour: 14:30 -> "2:30 PM", 22:00 -> "10 PM", noon, midnight;
    24-hour: "14:30". With seconds: "2:30:15 PM" / "14:30:15"."""
    hour, minute = int(hour) % 24, int(minute)
    if clock_format() == "24":
        return f"{hour:02d}:{minute:02d}" + (f":{int(second):02d}" if second is not None else "")
    if second is None and not minute and hour in (0, 12):
        return "noon" if hour == 12 else "midnight"
    shown = f"{hour % 12 or 12}"
    if minute or second is not None:
        shown += f":{minute:02d}"
    if second is not None:
        shown += f":{int(second):02d}"
    return f"{shown} {'AM' if hour < 12 else 'PM'}"


def clock(moment: Any, seconds: bool = False) -> str:
    """A datetime's (or time's) time of day as replies say it -- see clock_hm."""
    return clock_hm(moment.hour, moment.minute, moment.second if seconds else None)


def day_clock(moment: Any) -> str:
    """"Wed, Dec 23, 2:30 PM" (or "14:30" with the 24-hour clock)."""
    return f"{moment:%a}, {moment:%b} {moment.day}, {clock(moment)}"


def clock_span(start: Any, end: Any) -> str:
    """From one time to another: "3-4 PM", "9:15-9:30 AM", "11 AM-1 PM", "14:00-15:00"."""
    first, last = clock(start), clock(end)
    for suffix in (" AM", " PM"):
        if first.endswith(suffix) and last.endswith(suffix):
            return f"{first[:-len(suffix)]}-{last}"
    return f"{first}-{last}"


def since(seconds: float) -> str:
    return iso(utcnow() - timedelta(seconds=seconds)) or now_iso()


def ahead(seconds: float) -> str:
    return iso(utcnow() + timedelta(seconds=seconds)) or now_iso()


def humanize_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec}s" if sec else f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h" if hours else f"{days}d"


# ---------------------------------------------------------------------------
# text
# ---------------------------------------------------------------------------

def truncate(text: Any, limit: int = 400) -> str:
    s = "" if text is None else str(text)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug or "item"


_SECRET_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|authorization|bearer)\b\s*[=:]\s*\S+"
)


def redact(text: Any) -> str:
    """Strip anything that looks like a credential before it reaches a log."""
    s = "" if text is None else str(text)
    s = _SECRET_PATTERN.sub(lambda m: f"{m.group(1)}=<redacted>", s)
    s = re.sub(r"sk-[A-Za-z0-9_\-]{16,}", "<redacted>", s)
    s = re.sub(r"gh[pousr]_[A-Za-z0-9]{16,}", "<redacted>", s)
    return s


# ---------------------------------------------------------------------------
# coercion
# ---------------------------------------------------------------------------

def as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on", "enabled")


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
