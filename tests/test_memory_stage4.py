"""Stage 4 memory: what's current and what's history, assumptions, temporary facts, the timeline.

The owner's choices this follows:
* a new fact that makes an old one untrue replaces it, says so in one line, and the
  old one is kept as history -- never deleted -- and can be put back;
* what ORION picks up on its own is an assumption until confirmed, asked about in a
  short batch in the evening wrap-up, never mid-conversation;
* temporary facts ("I'm in Paris this week") stop being used when they end;
* the timeline has life events, finished goals and projects, past calendar events and
  each day's journal highlights.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.ai import memory_care as mc
from backend.ai.learning import FactLearner, parse_events, parse_facts
from backend.ai.memory import ASSUMED_CONFIDENCE, REINFORCED_MAX, MemoryStore
from backend.ai.tools import memory_tools
from backend.core.util import new_id, now_iso
from backend.intelligence.timeline import Timeline

NOW = datetime(2026, 12, 3, 19, 0, tzinfo=timezone(timedelta(hours=-5)))   # a Thursday evening


@pytest.fixture
async def memory(db, settings_store):
    return MemoryStore(db, settings_store)


@pytest.fixture
def timeline(db):
    return Timeline(db)


def _ago(**delta) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


# -- the store ---------------------------------------------------------------------------------------------
async def test_picked_up_is_assumed_said_is_confirmed(memory):
    told = await memory.remember("The user is a nurse", "fact", source="orion")
    learned = await memory.remember("The user likes jazz", "preference", source="learned")
    assert told["confirmed"] and told["confidence"] == 100
    assert not learned["confirmed"] and learned["confidence"] == ASSUMED_CONFIDENCE
    assert [m["id"] for m in await memory.list(status="assumed")] == [learned["id"]]
    assert {m["id"] for m in await memory.list()} == {told["id"], learned["id"]}
    stats = await memory.stats()
    assert stats["total"] == 2 and stats["assumed"] == 1 and stats["history"] == 0

    block = await memory.context_block("jazz nurse")
    assert "likes jazz (assumed, not confirmed)" in block
    assert "is a nurse (assumed" not in block
    assert "Don't state them as fact" in block
    await memory.confirm([learned["id"]])
    assert "Don't state them as fact" not in await memory.context_block("jazz nurse")


def test_the_events_timeline_doesnt_hide_the_chat_history():
    """`Orchestrator.timeline()` is the conversation history the app loads; the owner's
    events live on `life_events`. An attribute named `timeline` hid the method (a 500)."""
    import inspect

    from backend import container as built
    from backend.ai.orchestrator import Orchestrator

    assert inspect.iscoroutinefunction(Orchestrator.timeline)
    assert "self.timeline =" not in inspect.getsource(Orchestrator)
    assert "orchestrator.timeline =" not in inspect.getsource(built)


async def test_a_temporary_fact_runs_out_into_history(memory):
    away = await memory.remember("The user is in Paris", "fact", expires_at=_ago(minutes=1))
    lasting = await memory.remember("The user lives in Leeds", "fact")
    soon = await memory.remember("The user is ill", "fact", expires_at=(datetime.now(timezone.utc)
                                                                       + timedelta(days=2)).isoformat())
    assert await memory.expire_due() == 1
    assert "(only until" in await memory.context_block("ill")
    current = {m["id"] for m in await memory.list()}
    assert away["id"] not in current and {lasting["id"], soon["id"]} <= current
    history = await memory.list(status="history")
    assert [h["id"] for h in history] == [away["id"]] and history[0]["status"] == "expired"
    assert history[0]["ended_at"]


async def test_replaced_is_kept_and_can_be_put_back(memory):
    chicago = await memory.remember("The user lives in Chicago", "fact")
    denver = await memory.remember("The user lives in Denver", "fact")
    await memory.replace(chicago["id"], denver["id"])
    assert [m["id"] for m in await memory.list()] == [denver["id"]]
    old = await memory.get(chicago["id"])
    assert old["status"] == "outdated" and old["replaced_by"] == denver["id"] and old["ended_at"]
    assert "Chicago" not in await memory.context_block("where do I live")

    restored, demoted = await memory.restore(chicago["id"])
    assert restored["status"] == "current" and restored["replaced_by"] == "" and restored["ended_at"] == ""
    assert demoted["id"] == denver["id"] and demoted["status"] == "outdated" and demoted["replaced_by"] == chicago["id"]
    assert [m["id"] for m in await memory.list()] == [chicago["id"]]
    # Nothing was deleted along the way.
    assert len(await memory.list(status=None)) == 2


async def test_putting_back_an_expired_one_clears_its_end(memory):
    away = await memory.remember("The user is in Paris", "fact", expires_at=_ago(minutes=1))
    await memory.expire_due()
    restored, demoted = await memory.restore(away["id"])
    assert restored["status"] == "current" and not restored["expires_at"] and demoted is None


async def test_a_keyed_memory_that_changes_keeps_the_old_value(memory):
    first = await memory.remember("Works at Acme", "fact", key="job")
    again = await memory.remember("Works at Acme", "fact", key="job", importance=4)
    assert again["id"] == first["id"] and again["importance"] == 4
    changed = await memory.remember("Works at Globex", "fact", key="job")
    assert changed["id"] != first["id"] and changed["replaced"]["id"] == first["id"]
    assert (await memory.get(first["id"]))["status"] == "outdated"
    assert [m["value"] for m in await memory.list()] == ["Works at Globex"]


async def test_confirm_reject_and_reinforce(memory):
    a = await memory.remember("The user likes jazz", "preference", source="learned")
    b = await memory.remember("The user is vegetarian", "preference", source="learned")
    for _ in range(5):
        await memory.reinforce(a["id"])
    assert (await memory.get(a["id"]))["confidence"] == REINFORCED_MAX
    assert await memory.confirm([a["id"]]) == 1
    assert (await memory.get(a["id"]))["confirmed"] and (await memory.get(a["id"]))["confidence"] == 100
    assert await memory.reject([b["id"]]) == 1
    assert (await memory.get(b["id"]))["status"] == "rejected"
    assert await memory.rejected_values() == ["The user is vegetarian"]
    assert await memory.list(status="assumed") == []


async def test_a_batch_is_asked_once_and_answered(memory):
    made = [await memory.remember(f"The user likes thing number {n}", "preference", source="learned")
            for n in range(3)]
    batch = await memory.to_confirm(5)
    assert [m["id"] for m in batch] == [m["id"] for m in made]
    await memory.mark_asked([m["id"] for m in batch])
    assert await memory.to_confirm(5) == []                  # never asked twice
    assert [m["id"] for m in await memory.awaiting_answer()] == [m["id"] for m in made]
    await memory.confirm([made[0]["id"], made[2]["id"]])
    assert len(await memory.awaiting_answer()) == 3          # still numbered as shown
    await memory.reject([made[1]["id"]])
    assert await memory.awaiting_answer() == []              # all answered


async def test_an_old_batch_cant_be_answered(memory):
    made = await memory.remember("The user likes jazz", "preference", source="learned")
    await memory.mark_asked([made["id"]], when=_ago(hours=30))
    assert await memory.awaiting_answer() == []


# -- helpers -----------------------------------------------------------------------------------------------
def test_when_a_temporary_fact_ends():
    assert mc.until_from("", NOW) is None and mc.until_from("forever", NOW) is None
    today = datetime.fromisoformat(mc.until_from("today", NOW)).astimezone(NOW.tzinfo)
    assert (today.date().isoformat(), today.hour) == ("2026-12-03", 23)
    week = datetime.fromisoformat(mc.until_from("this week", NOW)).astimezone(NOW.tzinfo)
    assert week.date().isoformat() == "2026-12-06"               # to Sunday
    until = datetime.fromisoformat(mc.until_from("until 2026-12-10", NOW)).astimezone(NOW.tzinfo)
    assert until.date().isoformat() == "2026-12-10"


def test_when_something_happened():
    assert mc.day_from("yesterday", NOW) == "2026-12-02"
    assert mc.day_from("2026-03-04", NOW) == "2026-03-04"
    assert mc.day_from("in March", NOW) == "2026-03-01"
    assert mc.day_from("3 days ago", NOW) == "2026-11-30"


def test_periods_for_the_timeline():
    assert mc.period_range("March", NOW) == ("2026-03-01", "2026-03-31")
    assert mc.period_range("last month", NOW) == ("2026-11-01", "2026-11-30")
    assert mc.period_range("2025", NOW) == ("2025-01-01", "2025-12-31")
    assert mc.period_range("everything", NOW) == (None, None)


def test_a_memory_said_back_to_the_owner():
    assert mc.as_you("The user lives in Denver") == "you live in Denver"
    assert mc.said_back("The user's sister is called Ana") == "Your sister is called Ana"
    assert mc.as_you("The user wants to remove pull ups from their checklist") == \
        "you want to remove pull ups from your checklist"
    # Someone else in it: "their" may be theirs.
    assert mc.as_you("The user takes their kids to school and picks them up").startswith("you take their kids")
    assert mc.as_you("The user's friends say their dog is loud") == "your friends say their dog is loud"
    note = mc.replaced_note({"value": "The user lives in Chicago"}, {"value": "The user lives in Denver"})
    assert "you live in Denver" in note and "you live in Chicago" in note and "put it back" in note


@pytest.mark.parametrize("said, expected", [
    ("those are right", ({1, 2, 3}, set())),
    ("yes they're all correct", ({1, 2, 3}, set())),
    ("2 is wrong", ({1, 3}, {2})),
    ("the second one is wrong", ({1, 3}, {2})),
    ("1 is right, 3 is wrong", ({1}, {3})),
    ("they're all wrong", (set(), {1, 2, 3})),
    ("yep", None),
    ("yes", None),
    ("what's the weather", None),
])
def test_answers_to_the_batch(said, expected):
    assert mc.batch_answer(said, 3) == expected


def test_put_it_back():
    assert mc.put_back_said("put it back") and mc.put_back_said("No, put the old one back.")
    assert mc.put_back_said("undo that memory change")
    assert not mc.put_back_said("put the kettle on")


def test_candidates_never_include_a_pinned_memory():
    new = {"id": "n", "value": "The user lives in Denver", "category": "fact"}
    pool = [{"id": "a", "value": "The user lives in Chicago", "category": "fact"},
            {"id": "b", "value": "The user lives in Leeds", "category": "fact", "pinned": True},
            {"id": "n", "value": "The user lives in Denver", "category": "fact"}]
    assert [c["id"] for c in mc.candidates_for(new, pool)] == ["a"]


async def test_find_replaced_asks_and_reads_a_number():
    asked = []

    async def ask(prompt):
        asked.append(prompt)
        return "2"

    new = {"value": "The user lives in Denver"}
    picked = await mc.find_replaced(ask, new, [{"value": "The user likes jazz"}, {"value": "The user lives in Chicago"}])
    assert picked == {"value": "The user lives in Chicago"} and "Denver" in asked[0]

    async def none(prompt):
        return "0"

    assert await mc.find_replaced(none, new, [{"value": "x"}]) is None
    assert await mc.find_replaced(none, new, []) is None


# -- learning ------------------------------------------------------------------------------------------------
def test_temporary_facts_and_events_are_read():
    reply = ('[{"fact": "The user is in Paris", "category": "fact", "lasts": "this week"}, '
             '{"fact": "The user likes jazz", "category": "preference", "lasts": "none"}, '
             '{"event": "Started a new job at Acme", "when": "today"}]')
    assert parse_facts(reply) == [
        {"fact": "The user is in Paris", "category": "fact", "lasts": "this week"},
        {"fact": "The user likes jazz", "category": "preference"},
    ]
    assert parse_events(reply) == [{"event": "Started a new job at Acme", "when": "today"}]


class _Model:
    """Answers the learner's two questions: what facts, and which one a new fact replaces."""

    def __init__(self, facts: str, replaces: str = "0"):
        self.facts, self.replaces, self.asked = facts, replaces, []

    async def ask(self, prompt, system="", purpose="fast", max_tokens=None, temperature=None):
        self.asked.append(prompt)
        return self.replaces if prompt.startswith("A new fact about the user") else self.facts


