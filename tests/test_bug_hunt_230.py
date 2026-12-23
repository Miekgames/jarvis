"""The bug hunt of 18 December 2026: both copies were run as throwaways and asked everyday things.

Each test here is something that really went wrong then, with the words that did it.
"""
from __future__ import annotations

import asyncio
import re
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend.ai.plainly import for_owner, listed, only_a_count
from backend.ai.understand import arguments, asked_for, borrowed

ROOT = Path(__file__).resolve().parents[1]


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Store:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get_cached(self, key, default=None):
        return self.data.get(key, default)

    async def get(self, key, default=None):
        return self.data.get(key, default)

    async def set(self, key, value, actor="user"):
        self.data[key] = value


# -- "10 miles = 16.0934 km Say exactly this result." ------------------------------------------------------------
@pytest.mark.parametrize("note, said", [
    ("10 miles = 16.0934 km Say exactly this result.", "10 miles = 16.0934 km"),
    ("The coin landed on tails. Report exactly this result.", "The coin landed on tails."),
    ("“Easter” has already happened: 5 April. No countdown was added. Tell the owner that plainly.",
     "“Easter” has already happened: 5 April. No countdown was added."),
    ("No countdown was added. Say so, and ask the owner for the date if they know it. Do not suggest a date yourself.",
     "No countdown was added. Tell me the date if you know it."),
    ("Others say 5 May. Tell the owner exactly this and ask which date to use.",
     "Others say 5 May. Tell me which date to use."),
    ("Ask the owner which city or country they mean.", "Tell me which city or country you mean."),
    ("Only the owner knows when “Sam's birthday” is. Ask them for the date (and the time, if it matters).",
     "Only you know when “Sam's birthday” is. I need the date (and the time, if it matters)."),
])
def test_a_note_for_the_model_is_never_read_out(note, said):
    assert for_owner(note) == said


@pytest.mark.parametrize("message", [
    "Reminder set: “water the plants” — tomorrow at 9 AM.", "**Grocery list** (0 of 3 done)\n- ☐ eggs\n- ☐ milk",
    "Email them exactly at 5.", "", "Noted: ask the owner of the shop about the lamp."])
def test_everything_else_is_left_alone(message):
    assert for_owner(message) == message


def test_no_tool_result_ends_with_orders_to_the_model_once_turned_round():
    """Every such sentence in the tools' own code comes out as something you could say to the owner."""
    found = set()
    for path in (ROOT / "backend" / "ai" / "tools").glob("*.py"):
        for m in re.finditer(r"(?:(?<=[.”] )|(?<=\"))((?:Ask the owner|Tell the owner|Say so|Ask them)\b[^\"{}]*[.!?])\"",
                             path.read_text(encoding="utf-8")):
            found.add(m.group(1))
    assert found, "the pattern found nothing: this test is checking air"
    left = [s for s in found if re.search(r"\b(?:the owner|ask them|tell them|say so)\b", for_owner(s), re.I)]
    assert left == []


# -- "what are my reminders" -> "1 reminder(s)." -------------------------------------------------------------------
def test_a_bare_count_isnt_an_answer():
    from backend.ai.orchestrator import needs_wording

    assert only_a_count("3 automation(s).") and only_a_count("12 event(s) in the last 24h.")
    assert only_a_count("3 free block(s), 240 minutes total.")
    assert not only_a_count("4 minutes left.") and not only_a_count("15% of 80 = 12")
    assert needs_wording("dev_timeline", "12 event(s) in the last 24h.")
    assert not needs_wording("check_off", "Checked off Pull Ups. 13 left on **Workout**.")


def test_listed():
    assert listed("countdown", []) == "You have no countdowns."
    assert listed("reminder", ["a"]) == "You have 1 reminder:\n- a"
    assert listed("activity", ["a", "b", "c"], limit=2) == "You have 3 activities:\n- a\n- b\n- and 1 more"


async def test_the_reminders_are_named_and_a_day_old_tomorrow_isnt_repeated():
    from backend.ai.tools import build_registry

    class Reminders:
        async def list(self):
            return [{"message": "water the plants", "says": "tomorrow at 9 AM", "repeats": False,
                     "next_said": "today at 9 AM"},
                    {"message": "bins out", "says": "every Monday at 8 PM", "repeats": True,
                     "next_said": "Monday at 8 PM"}]

    registry = build_registry({"reminders": Reminders(), "settings_store": Store()})
    result = await registry.dispatch("list_reminders", {})
    assert result.message == ("You have 2 reminders:\n- “water the plants”: today at 9 AM\n"
                              "- “bins out”: every Monday at 8 PM (next: Monday at 8 PM)")


