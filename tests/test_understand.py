"""Understanding a request however it's put: "skip this song", "stop bugging me
about water", "whats the time in london" -- not just the phrasings JARVIS knows."""
from __future__ import annotations

import json

from backend.ai import understand as u
from backend.ai.tools.registry import ok


def _tools(registry):
    ran = []

    def tool(name, properties=None, required=()):
        @registry.add(name, f"The {name} command.", {"type": "object", "properties": properties or {},
                                                     "required": list(required)})
        async def run(ctx, **args):
            ran.append((name, args))
            return ok(args, f"ran {name} with {json.dumps(args, sort_keys=True)}")

    tool("media_control", {"action": {"type": "string"}}, ["action"])
    tool("world_clock", {"place": {"type": "string"}}, ["place"])
    tool("weather", {"location": {"type": "string"}, "include_forecast": {"type": "boolean"}})
    tool("life_goals")
    tool("set_life_goal", {"goal": {"type": "string"}}, ["goal"])
    tool("delete_checklist", {"checklist": {"type": "string"}}, ["checklist"])
    tool("ask_brain", {"question": {"type": "string"}}, ["question"])
    tool("capture", {"text": {"type": "string"}}, ["text"])
    return ran


def _asking(reply):
    async def ask(prompt, system):
        return reply if isinstance(reply, str) else reply(prompt, system)
    return ask


async def test_the_command_is_found_by_name_or_by_the_example_written_instead(registry):
    _tools(registry)
    found = await u.understand(_asking('{"tool": "media_control", "say": "skip this song"}'), registry, "next track pls")
    assert found == ("skip this song", "media_control")
    # A small model put the example where the tool goes, or a near name.
    found = await u.understand(_asking('{"tool": "skip this song", "say": "skip this song"}'), registry, "next track")
    assert found[1] == "media_control"
    found = await u.understand(_asking('{"tool": "world-clock", "say": "time in london"}'), registry, "whats the time in london")
    assert found[1] == "world_clock"
    assert await u.understand(_asking('{"tool": ""}'), registry, "why is the sky blue") is None
    assert await u.understand(_asking('{"tool": "made_up_thing"}'), registry, "do the thing") is None


async def test_talk_is_never_a_command(registry):
    _tools(registry)

    def never(prompt, system):
        raise AssertionError("greetings shouldn't reach the model as a command")
    for said in ("hello jarvis", "cool thanks jarvis", "hey", "thanks thats all", "ok thank you so much"):
        assert await u.understand(_asking(never), registry, said) is None
    assert not u.is_talk("screenshot") and not u.is_talk("thank you for the help")


async def test_removing_or_stopping_needs_the_owners_own_word(registry):
    _tools(registry)
    reply = '{"tool": "delete_checklist", "say": "delete my workout list"}'
    assert await u.understand(_asking(reply), registry, "im done with my workout list") is None
    assert (await u.understand(_asking(reply), registry, "get rid of my workout list"))[1] == "delete_checklist"


async def test_a_rewording_keeps_the_owners_details_not_the_examples(registry):
    _tools(registry)
    # "time in Tokyo" is the clock's example; they asked about London.
    reply = '{"tool": "world_clock", "say": "time in Tokyo"}'
    assert await u.understand(_asking(reply), registry, "whats the time in london") == ("whats the time in london", "world_clock")
    # Words lifted from another command's example.
    reply = '{"tool": "ask_brain", "say": "what did I say about the spare key is under the blue pot"}'
    said = "where did i say the spare key was"
    assert (await u.understand(_asking(reply), registry, said))[0] == said
    assert u.borrowed("time in London", "whats the time in london", ["time in Tokyo"]) is False


async def test_the_details_come_from_what_was_said(registry):
    _tools(registry)
    args = await u.arguments(_asking('{"location": "Sams place", "include_forecast": true}'),
                             registry, "weather", "do i need a jacket today", "")
    assert args == {"include_forecast": True}, "an invented location is left out"
    args = await u.arguments(_asking('{"arguments": {"place": "london"}}'), registry, "world_clock", "time in london", "")
    assert args == {"place": "london"}
    assert await u.arguments(_asking("{}"), registry, "world_clock", "what time is it there", "") is None, (
        "a required detail nobody said: the model takes it from there")
    assert await u.arguments(_asking("not json"), registry, "life_goals", "am i on track", "") == {}


async def test_the_orchestrator_runs_the_command_that_was_meant(registry, db):
    from backend.ai.orchestrator import Orchestrator

    ran = _tools(registry)
    orchestrator = Orchestrator.__new__(Orchestrator)
    orchestrator.registry = registry
    orchestrator.db = db
    orchestrator._plain_photos = {}
    orchestrator._provider_order = lambda: ["ollama"]
    orchestrator.providers = {}

    async def ask(prompt, system="", purpose="fast", max_tokens=None, use_tools=False, temperature=None, until=None):
        if system == u.SYSTEM:
            return '{"tool": "media_control", "say": "skip this song"}'
        return '{"action": "next"}'

    orchestrator.ask = ask
    found = await orchestrator._understood("next track please", None, "text")
    assert found == ("skip this song", "media_control")
    reply = await orchestrator._run_meant("media_control", "next track please", found[0], None)
    assert ran == [("media_control", {"action": "next"})] and reply.startswith("ran media_control")
    # Not when JARVIS has just asked something, and not for automations.
    assert await orchestrator._understood("next track please", None, "automation") is None


async def test_questions_and_writing_never_start_or_send_things(registry):
    """Found comparing models: ordinary requests were taken as commands."""
    _tools(registry)
    for tool in ("start_project", "make_checklist", "mail_replies_waiting", "weather", "define_word", "start_loop"):
        @registry.add(tool, f"The {tool} command.", {"type": "object", "properties": {}})
        async def run(ctx, **args):
            return ok(args, "ran")

    cases = {
        "give me a quick 20 minute upper body workout with dumbbells": "start_project",
        "write a short happy birthday text for my mom": "make_checklist",
        "help me write a happy birthday text": "mail_replies_waiting",
        "why does my phone battery drain faster in the cold?": "weather",
        "explain how compound interest works": "define_word",
        "tell me how to stretch": "start_loop",
    }
    for said, tool in cases.items():
        reply = '{"tool": "%s", "say": "%s"}' % (tool, said)
        assert await u.understand(_asking(reply), registry, said) is None, said
    # ...while asking for the thing itself still works.
    assert (await u.understand(_asking('{"tool": "start_project", "say": "build me a habit tracker app"}'),
                               registry, "build me a habit tracker app"))[1] == "start_project"
    assert (await u.understand(_asking('{"tool": "weather", "say": "weather today"}'),
                               registry, "is it cold outside today"))[1] == "weather"
