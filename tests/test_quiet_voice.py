"""A normal voice from across the room is heard (2.5.1): the command after the name, the name itself when the
wake word isn't sure, and short answers. Recorded computer voices and made-up sound: no microphone is opened."""
from __future__ import annotations

import asyncio
import sys
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from backend.ai.tools import control_tools
from backend.core.events import Events
from backend.db.settings_store import DEFAULTS
from backend.voice import hotword as hw
from backend.voice import wake_phrase

FIX = Path(__file__).resolve().parent / "fixtures" / "wakeword"
RATE = hw.SAMPLE_RATE


def said(name, level):
    with wave.open(str(FIX / f"{name}.wav")) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    loud = np.where(np.abs(audio) > 200)[0]
    audio = audio[loud[0]:loud[-1] + 1]
    speaking = np.abs(audio) > np.abs(audio).max() * 0.1
    return audio * (level / np.sqrt((audio[speaking] ** 2).mean()))


def frames(audio):
    return [np.clip(audio[i:i + hw.FRAME], -32768, 32767).astype(np.int16)
            for i in range(0, len(audio) - hw.FRAME, hw.FRAME)]


def room(seconds, noise=15.0, seed=4):
    return np.random.default_rng(seed).normal(0, noise, int(seconds * RATE))


def listen(level, command="neg_cpu__David", name="pos_hey_jarvis__David", noise=15.0):
    """The name, then a command, both as loud as `level`: what the recorder makes of it, and when it stopped."""
    first, then = said(name, level), said(command, level)
    audio = room(1 + (len(first) + len(then)) / RATE + 0.4 + 6, noise)
    at = RATE
    audio[at:at + len(first)] += first
    start = at + len(first) + int(0.1 * RATE)
    audio[start + int(0.3 * RATE):start + int(0.3 * RATE) + len(then)] += then
    heard = frames(audio)
    k = start // hw.FRAME
    boundary = hw.SpeechBoundary(preroll=heard[max(0, k - hw.PREROLL_FRAMES):k], before=heard[max(0, k - 46):k])
    for i, frame in enumerate(heard[k:], k):
        verdict = boundary.feed(frame)
        if verdict in ("done", "nothing"):
            return verdict, (i + 1) * hw.FRAME - (start + int(0.3 * RATE) + len(then))
    return "never", 0


@pytest.mark.parametrize("who", ["David", "Zira"])
@pytest.mark.parametrize("level", [1500, 300, 120, 70])
def test_a_command_is_heard_however_quietly_the_name_was_said(who, level):
    verdict, after = listen(level, f"neg_cpu__{who}", f"pos_hey_jarvis__{who}")
    assert verdict == "done"
    assert 0 < after < 2.5 * RATE                                  # to the end of it, and not much longer


def test_an_empty_room_is_still_nothing():
    quiet = frames(room(8))
    name = frames(said("pos_hey_jarvis__David", 70))
    boundary = hw.SpeechBoundary(preroll=name[-hw.PREROLL_FRAMES:], before=frames(room(2)) + name)
    assert boundary.gain > 5 and boundary.room < 30                  # the name fills the pre-roll, not the room
    assert next(v for v in map(boundary.feed, quiet) if v not in ("waiting", "speaking")) == "nothing"


def test_how_much_louder_it_is_made():
    def gain(level, **more):
        pre = np.concatenate([room(0.6), np.full(int(0.6 * RATE), float(level))])
        return hw.SpeechBoundary(preroll=frames(pre), **more).gain

    assert gain(3000) == 1.0                                       # talk close by: as it was
    assert 3 < gain(300) < 5
    assert gain(40) == hw.MOST_GAIN
    assert hw.SpeechBoundary().gain == 1.0                          # nothing to go by
    # The button, before anything was said: by how loud they were the last time, if that's known.
    assert hw.SpeechBoundary(preroll=frames(room(1.2))).gain == 1.0
    assert hw.SpeechBoundary(preroll=frames(room(1.2)), voice=300).gain == 4.0
    # A tap on the desk isn't a voice.
    tap = room(1.2)
    tap[8000:9000] += 20000
    assert hw.SpeechBoundary(preroll=frames(tap)).gain == 1.0


