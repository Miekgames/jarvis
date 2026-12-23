"""Fun mode (3.0, the owner's list 50): the words, the games with a fixed pick (so the result can be checked), the
follow-up answers and their time limit, and fun mode's settings coming back exactly."""
from __future__ import annotations

from backend.ai.tools.fun_tools import fun_said
from backend.services.fun import TRIVIA, Fun


def test_said_instantly():
    assert fun_said("fun mode on") == ("fun_mode", {"on": True})
    assert fun_said("turn off fun mode") == ("fun_mode", {"on": False})
    assert fun_said("let's have some fun") == ("fun_mode", {"on": True})
    assert fun_said("flip a coin") == ("flip_coin_roll_dice", {"kind": "coin", "plain": True})
    assert fun_said("heads or tails?") == ("flip_coin_roll_dice", {"kind": "coin", "plain": True})
    assert fun_said("roll a die") == ("flip_coin_roll_dice", {"kind": "dice", "dice": "1d6", "plain": True})
    assert fun_said("roll a d20") == ("flip_coin_roll_dice", {"kind": "dice", "dice": "1d20", "plain": True})
    assert fun_said("roll 2d6") == ("flip_coin_roll_dice", {"kind": "dice", "dice": "2d6", "plain": True})
    assert fun_said("roll three dice") == ("flip_coin_roll_dice", {"kind": "dice", "dice": "3d6", "plain": True})
    assert fun_said("roll the dice") == ("flip_coin_roll_dice", {"kind": "dice", "dice": "2d6", "plain": True})
    assert fun_said("play rock paper scissors") == ("rock_paper_scissors", {})
    assert fun_said("rock paper scissors, I pick scissor") == ("rock_paper_scissors", {"move": "scissors"})
    assert fun_said("ask me a trivia question") == ("trivia", {}) and fun_said("quiz me on something") == ("trivia", {})
    assert fun_said("quiz me") is None, "that one starts “get to know me”"
    assert fun_said("rock") is None, "nothing's waiting: it isn't a move"
    assert fun_said("play some rock music") is None and fun_said("what's fun to do in Chicago") is None


def test_rock_paper_scissors_and_its_minute():
    clock = [0.0]
    fun = Fun({}, pick=lambda options: "rock" if "rock" in options else options[0], clock=lambda: clock[0])
    assert fun.rps_start() == "Rock, paper or scissors? Say yours."
    assert fun_said("paper!", fun) == ("rock_paper_scissors", {"move": "paper"})
    assert fun.rps("paper") == "I picked rock. You win: paper covers rock. Score: you 1, me 0. Again?"
    assert fun_said("again", fun) == ("rock_paper_scissors", {})
    assert fun.rps("scissors") == "I picked rock. I win: rock blunts scissors. Score: you 1, me 1. Again?"
    assert fun.rps("rock").startswith("I picked rock too: a tie. Score: you 1, me 1, 1 tied.")
    fun.rps_start()
    clock[0] += 61
    assert fun_said("rock", fun) is None, "a minute later, “rock” is just a word again"


def test_trivia_with_a_fixed_pick():
    clock = [0.0]
    fun = Fun({}, pick=lambda options: options[0], clock=lambda: clock[0])
    question = fun.trivia_question()
    first = TRIVIA[0]
    assert question.splitlines()[0] == first[0] and question.splitlines()[1] == f"A) {first[1]}"
    assert fun_said("B", fun) == ("trivia", {"answer": "B"})
    assert fun.trivia_answer("B") == "Not quite: it's A) Jupiter. That's 0 of 1. Another one?"
    assert fun_said("another one", fun) == ("trivia", {})
    second = fun.trivia_question()
    assert second.splitlines()[0] == TRIVIA[1][0], "not the same question twice in a row"
    assert fun.trivia_answer("it's 7") == "Right! It's A) 7. ✅ That's 1 of 2. Another one?"
    fun.trivia_question()
    assert fun.trivia_answer("I give up") == "It's A) Au. Another one?"
    assert fun.trivia_answer("A") == "There's no trivia question waiting. Say “ask me a trivia question”."
    fun.trivia_question()
    assert fun_said("the weather tomorrow", fun) is None, "not an answer: means what it normally would"
    clock[0] += 121
    assert fun_said("C", fun) is None


def test_every_question_has_four_different_choices():
    for question, *choices in TRIVIA:
        assert len(choices) == 4 and len({c.lower() for c in choices}) == 4, question


async def test_fun_mode_puts_back_what_was(settings_store):
    await settings_store.set("personality", {"humour": 0.3, "emojis": False, "tone": "warm"}, actor="owner")
    fun = Fun({"settings_store": settings_store})
    assert (await fun.mode(True)).startswith("Fun mode on! 🎉")
    assert (await settings_store.get("personality")) == {"humour": 0.9, "emojis": True, "tone": "warm"}
    assert (await fun.mode(True)).startswith("Fun mode is already on.")
    assert await fun.mode(False) == "Fun mode off: back to my usual amount of humour."
    assert (await settings_store.get("personality")) == {"humour": 0.3, "emojis": False, "tone": "warm"}
    assert await fun.mode(False) == "Fun mode isn't on."


async def test_the_coin_said_at_once_is_plain(settings_store):
    from backend.ai.tools import everyday_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(settings_store=settings_store))
    everyday_tools.register(registry)
    plain = await registry.get("flip_coin_roll_dice").handler(registry.context, kind="coin", plain=True)
    assert plain.message in ("The coin landed on heads.", "The coin landed on tails.")
    rolled = await registry.get("flip_coin_roll_dice").handler(registry.context, kind="dice", dice="1d20", plain=True)
    assert rolled.ok and rolled.message.startswith("Rolled ") and not rolled.message.endswith("result.")
    for_model = await registry.get("flip_coin_roll_dice").handler(registry.context, kind="coin")
    assert for_model.message.endswith("Report exactly this result.")
