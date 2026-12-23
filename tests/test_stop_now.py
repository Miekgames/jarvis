"""v3 item 21, the owner's ask: "if its doing a task or thinking you can still stop it" (services/stopping.py,
Orchestrator.chat/stop_turns, POST /ai/stop, the Stop button and Esc on the screens, "stop" said)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.ai.orchestrator import Orchestrator
from backend.services import stopping

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _orchestrator(body):
    orch = Orchestrator.__new__(Orchestrator)
    orch._state, orch._state_detail = "thinking", ""
    orch.registry = None
    saved = []

    async def save(conversation_id, role, text, blocks):
        saved.append((conversation_id, role, text))
    orch._save_message = save
    orch._chat_body = lambda *a: body(orch)
    return orch, saved


async def _collect(orch, events, message="research black holes"):
    async for event in orch.chat(message):
        events.append(event)


def test_a_reply_in_the_middle_of_thinking_is_stopped():
    async def body(orch):
        yield {"type": "start", "conversation_id": "c1"}
        yield {"type": "delta", "text": "Let me think"}
        await asyncio.sleep(30)                                 # waiting on the model
        yield {"type": "final", "text": "never comes", "conversation_id": "c1"}

    async def go():
        orch, saved = _orchestrator(body)
        events = []
        reply = asyncio.ensure_future(_collect(orch, events))
        await asyncio.sleep(0.05)
        assert orch.turns_running() == 1
        assert orch.stop_turns() == 1
        await asyncio.wait_for(reply, 2)
        return orch, saved, events
    orch, saved, events = _run(go())
    assert [e["type"] for e in events] == ["start", "delta", "final"]
    # 3.0 (the owner's list 40): what it had shown stays, ending "— stopped."
    assert events[-1]["text"] == "Let me think — stopped." and events[-1]["stopped"] is True
    assert events[-1]["conversation_id"] == "c1"
    assert saved == [("c1", "assistant", "Let me think — stopped.")]     # the next thing said isn't taken as its answer
    assert orch.turns_running() == 0 and orch._state == "idle"


def test_a_stopped_tool_says_stopped_not_cancelled():
    async def body(orch):
        yield {"type": "start", "conversation_id": "c2"}
        yield {"type": "tool_start", "tool": "web_research"}
        try:
            await asyncio.sleep(30)                             # in the middle of a tool
        except asyncio.CancelledError:
            yield {"type": "error", "error": "Cancelled.", "conversation_id": "c2"}     # what _chat_turn does
            raise

    async def go():
        orch, _ = _orchestrator(body)
        events = []
        reply = asyncio.ensure_future(_collect(orch, events))
        await asyncio.sleep(0.05)
        orch.stop_turns()
        await asyncio.wait_for(reply, 2)
        return events
    events = _run(go())
    assert [e["type"] for e in events] == ["start", "tool_start", "final"] and events[-1]["text"] == "Stopped."


def test_a_reply_that_isnt_stopped_is_as_before():
    async def body(orch):
        yield {"type": "start", "conversation_id": "c3"}
        yield {"type": "final", "text": "Hello.", "conversation_id": "c3"}

    async def failing(orch):
        yield {"type": "start", "conversation_id": "c4"}
        raise ValueError("the model broke")

    events = []
    orch, saved = _orchestrator(body)
    _run(_collect(orch, events))
    assert [e["text"] for e in events if e["type"] == "final"] == ["Hello."] and saved == []
    with pytest.raises(ValueError):
        _run(_collect(_orchestrator(failing)[0], []))


def test_the_reply_asking_to_stop_isnt_stopped_itself():
    seen = {}

    async def body(orch):
        yield {"type": "start", "conversation_id": "c5"}
        seen["others"] = orch.turns_running(others_only=True)
        seen["stopped"] = orch.stop_turns()
        yield {"type": "final", "text": "Nothing was going on to stop.", "conversation_id": "c5"}

    events = []
    _run(_collect(_orchestrator(body)[0], events))
    assert seen == {"others": 0, "stopped": 0} and events[-1]["text"].startswith("Nothing")


def test_whoever_asked_going_away_ends_the_reply():
    ended = []

    async def body(orch):
        try:
            yield {"type": "start", "conversation_id": "c6"}
            await asyncio.sleep(30)
            yield {"type": "final", "text": "late", "conversation_id": "c6"}
        finally:
            ended.append(True)

    async def go():
        orch, _ = _orchestrator(body)
        stream = orch.chat("hi")
        assert (await stream.__anext__())["type"] == "start"
        await stream.aclose()
        await asyncio.sleep(0.05)
        return orch
    orch = _run(go())
    assert ended == [True] and orch.turns_running() == 0


@pytest.mark.parametrize("said", ["stop", "Stop.", "stop that", "Stop it!", "JARVIS, stop", "stop, jarvis",
                                  "never mind", "nevermind", "stop thinking", "cancel that", "forget it",
                                  "stop what you’re doing", "please stop", "ok jarvis stop now"])
def test_said_stop(said):
    assert stopping.said_stop(said)


@pytest.mark.parametrize("said", ["stop the music", "stop the timer", "don't stop", "stop playing music",
                                  "where's the bus stop", "stop the research about whales", "cancel my order",
                                  "stopwatch", "unstoppable"])
def test_not_a_stop(said):
    assert not stopping.said_stop(said)


class _Db:
    def __init__(self, rows):
        self.rows = rows

    async def fetch_all(self, sql, params=()):
        return [r for r in self.rows if r["status"] in params]

    async def fetch_one(self, sql, params=()):
        return {"n": len([r for r in self.rows if r["status"] in params])}


class _Tasks:
    def __init__(self, rows):
        self.db = _Db(rows)
        self.cancelled = []

    async def cancel(self, task_id):
        self.cancelled.append(task_id)


class _Automations:
    def __init__(self, live):
        self._live = live

    def live(self):
        return self._live

    def stop_all_runs(self):
        n = len(self._live)
        self._live = []
        return n


class _Agents:
    def __init__(self, running):
        self._tasks = dict.fromkeys(running)

    async def stop_all(self):
        n = len(self._tasks)
        self._tasks = {}
        return {"count": n}


class _Audit:
    def __init__(self):
        self.records = []

    async def record(self, action, detail=None, **kw):
        self.records.append((action, detail))


def _services(tasks=(), live=(), agents=()):
    return {"tasks": _Tasks(list(tasks)), "automations": _Automations(list(live)), "agent_orchestrator": _Agents(agents),
            "audit": _Audit()}


def test_stop_everything_ends_the_jobs_but_leaves_a_paused_one():
    services = _services(tasks=[{"id": "t1", "name": "Research whales", "status": "running", "cancellable": 1},
                                {"id": "t2", "name": "Queued", "status": "queued", "cancellable": 1},
                                {"id": "t3", "name": "Paused by the owner", "status": "paused", "cancellable": 1},
                                {"id": "t4", "name": "Backup", "status": "running", "cancellable": 0}],
                         live=[{"run_id": "r1"}], agents=["a1"])
    result = _run(stopping.stop_everything(services, None, how="button"))
    assert services["tasks"].cancelled == ["t1", "t2"]                 # the paused one stays paused
    assert result["tasks"] == 2 and result["routines"] == 1 and result["agents"] == 1
    assert result["said"].startswith("Stopped.") and "Backup" in result["said"]
    assert services["audit"].records[0][0] == "jarvis.stop" and services["audit"].records[0][1]["how"] == "button"


def test_nothing_going_on():
    services = _services()
    assert not _run(stopping.busy(services))
    assert _run(stopping.stop_everything(services))["said"] == stopping.NOTHING


def test_stop_said_only_counts_while_something_is_going_on():
    orch, _ = _orchestrator(None)
    orch.registry = type("R", (), {"context": _services()})()
    assert _run(orch._plain_stop("stop")) is None                       # still means what it meant before
    orch.registry = type("R", (), {"context": _services(live=[{"run_id": "r1"}])})()
    assert _run(orch._plain_stop("stop")) == "Stopped."
    assert _run(orch._plain_stop("stop the music")) is None


def test_the_route(monkeypatch):
    from backend.api import ai_routes
    from backend.container import container

    services = _services(live=[{"run_id": "r1"}])
    for name, service in services.items():
        monkeypatch.setitem(container.services, name, service)
    monkeypatch.setitem(container.services, "orchestrator", None)
    result = _run(ai_routes.stop_now(user={}))
    assert result["routines"] == 1 and result["said"] == "Stopped."


def test_the_screens_stop_button_and_esc():
    bar = (ROOT / "frontend" / "src" / "components" / "CommandBar.tsx").read_text(encoding="utf-8")
    assert 'aria-label="Stop what JARVIS is doing"' in bar and "stopNow()" in bar
    assert "fieldState === 'thinking' || fieldState === 'working'" in bar
    store = (ROOT / "frontend" / "src" / "state" / "store.ts").read_text(encoding="utf-8")
    assert "api.post<{ said: string }>('/ai/stop')" in store
    card = (ROOT / "frontend" / "src" / "components" / "WorkCard.tsx").read_text(encoding="utf-8")
    assert "/tasks/${big.id}/cancel" in card
