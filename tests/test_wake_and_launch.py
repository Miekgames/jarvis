""""Wake up, Jarvis", JARVIS.exe, and closing JARVIS (2.4).

From the owner: JARVIS should be an .exe, and "wake up, Jarvis" or "Jarvis, wake up" should open it. No test here uses
the microphone, the screen, a browser, the Startup folder or a running JARVIS: each of those is replaced.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from backend.ai.tools import build_registry
from backend.ai.tools.launcher_tools import launcher_said
from backend.ai.tools.registry import MOMENTS, ToolContext, ToolRegistry, fail, ok
from backend.api import launcher_routes
from backend.api.deps import current_user
from backend.core.events import Events, bus
from backend.core.ws import Connection, hub
from backend.services import launcher as lm
from backend.voice import hotword as hw
from backend.voice import wake_listener as wl
from backend.voice.wake_phrase import CANDIDATE, NAME_HEARD, is_wake_phrase

ROOT = Path(__file__).resolve().parents[1]


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"jarvis_{name}_under_test", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# -- the phrase ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said", [
    "Wake up, Jarvis", "Jarvis, wake up", "wake up jarvis", "Wake up. Jarvis!", "Jarvis. Wake up.", "Hey Jarvis, wake up!",
    "Okay, wake up, Jarvis.", "Please wake up, Jarvis", "Wake up please, Jarvis", "Jarvis, wake up now",
    "Wakeup, Jarvis", "Wake up, Travis.", "Jarvis, please wake up.", "So anyway. Wake up, Jarvis."])
def test_what_opens_it(said):
    assert is_wake_phrase(said)


@pytest.mark.parametrize("said", [
    "", "Jarvis", "Hey Jarvis", "Hey Jarvis, what's the time?", "I had to wake up Jarvis at six", "wake up", "Wake up, Dad",
    "Wake up, Jarvis was saying, or we'll be late", "Jarvis, wake me up at seven", "Jarvis, wake up the living room lights",
    "Don't wake up Jarvis", "Jarvis is a name from a movie", "When do you wake up, James?", "Did Jarvis wake up?"])
def test_what_does_not(said):
    assert not is_wake_phrase(said)


def test_whisper_may_leave_the_name_out_only_when_the_name_was_certainly_heard():
    assert is_wake_phrase("Wake up.", 0.9) and is_wake_phrase("Wake up!", NAME_HEARD)
    assert not is_wake_phrase("Wake up.", 0.2)
    assert not is_wake_phrase("Wake up the kids.", 0.9)


# -- the listener, while JARVIS is closed ------------------------------------------------------------------------------
class _Ears:
    """Scores and words from a script, and a microphone that is really silence."""

    def __init__(self, scores, words):
        self.scores, self.said, self.looked, self.forgot = iter(scores), words, 0, 0
        self.open = False

    def score(self, _frame):
        return next(self.scores, 0.0)

    def forget(self):
        self.forgot += 1

    def words(self, samples):
        self.looked += 1
        assert len(samples) <= 4 * wl.SAMPLE_RATE                # a few seconds, never more
        return self.said

    def microphone(self):
        ears = self

        class Stream:
            def __enter__(self):
                ears.open = True
                return self

            def __exit__(self, *_):
                ears.open = False

            def read(self, count):
                time.sleep(0.0005)
                return np.zeros((count, 1), np.int16), False
        return Stream()


@pytest.fixture
def listening(tmp_path, monkeypatch):
    monkeypatch.setattr(wl, "OPEN_MIC_AGAIN_S", 0.01)
    path = tmp_path / "wake_listener.json"

    def make(scores=(), words="Wake up, Jarvis.", up=lambda: False, busy=lambda: False, **config):
        path.write_text(json.dumps({"on": True, "port": 8123, **config}), encoding="utf-8")
        ears, opened = _Ears(scores, words), []
        listener = wl.Listener(path, ears=lambda _c: ears, is_up=lambda port: bool(opened) or up(), busy=busy,
                               launch=opened.append, look_every=0.01)
        return SimpleNamespace(listener=listener, ears=ears, opened=opened, path=path,
                               status=lambda: json.loads(listener.status_path.read_text(encoding="utf-8")))
    return make


def _turn_off_after(path, seconds):
    threading.Timer(seconds, lambda: path.write_text(json.dumps({"on": False}), encoding="utf-8")).start()


def _no_microphone(why):
    def ears(_config):
        raise AssertionError(f"the microphone was opened: {why}")
    return ears


def test_the_phrase_opens_jarvis_once(listening):
    it = listening([0.0] * 5 + [0.3])
    assert it.listener.run() == "opened"
    assert len(it.opened) == 1 and it.opened[0]["port"] == 8123
    assert it.ears.looked == 1 and not it.ears.open
    assert it.status()["state"] == "opening"


def test_something_like_the_name_is_not_enough(listening):
    it = listening([0.0, 0.6], words="Jarvis is a name from a movie.")
    _turn_off_after(it.path, 0.5)
    assert it.listener.run() == "off"
    assert it.opened == [] and it.ears.looked == 1 and it.ears.forgot == 1


def test_ordinary_talk_is_never_turned_into_words(listening):
    it = listening([CANDIDATE / 2] * 200)
    _turn_off_after(it.path, 0.3)
    assert it.listener.run() == "off"
    assert it.ears.looked == 0 and it.opened == []


def test_the_microphone_stays_closed_while_jarvis_runs(listening):
    it = listening([0.9] * 50, up=lambda: True)
    it.listener._make_ears = _no_microphone("JARVIS is running and listens for itself")
    _turn_off_after(it.path, 0.2)
    assert it.listener.run() == "off"
    assert it.opened == [] and it.status()["state"] == "off"


@pytest.mark.parametrize("until", [-1.0, 4102444800.0])
def test_stop_listening_counts_while_it_is_closed_too(listening, until):
    it = listening([0.9] * 50, hold_until=until)
    it.listener._make_ears = _no_microphone("listening is paused")
    _turn_off_after(it.path, 0.2)
    assert it.listener.run() == "off" and it.opened == []


def test_not_during_a_call_unless_the_owner_wants_that(listening):
    it = listening([0.9] * 50, busy=lambda: True)
    it.listener._make_ears = _no_microphone("on a call")
    _turn_off_after(it.path, 0.2)
    assert it.listener.run() == "off"
    it = listening([0.9], busy=lambda: True, pause_calls=False)
    assert it.listener.run() == "opened"


def test_one_missed_answer_is_not_closed(listening):
    """JARVIS busy for a moment mustn't open a second microphone."""
    answers = iter([True, False, True, False, True])
    it = listening([0.9], up=lambda: next(answers, True))
    it.listener._make_ears = _no_microphone("JARVIS is running")
    _turn_off_after(it.path, 0.2)
    assert it.listener.run() == "off"


