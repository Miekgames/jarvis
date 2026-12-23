"""3.0 (the owner's list 82): two claps, then "wake up, Jarvis" (voice/claps.py, voice/wake_listener.py).

No test here uses the microphone: every sound is made up here, sample by sample, and the listener's microphone,
wake-word model and Whisper are replaced. Nothing is written outside tmp_path.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from backend.services import wake_up as wu
from backend.voice import claps as cl
from backend.voice import wake_listener as wl
from backend.voice.claps import CLAPPED_CANDIDATE, ClapDetector
from backend.voice.wake_phrase import CANDIDATE

ROOT = Path(__file__).resolve().parents[1]
RATE = 16000


# -- made-up sound ----------------------------------------------------------------------------------------------
def room(seconds, level=80.0, seed=1):
    return np.random.default_rng(seed).normal(0, level, int(seconds * RATE))


def clap(loud=14000.0, seed=2):
    """Sharp and short: up in a millisecond, gone in about 60."""
    n = int(0.07 * RATE)
    t = np.arange(n) / RATE
    burst = np.random.default_rng(seed).normal(0, 1, n) * np.exp(-t / 0.012)
    burst[: int(0.001 * RATE)] *= np.linspace(0.2, 1, int(0.001 * RATE))
    return burst * loud


def sound(*parts):
    return np.clip(np.concatenate(parts), -32768, 32767).astype(np.int16)


def claps_at(gaps, before=1.5, after=1.5, level=80.0):
    parts, seed = [room(before, level)], 3
    for gap in gaps:
        parts += [clap(seed=seed), room(max(0.0, gap - 0.07), level, seed=seed + 1)]
        seed += 2
    parts += [clap(seed=seed), room(after, level, seed=seed + 1)]
    return sound(*parts)


def heard(samples, chunk=1280):
    detector, times = ClapDetector(RATE), []
    for start in range(0, len(samples), chunk):
        if detector.feed(samples[start:start + chunk]):
            times.append(round(detector.t, 2))
    return times


# -- the detector ---------------------------------------------------------------------------------------------
def test_two_claps_are_heard_once():
    assert len(heard(claps_at([0.35]))) == 1


@pytest.mark.parametrize("gap", [0.15, 0.25, 0.5, 0.75])
def test_quick_or_slow_two_claps(gap):
    assert len(heard(claps_at([gap]))) == 1


def test_one_clap_is_not_two():
    assert heard(sound(room(1.5), clap(), room(2.0))) == []


def test_three_claps_are_applause_not_a_signal():
    assert heard(claps_at([0.3, 0.3])) == []
    assert heard(claps_at([0.3, 0.3, 0.3])) == []


def test_a_beat_never_counts():
    assert heard(claps_at([0.5] * 8)) == []


def test_too_far_apart():
    assert heard(claps_at([1.3])) == []


def test_steady_noise_and_talk_are_not_claps():
    loud = np.random.default_rng(5).normal(0, 4000, 3 * RATE)
    assert heard(sound(room(1.0), loud, room(1.0))) == []
    # Talk: syllables that swell and fade over a fifth of a second, four a second.
    t = np.arange(4 * RATE) / RATE
    syllables = np.clip(np.sin(2 * np.pi * 4 * t), 0, None) ** 2 * np.random.default_rng(6).normal(0, 6000, len(t))
    assert heard(sound(room(1.0), syllables, room(1.0))) == []


def test_a_door_that_booms_on_is_not_a_clap():
    n = int(0.4 * RATE)
    boom = np.random.default_rng(7).normal(0, 9000, n) * np.exp(-np.arange(n) / RATE / 0.25)
    assert heard(sound(room(1.0), boom, room(0.2), boom, room(1.5))) == []


def test_two_claps_over_a_fan_still_count():
    assert len(heard(claps_at([0.35], level=900.0))) == 1


def test_how_the_sound_arrives_makes_no_difference():
    samples = claps_at([0.4])
    assert len(heard(samples, chunk=1280)) == len(heard(samples, chunk=333)) == len(heard(samples, chunk=4000)) == 1


def test_it_says_so_only_once_it_knows_no_third_is_coming():
    samples = claps_at([0.3], after=0.2)
    assert heard(samples) == []                                  # stopped listening too soon to be sure
    assert len(heard(np.concatenate([samples, sound(room(1.0))]))) == 1


def test_nothing_is_kept():
    detector = ClapDetector(RATE)
    detector.feed(claps_at([0.35]))
    kept = {k: v for k, v in vars(detector).items() if isinstance(v, np.ndarray) and v.size}
    assert all(v.size < detector.block for v in kept.values())  # at most a few samples carried to the next 10 ms


# -- the listener, while JARVIS is closed -------------------------------------------------------------------------
class _Ears:
    """A microphone that plays made-up sound, and scores and words from the test."""

    def __init__(self, audio, score, words):
        self.audio, self.at, self.score_of, self.said = audio, 0, score, words
        self.looked, self.forgot, self.open = 0, 0, False

    def score(self, _frame):
        return self.score_of

    def forget(self):
        self.forgot += 1

    def words(self, samples):
        self.looked += 1
        assert len(samples) <= 4 * wl.SAMPLE_RATE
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
                chunk = ears.audio[ears.at:ears.at + count]
                ears.at += count
                if len(chunk) < count:
                    chunk = np.concatenate([chunk, np.zeros(count - len(chunk), np.int16)])
                return chunk.reshape(-1, 1), False
        return Stream()


@pytest.fixture
def listening(tmp_path, monkeypatch):
    monkeypatch.setattr(wl, "OPEN_MIC_AGAIN_S", 0.01)
    path = tmp_path / "wake_listener.json"

    def make(audio, score=0.0, words="Wake up, Jarvis.", **config):
        path.write_text(json.dumps({"on": True, "port": 8123, **config}), encoding="utf-8")
        ears, opened = _Ears(audio, score, words), []
        listener = wl.Listener(path, ears=lambda _c: ears, is_up=lambda port: bool(opened), busy=lambda: False,
                               launch=opened.append, look_every=0.01)
        threading.Timer(1.5, lambda: path.write_text(json.dumps({"on": False}), encoding="utf-8")).start()
        return SimpleNamespace(listener=listener, ears=ears, opened=opened)
    return make


def test_after_two_claps_a_quieter_name_is_enough(listening):
    assert CLAPPED_CANDIDATE < 0.02 < CANDIDATE
    plain = listening(sound(room(3.0)), score=0.02)
    assert plain.listener.run() == "off" and plain.ears.looked == 0             # without claps, too quiet
    clapped = listening(claps_at([0.35]), score=0.02)
    assert clapped.listener.run() == "opened" and clapped.ears.looked == 1


def test_after_two_claps_the_words_are_looked_at_even_if_the_name_scored_nothing(listening, monkeypatch):
    monkeypatch.setattr(wl, "CLAP_LOOK_AFTER_S", 0.0)
    it = listening(claps_at([0.35]), score=0.0)
    assert it.listener.run() == "opened" and it.ears.looked == 1


def test_two_claps_and_something_else_said_does_not_open_it(listening, monkeypatch):
    monkeypatch.setattr(wl, "CLAP_LOOK_AFTER_S", 0.0)
    it = listening(claps_at([0.35]), score=0.0, words="Nice one.")
    assert it.listener.run() == "off" and it.opened == [] and it.ears.looked == 1   # looked once, not over and over


def test_only_after_two_claps_means_the_words_alone_do_nothing(listening):
    it = listening(sound(room(3.0)), score=0.6, clap_only=True)
    assert it.listener.run() == "off" and it.opened == [] and it.ears.looked == 0
    clapped = listening(claps_at([0.35]), score=0.6, clap_only=True)
    assert clapped.listener.run() == "opened"


def test_without_the_setting_the_words_alone_still_open_it(listening):
    assert listening(sound(room(3.0)), score=0.6).listener.run() == "opened"


def test_what_was_said_is_still_never_written_down(listening, caplog, monkeypatch):
    monkeypatch.setattr(wl, "CLAP_LOOK_AFTER_S", 0.0)
    caplog.set_level("INFO")
    listening(claps_at([0.35]), score=0.0, words="the secret plan").listener.run()
    assert "secret" not in caplog.text and "two claps" in caplog.text


# -- the setting --------------------------------------------------------------------------------------------------
class Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value, actor=""):
        self.values[key] = json.loads(json.dumps(value))
        return value


def test_the_setting_reaches_the_listener(tmp_path, monkeypatch):
    monkeypatch.setattr(wu.WakeUp, "can_listen", lambda self: {"ok": True, "why": ""})
    store = Store()
    store.values["voice"] = {"wake_model": "hey_jarvis", "tts_voice": "kept"}
    up = wu.WakeUp(SimpleNamespace(DATA_DIR=tmp_path, PORT=8123, WHISPER_MODEL="base.en"), store, None)

    async def go():
        await up.write_config()
        before = json.loads(up.config_path.read_text(encoding="utf-8"))
        state = await up.set_clap_only(True)
        after = json.loads(up.config_path.read_text(encoding="utf-8"))
        return before, state, after
    loop = asyncio.new_event_loop()
    try:
        before, state, after = loop.run_until_complete(go())
    finally:
        loop.close()
    assert before["clap_only"] is False and after["clap_only"] is True and state["clap_only"] is True
    assert store.values["voice"]["tts_voice"] == "kept"                         # the other voice settings stay


def test_the_screen_has_the_switch_and_the_route_takes_it():
    screen = (ROOT / "frontend" / "src" / "components" / "WakeUpSettings.tsx").read_text(encoding="utf-8")
    assert "Only after two claps" in screen and "clap_only" in screen
    routes = (ROOT / "backend" / "api" / "wake_up_routes.py").read_text(encoding="utf-8")
    assert "clap_only: Optional[bool]" in routes and "set_clap_only" in routes


def test_the_running_jarvis_listens_more_readily_after_two_claps_too():
    source = (ROOT / "backend" / "voice" / "hotword.py").read_text(encoding="utf-8")
    assert "claps.feed(frame)" in source and "score >= candidate" in source
    assert "CLAPPED_CANDIDATE if now - clapped_at <= CLAP_WINDOW_S else wake_phrase.CANDIDATE" in source


def test_the_detector_needs_nothing_new():
    source = (ROOT / "backend" / "voice" / "claps.py").read_text(encoding="utf-8")
    imports = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert sorted(imports) == sorted(["from __future__ import annotations", "from collections import deque",
                                      "from typing import Deque, Optional", "import numpy as np"])
