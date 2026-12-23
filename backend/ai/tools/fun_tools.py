"""Fun mode (3.0, the owner's list 50): "fun mode on/off", "flip a coin", "roll a d20", "play rock paper scissors",
"ask me a trivia question" -- and the answer said next ("rock", "B", "Canberra", "another one"). services/fun.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_MODE = re.compile(r"turn\s+(?P<a>on|off)\s+(?:the\s+)?fun\s+mode|fun\s+mode\s+(?P<b>on|off)|(?:turn\s+)?(?:the\s+)?fun\s+mode"
                   r"\s+(?P<c>on|off)|(?P<d>enable|disable|start|stop|end|exit|leave|quit)\s+(?:the\s+)?fun\s+mode"
                   r"|(?P<e>let'?s\s+have\s+some\s+fun)", re.I)
_COIN = re.compile(r"(?:flip|toss)\s+(?:a\s+|the\s+)?coin|coin\s+(?:flip|toss)|heads\s+or\s+tails", re.I)
_NUMBERS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_DICE = re.compile(r"roll\s+(?:(?P<spec>\d*d\d+(?:\s*\+\s*\d+)?)|(?:(?P<count>a|one|two|three|four|five|six|\d+)\s+|the\s+|some\s+)?"
                   r"(?:(?P<die>dice?|die)|d(?P<sides>\d+)s?))", re.I)
_RPS = re.compile(r"(?:let'?s\s+)?(?:play\s+)?rock[\s,-]+paper[\s,-]+scissors?(?:\s*[,:-]?\s*(?:i\s+(?:pick|choose|go\s+with|"
                  r"say)\s+)?(?P<move>rock|paper|scissors?))?", re.I)
# Not a bare "quiz me": that starts "get to know me" (services/about_you.py), which is asked first.
_TRIVIA = re.compile(r"ask\s+me\s+(?:a\s+)?trivia(?:\s+question)?|(?:let'?s\s+)?play\s+trivia|trivia(?:\s+time|\s+question)?"
                     r"|quiz\s+me\s+on\s+(?:something|anything|trivia|random\s+stuff)|give\s+me\s+a\s+(?:trivia\s+question|quiz)", re.I)


def _clean(message: str) -> str:
    said = " ".join((message or "").strip().replace("’", "'").split()).rstrip("?!.")
    return re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)


def fun_said(message: str, fun=None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The fun words, and -- with the game service -- the answer to the game that's waiting."""
    if fun is not None:
        follow = fun.follow_up(message)
        if follow is not None:
            if follow.get("again"):
                return ("rock_paper_scissors", {}) if follow["game"] == "rps" else ("trivia", {})
            if follow["game"] == "rps":
                return "rock_paper_scissors", {"move": follow["move"]}
            return "trivia", {"answer": follow["answer"]}
    said = _clean(message)
    found = _MODE.fullmatch(said)
    if found:
        word = (found.group("a") or found.group("b") or found.group("c") or found.group("d") or "on").lower()
        return "fun_mode", {"on": word in ("on", "enable", "start") or bool(found.group("e"))}
    if _COIN.fullmatch(said):
        return "flip_coin_roll_dice", {"kind": "coin", "plain": True}
    found = _DICE.fullmatch(said)
    if found:
        if found.group("spec"):
            dice = found.group("spec").replace(" ", "")
        else:
            count_word = (found.group("count") or "").lower()
            count = int(count_word) if count_word.isdigit() else _NUMBERS.get(count_word, 0)
            if not count:
                count = 2 if (found.group("die") or "").lower() == "dice" and not found.group("sides") else 1
            dice = f"{count}d{found.group('sides') or 6}"
        return "flip_coin_roll_dice", {"kind": "dice", "dice": dice, "plain": True}
    found = _RPS.fullmatch(said)
    if found:
        move = (found.group("move") or "").lower()
        return "rock_paper_scissors", ({"move": "scissors" if move.startswith("scissor") else move} if move else {})
    if _TRIVIA.fullmatch(said):
        return "trivia", {}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "fun_mode",
        "Fun mode on or off: on turns the humour up and the emojis on, off puts back exactly what they were. "
        "'fun mode on', 'let's have some fun', 'fun mode off'. It changes how JARVIS talks, never what it may do.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        category="fun mode playful jokes games personality",
    )
    async def fun_mode(ctx, on: bool = True):
        fun = ctx.get("fun")
        if fun is None:
            return fail("Fun mode isn't available.")
        return ok({"on": bool(on)}, await fun.mode(bool(on)))

    @registry.add(
        "rock_paper_scissors",
        "Play rock paper scissors with the owner: `move` is theirs (rock, paper or scissors); without one, JARVIS "
        "asks for it. JARVIS's own pick is random.",
        {"type": "object", "properties": {"move": {"type": "string", "enum": ["rock", "paper", "scissors"]}}},
        category="game play rock paper scissors fun",
    )
    async def rock_paper_scissors(ctx, move: str = ""):
        fun = ctx.get("fun")
        if fun is None:
            return fail("Games aren't available.")
        return ok({"score": fun.score["rps"]}, fun.rps(move) if move else fun.rps_start())

    @registry.add(
        "trivia",
        "A trivia question from JARVIS's own list (four choices), or the owner's `answer` to the one asked (a letter "
        "A-D, the answer itself, or 'give up'). 'ask me a trivia question', 'quiz me'.",
        {"type": "object", "properties": {"answer": {"type": "string"}}},
        category="game trivia quiz question fun",
    )
    async def trivia(ctx, answer: str = ""):
        fun = ctx.get("fun")
        if fun is None:
            return fail("Games aren't available.")
        return ok({"score": fun.score["trivia"]}, fun.trivia_answer(answer) if answer else fun.trivia_question())