def test_a_microphone_that_fails_is_said_and_tried_again(listening):
    it = listening([0.9])
    tries = []

    def ears(_config):
        tries.append(1)
        if len(tries) < 3:
            raise OSError("no microphone could be opened")
        return it.ears
    it.listener._make_ears = ears
    assert it.listener.run() == "opened" and len(tries) == 3


def test_what_was_said_is_never_written_down(listening, caplog):
    caplog.set_level("DEBUG", logger="jarvis.wake_listener")
    it = listening([0.0, 0.6], words="my secret garden code is 4411")
    _turn_off_after(it.path, 0.4)
    it.listener.run()
    assert it.ears.looked == 1
    assert "4411" not in caplog.text and "4411" not in it.listener.status_path.read_text(encoding="utf-8")


def test_the_listener_never_downloads_and_only_asks_this_pc():
    text = (ROOT / "backend" / "voice" / "wake_listener.py").read_text(encoding="utf-8")
    assert "local_files_only=True" in text
    assert [line.strip() for line in text.splitlines() if "http://" in line or "https://" in line] == [
        'with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as answer:']


@pytest.mark.windows
def test_there_is_only_ever_one_listener(tmp_path):
    first = wl._only_one(tmp_path / "one.lock")
    assert first is not None and wl._only_one(tmp_path / "one.lock") is None
    first.close()
    again = wl._only_one(tmp_path / "one.lock")
    assert again is not None
    again.close()


