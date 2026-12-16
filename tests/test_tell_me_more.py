""""Tell me more" (2.0.3): the short answer is spoken (or read at a glance); pressed, the same
conversation gets the long version, written for reading and never spoken."""
from __future__ import annotations

import pytest

from backend.ai import orchestrator as orch


def _made(db):
    from backend.ai.orchestrator import Orchestrator

    made = Orchestrator.__new__(Orchestrator)
    made.db, made.registry = db, None
    made.lessons = None
    made._turns_in_flight = 0
    made._recently_said = []
    made.turns = []

    async def turn(message, conversation_id=None, purpose="conversation", source="text", stream=True,
                   extra_context="", as_said="", answer=None):
        made.turns.append({"message": message, "source": source, "extra": extra_context, "as_said": as_said})
        yield {"type": "final", "text": f"answered {message}", "conversation_id": "c1"}

    async def getting_to_know(message, conversation_id):
        made.asked_about_you = True
        return None

    made._chat_turn = turn
    made._getting_to_know = getting_to_know
    made.asked_about_you = False
    return made


async def _events(made, text, source):
    return [e async for e in made.chat(text, conversation_id="c1", source=source)]


async def test_pressed_it_goes_straight_to_the_model_for_the_long_answer(db):
    made = _made(db)
    events = await _events(made, "Tell me more", "more")
    assert events[-1]["type"] == "final"
    turn = made.turns[0]
    assert turn["message"] == orch.MORE_MESSAGE and turn["source"] == "more"
    assert turn["as_said"] == "Tell me more", "what's kept and shown is what was pressed"
    assert orch.MORE_CONTEXT in turn["extra"]
    assert made.asked_about_you is False, "never taken as an answer to get-to-know-me"
    assert made._turns_in_flight == 0, "counted as the owner's turn, and finished"


async def test_a_skill_or_calls_context_is_kept_alongside(db):
    made = _made(db)
    [e async for e in made.chat("Tell me more", conversation_id="c1", source="more", extra_context="On a call.")]
    assert made.turns[0]["extra"].startswith("On a call.\n\n") and orch.MORE_CONTEXT in made.turns[0]["extra"]


async def test_anything_else_goes_the_usual_way(db):
    made = _made(db)
    await _events(made, "tell me more about the Romans", "text")
    assert made.turns[0]["message"] == "tell me more about the Romans" and made.turns[0]["extra"] == ""
    assert made.asked_about_you is True


def test_what_the_model_is_told():
    assert "not spoken" in orch.MORE_CONTEXT and "markdown is fine" in orch.MORE_CONTEXT
    assert "don't end by offering more" in orch.MORE_CONTEXT
    assert set(orch.SPOKEN_SOURCES) == {"voice", "wake_word"}
    assert "one or two short sentences" in orch.SPOKEN_SHORT and "Tell me more" in orch.SPOKEN_SHORT


def test_the_turn_skips_the_instant_routes_when_pressed():
    """Read from the code: a press must not be matched as a command, a wish or a lesson."""
    import inspect

    source = inspect.getsource(orch.Orchestrator._chat_turn)
    assert "deeper = source == MORE_SOURCE" in source
    # (2.1: "...and show me before sending" -- `held` -- skips them too.)
    for guard in ("None if deeper or held else await self._plain_chain", "not early and not deeper and wish_said",
                  "elif done is None and not early and not deeper and not held:", "if source in SPOKEN_SOURCES:"):
        assert guard in source, guard
    if "_selfedit_said" in source:                     # spoken self-edit (this copy has it)
        assert "if done is None and not later_steps and not deeper" in source


def test_the_route_takes_the_source():
    from backend.api.ai_routes import ChatRequest

    assert ChatRequest(message="Tell me more", source="more").source == "more"
