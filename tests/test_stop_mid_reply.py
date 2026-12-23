"""Stop mid-reply (3.0, the owner's list 40; on top of item 21's Stop): a reply stopped part way keeps what it had
shown, and "stop talking" / "be quiet" always stop the voice without saying anything more."""
from __future__ import annotations

import asyncio

import pytest

from backend.ai.orchestrator import Orchestrator
from backend.core.events import bus
from backend.services import stopping


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _orchestrator(body=None):
    orch = Orchestrator.__new__(Orchestrator)
    orch._state, orch._state_detail = "thinking", ""
    orch.registry = None
    saved = []

    async def save(conversation_id, role, text, blocks):
        saved.append((conversation_id, role, text))
    orch._save_message = save
    if body is not None:
        orch._chat_body = lambda *a: body(orch)
    return orch, saved


def test_a_reply_stopped_part_way_keeps_what_it_showed():
    async def body(orch):
        yield {"type": "start", "conversation_id": "c1"}
        yield {"type": "delta", "text": "The tallest mountain is Everest, "}
        yield {"type": "delta", "text": "at 8,849 metres,"}
        await asyncio.sleep(30)
        yield {"type": "final", "text": "never comes", "conversation_id": "c1"}

    async def go():
        orch, saved = _orchestrator(body)
        events = []

        async def collect():
            async for event in orch.chat("tell me about mountains"):
                events.append(event)
        reply = asyncio.ensure_future(collect())
        await asyncio.sleep(0.05)
        orch.stop_turns()
        await asyncio.wait_for(reply, 2)
        return saved, events
    saved, events = _run(go())
    kept = "The tallest mountain is Everest, at 8,849 metres — stopped."
    assert events[-1]["text"] == kept and events[-1]["stopped"] and events[-1]["quiet"]
    assert saved == [("c1", "assistant", kept)]


def test_kept_so_far():
    assert stopping.kept_so_far("") == "Stopped." and stopping.kept_so_far("  \n") == "Stopped."
    assert stopping.kept_so_far("Here's the plan:\n") == "Here's the plan — stopped."


@pytest.mark.parametrize("said", ["stop talking", "Stop speaking.", "be quiet", "Jarvis, shut up", "ok that's enough",
                                  "quiet please", "shh", "you can stop talking now", "okay, be quiet, thanks",
                                  "hush", "That’s enough."])
def test_said_quiet(said):
    assert stopping.said_quiet(said)


@pytest.mark.parametrize("said", ["stop the music", "turn on quiet hours", "is it quiet outside", "quiet mode",
                                  "that's enough for today, add it to my list", "stop", "never mind",
                                  "be quiet about the surprise"])
def test_not_quiet(said):
    assert not stopping.said_quiet(said)


def test_be_quiet_stops_the_voice_and_isnt_said(monkeypatch):
    published = []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, **kw: published.append((name, data)))
    orch, _ = _orchestrator()
    assert _run(orch._plain_stop("be quiet", "c9")) == "Okay."
    assert published == [("jarvis.speaking.stop", {"why": "quiet"})]
    assert "c9" in orch._plain_quiet, "its reply goes out marked quiet"
    assert _run(orch._plain_stop("stop the music", "c9")) is None


def test_the_pc_voice_and_the_screens_leave_quiet_replies_unsaid():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    container = (root / "backend/container.py").read_text(encoding="utf-8")
    assert 'reply = "" if event.get("quiet") else event.get("text", "")' in container
    store = (root / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "...(event.quiet ? { quiet: true } : {})," in store
    bar = (root / "frontend/src/components/CommandBar.tsx").read_text(encoding="utf-8")
    assert "if (!lastInputWasSpokenRef.current || last.quiet) return;" in bar
