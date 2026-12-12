"""2.0 stage 10: the digital twin -- what JARVIS learns about how you work (the You page),
quiet cards that learn from being ignored, questions asked once, and undoable rules."""
from __future__ import annotations

import os
from datetime import datetime, timedelta

import pytest

from backend.automations.actions import ActionRunner
from backend.automations.engine import AutomationEngine
from backend.core.util import iso
from backend.db.database import dumps
from backend.intelligence import twin as twin_module
from backend.intelligence.patterns import normalise
from backend.intelligence.twin import DigitalTwin, _project_from_title, app_name
from backend.security import vault as vault_module
from backend.security.vault import PREFIX, Vault

MONDAY = datetime(2026, 12, 7, 9, 10).astimezone()          # a Monday morning
SATURDAY = datetime(2026, 12, 5, 9, 10).astimezone()


@pytest.fixture
async def twin(db, settings_store, activity, notifications, audit):
    engine = AutomationEngine(db, activity, ActionRunner({"notifications": notifications}), settings_store)
    services = {"automations": engine, "audit": audit}
    me = DigitalTwin(db, settings_store, activity, services)
    me.engine = engine
    yield me
    await me.stop()


_counter = [0]


async def _focus(db, app, when, seconds=600, title=""):
    _counter[0] += 1
    await db.execute(
        "INSERT INTO focus_sessions (id, app, title, category, started_at, ended_at, seconds, idle)"
        " VALUES (?,?,?,?,?,?,?,0)",
        (f"fs{_counter[0]}", app, title, "other", iso(when), iso(when + timedelta(seconds=seconds)), seconds))


def _weekdays_before(day: datetime, count: int):
    out, moment = [], day - timedelta(days=1)
    while len(out) < count:
        if moment.weekday() < 5:
            out.append(moment)
        moment -= timedelta(days=1)
    return out


async def _spotify_mornings(db, days=10):
    for day in _weekdays_before(MONDAY, days):
        await _focus(db, "Spotify.exe", day.replace(hour=9, minute=0), seconds=1200)


async def _pattern(db, example, count, hours, weekdays=None, last_used=None, normalised=None):
    now = iso(MONDAY - timedelta(days=30))
    await db.execute(
        "INSERT INTO command_patterns (normalised, example, count, hour_hist, weekday_hist, last_used, first_used)"
        " VALUES (?,?,?,?,?,?,?)",
        (normalised or normalise(example), example, count, dumps({str(h): n for h, n in hours.items()}),
         dumps({str(d): n for d, n in (weekdays or {0: count}).items()}), last_used or now, now))


async def _items(twin, kind=None):
    profile = await twin.profile()
    items = [i for s in profile["sources"] for i in s["items"]]
    return [i for i in items if kind is None or i["kind"] == kind]


# ---------------------------------------------------------------------------
# learning
# ---------------------------------------------------------------------------
async def test_an_app_opened_at_the_same_time_becomes_a_routine(twin, db):
    await _spotify_mornings(db)
    result = await twin.refresh(MONDAY)
    assert result["learned"]["apps"] >= 2
    [routine] = await _items(twin, "app_routine")
    assert routine["text"] == "You usually open Spotify around 09:00 on weekdays."
    assert routine["evidence"].endswith("On 10 of the 10 days you used it in the last 4 weeks, "
                                        "you first opened it between 08:00 and 10:00.")
    [favourite] = await _items(twin, "favourite_app")
    assert favourite["text"].startswith("Your most-used app is Spotify: about 3.3 h")


async def test_apps_opened_together_become_a_pair(twin, db):
    for day in _weekdays_before(MONDAY, 5):
        start = day.replace(hour=19, minute=0)
        await _focus(db, "steam.exe", start, seconds=300)
        await _focus(db, "Discord.exe", start + timedelta(minutes=2), seconds=300)
    await twin.refresh(MONDAY)
    [pair] = await _items(twin, "app_pair")
    assert pair["text"] == "When you open Steam, you usually open Discord within a few minutes."
    assert pair["evidence"].startswith("5 of the 5 days")
    routines = [r["text"] for r in await _items(twin, "app_routine")]
    assert routines == ["You usually open Steam around 19:00 on weekdays."]        # Discord just follows it