async def test_a_notification_shows_no_markdown(notifications):
    made = await notifications.create("**Done**", "✅ **Project done: a page** (4 min)\nopen `index.html`; 2 ** 3 ** 4")
    assert (made["title"], made["body"]) == ("Done", "✅ Project done: a page (4 min)\nopen index.html; 2 ** 3 ** 4")


async def test_the_same_reminder_twice_is_one(scheduler):
    from backend.services.reminders import Reminders

    service = Reminders(scheduler)
    for when, other in (("tomorrow at 9am", "tomorrow at 10am"), ("every day at 8pm", "every day at 9pm")):
        message = f"water the plants {when[:5]}"
        assert await service.same_one(message, when) is None
        made = await service.add(message, when)
        assert (await service.same_one(message.upper() + ".", when))["id"] == made["id"]
        assert await service.same_one(message, other) is None and await service.same_one("bins out", when) is None


async def test_a_timer_that_went_off_isnt_scheduled():
    from backend.ai.tools import build_registry

    def row(name, kind, enabled, next_run):
        return {"id": name, "name": name, "kind": kind, "enabled": enabled, "next_run": next_run, "action": {"kind": "notify"}}

    class Scheduler:
        async def list(self, limit=20):
            return [row("Timer: Timer", "once", False, None), row("Weekly tidy", "cron", False, None)]

    said = (await build_registry({"scheduler": Scheduler(), "settings_store": Store()}).dispatch("list_schedules", {})).message
    assert "Timer" not in said and "Weekly tidy" in said


# -- commands that ran for words that never asked for them ---------------------------------------------------------
@pytest.mark.parametrize("tool, said", [
    ("about_me", "my favourite colour is green"), ("about_yourself", "my favourite colour is blue"), ("add_countdown", "what countdowns do I have"), ("tell_about_me", "what mood are you in"),
    ("ask_specialist", "who is the CEO of Microsoft"), ("ask_specialist", "asdkjh qwe"),
    ("make_page", "write a python function that reverses a string"),
    ("make_page", "write me a two line birthday text for Ana"),
    ("create_document", "write me a two line birthday text for Ana"),
    ("downloads", "can you tidy up the view please"), ("navigation_view", "bring the view back"),
    ("my_images", "show me the results"), ("undo_document_change", "undo that"), ("about_yourself", "what mood are you in"),
    ("how_long_until", "what day is it today"), ("jarvis_mood", "tell me a joke"), ("screen_view", "clear my calendar"), ("clear_chat_secrets", "clear the view"),
    ("about_me", "what should I have for dinner"), ("summarise_inbox", "summarise what I did today"),
    ("next_exercise", "what's next"), ("jarvis_update_alerts", "I had a rough day"),
])
def test_not_for_these_words(tool, said):
    assert not asked_for(tool, said)


@pytest.mark.parametrize("tool, said", [
    ("about_me", "what do you know about me?"), ("about_me", "what are my habits"),
    ("add_countdown", "countdown to new year"), ("add_countdown", "count down the days to my trip"),
    ("tell_about_me", "I love Thai food"), ("tell_about_me", "when I first get on my PC, open Discord and Spotify"),
    ("ask_specialist", "why does a pendulum swing slower on the Moon?"), ("ask_specialist", "ask the coding model about this"),
    ("make_page", "make me a page to track my water and sleep"), ("create_document", "write me a letter to my landlord"),
    ("create_document", "make a spreadsheet of my bills"), ("downloads", "tidy my downloads"),
    ("navigation_view", "open directions"), ("undo_document_change", "undo the last change to the landlord letter"),
    ("how_long_until", "what day is it on Christmas"), ("how_long_until", "how many days until Christmas"),
])
def test_still_for_these(tool, said):
    assert asked_for(tool, said)


def test_the_examples_own_topic_is_never_taken_for_theirs():
    example = ["what did my research say about heat pumps?"]
    assert borrowed("what did my research say about heat pumps?", "what research have I done", example)
    assert not borrowed("what did my research say about solar panels?", "what did we find on solar panels", example)


async def test_a_required_detail_from_the_commands_own_example_is_refused():
    schema = {"type": "object", "properties": {"event": {"type": "string", "description": "e.g. 'Super Bowl 2027'"}},
              "required": ["event"]}
    registry = SimpleNamespace(get=lambda name: SimpleNamespace(description=""),
                               schemas=lambda: [{"name": "add_countdown", "input_schema": schema}])

    async def ask(prompt, system):
        return '{"event": "Super Bowl 2027"}'

    assert await arguments(ask, registry, "add_countdown", "what countdowns do I have", "") is None
    assert await arguments(ask, registry, "add_countdown", "count down to the super bowl", "") == {"event": "Super Bowl 2027"}


