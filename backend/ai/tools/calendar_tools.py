"""The calendar, said plainly (2.0.3):

  "what's on today?", "what have I got on Friday?", "what does my weekend look like?", "what's my next meeting?",
  "am I free on Thursday afternoon?", "when's the dentist?", "add the dentist on Friday at 3pm to my calendar",
  "put football every Tuesday at 7pm in my calendar", "schedule lunch with Sam tomorrow at 1 for 90 minutes",
  "move the dentist to 4pm", "cancel football this week", "cancel football for good".

Adding, moving and cancelling go through the registry like any other change: calendar.write isn't on by default,
so JARVIS shows exactly what it will do and asks first. A phrase about an event by name is only taken as one when
an event by that name is on the calendar ("cancel the build" is something else). Events from a calendar address
(Google, Outlook, iCloud) are read-only here: they're changed where they came from.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from ...core.util import iso, parse_iso
from ...services import calendar_repeat, calendar_words
from ...services.calendar import nice_alert, when_words
from .registry import ToolRegistry, fail, ok

_PARTS = {"morning": (time(6), time(12)), "afternoon": (time(12), time(17)), "evening": (time(17), time(23)),
          "tonight": (time(17), time(23, 59)), "night": (time(17), time(23, 59))}


def _local(value: Any) -> Optional[datetime]:
    moment = parse_iso(value)
    return moment.astimezone() if moment else None


def slim(event: Dict[str, Any]) -> Dict[str, Any]:
    return {key: event.get(key) for key in ("id", "series_id", "title", "start_at", "end_at", "all_day", "location",
                                            "link", "attendees", "repeat_text", "alert", "source")}


def line(event: Dict[str, Any], with_day: bool = False, today: Optional[date] = None) -> str:
    """"15:00-16:00 Dentist (the clinic), every Friday" -- one event, for a list."""
    start, end = _local(event["start_at"]), _local(event.get("end_at"))
    if event.get("all_day"):
        last = (end - timedelta(seconds=1)).date() if end else start.date()
        when = f"all day, until {last.strftime('%A')} {last.day}" if last > start.date() else "all day"
    else:
        when = start.strftime("%H:%M") + (f"-{end.strftime('%H:%M')}" if end and end > start else "")
    if with_day:
        when = when_words(event, today).replace(" at ", ", ") if not event.get("all_day") else when_words(event, today)
    extra = []
    if event.get("location"):
        extra.append(event["location"])
    if with_day:
        said = f"{event['title']}: {when}"
    elif event.get("all_day"):
        said = f"{event['title']} ({when})"                # "Holiday (all day, until Monday 21)"
    else:
        said = f"{when} {event['title']}"
    if extra:
        said += f" ({', '.join(extra)})"
    if event.get("repeat_text"):
        said += f", {event['repeat_text']}"
    if str(event.get("source") or "").startswith("feed:"):
        said += " [from your linked calendar]"
    return said


def listing(events: List[Dict[str, Any]], first: date, last: date, label: str) -> str:
    if not events:
        return f"Nothing on your calendar {('for ' + label) if label in ('today', 'tomorrow', 'this week', 'next week', 'this weekend', 'next weekend', 'this month') else 'on ' + label}."
    if first == last:
        return f"{label[:1].upper() + label[1:]}: " + "; ".join(line(e) for e in events) + "."
    # Something that repeats on several of these days is said once ("Team standup, 09:15-09:30, every weekday
    # (5 times)"), not on every day.
    times: Dict[str, int] = {}
    for event in events:
        if event.get("series_id"):
            times[event["series_id"]] = times.get(event["series_id"], 0) + 1
    parts, said_once, by_day = [], set(), {}            # type: List[str], set, Dict[date, List[Dict[str, Any]]]
    for event in events:
        series = event.get("series_id")
        if series and times[series] > 1:
            if series not in said_once:
                said_once.add(series)
                start, end = _local(event["start_at"]), _local(event.get("end_at"))
                when = "all day" if event.get("all_day") else \
                    start.strftime("%H:%M") + (f"-{end.strftime('%H:%M')}" if end and end > start else "")
                parts.append(f"{event['title']}, {when}, {event.get('repeat_text') or 'repeating'} ({times[series]} times).")
            continue
        start = _local(event["start_at"]).date()
        by_day.setdefault(max(start, first), []).append(event)
    for day in sorted(by_day):
        name = "Today" if day == date.today() else "Tomorrow" if day == date.today() + timedelta(days=1) else \
            f"{day.strftime('%A')} {day.day}"
        parts.append(f"{name}: " + "; ".join(line(e) for e in by_day[day]) + ".")
    return f"{label[:1].upper() + label[1:]}, {len(events)} thing{'s' if len(events) != 1 else ''}:\n" + "\n".join(parts)


def _day_bounds(first: date, last: date) -> Tuple[datetime, datetime]:
    from ...services.calendar import wall
    return wall(first, time(0)), wall(last + timedelta(days=1), time(0))


def _free_answer(events: List[Dict[str, Any]], day: date, label: str, part: str, at: Optional[time]) -> str:
    from ...services.calendar import wall
    if at is not None:
        begin = wall(day, at)
        finish = begin + timedelta(minutes=30)
        span = f"at {at.strftime('%H:%M')}"
    elif part in _PARTS:
        begin, finish = wall(day, _PARTS[part][0]), wall(day, _PARTS[part][1])
        span = f"in the {part}" if part not in ("tonight", "night") else "in the evening"
    else:
        begin, finish = wall(day, time(0)), wall(day + timedelta(days=1), time(0))
        span = ""
    busy = [e for e in events if not e.get("all_day") and _local(e["start_at"]) < finish and _local(e["end_at"]) > begin]
    whole = [e for e in events if e.get("all_day")]
    where = f"{label} {span}".strip()
    if not busy:
        said = f"You're free {where}."
        if whole:
            said += " (All day: " + ", ".join(e["title"] for e in whole) + ".)"
        return said
    return f"Not completely: {where} you have " + "; ".join(line(e) for e in busy) + "."


def _what_new(words: str) -> Optional[calendar_words.NewEvent]:
    return calendar_words.new_event(words or "")


def _create_summary(args: Dict[str, Any]) -> str:
    made = _built(args)
    if isinstance(made, str):
        return f"Add '{args.get('title') or args.get('words')}' to the calendar?"
    return f"Add to your calendar: {describe_new(made)}?"


def describe_new(made: calendar_words.NewEvent) -> str:
    event = {"title": made.title, "start_at": iso(made.start), "end_at": iso(made.end), "all_day": made.all_day}
    said = f"{made.title}, {when_words(event)}"
    if not made.all_day:
        minutes = int((made.end - made.start).total_seconds() // 60)
        if minutes != 60:
            said += f" for {minutes // 60} h {minutes % 60} min".replace(" 0 min", "").replace("0 h ", "")
    if made.repeat:
        said += f", {calendar_repeat.describe(made.repeat, made.start.date())}"
    if made.location:
        said += f", at {made.location}"
    if made.alert is not None:
        said += f" (alert: {nice_alert(made.alert)})"
    return said


def _built(args: Dict[str, Any]):
    """The event from the tool's arguments: the whole sentence if given, else the parts."""
    words = (args.get("words") or "").strip()
    if words:
        made = _what_new(words)
        if made is None:
            return "I couldn't tell the name and the day from that. Say it like “the dentist on Friday at 3pm”."
    else:
        title = (args.get("title") or "").strip()
        start = (args.get("start") or "").strip()
        if not title or not start:
            return "It needs a name and a day."
        joined = start if re.match(r"(?i)(?:on|at|every|from|tomorrow|today|tonight|next|this|in)\b", start) else "on " + start
        made = _what_new(f"{title} {joined}")
        if made is None:
            moment = parse_iso(start)
            if moment is None:
                return f"I couldn't read “{start}” as a day and time."
            moment = moment.astimezone()
            made = calendar_words.NewEvent(title=title[:1].upper() + title[1:], start=moment,
                                           end=moment + timedelta(hours=1))
        else:
            made.title = title[:1].upper() + title[1:]
    if args.get("all_day"):
        made.all_day = True
        made.start = datetime.combine(made.start.date(), time(0)).astimezone()
        made.end = max(made.end, made.start + timedelta(days=1))
        made.end = datetime.combine(made.end.date() if made.end.time() == time(0) else made.end.date() + timedelta(days=1),
                                    time(0)).astimezone()
    if args.get("duration_minutes") and not made.all_day:
        made.end = made.start + timedelta(minutes=max(5, min(int(args["duration_minutes"]), 24 * 60 * 14)))
    if args.get("end") and not made.all_day:
        _, end_t, _ = calendar_words.times_in(str(args["end"]))
        if end_t is not None:
            end = datetime.combine(made.start.date(), end_t).astimezone()
            made.end = end if end > made.start else end + timedelta(days=1)
    if args.get("repeat"):
        rule = calendar_repeat.from_words(str(args["repeat"]), made.start.date())
        if rule is None and str(args["repeat"]).strip().lower() not in ("", "none", "no", "once"):
            return f"I couldn't follow “{args['repeat']}” as a repeat. Say it like “every Tuesday” or “every 2 weeks”."
        made.repeat = rule
    if args.get("alert_minutes") is not None and args.get("alert_minutes") != "":
        made.alert = max(0, int(args["alert_minutes"]))
    for key in ("location",):
        if args.get(key):
            made.location = str(args[key])[:200]
    return made