async def test_windows_own_processes_are_not_learned(twin, db):
    for day in _weekdays_before(MONDAY, 8):
        await _focus(db, "explorer.exe", day.replace(hour=8), seconds=4000)
        await _focus(db, "SearchHost.exe", day.replace(hour=8, minute=5), seconds=4000)
    await twin.refresh(MONDAY)
    assert await _items(twin) == []


async def test_commands_asked_at_the_same_time_and_how_answers_are_liked(twin, db):
    await _pattern(db, "what's the weather", 10, {8: 6, 9: 3, 20: 1}, {0: 3, 1: 2, 2: 2, 3: 2, 4: 1})
    await _pattern(db, "open spotify", 8, {1: 2, 7: 2, 13: 2, 19: 2})
    await _pattern(db, "shorter please", 4, {10: 4})
    await twin.refresh(MONDAY)
    [routine] = await _items(twin, "command_routine")
    assert routine["text"] == "You usually ask “what's the weather” between 08:00 and 10:00 on weekdays."
    [frequent] = await _items(twin, "frequent_command")
    assert "open spotify" in frequent["text"] and frequent["evidence"].startswith("8 times since")
    [style] = await _items(twin, "answer_style")
    assert style["text"] == "You often ask for shorter answers."


async def test_projects_come_from_the_editor_title(twin, db):
    for day in _weekdays_before(MONDAY, 3):
        await _focus(db, "Code.exe", day.replace(hour=14), seconds=900,
                     title="twin.py - project-jarvis - Visual Studio Code")
    await twin.refresh(MONDAY)
    [project] = await _items(twin, "project")
    assert project["text"] == "You've been working on project-jarvis: about 45 min in VS Code over the last 4 weeks."


class _Files:
    def __init__(self, delay=0.0, stops=True):
        self.delay = delay
        self.stops = stops                       # honours its time limit, like the real walk
        self.home = "D:/Allowed"

    async def recent_files(self, hours=24, limit=40, seconds=0.0):
        import asyncio
        if self.stops and seconds and self.delay > seconds:
            await asyncio.sleep(seconds)
            return {"files": [{"path": "D:/Work/half/a.py"}] * 9, "partial": True}
        await asyncio.sleep(self.delay)
        files = [{"path": f"D:/Work/garden-planner/src/file{n}.py"} for n in range(7)]
        files += [{"path": f"C:/Users/someone/AppData/Local/Temp/x{n}.tmp"} for n in range(9)]
        files += [{"path": f"{self.home}/notes{n}.txt"} for n in range(9)]               # the top folder
        files += [{"path": f"D:/Work/.config/app/settings{n}.json"} for n in range(9)]   # hidden
        return {"files": files}

    def _roots(self):
        from pathlib import Path
        return [Path(self.home)]


async def test_folders_you_change_files_in(twin):
    twin.services["fileops"] = _Files()
    await twin.refresh(MONDAY)
    [folder] = await _items(twin, "folder")
    assert folder["text"] == "You've been changing files in src (7 this week)."


async def test_a_slow_folder_walk_does_not_hold_up_the_rest(twin, db, monkeypatch):
    monkeypatch.setattr(twin_module, "FOLDER_SCAN_SECONDS", 0.2)
    twin.services["fileops"] = _Files(delay=1.0)
    await _spotify_mornings(db)
    result = await twin.refresh(MONDAY)
    assert result["learned"]["projects"] == 0 and result["learned"]["apps"] >= 2
    assert await _items(twin, "folder") == []                    # half a walk isn't used