# -- the same phrase while JARVIS runs ---------------------------------------------------------------------------------
class _Voice:
    def __init__(self, text, wait=0.0):
        self.text, self.wait = text, wait

    async def transcribe_samples(self, _samples):
        await asyncio.sleep(self.wait)
        return self.text


class _Quiet:
    async def get(self, _key, default=None):
        return default

    async def record(self, *_a, **_k):
        return None


@pytest.fixture
async def hotword():
    published = []
    stop = bus.subscribe(Events.WAKE_COMMAND, lambda event: published.append(event.data))

    def make(text, wait=0.0):
        service = hw.HotwordService(SimpleNamespace(), _Quiet(), _Voice(text, wait), _Quiet(), _Quiet())
        service._loop = asyncio.get_running_loop()
        woken = []

        async def wake():
            woken.append(1)
        service.on_wake_phrase = wake
        return service, woken, published
    yield make
    stop()


SOUND = np.zeros(hw.FRAME * 10, np.int16)


async def test_the_phrase_wakes_it_and_is_not_a_command(hotword):
    service, woken, published = hotword("Wake up, Jarvis.")
    service._look_for_wake_phrase(SOUND, 0.2)
    await asyncio.sleep(0.1)
    assert woken == [1] and not service._looking
    assert published[-1]["source"] == "wake_phrase" and not published[-1]["text"] and not published[-1]["problem"]


async def test_heard_by_both_ways_in_it_still_wakes_once(hotword):
    service, woken, _ = hotword("Wake up, Jarvis.")
    service._look_for_wake_phrase(SOUND, 0.2)
    await asyncio.sleep(0.05)
    service._look_for_wake_phrase(SOUND, 0.9, recording=True)
    await asyncio.sleep(0.05)
    assert woken == [1]


async def test_hey_jarvis_goes_on_as_before(hotword):
    service, woken, published = hotword("Hey Jarvis.", wait=0.05)
    service._look_for_wake_phrase(SOUND, 0.9, recording=True)
    assert service._looking
    service._nothing_followed = True                                # the recording ended with nothing said
    await asyncio.sleep(0.15)
    assert woken == [] and not service._woken_by_phrase
    assert [p["problem"] for p in published] == ["nothing was said after the wake word"]


async def test_a_failed_look_changes_nothing(hotword):
    service, woken, published = hotword("")

    async def broken(_samples):
        raise RuntimeError("no speech recognition")
    service.voice.transcribe_samples = broken
    service._look_for_wake_phrase(SOUND, 0.2)
    await asyncio.sleep(0.05)
    assert woken == [] and published == [] and not service._looking


def test_said_just_before_the_name():
    """"Wake up, Jarvis" has words before the name; "Hey Jarvis" has quiet there. Measured on recorded voices."""
    rng = np.random.default_rng(4)

    def frames(*levels):
        return [rng.normal(0, level, hw.FRAME).astype(np.int16) for level in levels]
    quiet, talk = 20, 2500
    assert hw._said_before(frames(*[quiet] * 20, *[talk] * 8, *[talk] * 8))
    assert not hw._said_before(frames(*[quiet] * 30, *[talk] * 8))
    assert not hw._said_before(frames(*[quiet] * 5))


# -- the launcher ---------------------------------------------------------------------------------------------------------
class _Presence:
    def __init__(self):
        self.asleep, self.woken = False, []

    async def is_sleeping(self):
        return self.asleep

    async def wake(self, reason=""):
        self.asleep = False
        self.woken.append(reason)
        return {"message": "Good morning."}


class _Speaker:
    def __init__(self):
        self.said = []

    async def say(self, text):
        self.said.append(text)


