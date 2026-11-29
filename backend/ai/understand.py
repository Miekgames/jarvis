"""Understanding a request however it's put.

JARVIS does a request straight away when it's said one of the ways it knows:
"check off eggs", "remind me at 7 to call Dad". Put any other way, like
"stop bugging me about water", "skip this song" or "hows my pc doing", it went
to the model with only the eight tools whose descriptions shared a word with
it. "Bugging", "song" and "doing" share none with the right tools, so the
model did nothing or the wrong thing. Of 43 casually worded requests, 29 were
understood.

So the model does two small jobs that it does reliably, one at a time:

1. Which command? It sees every command JARVIS has, numbered, each with one
   way to say it (the /help list), and answers with a number and the request
   reworded the way that command is said. The rewording goes through the same
   plain phrases as anything typed.
2. With what details? If the rewording still isn't a plain phrase, the model
   gets only that one command's parameters and fills them in, and the command
   runs. Handed the right tool among eight, the model still answered "what's
   the time in London" from memory, and got it wrong.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.understand")

# Ways to say things that the /help list doesn't show, for commands people
# word in many ways.
EXTRA: Tuple[Tuple[str, str], ...] = (
    ("skip this song", "media_control"),
    ("how's my PC doing?", "system_status"),
    ("tick off push ups on my workout list", "check_off"),
    ("what's left on my workout list?", "show_checklists"),
    ("stop the water loop", "stop_loop"),
    ("what's the weather today?", "weather"),
    ("remind me in 20 minutes to take the pizza out", "schedule_notification"),
    ("search Amazon for a wall clock in your browser", "browser_open"),
)

# Commands that stop, remove or undo something run only when the owner's own
# words say so. A rewording must never turn "I'm done with my workout list"
# into "delete my workout list".
UNDOING_TOOLS = frozenset({
    "delete_checklist", "remove_from_checklist", "delete_file", "trash", "delete_schedule", "remove_countdown",
    "cancel_reminder", "forget", "discord_unpair", "discord_switch", "discord_hang_up", "stop_all_tasks",
    "power_control", "sleep_mode", "stop_loop", "pause_loop", "stop_task", "stop_research_watch", "stop_away_work",
    "stop_building", "stop_agent", "close_app", "memory_cleanup", "rollback_code_change", "discard_edit",
    "discard_mail_reply", "life_goal_status", "reset_checklist", "undo_edit", "undo_setting",
})
_UNDOING_WORDS = re.compile(
    r"\b(?:delete|remove|get\s+rid|cancel|stop|quit|forget|clear|erase|drop|trash|unpair|shut|turn\s+(?:it\s+)?off|"
    r"switch\s+off|close|kill|end|hang\s+up|reset|uncheck|untick|undo|discard|pause|enough|no\s+more|don'?t)\b", re.I)

_UNDONE = re.compile(r"\bun(?:check|tick|mark|do)\w*|\bnot\s+(?:done|finished)|\bdidn'?t\b|\bhaven'?t\b|\bundone\b",
                     re.I)

SYSTEM = "You match what someone said to the JARVIS command they mean. Reply with JSON only."

PROMPT = """JARVIS's commands. Each has one way to say it, then its tool in brackets:
{commands}

Someone said: "{said}"

Which command do they mean? Reply with JSON:
{{"tool": "<the tool name from the brackets>", "say": "<their request, worded like that command's example but with their own details, never the example's>"}}
Reply {{"tool": ""}} if it's small talk, a reply to something JARVIS asked, or none of these commands fits."""

ARGS_SYSTEM = "You fill in the details of one JARVIS command from what someone said. Reply with JSON only."

ARGS_PROMPT = """The command: {tool}
Its parameters, as JSON schema: {parameters}

Someone said: "{said}"

Reply with the command's arguments as one JSON object, using only the parameters above. Take every name,
place, number and piece of text from what they said, never from anywhere else. Leave out anything they didn't
say, unless it's required."""


def commands(registry: Any) -> List[Tuple[str, str]]:
    """(a way to say it, its tool) for every command this copy of JARVIS has."""
    from ..services.help import SECTIONS

    found: List[Tuple[str, str]] = []
    seen = set()
    lines = [(line.say, line.tool) for section in SECTIONS for line in section.lines] + list(EXTRA)
    for say, tool in lines:
        if say.startswith("(") or "…" in say or (say, tool) in seen:
            continue
        if registry is not None and registry.get(tool) is None:
            continue
        seen.add((say, tool))
        found.append((say, tool))
    return found


def _reply_json(text: str) -> Optional[dict]:
    match = re.search(r"\{.*\}", text or "", re.S)
    if match is None:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def allowed(tool: str, said: str) -> bool:
    """A command that stops, removes or undoes something only on the owner's own say-so."""
    return tool not in UNDOING_TOOLS or bool(_UNDOING_WORDS.search(said or ""))


def _which(data: dict, menu: List[Tuple[str, str]], registry: Any) -> str:
    """The tool the reply names, or the one whose example it wrote instead.

    Not by number: asked for a number from the list, the model picked the
    line next to the right one ("am i on track with my goals" made a goal)."""
    named = str(data.get("tool") or "").strip().strip("[]")
    if not named:
        return ""
    if registry.get(named) is not None:
        return named
    # A small model sometimes writes the example ("skip this song") or a near
    # name ("search_web") where the tool goes.
    examples = {say.lower(): tool for say, tool in menu}
    close = difflib.get_close_matches(named.lower(), list(examples), n=1, cutoff=0.8)
    if close:
        return examples[close[0]]
    close = difflib.get_close_matches(named, sorted({tool for _, tool in menu}), n=1, cutoff=0.75)
    return close[0] if close else ""


