"""Ticking things off a workout list the way it's really said: "scratch pullups
off of my workout", "check chest press off my workout", "check this off my
workout" -- straight away, the right item, never deleted, never unticked."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.ai.tools import checklist_tools as ct
from backend.ai.tools.checklist_tools import WHICH_ONE, checklist_said, which_one_answer
from backend.services.checklists import Checklists

WORKOUT = ["Pull-down", "Shoulder Press", "Chest Press", "Leg Curl", "Pec Fly", "Pull Ups", "Bench press"]


@pytest.fixture
async def gym(registry, db):
    from backend.ai.orchestrator import Orchestrator

    lists = Checklists(db)
    ct.register(registry)
    registry.context._services["checklists"] = lists
    workout = await lists.create("Workout", WORKOUT)
    replies = {}

    async def last_reply(conversation_id):
        return replies.get(conversation_id, "")

    made = SimpleNamespace(registry=registry, _last_reply=last_reply)

    async def say(text, conversation_id=None):
        reply = await Orchestrator._plain_checklist(made, text, conversation_id)
        if conversation_id and reply:
            replies[conversation_id] = reply
        return reply

    made.say = say

    async def ticked():
        return [i["text"] for i in (await lists.get(workout["id"]))["items"] if i["done"]]

    made.ticked = ticked
    made.count = lambda: lists.get(workout["id"])
    return made


@pytest.mark.parametrize("said, item", [
    ("scratch pullups off of my workout", "Pull Ups"),
    ("check chest press off my workout", "Chest Press"),
    ("scratch pull down off my workout", "Pull-down"),
    ("check leg curl off of my workout", "Leg Curl"),
    ("can you check pec fly off my workout please", "Pec Fly"),
    ("scratch off bench press", "Bench press"),
    ("cross shoulder press off the workout", "Shoulder Press"),
    ("mark leg curl as done on my workout", "Leg Curl"),
])
async def test_each_way_of_saying_it_ticks_the_right_item(gym, said, item):
    reply = await gym.say(said)
    assert reply.startswith(f"Checked off {item}."), reply
    assert await gym.ticked() == [item]
    assert len((await gym.count())["items"]) == len(WORKOUT), "nothing was deleted"


async def test_unchecking_is_only_when_said(gym):
    await gym.say("scratch pullups off of my workout")
    assert (await gym.say("uncheck pull ups off my workout")).startswith("Unchecked Pull Ups.")
    assert await gym.ticked() == []


async def test_this_asks_which_one_and_the_answer_ticks_it(gym):
    reply = await gym.say("check this off my workout", "conv_1")
    assert reply.startswith(WHICH_ONE + "Workout**:") and "Pull Ups" in reply
    assert await gym.ticked() == [], "nothing is guessed"
    assert (await gym.say("pull ups", "conv_1")).startswith("Checked off Pull Ups.")
    assert await gym.ticked() == ["Pull Ups"]
    assert which_one_answer("never mind", reply) is None
    assert which_one_answer("pull ups", "Done.") is None, "only right after the question"


def test_not_everything_with_check_in_it_is_a_checklist():
    for said in ("check the oven on my way out", "check the weather", "check my email", "knock it off",
                 "check the oven off"):
        assert checklist_said(said) is None, said


async def test_the_model_path_never_reverses_a_tick(registry):
    import json

    from backend.ai import understand

    @registry.add("check_off", "Tick off an item.", {"type": "object", "properties": {
        "item": {"type": "string"}, "checklist": {"type": "string"}, "done": {"type": "boolean"}},
        "required": ["item"]})
    async def check_off(ctx, **args):
        return None

    async def ask(prompt, system):
        return json.dumps({"item": "leg curl", "checklist": "workout", "done": False})

    args = await understand.arguments(ask, registry, "check_off", "check leg curl off of my workout", "")
    assert "done" not in args, "done=false they never said is left out"
    args = await understand.arguments(ask, registry, "check_off", "uncheck leg curl", "")
    assert args["done"] is False