@pytest.fixture
def pc(monkeypatch, tmp_path, settings_store):
    """This PC, replaced: nothing is opened, started or put in the real Startup folder."""
    did = SimpleNamespace(started=[], pages=[], front=True, display=0, links=[], stopping=[], here=False,
                          folder=tmp_path / "Startup", store=settings_store)
    did.folder.mkdir()

    def shortcut(target, arguments, destination):
        did.links.append((str(target), arguments, destination.name))
        destination.write_text("x", encoding="utf-8")
        return True

    def display():
        did.display += 1
        return {"ok": True}
    monkeypatch.setattr(lm, "start_detached", did.started.append)
    monkeypatch.setattr(lm, "open_page", lambda url, window="browser": did.pages.append((url, window)) or True)
    monkeypatch.setattr(lm, "to_front", lambda: did.front)
    monkeypatch.setattr(lm, "startup_folder", lambda: did.folder)
    monkeypatch.setattr(lm, "make_shortcut", shortcut)
    monkeypatch.setattr(lm, "app_browser", lambda: "msedge.exe")
    monkeypatch.setattr(lm.control, "display_on", display)
    monkeypatch.setattr("backend.systemmon.restore.shut_down_soon", lambda delay=2.0: did.stopping.append(delay))
    monkeypatch.setattr(lm, "JOIN_AGAIN_S", 0.05)
    monkeypatch.setattr(lm.Launcher, "can_listen", lambda self: {"ok": True, "why": ""})
    monkeypatch.setattr(hub, "open_here", lambda: did.here)
    did.speaker, did.presence = _Speaker(), _Presence()
    data = tmp_path / "wake-data"
    data.mkdir()
    did.launcher = lm.Launcher(SimpleNamespace(DATA_DIR=data, PORT=8123, WHISPER_MODEL="base.en"), settings_store,
                               did.presence, speaker=lambda: did.speaker)
    did.config = lambda: json.loads(did.launcher.config_path.read_text(encoding="utf-8"))
    return did


async def test_nothing_listens_until_it_is_switched_on(pc):
    await pc.launcher.start()
    assert (await pc.launcher.prefs())["wake_launch"] is False
    assert pc.started == [] and pc.links == [] and pc.config()["on"] is False
    await pc.launcher.stop()


async def test_on_and_off(pc):
    await pc.launcher.change(wake_launch=True)
    assert pc.config()["on"] is True
    assert len(pc.started) == 1 and "backend.voice.wake_listener" in pc.started[0]
    assert [name for _, _, name in pc.links] == [lm.SHORTCUT] and (pc.folder / lm.SHORTCUT).exists()
    state = await pc.launcher.change(wake_launch=False)
    assert state["wake_launch"] is False and not (pc.folder / lm.SHORTCUT).exists()
    assert pc.config()["on"] is False                                              # the listener reads this and stops


async def test_it_cannot_be_switched_on_where_it_cannot_work(pc, monkeypatch):
    monkeypatch.setattr(lm.Launcher, "can_listen", lambda self: {"ok": False, "why": "This works on Windows only."})
    with pytest.raises(ValueError, match="Windows only"):
        await pc.launcher.change(wake_launch=True)
    assert pc.started == [] and (await pc.launcher.prefs())["wake_launch"] is False


async def test_the_listener_gets_no_secrets_and_follows_stop_listening(pc):
    await pc.store.set("voice", {"wake_model": "hey_jarvis", "wake_device": 3, "wake_hold_until": -1.0}, actor="user")
    await pc.launcher.start()
    config = pc.config()
    assert config["device"] == 3 and config["hold_until"] == -1.0 and config["port"] == 8123
    assert set(config) == {"on", "port", "exe", "model", "whisper", "device", "device_proven", "hold_until", "pause_calls"}
    await pc.store.set("voice", {"wake_model": "hey_jarvis", "wake_hold_until": 0}, actor="user")
    await pc.launcher._on_settings(SimpleNamespace(data={"key": "voice"}))
    assert pc.config()["hold_until"] == 0
    await pc.launcher.stop()


async def test_what_settings_shows_is_what_the_listener_itself_said(pc):
    said = pc.launcher.config_path.with_suffix(".status.json")
    assert (await pc.launcher.status())["listener"]["running"] is False
    said.write_text(json.dumps({"state": "listening", "detail": "", "at": time.time()}), encoding="utf-8")
    assert (await pc.launcher.status())["listener"] == {"running": True, "state": "listening", "detail": ""}
    said.write_text(json.dumps({"state": "listening", "detail": "", "at": time.time() - 600}), encoding="utf-8")
    assert (await pc.launcher.status())["listener"]["running"] is False            # it has gone quiet: not "on"