# -- "tidy the screen" -> "Cleaned desktop and JARVIS Backups folders" -----------------------------------------------
@pytest.mark.parametrize("reply", [
    "Sure, I'll clean up the desktop and JARVIS Backups folders.\n\nSummary: Cleaned desktop and JARVIS Backups folders.",
    "Summary: Screen tidied by closing unused windows.", "Sure, I'll clear the view for you. Just a moment.",
    "To make the colours calmer, I'll use softer tones. Summary: Adjusted the 3D model's colours to be calmer.",
    "Summary: Tidied up the Downloads folder by sorting files into their categories."])
def test_saying_it_was_done_is_checked(reply):
    from backend.ai.orchestrator import claims_action

    assert claims_action(reply) and claims_action(reply.replace("'", "’"))


@pytest.mark.parametrize("reply", [
    "I'll change the recipe to use tofu: press it, then fry it.", "To change the volume, open Settings.",
    "Summary: the Romans moved their capital east.", "I'll sort the names for you: Ana, Ben, Cy.",
    "Windows 11 cleaned up the taskbar in 2021."])
def test_an_answer_isnt_a_claim(reply):
    from backend.ai.orchestrator import claims_action

    assert not claims_action(reply)


# -- the screen's buttons and mood, said --------------------------------------------------------------------------
@pytest.mark.parametrize("said, wanted", [
    ("clear the view", ("screen_view", {"action": "clear"})), ("Jarvis, clear the screen please", ("screen_view", {"action": "clear"})),
    ("tidy the screen", ("screen_view", {"action": "tidy"})), ("can you tidy up the view please", ("screen_view", {"action": "tidy"})),
    ("bring the view back", ("screen_view", {"action": "back"})), ("show me the results", ("screen_view", {"action": "back"})),
    ("what mood are you in?", ("jarvis_mood", {})), ("change the mood to evening", ("jarvis_mood", {"mode": "evening"})),
    ("turn off the mood", ("jarvis_mood", {"mode": "off"})), ("set the mood to auto", ("jarvis_mood", {"mode": "auto"})),
    ("tidy my downloads", None), ("night mode", None), ("clear my calendar", None), ("show me the results of the game", None),
])
def test_saying_the_screens_own_words(said, wanted):
    from backend.ai.tools.stage_tools import stage_said

    assert stage_said(said) == wanted


async def test_the_view_clears_and_comes_back(monkeypatch):
    from backend.ai.tools import build_registry
    from backend.services import stage_board

    sent = []
    monkeypatch.setattr(stage_board, "bus", SimpleNamespace(publish=lambda kind, data, source="": sent.append(kind)))
    monkeypatch.setattr(stage_board, "_last", None)
    monkeypatch.setattr(stage_board, "_cleared", None)
    registry = build_registry({"settings_store": Store()})

    nothing = await registry.dispatch("screen_view", {"action": "back"})
    assert nothing.ok and "no results board" in nothing.message and sent == []
    assert "no results board" in (await registry.dispatch("screen_view", {"action": "tidy"})).message and sent == []

    stage_board.show({"id": "brd_1", "title": "state of VR", "panels": [{"kind": "stat"}]})
    assert (await registry.dispatch("screen_view", {"action": "tidy"})).message == "The panels are square in a grid."
    cleared = await registry.dispatch("screen_view", {"action": "clear"})
    assert "state of VR" in cleared.message and stage_board.last() is None
    back = await registry.dispatch("screen_view", {"action": "back"})
    assert "state of VR" in back.message and stage_board.last()["id"] == "brd_1"
    assert sent == ["stage.board", "stage.tidy", "stage.board.cleared", "stage.clear", "stage.board"]


async def test_the_mood_by_voice():
    from backend.ai.tools import build_registry

    store = Store()
    registry = build_registry({"settings_store": store})
    assert "follows the clock" in (await registry.dispatch("jarvis_mood", {})).message
    held = await registry.dispatch("jarvis_mood", {"mode": "evening"})
    assert "holding the evening" in held.message and store.data["mood"] == {"mode": "evening"}
    assert "is off" in (await registry.dispatch("jarvis_mood", {"mode": "off"})).message


def test_every_screen_follows_the_new_events():
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'stage.clear':" in store and "case 'stage.tidy':" in store


# -- Ollama closed: 40 seconds to hear about it --------------------------------------------------------------------
async def test_ollama_closed_is_noticed_once_not_nine_times():
    from backend.ai.providers.base import ProviderError
    from backend.ai.providers.ollama_provider import OllamaProvider

    asked = []

    def refuse(request):
        asked.append(request.url.path)
        raise httpx.ConnectError("refused", request=request)

    provider = OllamaProvider("http://127.0.0.1:9", "qwen2.5")
    provider._client = httpx.AsyncClient(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(refuse))
    with pytest.raises(ProviderError) as caught:
        await provider.complete([{"role": "user", "content": "hi"}])
    assert caught.value.not_running and "isn't running" in str(caught.value) and len(asked) == 1


