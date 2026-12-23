"""Earlier days (3.0): what was said and done on a day that's over, kept, found and forgotten."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools.assist_phrases import assist_said
from backend.ai.tools.days_tools import days_said
from backend.core.util import iso
from backend.security import vault
from backend.services import days as days_mod
from backend.services.days import Days, local_bounds, spoken_day, which_days

TODAY = datetime.now().astimezone().date()


def _at(day: date, hour: int, minute: int = 0) -> str:
    moment = datetime.combine(day, datetime.min.time()).astimezone().replace(hour=hour, minute=minute)
    return iso(moment.astimezone(timezone.utc))


class Brain:
    """Stands in for the local AI: says back a diary of what it was given."""
    def __init__(self, answer="- You asked about the printer jam.\n- We fixed the nozzle temperature."):
        self.answer, self.asked = answer, []

    async def ask(self, prompt, system="", **kw):
        self.asked.append((prompt, system))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def owner_busy(self):
        return False


async def _say(db, conversation, day, hour, role, text, title="Printer trouble"):
    if not await db.fetch_one("SELECT id FROM conversations WHERE id = ?", (conversation,)):
        await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                         (conversation, title, _at(day, hour), _at(day, hour)))
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     (f"m{hour}{len(text)}{role}{conversation}{day}", conversation, role, text, "[]", _at(day, hour)))


async def _did(db, day, hour, what, conversation="c1"):
    await db.execute("INSERT INTO commands (ts, text, source, conversation_id, result_summary) VALUES (?,?,?,?,?)",
                     (_at(day, hour), "x", "text", conversation, what))


@pytest.fixture
async def world(db, settings_store):
    brain = Brain()
    return {"db": db, "settings_store": settings_store, "brain": brain, "days": Days(db, settings_store, None, brain)}


# -- which day ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, back", [
    ("yesterday", 1), ("last night", 1), ("3 days ago", 3), ("two days ago", 2),
])
def test_which_day(said, back):
    day = (TODAY - timedelta(days=back)).isoformat()
    assert which_days(said, TODAY) == (day, day)


def test_weekdays_are_the_last_one_before_today():
    monday = date(2026, 12, 21)              # a Monday
    assert which_days("on Monday", monday) == ("2026-12-14", "2026-12-14"), "Monday said on a Monday is last week's"
    assert which_days("friday", monday) == ("2026-12-18", "2026-12-18")
    assert which_days("last Sunday", monday) == ("2026-12-20", "2026-12-20")
    assert which_days("last week", monday) == ("2026-12-14", "2026-12-20")
    assert which_days("december 18", monday) == ("2026-12-18", "2026-12-18")
    assert which_days("the weekend", monday) == ("2026-12-19", "2026-12-20")
    assert which_days("banana", monday) == ("", ""), "not a day"


def test_said_back():
    assert spoken_day(TODAY.isoformat(), TODAY) == "today"
    assert spoken_day((TODAY - timedelta(days=1)).isoformat(), TODAY) == "yesterday"
    assert spoken_day("2026-12-18", date(2026, 12, 21)) == "on Friday"


def test_a_day_is_the_local_one():
    low, high = local_bounds("2026-12-18")
    assert datetime.fromisoformat(low.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M") == "2026-12-18 00:00"
    assert datetime.fromisoformat(high.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M") == "2026-12-19 00:00"


# -- the words ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words, tool, arguments", [
    ("what did we talk about yesterday?", "earlier_days", {"when": "yesterday"}),
    ("Jarvis, what did we talk about on Monday", "earlier_days", {"when": "on Monday"}),
    ("what did I do last week", "earlier_days", {"when": "last week"}),
    ("what did you do yesterday", "earlier_days", {"when": "yesterday"}),
    ("what did we get done on friday?", "earlier_days", {"when": "on friday"}),
    ("remind me what we were working on yesterday", "worked_on", {"when": "yesterday"}),   # the work itself (3.0)
    ("what were we talking about 3 days ago", "earlier_days", {"when": "3 days ago"}),
    ("tell me what we talked about on Monday", "earlier_days", {"when": "on Monday"}),
    ("remind me what I did yesterday", "earlier_days", {"when": "yesterday"}),
    ("what happened yesterday?", "earlier_days", {"when": "yesterday"}),
    ("what did we talk about earlier", "earlier_days", {"when": "earlier"}),
    ("what did we talk about today", "earlier_days", {"when": "today"}),
    ("when did we last talk about the printer?", "when_we_talked", {"about": "printer"}),
    ("when was the last time we talked about flights", "when_we_talked", {"about": "flights"}),
    ("when did I ask you about my essay", "when_we_talked", {"about": "essay"}),
    ("forget what we talked about yesterday", "forget_days", {"when": "yesterday"}),
    ("delete what we said on Monday", "forget_days", {"when": "on Monday"}),
])
def test_the_words(words, tool, arguments):
    assert days_said(words) == (tool, arguments)


@pytest.mark.parametrize("words", [
    "what happened in March?", "what did I say about the spare key?", "what did we talk about", "what did I do wrong",
    "what did you do to my files", "what happened to my download", "when did I start my job", "forget that I'm vegetarian",
    "what did we talk about banana", "when is my next class", "what did I eat", "tell me what you did to my files",
    "what I did was wrong", "remind me what we said",
])
def test_other_things_are_left_alone(words):
    assert days_said(words) is None


async def test_the_words_go_to_it_before_anything_else(db):
    assert await assist_said("what did we talk about yesterday?", None) == ("earlier_days", {"when": "yesterday"})


# -- writing a day up -------------------------------------------------------------------------------------------
async def test_a_day_is_written_up_from_what_was_said_and_done(world):
    db, days = world["db"], world["days"]
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "c1", yesterday, 10, "user", "my printer keeps jamming on the first layer")
    await _say(db, "c1", yesterday, 10, "assistant", "Try raising the nozzle temperature by five degrees.")
    await _did(db, yesterday, 11, "Set a timer for 20 minutes")
    await _did(db, yesterday, 12, "Set a timer for 20 minutes")              # said once
    await _say(db, "c0", TODAY - timedelta(days=2), 9, "user", "not that day")
    made = await days.make(yesterday.isoformat())
    assert made["by_model"] and "printer jam" in made["summary"]
    assert made["done"] == ["Set a timer for 20 minutes"]
    prompt = world["brain"].asked[0][0]
    assert "my printer keeps jamming" in prompt and "nozzle temperature" in prompt and "not that day" not in prompt
    assert "printer" in made["topics"]


async def test_without_the_ai_it_says_the_names_and_says_so(db, settings_store):
    days = Days(db, settings_store, None, Brain(RuntimeError("Ollama isn't running")))
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "c1", yesterday, 10, "user", "my printer keeps jamming", title="Printer trouble")
    made = await days.make(yesterday.isoformat())
    assert not made["by_model"] and made["summary"] == "- Talked about: Printer trouble"
    registry = build_registry({"db": db, "settings_store": settings_store, "days": days})
    said = (await registry.dispatch("earlier_days", {"when": "yesterday"})).message
    assert "going by the conversations' names" in said and "Printer trouble" in said


async def test_the_ai_s_extra_words_are_dropped():
    assert days_mod._diary("Here's the diary:\n1. You asked about X.\n* We did Y\n\n") == "- You asked about X.\n- We did Y"


async def test_a_quiet_day_has_nothing(world):
    assert await world["days"].make((TODAY - timedelta(days=1)).isoformat()) is None


async def test_it_is_kept_encrypted(world, monkeypatch):
    sealed = []

    class Key:
        def encrypt(self, value):
            sealed.append(value)
            return "enc1:" + str(value)

    monkeypatch.setattr(vault, "_active", Key())
    assert vault.protected_positions(
        "INSERT INTO days (day, summary, topics, done, work, said, by_model, forgotten, made_at) VALUES (?,?,?,?,?,?,?,0,?)"
    ) == [1, 2, 3, 4]
    assert vault.PROTECTED["days"] == ("summary", "topics", "done", "work")     # what was worked on too (3.0)


async def test_catching_up_writes_the_days_that_are_over_newest_first(world):
    db, days = world["db"], world["days"]
    for back in (1, 2, 5):
        await _say(db, f"c{back}", TODAY - timedelta(days=back), 10, "user", f"day {back} printer")
    await _say(db, "ct", TODAY, 1, "user", "today isn't over")
    assert await days.catch_up(limit=1) == 1
    assert await db.fetch_value("SELECT day FROM days") == (TODAY - timedelta(days=1)).isoformat()
    assert await days.catch_up(limit=5) == 2
    assert await db.fetch_value("SELECT COUNT(*) FROM days WHERE day = ?", (TODAY.isoformat(),)) == 0, "today is never written up"
    assert await days.catch_up(limit=5) == 0, "nothing twice"


async def test_it_waits_while_the_owner_is_being_answered(world):
    await _say(world["db"], "c1", TODAY - timedelta(days=1), 10, "user", "printer")
    world["brain"].owner_busy = lambda: True
    assert await world["days"].catch_up() == 0 and not world["brain"].asked


# -- asking about it ----------------------------------------------------------------------------------------------
async def test_what_did_we_talk_about_yesterday(world):
    db = world["db"]
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "c1", yesterday, 10, "user", "my printer keeps jamming")
    await _did(db, yesterday, 11, "Added eggs to your shopping list")
    registry = build_registry({"db": db, "settings_store": world["settings_store"], "days": world["days"]})
    result = await registry.dispatch("earlier_days", {"when": "yesterday"})
    assert result.ok and result.message.startswith("Yesterday:")
    assert "printer jam" in result.message and "- Added eggs to your shopping list" in result.message
    nothing = await registry.dispatch("earlier_days", {"when": "3 days ago"})
    assert nothing.ok and "nothing from" in nothing.message
    bad = await registry.dispatch("earlier_days", {"when": "banana"})
    assert not bad.ok and "which day" in bad.message


async def test_today_so_far_is_said_without_the_ai(world):
    db = world["db"]
    await _say(db, "c1", TODAY, 0, "user", "hello", title="Morning plans")
    await _did(db, TODAY, 0, "Opened Spotify")
    registry = build_registry({"db": db, "settings_store": world["settings_store"], "days": world["days"]})
    result = await registry.dispatch("earlier_days", {"when": "today"})
    assert "Morning plans" in result.message and "Opened Spotify" in result.message and not world["brain"].asked


async def test_when_did_we_last_talk_about_it(world):
    db = world["db"]
    await _say(db, "c1", TODAY - timedelta(days=9), 14, "user", "the printer is making a clicking noise")
    await _say(db, "c1", TODAY - timedelta(days=9), 15, "user", "the printer works again")
    await _say(db, "c2", TODAY - timedelta(days=2), 8, "user", "should I buy a new printer?")
    await _say(db, "c3", TODAY - timedelta(days=1), 8, "user", "what's the weather")
    found = await world["days"].when_said("the printer")
    assert [f["day"] for f in found] == [(TODAY - timedelta(days=2)).isoformat(), (TODAY - timedelta(days=9)).isoformat()]
    assert found[1]["text"] == "the printer is making a clicking noise", "the first thing said that day"
    registry = build_registry({"db": db, "settings_store": world["settings_store"], "days": world["days"]})
    said = (await registry.dispatch("when_we_talked", {"about": "printers"})).message
    assert said.startswith("The last time was on ") and "should I buy a new printer?" in said and "Before that:" in said
    assert "can't find" in (await registry.dispatch("when_we_talked", {"about": "submarines"})).message


async def test_asking_about_days_isnt_what_was_talked_about(world):
    db, days = world["db"], world["days"]
    now = datetime.now(timezone.utc)
    await _say(db, "c1", TODAY - timedelta(days=3), 10, "user", "my printer jammed again")
    # Asked just now: the question itself is never the answer.
    await _say(db, "c9", TODAY - timedelta(days=5), 9, "user", "hello")
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     ("mnow", "c9", "user", "when did we last talk about the printer?", "[]", iso(now)))
    found = await days.when_said("printer")
    assert [f["day"] for f in found] == [(TODAY - timedelta(days=3)).isoformat()]
    assert found[0]["text"] == "my printer jammed again"
    # Asked yesterday, with its answer: left out of the day, and of its names.
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "c2", yesterday, 9, "user", "what did we talk about on Monday?", title="what did we talk about on Monday?")
    await _say(db, "c2", yesterday, 9, "assistant", "On Monday: the printer jam.")
    await _say(db, "c2", yesterday, 10, "user", "plan the camping trip")
    had = await days.gather(yesterday.isoformat())
    assert [w for _who, w, _at in had["said"]] == ["plan the camping trip"] and had["titles"] == []
    assert [f["day"] for f in await days.when_said("printer")] == [(TODAY - timedelta(days=3)).isoformat()]


async def test_the_ai_is_told_yesterday_and_a_day_the_message_is_about(world):
    db, days = world["db"], world["days"]
    await _say(db, "c1", TODAY - timedelta(days=1), 10, "user", "hello")
    await days.make((TODAY - timedelta(days=1)).isoformat())
    world["brain"].answer = "- We planned the camping trip to the lake."
    await _say(db, "c2", TODAY - timedelta(days=6), 10, "user", "camping")
    await days.make((TODAY - timedelta(days=6)).isoformat())
    block = await days.context_block("what was the plan for camping?")
    assert block.startswith("Earlier days") and "printer jam" in block and "camping trip" in block
    assert "camping trip" not in await days.context_block("what time is it"), "only a day the message is about"
    assert "don't bring it up" in block


# -- what it never keeps ------------------------------------------------------------------------------------------
async def test_nothing_while_memory_is_off(db, settings_store):
    class Off:
        async def enabled(self):
            return False

    days = Days(db, settings_store, Off(), Brain())
    await _say(db, "c1", TODAY - timedelta(days=1), 10, "user", "printer")
    assert await days.catch_up() == 0 and await days.context_block("printer") == ""
    registry = build_registry({"db": db, "settings_store": settings_store, "days": days})
    assert "Memory is switched off" in (await registry.dispatch("earlier_days", {"when": "yesterday"})).message


async def test_other_people_s_questions_in_show_mode_are_left_out(world):
    db, store = world["db"], world["settings_store"]
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "mine", yesterday, 10, "user", "my printer jammed")
    await _say(db, "shown", yesterday, 11, "user", "what's your secret recipe", title="Show mode")
    await _did(db, yesterday, 11, "Told a joke", conversation="shown")
    await store.set("show_mode_chats", ["shown"], actor="jarvis")
    await world["days"].make(yesterday.isoformat())
    prompt = world["brain"].asked[0][0]
    assert "my printer jammed" in prompt and "secret recipe" not in prompt
    assert (await world["days"].get(yesterday.isoformat()))["done"] == []
    assert await world["days"].when_said("secret recipe") == []


async def test_show_mode_remembers_which_chats_were_its(db, settings_store):
    from backend.services import show_mode

    class Talker:
        active_conversation_id = "mine"

        async def recent_conversation(self):
            return "mine"

        async def ensure_conversation(self, _):
            return "conv_show9"

    await show_mode.turn({"db": db, "settings_store": settings_store, "orchestrator": Talker()}, True)
    assert await settings_store.get("show_mode_chats", []) == ["conv_show9"]
    await show_mode.turn({"db": db, "settings_store": settings_store, "orchestrator": Talker()}, False)


async def test_a_forgotten_day_stays_forgotten(world, audit):
    db, days = world["db"], world["days"]
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "c1", yesterday, 10, "user", "my printer jammed")
    await days.make(yesterday.isoformat())
    registry = build_registry({"db": db, "settings_store": world["settings_store"], "days": days, "audit": audit})
    result = await registry.dispatch("forget_days", {"when": "yesterday"})
    assert result.ok and "Forgotten: yesterday" in result.message and "still in History" in result.message
    assert await days.get(yesterday.isoformat()) is None
    assert await days.make(yesterday.isoformat()) is None and await days.catch_up() == 0, "never made again"
    assert "printer" not in await days.context_block("printer")
    assert await days.when_said("printer") == []
    assert await db.fetch_value("SELECT COUNT(*) FROM messages") == 1, "the conversation itself stays"
    assert await db.fetch_value("SELECT COUNT(*) FROM audit_log WHERE event = 'days.forget'") == 1


def test_forgetting_needs_the_words_to_say_so():
    assert days_said("I forgot what we talked about yesterday") is None


async def test_a_deleted_conversation_leaves_the_day(world):
    db, days = world["db"], world["days"]
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "c1", yesterday, 10, "user", "my printer jammed")
    await _say(db, "c2", yesterday, 12, "user", "plan the party", title="Party")
    await days.make(yesterday.isoformat())
    had = await days.days_of("c2")
    assert had == [yesterday.isoformat()]
    await db.execute("DELETE FROM messages WHERE conversation_id = 'c2'")
    await db.execute("DELETE FROM conversations WHERE id = 'c2'")
    await days.redo(had)
    world["brain"].asked.clear()
    await days.get(yesterday.isoformat())                              # made again when asked
    assert "plan the party" not in world["brain"].asked[0][0] and "printer" in world["brain"].asked[0][0]


async def test_deleting_all_conversations_takes_the_days_too():
    from backend.api.config_routes import DELETABLE
    assert "DELETE FROM days" in DELETABLE["conversations"]


async def test_old_chats_removed_by_the_time_limit_take_their_days(db, settings_store):
    from backend.security.retention import BY_KEY, Retention

    keeper = Retention(db, settings_store)
    old = TODAY - timedelta(days=60)
    await _say(db, "old", old, 10, "user", "long ago")
    await db.execute("UPDATE conversations SET updated_at = ?, created_at = ? WHERE id = 'old'", (_at(old, 10), _at(old, 10)))
    await db.execute("INSERT INTO days (day, summary, made_at) VALUES (?, 'x', ?)", (old.isoformat(), _at(old, 11)))
    await db.execute("INSERT INTO days (day, summary, made_at) VALUES (?, 'y', ?)", ((TODAY - timedelta(days=1)).isoformat(), _at(old, 11)))
    await keeper._remove(BY_KEY["chats"], 30, None)
    assert [r["day"] for r in await db.fetch_all("SELECT day FROM days")] == [(TODAY - timedelta(days=1)).isoformat()]


# -- on the lists -------------------------------------------------------------------------------------------------
def test_it_is_on_the_help_list_and_the_phrase_table():
    from backend.ai.phrasebook import SAID
    from backend.services.help import SECTIONS

    tools = {line.tool for section in SECTIONS for line in section.lines}
    assert {"earlier_days", "when_we_talked", "forget_days"} <= tools
    assert ("what did we talk about yesterday?", "earlier_days") in SAID


# -- the Memory panel's Earlier days --------------------------------------------------------------------------------
async def test_the_panel_lists_them_and_forgets_one(world, audit, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.api import ai_routes, data_routes
    from backend.api.deps import current_user

    db, days = world["db"], world["days"]
    yesterday = TODAY - timedelta(days=1)
    await _say(db, "c1", yesterday, 10, "user", "my printer jammed")
    await _say(db, "c2", TODAY, 0, "user", "hi", title="Morning plans")
    await days.make(yesterday.isoformat())
    services = {"days": days, "audit": audit, "db": db}
    app = FastAPI()
    for routes in (data_routes, ai_routes):
        monkeypatch.setattr(routes.container, "get", lambda name: services.get(name))
        app.include_router(routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        got = (await client.get("/api/days")).json()
        assert got["on"] and [d["day"] for d in got["days"]] == [yesterday.isoformat()]
        assert "printer jam" in got["days"][0]["summary"] and "Morning plans" in got["today"]["summary"]
        assert (await client.delete(f"/api/days/{yesterday.isoformat()}")).json() == {"forgotten": yesterday.isoformat()}
        assert (await client.get("/api/days")).json()["days"] == []
        assert (await client.delete("/api/days/../../etc")).status_code == 404
        assert (await client.delete("/api/days/yesterday")).status_code == 404
        # Deleting a chat in History takes it out of its day, which is then made again without it.
        await _say(db, "c3", yesterday - timedelta(days=1), 9, "user", "plan the party")
        await days.make((yesterday - timedelta(days=1)).isoformat())
        assert (await client.delete("/api/ai/conversations/c3")).json() == {"deleted": True}
        assert await db.fetch_value("SELECT COUNT(*) FROM days WHERE day = ?", ((yesterday - timedelta(days=1)).isoformat(),)) == 0
    assert await db.fetch_value("SELECT COUNT(*) FROM audit_log WHERE event = 'days.forget'") == 1


def test_the_panel_has_the_tab():
    from pathlib import Path

    panel = Path("frontend/src/components/Panels.tsx").read_text(encoding="utf-8")
    assert "tab('days', 'Earlier days')" in panel and "api.del(`/days/${day.day}`)" in panel