async def test_show_opens_a_page_when_there_is_none(pc):
    got = await pc.launcher.show("exe")
    assert got["opened"] and pc.pages == [("http://127.0.0.1:8123", "browser")] and pc.display == 1
    assert pc.speaker.said == []                                                   # a double-click doesn't talk
    await pc.launcher.show("exe")
    assert len(pc.pages) == 1                                                      # twice in a moment is once


async def test_show_brings_the_open_page_forward_and_it_opens_up_again(pc):
    events = []
    stop = bus.subscribe("screen.open", lambda event: events.append(event.data))
    pc.here = True
    got = await pc.launcher.show("voice")
    await asyncio.sleep(0.02)
    stop()
    assert not got["opened"] and pc.pages == [] and events == [{"source": "voice"}]
    assert len(pc.speaker.said) == 1 and pc.speaker.said[0].startswith("Good ")


async def test_a_page_hidden_behind_another_tab_gets_a_new_one(pc):
    pc.here, pc.front = True, False
    assert (await pc.launcher.show("exe"))["opened"] and len(pc.pages) == 1


async def test_asleep_it_wakes_and_says_its_own_good_morning(pc):
    pc.here, pc.presence.asleep = True, True
    got = await pc.launcher.show("voice")
    assert got["woke"] and pc.presence.woken == ["voice"] and pc.speaker.said == ["Good morning."]


async def test_a_window_of_its_own(pc, monkeypatch):
    await pc.launcher.change(window="app")
    await pc.launcher.show("exe")
    assert pc.pages == [("http://127.0.0.1:8123", "app")]
    with pytest.raises(ValueError):
        await pc.launcher.change(window="rocket")
    monkeypatch.setattr(lm, "app_browser", lambda: None)
    with pytest.raises(ValueError, match="Edge or Chrome"):
        await pc.launcher.change(window="app")


def test_the_greeting_fits_the_time():
    assert [lm.greeting(datetime(2026, 12, 19, h)).split(".")[0] for h in (3, 7, 13, 21)] == [
        "Good evening", "Good morning", "Good afternoon", "Good evening"]


async def test_close_leaves_word_so_it_is_not_started_again(pc, monkeypatch, tmp_path):
    note = tmp_path / "closed-by-owner"
    monkeypatch.setenv("JARVIS_CLOSE_NOTE", str(note))
    said = await pc.launcher.close()
    assert note.exists() and pc.stopping == [4.0] and pc.started == []
    assert said.startswith("Closing.") and "wake up" not in said                   # it isn't on, so it isn't promised
    await pc.store.set("launcher", {"wake_launch": True, "window": "browser"}, actor="user")
    assert "wake up, Jarvis" in await pc.launcher.close()
    assert len(pc.started) == 1                                                    # something is there to hear it


# -- who may ask for it ------------------------------------------------------------------------------------------------------
@pytest.fixture
async def door(pc, monkeypatch):
    monkeypatch.setattr(launcher_routes.container, "get", lambda name: pc.launcher if name == "launcher" else None)
    app = FastAPI()
    app.include_router(launcher_routes.router, prefix="/api")

    async def ask(client=("127.0.0.1", 50000), headers=None):
        async with AsyncClient(transport=ASGITransport(app=app, client=client), base_url="http://test") as http:
            return await http.post("/api/launcher/show", json={"source": "exe"}, headers=headers or {})
    return SimpleNamespace(ask=ask, app=app, pc=pc)


KEY = {"X-JARVIS-Launcher": "1"}


async def test_only_a_program_on_this_pc_can_show_it(door):
    assert (await door.ask(headers=KEY)).status_code == 200
    door.pc.launcher._shown_at = -60.0
    door.pc.pages.clear()
    assert (await door.ask()).status_code == 403                                   # a web page can't send the header
    assert (await door.ask(client=("192.168.1.20", 5000), headers=KEY)).status_code == 403
    assert (await door.ask(headers={**KEY, "X-Forwarded-For": "100.64.0.10"})).status_code == 403
    assert (await door.ask(headers={**KEY, "Tailscale-User-Login": "someone"})).status_code == 403
    assert door.pc.pages == []