async def test_ollama_back_again_is_used_at_the_next_try():
    from backend.ai.providers.base import ProviderError
    from backend.ai.providers.ollama_provider import OllamaProvider

    up = {"yes": False}

    def answer(request):
        if not up["yes"]:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": "Hello."}, "done": True})
        return httpx.Response(200, json={"models": []})

    provider = OllamaProvider("http://127.0.0.1:9", "qwen2.5")
    provider._client = httpx.AsyncClient(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(answer))
    with pytest.raises(ProviderError):
        await provider.complete([{"role": "user", "content": "hi"}])
    up["yes"] = True
    provider._refused_at = time.monotonic() - 1.0            # the moment between two tries
    assert (await provider.complete([{"role": "user", "content": "hi"}])).text == "Hello."


@pytest.mark.parametrize("not_running, tries, waits", [(True, 2, [1.5]), (False, 3, [1.5, 3.0])])
async def test_fewer_tries_when_nothing_is_there_and_no_wait_after_the_last(monkeypatch, not_running, tries, waits):
    from backend.ai import orchestrator as orch
    from backend.ai.providers.base import ProviderError

    asked, slept = [], []

    async def complete(*args):
        asked.append(1)
        raise ProviderError("Ollama isn't running.", not_running=not_running)

    async def none(*args, **kwargs):
        return None

    async def sleep(seconds):
        slept.append(seconds)

    jarvis = orch.Orchestrator.__new__(orch.Orchestrator)
    jarvis.owner_first, jarvis._model_for_provider = none, none
    jarvis._provider_order = lambda: ["ollama"]
    jarvis._tools_for_provider = lambda *a: None
    jarvis.providers = {"ollama": SimpleNamespace(complete=complete)}
    jarvis.settings, jarvis.settings_store = SimpleNamespace(MAX_TOKENS=100), Store()
    monkeypatch.setattr(orch.asyncio, "sleep", sleep)
    with pytest.raises(ProviderError) as caught:
        await jarvis._complete_with_fallback([], "", None, "conversation")
    assert (len(asked), slept) == (tries, waits)
    assert str(caught.value).startswith("Ollama isn't running.") == not_running


# -- a search engine that answers one word of the question -----------------------------------------------------------
JUNK = [{"title": "Best - Wikipedia", "href": "https://en.wikipedia.org/wiki/Best", "body": "Best may refer to"},
        {"title": "Best Buy | Official Online Store", "href": "https://www.bestbuy.com/", "body": "Shop now"},
        {"title": "BEST Definition & Meaning", "href": "https://www.merriam-webster.com/dictionary/best", "body": "The meaning"}]
GOOD = [{"title": "Best Budget 3D Printers 2026", "href": "https://www.tomshardware.com/best", "body": "Tested"},
        {"title": "The Best Cheap 3D Printers", "href": "https://www.pcmag.com/3d", "body": "Printers we've tested"}]


def _engines(monkeypatch, other):
    calls = []

    class Engine:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def text(self, query, **kwargs):
            calls.append(kwargs.get("backend", ""))
            return other if kwargs.get("backend") else JUNK

    ddgs, engines = types.ModuleType("ddgs"), types.ModuleType("ddgs.engines")
    ddgs.DDGS, engines.ENGINES = Engine, {"text": {"bing": 1, "yahoo": 1, "yandex": 1, "wikipedia": 1}}
    monkeypatch.setitem(sys.modules, "ddgs", ddgs)
    monkeypatch.setitem(sys.modules, "ddgs.engines", engines)
    return calls


def test_junk_results_are_noticed_and_the_other_engines_asked(monkeypatch):
    from backend.services.web import WebService

    calls = _engines(monkeypatch, GOOD)
    found = run(WebService().search("best budget 3D printers under $200 for beginners"))
    assert [r["url"] for r in found] == ["https://www.tomshardware.com/best", "https://www.pcmag.com/3d"]
    assert calls == ["", "yahoo,yandex"]


def test_when_nothing_fits_what_came_back_is_still_shown(monkeypatch):
    from backend.services.web import WebService

    _engines(monkeypatch, [])
    assert len(run(WebService().search("best zyzzyva frobnicators"))) == 3


def test_other_words_for_it_still_count():
    from backend.services.web import on_topic

    assert on_topic("how to fix a leaking tap", [{"title": "How to Fix a Leaky Faucet", "url": "https://x.com", "snippet": ""}])