async def test_a_walk_that_ignores_its_limit_is_still_cut_off(twin, db, monkeypatch):
    monkeypatch.setattr(twin_module, "FOLDER_SCAN_SECONDS", 0.2)
    twin.services["fileops"] = _Files(delay=1.0, stops=False)
    await _spotify_mornings(db)
    result = await twin.refresh(MONDAY)
    assert result["learned"]["apps"] >= 2 and await _items(twin, "folder") == []


def test_reading_projects_out_of_window_titles():
    assert _project_from_title("twin.py - project-jarvis - Visual Studio Code", "Code.exe") == "project-jarvis"
    assert _project_from_title("● app.py - site - Cursor", "Cursor.exe") == "site"
    assert _project_from_title("project-jarvis - Visual Studio Code", "Code.exe") == "project-jarvis"
    assert _project_from_title("Welcome - Visual Studio Code", "Code.exe") == ""
    assert _project_from_title("README.md - Visual Studio Code", "Code.exe") == ""
    assert _project_from_title("shop – views.py", "pycharm64.exe") == "shop"
    assert app_name("steamwebhelper.exe") == "Steam" and app_name("Among Us.exe") == "Among Us"
    assert app_name("obsidian.exe") == "Obsidian"


async def test_the_calendar_gives_times_never_titles(twin, db):
    for weeks in range(1, 5):
        start = (MONDAY - timedelta(weeks=weeks)).replace(hour=10, minute=0)
        await db.execute(
            "INSERT INTO calendar_events (id, title, start_at, created_at, updated_at, description)"
            " VALUES (?,?,?,?,?,?)", (f"e{weeks}", "Secret thing", iso(start), iso(start), iso(start), "private"))
    await twin.refresh(MONDAY)
    [rhythm] = await _items(twin, "calendar_rhythm")
    assert rhythm["text"] == "You often have something on Mondays around 10:00."
    stored = await db.fetch_all("SELECT text, evidence, data FROM twin_items")
    assert not any("Secret" in str(r) or "private" in str(r) for r in stored)


class _Inbox:
    def __init__(self, fail=False):
        self.fail = fail

    async def inbox(self, unread_only=False, limit=15):
        if self.fail:
            raise RuntimeError("Email isn't set up.")
        messages = []
        for n in range(20):
            sender = ("Alice", "alice@example.com") if n % 5 == 0 else (f"Shop {n}", f"shop{n}@example.com")
            messages.append({"from": sender[0], "from_address": sender[1], "subject": "Top secret plans",
                             "snippet": "the code is 1234", "date": iso(MONDAY.replace(hour=8) - timedelta(days=n))})
        return {"messages": messages}


async def test_email_learns_who_and_when_never_what(twin, db):
    twin.services["email"] = _Inbox()
    await twin.refresh(MONDAY)
    [contact] = await _items(twin, "email_contact")
    assert contact["text"] == "Alice emails you often." and contact["evidence"] == "4 of your last 20 emails."
    [rhythm] = await _items(twin, "email_rhythm")
    assert rhythm["text"] == "Most of your email arrives in the morning."
    stored = await db.fetch_all("SELECT text, evidence, data FROM twin_items")
    assert not any("secret" in str(r).lower() or "1234" in str(r) for r in stored)


async def test_no_email_set_up_is_not_an_error(twin):
    twin.services["email"] = _Inbox(fail=True)
    result = await twin.refresh(MONDAY)
    assert result["learned"]["email"] == 0


async def test_what_is_learned_is_encrypted_on_disk(twin, db):
    vault_module.activate(Vault(os.urandom(32)))
    try:
        await _spotify_mornings(db)
        await twin.refresh(MONDAY)
        raw = await db.fetch_all_raw("SELECT key, text, evidence, data FROM twin_items")
        assert raw and all(r["text"].startswith(PREFIX) and r["data"].startswith(PREFIX) for r in raw)
        assert not any("spotify" in r["key"].lower() for r in raw)          # the key is a hash
        assert (await _items(twin, "app_routine"))[0]["text"].startswith("You usually open Spotify")
    finally:
        vault_module.activate(None)


