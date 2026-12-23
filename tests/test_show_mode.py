"""Show mode (2.5): "I'm showing someone", and what's private is off the screen until "I'm done showing"."""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.ai.prompt import build_system_prompt
from backend.ai.tools import build_registry
from backend.ai.tools.screen_mode_tools import screen_mode_said
from backend.api import ai_routes, stage_routes, widget_routes
from backend.api.deps import current_user
from backend.automations.actions import ActionRunner
from backend.core import attention
from backend.core.events import Events, bus
from backend.security import context
from backend.services import show_mode, stage_board
from backend.services import widgets as w

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def _listen(kind, into):
    async def heard(event):
        into.append(event)

    return bus.subscribe(kind, heard)


async def _soon(seen):
    for _ in range(40):
        if seen:
            return True
        await asyncio.sleep(0.01)
    return False


class Talker:
    """The orchestrator, as far as show mode uses it: which conversation is the current one."""

    def __init__(self, db, current=None):
        self.db, self.active_conversation_id, self.made = db, current, 0

    async def recent_conversation(self):
        return None

    async def ensure_conversation(self, conversation_id=None):
        if conversation_id is None:
            self.made += 1
            conversation_id = f"conv_show{self.made}"
            await self.db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                                  (conversation_id, "New conversation", "2026-01-01", "2026-01-01"))
        return conversation_id


@pytest.fixture
def services(db, settings_store, notifications, audit, monkeypatch):
    # The owner's own screen isn't part of it: a film full screen on the PC made "you're busy" true.
    monkeypatch.setattr(attention, "fullscreen_app", lambda: "")
    monkeypatch.setattr("backend.intelligence.awareness.idle_seconds", lambda: 0.0)
    return {"db": db, "settings_store": settings_store, "notifications": notifications, "audit": audit,
            "orchestrator": Talker(db, "conv_mine")}


# -- the words -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words, on", [
    ("show mode", True), ("turn on show mode", True), ("Jarvis, I'm showing someone", True), ("I’m showing you to my friends", True),
    ("I'm going to show my mom how you work", True), ("I'm showing Jarvis to some people", True), ("guest mode", True),
    ("hide my private stuff", True), ("I'm showing you off", True),
    ("I'm done showing", False), ("done showing", False), ("I'm done showing you off", False), ("turn off show mode", False),
    ("exit show mode", False), ("show mode off", False), ("we're done showing people", False), ("show my stuff again", False),
])
def test_the_words(words, on):
    assert screen_mode_said(words) == ("show_mode", {"on": on})


@pytest.mark.parametrize("words", [
    "show me my notes", "show me the weather", "I'm showing signs of a cold", "I'm showing my age", "show my calendar", "hide the panel",
    "dark mode", "show me what's new", "show me how you work", "what's showing at the movies", "I'm showing him my homework tomorrow",
])
def test_other_things_are_left_alone(words):
    assert screen_mode_said(words) is None


# -- on and off --------------------------------------------------------------------------------------------------
async def test_a_fresh_conversation_and_the_old_one_back(services, settings_store):
    talker = services["orchestrator"]
    assert (await show_mode.turn(services, True))["changed"]
    assert show_mode.is_on(settings_store) and talker.active_conversation_id == "conv_show1"
    assert (await show_mode.turn(services, True)) == {"changed": False, "on": True}, "saying it twice changes nothing"
    # A screen that still has the old one's name goes on in the new one, and the other way round afterwards.
    assert show_mode.conversation(settings_store, "conv_mine") == "conv_show1"
    assert show_mode.conversation(settings_store, None) == "conv_show1"
    done = await show_mode.turn(services, False)
    assert done["changed"] and not show_mode.is_on(settings_store) and talker.active_conversation_id == "conv_mine"
    assert show_mode.conversation(settings_store, "conv_show1") == "conv_mine"
    assert show_mode.conversation(settings_store, "conv_other") == "conv_other"


async def test_it_is_still_on_after_a_restart(db, services):
    from backend.db.settings_store import SettingsStore

    await show_mode.turn(services, True)
    again = SettingsStore(db)
    await again.bootstrap()
    assert show_mode.is_on(again)


async def test_the_commands_that_read_private_things_say_so(services, settings_store):
    registry = build_registry(services)
    names = set(registry.tools if hasattr(registry, "tools") else registry._tools)
    missing = show_mode.READS - names
    assert not missing, f"not commands any more: {missing}"
    await show_mode.turn(services, True)
    for name, arguments in (("check_email", {}), ("recall", {"query": "Sam"}), ("recent_activity", {}), ("list_reminders", {}), ("calendar_view", {}),
                            ("find_files", {"pattern": "tax"}), ("read_file", {"path": "C:/notes.txt"}), ("chrome_tabs", {}), ("pc_clipboard", {"action": "get"})):
        result = await registry.dispatch(name, arguments)
        assert not result.ok and "I'm done showing" in result.message, name
    assert (await registry.dispatch("flip_coin_roll_dice", {"what": "coin"})).ok, "what isn't private still works"


async def test_discord_and_jarvis_by_itself_are_not_held_back(services, settings_store):
    await show_mode.turn(services, True)
    assert show_mode.refuses("check_email", settings_store)
    with context.acting_for("discord"):
        assert not show_mode.refuses("check_email", settings_store)
        assert show_mode.conversation(settings_store, "conv_dc") == "conv_dc"