async def understand(ask, registry: Any, said: str) -> Optional[Tuple[str, str]]:
    """(the request reworded as a JARVIS command, its tool), or None if it isn't one.

    `ask(prompt, system)` is one short, deterministic model call.
    """
    menu = commands(registry)
    if not menu or registry is None or is_talk(said):
        return None
    listing = "\n".join(f"- {say} [{tool}]" for say, tool in menu)
    data = _reply_json(await ask(PROMPT.format(commands=listing, said=said.replace('"', "'")), SYSTEM))
    if not data:
        return None
    tool = _which(data, menu, registry)
    if not tool:
        return None
    if not allowed(tool, said):
        logger.info("not taking %r as %s: nothing in it says to stop or remove anything", said[:80], tool)
        return None
    reworded = " ".join(str(data.get("say") or "").split())
    if borrowed(reworded, said, [say for say, t in menu if t == tool], [say for say, t in menu if t != tool]):
        # "whats the time in london" came back as "time in Tokyo": the
        # example's details, not theirs. Their own words are used instead.
        logger.info("rewording %r of %r took the example's details; using their words", reworded[:80], said[:80])
        reworded = said
    return reworded, tool


def _details(text: str, sentence: bool = True) -> set:
    """Names, places and numbers: what a rewording must not invent.

    In a sentence the first word's capital says nothing; in a value on its
    own ("Sams place") it does."""
    words = re.findall(r"[\w$£€%.:']+", text or "")
    found = set()
    for i, word in enumerate(words):
        clean = word.strip(".:'").lower()
        if not clean or clean == "i":
            continue
        if re.search(r"\d", word) or ((i > 0 or not sentence) and word[:1].isupper()):
            found.add(clean)
    return found


def _words(text: str) -> set:
    return {w.strip(".:'").lower() for w in re.findall(r"[\w$£€%.:']+", text or "")}


def borrowed(reworded: str, said: str, examples: List[str], others: List[str] = ()) -> bool:
    """Whether a rewording carries details that came from an example, not the owner.

    Two ways it happens: the chosen command's own example ("time in Tokyo"
    for "whats the time in london"), or words from some other example
    ("...the spare key is under the blue pot" for "where did i say the spare
    key was"). A false alarm only means their own words are used instead."""
    theirs, mine = _words(said), _words(reworded)
    from_example = set().union(*(_details(e) for e in examples)) if examples else set()
    if (from_example & mine) - theirs:
        return True
    phrasing = set().union(*(_words(e) for e in examples)) if examples else set()
    elsewhere = set().union(*(_words(e) for e in others)) if others else set()
    return any(len(w) > 2 and w in elsewhere for w in mine - theirs - phrasing)


# Greetings, thanks and one-word replies are talk, never a command: "hello
# jarvis" was taken as "good morning" and read out the morning brief.
_TALK_WORD = (r"(?:hi|hello|hey|yo|sup|hiya|howdy|thanks?|thank\s+you|thx|ty|ok(?:ay)?|cool|nice|great|"
              r"awesome|perfect|yes|yeah|yep|no|nope|nah|sure|alright|all\s+right|lol|haha|bye|goodbye|see\s+ya|"
              r"later|jarvis|buddy|man|mate|so\s+much|that'?s\s+all|for\s+that|you|again)")
_TALK = re.compile(rf"{_TALK_WORD}(?:[\s,!.?]+{_TALK_WORD})*[\s!.?]*", re.I)


def is_talk(said: str) -> bool:
    return bool(_TALK.fullmatch(" ".join((said or "").split())))


async def arguments(ask, registry: Any, tool: str, said: str, reworded: str) -> Optional[Dict[str, Any]]:
    """The arguments for one known command, or None if they can't be made out."""
    found = registry.get(tool) if registry is not None else None
    if found is None:
        return None
    schema = next((s for s in registry.schemas() if s.get("name") == tool), None)
    if schema is None:                       # switched off: the model path says so
        return None
    parameters = schema.get("input_schema") or {"type": "object", "properties": {}}
    properties = parameters.get("properties") or {}
    if not properties:
        return {}
    data = _reply_json(await ask(ARGS_PROMPT.format(
        tool=tool, description=getattr(found, "description", "")[:400], parameters=json.dumps(parameters),
        said=said.replace('"', "'"), reworded=(reworded or said).replace('"', "'")), ARGS_SYSTEM))
    if data is None:
        return None
    # Some models wrap the arguments: {"arguments": {...}}.
    if set(data) - set(properties) and isinstance(data.get("arguments"), dict):
        data = data["arguments"]
    required = set(parameters.get("required") or [])
    theirs = {w.strip(".:'").lower() for w in re.findall(r"[\w$£€%.:']+", said or "")}
    kept = {}
    for key, value in data.items():
        if key not in properties or value in (None, ""):
            continue
        # A name or number they never said ("Sam's place" for the weather)
        # is left out, so the command uses its own default.
        if isinstance(value, str) and key not in required and _details(value, sentence=False) - theirs:
            continue
        # "check leg curl off of my workout" came back as done=false: a
        # reversal they never said. Left out, it's the tool's own default.
        if value is False and key == "done" and not _UNDONE.search(said or ""):
            continue
        kept[key] = value
    missing = [k for k in required if k not in kept]
    if missing:
        logger.info("couldn't make out %s for %s from %r", ", ".join(missing), tool, said[:80])
        return None
    return kept