async def test_a_move_replaces_where_they_lived_says_so_and_goes_on_the_timeline(memory, settings_store, timeline):
    chicago = await memory.remember("The user lives in Chicago", "fact")
    model = _Model('[{"fact": "The user lives in Denver", "category": "fact"}, '
                   '{"event": "Moved to Denver", "when": "yesterday"}]', replaces="1")
    told = []

    async def tell(note):
        told.append(note)

    kept = await FactLearner(memory, model, settings_store, timeline=timeline).learn(
        "I moved to Denver yesterday, my new place is great.", tell=tell)
    assert [k["value"] for k in kept] == ["The user lives in Denver"]
    assert not kept[0]["confirmed"]                              # picked up: an assumption
    assert (await memory.get(chicago["id"]))["status"] == "outdated"
    assert len(told) == 1 and "Denver" in told[0] and "Chicago" in told[0]
    events = await timeline.events(kinds=["life"])
    assert [e["title"] for e in events] == ["Moved to Denver"]
    assert events[0]["date"] == (datetime.now().astimezone().date() - timedelta(days=1)).isoformat()


async def test_a_temporary_fact_is_kept_with_its_end(memory, settings_store):
    model = _Model('[{"fact": "The user is staying in Paris", "category": "fact", "lasts": "this week"}]')
    kept = await FactLearner(memory, model, settings_store).learn("I'm staying in Paris this week for work.")
    assert kept and kept[0]["expires_at"]


