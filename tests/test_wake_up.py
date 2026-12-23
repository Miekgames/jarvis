""""Wake up, Jarvis" (2.4): while JARVIS is closed and while it runs, the opening it shows, and JARVIS.exe being gone.

From the owner: keep "wake up, Jarvis", without a program, and open JARVIS in the browser. No test here uses the
microphone, the screen, a browser, the Startup folder or a running JARVIS: each is replaced.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.ai.tools import build_registry
from backend.ai.tools.registry import MOMENTS, ToolContext, ToolRegistry, fail, ok
from backend.ai.tools.wake_up_tools import wake_up_said
from backend.api import wake_up_routes
from backend.core.events import Events, bus
from backend.core.ws import Connection, hub
from backend.services import wake_up as wu
from backend.voice import hotword as hw
from backend.voice import wake_listener as wl
from backend.voice.wake_phrase import CANDIDATE, NAME_HEARD, is_wake_phrase

ROOT = Path(__file__).resolve().parents[1]


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"script_{name}", str(ROOT / "scripts" / f"{name}.py"))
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


def test_it_starts_jarvis_the_way_signing_in_does(monkeypatch):
    """No program of its own: scripts/autostart.py, which opens JARVIS in the browser once it answers."""
    started = []
    monkeypatch.setattr(wl.subprocess, "Popen", lambda command, **kw: started.append((command, kw)))
    wl.open_jarvis({"port": 8123, "exe": "C:/somewhere/JARVIS.exe"})                  # a 2.4.0 settings file
    (command, how), = started
    assert command == [sys.executable, str(ROOT / "scripts" / "autostart.py"), "run", "--delay", "0"]
    assert how["cwd"] == str(ROOT) and "--no-browser" not in command


def test_who_has_the_microphone_is_not_looked_up_while_jarvis_runs(listening):
    def look():
        raise AssertionError("looked at the other programs for nothing")
    it = listening(up=lambda: True, busy=look)
    _turn_off_after(it.path, 0.1)
    assert it.listener.run() == "off"


def test_the_listener_loads_the_light_way():
    """It's there all day: without PyTorch and the training parts (voice/light_imports.py)."""
    text = (ROOT / "backend" / "voice" / "wake_listener.py").read_text(encoding="utf-8")
    assert "from faster_whisper" not in text and text.index("wake_word()") < text.index("from openwakeword")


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


# -- on this PC's screen ------------------------------------------------------------------------------------------------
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
    """This PC, replaced: nothing is opened, started or put in the real Startup folder, and the monitor is left alone."""
    did = SimpleNamespace(pages=[], started=[], links=[], front=True, display=0, here=False, folder=tmp_path / "Startup",
                          store=settings_store, speaker=_Speaker(), presence=_Presence())
    did.folder.mkdir()

    def shortcut(target, arguments, destination):
        did.links.append((str(target), arguments, destination.name))
        destination.write_text("x", encoding="utf-8")
        return True

    def display():
        did.display += 1
        return {"ok": True}
    monkeypatch.setattr(wu, "open_page", lambda url: did.pages.append(url) or True)
    monkeypatch.setattr(wu, "start_detached", did.started.append)
    monkeypatch.setattr(wu, "startup_folder", lambda: did.folder)
    monkeypatch.setattr(wu, "make_shortcut", shortcut)
    monkeypatch.setattr(wu, "to_front", lambda: did.front)
    monkeypatch.setattr(wu, "PAGE_OPENS_S", 0.05)
    monkeypatch.setattr(wu.control, "display_on", display)
    monkeypatch.setattr(wu.hub, "open_here", lambda: did.here)
    monkeypatch.setattr(wu.WakeUp, "can_listen", lambda self: {"ok": True, "why": ""})
    data = tmp_path / "wake-data"
    data.mkdir()
    did.up = wu.WakeUp(SimpleNamespace(DATA_DIR=data, PORT=8123, WHISPER_MODEL="base.en"), settings_store, did.presence,
                       speaker=lambda: did.speaker)
    did.config = lambda: json.loads(did.up.config_path.read_text(encoding="utf-8"))
    return did


