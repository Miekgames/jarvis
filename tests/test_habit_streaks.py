"""Habit streaks (3.0, the owner's list 49): the words, the tool on the real habit service (a test database), and
the reminder. No real notification is sent."""
from __future__ import annotations

from datetime import datetime, timedelta

from backend.ai.tools.habit_tools import habit_did, habit_said, might_be_habit, pick_habit
from backend.services.focus import FocusService
from backend.services.habit_nudges import HabitNudges, clock_time, said_time

READ = {"id": "h1", "name": "read 20 minutes"}
MEDITATE = {"id": "h2", "name": "meditate"}
WORK_OUT = {"id": "h3", "name": "work out"}
TRACKED = [READ, MEDITATE, WORK_OUT]


def test_said_with_habit_in_it():
    assert habit_said("add a habit: read 20 minutes") == ("habits", {"action": "add", "name": "read 20 minutes",
                                                                      "cadence": "daily"})
    assert habit_said("start a weekly habit of calling grandma") == \
        ("habits", {"action": "add", "name": "calling grandma", "cadence": "weekly"})
    assert habit_said("what are my streaks?") == ("habits", {"action": "streaks"})
    assert habit_said("stop tracking the reading habit") == ("habits", {"action": "stop", "name": "reading"})
    assert habit_said("remind me about my reading habit at 8pm") == \
        ("habits", {"action": "remind", "name": "reading", "at": "8pm"})
    assert habit_said("turn off the reading habit reminder") == ("habits", {"action": "remind", "name": "reading",
                                                                            "at": "off"})
    assert habit_said("mark my reading habit done") == ("habits", {"action": "done", "name": "reading"})
    assert habit_said("make me a habit app") is None and habit_said("create a habit tracker") is None
    assert habit_said("what are my habits") is None, "that's what JARVIS has learned about the owner's commands"


def test_said_without_habit_only_for_a_tracked_one():
    assert pick_habit(TRACKED, "reading") is READ and pick_habit(TRACKED, "meditation") is MEDITATE
    assert habit_did("mark reading done", TRACKED) == ("habits", {"action": "done", "name": "read 20 minutes"})
    assert habit_did("I meditated today", TRACKED) == ("habits", {"action": "done", "name": "meditate"})
    assert habit_did("I worked out today", TRACKED) == ("habits", {"action": "done", "name": "work out"})
    assert habit_did("I read today", TRACKED) == ("habits", {"action": "done", "name": "read 20 minutes"})
    assert habit_did("I did my reading", TRACKED) == ("habits", {"action": "done", "name": "read 20 minutes"})
    assert habit_did("how's my reading streak?", TRACKED) == ("habits", {"action": "streaks", "name": "read 20 minutes"})
    assert habit_did("remind me at 9 if I haven't meditated", TRACKED) == \
        ("habits", {"action": "remind", "name": "meditate", "at": "9"})
    assert habit_did("I work today", TRACKED) is None, "not a past tense: not the work-out habit"
    assert habit_did("mark buy milk done", TRACKED) is None and habit_did("I have a meeting today", TRACKED) is None
    assert might_be_habit("mark buy milk done") and not might_be_habit("what's the weather")


def test_times():
    assert clock_time("8pm") == "20:00" and clock_time("8:30 pm") == "20:30" and clock_time("20:15") == "20:15"
    assert clock_time("9") == "21:00" and clock_time("10") == "22:00" and clock_time("12am") == "00:00"
    assert clock_time("soon") is None and said_time("20:30") == "8:30 PM" and said_time("07:00") == "7 AM"


async def test_the_tool_on_real_habits(db):
    from backend.ai.tools import habit_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    focus = FocusService(db)
    registry = ToolRegistry(ToolContext(focus=focus))
    habit_tools.register(registry)
    run = registry.get("habits").handler
    added = await run(registry.context, action="add", name="read 20 minutes")
    assert added.ok and added.message.startswith("Tracking “read 20 minutes” every day.")
    habit = (await focus.habits())[0]
    for back in (2, 1):                                     # the two days before today
        await focus.check_in(habit["id"], 1, day=(datetime.now().date() - timedelta(days=back)).isoformat())
    done = await run(registry.context, action="done", name="reading")
    assert done.message == "Done: “read 20 minutes”. That's 3 days in a row."
    streak = await run(registry.context, action="streaks", name="reading")
    assert streak.message == "Your “read 20 minutes” streak: 3 days. Done today."
    undone = await run(registry.context, action="undo", name="reading")
    assert undone.ok and (await focus.habits())[0]["done_today"] is False
    listed = await run(registry.context, action="streaks")
    assert listed.message == "Your habits:\n- read 20 minutes: 2 days", "today's undone, so today's gone from it"
    assert not (await run(registry.context, action="done", name="juggling")).ok
    stopped = await run(registry.context, action="stop", name="reading")
    assert stopped.ok and await focus.habits() == []
    again = await run(registry.context, action="add", name="read 20 minutes")
    assert again.ok
    assert (await focus.resolve_habit("read 20 minutes"))["archived"] is False, "the one tracked now, not the stopped one"


async def test_a_reminder_only_when_not_done(db, settings_store):
    focus = FocusService(db)
    told = []

    class Notes:
        async def create(self, title, body="", **kw):
            told.append(title)

    habit = await focus.add_habit("meditate")
    now = [datetime.now().replace(hour=19, minute=0)]
    nudges = HabitNudges({"settings_store": settings_store, "focus": focus, "notifications": Notes()}, now=lambda: now[0])
    await nudges.set(habit["id"], "20:00")
    assert await nudges.check() == [], "not time yet"
    now[0] = now[0].replace(hour=20, minute=5)
    assert await nudges.check() == ["You haven't done “meditate” yet today."]
    assert told == ["🔁 You haven't done “meditate” yet today."]
    assert await nudges.check() == [], "once a day"
    other = await focus.add_habit("stretch")
    await nudges.set(other["id"], "20:00")
    await focus.check_in(other["id"], 1)
    assert await nudges.check() == [], "done today: no reminder"
    await focus.archive_habit(other["id"])
    await nudges.check()
    assert other["id"] not in await nudges.reminders(), "a stopped habit's reminder goes too"
