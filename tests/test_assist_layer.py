"""The assistant layer: using other apps, screen watching, pictures by look,
the knowledge graph, research watches, the API hub, automations from a
sentence, context-aware notifications, the doctor, browsing, and handoff."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools.app_tools import app_said
from backend.ai.tools.browser_tools import browser_said
from backend.ai.tools.builder_tools import automation_said
from backend.ai.tools.knowledge_tools import knowledge_said
from backend.ai.tools.screen_tools import screen_said
from backend.ai.tools.system_extra_tools import system_said
from backend.systemmon.uia import (Control, Window, best_match, parse_keys, pick_window, risky_target,
                                   summarise)


# -- using other apps: picking things by name ----------------------------------

def test_windows_and_controls_are_found_by_what_people_call_them():
    windows = [Window(1, "WHAT-I-DID.md - Notepad", "Notepad", 10),
               Window(2, "Budget 2026.xlsx - Excel", "EXCEL", 11),
               Window(3, "Spotify Premium", "Spotify", 12)]
    assert pick_window("notepad", windows).handle == 1
    assert pick_window("the excel window", windows).handle == 2
    assert pick_window("budget", windows).handle == 2
    assert pick_window("spotify", windows).handle == 3
    assert pick_window("photoshop", windows) is None

    controls = [Control("Save (Ctrl+S)", 50000), Control("Save As…", 50011), Control("Saved", 50020)]
    assert best_match("save", controls, lambda c: c.name).name == "Save (Ctrl+S)"
    assert best_match("save as", controls, lambda c: c.name).name == "Save As…"
    assert best_match("delete", controls, lambda c: c.name) is None


def test_keys_and_risky_targets():
    assert parse_keys("Ctrl + S") == ["ctrl", "s"]
    assert parse_keys("ctrl shift esc") == ["ctrl", "shift", "esc"]
    for name in ("Send", "Delete everything", "Buy now", "Place order", "Sign out", "OK", "Don't save"):
        assert risky_target(name), name
    for name in ("Play", "Next tab", "Bold", "Say hello", "Settings"):
        assert not risky_target(name), name


def test_a_window_is_described_without_its_passwords():
    seen = summarise([Control("Name", 50004, value="Sam"), Control("Password", 50004, password=True),
                      Control("Say hello", 50000), Control("Delete", 50000, enabled=False),
                      Control("nothing pressed yet", 50020)])
    assert {"field": "Name", "kind": "text field", "value": "Sam"} in seen["fields"]
    assert any(f["value"] == "(password, not read)" for f in seen["fields"])
    assert "Say hello (button)" in seen["can_press"] and "Delete (button) [disabled]" in seen["can_press"]
    assert "nothing pressed yet" in seen["text"]


def test_app_phrases():
    assert app_said("click Save in Notepad") == ("app_click", {"app": "Notepad", "target": "Save"})
    assert app_said("press the Play button in Spotify") == ("app_click", {"app": "Spotify", "target": "Play"})
    assert app_said("type hello there into notepad") == ("app_type", {"app": "notepad", "text": "hello there"})
    assert app_said("press ctrl+s in Notepad") == ("app_keys", {"app": "Notepad", "keys": "ctrl+s"})
    assert app_said("what's in my Notepad window?") == ("app_read", {"app": "Notepad"})
    assert app_said("copy the selection from Chrome into Word") == (
        "app_copy_between", {"from_app": "Chrome", "to_app": "Word", "what": "the selection"})
    assert app_said("what windows are open?") == ("app_windows", {})
    assert app_said("what's the weather like?") is None


async def test_app_phrases_only_claim_real_windows():
    from backend.ai.tools.assist_phrases import assist_said

    class Apps:
        def available(self):
            return {"ok": True}

        async def find_window(self, name):
            return Window(1, "Untitled - Notepad", "Notepad", 1) if "notepad" in name.lower() else None

    context = SimpleNamespace(get=lambda name, default=None: Apps() if name == "apps_ui" else default)
    assert (await assist_said("type hi into Notepad", context))[0] == "app_type"
    # "type a poem in French" is a request for a poem, not for an app called French.
    assert await assist_said("type a poem in French", context) is None


async def test_a_risky_click_asks_and_does_nothing_without_a_yes(registry, permissions):
    from backend.ai.tools import app_tools

    pressed = []

    class Apps:
        def available(self):
            return {"ok": True}

        async def find_window(self, name):
            return Window(1, "Mail", "outlook", 1)

        async def windows(self):
            return []

        async def _run(self, fn, *args):
            return fn(*args)

        def _find(self, window, target, kinds):
            return Control("Send", 50000)

        def _press(self, window, control):
            pressed.append(control.name)
            return "pressed"

    class No:
        async def request(self, **kw):
            return False

    app_tools.register(registry)
    await permissions.set("apps.control", True)
    registry.context._services.update(apps_ui=Apps(), confirmations=No())
    result = await registry.dispatch("app_click", {"app": "outlook", "target": "send"})
    assert not result.ok and "didn't press" in result.message and pressed == []


# -- screen watching ----------------------------------------------------------------

def test_screen_watching_skips_private_windows_and_spots_errors():
    from backend.intelligence.screenwatch import errors_in, new_lines, picture_changed, private

    assert private("1Password", "Vault") and private("chrome", "Sign in - Google Accounts")
    assert private("msedge", "New InPrivate tab") and not private("Code", "main.py - Visual Studio Code")
    assert new_lines("a\nb", "a\nb\nError: file not found") == ["Error: file not found"]
    assert errors_in(["Error: file not found", "all good"]) == ["Error: file not found"]
    assert errors_in([], "Program not responding") == ["Program not responding"]
    assert picture_changed(None, [1, 2]) and not picture_changed([10] * 4, [12] * 4)
    assert picture_changed([0] * 4, [200] * 4)


async def test_screen_watch_notes_changes_and_errors(db, settings, settings_store, activity):
    from backend.core.events import bus
    from backend.intelligence.screenwatch import ScreenWatch

    texts = iter(["Build started", "Build started\nerror CS1002: ; expected", "Build started\nerror CS1002: ; expected"])

    class Apps:
        async def foreground(self):
            return Window(1, "Program.cs - Visual Studio", "devenv", 1)

        async def text_of(self, window):
            return next(texts)

    seen = []

    async def heard(event):
        seen.append(event.data)

    off = bus.subscribe("screen.error", heard)
    watch = ScreenWatch(db, settings, settings_store, activity, vision=None, apps_ui=Apps())
    first = await watch.tick()
    second = await watch.tick()
    third = await watch.tick()
    await asyncio.sleep(0.05)
    off()
    assert first["kind"] == "change" and second["kind"] == "error" and third is None
    assert "CS1002" in second["text"]
    assert seen and "CS1002" in seen[0]["error"]
    moments = await watch.recent(5)
    assert [m["kind"] for m in moments] == ["change", "error"]
    assert await watch.forget() == 2


def test_screen_phrases():
    assert screen_said("watch my screen") == ("watch_screen", {"on": True})
    assert screen_said("stop watching my screen") == ("watch_screen", {"on": False})
    assert screen_said("what was that error?")[0] == "screen_recap"
    assert screen_said("what was I reading 10 minutes ago?")[1]["minutes"] == 15
    assert screen_said("index my pictures") == ("index_pictures", {"folder": ""})
    assert screen_said("stop indexing my pictures") == ("index_pictures", {"stop": True})
    assert screen_said("find the screenshot with the blue error box") == (
        "find_picture", {"description": "screenshot with the blue error box"})


# -- pictures by look ------------------------------------------------------------------

def test_picture_descriptions_are_split_and_scored():
    from backend.intelligence.picture_index import colour_names, score, split_answer, words_of

    caption, text = split_answer("A screenshot of a settings window with a blue error dialog.\nTEXT: Access denied")
    assert caption.startswith("A screenshot") and text == "Access denied"
    assert split_answer("A dog on a beach.\nTEXT: none") == ("A dog on a beach.", "")
    assert colour_names([(900, (20, 60, 220)), (100, (250, 250, 250))]) == ["blue", "white"]
    row = {"caption": caption, "text": text, "path": "C:/x/Screenshot 2026.png", "folder": "C:/x/Screenshots",
           "colours": "blue,grey"}
    words = words_of("the screenshot with the blue error box")
    assert score(row, words) > score({"caption": "A dog on a beach", "text": "", "path": "dog.jpg",
                                      "folder": "C:/x/Pictures", "colours": "yellow"}, words)


async def test_pictures_are_found_by_description(db, settings_store, activity, tmp_path):
    from PIL import Image

    from backend.intelligence.picture_index import PictureIndex

    shot = tmp_path / "shot.png"
    Image.new("RGB", (400, 300), (30, 80, 230)).save(shot)

    class Vision:
        async def describe_locally(self, prompt, path=None, **kw):
            return "A screenshot of an app showing a blue error box.\nTEXT: Error 404"

    index = PictureIndex(db, settings_store, activity, Vision())
    row = await index.index_one(shot, shot.stat().st_mtime, shot.stat().st_size)
    assert row["caption"].startswith("A screenshot") and "blue" in row["colours"]
    found = await index.search("the blue error screenshot")
    assert found and found[0]["path"] == str(shot)
    assert await index.search("a cat in the snow") == []
    assert not list(tmp_path.glob("*_small*")), "nothing written next to the owner's pictures"


# -- the knowledge graph ------------------------------------------------------------------

async def test_the_graph_joins_what_jarvis_keeps(db, settings):
    from backend.ai.memory import MemoryStore
    from backend.intelligence.graph import KnowledgeGraph, describe_about

    (settings.DATA_DIR / "projects" / "board-game-app-20261127-1750").mkdir(parents=True)
    memory = MemoryStore(db)
    await memory.remember("Brightwater is the owner's wallpaper brand, sold on Web Shop.", "project")

    class Model:
        async def ask(self, prompt, purpose="fast"):
            return json.dumps({"things": [{"name": "Brightwater", "kind": "brand"},
                                          {"name": "Web Shop", "kind": "company"},
                                          {"name": "Atlantis", "kind": "place"}],
                               "links": [{"from": "Brightwater", "relation": "sold on", "to": "Web Shop"}]})

    graph = KnowledgeGraph(db, settings, Model())
    counts = await graph.rebuild()
    assert counts["memories"] == 1 and counts["projects"] == 1
    found = await graph.about("Brightwater")
    assert found["node"]["kind"] == "project"
    assert any(l["relation"] == "sold on" and l["name"] == "Web Shop" for l in found["links"])
    assert await graph.find("Atlantis") == [], "a name the note doesn't contain isn't added"

    await graph.say_link("Sam", "works on", "board game app")
    sam = await graph.about("Sam")
    assert sam["node"]["kind"] == "person" and "works on **board game app**" in describe_about(sam)
    again = await graph.rebuild()
    assert again["memories"] == 0, "an unchanged memory isn't read again"


def test_knowledge_phrases():
    assert knowledge_said("what do you know about Sam?") == ("knowledge_about", {"name": "Sam"})
    assert knowledge_said("Sam works on the board game app") == (
        "link_things", {"thing": "Sam", "relation": "works on", "other": "board game app"})
    assert knowledge_said("remember that Alex is my brother")[0] == "link_things"
    assert knowledge_said("Python is my favourite language") is None
    assert knowledge_said("who is winning the game?") is None
    assert knowledge_said("what do you know about the weather") is None


# -- research on a schedule ------------------------------------------------------------------

async def test_watched_research_reports_only_what_changed(db, scheduler):
    from backend.intelligence.research_watch import ResearchWatches

    class Model:
        answer = "- A new emulator, Kenji-NX, released version 2.0 (source: example.com)"

        async def ask(self, prompt, purpose="fast"):
            assert "EARLIER REPORT" in prompt and "NEW REPORT" in prompt
            return self.answer

    model = Model()
    watches = ResearchWatches(db, scheduler, model)
    watch = await watches.create("Switch 2 emulators for Android", "every Monday at 9am")
    schedule = await scheduler.get(watch["schedule_id"])
    assert schedule["action"]["params"]["watch_id"] == watch["id"]
    assert schedule["action"]["type"] == "long_research"

    first = await watches.finished(watch["id"], "Report one.", [])
    assert "first report" in first and "Report one." in first
    second = await watches.finished(watch["id"], "Report two.", [{"url": "https://example.com", "title": "Ex"}])
    assert "what's new since" in second and "Kenji-NX" in second and "example.com" in second
    model.answer = "NO CHANGE"
    third = await watches.finished(watch["id"], "Report three.", [])
    assert "nothing meaningful has changed" in third

    with pytest.raises(ValueError):
        await watches.create("AI news", "every 10 minutes")
    assert (await watches.find("switch emulators"))["id"] == watch["id"]
    await watches.stop(watch["id"])
    assert await watches.list() == []


def test_watch_phrases():
    assert knowledge_said("research AI news every Monday at 9 and tell me what changed") == (
        "watch_topic", {"topic": "AI news", "when": "every Monday at 9"})
    assert knowledge_said("stop watching AI news") == ("stop_research_watch", {"topic": "AI news"})
    assert knowledge_said("stop watching my screen") is None
    assert knowledge_said("research switch 2 emulators for android") is None


# -- the API hub -------------------------------------------------------------------------------

@pytest.mark.windows                    # kept with Windows' own encryption (DPAPI)
def test_api_keys_are_sealed_and_never_shown(tmp_path):
    from backend.integrations.api_hub import ApiHub, safe_url

    hub = ApiHub(tmp_path)
    added = hub.add("Weather", "https://api.example.com/v1", "header", "secret-key-123", "X-API-Key", "forecasts")
    assert added["has_key"] and "secret" not in added
    assert "secret-key-123" not in (tmp_path / "apis.json").read_text(encoding="utf-8")
    request = hub.build(hub.get("my weather api"), "/forecast", params={"city": "Denver"})
    assert request["url"] == "https://api.example.com/v1/forecast"
    assert request["headers"]["X-API-Key"] == "secret-key-123" and request["params"] == {"city": "Denver"}
    for bad in ("https://evil.example.org/x", "//evil.example.org", "/../../admin"):
        with pytest.raises(ValueError):
            safe_url("https://api.example.com/v1", bad)
    with pytest.raises(ValueError):
        hub.add("Plain", "http://api.example.com", "bearer", "k")       # a key over http
    assert hub.remove("Weather") and hub.all() == []


async def test_changing_things_through_an_api_asks_first(registry, permissions, tmp_path):
    from backend.ai.tools import knowledge_tools
    from backend.integrations.api_hub import ApiHub

    hub = ApiHub(tmp_path)
    hub.add("Notes", "https://notes.example.com/api", "bearer", "k")
    called = []

    async def call(*args, **kw):
        called.append(args)
        return {"api": "Notes", "method": "POST", "path": "/notes", "status": 201, "ok": True, "json": {}, "text": ""}

    hub.call = call

    class No:
        async def request(self, **kw):
            return False

    knowledge_tools.register(registry)
    await permissions.set("api.hub", True)
    registry.context._services.update(api_hub=hub, confirmations=No())
    result = await registry.dispatch("change_with_api", {"api": "Notes", "path": "/notes", "method": "POST",
                                                         "body": {"text": "hi"}})
    assert not result.ok and called == []


# -- automations from a sentence ------------------------------------------------------------------

def test_sentences_become_automations():
    from backend.automations.builder import parse

    plan = parse("when I open Spotify, set the volume to 30%")
    assert plan.kind == "automation" and plan.trigger == {"kind": "event", "event": "app.launched"}
    assert plan.conditions[0]["value"] == "spotify"
    assert plan.actions[0] == {"kind": "run_tool", "tool": "volume_control", "arguments": {"action": "set", "amount": 30}}
    assert plan.says == "When Spotify opens → set the volume to 30%"

    assert parse("whenever I start playing a game, switch to gaming mode").actions[0] == {"kind": "set_mode", "mode": "gaming"}
    assert parse("when the internet drops, tell me").actions[0]["body"] == "When the internet drops."
    cpu = parse("when my CPU goes over 90%, tell me what's using it")
    assert cpu.trigger == {"kind": "metric", "metric": "cpu", "op": "above", "value": 90}
    assert cpu.actions[0] == {"kind": "command", "text": "tell me what's using it"}
    timed = parse("make an automation: every weekday at 8, tell me the weather")
    assert timed.kind == "schedule" and timed.schedule["kind"] == "cron"
    assert parse("when pigs fly, sing") is None
    assert automation_said("when I open Spotify, set the volume to 30%")[0] == "build_automation"
    assert automation_said("every weekday at 7:30 tell me to stretch") is None, "reminders stay reminders"


async def test_a_built_automation_is_saved_after_a_yes(registry, automations, scheduler, confirmations):
    from backend.ai.tools import builder_tools

    builder_tools.register(registry)
    registry.context._services.update(automations=automations, scheduler=scheduler)
    task = asyncio.create_task(registry.dispatch("build_automation",
                                                 {"description": "when I open Spotify, set the volume to 30%"}))
    for _ in range(50):
        await asyncio.sleep(0.02)
        pending = await confirmations.pending()
        if pending:
            break
    assert "When Spotify opens → set the volume to 30%" in pending[0]["summary"]
    await confirmations.resolve(pending[0]["id"], True)
    result = await task
    assert result.ok and (await automations.list())[0]["name"].startswith("When Spotify opens")


# -- notifications that wait while the owner is busy ------------------------------------------------

async def test_routine_notifications_wait_for_a_game_to_end(notifications):
    from backend.core.events import bus

    state = {"busy": "playing Elden Ring"}

    async def attention():
        return dict(state)

    notifications.attention = attention
    published, caught_up = [], []

    async def on_new(event):
        published.append(event.data["title"])

    async def on_caught_up(event):
        caught_up.append(event.data)

    off = [bus.subscribe("notification.new", on_new), bus.subscribe("notifications.caught_up", on_caught_up)]
    held = await notifications.create("Backup finished", priority="normal", source="maintenance")
    await notifications.create("Reminder", "Call Dad", priority="normal", source="reminder")
    await notifications.create("Disk almost full", priority="critical")
    await asyncio.sleep(0.05)
    assert held["held"] == "playing Elden Ring"
    assert "Backup finished" not in published and {"Reminder", "Disk almost full"} <= set(published)
    assert await notifications.release_held() is None, "still playing"
    state["busy"] = ""
    digest = await notifications.release_held()
    await asyncio.sleep(0.05)
    for unsubscribe in off:
        unsubscribe()
    assert digest["count"] == 1 and "Backup finished" in published and caught_up


# -- the doctor ----------------------------------------------------------------------------------

async def test_the_doctor_finds_a_missing_model_and_reconnects_discord(db, settings, monkeypatch):
    from backend.systemmon.doctor import Doctor, describe

    class Ollama:
        async def available(self):
            return True

        async def models(self):
            return ["qwen2.5:latest", "gemma3:latest"]

        async def vision_model(self):
            return "gemma3:latest"

    class Bridge:
        connected = False

        async def status(self):
            return {"token_saved": True, "enabled": True, "connected": self.connected, "owners": [{"id": "1"}],
                    "allowed": True, "error": ""}

        async def restart(self):
            self.connected = True

        async def config(self):
            return {"token": ""}

    monkeypatch.setenv("JARVIS_OLLAMA_CODING", "qwen2.5-coder:14b")
    real_sleep = asyncio.sleep

    async def no_wait(seconds):
        await real_sleep(0)

    monkeypatch.setattr("backend.systemmon.doctor.asyncio.sleep", no_wait)
    doctor = Doctor({"orchestrator": SimpleNamespace(providers={"ollama": Ollama()}), "discord": Bridge(),
                     "db": db}, settings)
    report = await doctor.examine()
    problems = {f["area"]: f for f in report["findings"]}
    assert "qwen2.5-coder:14b" in problems["local AI"]["problem"] and "ollama pull" in problems["local AI"]["fix"]
    assert problems["Discord"]["repaired"] == "Reconnected the Discord bot."
    text = describe(report)
    assert "Fix:" in text and "🔧" in text


def test_system_phrases():
    assert system_said("run diagnostics") == ("run_diagnostics", {})
    assert system_said("is everything working?") == ("run_diagnostics", {})
    assert system_said("which models do you use?") == ("local_models", {})
    assert system_said("use qwen2.5-coder:14b for coding") == (     # the whole coding job (model_switcher.py)
        "switch_model", {"role": "coding", "model": "qwen2.5-coder:14b"})
    assert system_said("use gemma3 for pictures") == ("use_model", {"purpose": "vision", "model": "gemma3"})
    assert system_said("set up https for my phone") == ("phone_https", {})


# -- browsing --------------------------------------------------------------------------------------

def test_browser_phrases_and_addresses():
    from backend.integrations.own_browser import address_of

    assert address_of("bbc.co.uk") == "https://bbc.co.uk"
    assert address_of("localhost:5173") == "http://localhost:5173"
    assert address_of("my mum") is None
    assert browser_said("open bbc.co.uk in your browser") == ("browser_open", {"address": "bbc.co.uk"})
    assert browser_said("search for cheap flights to Denver in your browser") == (
        "browser_open", {"address": "", "search": "cheap flights to Denver"})
    assert browser_said("click Sign up on the page") == ("browser_click", {"target": "Sign up"})
    assert browser_said("type Denver in the search box on the page") == (
        "browser_type", {"text": "Denver", "field": "search", "submit": False})
    assert browser_said("summarise this tab")[0] == "chrome_current_tab"
    assert browser_said("what did I select?")[0] == "chrome_selection"
    assert browser_said("open github.com in Chrome") == ("chrome_open", {"address": "github.com"})
    assert browser_said("pair the Chrome extension") == ("pair_chrome_extension", {})
    assert browser_said("open Spotify") is None


def test_the_extension_pairs_only_from_an_extension(tmp_path):
    from backend.integrations.browser_extension import BrowserExtension

    extension = BrowserExtension(tmp_path)
    code = extension.start_pairing()
    with pytest.raises(PermissionError):
        extension.pair(code, "https://evil.example.org")            # a web page posing as it
    with pytest.raises(PermissionError):
        extension.pair("000000" if code != "000000" else "111111", "chrome-extension://abc")
    token = extension.pair(code, "chrome-extension://abc")
    assert extension.check(token, "chrome-extension://abc")
    assert not extension.check(token, "chrome-extension://other")
    assert not extension.check("guess", "chrome-extension://abc")
    assert token not in (tmp_path / "extension.json").read_text(encoding="utf-8")
    with pytest.raises(PermissionError):
        extension.pair(code, "chrome-extension://abc")              # a code works once


async def test_asking_the_extension_round_trips():
    from backend.integrations.browser_extension import BrowserExtension

    class Socket:
        def __init__(self):
            self.inbox = asyncio.Queue()
            self.sent = []

        async def send_text(self, text):
            message = json.loads(text)
            self.sent.append(message)
            if "op" in message:
                await self.inbox.put(json.dumps({"id": message["id"], "ok": True,
                                                 "data": {"url": "https://x.org", "title": "X", "text": "hello"}}))

        async def receive_text(self):
            return await self.inbox.get()

        async def close(self):
            pass

    extension = BrowserExtension(Path("."))
    socket = Socket()
    serving = asyncio.create_task(extension.serve(socket, "Chrome/131"))
    await asyncio.sleep(0)
    answer = await extension.ask("page_text")
    serving.cancel()
    assert answer["text"] == "hello" and socket.sent[0]["op"] == "page_text"


# -- handing a conversation between devices -----------------------------------------------------------

async def test_continue_on_phone_calls_with_this_conversation(registry, permissions):
    from backend.ai.tools import knowledge_tools
    from backend.core import permissions as gate

    made = []

    class Calls:
        active = False

        async def call(self, say="", conversation_id=None):
            made.append(conversation_id)
            return "Calling you on Discord."

    knowledge_tools.register(registry)
    registry.context._services.update(discord=SimpleNamespace(calls=Calls()))
    if not gate.ALL_GRANTED:
        # Discord is off until the owner turns it on: no call is made.
        refused = await registry.dispatch("continue_on_phone", {}, conversation_id="conv_1")
        assert not refused.ok and not made
    await permissions.set("discord.chat", True)
    result = await registry.dispatch("continue_on_phone", {}, conversation_id="conv_1")
    assert result.ok and made == ["conv_1"]
    assert knowledge_said("continue this on my phone") == ("continue_on_phone", {})
    assert knowledge_said("continue on my computer") == ("continue_on_computer", {})


async def test_continue_on_computer_hands_the_call_back(registry):
    from backend.ai.tools import knowledge_tools
    from backend.core.events import bus

    class Calls:
        active = True
        last_conversation = "conv_call"
        conversation = None
        said = []
        hung = False

        async def speak(self, text):
            self.said.append(text)

        async def hang_up(self, why=""):
            self.hung = True

    calls = Calls()
    orchestrator = SimpleNamespace(active_conversation_id=None)
    seen = []

    async def handed(event):
        seen.append(event.data)

    off = bus.subscribe("conversation.handoff", handed)
    knowledge_tools.register(registry)
    registry.context._services.update(discord=SimpleNamespace(calls=calls), orchestrator=orchestrator)
    result = await registry.dispatch("continue_on_computer", {}, conversation_id="conv_dm")
    await asyncio.sleep(0.05)
    off()
    assert result.ok and calls.hung and orchestrator.active_conversation_id == "conv_call"
    assert seen and seen[0]["conversation_id"] == "conv_call" and seen[0]["listen"]


# -- projects: helper agents and a project log -------------------------------------------------------

def test_projects_use_helper_agents_and_keep_a_log(tmp_path):
    from backend.autonomy import claude_code as cc
    from backend.tasks.handlers.project import log_project

    assert "Agent" in cc.ALLOWED_TOOLS and "helper agents" in cc.SYSTEM and "CHANGELOG.md" in cc.SYSTEM
    said = cc.describe({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Agent", "input": {"description": "Build the board UI"}}]}})
    assert said == "Helper agent working on: Build the board UI"
    log = log_project(tmp_path, "build a game", {"engine": "claude-code", "minutes": 7.1, "passes": 2,
                                                 "files": [str(tmp_path / "index.html")], "report": "Built it."})
    log_project(tmp_path, "add sound", {"engine": "local", "files": [], "report": ""})
    text = log.read_text(encoding="utf-8")
    assert text.startswith("# Project log") and "build a game" in text and "index.html" in text
    assert "Claude Code in 7.1 min, 2 passes" in text and "add sound" in text and "the local coder" in text


# -- workflow learning ------------------------------------------------------------------------------

async def test_a_repeated_routine_after_opening_an_app_is_offered_as_an_automation(db, settings_store, activity):
    from backend.intelligence.patterns import PatternLearner

    patterns = PatternLearner(db, settings_store, activity)
    flows = {"spotify||set volume #": {"app": "Spotify", "text": "set the volume to 30%", "count": 4,
                                       "days": ["2026-11-25", "2026-11-26", "2026-11-27"]}}
    await settings_store.set("workflows", flows)
    found = await patterns.workflows()
    assert found and found[0]["automation"] == "when I open Spotify, set the volume to 30%"
    from backend.automations.builder import parse

    assert parse(found[0]["automation"]) is not None, "what's offered is something the builder can make"


def test_the_extension_can_ask_to_connect_and_the_owner_decides(tmp_path):
    from backend.integrations.browser_extension import BrowserExtension

    extension = BrowserExtension(tmp_path)
    with pytest.raises(PermissionError):
        extension.ask_to_pair("https://evil.example.org")          # a web page can't ask
    asked = extension.ask_to_pair("chrome-extension://abc", "Chrome")
    assert asked["new"] and extension.ask_to_pair("chrome-extension://abc")["new"] is False
    assert extension.collect(asked["request_id"], "chrome-extension://abc") == {"status": "waiting"}
    assert extension.collect(asked["request_id"], "chrome-extension://other") == {"status": "unknown"}
    extension.decide(asked["request_id"], True)
    got = extension.collect(asked["request_id"], "chrome-extension://abc")
    assert got["status"] == "approved" and extension.check(got["token"], "chrome-extension://abc")
    assert "token" not in extension.collect(asked["request_id"], "chrome-extension://abc"), "handed over once"
    refused = extension.ask_to_pair("chrome-extension://abc")
    extension.decide(refused["request_id"], False)
    assert extension.collect(refused["request_id"], "chrome-extension://abc") == {"status": "denied"}