async def _find_event(service, name: str, on: str = "") -> Tuple[Optional[Dict[str, Any]], str]:
    """(the event meant, or None with why). By id, or by name -- on a given day if one is named."""
    name = (name or "").strip()
    if re.fullmatch(r"evt_[\w-]+(?:@\d{4}-\d{2}-\d{2})?", name):
        found = await service.get(name)
        return (found, "") if found else (None, "There's no such event.")
    matches = await service.find(name)
    if not matches:
        return None, f"I can't find “{name}” on your calendar."
    if on:
        picked = calendar_words.days_asked(on, date.today())
        if picked is not None:
            first, last, label = picked
            begin, finish = _day_bounds(first, last)
            series = {m.get("series_id") or m["id"] for m in matches}
            on_day = [e for e in await service.occurrences(begin, finish)
                      if (e.get("series_id") or e["id"]) in series]
            if not on_day:
                return None, f"“{matches[0]['title']}” isn't on your calendar {label if label in ('today', 'tomorrow') else 'on ' + label}."
            matches = on_day
    titles = {m["title"].lower() for m in matches}
    if len(titles) > 1:
        exact = [m for m in matches if m["title"].lower() == name.lower().removeprefix("the ").strip()] if hasattr(str, "removeprefix") else []
        if len(exact) >= 1:
            return exact[0], ""
        options = "; ".join(f"{m['title']} ({when_words(m)})" for m in matches[:4])
        return None, f"Which one? {options}."
    return matches[0], ""


