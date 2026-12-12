"""Calendar files (.ics) in and out, and calendar addresses JARVIS keeps in step with.

  * Export: everything on JARVIS's own calendar as one .ics file, repeats and skipped days included, which
    Google Calendar, Outlook and Apple Calendar all open.
  * Import: an .ics file's events added to the calendar (or brought up to date, by their UID, if the same
    file comes in again). Repeats come in when they're ones JARVIS can follow exactly; one it can't
    (hourly, "the second-to-last weekday") comes in as its first time only, and the reply says so.
  * Calendar addresses: the private "secret address in iCal format" Google, Outlook and Apple give for a
    calendar. JARVIS reads it every 30 minutes, read-only, and its events show alongside your own (they're
    changed where they came from, not here). The address is a password in all but name: it's kept sealed
    (core/secrets.py), never shown again (only its site), never logged, added only at the PC itself, and
    removable from anywhere. Only public internet addresses are fetched.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from ..core.util import iso, new_id, now_iso, parse_iso
from . import calendar_repeat

logger = logging.getLogger("jarvis.calendar_files")

MAX_BYTES = 5 * 1024 * 1024
FEEDS_SETTING = "calendar_feeds"
REFRESH_SECONDS = 30 * 60
MAX_FEEDS = 10

# Outlook writes Windows time zone names. The common ones; anything else is read as the PC's own time.
_WINDOWS_ZONES = {
    "eastern standard time": "America/New_York", "central standard time": "America/Chicago",
    "mountain standard time": "America/Denver", "pacific standard time": "America/Los_Angeles",
    "us mountain standard time": "America/Phoenix", "alaskan standard time": "America/Anchorage",
    "hawaiian standard time": "Pacific/Honolulu", "atlantic standard time": "America/Halifax",
    "gmt standard time": "Europe/London", "greenwich standard time": "Atlantic/Reykjavik",
    "w. europe standard time": "Europe/Berlin", "romance standard time": "Europe/Paris",
    "central europe standard time": "Europe/Budapest", "central european standard time": "Europe/Warsaw",
    "e. europe standard time": "Europe/Chisinau", "fle standard time": "Europe/Kiev",
    "aus eastern standard time": "Australia/Sydney", "tokyo standard time": "Asia/Tokyo",
    "india standard time": "Asia/Kolkata", "china standard time": "Asia/Shanghai",
    "utc": "UTC", "coordinated universal time": "UTC",
}


# -- reading ----------------------------------------------------------------------------------------------
def _unfold(text: str) -> List[str]:
    lines: List[str] = []
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw.strip():
            lines.append(raw)
    return lines


def _unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split(line: str) -> Tuple[str, Dict[str, str], str]:
    head, _, value = line.partition(":")
    # A parameter value may be quoted and hold a ":" (TZID="(UTC-05:00) Eastern"): re-join if so.
    while head.count('"') % 2 and ":" in value:
        more, _, value = value.partition(":")
        head += ":" + more
    name, *params = head.split(";")
    found: Dict[str, str] = {}
    for param in params:
        key, _, val = param.partition("=")
        found[key.upper()] = val.strip('"')
    return name.upper(), found, value


def _zone(name: str):
    if not name:
        return None
    from zoneinfo import ZoneInfo

    clean = re.sub(r"^\(UTC[^)]*\)\s*", "", name.strip().strip('"'))
    for candidate in (clean, _WINDOWS_ZONES.get(clean.lower(), "")):
        if not candidate:
            continue
        try:
            return ZoneInfo(candidate)
        except Exception:
            continue
    return None


def _moment(value: str, params: Dict[str, str]) -> Tuple[Optional[datetime], bool]:
    """(the moment, whether it's a whole day). A whole day is that day's midnight where the PC is."""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        try:
            day = date(int(value[:4]), int(value[4:6]), int(value[6:8]))
        except ValueError:
            return None, False
        return datetime.combine(day, time(0)).astimezone(), True
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z?)", value)
    if not m:
        return None, False
    try:
        naive = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)),
                         int(m.group(6) or 0))
    except ValueError:
        return None, False
    if m.group(7):
        return naive.replace(tzinfo=timezone.utc), False
    zone = _zone(params.get("TZID", ""))
    return (naive.replace(tzinfo=zone) if zone is not None else naive.astimezone()), False


def _duration(value: str) -> Optional[timedelta]:
    m = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip().upper())
    if not m or not any(m.groups()[1:]):
        return None
    sign = -1 if m.group(1) == "-" else 1
    weeks, days, hours, minutes, seconds = (int(g or 0) for g in m.groups()[1:])
    return sign * timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def read_ics(text: str) -> Dict[str, Any]:
    """{"events": [event, ...], "once_only": [titles whose repeat couldn't be followed], "skipped": n}.
    Each event has what CalendarService.create/sync_external take, with "external_id" = its UID."""
    events: List[Dict[str, Any]] = []
    moved: Dict[str, List[str]] = {}
    once_only: List[str] = []
    skipped = 0
    current: Optional[Dict[str, Any]] = None
    in_alarm = False
    for line in _unfold(text):
        name, params, value = _split(line)
        if name == "BEGIN" and value.upper() == "VEVENT":
            current, in_alarm = {"params": {}, "exdates": [], "alert": None}, False
            continue
        if current is None:
            continue
        if name == "BEGIN" and value.upper() == "VALARM":
            in_alarm = True
            continue
        if name == "END" and value.upper() == "VALARM":
            in_alarm = False
            continue
        if in_alarm:
            if name == "TRIGGER" and current["alert"] is None and params.get("RELATED", "START").upper() == "START":
                span = _duration(value)
                if span is not None and span <= timedelta(0):
                    current["alert"] = int(-span.total_seconds() // 60)
            continue
        if name == "END" and value.upper() == "VEVENT":
            made = _event(current, moved, once_only)
            if made is None:
                skipped += 1
            else:
                events.append(made)
            current = None
            continue
        if name == "EXDATE":
            for part in value.split(","):
                moment, whole = _moment(part, params)
                if moment is not None:
                    current["exdates"].append(moment)
            continue
        current["params"][name] = (params, value)
    # A changed one-off of a repeating event replaces that day of it.
    for event in events:
        if event.get("repeat") and event["external_id"] in moved:
            event["skipped"] = sorted(set(event.get("skipped") or []) | set(moved[event["external_id"]]))
    return {"events": events, "once_only": once_only, "skipped": skipped}


def _event(raw: Dict[str, Any], moved: Dict[str, List[str]], once_only: List[str]) -> Optional[Dict[str, Any]]:
    props = raw["params"]

    def text(key: str) -> str:
        return _unescape(props[key][1]).strip() if key in props else ""

    if text("STATUS").upper() == "CANCELLED" or "DTSTART" not in props:
        return None
    start, whole = _moment(props["DTSTART"][1], props["DTSTART"][0])
    if start is None:
        return None
    end: Optional[datetime] = None
    if "DTEND" in props:
        end, _ = _moment(props["DTEND"][1], props["DTEND"][0])
    elif "DURATION" in props:
        span = _duration(props["DURATION"][1])
        end = start + span if span is not None else None
    if end is None or end <= start:
        end = start + (timedelta(days=1) if whole else timedelta(hours=1))
    uid = text("UID") or f"{text('SUMMARY')}|{iso(start)}"
    if "RECURRENCE-ID" in props:
        recurrence, _ = _moment(props["RECURRENCE-ID"][1], props["RECURRENCE-ID"][0])
        if recurrence is not None:
            moved.setdefault(uid, []).append(recurrence.astimezone().date().isoformat())
            uid = f"{uid}#{recurrence.astimezone().date().isoformat()}"
    rule = None
    if "RRULE" in props and "RECURRENCE-ID" not in props:
        rule = calendar_repeat.from_rrule(props["RRULE"][1], start.astimezone().date())
        if rule is None:
            once_only.append(text("SUMMARY") or "an event")
    link = text("URL")
    if not link:
        found = re.search(r"https://[^\s<>\"]+", text("DESCRIPTION") + " " + text("LOCATION"))
        link = found.group(0) if found and re.search(r"zoom\.us|meet\.google|teams\.microsoft|webex", found.group(0)) else ""
    event: Dict[str, Any] = {
        "external_id": uid[:300],
        "title": (text("SUMMARY") or "Untitled")[:200],
        "start_at": start.astimezone().date().isoformat() if whole else iso(start),
        "end_at": end.astimezone().date().isoformat() if whole else iso(end),
        "all_day": whole,
        "location": text("LOCATION")[:300],
        "description": text("DESCRIPTION")[:4000],
        "link": link[:500],
        "repeat": rule,
        "skipped": sorted({m.astimezone().date().isoformat() for m in raw["exdates"]}),
        "alert": raw.get("alert"),
    }
    return event


# -- writing ----------------------------------------------------------------------------------------------
def _escape(value: str) -> str:
    return (value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts, current = [], b""
    for ch in line:
        piece = ch.encode("utf-8")
        if len(current) + len(piece) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += piece
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def write_ics(events: List[Dict[str, Any]], name: str = "JARVIS") -> str:
    """One .ics file for these events (rows as CalendarService.get returns them, not single days of them).
    A repeating event is written in the PC's own time with no zone, so 7pm stays 7pm in whatever opens it."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JARVIS//Calendar//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_escape(name)}"]
    stamp = _stamp(datetime.now(timezone.utc))
    for event in events:
        start, end = parse_iso(event.get("start_at")), parse_iso(event.get("end_at"))
        if start is None:
            continue
        end = end if end is not None and end > start else start + timedelta(hours=1)
        lines += ["BEGIN:VEVENT", f"UID:{event['id']}@jarvis", f"DTSTAMP:{stamp}"]
        rule = event.get("repeat")
        first = start.astimezone()
        if event.get("all_day"):
            last = (end.astimezone() - timedelta(seconds=1)).date()
            lines.append(f"DTSTART;VALUE=DATE:{first.date().strftime('%Y%m%d')}")
            lines.append(f"DTEND;VALUE=DATE:{(last + timedelta(days=1)).strftime('%Y%m%d')}")
        elif rule:
            lines.append(f"DTSTART:{first.strftime('%Y%m%dT%H%M%S')}")
            lines.append(f"DURATION:PT{max(1, int((end - start).total_seconds() // 60))}M")
        else:
            lines.append(f"DTSTART:{_stamp(start)}")
            lines.append(f"DTEND:{_stamp(end)}")
        if rule:
            lines.append("RRULE:" + calendar_repeat.to_rrule(rule, first.date()))
            for day in event.get("skipped") or []:
                try:
                    d = date.fromisoformat(day)
                except ValueError:
                    continue
                lines.append(f"EXDATE;VALUE=DATE:{d.strftime('%Y%m%d')}" if event.get("all_day")
                             else f"EXDATE:{d.strftime('%Y%m%d')}T{first.strftime('%H%M%S')}")
        lines.append(f"SUMMARY:{_escape(event.get('title', ''))}")
        for key, prop in (("location", "LOCATION"), ("description", "DESCRIPTION"), ("link", "URL")):
            if event.get(key):
                lines.append(f"{prop}:{_escape(event[key]) if prop != 'URL' else event[key]}")
        if event.get("alert"):
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_escape(event.get('title', ''))}",
                      f"TRIGGER:-PT{int(event['alert'])}M", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


# -- calendar addresses -----------------------------------------------------------------------------------
class FeedError(Exception):
    pass


def _clean_address(url: str) -> str:
    url = (url or "").strip().strip("<>\"'")
    if url.lower().startswith("webcal://"):
        url = "https://" + url[9:]
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise FeedError("That isn't a calendar address. It starts with https:// or webcal:// and usually ends in .ics.")
    return url


def _public(host: str) -> None:
    """Refuse addresses on this PC or the local network: only the public internet is read."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise FeedError(f"I can't find {host}.")
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if not address.is_global:
            raise FeedError("That address is on this PC or your local network; I only read calendar addresses "
                            "on the internet.")


async def fetch(url: str) -> str:
    """The calendar at that address (read-only, at most 5 MB)."""
    import httpx

    url = _clean_address(url)
    host = urlparse(url).hostname or ""
    await asyncio.get_event_loop().run_in_executor(None, _public, host)
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False,
                                     headers={"User-Agent": "JARVIS-calendar/1.0", "Accept": "text/calendar"}) as client:
            for _hop in range(4):
                async with client.stream("GET", url) as response:
                    if response.status_code in (301, 302, 303, 307, 308) and response.headers.get("location"):
                        url = _clean_address(str(response.url.join(response.headers["location"])))
                        await asyncio.get_event_loop().run_in_executor(None, _public, urlparse(url).hostname or "")
                        continue
                    if response.status_code in (401, 403, 404):
                        raise FeedError("The calendar address was refused (it may have been reset). "
                                        "Copy the secret iCal address again.")
                    if response.status_code >= 400:
                        raise FeedError(f"The calendar's site answered {response.status_code}.")
                    data = b""
                    async for chunk in response.aiter_bytes():
                        data += chunk
                        if len(data) > MAX_BYTES:
                            raise FeedError("That calendar is bigger than 5 MB.")
                    text = data.decode("utf-8", errors="replace")
                    if "BEGIN:VCALENDAR" not in text[:2000].upper():
                        raise FeedError("That address isn't a calendar (no iCal data came back). Use the "
                                        "“secret address in iCal format”.")
                    return text
            raise FeedError("The calendar address redirected too many times.")
    except FeedError:
        raise
    except Exception as exc:
        raise FeedError(f"Couldn't read the calendar: {type(exc).__name__}.")


class CalendarFeeds:
    """Calendar addresses, read every 30 minutes into the calendar (source "feed:<id>")."""

    def __init__(self, calendar, settings_store, audit=None, fetcher=None) -> None:
        self.calendar = calendar
        self.settings_store = settings_store
        self.audit = audit
        self.fetch = fetcher or fetch
        self._task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()

    async def _all(self) -> List[Dict[str, Any]]:
        return list(await self.settings_store.get(FEEDS_SETTING, []) or [])

    async def _save(self, feeds: List[Dict[str, Any]]) -> None:
        await self.settings_store.set(FEEDS_SETTING, feeds, actor="jarvis")

    @staticmethod
    def shown(feed: Dict[str, Any]) -> Dict[str, Any]:
        """What the screen and the AI may see: never the address itself."""
        return {k: feed.get(k) for k in ("id", "name", "site", "added", "checked", "problem", "count")}

    async def list(self) -> List[Dict[str, Any]]:
        return [self.shown(f) for f in await self._all()]

    async def add(self, url: str, name: str = "") -> Dict[str, Any]:
        from ..core.secrets import seal

        url = _clean_address(url)
        feeds = await self._all()
        if len(feeds) >= MAX_FEEDS:
            raise FeedError(f"That's {MAX_FEEDS} calendar addresses already; remove one first.")
        text = await self.fetch(url)                      # checked before it's kept
        found = read_ics(text)
        site = urlparse(url).hostname or ""
        feed = {"id": new_id("cal")[:20], "name": (" ".join((name or "").split()) or _name_of(text, site))[:60],
                "site": site, "url": seal(url), "added": now_iso(), "checked": "", "problem": "", "count": 0}
        feeds.append(feed)
        await self._save(feeds)
        await self._apply(feed, found)
        await self._save([feed if f["id"] == feed["id"] else f for f in await self._all()])
        if self.audit is not None:
            await self.audit.record("calendar.feed_added", subject=feed["name"], detail={"site": site})
        return self.shown(feed)

    async def remove(self, feed_id: str) -> bool:
        feeds = await self._all()
        kept = [f for f in feeds if f["id"] != feed_id]
        if len(kept) == len(feeds):
            return False
        await self._save(kept)
        await self.calendar.forget_source(f"feed:{feed_id}")
        if self.audit is not None:
            gone = next(f for f in feeds if f["id"] == feed_id)
            await self.audit.record("calendar.feed_removed", subject=gone.get("name", ""), detail={"site": gone.get("site")})
        return True

    async def _apply(self, feed: Dict[str, Any], found: Dict[str, Any]) -> None:
        result = await self.calendar.sync_external(found["events"], f"feed:{feed['id']}", remove_missing=True)
        feed["checked"], feed["problem"] = now_iso(), ""
        feed["count"] = len(found["events"])
        logger.info("calendar address %s: %s", feed.get("site"), result)

    async def refresh(self) -> List[Dict[str, Any]]:
        from ..core.secrets import unseal

        async with self._lock:
            feeds = await self._all()
            for feed in feeds:
                try:
                    text = await self.fetch(unseal(feed["url"]))
                    await self._apply(feed, read_ics(text))
                except (FeedError, ValueError) as exc:
                    feed["problem"] = str(exc)[:200]
                    feed["checked"] = now_iso()
                except Exception:
                    feed["problem"] = "Couldn't read it this time."
                    logger.debug("calendar address refresh failed", exc_info=True)
            # Keep anything added or removed meanwhile as it is.
            current = {f["id"]: f for f in await self._all()}
            await self._save([next((n for n in feeds if n["id"] == fid), f) for fid, f in current.items()])
            return await self.list()

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="calendar-feeds")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(90)
        while True:
            try:
                if await self._all():
                    await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("calendar addresses round failed", exc_info=True)
            await asyncio.sleep(REFRESH_SECONDS)


def _name_of(text: str, site: str) -> str:
    m = re.search(r"^X-WR-CALNAME:(.+)$", text, re.M)
    if m and m.group(1).strip():
        return _unescape(m.group(1).strip())
    return {"calendar.google.com": "Google Calendar", "outlook.office365.com": "Outlook",
            "outlook.live.com": "Outlook"}.get(site, "") or ("iCloud" if site.endswith("icloud.com") else site)


__all__ = ["read_ics", "write_ics", "CalendarFeeds", "FeedError", "fetch"]
