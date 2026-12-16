"""The full calendar (2.0.3): repeats, one day of a repeat, all-day and multi-day events, alerts, words, calendar
files, linked calendars, the tools and the phrases."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List

import pytest

from backend.core.util import iso, parse_iso
from backend.services import calendar_repeat
from backend.services.calendar import CalendarService, wall, when_words
from backend.services.calendar_files import CalendarFeeds, FeedError, _public, read_ics, write_ics
from backend.services.calendar_words import days_asked, new_event

TODAY = date.today()
THU = datetime(2026, 12, 10, 14, 0).astimezone()          # a Thursday afternoon, for reading words


def soon(days: int, hour: int = 15, minute: int = 0) -> datetime:
    return wall(TODAY + timedelta(days=days), time(hour, minute))


def local(value: str) -> datetime:
    return parse_iso(value).astimezone()


@pytest.fixture
async def cal(db, activity, notifications):
    return CalendarService(db, activity, notifications)


class Notes:
    def __init__(self):
        self.made: List[Dict[str, Any]] = []

    async def create(self, title, body="", priority="normal", source="", action=None, say=""):
        self.made.append({"title": title, "priority": priority, "say": say, "action": action})
        return {}


# -- repeats --------------------------------------------------------------------------------------------
def test_repeat_rules():
    tue = date(2026, 12, 1)
    weekly = calendar_repeat.from_words("every tuesday and thursday until june", tue)
    assert weekly == {"every": "week", "interval": 1, "days": [1, 3], "until": "2027-06-30"}
    days = list(calendar_repeat.dates(weekly, tue, date(2026, 12, 14)))
    assert days == [date(2026, 12, 1), date(2026, 12, 3), date(2026, 12, 8), date(2026, 12, 10)]
    assert calendar_repeat.describe(weekly, tue) == "every Tuesday and Thursday until 30 June 2027"
    nth = calendar_repeat.from_words("the first monday of every month", tue)
    assert list(calendar_repeat.dates(nth, date(2027, 1, 4), date(2027, 3, 31))) == \
        [date(2027, 1, 4), date(2027, 2, 1), date(2027, 3, 1)]
    rrule = calendar_repeat.to_rrule(weekly, tue)
    assert rrule == "FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270630T235959Z"
    assert calendar_repeat.from_rrule(rrule, tue) == weekly
    assert calendar_repeat.from_rrule("FREQ=MONTHLY;BYSETPOS=-1;BYDAY=MO,TU,WE,TH,FR", tue) is None, \
        "what can't be followed exactly isn't guessed"
    leap = {"every": "year", "interval": 1}
    assert list(calendar_repeat.dates(leap, date(2028, 2, 29), date(2033, 12, 31))) == [date(2028, 2, 29), date(2032, 2, 29)]
    month31 = {"every": "month", "interval": 1}
    assert date(2027, 2, 28) not in list(calendar_repeat.dates(month31, date(2027, 1, 31), date(2027, 4, 1)))


# -- words ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, title, start, end, all_day, extra", [
    ("dentist on Friday at 3pm", "Dentist", "Fri 11 15:00", "Fri 11 16:00", False, {}),
    ("lunch with Sam at Nando's tomorrow at 1 for 90 minutes", "Lunch with Sam", "Fri 11 13:00", "Fri 11 14:30", False,
     {"location": "Nando's"}),
    ("football every Tuesday and Thursday at 7pm until June", "Football", "Thu 10 19:00", "Thu 10 20:00", False,
     {"repeat": {"every": "week", "interval": 1, "days": [1, 3], "until": "2027-06-30"}}),
    ("holiday from the 24th to the 28th", "Holiday", "Thu 24 00:00", "Tue 29 00:00", True, {}),
    ("Mum's birthday on 12 June every year", "Mum's birthday", "Sat 12 00:00", "Sun 13 00:00", True,
     {"repeat": {"every": "year", "interval": 1}}),
    ("team call 2-3pm on the 14th with a reminder an hour before", "Team call", "Mon 14 14:00", "Mon 14 15:00", False,
     {"alert": 60}),
    ("dinner with Alex on Saturday at 7", "Dinner with Alex", "Sat 12 19:00", "Sat 12 20:00", False, {}),
    ("book club the first Monday of every month at 8pm", "Book club", "Mon 04 20:00", "Mon 04 21:00", False,
     {"repeat": {"every": "month", "interval": 1, "nth": 1, "weekday": 0}}),
    ("Friday drinks at 6", "Friday drinks", "Fri 11 18:00", "Fri 11 19:00", False, {}),
    ("standup every weekday at 9:15am starting the 14th", "Standup", "Mon 14 09:15", "Mon 14 10:15", False,
     {"repeat": {"every": "week", "interval": 1, "days": [0, 1, 2, 3, 4]}}),
    ("doctor's appointment on Friday at 3pm and remind me 30 minutes before", "Doctor's appointment", "Fri 11 15:00",
     "Fri 11 16:00", False, {"alert": 30}),
])
def test_reading_a_new_event(said, title, start, end, all_day, extra):
    made = new_event(said, THU)
    assert made is not None
    assert (made.title, made.start.strftime("%a %d %H:%M"), made.end.strftime("%a %d %H:%M"), made.all_day) == \
        (title, start, end, all_day)
    for key, value in extra.items():
        assert getattr(made, key) == value


async def test_a_stay_added_in_words_keeps_its_last_day(cal):
    made = new_event("holiday from the 24th to the 28th", THU)
    assert made.args()["end_at"] == "2026-12-29", "the day after the last one, as calendar files write it"
    stay = await cal.create(**made.args())
    assert local(stay["start_at"]).date() == date(2026, 12, 24) and local(stay["end_at"]).date() == date(2026, 12, 29)
    one = await cal.create(**new_event("bank holiday on the 28th", THU).args())
    assert local(one["end_at"]).date() == date(2026, 12, 29)


def test_at_7_means_the_evening_for_dinner_and_says_so():
    made = new_event("dinner with Alex on Saturday at 7", THU)
    assert made.start.hour == 19 and "evening" in made.assumed[0]
    assert new_event("meeting on Friday at 9", THU).start.hour == 9


@pytest.mark.parametrize("said", ["dentist", "on Friday at 3pm", "dentist yesterday at 3pm", ""])
def test_not_enough_to_go_on(said):
    assert new_event(said, THU) is None


def test_the_days_a_question_is_about():
    thu = THU.date()
    assert days_asked("what's on today", thu) == (thu, thu, "today")
    assert days_asked("friday", thu)[2] == "tomorrow"
    assert days_asked("this weekend", thu) == (date(2026, 12, 12), date(2026, 12, 13), "this weekend")
    assert days_asked("next week", thu) == (date(2026, 12, 14), date(2026, 12, 20), "next week")
    assert days_asked("on the 14th", thu)[:2] == (date(2026, 12, 14), date(2026, 12, 14))
    assert days_asked("what's on my calendar", thu) is None


# -- the service ------------------------------------------------------------------------------------------
async def test_a_repeating_event_and_one_day_of_it(cal):
    first = TODAY + timedelta(days=1)
    rule = {"every": "week", "interval": 1, "days": [first.weekday()]}
    foot = await cal.create("Football", iso(wall(first, time(19))), iso(wall(first, time(20, 30))), repeat=rule)
    assert foot["repeat_text"] == f"every {first.strftime('%A')}"
    weeks = await cal.occurrences(wall(first, time(0)), wall(first + timedelta(days=21), time(0)))
    assert [e["occurrence"] for e in weeks] == [(first + timedelta(days=7 * n)).isoformat() for n in range(3)]
    assert all(local(e["start_at"]).hour == 19 and local(e["end_at"]).minute == 30 for e in weeks), \
        "7pm stays 7pm, clocks changing or not"
    second = weeks[1]["id"]
    assert second == f"{foot['id']}@{(first + timedelta(days=7)).isoformat()}"
    assert (await cal.get(second))["title"] == "Football"

    assert await cal.delete(second), "an id with a day cancels that day only"
    moved = await cal.update(weeks[2]["id"], start_at=iso(wall(first + timedelta(days=14), time(18))))
    assert moved["id"].startswith("evt_") and "@" not in moved["id"] and local(moved["end_at"]).strftime("%H:%M") == "19:30"
    after = await cal.occurrences(wall(first, time(0)), wall(first + timedelta(days=21), time(0)))
    assert [(local(e["start_at"]).strftime("%H:%M"), bool(e.get("series_id"))) for e in after] == \
        [("19:00", True), ("18:00", False)]
    assert (await cal.get(foot["id"]))["skipped"] == [(first + timedelta(days=7)).isoformat(),
                                                     (first + timedelta(days=14)).isoformat()]

    every = await cal.update_every_time(after[0]["id"], start_at=iso(wall(first, time(20))))
    assert local(every["start_at"]).hour == 20 and local(every["end_at"]).strftime("%H:%M") == "21:30"

    ended = await cal.end_series(foot["id"], first + timedelta(days=21))
    assert ended["repeat"]["until"] == (first + timedelta(days=20)).isoformat()
    assert not [e for e in await cal.occurrences(wall(first + timedelta(days=21), time(0)),
                                                 wall(first + timedelta(days=60), time(0))) if e.get("series_id")]


async def test_moving_every_time_to_another_day_moves_the_weekday(cal):
    first = TODAY + timedelta(days=1)
    foot = await cal.create("Football", iso(wall(first, time(19))), repeat={"every": "week", "interval": 1})
    one = (await cal.occurrences(wall(first, time(0)), wall(first + timedelta(days=1), time(0))))[0]
    moved = await cal.update_every_time(one["id"], start_at=iso(wall(first + timedelta(days=1), time(19))))
    assert moved["repeat"]["days"] == [(first + timedelta(days=1)).weekday()]
    assert foot["id"] == moved["id"]


async def test_the_screens_own_rule_is_taken_as_it_is(cal):
    first = TODAY + timedelta(days=1)
    foot = await cal.create("Football", iso(wall(first, time(19))), repeat={"every": "week", "interval": 1})
    await cal.delete(f"{foot['id']}@{(first + timedelta(days=7)).isoformat()}")
    one = (await cal.occurrences(wall(first, time(0)), wall(first + timedelta(days=1), time(0))))[0]
    later = first + timedelta(days=1)
    moved = await cal.update_every_time(one["id"], start_at=iso(wall(later, time(19))),
                                        repeat={"every": "week", "interval": 1, "days": [later.weekday()]})
    assert moved["repeat"]["days"] == [later.weekday()], "not moved a second day on"
    assert moved["skipped"] == [(later + timedelta(days=7)).isoformat()], "the cancelled week stays cancelled"
    weeks = await cal.occurrences(wall(later, time(0)), wall(later + timedelta(days=15), time(0)))
    assert [e["occurrence"] for e in weeks] == [later.isoformat(), (later + timedelta(days=14)).isoformat()]


async def test_all_day_and_several_days(cal):
    start = TODAY + timedelta(days=3)
    holiday = await cal.create("Holiday", start.isoformat(), (start + timedelta(days=4)).isoformat(), all_day=True)
    assert local(holiday["start_at"]).time() == time(0) and local(holiday["end_at"]).date() == start + timedelta(days=4)
    middle = await cal.day(start + timedelta(days=2))
    assert [e["title"] for e in middle] == ["Holiday"], "a stay shows on each of its days"
    assert await cal.day(start + timedelta(days=4)) == [], "the end is the day after the last one"
    assert when_words(holiday, TODAY).endswith(f"to {(start + timedelta(days=3)).strftime('%A')} "
                                               f"{(start + timedelta(days=3)).day} {(start + timedelta(days=3)).strftime('%B')}")


async def test_one_day_of_a_yearly_all_day_event(cal):
    first = TODAY + timedelta(days=2)
    yearly = await cal.create("Mum's birthday", first.isoformat(), all_day=True, repeat={"every": "year", "interval": 1})
    one = f"{yearly['id']}@{first.isoformat()}"
    moved = await cal.update(one, start_at=(first + timedelta(days=1)).isoformat(),
                             end_at=(first + timedelta(days=2)).isoformat(), all_day=True)
    assert local(moved["start_at"]).date() == first + timedelta(days=1) and moved["all_day"]
    assert local(moved["end_at"]).date() == first + timedelta(days=2), "one day long, on the day chosen"
    later = [e for e in await cal.occurrences(wall(first + timedelta(days=2), time(0)),
                                              wall(first + timedelta(days=400), time(0))) if e.get("series_id")]
    next_year = date.fromisoformat(later[0]["occurrence"])
    every = await cal.update_every_time(later[0]["id"], start_at=(next_year + timedelta(days=1)).isoformat(), all_day=True)
    assert local(every["start_at"]) == wall(first + timedelta(days=1), time(0)), "the whole series moves a day"


async def test_find_by_name(cal):
    await cal.create("Dentist", iso(soon(2)))
    await cal.create("Team meeting", iso(soon(1, 10)), repeat={"every": "week", "interval": 1})
    assert [e["title"] for e in await cal.find("the dentist's")] == ["Dentist"]
    assert [e["title"] for e in await cal.find("team meetings")] == ["Team meeting"]
    assert await cal.find("the vet") == []


async def test_alerts(cal):
    notes = Notes()
    cal.notifications = notes
    now = datetime.now().astimezone().replace(second=0, microsecond=0)
    usual = await cal.create("Dentist", iso(now + timedelta(minutes=14, seconds=30)), location="the clinic")
    early = await cal.create("Flight", iso(now + timedelta(minutes=59, seconds=30)), alert=60)
    quiet = await cal.create("Gym", iso(now + timedelta(minutes=4, seconds=30)), alert=0)
    await cal.create("Bank holiday", (TODAY + timedelta(days=1)).isoformat(), all_day=True)
    await cal._check_upcoming(now)
    said = {n["title"]: n["say"] for n in notes.made}
    assert said == {"Dentist in 14 minutes": "Dentist starts in 14 minutes, at the clinic.",
                    "Flight in 59 minutes": "Flight starts in 59 minutes."}, "no alert for the gym or the bank holiday"
    await cal._check_upcoming(now)
    assert len(notes.made) == 2, "each said once"
    later = now + timedelta(minutes=10)
    await cal._check_upcoming(later)
    assert [n["title"] for n in notes.made[2:]] == ["Dentist in 4 minutes"] and notes.made[2]["say"] == "", \
        "the 5-minute one is shown, not said again"
    assert usual and early and quiet


async def test_a_day_ahead_alert_says_when(cal):
    notes = Notes()
    cal.notifications = notes
    now = datetime.now().astimezone().replace(second=0, microsecond=0)
    await cal.create("Car service", iso(now + timedelta(hours=23)), alert=1440)
    await cal._check_upcoming(now)
    assert notes.made[0]["say"].startswith("Coming up: Car service, ")


async def test_a_linked_calendar_is_kept_in_step(cal):
    events = [{"external_id": "a", "title": "One", "start_at": iso(soon(1))},
              {"external_id": "b", "title": "Two", "start_at": iso(soon(2))}]
    assert await cal.sync_external(events, "feed:x", remove_missing=True) == {"created": 2, "updated": 0, "removed": 0}
    events[0]["title"] = "One, moved"
    assert await cal.sync_external(events[:1], "feed:x", remove_missing=True) == {"created": 0, "updated": 1, "removed": 1}
    assert [e["title"] for e in await cal.find("one")] == ["One, moved"] and await cal.find("two") == []
    assert await cal.forget_source("feed:x") == 1


# -- calendar files ----------------------------------------------------------------------------------------
GOOGLE = """BEGIN:VCALENDAR\r
VERSION:2.0\r
X-WR-CALNAME:Family\r
BEGIN:VEVENT\r
UID:weekly@google.com\r
DTSTART;TZID=America/New_York:20261201T190000\r
DTEND;TZID=America/New_York:20261201T203000\r
RRULE:FREQ=WEEKLY;BYDAY=TU\r
EXDATE;TZID=America/New_York:20261208T190000\r
SUMMARY:Football\\, five-a-side\r
LOCATION:Leisure centre\r
BEGIN:VALARM\r
TRIGGER:-PT30M\r
ACTION:DISPLAY\r
END:VALARM\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:weekly@google.com\r
RECURRENCE-ID;TZID=America/New_York:20261215T190000\r
DTSTART;TZID=America/New_York:20261215T200000\r
DTEND;TZID=America/New_York:20261215T213000\r
SUMMARY:Football (late)\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:trip@google.com\r
DTSTART;VALUE=DATE:20261224\r
DTEND;VALUE=DATE:20261228\r
SUMMARY:Trip\r
DESCRIPTION:Line one\\nJoin: https://meet.google.com/abc-defg-hij\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:last@google.com\r
DTSTART:20261231T150000Z\r
DURATION:PT45M\r
RRULE:FREQ=MONTHLY;BYSETPOS=-1;BYDAY=MO,TU,WE,TH,FR\r
SUMMARY:Payday check\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:gone@google.com\r
STATUS:CANCELLED\r
DTSTART:20261220T150000Z\r
SUMMARY:Cancelled thing\r
END:VEVENT\r
END:VCALENDAR\r
"""


def test_reading_a_calendar_file():
    found = read_ics(GOOGLE)
    by_id = {e["external_id"]: e for e in found["events"]}
    assert found["skipped"] == 1 and found["once_only"] == ["Payday check"]
    weekly = by_id["weekly@google.com"]
    assert weekly["title"] == "Football, five-a-side" and weekly["location"] == "Leisure centre" and weekly["alert"] == 30
    assert weekly["repeat"] == {"every": "week", "interval": 1, "days": [1]}
    assert parse_iso(weekly["start_at"]) == datetime(2026, 12, 2, 0, 0, tzinfo=parse_iso("2026-01-01T00:00:00+00:00").tzinfo)
    exdate_day = parse_iso("2026-12-09T00:00:00+00:00").astimezone().date().isoformat()
    moved_day = parse_iso("2026-12-16T00:00:00+00:00").astimezone().date().isoformat()
    assert set(weekly["skipped"]) == {exdate_day, moved_day}, "a skipped day and a changed one"
    assert by_id["weekly@google.com#" + moved_day]["title"] == "Football (late)"
    trip = by_id["trip@google.com"]
    assert (trip["all_day"], trip["start_at"], trip["end_at"]) == (True, "2026-12-24", "2026-12-28")
    assert trip["link"] == "https://meet.google.com/abc-defg-hij" and trip["description"].startswith("Line one\n")
    payday = by_id["last@google.com"]
    assert payday["repeat"] is None and parse_iso(payday["end_at"]) - parse_iso(payday["start_at"]) == timedelta(minutes=45)


async def test_a_calendar_file_round_trip(cal):
    first = TODAY + timedelta(days=1)
    foot = await cal.create("Football, 5-a-side", iso(wall(first, time(19))), iso(wall(first, time(20, 30))),
                            repeat={"every": "week", "interval": 1}, alert=30, location="Leisure centre")
    await cal.delete(f"{foot['id']}@{(first + timedelta(days=7)).isoformat()}")
    await cal.create("Trip", (first + timedelta(days=3)).isoformat(), (first + timedelta(days=6)).isoformat(), all_day=True)
    text = write_ics([await cal.get(foot["id"])] + [e for e in await cal.search("Trip")])
    assert "\r\n" in text and "SUMMARY:Football\\, 5-a-side" in text and "TRIGGER:-PT30M" in text
    back = {e["title"]: e for e in read_ics(text)["events"]}
    assert back["Football, 5-a-side"]["repeat"] == {"every": "week", "interval": 1, "days": [first.weekday()]}
    assert back["Football, 5-a-side"]["skipped"] == [(first + timedelta(days=7)).isoformat()]
    assert local(back["Football, 5-a-side"]["start_at"]).hour == 19 and back["Football, 5-a-side"]["alert"] == 30
    assert (back["Trip"]["start_at"], back["Trip"]["end_at"]) == ((first + timedelta(days=3)).isoformat(),
                                                                 (first + timedelta(days=6)).isoformat())
    # Brought in again: the same events, brought up to date (by UID), not doubled.
    assert (await cal.sync_external(list(back.values()), "ics"))["created"] == 2
    assert (await cal.sync_external(list(back.values()), "ics"))["created"] == 0


def test_long_lines_are_folded():
    text = write_ics([{"id": "evt_x", "title": "A" * 200, "start_at": iso(soon(1)), "end_at": iso(soon(1, 16))}])
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    assert read_ics(text)["events"][0]["title"] == "A" * 200


# -- linked calendars -----------------------------------------------------------------------------------------
@pytest.mark.windows                    # kept with Windows' own encryption (DPAPI)
async def test_linking_a_calendar_keeps_the_address_sealed(cal, settings_store, audit):
    fetched: List[str] = []

    async def fake_fetch(url):
        fetched.append(url)
        # The feed's December, moved to one still to come (and within the 400 days `find` looks ahead), so
        # "Football (late)" on the 15th hasn't happened yet whenever this runs.
        today = date.today()
        return GOOGLE.replace("2026", str(today.year if today < date(today.year, 12, 1) else today.year + 1))

    feeds = CalendarFeeds(cal, settings_store, audit, fetcher=fake_fetch)
    address = "webcal://calendar.google.com/calendar/ical/x%40group/private-SECRET123/basic.ics"
    shown = await feeds.add(address, "")
    assert shown["name"] == "Family" and shown["site"] == "calendar.google.com" and shown["count"] == 4
    assert "url" not in shown and "SECRET123" not in str(await feeds.list())
    stored = await settings_store.get("calendar_feeds")
    assert "SECRET123" not in str(stored), "kept sealed, never in plain text"
    assert fetched[0].startswith("https://calendar.google.com/"), "webcal:// is read over https"
    assert {e["title"] for e in await cal.find("football")} == {"Football, five-a-side", "Football (late)"}
    await feeds.refresh()
    assert fetched[1] == fetched[0], "the sealed address opens again for each refresh"
    assert await feeds.remove(shown["id"]) and await cal.find("football") == [] and await feeds.list() == []


async def test_a_broken_address_is_said_plainly(cal, settings_store):
    async def refused(url):
        raise FeedError("The calendar address was refused (it may have been reset). Copy the secret iCal address again.")

    feeds = CalendarFeeds(cal, settings_store, fetcher=refused)
    with pytest.raises(FeedError):
        await feeds.add("https://calendar.google.com/x.ics")
    with pytest.raises(FeedError):
        await feeds.add("ftp://example.com/x.ics")


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "192.168.1.10", "10.0.0.2", "100.64.0.10"])
def test_only_internet_addresses_are_read(host):
    with pytest.raises(FeedError):
        _public(host)


# -- tools and phrases ---------------------------------------------------------------------------------------
class Asked:
    def __init__(self):
        self.asked: List[Dict[str, Any]] = []

    async def request(self, tool, summary, detail=None, risk="medium", conversation_id=None, task_id=None,
                      timeout=0, always=False, source=""):
        self.asked.append({"tool": tool, "summary": summary, "risk": risk})
        return True


@pytest.fixture
def tools(cal, permissions, audit, everything_granted):
    from backend.ai.tools import calendar_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    asked = Asked()
    registry = ToolRegistry(ToolContext(calendar=cal, permissions=permissions, confirmations=asked, audit=audit))
    calendar_tools.register(registry)
    registry.asked = asked
    return registry


async def test_viewing(tools, cal):
    await cal.create("Dentist", iso(soon(1, 15)), location="the clinic")
    await cal.create("Football", iso(soon(1, 19)), iso(soon(1, 20, 30)), repeat={"every": "week", "interval": 1})
    told = await tools.dispatch("calendar_view", {"day": "tomorrow"})
    assert told.ok and told.message == ("Tomorrow: 15:00-16:00 Dentist (the clinic); 19:00-20:30 Football, every "
                                        f"{(TODAY + timedelta(days=1)).strftime('%A')}.")
    free = await tools.dispatch("calendar_view", {"day": "tomorrow", "free": True, "at": "afternoon"})
    assert free.message.startswith("Not completely: tomorrow in the afternoon you have 15:00-16:00 Dentist")
    morning = await tools.dispatch("calendar_view", {"day": "tomorrow", "free": True, "at": "morning"})
    assert morning.message == "You're free tomorrow in the morning."
    nxt = await tools.dispatch("calendar_view", {"range": "next"})
    assert nxt.message.startswith("Next: Dentist: tomorrow")
    when = await tools.dispatch("calendar_find", {"name": "football"})
    assert when.message.startswith("Football is tomorrow at 19:00 (every ")


async def test_a_week_says_a_repeating_event_once(tools, cal):
    first = TODAY + timedelta(days=7 - TODAY.weekday())             # next Monday
    await cal.create("Standup", iso(wall(first, time(9, 15))), iso(wall(first, time(9, 30))),
                     repeat={"every": "day", "interval": 1})
    await cal.create("Dentist", iso(wall(first + timedelta(days=2), time(15))))
    told = await tools.dispatch("calendar_view", {"day": "next week"})
    assert told.message.count("Standup") == 1 and "Standup, 09:15-09:30, every day (7 times)." in told.message
    assert "Wednesday" in told.message and "15:00-16:00 Dentist." in told.message
    await cal.create("Trip", (first + timedelta(days=4)).isoformat(), (first + timedelta(days=7)).isoformat(), all_day=True)
    told = await tools.dispatch("calendar_view", {"day": "next week"})
    assert f"Trip (all day, until Sunday {(first + timedelta(days=6)).day})" in told.message


async def test_adding_asks_first_and_says_what_it_added(tools, cal):
    words = f"the dentist on {(TODAY + timedelta(days=2)).strftime('%A')} at 3pm with a reminder an hour before"
    made = await tools.dispatch("calendar_create", {"words": words})
    assert made.ok and made.message.startswith("Added: Dentist, ") and "(alert: an hour before)" in made.message
    assert tools.asked.asked and tools.asked.asked[0]["summary"].startswith("Add to your calendar: Dentist, ")
    clash = await tools.dispatch("calendar_create", {"title": "Call with Sam",
                                                     "start": f"{(TODAY + timedelta(days=2)).strftime('%A')} at 3:30pm"})
    assert clash.ok and "It overlaps 15:00-16:00 Dentist" in clash.message
    gone = await tools.dispatch("calendar_create", {"words": "dentist on " + (TODAY - timedelta(days=1)).isoformat() + " at 3pm"})
    assert not gone.ok


async def test_cancelling_one_or_all(tools, cal):
    first = TODAY + timedelta(days=1)
    foot = await cal.create("Football", iso(wall(first, time(19))), repeat={"every": "week", "interval": 1})
    one = await tools.dispatch("calendar_modify", {"event": "football", "action": "cancel"})
    assert one.ok and "The others stay (every " in one.message
    assert tools.asked.asked[-1]["risk"] == "high", "cancelling always asks"
    left = await cal.find("football")
    assert left[0]["occurrence"] == (first + timedelta(days=7)).isoformat()
    every = await tools.dispatch("calendar_modify", {"event": "football", "action": "cancel", "which": "all"})
    assert every.ok and await cal.get(foot["id"]) == {}


async def test_moving(tools, cal):
    await cal.create("Dentist", iso(soon(2, 15)))
    moved = await tools.dispatch("calendar_modify", {"event": "the dentist", "action": "update", "start": "4pm"})
    found = (await cal.find("dentist"))[0]
    assert moved.ok and local(found["start_at"]).hour == 16 and local(found["end_at"]).hour == 17
    missing = await tools.dispatch("calendar_modify", {"event": "the vet", "action": "update", "start": "4pm"})
    assert not missing.ok and "can't find" in missing.message


async def test_a_linked_calendars_events_are_changed_there(tools, cal):
    await cal.sync_external([{"external_id": "a", "title": "Work offsite", "start_at": iso(soon(3))}], "feed:abc")
    refused = await tools.dispatch("calendar_modify", {"event": "work offsite", "action": "cancel"})
    assert not refused.ok and "change it there" in refused.message


@pytest.mark.parametrize("said, expected", [
    ("cancel football this week", ("calendar_modify", {"event": "football", "action": "cancel", "on": "this week"})),
    ("cancel football for good", ("calendar_modify", {"event": "football", "action": "cancel", "which": "all"})),
    ("cancel football from now on", ("calendar_modify", {"event": "football", "action": "cancel", "which": "following"})),
    ("delete the dentist from my calendar", ("calendar_modify", {"event": "dentist", "action": "cancel"})),
    ("move the dentist to 4pm", ("calendar_modify", {"event": "dentist", "action": "update", "start": "4pm"})),
    ("when's the dentist?", ("calendar_find", {"name": "dentist"})),
    ("when is football", ("calendar_find", {"name": "football"})),
    ("cancel the build", None),
    ("when is christmas", None),
    ("cancel my dentist reminder", None),
    ("move the file to documents", None),
])
async def test_phrases_about_an_event_only_when_there_is_one(cal, said, expected):
    from backend.ai.tools.calendar_tools import calendar_match

    await cal.create("Football", iso(soon(1, 19)), repeat={"every": "week", "interval": 1})
    await cal.create("Dentist", iso(soon(2, 15)))
    assert await calendar_match(said, cal) == expected


async def test_through_the_phrase_router(cal):
    from backend.ai.tools.assist_phrases import assist_said

    class Ctx(dict):
        def get(self, key, default=None):
            return cal if key == "calendar" else None

    await cal.create("Dentist", iso(soon(2, 15)))
    assert await assist_said("what's on tomorrow?", Ctx()) == ("calendar_view", {"day": "tomorrow"})
    assert await assist_said("cancel the dentist", Ctx()) == ("calendar_modify", {"event": "dentist", "action": "cancel"})
    assert await assist_said("add the dentist on Friday at 3pm to my calendar", Ctx()) == \
        ("calendar_create", {"words": "the dentist on Friday at 3pm"})


# -- the screen's routes ----------------------------------------------------------------------------------------
def test_routes(cal, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import data_routes
    from backend.api.deps import current_user

    class Container:
        def __init__(self):
            self.services = {"calendar": cal, "about_you": About(), "calendar_feeds": None}

        def get(self, name, default=None):
            return self.services.get(name, default)

    class About:
        async def birthday_list(self):
            return [{"who": "Sam", "month": (TODAY + timedelta(days=2)).month, "day": (TODAY + timedelta(days=2)).day}]

    monkeypatch.setattr(data_routes, "container", Container())
    app = FastAPI()
    app.include_router(data_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)

    made = client.post("/api/calendar", json={"title": "Football", "start_at": iso(soon(1, 19)), "repeat": "every week"})
    assert made.status_code == 200 and made.json()["repeat"]["every"] == "week"
    first, last = TODAY.isoformat(), (TODAY + timedelta(days=13)).isoformat()
    month = client.get(f"/api/calendar?from={first}&to={last}").json()
    assert [e["title"] for e in month["events"]] == ["Football", "Football"]
    assert month["birthdays"][0]["title"] == "Sam's birthday"
    one = month["events"][1]["id"]
    assert client.delete(f"/api/calendar/{one}?which=this").json() == {"deleted": True}
    assert len(client.get(f"/api/calendar?from={first}&to={last}").json()["events"]) == 1
    understood = client.post("/api/calendar/understand", json={"words": "dentist on friday at 3pm"}).json()
    assert understood["says"].startswith("Dentist, ") and understood["event"]["title"] == "Dentist"
    assert client.post("/api/calendar/understand", json={"words": "hmm"}).status_code == 400
    exported = client.get("/api/calendar/file.ics")
    assert exported.headers["content-type"].startswith("text/calendar") and "RRULE:FREQ=WEEKLY" in exported.text
    imported = client.post("/api/calendar/import", json={"text": GOOGLE}).json()
    assert imported["created"] == 4 and "Payday check" in imported["message"]
    assert client.post("/api/calendar/feeds", json={"url": "https://calendar.google.com/x.ics"}).status_code in (403, 503), \
        "a calendar address is linked at the PC itself"
    assert client.get("/api/calendar?from=2026-01-01&to=2026-12-31").status_code == 400, "two months at most"