# ---------------------------------------------------------------------------
# the You page: correct, delete, switch off
# ---------------------------------------------------------------------------
async def test_a_deleted_item_is_never_learned_again(twin, db):
    await _spotify_mornings(db)
    await twin.refresh(MONDAY)
    [routine] = await _items(twin, "app_routine")
    await twin.delete(routine["id"])
    await twin.refresh(MONDAY)
    assert await _items(twin, "app_routine") == []
    assert (await twin.profile())["deleted"] == 1
    gone = await db.fetch_one("SELECT text, evidence, data FROM twin_items WHERE id = ?", (routine["id"],))
    assert gone["text"] == "" and gone["data"] == "{}"
    assert await twin.relearn() == 1
    await twin.refresh(MONDAY)
    assert len(await _items(twin, "app_routine")) == 1


async def test_a_correction_is_kept_through_a_refresh_and_comes_first(twin, db):
    await _spotify_mornings(db)
    await _pattern(db, "what's the weather", 10, {8: 10})
    await twin.refresh(MONDAY)
    [routine] = await _items(twin, "app_routine")
    view = await twin.correct(routine["id"], "I open Spotify at 9:30 when I start work")
    assert view["corrected"] and view["text"] == "I open Spotify at 9:30 when I start work"
    await twin.refresh(MONDAY)
    [again] = await _items(twin, "app_routine")
    assert again["text"] == "I open Spotify at 9:30 when I start work"
    assert again["learned"] == "You usually open Spotify around 09:00 on weekdays."
    block = await twin.context_block()
    assert block.splitlines()[1] == "- I open Spotify at 9:30 when I start work"
    back = await twin.correct(routine["id"], "")
    assert not back["corrected"] and back["text"] == back["learned"]


async def test_switching_a_kind_off_forgets_it_but_keeps_your_answers(twin, db):
    for day in _weekdays_before(MONDAY, 5):
        await _focus(db, "steam.exe", day.replace(hour=19, minute=0), seconds=2000)
        await _focus(db, "Discord.exe", day.replace(hour=19, minute=2), seconds=2000)
    await twin.refresh(MONDAY)
    [pair] = await _items(twin, "app_pair")
    await twin.answer_question(pair["id"], yes=False)

    result = await twin.configure(learning={"apps": False})
    assert result["learning"]["apps"] is False and result["forgotten"] >= 2
    profile = await twin.profile()
    apps = next(s for s in profile["sources"] if s["key"] == "apps")
    assert apps["learning"] is False and apps["items"] == []
    await twin.refresh(MONDAY)
    assert await _items(twin) == []
    assert "Steam" not in await twin.context_block()

    await twin.configure(learning={"apps": True})
    await twin.refresh(MONDAY)
    assert await _items(twin, "favourite_app")
    assert (await twin.profile())["questions"] == [] or all(
        q["kind"] != "app_pair" for q in (await twin.profile())["questions"])   # the no still stands
    with pytest.raises(ValueError):
        await twin.configure(learning={"browsing": False})


# ---------------------------------------------------------------------------
# quiet cards
# ---------------------------------------------------------------------------
async def test_a_card_shows_around_the_usual_time_until_the_app_is_open(twin, db):
    await _spotify_mornings(db)
    await twin.refresh(MONDAY)
    shown = await twin.cards(MONDAY)
    [card] = shown["cards"]
    assert card["title"] == "Open Spotify?" and card["command"] == "open Spotify"
    assert card["body"] == "You usually open it around 09:00."
    assert (await twin.cards(MONDAY.replace(hour=14)))["cards"] == []          # not the time
    assert (await twin.cards(SATURDAY))["cards"] == []                         # a weekday habit
    await _focus(db, "Spotify.exe", MONDAY.replace(hour=9, minute=5))
    assert (await twin.cards(MONDAY))["cards"] == []                           # already open today