async def test_it_opens_a_page_when_there_is_none(pc):
    assert (await pc.up.show())["opened"] and pc.pages == ["http://127.0.0.1:8123"] and pc.display == 1
    assert len(pc.speaker.said) == 1 and pc.speaker.said[0].startswith("Good ")
    await pc.up.show()
    assert len(pc.pages) == 1 and len(pc.speaker.said) == 1                        # twice in a moment is once


async def test_the_open_page_comes_forward_and_opens_up_again(pc):
    events = []
    stop = bus.subscribe("screen.open", lambda event: events.append(event.data))
    pc.here = True
    got = await pc.up.show()
    await asyncio.sleep(0.02)
    stop()
    assert not got["opened"] and pc.pages == [] and events == [{"source": "voice"}]


async def test_a_page_hidden_behind_another_tab_gets_a_new_one(pc):
    pc.here, pc.front = True, False
    assert (await pc.up.show())["opened"] and len(pc.pages) == 1


@pytest.mark.parametrize("title, ours", [
    ("JARVIS", True), ("JARVIS - Google Chrome", True), ("(1) JARVIS", True), ("(12) JARVIS - Personal - Microsoft Edge", True),
    ("✓ JARVIS", True), ("✓ (2) JARVIS and 4 more pages", True), ("(3) ✓ JARVIS", True),
    ("How JARVIS works - Google Chrome", False), ("JARVISES", False), ("(x) JARVIS", False), ("jarvis.py - editor", False), ("", False),
])
def test_its_tab_is_known_with_messages_waiting(title, ours):
    """A waiting message puts "(1) " before the tab's name, and JARVIS opened a second tab beside it (2.5)."""
    assert bool(wu._OURS.match(title)) is ours


async def test_asleep_it_wakes_and_says_its_own_good_morning(pc):
    pc.here, pc.presence.asleep = True, True
    assert (await pc.up.show())["woke"] and pc.presence.woken == ["voice"] and pc.speaker.said == ["Good morning."]


def test_the_greeting_fits_the_time():
    assert [wu.greeting(datetime(2026, 12, 19, h)).split(".")[0] for h in (3, 7, 13, 21)] == [
        "Good evening", "Good morning", "Good afternoon", "Good evening"]


# -- switching on what listens while JARVIS is closed -----------------------------------------------------------------------
async def test_nothing_listens_until_it_is_switched_on(pc):
    await pc.up.start()
    assert await pc.up.switched_on() is False
    assert pc.started == [] and pc.links == [] and pc.config()["on"] is False
    await pc.up.stop()


async def test_on_and_off(pc):
    await pc.up.change(True)
    assert pc.config()["on"] is True
    assert len(pc.started) == 1 and "backend.voice.wake_listener" in pc.started[0]
    assert [name for _, _, name in pc.links] == [wu.SHORTCUT] and (pc.folder / wu.SHORTCUT).exists()
    state = await pc.up.change(False)
    assert state["wake_launch"] is False and not (pc.folder / wu.SHORTCUT).exists()
    assert pc.config()["on"] is False                                              # the listener reads this and stops


async def test_who_had_it_on_in_240_still_has_it_on(pc):
    """The setting kept its name; "its own window" from then means nothing any more."""
    await pc.store.set("launcher", {"wake_launch": True, "window": "app"}, actor="user")
    await pc.up.start()
    assert pc.config()["on"] is True and len(pc.started) == 1
    await pc.up.show()
    assert pc.pages == ["http://127.0.0.1:8123"]
    await pc.up.stop()


async def test_it_cannot_be_switched_on_where_it_cannot_work(pc, monkeypatch):
    monkeypatch.setattr(wu.WakeUp, "can_listen", lambda self: {"ok": False, "why": "This works on Windows only."})
    with pytest.raises(ValueError, match="Windows only"):
        await pc.up.change(True)
    assert pc.started == [] and await pc.up.switched_on() is False


