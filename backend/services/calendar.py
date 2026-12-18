"""
Calendar service.

Local-first: events live in JARVIS's own database, so the calendar works with
no accounts connected. Calendar files (.ics) and calendar addresses sync *into*
this store (services/calendar_files.py), which keeps one query path for
everything downstream -- the briefing, meeting prep, automations and the AI's
context.

Repeating events ("football every Tuesday at 7pm") are one row with a rule
(services/calendar_repeat.py); each time it happens is worked out when asked,
in the PC's own time, so 7pm stays 7pm when the clocks change. One of them has
an id of its own, "<event id>@<YYYY-MM-DD>": cancelling or moving that id
changes that day only (the day is skipped, and a moved one becomes an event of
its own).

The watcher publishes `calendar.upcoming` as events approach, which is what
"15 minutes before my next meeting" automations trigger on, and puts up a
notification (said out loud, see announcer.py) at the event's alert.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core.events import Events, bus
from ..core.util import iso, new_id, now_iso, parse_iso, utcnow
from ..db.database import dumps, loads
from . import calendar_repeat

logger = logging.getLogger("jarvis.calendar")

LEAD_TIMES = [60, 30, 15, 5, 1]  # minutes before an event that we announce
ALERTS = [0, 5, 10, 15, 30, 60, 120, 1440, 2880]   # what "remind me … before" can be (0 = none)
LOOK_AHEAD_MIN = 24 * 60 * 2 + 30


def wall(day: date, clock: time) -> datetime:
    """That day and time where the PC is, as an aware datetime (summer time and all)."""
    return datetime.combine(day, clock.replace(tzinfo=None)).astimezone()


def local(moment: Optional[datetime]) -> Optional[datetime]:
    return moment.astimezone() if moment is not None else None


def _utc_text(value: Any) -> Optional[str]:
    moment = parse_iso(value)
    return iso(moment) if moment is not None else None


def occurrence_id(series_id: str, day: date) -> str:
    return f"{series_id}@{day.isoformat()}"


def split_id(event_id: str) -> Tuple[str, Optional[date]]:
    """("evt_x", None) for an event, ("evt_x", the day) for one time a repeating one happens."""
    series, _, day = (event_id or "").partition("@")
    if not day:
        return series, None
    try:
        return series, date.fromisoformat(day[:10])
    except ValueError:
        return series, None


def nice_alert(minutes: Optional[int]) -> str:
    if minutes is None:
        return "15 and 5 minutes before"
    if minutes == 0:
        return "no alert"
    if minutes % 1440 == 0:
        days = minutes // 1440
        return "a day before" if days == 1 else f"{days} days before"
    if minutes % 60 == 0:
        hours = minutes // 60
        return "an hour before" if hours == 1 else f"{hours} hours before"
    return f"{minutes} minutes before"


class CalendarService:
    def __init__(self, db, activity, notifications=None):
        self.db = db
        self.activity = activity
        self.notifications = notifications
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._announced: Dict[str, set] = {}

    # ==================================================================
    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._watch(), name="calendar-watcher")
        logger.info("calendar watcher started")

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    @property
    def running(self) -> bool:
        return self._running and self._task is not None and not self._task.done()

    async def _watch(self) -> None:
        while self._running:
            try:
                await self._check_upcoming()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("calendar watch failed")
            await asyncio.sleep(60)

    @staticmethod
    def _notify_at(event: Dict[str, Any]) -> Dict[int, bool]:
        """{minutes before: said out loud} for this event's notifications."""
        alert = event.get("alert")
        if alert is None:
            return {} if event.get("all_day") else {15: True, 5: False}
        return {int(alert): True} if int(alert) > 0 else {}

    async def _check_upcoming(self, now: Optional[datetime] = None) -> None:
        now = now or utcnow()
        events = await self.occurrences(now - timedelta(minutes=1), now + timedelta(minutes=LOOK_AHEAD_MIN),
                                        starting_only=True)
        seen = set()
        for event in events:
            start = parse_iso(event["start_at"])
            if start is None:
                continue
            seen.add(event["id"])
            minutes_until = int((start - now).total_seconds() // 60)
            notify = self._notify_at(event)
            leads = sorted(set(notify) | (set() if event.get("all_day") else set(LEAD_TIMES)), reverse=True)
            announced = self._announced.setdefault(event["id"], set())
            due = [lead for lead in leads if minutes_until <= lead and lead not in announced]
            if not due:
                continue
            lead = min(due)
            announced.update(l for l in leads if l >= lead)       # one at a time, never a burst of old ones
            if lead in LEAD_TIMES and not event.get("all_day"):
                bus.publish("calendar.upcoming", {**event, "minutes_until": minutes_until, "lead": lead},
                            source="calendar")
            if lead in notify and self.notifications:
                await self._notify(event, start, minutes_until, lead, notify[lead])

        for event_id in list(self._announced):                      # forget events that have passed
            if event_id not in seen:
                self._announced.pop(event_id, None)

    async def _notify(self, event: Dict[str, Any], start: datetime, minutes_until: int, lead: int, say: bool) -> None:
        title = event["title"]
        if minutes_until >= 120 or event.get("all_day"):
            when = when_words(event)
            heading, spoken = f"{title} {when}", f"Coming up: {title}, {when}."
        else:
            span = f"{minutes_until} minute{'s' if minutes_until != 1 else ''}"
            heading = f"{title} in {span}"
            spoken = f"{title} starts in {span}" + (f", at {event['location']}" if event.get("location") else "") + "."
        await self.notifications.create(
            title=heading,
            body=event.get("link") or event.get("location") or "",
            priority="high" if lead <= 5 else "normal",
            source="calendar",
            action={"kind": "open_event", "event_id": event["id"], "link": event.get("link")},
            say=spoken if say else "",
        )

    # ==================================================================
    async def create(
        self,
        title: str,
        start_at: str,
        end_at: Optional[str] = None,
        location: str = "",
        link: str = "",
        description: str = "",
        attendees: Optional[List[str]] = None,
        all_day: bool = False,
        source: str = "local",
        external_id: Optional[str] = None,
        repeat: Optional[Dict[str, Any]] = None,
        alert: Optional[int] = None,
        skipped: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        title = " ".join((title or "").split())[:200]
        if not title:
            raise ValueError("An event needs a name.")
        start = parse_iso(start_at)
        if start is None:
            raise ValueError(f"'{start_at}' is not a valid date/time.")
        end = parse_iso(end_at) if end_at else None
        if all_day:
            # Midnight to midnight where the PC is; the end is the midnight after the last day.
            first = _day_of(start_at)
            last = _day_of(end_at, end=True) if end_at else first
            start = wall(first, time(0))
            end = wall(max(last, first) + timedelta(days=1), time(0))
        if end is None or end < start:
            end = start + timedelta(hours=1)
        rule = calendar_repeat.clean(repeat)
        event_id = new_id("evt")
        await self.db.execute(
            "INSERT INTO calendar_events (id, title, start_at, end_at, all_day, location, link,"
            " description, attendees, source, external_id, created_at, updated_at, repeat, skipped, alert)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                event_id, title, iso(start), iso(end), 1 if all_day else 0, location or "", link or "",
                description or "", dumps(attendees or []), source, external_id, now_iso(), now_iso(),
                dumps(rule) if rule else "", dumps(sorted(set(skipped or []))), _alert(alert),
            ),
        )
        record = await self.get(event_id)
        bus.publish(Events.CALENDAR_CHANGED, {"action": "created", "event": record}, source="calendar")
        await self.activity.record(f"Event created: {title}", source="calendar")
        return record

    async def update(self, event_id: str, **fields: Any) -> Dict[str, Any]:
        """Change an event. An id with "@day" changes that one day only: it's skipped in the series and
        becomes an event of its own with the changes."""
        series, day = split_id(event_id)
        if day is not None:
            return await self._update_one(series, day, fields)
        allowed = {"title", "start_at", "end_at", "location", "link", "description", "attendees", "all_day",
                   "repeat", "alert", "skipped"}
        # None leaves a field as it is, except the alert and the repeat, where None means "the usual" / "once".
        updates = {k: v for k, v in fields.items() if k in allowed and (v is not None or k in ("alert", "repeat"))}
        if not updates:
            return await self.get(series)
        if "attendees" in updates:
            updates["attendees"] = dumps(updates["attendees"] or [])
        if "all_day" in updates:
            updates["all_day"] = 1 if updates["all_day"] else 0
        for key in ("start_at", "end_at"):
            if key in updates:
                text = str(updates[key] or "").strip()
                # A plain date (an all-day event from a calendar file): that day's midnight here.
                updates[key] = (iso(wall(date.fromisoformat(text), time(0)))
                                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else _utc_text(text))
                if updates[key] is None:
                    raise ValueError(f"'{fields[key]}' is not a valid date/time.")
        if "repeat" in updates:
            rule = calendar_repeat.clean(updates["repeat"])
            updates["repeat"] = dumps(rule) if rule else ""
        if "skipped" in updates:
            updates["skipped"] = dumps(sorted(set(updates["skipped"] or [])))
        if "alert" in updates:
            updates["alert"] = _alert(updates["alert"])
        if "start_at" in updates and "end_at" not in updates:
            # Moving it keeps how long it lasts.
            before = await self.get(series)
            old_start, old_end = parse_iso(before.get("start_at")), parse_iso(before.get("end_at"))
            if old_start and old_end:
                updates["end_at"] = iso(parse_iso(updates["start_at"]) + (old_end - old_start))
        assignments = ", ".join(f"{key} = ?" for key in updates)
        await self.db.execute(
            f"UPDATE calendar_events SET {assignments}, updated_at = ? WHERE id = ?",
            (*updates.values(), now_iso(), series),
        )
        record = await self.get(series)
        bus.publish(Events.CALENDAR_CHANGED, {"action": "updated", "event": record}, source="calendar")
        return record

    async def _update_one(self, series: str, day: date, fields: Dict[str, Any]) -> Dict[str, Any]:
        whole = await self.get(series)
        one = await self.get(occurrence_id(series, day))
        if not whole or not one:
            return {}
        fields = _plain_days(fields)
        await self.skip(series, day, quiet=True)
        start = parse_iso(fields.get("start_at")) if fields.get("start_at") else parse_iso(one["start_at"])
        end = parse_iso(fields.get("end_at")) if fields.get("end_at") else None
        if end is None:
            end = start + (parse_iso(one["end_at"]) - parse_iso(one["start_at"]))
        return await self.create(
            title=fields.get("title") or one["title"], start_at=iso(start), end_at=iso(end),
            location=one["location"] if fields.get("location") is None else fields["location"],
            link=one["link"] if fields.get("link") is None else fields["link"],
            description=one["description"] if fields.get("description") is None else fields["description"],
            attendees=one["attendees"], all_day=bool(fields.get("all_day", one["all_day"])),
            alert=fields["alert"] if "alert" in fields else one.get("alert"),
        )

    async def update_every_time(self, occurrence: str, **fields: Any) -> Dict[str, Any]:
        """Change every time a repeating event happens, from one of them ("move all of them to 8pm"): a new start
        moves the series by the same amount (a weekly one on a single day moves to the new weekday)."""
        series, day = split_id(occurrence)
        one, whole = await self.get(occurrence), await self.get(series)
        if not one or not whole:
            return {}
        given_rule = "repeat" in fields                   # the screen sends the rule it shows: taken as it is
        fields = _plain_days(fields)
        if fields.get("start_at"):
            new_start = parse_iso(fields["start_at"])
            if new_start is None:
                raise ValueError(f"'{fields['start_at']}' is not a valid date/time.")
            new_end = parse_iso(fields.get("end_at")) if fields.get("end_at") else None
            shift = new_start - parse_iso(one["start_at"])
            first = parse_iso(whole["start_at"]) + shift
            length = (new_end - new_start) if new_end and new_end > new_start else \
                parse_iso(whole["end_at"]) - parse_iso(whole["start_at"])
            fields["start_at"], fields["end_at"] = iso(first), iso(first + length)
            moved_days = (local(first).date() - local(parse_iso(whole["start_at"])).date()).days
            rule = dict(whole.get("repeat") or {})
            if moved_days and not given_rule and rule.get("every") == "week":
                days = rule.get("days") or [local(parse_iso(whole["start_at"])).weekday()]
                rule["days"] = sorted({(d + moved_days) % 7 for d in days})
                fields["repeat"] = rule
            if moved_days and whole.get("skipped") and "skipped" not in fields:
                # A day cancelled before moves with the rest, so it stays cancelled.
                fields["skipped"] = [(date.fromisoformat(d) + timedelta(days=moved_days)).isoformat()
                                     for d in whole["skipped"]]
        return await self.update(series, **fields)

    async def skip(self, series: str, day: date, quiet: bool = False) -> bool:
        """That day of a repeating event doesn't happen."""
        whole = await self.get(series)
        if not whole or not whole.get("repeat"):
            return False
        skipped = sorted(set(whole.get("skipped") or []) | {day.isoformat()})
        await self.db.execute("UPDATE calendar_events SET skipped = ?, updated_at = ? WHERE id = ?",
                              (dumps(skipped), now_iso(), series))
        if not quiet:
            record = await self.get(series)
            bus.publish(Events.CALENDAR_CHANGED, {"action": "updated", "event": record}, source="calendar")
            await self.activity.record(f"Event skipped on {day.isoformat()}: {whole.get('title')}", source="calendar")
        return True

    async def end_series(self, series: str, day: date) -> Dict[str, Any]:
        """A repeating event stops: `day` and everything after it are gone."""
        whole = await self.get(series)
        if not whole or not whole.get("repeat"):
            return {}
        first = local(parse_iso(whole["start_at"])).date()
        if day <= first:
            await self.delete(series)
            return {"deleted": True}
        rule = dict(whole["repeat"])
        rule.pop("count", None)
        rule["until"] = (day - timedelta(days=1)).isoformat()
        return await self.update(series, repeat=rule)

    async def delete(self, event_id: str) -> bool:
        """Delete an event; an id with "@day" cancels that day only."""
        series, day = split_id(event_id)
        if day is not None:
            return await self.skip(series, day)
        record = await self.get(series)
        deleted = await self.db.execute("DELETE FROM calendar_events WHERE id = ?", (series,)) > 0
        if deleted:
            bus.publish(Events.CALENDAR_CHANGED, {"action": "deleted", "event": record}, source="calendar")
            await self.activity.record(f"Event cancelled: {record.get('title')}", source="calendar")
        return deleted

    # ==================================================================
    async def get(self, event_id: str) -> Dict[str, Any]:
        series, day = split_id(event_id)
        row = await self.db.fetch_one("SELECT * FROM calendar_events WHERE id = ?", (series,))
        if not row:
            return {}
        record = _decode(row)
        if day is None:
            return record
        for one in self._expand(record, wall(day, time(0)) - timedelta(days=1), wall(day, time(0)) + timedelta(days=2)):
            if one.get("occurrence") == day.isoformat():
                return one
        return {}

    async def occurrences(self, start: Any, end: Any, starting_only: bool = False) -> List[Dict[str, Any]]:
        """Everything on the calendar between two moments, each time a repeating event happens included, in
        order. Events that started before `start` and are still going count, unless `starting_only`."""
        begin, finish = parse_iso(start), parse_iso(end)
        if begin is None or finish is None:
            return []
        rows = await self.db.fetch_all(
            "SELECT * FROM calendar_events WHERE start_at < ? AND"
            " (repeat != '' OR " + ("start_at >= ?" if starting_only else "COALESCE(end_at, start_at) > ?") + ")",
            (iso(finish), iso(begin)),
        )
        found: List[Dict[str, Any]] = []
        for row in rows:
            for one in self._expand(_decode(row), begin, finish):
                one_start = parse_iso(one["start_at"])
                if starting_only and one_start < begin:
                    continue
                found.append(one)
        found.sort(key=lambda e: (e["start_at"], not e.get("all_day"), e["title"].lower()))
        return found

    @staticmethod
    def _expand(event: Dict[str, Any], begin: datetime, finish: datetime) -> Iterable[Dict[str, Any]]:
        start, end = parse_iso(event["start_at"]), parse_iso(event.get("end_at"))
        if start is None:
            return
        end = end if end is not None and end > start else start + timedelta(hours=1)
        rule = event.get("repeat")
        if not rule:
            if start < finish and (end > begin or start >= begin):
                yield event
            return
        length = end - start
        first = local(start)
        clock = time(0) if event.get("all_day") else first.time().replace(tzinfo=None)
        from_day = local(begin - length).date()
        skipped = set(event.get("skipped") or [])
        for day in calendar_repeat.dates(rule, first.date(), local(finish).date()):
            if day < from_day or day.isoformat() in skipped:
                continue
            one_start = wall(day, clock)
            if event.get("all_day"):
                one_end = wall(day + timedelta(days=max(1, round(length.total_seconds() / 86400))), time(0))
            else:
                one_end = one_start + length
            if one_start < finish and one_end > begin:
                yield {**event, "id": occurrence_id(event["id"], day), "series_id": event["id"],
                       "occurrence": day.isoformat(), "start_at": iso(one_start), "end_at": iso(one_end)}

    async def upcoming(self, limit: int = 10, hours: int = 24 * 7) -> List[Dict[str, Any]]:
        now = utcnow()
        return (await self.occurrences(now, now + timedelta(hours=hours), starting_only=True))[:max(0, limit)]

    async def next_event(self) -> Optional[Dict[str, Any]]:
        events = await self.upcoming(limit=1, hours=24 * 60)
        return events[0] if events else None

    async def range(self, start: str, end: str) -> List[Dict[str, Any]]:
        """What's on between two moments (anything still going at `start` included)."""
        return await self.occurrences(start, end)

    async def day(self, day: date) -> List[Dict[str, Any]]:
        return await self.occurrences(wall(day, time(0)), wall(day + timedelta(days=1), time(0)))

    async def today(self) -> List[Dict[str, Any]]:
        return await self.day(utcnow().astimezone().date())

    async def search(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT * FROM calendar_events WHERE title LIKE ? OR description LIKE ? OR location LIKE ?"
            " ORDER BY start_at DESC LIMIT ?",
            (f"%{query}%", f"%{query}%", f"%{query}%", limit),
        )
        return [_decode(r) for r in rows]

    async def find(self, words: str, days: int = 400, past_days: int = 0) -> List[Dict[str, Any]]:
        """Events whose name has these words ("the dentist", "football"): the next time each happens
        (or the last, for one that's over), soonest first."""
        wanted = _words(words)
        if not wanted:
            return []
        rows = await self.db.fetch_all("SELECT * FROM calendar_events ORDER BY start_at")
        matching = [_decode(r) for r in rows if wanted <= _words(r["title"])]
        if not matching:
            return []
        now = utcnow()
        found: List[Dict[str, Any]] = []
        for event in matching:
            soon = next(iter(self._expand(event, now - timedelta(days=past_days), now + timedelta(days=days))), None)
            if soon is not None:
                found.append(soon)
        if not found and past_days == 0:
            # Nothing coming up: the most recent one in the last month ("when was the dentist?").
            recent = [e for e in matching if not e.get("repeat") and parse_iso(e["start_at"])
                      and now - timedelta(days=30) <= parse_iso(e["start_at"]) < now]
            found = recent[-1:]
        found.sort(key=lambda e: e["start_at"])
        return found

    async def stats(self) -> Dict[str, Any]:
        return {
            "total": int(await self.db.fetch_value("SELECT COUNT(*) FROM calendar_events", default=0)),
            "repeating": int(await self.db.fetch_value("SELECT COUNT(*) FROM calendar_events WHERE repeat != ''",
                                                       default=0)),
            "upcoming": len(await self.upcoming(limit=100)),
            "next": await self.next_event(),
            "watcher_running": self.running,
        }

    # ==================================================================
    async def sync_external(self, events: List[Dict[str, Any]], source: str,
                            remove_missing: bool = False) -> Dict[str, int]:
        """Upsert events pulled from a calendar file or address by external_id. With `remove_missing`, events
        from that source that are no longer there are removed (a calendar address is the whole calendar)."""
        created = updated = removed = 0
        keep = set()
        for event in events:
            external_id = str(event.get("external_id") or event.get("id") or "")
            if not external_id:
                continue
            keep.add(external_id)
            existing = await self.db.fetch_one(
                "SELECT id FROM calendar_events WHERE source = ? AND external_id = ?",
                (source, external_id),
            )
            fields = {key: event.get(key) for key in ("title", "start_at", "end_at", "location", "link",
                                                      "description", "attendees", "all_day", "repeat", "skipped")}
            if existing:
                await self.update(existing["id"], **{k: v for k, v in fields.items() if v is not None})
                updated += 1
            else:
                try:
                    await self.create(
                        title=event.get("title") or "Untitled",
                        start_at=event.get("start_at") or now_iso(),
                        end_at=event.get("end_at"),
                        location=event.get("location") or "",
                        link=event.get("link") or "",
                        description=event.get("description") or "",
                        attendees=event.get("attendees"),
                        all_day=bool(event.get("all_day")),
                        repeat=event.get("repeat"),
                        skipped=event.get("skipped"),
                        alert=event.get("alert"),
                        source=source,
                        external_id=external_id,
                    )
                    created += 1
                except ValueError:
                    continue
        if remove_missing:
            rows = await self.db.fetch_all("SELECT id, external_id FROM calendar_events WHERE source = ?", (source,))
            for row in rows:
                if row["external_id"] not in keep:
                    await self.db.execute("DELETE FROM calendar_events WHERE id = ?", (row["id"],))
                    removed += 1
            if removed:
                bus.publish(Events.CALENDAR_CHANGED, {"action": "deleted", "source": source}, source="calendar")
        await self.activity.record(
            f"Calendar synchronised from {source}: {created} new, {updated} updated"
            + (f", {removed} removed." if removed else "."), source="calendar"
        )
        return {"created": created, "updated": updated, "removed": removed}

    async def forget_source(self, source: str) -> int:
        removed = await self.db.execute("DELETE FROM calendar_events WHERE source = ?", (source,))
        if removed:
            bus.publish(Events.CALENDAR_CHANGED, {"action": "deleted", "source": source}, source="calendar")
        return int(removed or 0)


# -- words --------------------------------------------------------------------------------------------
_SMALL = {"the", "a", "an", "my", "our", "with", "at", "to", "for", "of", "on", "in", "and", "appointment",
          "meeting", "event", "session", "call", "thing"}


def _words(text: str) -> set:
    """The words that name it, loosely: "the dentist's" and "Dentist" match, "meetings" and "meeting" too."""
    words = set(re.findall(r"[a-z0-9']+", (text or "").lower().replace("’", "'")))
    words = {w[:-2] if w.endswith("'s") else w.strip("'") for w in words}
    words = {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words}
    return {w for w in words if w} - _SMALL - {w[:-1] for w in _SMALL if w.endswith("s")}


def _plain_days(fields: Dict[str, Any]) -> Dict[str, Any]:
    """A start or end written as a plain date (an all-day event from the screen): that day's midnight here."""
    out = dict(fields)
    for key in ("start_at", "end_at"):
        text = str(out.get(key) or "").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            out[key] = iso(wall(date.fromisoformat(text), time(0)))
    return out


def _day_of(value: Any, end: bool = False) -> date:
    """The day a date or a time is on where the PC is. An end given as a plain date is the day after the last
    one (as calendar files write it); an end given as a time is on its last day."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        day = date.fromisoformat(text)
        return day - timedelta(days=1) if end else day
    moment = parse_iso(text)
    if moment is None:
        raise ValueError(f"'{value}' is not a valid date.")
    if end:
        moment = moment - timedelta(seconds=1)
    return local(moment).date()


def _alert(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    minutes = max(0, min(int(value), 7 * 1440))
    return minutes


def when_words(event: Dict[str, Any], today: Optional[date] = None) -> str:
    """"today at 15:00", "tomorrow, all day", "on Friday 12 December at 19:30"."""
    start = local(parse_iso(event.get("start_at")))
    if start is None:
        return ""
    today = today or datetime.now().date()
    day = start.date()
    if day == today:
        said = "today"
    elif day == today + timedelta(days=1):
        said = "tomorrow"
    elif today < day < today + timedelta(days=7):
        said = f"on {day.strftime('%A')}"
    else:
        said = f"on {day.strftime('%A')} {day.day} {day.strftime('%B')}" + (f" {day.year}" if day.year != today.year else "")
    if event.get("all_day"):
        end = local(parse_iso(event.get("end_at")))
        last = (end - timedelta(seconds=1)).date() if end else day
        if last > day:
            return f"{said} to {last.strftime('%A')} {last.day} {last.strftime('%B')}"
        return f"{said}, all day"
    from ..core.util import clock as say_clock

    return f"{said} at {say_clock(start)}"


def _decode(row: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(row)
    item["attendees"] = loads(item.get("attendees"), [])
    item["all_day"] = bool(item.get("all_day"))
    rule = calendar_repeat.clean(loads(item.get("repeat") or "", None)) if item.get("repeat") else None
    item["repeat"] = rule
    item["skipped"] = loads(item.get("skipped") or "[]", []) or []
    item["alert"] = item.get("alert") if item.get("alert") is not None else None
    if rule:
        start = local(parse_iso(item.get("start_at")))
        item["repeat_text"] = calendar_repeat.describe(rule, start.date()) if start else ""
    else:
        item["repeat_text"] = ""
    return item


__all__ = ["CalendarService", "ALERTS", "LEAD_TIMES", "nice_alert", "occurrence_id", "split_id", "wall",
           "when_words"]