async def test_what_the_owner_said_was_wrong_isnt_picked_up_again(memory, settings_store):
    wrong = await memory.remember("The user is vegetarian", "preference", source="learned")
    await memory.reject([wrong["id"]])
    model = _Model('[{"fact": "The user is vegetarian", "category": "preference"}]')
    assert await FactLearner(memory, model, settings_store).learn("I am vegetarian these days, I think.") == []


async def test_an_assumption_heard_again_grows_surer(memory, settings_store):
    jazz = await memory.remember("The user likes jazz music", "preference", source="learned")
    model = _Model('[{"fact": "The user likes jazz music", "category": "preference"}]')
    assert await FactLearner(memory, model, settings_store).learn("I really like jazz music, honestly.") == []
    assert (await memory.get(jazz["id"]))["confidence"] == ASSUMED_CONFIDENCE + 10


# -- the timeline ------------------------------------------------------------------------------------------
async def test_the_timeline_brings_its_sources_together(db, timeline):
    stamp = now_iso()
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    await db.execute("INSERT INTO life_goals (id, title, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                     ("lg1", "Run 5k", "done", stamp, stamp))
    await db.execute("INSERT INTO life_goals (id, title, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                     ("lg2", "Learn Spanish", "active", stamp, stamp))
    await db.execute("INSERT INTO projects (id, name, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                     ("p1", "Garden shed", "completed", stamp, stamp))
    await db.execute("INSERT INTO goals (id, objective, status, created_at, updated_at, finished_at)"
                     " VALUES (?,?,?,?,?,?)", ("g1", "Tidy the downloads folder", "completed", stamp, stamp, stamp))
    await db.execute("INSERT INTO calendar_events (id, title, start_at, created_at, updated_at) VALUES (?,?,?,?,?)",
                     ("c1", "Dentist", yesterday, stamp, stamp))
    await db.execute("INSERT INTO calendar_events (id, title, start_at, created_at, updated_at) VALUES (?,?,?,?,?)",
                     ("c2", "Not happened yet", tomorrow, stamp, stamp))
    await timeline.add("Got a dog called Biscuit", "yesterday")

    events = await timeline.events()
    titles = [e["title"] for e in events]
    assert "Reached your goal: Run 5k" in titles and "Finished the project Garden shed" in titles
    assert "Finished: Tidy the downloads folder" in titles and "Dentist" in titles
    assert "Got a dog called Biscuit" in titles
    assert "Learn Spanish" not in " ".join(titles) and "Not happened yet" not in titles
    assert [e["date"] for e in events] == sorted([e["date"] for e in events], reverse=True)
    assert [e["title"] for e in await timeline.events(about="dog")] == ["Got a dog called Biscuit"]
    assert await timeline.events(kinds=["calendar"]) and all(
        e["kind"] == "calendar" for e in await timeline.events(kinds=["calendar"]))
    said = Timeline.said(events, "Your timeline:")
    assert said.startswith("Your timeline:") and "🌟" in said and "📅" in said


async def test_the_same_event_twice_is_one_entry(timeline):
    first = await timeline.add("Started at Acme", "2026-03-04")
    again = await timeline.add("Started at Acme", "2026-03-04", detail="first day")
    assert first["id"] == again["id"] and again["detail"] == "first day"
    assert len(await timeline.events(kinds=["life"])) == 1
    assert await timeline.events("2026-04-01", "2026-04-30") == []
    assert await timeline.remove(first["id"]) and await timeline.events(kinds=["life"]) == []


async def test_an_event_needs_a_title(timeline):
    with pytest.raises(ValueError):
        await timeline.add("   ")


# -- tools ---------------------------------------------------------------------------------------------------
@pytest.fixture
def tools(registry, memory, timeline):
    memory_tools.register(registry)
    registry.context._services.update(memory=memory, timeline=timeline)
    return registry


async def test_put_back_with_no_words_takes_the_latest_replaced(tools, memory):
    chicago = await memory.remember("The user lives in Chicago", "fact")
    denver = await memory.remember("The user lives in Denver", "fact")
    await memory.replace(chicago["id"], denver["id"])
    result = await tools.dispatch("restore_memory", {})
    assert result.ok and "You live in Chicago" in result.message and "You live in Denver" in result.message
    assert [m["id"] for m in await memory.list()] == [chicago["id"]]
    assert not (await tools.dispatch("restore_memory", {"what": "spaceship"})).ok


async def test_answering_the_batch_by_tool(tools, memory):
    made = [await memory.remember(v, "preference", source="learned")
            for v in ("The user likes jazz", "The user is vegetarian", "The user runs daily")]
    assert not (await tools.dispatch("confirm_memories", {"all_right": True})).ok    # nothing asked yet
    await memory.mark_asked([m["id"] for m in made])
    result = await tools.dispatch("confirm_memories", {"wrong": [2]})
    assert result.ok and "Your" not in result.message and "you are vegetarian" in result.message.lower()
    states = [(await memory.get(m["id"])) for m in made]
    assert [s["status"] for s in states] == ["current", "rejected", "current"]
    assert states[0]["confirmed"] and states[2]["confirmed"]


async def test_history_and_timeline_tools(tools, memory, timeline):
    chicago = await memory.remember("The user lives in Chicago", "fact")
    denver = await memory.remember("The user lives in Denver", "fact")
    await memory.replace(chicago["id"], denver["id"])
    history = await tools.dispatch("memory_history", {})
    assert history.ok and "You live in Chicago — replaced" in history.message
    added = await tools.dispatch("add_to_timeline", {"title": "Graduated", "when": "2026-06-20"})
    assert added.ok and "2026-06-20" in added.message
    shown = await tools.dispatch("timeline", {"period": "June 2026"})
    assert shown.ok and "Graduated" in shown.message and shown.data["from"] == "2026-06-01"
    assert "Nothing on your timeline" in (await tools.dispatch("timeline", {"period": "2024"})).message


async def test_the_remember_tool_keeps_temporary_facts_and_replaces(registry, memory):
    from types import SimpleNamespace

    from backend.ai.tools import work_tools

    work_tools.register(registry)

    async def ask(prompt, system="", purpose="fast", max_tokens=None, temperature=None):
        return "1"

    registry.context._services.update(memory=memory, orchestrator=SimpleNamespace(ask=ask))
    chicago = await memory.remember("The user lives in Chicago", "fact")
    result = await registry.dispatch("remember", {"value": "The user lives in Denver", "category": "fact"})
    assert result.ok and "Updated what I remember" in result.message and result.data["replaced"] == chicago["id"]
    away = await registry.dispatch("remember", {"value": "The user is in Rome", "category": "fact",
                                                "lasts": "this week"})
    assert away.ok and away.message.startswith("Noted, until") and away.data["until"]


# -- said in chat --------------------------------------------------------------------------------------------
def _chat(tools, memory, db):
    from backend.ai.orchestrator import Orchestrator

    made = Orchestrator.__new__(Orchestrator)
    made.memory, made.registry, made.db = memory, tools, db
    return made


async def _said(db, conversation_id, role, text):
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)"
                     " ON CONFLICT(id) DO NOTHING", (conversation_id, "t", now_iso(), now_iso()))
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     (new_id("msg"), conversation_id, role, text, "[]", now_iso()))