async def test_the_listener_gets_no_secrets_and_follows_stop_listening(pc):
    await pc.store.set("voice", {"wake_model": "hey_jarvis", "wake_device": 3, "wake_hold_until": -1.0}, actor="user")
    await pc.up.start()
    config = pc.config()
    assert config["device"] == 3 and config["hold_until"] == -1.0 and config["port"] == 8123
    assert set(config) == {"on", "port", "model", "whisper", "device", "device_proven", "hold_until", "pause_calls",
                           "clap_only"}                                # 3.0 (82): only after two claps
    await pc.store.set("voice", {"wake_model": "hey_jarvis", "wake_hold_until": 0}, actor="user")
    await pc.up._on_settings(SimpleNamespace(data={"key": "voice"}))
    assert pc.config()["hold_until"] == 0
    await pc.up.stop()


async def test_what_settings_shows_is_what_the_listener_itself_said(pc):
    said = pc.up.config_path.with_suffix(".status.json")
    assert (await pc.up.status())["listener"]["running"] is False
    said.write_text(json.dumps({"state": "listening", "detail": "", "at": time.time()}), encoding="utf-8")
    assert (await pc.up.status())["listener"] == {"running": True, "state": "listening", "detail": ""}
    said.write_text(json.dumps({"state": "listening", "detail": "", "at": time.time() - 600}), encoding="utf-8")
    assert (await pc.up.status())["listener"]["running"] is False                  # it has gone quiet: not "on"


@pytest.mark.parametrize("state, ago, greets", [
    ("opening", 20, True), ("opening", 4000, False), ("waiting", 5, False), ("", 0, False)])
async def test_opened_by_voice_it_says_hello_and_any_other_start_is_quiet(pc, state, ago, greets):
    """The browser is opened by scripts/autostart.py here, so this opens none of its own."""
    if state:
        pc.up.config_path.with_suffix(".status.json").write_text(
            json.dumps({"state": state, "detail": "", "at": time.time() - ago}), encoding="utf-8")
    await pc.up.start()
    if pc.up._greeting is not None:
        await pc.up._greeting
    assert len(pc.speaker.said) == (1 if greets else 0) and pc.display == (1 if greets else 0)
    assert pc.pages == []
    await pc.up.stop()


async def test_opened_by_voice_it_is_awake(pc):
    pc.presence.asleep = True
    pc.up.config_path.with_suffix(".status.json").write_text(
        json.dumps({"state": "opening", "detail": "", "at": time.time()}), encoding="utf-8")
    await pc.up.start()
    await pc.up._greeting
    assert pc.presence.woken == ["voice"] and pc.speaker.said == ["Good morning."]
    await pc.up.stop()