async def test_the_settings_need_a_session(door):
    def nobody():
        raise HTTPException(401, "Sign in first.")
    door.app.dependency_overrides[current_user] = nobody
    async with AsyncClient(transport=ASGITransport(app=door.app), base_url="http://test") as http:
        assert (await http.get("/api/launcher")).status_code == 401
        assert (await http.post("/api/launcher", json={"wake_launch": True})).status_code == 401
        door.app.dependency_overrides[current_user] = lambda: {"id": "owner"}
        assert (await http.get("/api/launcher")).json()["wake_launch"] is False
        assert (await http.post("/api/launcher", json={"window": "rocket"})).status_code == 400


async def test_only_a_page_on_this_pc_counts_as_open_here():                # async: a connection has a queue, which needs a loop
    pages = type(hub)()
    pages._connections = {Connection(SimpleNamespace(), 1, here=False)}
    assert not pages.open_here()                                                   # the phone
    pages._connections.add(Connection(SimpleNamespace(), 1, here=True))
    assert pages.open_here()


# -- saying it ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, command", [
    ("turn on wake up jarvis", ("wake_launch", {"action": "on"})),
    ("Open when I say \u201cwake up, Jarvis\u201d", ("wake_launch", {"action": "on"})),
    ("listen for me when you're closed", ("wake_launch", {"action": "on"})),
    ("turn off wake up jarvis", ("wake_launch", {"action": "off"})),
    ("stop listening when you\u2019re closed", ("wake_launch", {"action": "off"})),
    ("is wake up jarvis on?", ("wake_launch", {"action": "status"})),
    ("open in your own window", ("wake_launch", {"window": "app"})),
    ("open in my browser", ("wake_launch", {"window": "browser"})),
    ("close jarvis", ("close_jarvis", {})), ("Jarvis, shut yourself down", ("close_jarvis", {})),
    ("quit jarvis completely", ("close_jarvis", {}))])
def test_the_phrases(said, command):
    assert launcher_said(said) == command


@pytest.mark.parametrize("said", [
    "close chrome", "shut down the computer", "shut down", "turn off the lights", "stop", "stop listening", "close the window",
    "open youtube in my browser", "wake me up at seven", "quit", "close that", "stop talking", "go to sleep"])
def test_other_things_stay_what_they_were(said):
    assert launcher_said(said) is None


async def test_closing_asks_first_and_the_ai_team_cannot(pc):
    from backend.core.permissions import Risk
    from backend.intelligence.agents import NEVER_TOOLS

    tool = build_registry({"launcher": pc.launcher}).get("close_jarvis")
    assert tool.risk == Risk.HIGH and "Close JARVIS on this PC?" in tool.confirm_summary({})
    assert {"close_jarvis", "wake_launch"} <= NEVER_TOOLS
    assert pc.stopping == []


# -- a small animation only for what really happened ----------------------------------------------------------------------------
@pytest.mark.parametrize("worked", [True, False])
async def test_it_shows_only_what_really_happened(worked):
    shown = []
    stop = bus.subscribe("screen.moment", lambda event: shown.append(event.data))
    registry = ToolRegistry(ToolContext())

    @registry.add("remember", "Remember something.", {"type": "object", "properties": {}}, category="memory")
    async def remember(ctx):
        return ok(None, "Done.") if worked else fail("No room.")
    result = await registry.dispatch("remember", {})
    await asyncio.sleep(0.02)
    stop()
    assert result.ok is worked
    assert shown == ([{"kind": "remembered"}] if worked else [])
    assert set(MOMENTS.values()) == {"sent", "remembered"}


# -- scripts/autostart.py ---------------------------------------------------------------------------------------------------------
@pytest.fixture
def starter(tmp_path, monkeypatch):
    def no_browser(_url):
        raise AssertionError("no browser in tests")
    module = _script("autostart")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(module, "LOG_FILE", tmp_path / "logs" / "autostart.log")
    monkeypatch.setattr(module, "RESTART_BASE_S", 0.0)
    monkeypatch.setattr(module.webbrowser, "open", no_browser)
    monkeypatch.setattr(module, "already_running", lambda _port: False)
    monkeypatch.setattr(module, "wait_until_healthy", lambda *_a: True)
    return module


class _Backend:
    returncode, pid = 0, 4242

    def __init__(self, ends):
        self.ends = ends

    def poll(self):
        return None

    def wait(self):
        self.ends()
        return 0


