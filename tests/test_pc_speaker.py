"""The PC answering its own wake word out loud: a chime when it hears "Orion",
the reply from its speakers, "Sorry, I didn't catch that" when nothing usable
followed -- and recording that ends when the owner stops, even with music or
other voices in the room."""
from __future__ import annotations

import asyncio
import glob
import sys
import time
import types
import wave

import numpy as np
import pytest

from backend.core.events import Events, bus
from backend.voice import hotword as hw
from backend.voice import pc_speaker as ps

FIX = "tests/fixtures/wakeword"


class _SoundCard:
    """Stands in for sounddevice: records what would have come out of the speakers."""

    def __init__(self, delay=0.0):
        self.played = []
        self.delay = delay
        card = self

        class Stream:
            def __init__(self, samplerate, channels, dtype):
                assert (samplerate, channels, dtype) == (ps.RATE, ps.CHANNELS, "int16")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def write(self, chunk):
                card.played.append(len(chunk))
                if card.delay:
                    time.sleep(card.delay)

        self.module = types.SimpleNamespace(OutputStream=Stream, query_devices=lambda kind=None: {"name": "Speakers"})


class _Voice:
    def __init__(self):
        self.said, self.elsewhere, self.done = [], [], 0

    async def synthesise(self, text, voice=None, rate=1.0, **mood):
        self.said.append((text, rate))
        return b"mp3"

    def speaking_elsewhere(self, text):
        self.elsewhere.append(text)

    def done_speaking_elsewhere(self):
        self.done += 1


class _Store:
    def __init__(self, voice=None):
        self.voice = voice or {}

    def get_cached(self, key, default=None):
        return self.voice if key == "voice" else default