async def test_a_card_you_keep_ignoring_stops_showing(twin, db):
    await _spotify_mornings(db, days=12)
    await twin.refresh(MONDAY)
    days = [MONDAY + timedelta(days=n) for n in range(3)]
    for day in days:
        [card] = (await twin.cards(day))["cards"]                              # shown, never touched
    result = await twin.answer_card(card["id"], "dismissed", now=days[-1])
    assert result["muted"] is True
    assert (await twin.cards(MONDAY + timedelta(days=7)))["cards"] == []
    [routine] = await _items(twin, "app_routine")
    assert routine["muted"]
    await twin.unmute(routine["id"])
    assert len((await twin.cards(MONDAY + timedelta(days=7)))["cards"]) == 1


async def test_a_used_card_is_done_for_today_and_stays_alive(twin, db):
    await _spotify_mornings(db)
    await twin.refresh(MONDAY)
    [card] = (await twin.cards(MONDAY))["cards"]
    assert (await twin.answer_card(card["id"], "used", now=MONDAY))["muted"] is False
    assert (await twin.cards(MONDAY))["cards"] == []
    assert len((await twin.cards(MONDAY + timedelta(days=1)))["cards"]) == 1
    with pytest.raises(ValueError):
        await twin.answer_card(card["id"], "maybe")


async def test_a_command_card_until_you_ask_it_today(twin, db):
    await _pattern(db, "what's the weather", 10, {8: 7, 9: 3}, {0: 10},
                   last_used=iso(MONDAY - timedelta(days=1)))
    await twin.refresh(MONDAY)
    [card] = (await twin.cards(MONDAY.replace(hour=8, minute=30)))["cards"]
    assert card["command"] == "what's the weather" and card["kind"] == "command"
    await db.execute("UPDATE command_patterns SET last_used = ?", (iso(MONDAY.replace(hour=8, minute=40)),))
    assert (await twin.cards(MONDAY.replace(hour=8, minute=50)))["cards"] == []


async def test_cards_can_be_switched_off(twin, db):
    await _spotify_mornings(db)
    await twin.refresh(MONDAY)
    await twin.configure(cards=False)
    assert await twin.cards(MONDAY) == {"cards": [], "question": None}


# ---------------------------------------------------------------------------
# asking once, and rules
# ---------------------------------------------------------------------------
async def test_yes_makes_an_automation_you_can_undo(twin, db):
    await _spotify_mornings(db)
    await twin.refresh(MONDAY)
    question = (await twin.cards(MONDAY))["question"]
    assert question["noticed"] == "You usually open Spotify around 09:00 on weekdays."
    assert question["ask"] == "Want me to open Spotify for you at 09:00 on weekdays?"
    done = await twin.answer_question(question["id"], yes=True)
    assert "Open Spotify at 09:00 on weekdays" in done["message"]
    [automation] = await twin.engine.list()
    assert automation["trigger"] == {"kind": "schedule", "cron": "0 9 * * 1-5"}
    assert automation["actions"][0]["kind"] == "launch_app" and automation["actions"][0]["name"] == "Spotify"
    assert "You page" in automation["description"]
    profile = await twin.profile()
    assert [r["says"] for r in profile["rules"]] == ["Automation: “Open Spotify at 09:00 on weekdays”"]
    assert done["message"] == ("Done: I set up an automation, “Open Spotify at 09:00 on weekdays”. "
                               "You can undo it on the You page.")
    assert (await twin.cards(MONDAY))["question"] is None                       # asked once
    assert (await twin.cards(MONDAY))["cards"] == []                            # the rule does it now
    with pytest.raises(ValueError):
        await twin.answer_question(question["id"], yes=True)

    undone = await twin.undo(question["id"])
    assert undone["message"] == "Undone: that automation is deleted."
    assert await twin.engine.list() == []
    assert (await twin.profile())["rules"] == []
    assert (await twin.cards(MONDAY))["question"] is None                       # not asked again
    with pytest.raises(ValueError):
        await twin.undo(question["id"])