async def test_the_batch_answered_in_chat_straight_after(tools, memory, db):
    made = [await memory.remember(v, "preference", source="learned")
            for v in ("The user likes jazz", "The user is vegetarian")]
    await memory.mark_asked([m["id"] for m in made])
    chat = _chat(tools, memory, db)
    await _said(db, "c1", "user", "those are right")
    reply = await chat._plain_memory("those are right", "c1")
    assert reply and "confirmed" in reply
    assert [(await memory.get(m["id"]))["confirmed"] for m in made] == [True, True]


async def test_an_answer_long_after_the_question_isnt_taken_for_one(tools, memory, db):
    made = await memory.remember("The user likes jazz", "preference", source="learned")
    await memory.mark_asked([made["id"]], when=_ago(minutes=30))
    chat = _chat(tools, memory, db)
    await _said(db, "c1", "user", "what's the weather like")
    await _said(db, "c1", "assistant", "Sunny and 20 degrees.")
    await _said(db, "c1", "user", "that's right")
    assert await chat._plain_memory("that's right", "c1") is None
    assert not (await memory.get(made["id"]))["confirmed"]
    # A numbered answer that says what it's about still counts.
    reply = await chat._plain_memory("about what you picked up: 1 is right", "c1")
    assert reply and (await memory.get(made["id"]))["confirmed"]