def _modify_summary(args: Dict[str, Any]) -> str:
    name = args.get("event") or args.get("event_id") or "that event"
    which = args.get("which") or ""
    scope = {"all": " (every time)", "following": " (that one and all after it)"}.get(which, "")
    if args.get("action") == "cancel":
        return f"Cancel {name}{scope}" + (f" on {args['on']}" if args.get("on") else "") + "?"
    changes = [f"to {args['start']}" if args.get("start") else "",
               f"renamed “{args['title']}”" if args.get("title") else "",
               f"at {args['location']}" if args.get("location") else ""]
    return f"Change {name}{scope}: " + ", ".join(c for c in changes if c) + "?"


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "calendar_view",
        "See what's on the calendar. day: any day or span in words ('today', 'tomorrow', 'Friday', 'this weekend', "
        "'next week', 'the 14th', 'this month'); range: next (the next thing), upcoming. free true answers 'am I free' "
        "(add the part of the day or a time in `at`: 'afternoon', '3pm'). Use for 'what's my next meeting', "
        "'what's on today', 'what does my week look like', 'am I free on Thursday afternoon?'.",
        {"type": "object", "properties": {
            "day": {"type": "string"},
            "range": {"type": "string", "enum": ["next", "today", "tomorrow", "week", "upcoming"]},
            "free": {"type": "boolean"},
            "at": {"type": "string"},
            "limit": {"type": "integer"},
        }},
        permission="calendar.read",
        category="calendar schedule diary meetings appointments events",
    )
    async def calendar_view(ctx, day: str = "", range: str = "", free: bool = False, at: str = "", limit: int = 30):
        service = ctx.get("calendar")
        if service is None:
            return fail("The calendar isn't running.")
        if range == "next" and not day:
            event = await service.next_event()
            if not event:
                return ok({"event": None}, "Nothing coming up on your calendar.")
            return ok({"event": slim(event)}, f"Next: {line(event, with_day=True)}.")
        if range == "upcoming" and not day:
            events = await service.upcoming(limit=max(1, min(int(limit or 10), 50)), hours=24 * 30)
            if not events:
                return ok({"events": []}, "Nothing on your calendar in the next 30 days.")
            return ok({"events": [slim(e) for e in events]},
                      "Coming up:\n" + "\n".join(f"• {line(e, with_day=True)}" for e in events))
        words = day or {"week": "this week", "tomorrow": "tomorrow"}.get(range, "") or "today"
        picked = calendar_words.days_asked(words, date.today())
        if picked is None:
            return fail(f"I couldn't tell which day “{words}” is.")
        first, last, label = picked
        begin, finish = _day_bounds(first, last)
        if first == date.today() and not free:
            begin = max(begin, datetime.now().astimezone() - timedelta(hours=1)) if "rest" in words else begin
        events = await service.occurrences(begin, finish)
        if free:
            part = next((p for p in _PARTS if re.search(rf"\b{p}\b", f"{words} {at}", re.I)), "")
            clock, _end, _ = calendar_words.times_in(at or words)
            return ok({"events": [slim(e) for e in events]}, _free_answer(events, first, label, part, clock))
        return ok({"events": [slim(e) for e in events[:max(1, min(int(limit or 30), 100))]]},
                  listing(events, first, last, label))

    @registry.add(
        "calendar_find",
        "When something on the calendar is: 'when's the dentist?', 'when is football?', 'when's my next team call?'.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        permission="calendar.read",
        category="calendar when is event appointment",
    )
    async def calendar_find(ctx, name: str):
        service = ctx.get("calendar")
        if service is None:
            return fail("The calendar isn't running.")
        found = await service.find(name)
        if not found:
            return ok({"events": []}, f"I can't find “{name}” on your calendar.")
        said = []
        for event in found[:3]:
            past = _local(event["start_at"]) < datetime.now().astimezone()
            said.append(f"{event['title']} {'was' if past else 'is'} {when_words(event)}"
                        + (f" ({event['repeat_text']})" if event.get("repeat_text") else "")
                        + (f", at {event['location']}" if event.get("location") else ""))
        return ok({"events": [slim(e) for e in found[:3]]}, ". ".join(said) + ".")

    @registry.add(
        "calendar_create",
        "Add an event to the calendar. Best: `words` = the request as said, e.g. 'dentist on Friday at 3pm', "
        "'football every Tuesday at 7pm until June', 'holiday from the 24th to the 28th', 'team call 2-3pm on the "
        "14th with a reminder an hour before'. Or title + start ('Friday 3pm'), with duration_minutes, end, all_day, "
        "repeat ('every Tuesday'), alert_minutes (minutes before to say so; 0 = none), location.",
        {"type": "object", "properties": {
            "words": {"type": "string"},
            "title": {"type": "string"},
            "start": {"type": "string", "description": "a day and time in words or ISO, e.g. 'Friday at 3pm'"},
            "duration_minutes": {"type": "integer"},
            "end": {"type": "string"},
            "all_day": {"type": "boolean"},
            "repeat": {"type": "string"},
            "alert_minutes": {"type": "integer"},
            "location": {"type": "string"},
            "link": {"type": "string", "description": "Meeting URL"},
            "description": {"type": "string"},
            "attendees": {"type": "array", "items": {"type": "string"}},
        }},
        permission="calendar.write",
        risk=Risk.MEDIUM,
        confirm_summary=_create_summary,
        category="calendar add event appointment meeting schedule",
    )
    async def calendar_create(ctx, words: str = "", title: str = "", start: str = "", duration_minutes: int = 0,
                              end: str = "", all_day: bool = False, repeat: str = "", alert_minutes: Optional[int] = None,
                              location: str = "", link: str = "", description: str = "",
                              attendees: Optional[List[str]] = None):
        service = ctx.get("calendar")
        if service is None:
            return fail("The calendar isn't running.")
        made = _built({"words": words, "title": title, "start": start, "duration_minutes": duration_minutes,
                       "end": end, "all_day": all_day, "repeat": repeat, "alert_minutes": alert_minutes,
                       "location": location})
        if isinstance(made, str):
            return fail(made)
        if made.start < datetime.now().astimezone() - timedelta(minutes=1) and not made.repeat and not made.all_day:
            return fail(f"{when_words({'start_at': iso(made.start)})[0:].capitalize()} has already gone. Which day did you mean?")
        args = made.args()
        record = await service.create(title=args["title"], start_at=args["start_at"], end_at=args["end_at"],
                                      all_day=args["all_day"], repeat=args["repeat"], alert=args["alert"],
                                      location=args["location"], link=link, description=description,
                                      attendees=attendees or [])
        said = f"Added: {describe_new(made)}."
        if made.assumed:
            said += " I took that as " + "; ".join(made.assumed) + "."
        clashes = [e for e in await service.occurrences(record["start_at"], record["end_at"])
                   if (e.get("series_id") or e["id"]) != record["id"] and not e.get("all_day") and not made.all_day]
        if clashes:
            said += " It overlaps " + "; ".join(line(e) for e in clashes[:3]) + "."
        return ok({"event": slim(record)}, said)

    @registry.add(
        "calendar_modify",
        "Move, change or cancel a calendar event, by its name ('the dentist') or id. action: update or cancel. "
        "For a repeating one, which: this (one time: the next, or the one `on` a day), following (that one and all "
        "after), all (every time). start: the new day and/or time in words ('4pm', 'Friday at 10'). Use for "
        "'move the dentist to 4pm', 'cancel football this week', 'cancel football for good'.",
        {"type": "object", "properties": {
            "event": {"type": "string"},
            "event_id": {"type": "string"},
            "action": {"type": "string", "enum": ["update", "cancel"]},
            "which": {"type": "string", "enum": ["this", "following", "all"]},
            "on": {"type": "string"},
            "title": {"type": "string"},
            "start": {"type": "string"},
            "duration_minutes": {"type": "integer"},
            "location": {"type": "string"},
            "link": {"type": "string"},
            "alert_minutes": {"type": "integer"},
            "repeat": {"type": "string", "description": "a new repeat in words, or 'none' to make it a one-off"},
        }, "required": ["action"]},
        permission="calendar.write",
        risk=Risk.MEDIUM,
        risk_for=lambda ctx, a: Risk.HIGH if a.get("action") == "cancel" else None,
        confirm_summary=_modify_summary,
        category="calendar move reschedule cancel change event appointment",
    )
    async def calendar_modify(ctx, action: str, event: str = "", event_id: str = "", which: str = "", on: str = "",
                              title: str = "", start: str = "", duration_minutes: int = 0, location: str = "",
                              link: str = "", alert_minutes: Optional[int] = None, repeat: str = ""):
        service = ctx.get("calendar")
        if service is None:
            return fail("The calendar isn't running.")
        found, why = await _find_event(service, event_id or event, on)
        if found is None:
            return fail(why)
        if str(found.get("source") or "").startswith("feed:"):
            return fail(f"“{found['title']}” comes from a calendar you linked; change it there and I'll see it "
                        "within half an hour.")
        series_id = found.get("series_id") or found["id"]
        repeating = bool(found.get("repeat"))
        which = which or ("this" if repeating else "all")
        day = date.fromisoformat(found["occurrence"]) if found.get("occurrence") else None

        if action == "cancel":
            if repeating and which == "all":
                await service.delete(series_id)
                return ok({"cancelled": "all"}, f"Cancelled {found['title']}, every time ({found['repeat_text']}).")
            if repeating and which == "following" and day is not None:
                await service.end_series(series_id, day)
                return ok({"cancelled": "following"}, f"{found['title']} stops: {when_words(found)} and after are gone.")
            await service.delete(found["id"])
            said = f"Cancelled {found['title']} {when_words(found)}."
            if repeating:
                said += f" The others stay ({found['repeat_text']}); say “cancel {found['title'].lower()} for good” to stop them all."
            return ok({"cancelled": found["id"]}, said)

        changes: Dict[str, Any] = {}
        if title:
            changes["title"] = title
        if location:
            changes["location"] = location
        if link:
            changes["link"] = link
        if alert_minutes is not None:
            changes["alert"] = int(alert_minutes)
        old_start, old_end = _local(found["start_at"]), _local(found["end_at"])
        new_start = None
        if start:
            new_day = calendar_words.day_in(start, date.today())
            new_time, end_time, _ = calendar_words.times_in(start, found["title"])
            if new_day is None and new_time is None:
                return fail(f"I couldn't read “{start}” as a new day or time.")
            new_start = datetime.combine(new_day or old_start.date(), new_time or old_start.time().replace(tzinfo=None)).astimezone()
            length = (old_end - old_start) if old_end else timedelta(hours=1)
            if end_time is not None:
                length = datetime.combine(new_start.date(), end_time).astimezone() - new_start
            changes["start_at"], changes["end_at"] = iso(new_start), iso(new_start + max(length, timedelta(minutes=5)))
        if duration_minutes:
            base = new_start or old_start
            changes["end_at"] = iso(base + timedelta(minutes=max(5, int(duration_minutes))))
        if repeat:
            rule = None if repeat.strip().lower() in ("none", "no", "once", "never") else \
                calendar_repeat.from_words(repeat, (new_start or old_start).date())
            if rule is None and repeat.strip().lower() not in ("none", "no", "once", "never"):
                return fail(f"I couldn't follow “{repeat}” as a repeat.")
            changes["repeat"] = rule
            which = "all"
        if not changes:
            return fail("What should change? A new time, day, name or place.")
        if repeating and which == "following":
            which = "all"                     # changing "from now on": every time (earlier ones are past)
        if repeating and which == "all" and found.get("occurrence"):
            record = await service.update_every_time(found["id"], **changes)
        else:
            record = await service.update(found["id"] if repeating and which == "this" else series_id, **changes)
        if not record:
            return fail("That event couldn't be changed.")
        moved = f"now {when_words(record)}" if "start_at" in changes else "updated"
        scope = " (just that one)" if repeating and which == "this" else " (every time)" if repeating else ""
        return ok({"event": slim(record)}, f"{record['title']} {moved}{scope}.")

    @registry.add(
        "calendar_addresses",
        "Calendars linked by address (Google, Outlook, iCloud: their private iCal address), read every 30 minutes. "
        "action: list, refresh (read them now), remove (with name). Adding one is done on the Calendar screen at "
        "the PC, so the private address never goes into a conversation.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "refresh", "remove"]},
                                          "name": {"type": "string"}}},
        permission="calendar.read",
        risk_for=lambda ctx, a: Risk.MEDIUM if a.get("action") == "remove" else None,
        category="calendar google outlook icloud link sync ical address",
    )
    async def calendar_addresses(ctx, action: str = "list", name: str = ""):
        feeds = ctx.get("calendar_feeds")
        if feeds is None:
            return fail("Linked calendars aren't running.")
        if action == "refresh":
            listed = await feeds.refresh()
        else:
            listed = await feeds.list()
        if action == "remove":
            wanted = (name or "").lower().strip()
            hit = [f for f in listed if wanted and (wanted in f["name"].lower() or wanted in (f.get("site") or ""))]
            if len(hit) != 1:
                return fail("Which one? " + ", ".join(f["name"] for f in listed) if listed else "No calendars are linked.")
            await feeds.remove(hit[0]["id"])
            return ok({"removed": hit[0]["name"]}, f"Unlinked {hit[0]['name']}; its events are off your calendar.")
        if not listed:
            return ok({"feeds": []}, "No calendars are linked. On the Calendar screen at the PC, paste a calendar's "
                                     "private iCal address (Google: Settings → your calendar → “Secret address in iCal "
                                     "format”) and I'll keep it in step.")
        lines = [f"• {f['name']} ({f['site']}): {f['count']} events" + (f" (problem: {f['problem']})" if f.get("problem") else "")
                 for f in listed]
        return ok({"feeds": listed}, "Linked calendars:\n" + "\n".join(lines))