# -- the results board -----------------------------------------------------------------------------------------------
def test_the_board_shows_no_markdown_and_no_empty_answer():
    from backend.services.stage_board import quick_board

    board = quick_board({"question": "the best budget 3D printers", "summary": "**Short** answer.", "source_count": 2,
                         "report": "# Research Report: The Best Budget 3D Printers\n\n## Introduction\nIt is *only* **subjective**.\n\n"
                                   "## Where Sources Disagree and Which is More Credible\n- **Missing Source:** x\n- y"})
    texts = [p for p in board["panels"] if p["kind"] == "text"]
    assert [p["title"] for p in texts] == ["In short", "Introduction", "Where Sources Disagree and Which is More Credible"]
    assert [p["body"] for p in texts] == ["Short answer.", "It is only subjective.", "• Missing Source: x\n• y"]
    assert texts[2]["header"] == "REPORT // PART 2"


def test_a_long_research_report_with_headings_keeps_them_apart():
    from backend.services.stage_board import research_board

    board = research_board({"question": "x", "report": "# Research Report: X\n\n## The answer\nYes.\n\nReally.\n\n## What's next\nBuy one."})
    assert [(p["title"], p["body"]) for p in board["panels"]] == [("The answer", "Yes.\n\nReally."), ("What's next", "Buy one.")]


def test_the_top_of_the_screen_has_one_order():
    """The countdowns lay across the board's heading, and on a phone the buttons covered the model's name."""
    css = (ROOT / "frontend/src/styles/global.css").read_text(encoding="utf-8")
    assert "top: var(--stage-top); bottom: 9.6rem" in css and "html:has(.countdown:nth-child(3))" in css
    assert "grid-auto-rows: max-content" in css and "html.ultron { --badge:" in css


# -- Self-editing in the public copy -----------------------------------------------------------------------------------
@pytest.mark.parametrize("has_latest", [True, False])
async def test_the_self_editing_page_opens_in_both_copies(monkeypatch, has_latest):
    """The public copy has no spoken self-edit, so its service has no latest_proposal: the page got a 500."""
    from backend.api import os_routes

    async def choose_model():
        return {"model": "m"}

    service = SimpleNamespace(choose_model=choose_model, stats=lambda: {"files": 1}, pending=lambda: [])
    if has_latest:
        service.latest_proposal = lambda: {"id": "p1"}
    held = {"selfedit": service, "permissions": SimpleNamespace(allowed=lambda key: False)}
    monkeypatch.setattr(os_routes, "container", SimpleNamespace(get=held.get))
    state = await os_routes.selfedit_status(user={})
    assert state["latest"] == ({"id": "p1"} if has_latest else None) and state["files"] == 1


@pytest.mark.parametrize("said, wanted", [
    ("what research have I done", ("research_projects", {"action": "list"})),
    ("show me my saved research", ("research_projects", {"action": "list"})),
    ("what did my research say about heat pumps?", None), ("what research have I done on solar panels?", None),
    ("any notifications", ("check_notifications", {})), ("do I have any new notifications?", ("check_notifications", {})),
    ("turn off notifications", None), ("any notifications from Discord?", None),
])
async def test_asked_for_what_there_is(said, wanted):
    from backend.ai.tools.assist_phrases import _ASKED

    assert next((command for pattern, command in _ASKED if pattern.fullmatch(said)), None) == wanted


async def test_my_sister_and_my_sisters_are_the_same_word(db):
    from backend.ai.memory import _tokens

    assert "sister" in _tokens("my sister's name is Ana") and "sister" in _tokens("my sister’s name is Ana")
    assert _tokens("what do you know about the boss") == ["know", "about", "boss"]


@pytest.mark.parametrize("said, text", [
    ("my favourite colour is green", "my favourite colour is green"),
    ("Jarvis, my favorite foods are pizza and ramen.", "my favorite foods are pizza and ramen"),
    ("is my favourite colour green?", None), ("my favourite playlist is too long, play something else", None),
    ("what's my favourite colour", None), ("my favourite colour is", None),
])
def test_a_favourite_is_told_not_asked(said, text):
    from backend.ai.tools.about_tools import about_said

    found = about_said(said)
    assert (found == ("tell_about_me", {"topic": "anything", "text": text})) if text else found is None


def test_a_new_favourite_takes_the_place_of_the_old_one():
    """"Favourite colour is green and favourite colour is blue"."""
    from backend.ai.tools.about_tools import without_the_old

    before = "I have two cats; my favourite colour is green; my favourite food is ramen"
    assert without_the_old(before, "My favorite color is blue") == "I have two cats; my favourite food is ramen"
    assert without_the_old(before, "I play the drums") == before
    assert without_the_old("my favourite colour is green", "my favourite colour is blue") == ""


