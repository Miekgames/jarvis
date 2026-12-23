"""3.0 one voice: JARVIS speaks from one place at a time -- the PC's speakers or one screen. A new line in one place
stops whatever it was saying in another; the same line asked for by a second place isn't said twice, out of step.
(Several places used to talk over each other.)"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from backend.core.events import Events
from backend.voice import pc_speaker as ps
from backend.voice import service as vs
from tests.test_pc_speaker import _Store, _Voice, card  # noqa: F401  (card is a fixture)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def heard(monkeypatch):
    events = []
    monkeypatch.setattr(vs.bus, "publish", lambda name, data=None, **_: events.append((name, data or {})))
    return events


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(vs.time, "monotonic", lambda: now[0])
    return now


def hushes(events):
    return [data["speaker"] for name, data in events if name == Events.VOICE_HUSH]


def test_the_same_line_is_said_once(heard, clock):
    voice = vs.VoiceService(None, None, None)
    assert voice.speaking_started("Your call with Sam is in twenty minutes.", "screenA") is True
    assert voice.speaking_started("Your call with Sam is in twenty minutes.", "screenB") is False, "said already"
    assert voice.floor_holder == "screenA" and hushes(heard) == []
    assert voice.speaking_ended(False, "screenA") is True and voice.floor_holder == ""
    clock[0] += 2
    assert voice.speaking_started("Your call with Sam is in twenty minutes.", "screenB") is False, \
        "a moment later it's still the same line arriving late"
    clock[0] += vs.SAME_LINE_S
    assert voice.speaking_started("Your call with Sam is in twenty minutes.", "screenB") is True
    assert voice.speaking_started("Your call with Sam is in twenty minutes.", "screenB") is True, \
        "the same place may say it again"


def test_a_new_line_takes_over_and_the_other_stops(heard, clock):
    voice = vs.VoiceService(None, None, None)
    voice.speaking_started("The oven timer is done.", "screenA")
    clock[0] += 1
    assert voice.speaking_started("Sam just emailed you.", "screenB") is True
    assert hushes(heard) == ["screenA"]
    # A stops and says so: that changes nothing, B is the one talking.
    assert voice.speaking_ended(True, "screenA") is False
    assert voice.speaking and voice.speaking_text == "Sam just emailed you." and voice.floor_holder == "screenB"
    assert voice.speaking_ended(False, "screenB") is True and not voice.speaking


def test_the_pc_and_a_screen_take_turns(heard, clock):
    voice = vs.VoiceService(None, None, None)
    voice.speaking_started("Here's the weather.", "screenA")
    assert voice.take_floor("pc", "Your meeting starts in five minutes.") is True
    assert hushes(heard) == ["screenA"]
    voice.speaking_started("Done.", "screenA")
    assert hushes(heard) == ["screenA", "pc"]
    assert voice.take_floor("pc", "Done.") is False, "the screen is already saying it"
    assert voice.release_floor("pc") is False and voice.floor_holder == "screenA"


def test_the_wake_word_stops_everyone(heard, clock):
    voice = vs.VoiceService(None, None, None)
    voice.speaking_started("A long answer…", "screenA")
    assert voice.speaking_ended(interrupted=True) is True and voice.floor_holder == ""


def test_a_page_closed_mid_line_doesnt_hold_on(heard, clock):
    voice = vs.VoiceService(None, None, None)
    voice.speaking_started("A long answer…", "screenA")
    clock[0] += vs.FLOOR_MAX_S + 1
    assert voice.speaking_started("Something new.", "screenB") is True
    assert hushes(heard) == [], "nobody to stop"


def test_the_pc_and_a_screen_tidy_a_line_differently_but_its_the_same_line():
    assert vs.line_key("**Checked off** Pull Ups. 13 left!") == vs.line_key("Checked off Pull Ups, 13 left")
    assert vs.line_key("") == ""


async def test_the_screen_is_told_to_stay_quiet(monkeypatch, heard):
    from backend.api import ai_routes

    voice = vs.VoiceService(None, None, None)
    orchestrator = SimpleNamespace(state="idle")
    orchestrator.set_state = lambda state: setattr(orchestrator, "state", state)
    monkeypatch.setattr(ai_routes, "container", SimpleNamespace(
        get=lambda name: {"voice": voice, "orchestrator": orchestrator, "hotword": None}.get(name)))
    ask = ai_routes.VoiceStateRequest
    first = await ai_routes.voice_state(ask(state="speaking_start", text="Hello there.", speaker="sA"), user={})
    assert first.get("go") is not False and orchestrator.state == "speaking"
    second = await ai_routes.voice_state(ask(state="speaking_start", text="Hello there.", speaker="sB"), user={})
    assert second["go"] is False
    third = await ai_routes.voice_state(ask(state="speaking_start", text="Something else.", speaker="sB"), user={})
    assert third.get("go") is not False and hushes(heard) == ["sA"]
    await ai_routes.voice_state(ask(state="speaking_end", interrupted=True, speaker="sA"), user={})
    assert orchestrator.state == "speaking", "the stopped screen ending doesn't end B"
    await ai_routes.voice_state(ask(state="speaking_end", speaker="sB"), user={})
    assert orchestrator.state == "idle"


class _FloorVoice(_Voice):
    def __init__(self, allow=True):
        super().__init__()
        self.allow, self.floor_holder, self.taken, self.released = allow, "", [], []

    def take_floor(self, speaker, text=""):
        self.taken.append(speaker)
        if self.allow:
            self.floor_holder = speaker
        return self.allow

    def release_floor(self, speaker=""):
        self.released.append(speaker)
        if speaker and self.floor_holder != speaker:
            return False
        self.floor_holder = ""
        return True


async def test_the_pc_leaves_a_line_to_the_screen_already_saying_it(card):
    voice = _FloorVoice(allow=False)
    speaker = ps.PcSpeaker(voice, _Store())
    try:
        assert await speaker.say("Done.") is True, "it's being said"
        assert card.played == [] and voice.elsewhere == []
    finally:
        speaker.close()


async def test_the_pc_stops_when_a_screen_takes_over(card, monkeypatch):
    import backend.integrations.discord_voice as dv

    monkeypatch.setattr(dv, "mp3_to_pcm", lambda mp3: np.zeros((ps.RATE * 5, 2), dtype=np.int16).tobytes())
    card.delay = 0.02
    voice = _FloorVoice()
    speaker = ps.PcSpeaker(voice, _Store())
    try:
        talking = asyncio.ensure_future(speaker.say("A long answer about the weather this week."))
        await asyncio.sleep(0.3)
        voice.floor_holder = "screenA"                  # a screen started a new line
        assert await asyncio.wait_for(talking, 2) is False
        assert sum(card.played) < ps.RATE * 5
        assert voice.done == 0, "the screen is talking now, so JARVIS hasn't stopped talking"
    finally:
        speaker.close()


async def test_the_pc_lets_go_when_its_done(card):
    voice = _FloorVoice()
    speaker = ps.PcSpeaker(voice, _Store())
    try:
        assert await speaker.say("Checked off Pull Ups.") is True
        assert voice.taken == ["pc"] and voice.released == ["pc"] and voice.done == 1
    finally:
        speaker.close()


def test_the_screens_side():
    talk = (ROOT / "frontend/src/lib/voice.ts").read_text(encoding="utf-8")
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    panels = (ROOT / "frontend/src/components/Panels.tsx").read_text(encoding="utf-8")
    assert "readonly speakerId" in talk and "speaker: this.speakerId" in talk
    start = talk.index("const verdict = await this.reportState('speaking_start', text);")
    assert talk.index("if (verdict && verdict.go === false)") > start
    assert talk.index("this.speaking = true;", start) > talk.index("verdict.go === false"), \
        "it stays quiet before it starts"
    assert "hush(speaker: string)" in talk and "this.stopSpeaking();" in talk
    assert "case 'jarvis.voice.hush':" in store and "voice.hush(" in store
    assert "One voice: JARVIS speaks from one place at a time" in panels