# -- plain phrases -----------------------------------------------------------------------------------------
_CAL = r"(?:calendar|diary|schedule|agenda)"
_DAYWORDS = (r"(?:today|tonight|tomorrow(?:\s+(?:morning|afternoon|evening|night))?|this\s+(?:morning|afternoon|evening|week(?:end)?|month)"
             r"|next\s+week(?:end)?|the\s+weekend|(?:on\s+)?(?:this\s+|next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
             r"(?:\s+(?:morning|afternoon|evening|night))?|(?:on\s+)?the\s+\d{1,2}(?:st|nd|rd|th)(?:\s+of\s+\w+)?"
             r"|(?:on\s+)?\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\w*"
             r"|(?:on\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\w*\s+\d{1,2}(?:st|nd|rd|th)?"
             r"|the\s+rest\s+of\s+(?:the\s+week|today))")
_VIEW = [
    re.compile(rf"what(?:'s|\s+is|\s+have\s+i\s+got|\s+do\s+i\s+have|\s+am\s+i\s+doing|\s+'?s\s+happening|\s+is\s+happening)"
               rf"(?:\s+(?:on|going\s+on|planned|scheduled|coming\s+up|happening))?(?:\s+(?:in|on)\s+my\s+{_CAL})?"
               rf"(?:\s+for)?\s+(?P<day>{_DAYWORDS})(?:\s+(?:on|in)\s+my\s+{_CAL})?", re.I),
    re.compile(rf"what\s+does\s+(?:my\s+)?(?P<day>day|week|weekend|today|tomorrow|next\s+week|this\s+week|(?:monday|tuesday|wednesday|"
               rf"thursday|friday|saturday|sunday))\s+look\s+like(?:\s+(?P<day2>{_DAYWORDS}))?", re.I),
    re.compile(rf"(?:what(?:'s|\s+is)\s+(?:on\s+)?my\s+{_CAL}|(?:show|check|read|give)\s+(?:me\s+)?my\s+{_CAL}|(?:read|check)\s+me\s+my\s+{_CAL})"
               rf"(?:\s+(?:for\s+)?(?P<day>{_DAYWORDS}))?", re.I),
    re.compile(rf"(?:do\s+i\s+have|have\s+i\s+got|is\s+there)\s+anything\s+(?:on\s+|planned\s+|scheduled\s+|in\s+my\s+{_CAL}\s+)?"
               rf"(?:for\s+)?(?P<day>{_DAYWORDS})", re.I),
]
_NEXT = re.compile(r"(?:what(?:'s|\s+is)|when(?:'s|\s+is))\s+(?:my\s+)?next\s+(?:meeting|appointment|event|thing(?:\s+on\s+my\s+calendar)?)"
                   r"|what(?:'s|\s+is)\s+next\s+on\s+my\s+(?:calendar|diary|schedule)", re.I)