# -- what was kept as a memory -------------------------------------------------------------------------------------------
async def test_what_do_you_know_finds_what_it_was_told_to_remember():
    from backend.ai.tools import build_registry

    class Graph:
        async def about(self, name):
            return None

        async def rebuild(self, use_model=False):
            return None

    class Memory:
        async def search(self, query, limit=8, category=None):
            return [{"value": "my sister's name is Ana"}, {"value": "the car is blue"}]

    registry = build_registry({"graph": Graph(), "memory": Memory(), "settings_store": Store()})
    known = await registry.dispatch("knowledge_about", {"name": "sister"})
    assert "my sister's name is Ana" in known.message and "car" not in known.message
    assert "don't have anything" in (await registry.dispatch("knowledge_about", {"name": "Brightwater"})).message


async def test_thanks_and_what_did_i_just_ask(db):
    from backend.ai import orchestrator as orch

    jarvis = orch.Orchestrator.__new__(orch.Orchestrator)
    jarvis.settings_store, jarvis.db = Store(), db
    for said in ("thanks", "Thank you so much!", "ok thanks jarvis", "perfect, thank you"):
        assert await jarvis._plain_small_talk(said, None) == "You're welcome."
    for said in ("thanks for nothing, try again", "thank the team for me", "what did I say about Sam's birthday?"):
        assert await jarvis._plain_small_talk(said, None) is None
    jarvis.settings_store = Store({"ultron": {"on": True}})
    assert await jarvis._plain_small_talk("thanks", None) is None, "Ultron has its own manners"
    assert "first thing" in await jarvis._plain_small_talk("what did I just ask you?", "conv_none")


@pytest.mark.parametrize("said, kind", [
    ("what time is it", "time"), ("What's the time?", "time"), ("Jarvis, what time is it right now", "time"),
    ("what day is it", "date"), ("what's today's date", "date"), ("what's the date today?", "date"), ("what day is it today", "date"),
    ("what time is it in Tokyo", None), ("what time is my dentist", None), ("what's the time difference", None),
    ("what day is it on Christmas", None),
])
async def test_the_time_is_the_clocks(said, kind):
    """The small model listed the timers, then said "It is currently the present time, sir.\""""
    from backend.ai import orchestrator as orch

    jarvis = orch.Orchestrator.__new__(orch.Orchestrator)
    jarvis.settings_store = Store()
    answer = await jarvis._plain_small_talk(said, None)
    if kind is None:
        assert answer is None
    elif kind == "time":
        assert re.fullmatch(r"It's (?:noon|midnight|\d{1,2}(?::\d\d)?(?: [AP]M)?)\.", answer)
    else:
        assert re.fullmatch(r"It's \w+day, \d{1,2} \w+ 20\d\d\.", answer)
    assert not asked_for("timer", "what time is it") and asked_for("timer", "how long is left") and asked_for("timer", "cancel the timer")


# -- timers: "Timer stopped." while it kept running, and its alarm still went off ---------------------------------------
async def test_a_cancelled_timer_is_cancelled_with_its_alarm(db, scheduler):
    from backend.ai.tools import build_registry

    registry = build_registry({"db": db, "scheduler": scheduler, "settings_store": Store()})

    async def timer(**arguments):
        return (await registry.dispatch("timer", arguments)).message

    async def alarms():
        return [s["name"] for s in await scheduler.list(enabled_only=True)]

    assert await timer(action="stop") == "No timer is running."
    await timer(action="start", minutes=5)
    assert await alarms() == ["Timer: Timer"]
    assert await timer(action="stop", timer_id="timer_1") == "Timer stopped."           # an id the model made up
    assert await alarms() == [] and await timer(action="list") == "No timers running."

    await timer(action="start", minutes=5, label="pasta")
    await timer(action="start", minutes=20, label="cake")
    assert await timer(action="stop", label="pasta") == "Pasta timer stopped."
    assert await alarms() == ["Timer: cake"] and "Cake timer: " in await timer(action="list")
    await timer(action="start", minutes=1)
    assert await timer(action="stop") == "Stopped 2 timers: Cake timer, Timer." and await alarms() == []


