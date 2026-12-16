"""The way people say times, lists and several jobs at once, in one table each (2.1).

Everything is read against a fixed "now": Sunday 13 December 2026, 1:30 in the afternoon. Each row is
something the owner might say and what JARVIS should take it to mean. A row that reads None means "ask":
better a question than a guess that fires at the wrong time.

Reminders and the calendar share one reader for the time of day (event_dates.read_clock), so "at 2:30",
"every night at 10" and "at 6 tomorrow morning" mean the same in both.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from backend.ai.steps import split_steps
from backend.ai.tools.checklist_tools import checklist_said
from backend.scheduler import phrases
from backend.services import calendar_words, event_dates
from backend.services.checklists import split_items

NOW = datetime(2026, 12, 13, 13, 30)                  # Sunday, 1:30 PM


def _when(said):
    found = phrases.parse(said, NOW)
    if found is None:
        return None
    if found.kind == "once":
        return ("once", found.run_at.strftime("%a %d %b %H:%M"))
    if found.kind == "cron":
        return ("cron", found.cron)
    return ("every", found.interval_seconds, found.run_at.strftime("%a %d %b %H:%M"))


# -- reminders: when -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, expected", [
    # 5. halves, couples and holidays
    ("in an hour and a half", ("once", "Sun 13 Dec 15:00")),
    ("in 2 and a half hours", ("once", "Sun 13 Dec 16:00")),
    ("in a couple of minutes", ("once", "Sun 13 Dec 13:32")),
    ("in a few minutes", ("once", "Sun 13 Dec 13:33")),
    ("every other day at 8", ("every", 172800, "Mon 14 Dec 08:00")),
    ("remind me on christmas", ("once", "Fri 25 Dec 09:00")),
    ("remind me on christmas at 9am", ("once", "Fri 25 Dec 09:00")),
    ("remind me on new year's day at 10am", ("once", "Fri 01 Jan 10:00")),
    ("in 45 secs", ("once", "Sun 13 Dec 13:30")),
    # 9. minutes with no am/pm: the afternoon for 1 to 6
    ("remind me at 2:30", ("once", "Sun 13 Dec 14:30")),
    ("every tuesday at 4:30", ("cron", "30 16 * * 2")),
    ("remind me at 2", ("once", "Sun 13 Dec 14:00")),
    # 10. night and evening
    ("remind me every night at 10 to brush my teeth", ("cron", "0 22 * * *")),
    ("every evening at 8", ("cron", "0 20 * * *")),
    ("every sunday night at 9", ("cron", "0 21 * * 0")),
    ("remind me tonight at 9", ("once", "Sun 13 Dec 21:00")),
    # 11. morning stays morning
    ("wake me up at 6 tomorrow morning", ("once", "Mon 14 Dec 06:00")),
    ("tomorrow morning", ("once", "Mon 14 Dec 09:00")),
    # 12. a day of the month
    ("remind me on the 20th at 9", ("once", "Sun 20 Dec 09:00")),
    ("remind me on the 3rd", ("once", "Sun 03 Jan 09:00")),
    # 13. except
    ("every day except sunday at 8", ("cron", "0 8 * * 1,2,3,4,5,6")),
    ("every weekday except friday at 7am", ("cron", "0 7 * * 1,2,3,4")),
    # 14. read properly, or asked about
    ("every first monday of the month", None),
    ("every 2 weeks on monday", ("every", 1209600, "Mon 14 Dec 09:00")),
    ("every hour from 9 to 5", ("cron", "0 9-17 * * *")),
    ("every 2 hours from 9am to 5pm on weekdays", ("cron", "0 9-17/2 * * 1-5")),
    ("every 2 hours starting at 8", ("every", 7200, "Sun 13 Dec 20:00")),
    # 18. numbers in words, quarters and halves
    ("in twenty five minutes", ("once", "Sun 13 Dec 13:55")),
    ("in twenty-five minutes", ("once", "Sun 13 Dec 13:55")),
    ("at half past 7", ("once", "Sun 13 Dec 19:30")),
    ("at quarter to 5", ("once", "Sun 13 Dec 16:45")),
    ("at ten to six", ("once", "Sun 13 Dec 17:50")),
    # as before
    ("in 20 minutes", ("once", "Sun 13 Dec 13:50")),
    ("in 3 hours and 40 minutes", ("once", "Sun 13 Dec 17:10")),
    ("in 3h40", ("once", "Sun 13 Dec 17:10")),
    ("every monday at 9", ("cron", "0 9 * * 1")),
    ("every weekday at 7:30", ("cron", "30 7 * * 1-5")),
    ("every 2 hours", ("every", 7200, "Sun 13 Dec 15:30")),
    ("on the 1st of every month", ("cron", "0 9 1 * *")),
    ("remind me at 7pm", ("once", "Sun 13 Dec 19:00")),
    ("remind me at 15:45", ("once", "Sun 13 Dec 15:45")),
    ("today", None),
])
def test_reminder_times(said, expected):
    assert _when(said) == expected


@pytest.mark.parametrize("said, says", [
    ("in 30 seconds", "in 30 seconds"),               # 18: not "in 0 minutes"
    ("in an hour", "in 1 hour"),                      # 18: not "in 60 minutes"
    ("in 45 secs", "in 45 seconds"),
    ("in an hour and a half", "in 1.5 hours"),
    ("in 75 minutes", "in 1 hour 15 minutes"),
    ("in 3 hours and 40 minutes", "in 3 hours 40 minutes"),
    ("in 20 minutes", "in 20 minutes"),
])
def test_how_long_is_said_back(said, says):
    assert phrases.parse(said, NOW).says.startswith(says + " (at ")


# -- 21. a coin flip is checked --------------------------------------------------------------------------------
@pytest.mark.parametrize("said, check", [
    ("remind me at 7", "7 in the evening, right? Say “7am” if you meant the morning."),
    ("every monday at 9", "9 in the morning, right? Say “9pm” if you meant the evening."),
    ("at half past 7", "7:30 in the evening, right?"),
])
def test_a_guess_at_am_or_pm_is_said_back(said, check):
    assert check in phrases.parse(said, NOW).assumed


@pytest.mark.parametrize("said", ["remind me at 2:30", "remind me at 7pm", "every night at 10", "wake me at 6 tomorrow morning",
                                  "in 20 minutes", "every evening at 8"])
def test_no_check_when_the_words_say_which(said):
    assert "right?" not in phrases.parse(said, NOW).assumed


@pytest.mark.parametrize("said, clock", [
    ("at 3pm", (15, 0, True)), ("at 2:30", (2, 30, False)), ("at 15:45", (15, 45, True)), ("noon", (12, 0, True)),
    ("at half past 7", (7, 30, False)), ("at quarter to 5", (4, 45, False)), ("ten to six", (5, 50, False)),
    ("at 7 o'clock", (7, 0, False)), ("at 10 tonight", (22, 0, True)), ("at 12 tonight", (0, 0, True)),
    ("at 6 tomorrow morning", (6, 0, True)), ("from 10 to 2", (10, 0, False)), ("at 7.30", (7, 30, False)),
    ("in 20 minutes", None), ("at one point", None),
])
def test_the_one_reader(said, clock):
    found = event_dates.read_clock(said)
    assert (None if found is None else (found.hour, found.minute, found.sure)) == clock


# -- the calendar -----------------------------------------------------------------------------------------------
def _event(said):
    made = calendar_words.new_event(said, now=NOW.astimezone())
    if made is None:
        return None
    if made.all_day:
        return (made.title, "all day", made.start.strftime("%a %d %b"))
    return (made.title, made.start.strftime("%a %d %b %H:%M"), made.end.strftime("%H:%M"))


@pytest.mark.parametrize("said, expected", [
    ("doctor appointment on jan 5 at 2:30", ("Doctor appointment", "Tue 05 Jan 14:30", "15:30")),       # 9
    ("dentist tomorrow at 1:45", ("Dentist", "Mon 14 Dec 13:45", "14:45")),                           # 9
    ("gym at 6 tomorrow morning", ("Gym", "Mon 14 Dec 06:00", "07:00")),                              # 11
    ("basketball practice tomorrow from 5 to 7", ("Basketball practice", "Mon 14 Dec 17:00", "19:00")),  # 15
    ("work 9 to 5 every weekday", ("Work", "Mon 14 Dec 09:00", "17:00")),                             # 15
    ("meeting tomorrow from 10 to 2", ("Meeting", "Mon 14 Dec 10:00", "14:00")),
    ("party saturday at 8 until 11", ("Party", "Sat 19 Dec 20:00", "23:00")),
    ("dinner with sam friday at 7", ("Dinner with sam", "Fri 18 Dec 19:00", "20:00")),
    ("movie tonight at 9", ("Movie", "Sun 13 Dec 21:00", "22:00")),
    ("team call 2-3pm on the 14th", ("Team call", "Mon 14 Dec 14:00", "15:00")),
    ("meeting tomorrow 11-1pm", ("Meeting", "Mon 14 Dec 11:00", "13:00")),
    ("holiday from the 24th to the 28th", ("Holiday", "all day", "Thu 24 Dec")),
    ("lunch tomorrow at 12", ("Lunch", "Mon 14 Dec 12:00", "13:00")),
])
def test_calendar_times(said, expected):
    assert _event(said) == expected


def test_a_weekday_range_repeats_on_weekdays():
    made = calendar_words.new_event("work 9 to 5 every weekday", now=NOW.astimezone())
    assert made.repeat == {"every": "week", "interval": 1, "days": [0, 1, 2, 3, 4]} and not made.all_day


# -- lists ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, items", [
    ("mac and cheese", ["mac and cheese"]),                               # 16
    ("salt and pepper chips", ["salt and pepper chips"]),                 # 16
    ("mac and cheese and bread", ["mac and cheese", "bread"]),
    ("bread, salt and vinegar crisps, milk", ["bread", "salt and vinegar crisps", "milk"]),
    ("eggs and milk", ["eggs", "milk"]),
    ("eggs, milk and bread", ["eggs", "milk", "bread"]),
    ("butter, jam and mac and cheese", ["butter", "jam", "mac and cheese"]),
])
def test_list_items(text, items):
    assert split_items(text) == items


@pytest.mark.parametrize("said, title, items", [
    ("make a packing list for my trip", "Packing list for my trip", []),           # 6
    ("make a list of movies to watch", "Movies to watch", []),                     # 19
    ("make a to do list for tomorrow", "To do list for tomorrow", []),             # 19
    ("make a grocery list called weekly shop", "Weekly shop", []),
    ("make a grocery list with eggs, milk and bread", "Grocery list", ["eggs", "milk", "bread"]),
    ("make a list of eggs, milk, bread", "Checklist", ["eggs", "milk", "bread"]),
    ("make a shopping list", "Shopping list", []),
])
def test_list_titles(said, title, items):
    assert checklist_said(said) == ("make_checklist", {"title": title, "items": items})


# -- several jobs at once ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, count", [
    ("go through my email, and check for any purchase failures from apple or icloud", 1),      # 1
    ("check my email and tell me if anything is urgent", 1),
    ("check my calendar for tomorrow and tell me when i'm free", 1),
    ("draft an email to my boss saying i'll be late and show me before sending", 1),
    ("what's the weather tomorrow and what's on my calendar", 2),
    ("open spotify and play my liked songs", 2),
])
def test_steps(said, count):
    assert len(split_steps(said)) == count