_FREE = re.compile(rf"(?:am\s+i|are\s+we)\s+(?P<how>free|busy|available)(?P<rest>(?:\s+(?:on|at|in\s+the|this|next|for|tomorrow|today|tonight)\b.*)?)", re.I)
_WHEN = re.compile(r"when(?:'s|\s+is|\s+are|\s+was|\s+do\s+i\s+have|\s+have\s+i\s+got|\s+am\s+i\s+(?:at|seeing|going\s+to))\s+"
                   r"(?:my\s+|the\s+|our\s+)?(?:next\s+)?(?P<name>[\w'&.\- ]{2,60}?)(?:\s+again|\s+(?:on\s+)?(?:this|next)\s+week)?", re.I)
_ADD = [
    re.compile(rf"(?:add|put|pop|pencil|stick|schedule|book|set\s+up|create|make)\s+(?:in\s+)?(?P<rest>.+?)\s+(?:to|in|on|into)\s+(?:my|the)\s+{_CAL}"
               rf"(?P<tail>(?:\s+.+)?)", re.I),
    re.compile(rf"(?:add|put|create|make|schedule|set\s+up)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:calendar\s+)?(?:event|appointment|entry)\s+"
               rf"(?:for\s+|called\s+|named\s+)?(?P<rest>.+)", re.I),
    re.compile(r"(?:schedule|book)\s+(?P<rest>(?!a\s+(?:reminder|task|message|post|tweet|email|text|call\s+with\s+discord))(?!an?\s+automation)"
               r"(?!the\s+(?:post|email|message|build|task)).+)", re.I),
]
_MOVE = re.compile(r"(?:move|reschedule|push|shift|change|put\s+back|bring\s+forward)\s+(?:my\s+|the\s+|our\s+)?(?P<name>.+?)"
                   r"(?P<scope>\s+(?:this|next)\s+week|\s+(?:on\s+)?(?:this\s+|next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))?"
                   r"\s+(?:to|until|till)\s+(?P<when>.+?)(?P<all>\s+(?:every\s+time|for\s+good|from\s+now\s+on|and\s+all\s+the\s+(?:rest|others)))?", re.I)