async def test_asking_how_long_is_left_never_stops_it(db, scheduler):
    """"How long is left on the pasta timer" -> "pasta stopped.\""""
    from backend.ai.tools import build_registry
    from backend.core.util import now_iso

    registry = build_registry({"db": db, "scheduler": scheduler, "settings_store": Store()})
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES ('c1','t',?,?)", (now_iso(), now_iso()))

    async def say(words, **arguments):
        await db.execute("DELETE FROM messages")
        await db.execute("INSERT INTO messages (id, conversation_id, role, text, created_at) VALUES ('m1','c1','user',?,?)",
                         (words, now_iso()))
        return (await registry.dispatch("timer", arguments, conversation_id="c1")).message

    assert await say("set a 10 minute pasta timer", action="start", minutes=10, label="pasta") == "Pasta timer set for 10m."
    assert "left" in await say("how long is left on the pasta timer", action="stop", label="pasta")
    assert await say("stop the pasta timer", action="stop", label="pasta") == "Pasta timer stopped."


async def test_the_to_do_list_is_where_to_dos_go():
    """"Add buy stamps to my to-do list" worked; "what's on my to-do list" said there was no such list."""
    from backend.ai.tools import build_registry

    class Lists:
        async def find(self, words):
            return None

        async def all(self):
            return [{"title": "Grocery list"}]

    class Brain:
        async def open_loops(self):
            return []

    registry = build_registry({"checklists": Lists(), "brain": Brain(), "settings_store": Store()})
    assert "plate is clear" in (await registry.dispatch("show_checklists", {"checklist": "to-do"})).message
    assert "no checklist called" in (await registry.dispatch("show_checklists", {"checklist": "packing"})).message


async def test_a_timer_whose_time_is_up_isnt_still_running(db, scheduler):
    from backend.ai.tools import build_registry

    registry = build_registry({"db": db, "scheduler": scheduler, "settings_store": Store()})
    await registry.dispatch("timer", {"action": "start", "minutes": 5})
    await db.execute("UPDATE timers SET ends_at = '2026-01-01T00:00:00+00:00'")
    assert (await registry.dispatch("timer", {"action": "list"})).message == "No timers running."


# -- "Your dentist is at 3": an appointment that came from the example in JARVIS's own instructions -----------------------
def test_the_examples_in_the_prompt_hold_nothing_to_repeat_as_fact():
    from backend.ai import persona
    from backend.services import ultron

    short = "\n".join(persona.compact_lines("Sam"))
    assert "dentist" not in short + persona.full_block("Sam") + str(ultron.EXAMPLES)
    assert not re.search(r"\bat\s+\d", short), "no times in the local model's examples"
    assert "made up" in persona.full_block("Sam")


@pytest.mark.parametrize("said, shown", [("hey", False), ("ok", False), ("hello jarvis", False), ("what did you tell me about the gym?", True)])
async def test_a_greeting_isnt_answered_with_its_last_made_up_line(db, monkeypatch, said, shown):
    """"Hey" got "Your dentist is at 3" for half an hour, copied from JARVIS's own greeting in another chat."""
    from backend.ai import orchestrator as orch
    from backend.core.util import now_iso

    for chat in ("c1", "c2"):
        await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,'t',?,?)", (chat, now_iso(), now_iso()))
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, created_at) VALUES ('m1','c1','assistant',?,?)",
                     ("Hey! Your dentist is at 3.", now_iso()))

    class Settings:
        async def get(self, key, default=None):
            return default

        def get_cached(self, key, default=None):
            return default

    class Memory:
        async def context_block(self, message):
            return ""

    given = {}

    async def build(**kwargs):
        given["extra"] = kwargs.get("extra_context", "")
        return "prompt"

    monkeypatch.setattr(orch, "build_system_prompt", build)
    jarvis = orch.Orchestrator.__new__(orch.Orchestrator)
    jarvis.db, jarvis.registry, jarvis.settings = db, None, None
    jarvis.settings_store, jarvis.memory = Settings(), Memory()
    jarvis.awareness = jarvis.reasoning = jarvis.resolver = jarvis._summaries = None
    jarvis._fell_off, jarvis._provider_order = {}, lambda: ["ollama"]
    local = []
    await jarvis._system_prompt(said, conversation_id="c2", local_out=local)
    assert ("Your dentist is at 3" in given["extra"]) is shown, given["extra"]
    assert any("not facts" in block for block in local) is shown, "the small model is told the same"


def test_a_tool_call_without_its_opening_tag_isnt_the_answer():
    from backend.ai.providers.ollama_provider import parse_inline_tool_call

    said = 'portun\n{"name": "flip_coin_roll_dice", "arguments": {"kind": "number", "low": 1, "high": 10}}\n</tool_call>'
    assert parse_inline_tool_call(said) == {"name": "flip_coin_roll_dice", "exclusive": True,
                                            "input": {"kind": "number", "low": 1, "high": 10}}
    assert parse_inline_tool_call("A tag like </tool_call> closes it.") is None