@pytest.fixture
def card(monkeypatch):
    made = _SoundCard()
    monkeypatch.setitem(sys.modules, "sounddevice", made.module)
    import backend.integrations.discord_voice as dv

    monkeypatch.setattr(dv, "mp3_to_pcm", lambda mp3: np.zeros((ps.RATE // 2, 2), dtype=np.int16).tobytes())
    return made


async def test_the_reply_is_spoken_from_the_pc(card):
    voice = _Voice()
    speaker = ps.PcSpeaker(voice, _Store({"rate": 1.2}))
    try:
        assert await speaker.say("Checked off Pull Ups. 13 left on **Workout**.") is True
        assert voice.said[0][1] == 1.2, "the voice speed setting is used"
        assert "**" not in voice.said[0][0], "written formatting isn't read out"
        assert voice.elsewhere and voice.done == 1, "the wake word knows ORION is talking"
        assert sum(card.played) == ps.RATE // 2
    finally:
        speaker.close()


async def test_the_chime_plays_and_the_recording_waits_for_it(card):
    speaker = ps.PcSpeaker(_Voice(), _Store())
    try:
        assert speaker.chime() > ps.CHIME_S
        await asyncio.sleep(0.2)
        assert card.played, "the chime came out of the speakers"
    finally:
        speaker.close()


@pytest.mark.parametrize("settings", [{"pc_speaks": False}, {"enabled": False}])
async def test_switched_off_it_stays_quiet(card, settings):
    speaker = ps.PcSpeaker(_Voice(), _Store(settings))
    try:
        assert speaker.chime() == 0.0
        assert await speaker.say("hello") is False
        assert speaker.missed("nothing could be made out") is None
        assert card.played == []
    finally:
        speaker.close()


async def test_talking_over_it_stops_it(monkeypatch):
    slow = _SoundCard(delay=0.02)
    monkeypatch.setitem(sys.modules, "sounddevice", slow.module)
    import backend.integrations.discord_voice as dv

    monkeypatch.setattr(dv, "mp3_to_pcm", lambda mp3: np.zeros((ps.RATE * 5, 2), dtype=np.int16).tobytes())
    speaker = ps.PcSpeaker(_Voice(), _Store())
    try:
        speaking = asyncio.ensure_future(speaker.say("a long answer"))
        await asyncio.sleep(0.15)
        bus.publish(Events.SPEAKING_STOP, {"reason": "wake word"}, source="hotword")
        assert await asyncio.wait_for(speaking, 3) is False, "stopped early"
        assert sum(slow.played) < ps.RATE * 5
    finally:
        speaker.close()


async def test_nothing_said_closes_quietly_but_mumbling_gets_a_sorry(card):
    speaker = ps.PcSpeaker(_Voice(), _Store())
    try:
        assert speaker.missed("nothing was said after the wake word") == "closing"
        assert speaker.missed("nothing could be made out") == "sorry"
        assert speaker.missed("could not transcribe that: boom") == "sorry"
    finally:
        speaker.close()


# -- the wake word's side ------------------------------------------------------------

def _hotword():
    from tests.test_hotword import _service

    return _service()


def test_hearing_the_name_chimes_and_skips_the_chime_in_the_recording():
    service = _hotword()
    service.on_heard = lambda: 0.3
    assert service._fire(0.97) is True
    # Counted in frames since the ORION rebrand (a slow start to recording kept the chime in): 0.3 s of them.
    from backend.voice.hotword import FRAME, SAMPLE_RATE
    assert service._skip_frames * FRAME / SAMPLE_RATE >= 0.3


def test_a_missed_command_is_said_out_loud():
    service = _hotword()
    missed = []
    service.on_missed = missed.append
    service._publish_command("", "nothing could be made out")
    assert missed == ["nothing could be made out"]
    service._publish_command("open spotify", "")
    assert missed == ["nothing could be made out"], "a heard command isn't a miss"


def test_a_near_miss_is_logged(caplog):
    import logging

    service = _hotword()
    with caplog.at_level(logging.INFO, logger="orion.hotword"):
        for score, at in ((0.31, 0.0), (0.42, 0.1), (0.05, 0.2), (0.01, 2.0)):
            service._note_near_miss(score, 0.5, at)
    assert "near miss (best score 0.42, needed 0.50)" in caplog.text


# -- recording ends when they stop, music or not --------------------------------------

def _load(path):
    with wave.open(path) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    loud = np.where(np.abs(audio) > 200)[0]
    return audio[loud[0]:loud[-1] + 1]


def _overshoot(command, background):
    rng = np.random.default_rng(3)
    n = int(16000 * 0.4) + len(command) + 16000 * 15
    audio = background(n, rng)
    audio[int(16000 * 0.4):int(16000 * 0.4) + len(command)] += command
    pre = background(int(16000 * 1.2), rng)
    frames = lambda a: [np.clip(a[i:i + hw.FRAME], -32768, 32767).astype(np.int16)
                        for i in range(0, len(a) - hw.FRAME, hw.FRAME)]
    boundary = hw.SpeechBoundary(preroll=frames(pre))
    end = (int(16000 * 0.4) + len(command)) / 16000
    for i, frame in enumerate(frames(audio)):
        verdict = boundary.feed(frame)
        if verdict != "speaking" and verdict != "waiting":
            return verdict, (i + 1) * hw.FRAME / 16000 - end
    return "never", None


def _music(n, rng):
    t = np.arange(n) / 16000
    return sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330, 440)) * 90 + \
        (np.sin(2 * np.pi * 2 * t) > 0.6) * rng.normal(0, 1, n) * 400


def test_music_in_the_room_doesnt_keep_it_recording():
    """It recorded for 8 to 14 seconds with music on; it should stop about a second after them."""
    commands = [_load(p) for p in sorted(glob.glob(f"{FIX}/neg_*.wav"))[:6]]
    assert commands, "speech fixtures missing"
    for command in commands:
        verdict, over = _overshoot(command, _music)
        assert verdict == "done" and 0 <= over < 1.6, (verdict, over)


def test_quiet_speech_is_still_heard_over_music():
    for command in [_load(p) * 0.5 for p in sorted(glob.glob(f"{FIX}/neg_*.wav"))[:4]]:
        verdict, over = _overshoot(command, _music)
        assert verdict == "done" and over >= 0, "a quieter voice is neither lost nor cut short"
