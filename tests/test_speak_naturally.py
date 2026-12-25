"""3.0 (the owner, 2026-12-24: "lets also make it so i can speak more naturally").

From the owner's own words that day: "use the hand tracking as my cursor" went to the model, which came back empty;
"activate the virtual desk and use my hand as the mouse" did only the desk; and "I didn't use my hand as the mouse.
The local model returned nothing usable. Try asking it. Don't go as miss it." was taken for "undo the last setting"
and turned the desk off. Speech with its ums, lead-ins and thanks is tried once more without them."""
from __future__ import annotations

import inspect
import re

import pytest

from backend.ai import orchestrator as orchestrator_module
from backend.ai.natural import tidy
from backend.ai.orchestrator import Orchestrator
from backend.ai.steps import split_steps
from backend.ai.tools.desk_tools import desk_said
from backend.ai.understand import allowed


@pytest.mark.parametrize("said, bare", [
    ("Um, can you go ahead and turn off the lamp for me, thanks", "turn off the lamp"),
    ("turn on, turn on the lamp", "turn on the lamp"),
    ("uh jarvis could you please activate camera mode real quick", "activate camera mode"),
    ("okay so, um, what is the weather", "what is the weather"),
    ("I want you to remember that my locker is 42", "remember that my locker is 42"),
    ("if you could add a weather widget that would be great", "add a weather widget"),
    ("hey Jarvis, I need you to set a timer for 5 minutes please", "set a timer for 5 minutes"),
    ("do me a favor and close spotify", "close spotify"),
    ("turn off the, uh, lamp", "turn off the lamp"),
    ("play my, like, workout playlist", "play my workout playlist"),
    ("alright alright turn on the lights now", "turn on the lights"),
    ("hmm, what time is it", "what time is it"),
    ("give me my morning brief.", "give me my morning brief"),
])
def test_the_wrapping_comes_off(said, bare):
    assert tidy(said) == bare


@pytest.mark.parametrize("said", [
    "don't turn off the lamp", "do not delete my list", "remind me at 7 to call mom", "turn the heater off at 11",
    "turn on the lamp in 30 minutes",
])
def test_nothing_that_changes_what_is_asked_comes_off(said):
    assert tidy(said) == said


def test_nothing_left_is_nothing():
    assert tidy("um") == "" and tidy("okay") == "" and tidy("") == ""


@pytest.mark.parametrize("said, on", [
    ("use the hand tracking as my cursor.", True),            # the owner's own words
    ("use my hand as the mouse.", True),
    ("make my hand the cursor", True),
    ("turn my hand into a mouse", True),
    ("let me move the cursor with my hand", True),
    ("control the mouse with my hands", True),
    ("turn on the hand cursor", True),
    ("stop using the hand tracking as my cursor", False),
    ("hand cursor off", False),
])
def test_the_hand_as_the_mouse_said_any_way(said, on):
    assert desk_said(said) == ("desk_mode", {"on": on, "everywhere": on})


def test_the_desk_itself_is_still_the_desk():
    assert desk_said("activate the virtual desk") == ("desk_mode", {"on": True})
    assert desk_said("turn on hand tracking") == ("desk_mode", {"on": True})
    assert desk_said("use my hand to wave") is None


def test_two_commands_in_one_breath_are_two_steps():
    assert split_steps("activate the virtual desk and use my hand as the mouse.") == [
        "activate the virtual desk", "use my hand as the mouse"]
    assert split_steps("turn on dark mode and enable notifications") == ["turn on dark mode", "enable notifications"]
    # ...but not how a thing is to be done.
    assert split_steps("summarize this page and use bullet points") == ["summarize this page and use bullet points"]
    assert split_steps("remind me to enable the alarm and call mom") == ["remind me to enable the alarm and call mom"]


def test_the_steps_are_found_in_what_was_said_without_the_wrapping():
    """ "Um, can you go ahead and tell me what time it is, thanks" was cut at "and" into "um, can you go ahead" and
    the rest, and the model got it (found on the test copy)."""
    said = "um, can you go ahead and tell me what time it is, thanks"
    assert split_steps(tidy(said)) == ["tell me what time it is"]
    assert split_steps(tidy("um, open spotify and play my liked songs, thanks")) == ["open spotify", "play my liked songs"]
    assert "split_steps(tidy(plain) or plain)" in inspect.getsource(orchestrator_module)


def test_a_passing_dont_is_not_asking_to_undo():
    said = "I didn't use my hand as the mouse. The local model returned nothing usable. Try asking it. Don't go as miss it."
    assert not allowed("undo_setting", said) and not allowed("undo_that", said)
    for asked in ("undo the last setting", "put the volume back", "change it back", "set it back to how it was"):
        assert allowed("undo_setting", asked), asked
    assert allowed("undo_that", "undo that") and allowed("undo_that", "take that back")


async def test_what_was_said_is_tried_again_without_the_wrapping(monkeypatch):
    """The plain phrases are tried on what was said, then once more on it without the wrapping."""
    source = inspect.getsource(Orchestrator._plain_chain)
    tried = []

    async def nothing(self, plain, *args, **kwargs):
        tried.append(plain)
        return None

    async def lamp(self, plain, *args, **kwargs):
        tried.append(plain)
        return "Lamp off." if plain == "turn off the lamp" else None

    # Every plain step stands in, whether or not the chain names it today.
    for name in [n for n in dir(Orchestrator) if n.startswith("_plain_") and n != "_plain_chain"]:
        if inspect.iscoroutinefunction(getattr(Orchestrator, name)):
            monkeypatch.setattr(Orchestrator, name, lamp if name == "_plain_setting" else nothing)
        else:
            monkeypatch.setattr(Orchestrator, name, lambda self, *a, **k: None)
    for name in set(re.findall(r"(?<!await )self\.(_\w+)\(", source)) - {"_plain_chain"}:
        if not inspect.iscoroutinefunction(getattr(Orchestrator, name, None)):
            monkeypatch.setattr(Orchestrator, name, lambda self, *a, **k: None)
    monkeypatch.setattr(orchestrator_module.specialists, "plain_sum", lambda plain: None)
    orch = Orchestrator.__new__(Orchestrator)
    said = "Um, can you go ahead and turn off the lamp for me, thanks"
    assert await orch._plain_chain(said, "conv_1") == "Lamp off."
    assert said in tried and "turn off the lamp" in tried
    tried.clear()
    assert await orch._plain_chain("what's a good name for a dog", "conv_1") is None
    assert set(tried) == {"what's a good name for a dog"}, "nothing to take off: tried once"