_CANCEL = re.compile(r"(?:cancel|delete|remove|clear|scrap|drop|call\s+off)\s+(?:my\s+|the\s+|our\s+)?(?P<name>.+?)"
                     rf"(?:\s+(?:from|off)\s+(?:my|the)\s+{_CAL})?"
                     r"(?P<scope>\s+(?:this|next)\s+week|\s+(?:on\s+)?(?:this\s+|next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
                     r"|\s+on\s+the\s+\d{1,2}(?:st|nd|rd|th)|\s+tomorrow|\s+today|\s+tonight)?"
                     r"(?P<all>\s+(?:for\s+good|altogether|completely|entirely|every\s+(?:time|week)|(?:and\s+)?all\s+of\s+them)"
                     r"|\s+(?:from\s+now\s+on|and\s+all\s+the\s+(?:rest|others)|and\s+after))?", re.I)
_NOT_EVENTS = re.compile(r"\b(?:reminder|timer|alarm|countdown|list|checklist|note|task|automation|loop|download|file|email|"
                         r"message|build|project|print|order|subscription|job|call\s+on\s+discord)s?\b", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|will\s+you\s+)+", "", said, flags=re.I)
    return re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)


def _which(scope: str, everything: str) -> Tuple[str, str]:
    if re.search(r"from\s+now\s+on|all\s+the\s+(?:rest|others)|and\s+after", everything or "", re.I):
        return "following", (scope or "").strip()
    if everything:
        return "all", ""
    return "", (scope or "").strip()