def test_closed_by_the_owner_stays_closed(starter, monkeypatch):
    starts = []

    def ends():
        if len(starts) == 2:
            starter.close_note().write_text("1", encoding="utf-8")

    def spawn(_log):
        starts.append(1)
        assert not starter.close_note().exists()                    # an old note never counts
        return _Backend(ends), SimpleNamespace(close=lambda: None)
    starter.LOG_DIR.mkdir(parents=True)
    starter.close_note().write_text("old", encoding="utf-8")
    monkeypatch.setattr(starter, "spawn_backend", spawn)
    assert starter.run(delay=0, open_browser=False) == 0
    assert len(starts) == 2                                         # it stopped by itself: started again; closed: not
    assert not starter.close_note().exists()
    assert "closed by the owner" in starter.LOG_FILE.read_text(encoding="utf-8")


@pytest.mark.windows
def test_two_starters_never_start_two(starter, monkeypatch):
    def spawn(_log):
        raise AssertionError("a second JARVIS")
    monkeypatch.setattr(starter, "spawn_backend", spawn)
    first = starter.only_one()
    answers = iter([False, False, True])
    monkeypatch.setattr(starter, "already_running", lambda _port: next(answers, True))
    monkeypatch.setattr(starter.time, "sleep", lambda _s: None)
    assert first is not None and starter.run(delay=0, open_browser=False) == 0
    first.close()


def test_the_backend_is_told_where_to_leave_word(starter, monkeypatch):
    seen = {}

    def popen(command, **kw):
        seen.update(kw, command=command)
        return SimpleNamespace(pid=1)
    monkeypatch.setattr(starter.subprocess, "Popen", popen)
    _, handle = starter.spawn_backend(starter.LOG_DIR / "backend.log")
    handle.close()
    assert seen["env"]["JARVIS_CLOSE_NOTE"] == str(starter.close_note()) and seen["env"]["JARVIS_SUPERVISED"] == "1"


# -- JARVIS.exe --------------------------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    build_exe = _script("build_exe")
    if sys.platform != "win32" or build_exe.compiler() is None:
        pytest.skip("needs the C# compiler that comes with Windows")
    home = tmp_path_factory.mktemp("home")
    (home / "backend").mkdir()
    (home / "scripts").mkdir()
    (home / "scripts" / "autostart.py").write_text("raise SystemExit('not in tests')", encoding="utf-8")
    (home / ".env").write_text("# JARVIS_PORT=1\nJARVIS_PORT = \"8977\"\nJARVIS_PASSWORD=not-for-the-exe\n", encoding="utf-8")
    assert build_exe.build(exe=home / "JARVIS.exe").startswith("Made JARVIS.exe")
    return home


def _plan(home: Path, program: Path) -> dict:
    out = home / "plan.txt"
    subprocess.run([str(program), "--plan", str(out)], check=True, timeout=60)
    text = out.read_text(encoding="utf-8")
    assert "not-for-the-exe" not in text
    return dict(line.split("=", 1) for line in text.strip().splitlines())


@pytest.mark.windows
def test_the_exe_finds_its_jarvis_and_its_port(exe):
    plan = _plan(exe, exe / "JARVIS.exe")
    assert Path(plan["root"]) == exe and plan["port"] == "8977" and plan["running"] == "False"
    assert plan["start"] == "start.bat"                             # never set up: the setup window does that first
    python = Path(sys.executable)
    (exe / ".install-stamp.json").write_text(json.dumps({str(python): {"requirements": "x"}}), encoding="utf-8")
    (exe / "frontend" / "dist").mkdir(parents=True)
    (exe / "frontend" / "dist" / "index.html").write_text("x", encoding="utf-8")
    plan = _plan(exe, exe / "JARVIS.exe")
    assert plan["start"] == "autostart" and Path(plan["python"]).parent == python.parent


@pytest.mark.windows
def test_asking_for_the_plan_without_a_file_starts_nothing(exe):
    before = sorted(p.name for p in exe.iterdir())
    assert subprocess.run([str(exe / "JARVIS.exe"), "--plan"], timeout=20).returncode == 2
    assert sorted(p.name for p in exe.iterdir()) == before