async def test_yes_to_a_pair_opens_the_second_app_when_the_first_opens(twin, db):
    for day in _weekdays_before(MONDAY, 5):
        await _focus(db, "steam.exe", day.replace(hour=19, minute=0), seconds=300)
        await _focus(db, "Discord.exe", day.replace(hour=19, minute=2), seconds=300)
    await twin.refresh(MONDAY)
    [pair] = await _items(twin, "app_pair")
    await twin.answer_question(pair["id"], yes=True)
    [automation] = await twin.engine.list()
    assert automation["trigger"] == {"kind": "event", "event": "app.launched"}
    assert automation["conditions"] == [{"kind": "field", "field": "app", "op": "contains", "value": "steam"}]
    assert automation["actions"][0]["name"] == "Discord" and automation["cooldown"] == 1800


async def test_a_no_is_remembered(twin, db):
    await _spotify_mornings(db)
    await twin.refresh(MONDAY)
    question = (await twin.cards(MONDAY))["question"]
    said = await twin.answer_question(question["id"], yes=False)
    assert said["message"] == "Okay, I won't ask about that again."
    await twin.refresh(MONDAY + timedelta(days=1))
    assert (await twin.cards(MONDAY + timedelta(days=1)))["question"] is None
    assert (await twin.profile())["said_no"] == 1


async def test_an_unanswered_question_leaves_the_screen_but_waits_on_the_page(twin, db):
    await _spotify_mornings(db, days=12)
    await twin.refresh(MONDAY)
    for n in range(3):
        assert (await twin.cards(MONDAY + timedelta(days=n)))["question"] is not None
    assert (await twin.cards(MONDAY + timedelta(days=3)))["question"] is None
    assert len((await twin.profile())["questions"]) == 1


async def test_shorter_answers_yes_changes_the_setting_and_undo_puts_it_back(twin, db, settings_store):
    await settings_store.set("personality", {"response_length": "balanced", "tone": "composed"})
    await _pattern(db, "shorter please", 3, {10: 3})
    await _pattern(db, "too long", 2, {11: 2})
    await twin.refresh(MONDAY)
    question = (await twin.cards(MONDAY))["question"]
    assert question["ask"] == "Want me to keep my answers short from now on?"
    await twin.answer_question(question["id"], yes=True)
    personality = await settings_store.get("personality")
    assert personality == {"response_length": "concise", "tone": "composed"}
    undone = await twin.undo(question["id"])
    assert "balanced" in undone["message"]
    assert (await settings_store.get("personality"))["response_length"] == "balanced"


async def test_undo_leaves_an_answer_length_you_changed_yourself(twin, db, settings_store):
    await settings_store.set("personality", {"response_length": "balanced"})
    await _pattern(db, "shorter please", 5, {10: 5})
    await twin.refresh(MONDAY)
    [style] = await _items(twin, "answer_style")
    await twin.answer_question(style["id"], yes=True)
    await settings_store.patch("personality", {"response_length": "detailed"})
    undone = await twin.undo(style["id"])
    assert undone["message"].startswith("You've changed the answer length yourself")
    assert (await settings_store.get("personality"))["response_length"] == "detailed"


async def test_not_asked_about_shorter_answers_when_they_already_are(twin, db, settings_store):
    await settings_store.set("personality", {"response_length": "concise"})
    await _pattern(db, "shorter please", 5, {10: 5})
    await twin.refresh(MONDAY)
    assert (await twin.cards(MONDAY))["question"] is None


# ---------------------------------------------------------------------------
# chat, routing, panels, routes
# ---------------------------------------------------------------------------
async def test_the_tools_read_and_change_the_you_page(twin, db, registry):
    from backend.ai.tools import twin_tools

    twin_tools.register(registry)
    registry.context._services["twin"] = twin
    await _spotify_mornings(db)
    for day in _weekdays_before(MONDAY, 5):
        await _focus(db, "steam.exe", day.replace(hour=19), seconds=300)
    await twin.refresh(MONDAY)

    told = await registry.dispatch("about_me", {})
    assert told.ok and "You usually open Spotify around 09:00 on weekdays." in told.message

    forgot = await registry.dispatch("change_about_me", {"action": "forget", "what": "when I open spotify in the morning around 9"})
    assert forgot.ok and "won't learn it again" in forgot.message.replace("’", "'")
    assert not any("Spotify around" in i["text"] for i in await _items(twin))

    vague = await registry.dispatch("change_about_me", {"action": "forget", "what": "pizza"})
    assert not vague.ok and "couldn't find" in vague.message

    off = await registry.dispatch("change_about_me", {"action": "stop_learning", "what": "my email"})
    assert off.ok and (await twin.settings())["learning"]["email"] is False