def test_an_answer_to_a_question_goes_by_how_loud_they_were():
    """No pre-roll then (it's ORION's own voice): a quiet yes is heard, and something much quieter isn't one."""
    def answer(level, voice):
        boundary = hw.SpeechBoundary(voice=voice, lead_in=3)
        audio = np.concatenate([room(0.4), said("neg_cpu__David", level), room(5, seed=9)])
        return next(v for v in map(boundary.feed, frames(audio)) if v not in ("waiting", "speaking"))

    assert answer(90, 100) == "done"
    assert answer(1500, 0) == "done"
    assert hw.SpeechBoundary(voice=400).least == 100.0 and hw.SpeechBoundary(voice=5000).least == 0.0
    assert answer(60, 800) == "nothing"                             # the TV in the next room


# -- is the name being called? --------------------------------------------------------------
@pytest.mark.parametrize("words, after", [
    ("Orion.", ""), ("ORION", ""), ("Hey Orion!", ""), ("Orion, what's the weather today?", "what's the weather today"),
    ("oryan turn the lights off", "turn the lights off"), ("O'Ryan, turn the lights off", "turn the lights off"), ("I'm not sure. Orion, what time is it?", "what time is it"),
    ("Orion. Play some music.", "Play some music"), ("Okay, Orion, can you hear me?", "can you hear me"),
])
def test_called(words, after):
    assert wake_phrase.called(words) == after


@pytest.mark.parametrize("words", [
    "", None, "I was telling Orion about it yesterday.", "I was telling Orion about it. Orion.",
    "Orion is pretty useful.", "Orion said no.", "Orion's voice is nice.", "Orion’s voice", "Orionville is a town.",
    "Travis, pass me that.", "The jar is nice, but the nervous guy dropped it.", "Orion. " * 20,
])
def test_not_called(words):
    assert wake_phrase.called(words) is None


# -- the whole loop, with made-up sound -------------------------------------------------------
class _Voice:
    speaking, speaking_text, speaking_ended_at = False, "", 0.0

    def __init__(self, texts, wait):
        self.texts, self.wait, self.asked = list(texts), wait, []

    async def transcribe_samples(self, samples, background=False):
        self.asked.append(len(samples))
        await asyncio.sleep(self.wait)
        return self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]


class _Anything:
    async def record(self, *args, **kwargs):
        self.said = getattr(self, "said", []) + [args[0]]


@pytest.fixture
async def play(monkeypatch):
    """`await play(sound, scores, texts)`: the real loop, fed `sound`, with the wake word giving `scores`."""
    started = []

    async def run(sound, scores, texts, *, wait=0.01, quiet=True, chime=0.0, setup=None, key="hey_mycroft"):
        # key: these feed the wake word's scores through a made-up openWakeWord model, so they listen with one of
        # its models; key="orion" listens for the name by its words instead (voice/name_spotter.py, 3.0).
        chunks = frames(sound)
        box = SimpleNamespace(at=0, got=[], missed=[], chimes=0, events=[], service=None)

        class Stream:
            def __init__(self, **_):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, _n):
                time.sleep(0.003)
                if box.at >= len(chunks):
                    raise OSError("the end of the recording")
                box.at += 1
                return chunks[box.at - 1].reshape(-1, 1), False

        class Model:
            def __init__(self, **_):
                pass

            def predict(self, _frame):
                return {"hey": scores.get(box.at - 1, 0.0)}

            def reset(self):
                pass

        monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(
            InputStream=Stream, query_devices=lambda *a, **k: {"name": "Made up", "max_input_channels": 1}))
        monkeypatch.setitem(sys.modules, "openwakeword", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "openwakeword.model", SimpleNamespace(Model=Model))
        monkeypatch.setattr(hw.bus, "publish", lambda kind, payload=None, **_: box.events.append((kind, payload)))
        voice = _Voice(texts, wait)
        service = hw.HotwordService(SimpleNamespace(), _Anything(), voice, _Anything(), None)
        service._remember_device = lambda *_: None
        service._model_key = key
        service._loop = asyncio.get_running_loop()
        service._capture_commands = True
        service.hears_quiet = lambda: quiet

        async def command(text):
            box.got.append(text)
        service.run_command = command
        service.on_missed = box.missed.append

        def heard():
            box.chimes += 1
            return chime
        service.on_heard = heard
        if setup:
            setup(service, voice)
        box.service, box.voice = service, voice
        started.append(service)
        thread = threading.Thread(target=service._run, args=(0,), daemon=True)
        thread.start()
        for _ in range(1000):
            if not thread.is_alive():
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        return box

    yield run
    for service in started:
        service._stop.set()