@pytest.mark.parametrize("said, answer", [
    ("what's the square root of 144", "√144 = 12"), ("What is the square root of 2?", "√2 ≈ 1.41421"),
    ("cube root of 27", "∛27 = 3"), ("what's 12 squared", "12² = 144"), ("5 cubed", "5³ = 125"),
    ("the square root of 1,000,000", "√1,000,000 = 1,000"), ("why is the square root of 2 irrational", None),
])
def test_roots_and_powers_are_worked_out_at_once(said, answer):
    from backend.ai.specialists import plain_sum

    assert plain_sum(said) == answer


def test_ounces_in_a_cup_are_fluid_ones():
    from backend.services.quickfacts import QuickFactError, convert_units

    assert round(convert_units(1, "cup", "ounce")["result"]) == 8 and "fluid ounces" in convert_units(1, "cup", "oz")["text"]
    assert round(convert_units(16, "ounces", "pounds")["result"]) == 1
    with pytest.raises(QuickFactError):
        convert_units(1, "cup", "gram")


@pytest.mark.parametrize("note, said", [
    ("Started. It takes 17 minutes. The owner can watch or stop it in Tasks. Tell them that, briefly, and do NOT answer the question yourself now.",
     "Started. It takes 17 minutes. You can watch or stop it in Tasks."),
    ("3 unread email(s). To open one, call read_email with its id or number.", "3 unread email(s)."),
    ("Which project? Use action='list' to see them.", "Which project?"),
    ("I don't have an email address for “Sam”. Ask the owner for it, or find an email from them with search_email. Nothing was sent.",
     "I don't have an email address for “Sam”. I need it. Nothing was sent."),
    ("No documents are indexed yet. The owner can add folders under Documents in JARVIS's menu, or ask you to index one.",
     "No documents are indexed yet. You can add folders under Documents in JARVIS's menu, or ask me to index one."),
    ("Nothing to call. Use the red button, and call Sam.", "Nothing to call. Use the red button, and call Sam."),
    ("Saved as my_notes_file.txt.", "Saved as my_notes_file.txt."),
])
def test_inside_names_and_orders_to_the_ai_are_never_read_out(note, said):
    from backend.ai.plainly import for_owner

    assert for_owner(note) == said


async def test_quickly_means_the_quick_research():
    from types import SimpleNamespace

    from backend.ai.understand import understand

    class Registry:
        def get(self, name):
            return SimpleNamespace(name=name, description="Research a topic", category="research")

    async def ask(prompt, system):
        return '{"tool": "research_topic", "say": "research tide times"}'

    assert (await understand(ask, Registry(), "research tide times quickly"))[1] == "quick_research"
    assert (await understand(ask, Registry(), "could you research tide times"))[1] == "research_topic"


# -- "I had a rough day" turned off the news about new versions -------------------------------------------------------------
@pytest.mark.parametrize("said, tool, right", [
    ("I had a rough day", "jarvis_update_alerts", False), ("my back hurts", "set_mode", False), ("I'm so tired", "power_control", False),
    ("it's been a long week", "weather", False), ("I finished reading chapter 3", "goal_checkin", True),
    ("I want you to check my email", "weather", True), ("how's it going?", "weather", True),
])
def test_telling_it_something_isnt_a_command_about_something_else(said, tool, right):
    from types import SimpleNamespace

    from backend.ai.understand import is_about

    about = {"jarvis_update_alerts": "Turn the news about new versions of JARVIS on or off.", "set_mode": "Switch to focus or gaming mode.",
             "power_control": "Shut down, restart, sleep or lock the PC.", "weather": "The weather now and the forecast.",
             "goal_checkin": "Write down progress on a goal: what was done, finished or read."}[tool]
    assert is_about(SimpleNamespace(name=tool, description=about, category=""), said) is right


# -- the ctrl+K palette ---------------------------------------------------------------------------------------------------
def test_the_palette_has_every_panel():
    """It said it lists what the sidebar does, and left out eleven: Second brain, Checklists, Devices, 3D models..."""
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    palette = (ROOT / "frontend/src/components/Palette.tsx").read_text(encoding="utf-8")
    block = store[store.index("export type Panel ="):]
    panels = set(re.findall(r"'(\w+)'", re.sub(r"//.*", "", block[:block.index(";")])))
    assert len(panels) > 30 and panels - set(re.findall(r"\{ key: '(\w+)', label", palette)) == set()


def test_the_api_says_the_real_version():
    from backend import __version__

    source = (ROOT / "backend/app.py").read_text(encoding="utf-8")
    status = (ROOT / "backend/container.py").read_text(encoding="utf-8")
    assert '"version": __version__' in status and '"1.0.0"' not in status
    assert "version=__version__" in source and re.match(r"\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\d+)?$", __version__)