def calendar_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Calendar phrases that need no event looked up (views, "am I free", adding)."""
    said = _said(message)
    if not said:
        return None
    if _NEXT.fullmatch(said):
        return "calendar_view", {"range": "next"}
    for pattern in _VIEW:
        m = pattern.fullmatch(said)
        if m:
            day = (m.groupdict().get("day2") or m.groupdict().get("day") or "").strip()
            day = {"day": "today", "week": "this week", "weekend": "this weekend"}.get(day.lower(), day)
            return "calendar_view", {"day": day} if day else {"range": "upcoming"}
    m = _FREE.fullmatch(said)
    if m:
        rest = m.group("rest").strip()
        clock = re.search(r"\bat\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?\b", rest, re.I)
        part = re.search(r"\b(morning|afternoon|evening|tonight|night)\b", rest, re.I)
        day = re.sub(r"\bat\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?\b", "", rest, flags=re.I).strip() or "today"
        day = re.sub(r"^(?:on|in\s+the)\s+", "", day, flags=re.I)
        at = (clock.group(0)[3:] if clock else "") or (part.group(1) if part else "")
        return "calendar_view", {"day": day or "today", "free": True, **({"at": at} if at else {})}
    for pattern in _ADD:
        m = pattern.fullmatch(said)
        if not m:
            continue
        words = (m.group("rest") + (m.groupdict().get("tail") or "")).strip()
        if re.search(r"\b(?:reminder|timer|alarm|countdown|checklist|to-?do|task|automation|list)\b", words, re.I):
            return None
        if calendar_words.new_event(words) is None:
            return None
        return "calendar_create", {"words": words}
    return None


async def calendar_match(message: str, service) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Calendar phrases; the ones naming an event only when there's an event by that name."""
    found = calendar_said(message)
    if found is not None or service is None:
        return found
    said = _said(message)
    m = _CANCEL.fullmatch(said)
    if m and not _NOT_EVENTS.search(m.group("name")):
        name = m.group("name").strip()
        if await service.find(name):
            which, on = _which(m.group("scope") or "", m.group("all") or "")
            return "calendar_modify", {"event": name, "action": "cancel", **({"which": which} if which else {}),
                                       **({"on": on} if on else {})}
    m = _MOVE.fullmatch(said)
    if m and not _NOT_EVENTS.search(m.group("name")):
        name = m.group("name").strip()
        when = m.group("when").strip()
        if (await service.find(name)) and (calendar_words.day_in(when, date.today()) or calendar_words.times_in(when)[0]):
            which, on = _which(m.group("scope") or "", m.group("all") or "")
            return "calendar_modify", {"event": name, "action": "update", "start": when,
                                       **({"which": which} if which else {}), **({"on": on} if on else {})}
    m = _WHEN.fullmatch(said)
    if m and not _NOT_EVENTS.search(m.group("name")):
        name = m.group("name").strip()
        if len(name) >= 3 and await service.find(name):
            return "calendar_find", {"name": name}
    return None


__all__ = ["register", "calendar_said", "calendar_match", "line", "listing", "slim"]