def scene(*parts, tail=6.0):
    """Seconds of a quiet room (numbers) and talk at a level ((name, level)), and the frame each talk ends at."""
    pieces, ends = [], []
    for part in parts + (tail,):
        piece = room(part) if not isinstance(part, tuple) else said(*part) + room(len(said(*part)) / RATE + 1)[:len(said(*part))]
        pieces.append(piece)
        if isinstance(part, tuple):
            ends.append(sum(map(len, pieces)) // hw.FRAME)
    return np.concatenate(pieces), ends


async def test_the_name_said_quietly_with_the_command_in_one_breath(play):
    sound, ends = scene(3.0, ("pos_jarvis_bare__David", 90), 0.2, ("neg_cpu__David", 90))
    box = await play(sound, {ends[0]: 0.2}, ["Orion, what is my CPU usage?"])
    assert box.got == ["what is my CPU usage?"]
    assert box.chimes == 1 and not box.missed
    wake = [p for kind, p in box.events if kind == Events.WAKE_WORD]
    assert len(wake) == 1 and wake[0]["score"] == 0.2


async def test_the_name_alone_then_the_command(play):
    sound, ends = scene(3.0, ("pos_jarvis_bare__Zira", 90), 2.2, ("neg_cpu__Zira", 90))
    box = await play(sound, {ends[0]: 0.12}, ["Orion.", "Orion. What is my CPU usage?"])
    assert box.got == ["What is my CPU usage?"] and box.chimes == 1


async def test_a_command_finished_while_the_name_was_looked_at(play):
    """A slow look: all of it is kept, and nothing more is waited for."""
    sound, ends = scene(3.0, ("pos_jarvis_bare__David", 90), 0.2, ("neg_cpu__David", 90), tail=20.0)
    box = await play(sound, {ends[0]: 0.2}, ["Orion, what is my CPU usage?"], wait=0.12)
    assert box.got == ["what is my CPU usage?"] and box.chimes == 1
    assert box.voice.asked[1] > box.voice.asked[0]


async def test_the_name_and_then_nothing(play):
    sound, ends = scene(3.0, ("pos_jarvis_bare__David", 90), tail=9.0)
    box = await play(sound, {ends[0]: 0.2}, ["Orion."])
    assert box.got == [] and box.chimes == 1
    assert box.missed == ["nothing was said after the wake word"]   # the closing tone, not "sorry"


@pytest.mark.parametrize("words", ["I was telling Orion about it.", "The service is nice.", ""])
async def test_ordinary_talk_is_left_alone(play, words):
    sound, ends = scene(3.0, ("neg_travis__David", 300))
    box = await play(sound, {ends[0]: 0.3}, [words])
    assert box.got == [] and box.chimes == 0 and box.missed == []
    assert not [p for kind, p in box.events if kind == Events.WAKE_WORD]


async def test_switched_off_only_a_sure_wake_word_counts(play):
    sound, ends = scene(3.0, ("pos_jarvis_bare__David", 90))
    box = await play(sound, {ends[0]: 0.3}, ["Orion."], quiet=False)
    assert box.chimes == 0 and box.voice.asked == []


async def test_its_own_voice_isnt_taken_for_the_owner(play):
    def just_spoke(_service, voice):
        voice.speaking_ended_at = time.time()
    sound, ends = scene(3.0, ("pos_jarvis_bare__David", 90))
    box = await play(sound, {ends[0]: 0.3}, ["Orion, good morning."], setup=just_spoke)
    assert box.chimes == 0 and box.got == []


async def test_a_look_that_takes_too_long_is_dropped(play, monkeypatch):
    monkeypatch.setattr(hw, "QUIET_WAIT_S", 0.05)
    sound, ends = scene(3.0, ("pos_jarvis_bare__David", 90))
    box = await play(sound, {ends[0]: 0.3}, ["Orion."], wait=0.15)
    assert box.chimes == 0 and box.service._heard is None


async def test_wake_up_orion_still_comes_first(play):
    woken = []

    def wake(service, _voice):
        async def show():
            woken.append(1)
        service.on_wake_phrase = show
    sound, ends = scene(3.0, ("pos_jarvis_bare__David", 90))
    box = await play(sound, {ends[0]: 0.3}, ["Orion, wake up."], setup=wake)
    assert woken == [1] and box.got == [] and box.chimes == 0


async def test_a_short_command_said_over_the_chime(play):
    sound, ends = scene(3.0, ("pos_hey_jarvis__David", 300), tail=9.0)
    sure = {ends[0]: 0.9, ends[0] + 1: 0.9}
    box = await play(sound, sure, ["Hey Orion, play some music."], chime=0.05)
    assert box.got == ["play some music."] and not box.missed
    for silence in ("Hey Orion.", "Hey Orion. Thank you.", ""):
        box = await play(sound, sure, [silence], chime=0.05)
        assert box.got == [] and box.missed == ["nothing was said after the wake word"]


@pytest.mark.parametrize("words, on", [
    ("turn off hearing me quietly", "off"), ("Turn on microphone sensitivity.", "on"),
    ("Orion, make my microphone more sensitive", "on"), ("make the mic less sensitive", "off"),
])
def test_it_can_be_switched_by_saying_so(words, on):
    setting, value = control_tools.plain_setting(words)
    assert value == on and control_tools.which_setting(setting) == "hearing quiet talk"
    assert control_tools.SETTINGS["hearing quiet talk"][:2] == ("voice", "wake_quiet")


def test_it_is_on_until_switched_off():
    assert DEFAULTS["voice"]["wake_quiet"] is True
    root = Path(__file__).resolve().parent.parent
    assert '"wake_quiet", True) is not False' in (root / "backend" / "container.py").read_text(encoding="utf-8")
    panel = (root / "frontend" / "src" / "components" / "panels" / "VoicePanel.tsx").read_text(encoding="utf-8")
    assert "flip('wake_quiet')" in panel


# -- the same, with "Orion" heard by its words (3.0: no openWakeWord model exists for the name) ----------------------
async def test_orion_said_quietly_with_the_command_in_one_breath(play):
    sound, _ = scene(3.0, ("pos_jarvis_bare__David", 90), 0.2, ("neg_cpu__David", 90))
    box = await play(sound, {}, ["Orion, what is my CPU usage?"], key="orion")
    assert box.got == ["what is my CPU usage?"] and box.chimes == 1 and not box.missed


async def test_orion_alone_then_the_command(play):
    sound, _ = scene(3.0, ("pos_jarvis_bare__Zira", 90), 2.2, ("neg_cpu__Zira", 90))
    box = await play(sound, {}, ["Orion.", "Orion. What is my CPU usage?"], key="orion")
    assert box.got == ["What is my CPU usage?"] and box.chimes == 1


async def test_orion_mentioned_in_passing_is_not_a_call(play):
    sound, _ = scene(3.0, ("neg_cpu__David", 90), tail=4.0)
    box = await play(sound, {}, ["I was telling Orion about it yesterday."], key="orion")
    assert box.got == [] and box.chimes == 0


async def test_orion_not_heard_when_quiet_voices_are_off(play):
    """The quieter mic off: talk this quiet isn't even looked at."""
    sound, _ = scene(3.0, ("pos_jarvis_bare__David", 90), 0.2, ("neg_cpu__David", 90))
    box = await play(sound, {}, ["Orion, what is my CPU usage?"], key="orion", quiet=False)
    assert box.got == [] and box.voice.asked == []


async def test_a_slow_start_to_recording_still_keeps_the_chime_out(play):
    """The first recording after start-up took 0.6 s to get ready, so by the clock the 0.05 s chime was over before
    a frame was read -- but the microphone had kept those frames. The chime is counted in frames now."""
    sound, ends = scene(3.0, ("pos_hey_jarvis__David", 300), tail=9.0)
    sure = {ends[0]: 0.9, ends[0] + 1: 0.9}
    real = hw.SpeechBoundary.__init__

    def slow(self, *a, **k):
        time.sleep(0.6)
        real(self, *a, **k)

    hw.SpeechBoundary.__init__ = slow
    try:
        box = await play(sound, sure, ["Hey Orion, play some music."], chime=0.05)
    finally:
        hw.SpeechBoundary.__init__ = real
    assert box.got == ["play some music."] and not box.missed