@pytest.mark.windows
def test_a_copy_somewhere_else_still_finds_the_one_it_was_made_for(exe, tmp_path):
    copy = tmp_path / "JARVIS.exe"
    copy.write_bytes((exe / "JARVIS.exe").read_bytes())
    assert Path(_plan(tmp_path, copy)["root"]) == ROOT


def test_the_exe_and_the_backend_agree_on_the_door():
    source = (ROOT / "scripts" / "launcher" / "JARVIS.cs").read_text(encoding="utf-8")
    assert 'Headers["X-JARVIS-Launcher"] = "1"' in source and '"/api/launcher/show"' in source
    assert "run --delay 0 --no-open" in source
    assert "PASSWORD" not in source and "API_KEY" not in source
    ignored = ROOT / ".gitignore"
    if ignored.exists():                                            # made on each PC, never in the repository
        assert "/JARVIS.exe" in ignored.read_text(encoding="utf-8").split()


# -- the screen (strings: the parts a change elsewhere would quietly break) -----------------------------------------------------------
def _read(rel: str) -> str:
    return (ROOT / "frontend" / "src" / rel).read_text(encoding="utf-8")


def test_the_clock_is_a_widget_only():
    assert not (ROOT / "frontend" / "src" / "components" / "Clock.tsx").exists()
    assert "Clock" not in _read("App.tsx")
    assert ".clock {" not in _read("styles/global.css") and ".clock__time" not in _read("styles/global.css")
    assert "export function ClockWidget" in _read("components/Widgets/kinds/Clock.tsx")


def test_widgets_have_no_box_and_no_name_until_they_are_being_arranged():
    """From the owner: "remove the boxes around the widgets, same with their names in the corner"."""
    css = _read("styles/widgets.css")
    card = css.split("\n.widget {", 1)[1].split("\n}", 1)[0]
    assert "border: 1px solid transparent;" in card and "background" not in card and "box-shadow" not in card
    head = css.split("\n.widget__head {", 1)[1].split("\n}", 1)[0]
    assert "display: none;" in head
    assert ".widgets--editing .widget__head { display: flex;" in css and ".widgets--editing .widget { border-color:" in css
    # What a card is about is said by what's in it.
    assert "'since' : 'until'" in _read("components/Widgets/kinds/Countdown.tsx")
    assert '"w-counter__name">{widget.title}' in _read("components/Widgets/kinds/Page.tsx")
    assert "`Add to ${list.title}" in _read("components/Widgets/kinds/Checklist.tsx")


def test_the_opening_is_seen_and_reduced_motion_is_kept():
    opening, moments = _read("lib/opening.ts"), _read("components/Moments.tsx")
    assert "calm()" in opening and "calm" in moments
    for notice in ("Suggestions.tsx", "AboutCard.tsx", "TwinCard.tsx"):
        assert "useNotice" in _read(f"components/{notice}"), notice
    css, widgets = _read("styles/global.css"), _read("styles/widgets.css")
    assert "@keyframes notice-in" in css and "translateX(calc(-100% - 3rem))" in css        # from the left
    assert "@keyframes widget-in" in widgets and "--from-x" in widgets
    assert "html.reduce-motion .widget, html.reduce-motion .widget * { animation: none !important; }" in widgets


def test_the_opening_plays_again_with_the_question_and_after_the_setup_screen():
    opening, css = _read("lib/opening.ts"), _read("styles/global.css")
    assert "replay(card, 'widget-')" in opening and "replay(notice, 'notice-')" in opening
    assert ".suggestion:not(.suggestion--leaving)" in opening                     # not one that's on its way out
    assert "animation: notice-in 1050ms var(--again, 0ms) both;" in css and "setProperty('--again'" in opening
    setup = ROOT / "frontend" / "src" / "components" / "SetupScreen.tsx"          # the public copy's first run
    if setup.exists():
        text = setup.read_text(encoding="utf-8")
        assert "if (covered.current && !open) window.dispatchEvent(new CustomEvent('jarvis:show'));" in text


def test_only_a_page_on_this_pc_opens_up_again():
    """The PC's "wake up, Jarvis" doesn't restart the animation on the phone."""
    store = _read("state/store.ts")
    at = store.index("case 'screen.open'")
    assert "localhost" in store[at:at + 400] and "127.0.0.1" in store[at:at + 400]
