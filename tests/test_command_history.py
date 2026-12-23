"""Command history (3.0, the owner's list 38). A temp database; nothing real is read."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.ai.tools.command_history_tools import history_said
from backend.services import command_history as history


async def _ask(db, text, source="text", minutes_ago=0.0):
    when = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    await db.execute("INSERT INTO commands (ts, text, source, conversation_id) VALUES (?,?,?,?)",
                     (when.isoformat(), text, source, "cnv_1"))


async def test_only_what_the_owner_asked(db):
    await _ask(db, "set a timer for 10 minutes", minutes_ago=50)
    await _ask(db, "[Claude] what's on the calendar", source="connector", minutes_ago=40)
    await _ask(db, "turn on the porch light", source="automation", minutes_ago=30)
    await _ask(db, "what's the weather", source="voice", minutes_ago=20)
    await _ask(db, "do that again", minutes_ago=10)
    rows = await history.recent(db)
    assert [r["text"] for r in rows] == ["what's the weather", "set a timer for 10 minutes"]
    found = await history.recent(db, search="timer")
    assert [r["text"] for r in found] == ["set a timer for 10 minutes"]


async def test_do_that_again_is_the_last_thing_asked_lately(db):
    await _ask(db, "pause the music", minutes_ago=5)
    await _ask(db, "same again", minutes_ago=1)
    assert history.again_said("Do that again.") and history.again_said("run my last command")
    assert not history.again_said("do you like that song again") and not history.again_said("say that again")
    last = await history.last_command(db)
    assert last["text"] == "pause the music"
    later = datetime.now().astimezone() + timedelta(hours=1)
    assert await history.last_command(db, now=later) is None, "not something from an hour ago"


async def test_yesterday(db):
    await _ask(db, "plan my week", minutes_ago=60 * 24 + 5)
    await _ask(db, "what's for dinner", minutes_ago=1)
    yesterday = history.day_from("yesterday")
    assert [r["text"] for r in await history.recent(db, day=yesterday)] == ["plan my week"]
    assert history.time_words(datetime.now(timezone.utc).isoformat())[0].isdigit()


def test_said_instantly():
    assert history_said("show my command history") == ("command_history", {"when": ""})
    assert history_said("what did I ask you yesterday?") == ("command_history", {"when": "yesterday"})
    assert history_said("search my history for flights") == ("command_history", {"search": "flights"})
    assert history_said("what did we talk about yesterday") is None


async def test_the_tool(db):
    from backend.ai.tools import command_history_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    await _ask(db, "remind me to call the dentist", minutes_ago=3)
    registry = ToolRegistry(ToolContext(db=db))
    command_history_tools.register(registry)
    shown = await registry.get("command_history").handler(registry.context)
    assert shown.ok and "“remind me to call the dentist”" in shown.message
    none = await registry.get("command_history").handler(registry.context, search="flights")
    assert none.ok and none.message == "Nothing you asked about “flights” is in the history."


async def test_do_that_again_asks_the_last_thing_again(db):
    from backend.ai.orchestrator import Orchestrator

    await _ask(db, "what's the weather in Paris", minutes_ago=2)
    orch = Orchestrator.__new__(Orchestrator)
    orch._state, orch._state_detail = "thinking", ""
    orch.registry = None
    orch.db = db
    asked = []

    async def body(message, *rest):
        asked.append(message)
        yield {"type": "final", "text": "ok", "conversation_id": "c1"}
    orch._chat_body = body
    async for _ in orch.chat("Do that again."):
        pass
    async for _ in orch.chat("do that again", source="connector"):
        pass
    assert asked == ["what's the weather in Paris", "do that again"], "an AI app's words are never the owner's"


async def test_the_card_lists_only_what_the_owner_asked(db, monkeypatch):
    from backend.api import ai_routes

    await _ask(db, "plan my week", minutes_ago=3)
    await _ask(db, "[Claude] read my notes", source="connector", minutes_ago=2)
    monkeypatch.setattr(ai_routes.container, "get", lambda name, *a: db if name == "db" else None)
    mine = await ai_routes.commands(limit=100, favourites_only=False, search=None, mine=True, user={})
    every = await ai_routes.commands(limit=100, favourites_only=False, search=None, mine=False, user={})
    assert [c["text"] for c in mine["commands"]] == ["plan my week"]
    assert len(every["commands"]) == 2


def test_asking_about_it_brings_the_tool_along():
    # The browser section has its own _HISTORY in registry.py: this one has to stay separate from it.
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext())
    assert "command_history" in registry._called_for_by("what did I ask you last night")
    assert "command_history" in registry._called_for_by("show me my command history")
    assert "browser_history" in registry._called_for_by("check my browser history")
    assert "command_history" not in registry._called_for_by("check my browser history")