async def test_put_it_back_right_after_the_update_note(tools, memory, db):
    chicago = await memory.remember("The user lives in Chicago", "fact")
    denver = await memory.remember("The user lives in Denver", "fact")
    await memory.replace(chicago["id"], denver["id"])
    chat = _chat(tools, memory, db)
    await _said(db, "c2", "assistant", "Sure thing.")
    assert await chat._plain_memory("put it back", "c2") is None        # not about memory: left alone
    await _said(db, "c2", "assistant", mc.replaced_note(chicago, denver))
    reply = await chat._plain_memory("put it back", "c2")
    assert reply and "Put back: You live in Chicago" in reply
    assert (await memory.get(chicago["id"]))["status"] == "current"


# -- the evening wrap-up -----------------------------------------------------------------------------------
async def test_the_evening_asks_a_short_batch_and_keeps_the_highlights(db, settings_store, memory, timeline):
    from backend.services.brain import Brain
    from backend.services.notes import NotesService

    notes = NotesService(db)
    brain = Brain(db, notes, settings_store, None, None, None, services={"memory": memory, "timeline": timeline})
    for n in range(7):
        await memory.remember(f"The user likes thing number {n}", "preference", source="learned")
    await notes.journal_append("Finally fixed the bike")

    text = await brain.evening()
    assert "🤔 I picked up 5 things about you" in text and "Say “those are right”" in text
    assert len(await memory.awaiting_answer()) == 5
    again = await brain.evening()
    assert "🤔" not in again, "not another batch while the last one is open"

    day = datetime.now().astimezone().date().isoformat()
    journal = await timeline.events(day, day, kinds=["journal"])
    assert len(journal) == 1 and "Finally fixed the bike" in journal[0]["detail"]

    preview = await brain.evening(keep=False)
    assert "🤔" not in preview