def test_routing_and_the_panel_name():
    from backend.ai.tools.registry import _ABOUT_ME
    from backend.ai.tools.ui_tools import which_panel

    assert _ABOUT_ME.search("what have you learned about me?")
    assert _ABOUT_ME.search("forget that I open Steam in the evening")
    assert _ABOUT_ME.search("stop learning from my email")
    assert not _ABOUT_ME.search("forget that I'm vegetarian")
    assert which_panel("the You page") == "you" and which_panel("settings for you") == "settings"


def test_the_twin_is_listed_in_help():
    from backend.services import help as help_module

    section = next(s for s in help_module.SECTIONS if s.key == "you")
    assert {line.tool for line in section.lines} >= {"about_me", "change_about_me", "open_panel"}


def test_the_routes_turn_mistakes_into_clear_answers(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import twin_routes
    from backend.api.deps import current_user

    class Twin:
        async def profile(self):
            return {"sources": [], "questions": [], "rules": []}

        async def correct(self, item_id, text):
            raise KeyError("There's no such item on the You page.")

        async def answer_question(self, item_id, yes):
            raise ValueError("That question has already been answered.")

    monkeypatch.setattr(twin_routes.container, "get", lambda name, default=None: Twin() if name == "twin" else default)
    app = FastAPI()
    app.include_router(twin_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    assert client.get("/api/twin").json()["rules"] == []
    missing = client.patch("/api/twin/items/nope", json={"text": "x"})
    assert missing.status_code == 404 and missing.json()["detail"] == "There's no such item on the You page."
    twice = client.post("/api/twin/questions/x", json={"yes": True})
    assert twice.status_code == 400


async def test_it_starts_and_stops(twin, monkeypatch):
    monkeypatch.setattr(twin_module, "FIRST_REFRESH_SECONDS", 3600)
    await twin.start()
    assert twin._task is not None
    await twin.stop()
    assert twin._task is None


async def test_what_is_learned_goes_to_a_local_model_only(twin, db, monkeypatch):
    """The owner asked for it to stay on the PC: a cloud model is never told."""
    from backend.ai import orchestrator as orchestrator_module
    from backend.ai.orchestrator import Orchestrator

    await _spotify_mornings(db)
    await twin.refresh(MONDAY)

    class Store:
        async def get(self, key, default=None):
            return default

    class Memory:
        async def context_block(self, message):
            return ""

    class Context:
        def get(self, name, default=None):
            return twin if name == "twin" else default

    class Registry:
        context = Context()

    captured = {}

    async def fake_build(**kwargs):
        captured["extra"] = kwargs.get("extra_context", "")
        return "prompt"

    monkeypatch.setattr(orchestrator_module, "build_system_prompt", fake_build)
    brain = Orchestrator.__new__(Orchestrator)
    brain.settings_store, brain.memory, brain.registry = Store(), Memory(), Registry()
    brain.settings, brain.db = None, db
    brain.awareness = brain.reasoning = brain.resolver = None

    brain._provider_order = lambda: ["ollama"]
    local: list = []
    await brain._system_prompt("hello", local_out=local)
    assert "You usually open Spotify around 09:00" in captured["extra"]
    assert any("You usually open Spotify" in block for block in local)

    brain._provider_order = lambda: ["anthropic", "ollama"]
    local = []
    await brain._system_prompt("hello", local_out=local)
    assert "Spotify" not in captured["extra"] and not any("Spotify" in block for block in local)
