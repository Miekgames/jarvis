"""The second brain: capture, recall, open loops, and the daily rhythm."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.services.brain import Brain, split_dump, title_of, words_of
from backend.services.notes import NotesService


@pytest.fixture
async def brain(db, settings_store, scheduler):
    from backend.services.reminders import Reminders

    notes = NotesService(db)

    class Model:
        asked = []

        async def ask(self, prompt, purpose="fast"):
            self.asked.append(prompt)
            return "You said the spare key is under the blue pot [1] (on Sat 28 Nov)."

    return Brain(db, notes, settings_store, Model(), Reminders(scheduler), None,
                 services={"scheduler": scheduler})


async def test_capture_files_each_kind(brain):
    note = await brain.capture("The spare key is under the blue pot #home", "note")
    assert note["note"]["title"].startswith("The spare key") and "home" in note["note"]["tags"]
    idea = await brain.capture("an app that sorts my socks", "idea")
    assert idea["note"]["kind"] == "idea"
    todo = await brain.capture("Email the landlord tomorrow at 3", "todo")
    assert todo["loop"]["status"] == "open" and todo["reminder"] and todo["loop"]["due_at"]
    plain = await brain.capture("Buy batteries", "todo")
    assert plain["loop"] and plain["reminder"] is None
    journal = await brain.capture("great day at the lake", "journal")
    assert journal["kind"] == "journal"
    assert [l["text"] for l in await brain.open_loops()] == ["Email the landlord tomorrow at 3", "Buy batteries"]


async def test_a_brain_dump_splits_into_what_each_thought_is(brain):
    made = await brain.dump("call the bank; buy milk\nidea: a podcast about games\nthe car is due a service in May")
    kinds = [m["kind"] for m in made]
    assert kinds.count("todo") == 2 and "idea" in kinds and kinds.count("note") == 1
    assert split_dump("a; b c\n- d e") == ["b c", "d e"] or len(split_dump("one thing; another thing")) == 2


async def test_loops_are_found_closed_and_their_reminder_cancelled(brain, scheduler):
    made = await brain.capture("Email the landlord tomorrow at 3", "todo")
    assert (await brain.find_loop("the landlord email"))["id"] == made["loop"]["id"]
    assert await brain.find_loop("the dentist") is None
    await brain.close_loop(made["loop"]["id"])
    assert await brain.open_loops() == []
    assert await brain.reminders.list() == [] or all(not r["enabled"] for r in await brain.reminders.list())


async def test_asking_your_brain_searches_everything_kept(brain, db):
    await brain.capture("The spare key is under the blue pot", "note")
    await db.execute("INSERT INTO memory (id, category, key, value, created_at, updated_at) VALUES "
                     "('m1', 'fact', '', 'The owner keeps a spare key with Sam next door.', '2026-11-01', '2026-11-01')")
    found = await brain.ask("where is the spare key?")
    kinds = {i["kind"] for i in found["items"]}
    assert {"note", "memory"} <= kinds
    assert found["answer"].startswith("You said the spare key")
    assert "spare key" in brain.orchestrator.asked[-1] and "[1]" in brain.orchestrator.asked[-1]
    assert (await brain.ask("quantum chromodynamics"))["items"] == []
    context = await brain.context_for("where did I put the spare key")
    assert "From the owner's own notes" in context and "blue pot" in context


async def test_the_morning_brief_and_evening_wrap_are_built_from_real_rows(brain, notes_unused=None):
    await brain.capture("Email the landlord tomorrow at 3", "todo")
    await brain.capture("a sock-sorting app", "idea")
    morning = await brain.morning()
    assert "Good morning" in morning and "On your plate (1)" in morning and "Email the landlord" in morning
    evening = await brain.evening()
    assert "Your day" in evening and "Noted today" in evening and "Still open: 1" in evening
    journal = await brain.notes.journal()
    assert "Your day" in journal["body"], "the wrap-up is kept as the day's journal"
    await brain.evening(keep=False)
    assert (await brain.notes.journal())["body"].count("Your day") == 1, "a peek isn't journaled"
    weekly = await brain.weekly(keep=False)
    assert "Your week" in weekly and "1 still open" in weekly


async def test_the_rhythm_is_scheduled_once_and_can_be_moved(brain, scheduler):
    await brain.ensure_rhythm()
    rhythm = await brain.rhythm()
    assert all(item["on"] and item["schedule_id"] for item in rhythm.values())
    morning = await scheduler.get(rhythm["morning"]["schedule_id"])
    assert morning["cron"] == "0 8 * * *" and morning["action"] == {"kind": "brain", "which": "morning"}
    await brain.ensure_rhythm()
    assert len(await scheduler.list()) == 3, "not scheduled twice"
    moved = await brain.set_rhythm("morning", True, "07:30")
    assert (await scheduler.get(moved["schedule_id"]))["cron"] == "30 7 * * *"
    off = await brain.set_rhythm("evening", False)
    assert not off["on"] and len(await scheduler.list()) == 2


async def test_done_is_only_claimed_for_a_real_open_loop(brain):
    from backend.ai.tools.assist_phrases import assist_said

    await brain.capture("Email the landlord about the boiler", "todo")
    context = SimpleNamespace(get=lambda name, default=None: brain if name == "brain" else default)
    assert await assist_said("done with the landlord email", context) == (
        "close_loop", {"what": "the landlord email", "drop": False})
    # Not a to-do of theirs: left for the checklist (or the model).
    assert await assist_said("mark eggs as done", context) is None


def test_helpers():
    assert title_of("The spare key is under the pot. Also the gate code is 1234.") == "The spare key is under the pot"
    assert words_of("What did I say about Sam's birthday?") == ["sam", "birthday"]


def test_having_something_isnt_a_to_do_but_having_to_is():
    from backend.ai.tools.brain_tools import classify

    assert classify("i have a job interview tomorrow at 10, remind me at 8 to iron my shirt")[0] is None
    assert classify("i have a headache")[0] is None
    assert classify("I got a new phone")[0] is None
    for said in ("i have to call sam", "I need to email the landlord tomorrow at 3", "i gotta buy milk"):
        assert classify(said)[0] == "todo", said


async def test_the_reminder_is_at_the_time_it_was_asked_for(db, settings_store, scheduler):
    from backend.services.brain import Brain
    from backend.services.notes import NotesService

    class Reminders:
        def __init__(self):
            self.added = []

        async def add(self, message, when):
            self.added.append(when)
            return {"id": "rem_1"}

    reminders = Reminders()
    brain = Brain(db, NotesService(db), settings_store, None, reminders, None)
    await brain.capture("I need to pack for the interview tomorrow at 10, remind me at 8 to iron my shirt", "todo")
    assert reminders.added == ["at 8 to iron my shirt"]


async def test_the_nightly_brief_says_only_what_changed_since_last_night(brain):
    """2.1 (second list): the scheduled evening brief, each night, leaves out what it said last night and says
    what's open as what changed. Asking "how was my day?" still gets all of it."""
    await brain.capture("Email the landlord tomorrow at 3", "todo")
    first = (await brain.deliver("evening"))["text"]
    assert "Still open: 1" in first                                     # the first night: as before

    second = (await brain.deliver("evening"))["text"]                   # nothing new since
    assert "Still open" not in second and "Noted today" not in second
    assert "Nothing new since last night's." in second

    fresh = await brain.capture("Book the dentist", "todo")
    old = [loop for loop in await brain.open_loops() if loop["id"] != fresh["loop"]["id"]]
    await brain.close_loop(old[0]["id"])
    third = (await brain.deliver("evening"))["text"]
    assert "1 new to do since last night (like “Book the dentist”)" in third and "1 done or dropped" in third
    assert "1 open." in third

    asked = await brain.evening(keep=False)                              # asked for: the whole day
    assert "Still open: 1" in asked
    journal = (await brain.notes.journal())["body"]
    assert journal.count("Still open") == 3, "the journal keeps the whole day each night, not just the changes"