@pytest.mark.parametrize("stamp", ["10:05 PM", "10 PM", "noon", "midnight", "22:05"])
async def test_what_was_journaled_reaches_the_timeline_at_any_time_of_day(db, settings_store, memory, timeline, stamp):
    """On the hour the time has no minutes ("10 PM"), and those lines were dropped (found 2026-12-26)."""
    from backend.services.brain import Brain
    from backend.services.notes import NotesService

    notes = NotesService(db)
    brain = Brain(db, notes, settings_store, None, None, None, services={"memory": memory, "timeline": timeline})
    now = datetime.now().astimezone()
    note = await notes.journal()
    await notes.append(note["id"], f"- {stamp} Finally fixed the bike\n- {stamp} 🌙 Your day, as it was said last time")

    await brain._highlights_to_timeline(now, [], [])
    day = now.date().isoformat()
    journal = await timeline.events(day, day, kinds=["journal"])
    assert [e["detail"] for e in journal] == ["📓 Finally fixed the bike"]


# -- the knowledge graph -------------------------------------------------------------------------------------
async def test_the_graph_says_which_memories_are_assumed(db, settings, memory):
    from backend.intelligence.graph import KnowledgeGraph, describe_about

    told = await memory.remember("The user is a nurse", "fact")
    picked = await memory.remember("The user likes jazz", "preference", source="learned")
    graph = KnowledgeGraph(db, settings, None)
    await graph.rebuild(use_model=False)
    me = await graph.owner()
    said = describe_about(await graph.about(me["name"]))
    assert "- remembered: The user is a nurse" in said
    assert "- assumed, not confirmed: The user likes jazz" in said

    await memory.confirm([picked["id"]])
    await graph.rebuild(use_model=False)
    said = describe_about(await graph.about(me["name"]))
    assert "- remembered: The user likes jazz" in said and "assumed" not in said
    assert told["id"]