# -- notifications -------------------------------------------------------------------------------------------------
async def test_everything_waits_but_a_critical_one(services, settings_store, notifications):
    async def state():
        return await attention.attention(services)

    notifications.attention, came = state, []
    off = _listen(Events.NOTIFICATION, came)
    await show_mode.turn(services, True)
    for title, source, priority in (("New mail", "email", "normal"), ("Reminder", "reminder", "high"), ("Timer", "timer", "high")):
        await notifications.create(title=title, body="", source=source, priority=priority)
    await notifications.create(title="Somebody tried to sign in", body="", source="security", priority="critical")
    assert await _soon(came) and [event.data["title"] for event in came] == ["Somebody tried to sign in"]
    done = await show_mode.turn(services, False)
    assert done["waited"] == 3
    await asyncio.sleep(0.05)
    off()
    assert [event.data["title"] for event in came[1:]] == ["New mail", "Reminder", "Timer"]


async def test_a_timer_is_not_read_out_to_them(services, settings_store, notifications):
    runner, said = ActionRunner({"notifications": notifications, "settings_store": settings_store}), []
    off = _listen(Events.SPEAKING_START, said)
    action = {"kind": "notify", "title": "Timer finished: Pasta", "body": "", "speak": True}
    try:
        await show_mode.turn(services, True)
        await runner.run(dict(action))
        await asyncio.sleep(0.05)
        assert not said
        await show_mode.turn(services, False)
        await runner.run(dict(action))
        assert await _soon(said)
    finally:
        off()


# -- the screen -----------------------------------------------------------------------------------------------------
@pytest.fixture
async def page(services, settings_store, db, monkeypatch):
    services = {**services, "widgets": w.Widgets(db)}
    app = FastAPI()
    for routes in (widget_routes, stage_routes, ai_routes):
        monkeypatch.setattr(routes.container, "get", lambda name: services.get(name))
        app.include_router(routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(client=client, services=services)


async def test_only_the_safe_widgets_and_no_earlier_messages(page):
    shelf = page.services["widgets"]
    for kind in ("clock", "event", "weather", "note"):
        await shelf.add(kind)
    await show_mode.turn(page.services, True)
    got = (await page.client.get("/api/widgets")).json()
    assert {x["kind"] for x in got["widgets"]} == {"clock", "weather"} and got["removed"] == []
    assert {k["kind"] for k in got["kinds"]} == set(show_mode.SAFE_WIDGETS) & set(w.offered())
    said = (await page.client.get("/api/ai/timeline")).json()
    assert said == {"messages": [], "more": False, "current": "conv_show1"}
    await show_mode.turn(page.services, False)
    got = (await page.client.get("/api/widgets")).json()
    assert {x["kind"] for x in got["widgets"]} == {"clock", "event", "weather", "note"}


async def test_the_results_from_before_are_off_the_screen(page, monkeypatch):
    old = {"id": "b1", "made_at": "2026-01-01T00:00:00+00:00", "panels": [{}]}
    monkeypatch.setattr(stage_board, "last", lambda: old)
    await show_mode.turn(page.services, True)
    assert (await page.client.get("/api/stage")).json()["board"] is None
    monkeypatch.setattr(stage_board, "last", lambda: {**old, "made_at": "2099-01-01T00:00:00+00:00"})
    assert (await page.client.get("/api/stage")).json()["board"], "one made while showing is fine"
    monkeypatch.setattr(stage_board, "last", lambda: old)
    await show_mode.turn(page.services, False)
    assert (await page.client.get("/api/stage")).json()["board"]


async def test_the_ai_is_not_told_what_is_private(settings, settings_store, db, services):
    await db.execute("INSERT INTO calendar_events (id, title, start_at, end_at, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                     ("e1", "Dentist", "2099-01-01T10:00:00+00:00", "2099-01-01T11:00:00+00:00", "2026-01-01", "2026-01-01"))
    ask = lambda: build_system_prompt(settings=settings, personality={}, memory_block="", registry=build_registry({}), db=db,
                                      settings_store=settings_store)
    assert "Dentist" in await ask()
    await show_mode.turn(services, True)
    assert "Dentist" not in await ask()


def test_both_halves_have_the_same_list():
    source = (FRONTEND / "src" / "lib" / "showing.ts").read_text(encoding="utf-8")
    listed = re.search(r"HIDDEN_PANELS[^=]*= \[(.*?)\]", source, re.S).group(1)
    assert set(re.findall(r"'(\w+)'", listed)) == show_mode.HIDDEN_PANELS
    panels = (FRONTEND / "src" / "components" / "Panels.tsx").read_text(encoding="utf-8")
    for name in show_mode.HIDDEN_PANELS:
        assert re.search(rf"^\s+{name}: <", panels, re.M), f"{name} isn't a panel"


async def test_opening_a_private_page_says_why_not(services, settings_store):
    registry, opened = build_registry({**services, "hub": None}), []
    off = _listen("ui.open_panel", opened)
    try:
        await show_mode.turn(services, True)
        assert "I'm done showing" in (await registry.dispatch("open_panel", {"panel": "email"})).message
        assert not opened
        assert (await registry.dispatch("open_panel", {"panel": "settings"})).ok and await _soon(opened)
    finally:
        off()


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(), reason="needs node and an installed frontend")
def test_what_stays_on_the_screen(tmp_path):
    out = tmp_path / "showing.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/showing.ts", "--bundle", "--platform=node", "--format=cjs", f"--outfile={out}"],
                           cwd=FRONTEND, capture_output=True, text=True, shell=shutil.which("npx.cmd") is not None)
    assert built.returncode == 0, built.stdout + built.stderr
    done = subprocess.run(["node", "src/lib/showing.test.cjs", str(out)], cwd=FRONTEND, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