async def test_the_setting_needs_a_session(pc, monkeypatch):
    monkeypatch.setattr(wake_up_routes.container, "get", lambda name: pc.up if name == "wake_up" else None)
    app = FastAPI()
    app.include_router(wake_up_routes.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/wake-up")).status_code in (401, 503)
        assert (await client.post("/api/wake-up", json={"wake_launch": True})).status_code in (401, 503)
        assert pc.started == []
        app.dependency_overrides[wake_up_routes.current_user] = lambda: {"id": "u"}
        assert (await client.post("/api/wake-up", json={"wake_launch": True})).json()["wake_launch"] is True
        assert (await client.get("/api/wake-up")).json()["wake_launch"] is True and len(pc.started) == 1


@pytest.mark.parametrize("said, action", [
    ("turn on wake up jarvis", "on"), ("Open when I say \u201cwake up, Jarvis\u201d", "on"),
    ("listen for me when you're closed", "on"), ("turn off wake up jarvis", "off"),
    ("stop listening when you\u2019re closed", "off"), ("is wake up jarvis on?", "status")])
def test_the_phrases(said, action):
    assert wake_up_said(said) == ("wake_launch", {"action": action})


@pytest.mark.parametrize("said", [
    "wake up, jarvis", "close jarvis", "shut down", "stop", "stop listening", "open youtube in my browser",
    "wake me up at seven", "close that", "go to sleep"])
def test_other_things_stay_what_they_were(said):
    assert wake_up_said(said) is None


# -- scripts/autostart.py: signing in and "wake up, Jarvis" never start two ---------------------------------------------------
@pytest.mark.windows
def test_two_starters_never_start_two(tmp_path, monkeypatch):
    starter, opened = _script("autostart"), []
    for name, value in (("ROOT", tmp_path), ("LOG_DIR", tmp_path / "logs"), ("LOG_FILE", tmp_path / "logs" / "autostart.log")):
        monkeypatch.setattr(starter, name, value)

    def spawn(_log):
        raise AssertionError("a second JARVIS")
    answers = iter([False, False, True])
    monkeypatch.setattr(starter, "spawn_backend", spawn)
    monkeypatch.setattr(starter, "already_running", lambda _port: next(answers, True))
    monkeypatch.setattr(starter.time, "sleep", lambda _s: None)
    monkeypatch.setattr(starter.webbrowser, "open", opened.append)
    first = starter.only_one()
    assert first is not None and starter.run(delay=0) == 0
    assert len(opened) == 1                                         # said aloud: there's a page all the same
    first.close()


# -- JARVIS.exe (2.4.0) is gone ---------------------------------------------------------------------------------------------
@pytest.fixture
def left(tmp_path):
    """A folder where 2.4.0 made its program, next to what stays."""
    (tmp_path / "data").mkdir()
    for name in ("JARVIS.exe", "JARVIS.old.exe", "start.bat", "data/jarvis-exe.txt", "data/wake_listener.json", "data/jarvis.db"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    return tmp_path


def test_the_program_goes_and_nothing_else(left):
    assert wu.tidy_240(left) == ["JARVIS.exe", "JARVIS.old.exe", "jarvis-exe.txt"]
    assert sorted(p.name for p in left.rglob("*") if p.is_file()) == ["jarvis.db", "start.bat", "wake_listener.json"]
    assert wu.tidy_240(left) == []


def test_a_program_of_that_name_it_did_not_make_is_left_alone(left):
    (left / "data" / "jarvis-exe.txt").unlink()
    assert wu.tidy_240(left) == [] and (left / "JARVIS.exe").exists()


def test_one_that_is_in_use_is_tried_again_at_the_next_start(left, monkeypatch):
    unlink = Path.unlink

    def busy(self, *a, **k):
        if self.name == "JARVIS.exe":
            raise PermissionError("in use")
        return unlink(self, *a, **k)
    with monkeypatch.context() as held:
        held.setattr(Path, "unlink", busy)
        wu.tidy_240(left)
    assert (left / "JARVIS.exe").exists() and (left / "data" / "jarvis-exe.txt").exists()
    assert "JARVIS.exe" in wu.tidy_240(left)


def test_nothing_makes_or_starts_a_program_any_more():
    for gone in ("scripts/build_exe.py", "scripts/launcher", "backend/services/launcher.py", "backend/api/launcher_routes.py",
                 "backend/ai/tools/launcher_tools.py", "frontend/src/components/LauncherSettings.tsx"):
        assert not (ROOT / gone).exists(), gone
    names = {tool.name for tool in build_registry({}).all()}
    assert {"sleep_mode", "wake_launch"} <= names and "close_jarvis" not in names
    for rel in ("README.md", "scripts/install.py", "scripts/autostart.py", "start.bat", "backend/voice/wake_listener.py"):
        text = (ROOT / rel).read_text(encoding="utf-8") if (ROOT / rel).exists() else ""
        assert "JARVIS.exe" not in text, rel


async def test_only_a_page_on_this_pc_counts_as_open_here():                # async: a connection has a queue, which needs a loop
    pages = type(hub)()
    pages._connections = {Connection(SimpleNamespace(), 1, here=False)}
    assert not pages.open_here()                                                   # the phone
    pages._connections.add(Connection(SimpleNamespace(), 1, here=True))
    assert pages.open_here()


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


def test_the_chat_bar_comes_in_once_with_the_opening():
    """2.5: the start-up screen fades for almost a second, and the chat bar showed through it before the opening hid
    it and brought it in again. Nothing that takes part is there until it begins."""
    opening, css = _read("lib/opening.ts"), _read("styles/global.css")
    assert "classList.toggle('before-opening', !useStore.getState().bootOver)" in opening       # from the very first frame
    # Gone with the start-up screen whatever happens, also with reduced motion, where nothing plays.
    assert "if (now.bootOver && !was.bootOver) document.documentElement.classList.remove('before-opening');" in opening
    hidden = css[css.index("html.before-opening :is("):].split(")", 1)[0]
    for part in (".command", ".topbar", ".conversation", ".sidebar", ".sidebar-toggle", ".countdown", ".timer-pill", ".rail"):
        assert part in hidden, part


def test_the_opening_runs_on_one_pace():
    """2.5: a little longer. Delays in the code and durations in the styles come from the same number."""
    opening, css = _read("lib/opening.ts"), _read("styles/global.css")
    assert "export const PACE = 1.25;" in opening and "setProperty('--pace', String(PACE))" in opening
    assert "export const OPENING_MS = 4200 * PACE;" in opening
    for rule in css.splitlines():
        if rule.startswith((".opening ", ".moment--opening ", ".core--wake ")) and "animation" in rule:
            assert "var(--pace" in rule, rule
    assert "1700 * PACE" in _read("components/HudCore.tsx") and "1500 * PACE" in _read("components/Moments.tsx")
    assert "AT.widget(turn)" in _read("components/Widgets/WidgetArea.tsx")


def test_the_opening_plays_again_with_the_question_and_after_the_setup_screen():
    opening, css = _read("lib/opening.ts"), _read("styles/global.css")
    assert "replay(card, 'widget-')" in opening and "replay(notice, 'notice-')" in opening
    assert ".suggestion:not(.suggestion--leaving)" in opening                     # not one that's on its way out
    assert "animation: notice-in 1050ms var(--again, 0ms) both;" in css and "setProperty('--again'" in opening
    setup = ROOT / "frontend" / "src" / "components" / "SetupScreen.tsx"          # the public copy's first run
    if setup.exists():
        text = setup.read_text(encoding="utf-8")
        assert "if (covered.current && !open) window.dispatchEvent(new CustomEvent('jarvis:show'));" in text


def test_a_page_newer_than_its_jarvis_waits_instead_of_breaking():
    """While an update goes in, the new page can still be talking to the old JARVIS, which has no widgets."""
    store = _read("state/widgets.ts")
    assert "if (!Array.isArray(view?.widgets)) return;" in store and "if (Array.isArray(timers)) set(" in store


def test_a_page_that_was_there_before_jarvis_loads_once_it_answers():
    """A tab left open in the browser: it used to stay on OFFLINE, without settings or history, until something happened."""
    store = _read("state/store.ts")
    status = store[store.index("eventStream.onStatus("):store.index("eventStream.subscribe(")]
    assert "if (loading === 'failed') void useStore.getState().init();" in status
    init = store[store.index("async init()"):store.index("async signedIn()")]
    assert init.index("loading = 'busy'") < init.index("loading = 'done'") < init.index("loading = 'failed'")
    again = store[store.index("async function checkBackendInstance"):store.index("export const useStore")]
    assert "state === 'offline'" in again and "'sleep' : (status.state ?? 'idle')" in again


def test_only_a_page_on_this_pc_opens_up_again():
    """The PC's "wake up, Jarvis" doesn't restart the animation on the phone."""
    store = _read("state/store.ts")
    at = store.index("case 'screen.open'")
    assert "localhost" in store[at:at + 400] and "127.0.0.1" in store[at:at + 400]
