"""The time-of-day mood: sleepy late at night, brighter in the morning -- by the PC's clock, faked here.

From the owner's UI prompt: the voice and the animations react to the time of day (late at night: slower,
softer, short lines), confirmations and safety prompts are never skipped because of it, and there's a setting
to turn it off or force one, and a test hook to fake the clock.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend.services import mood

from .test_pc_speaker import _Store as _PcStore, _Voice as _PcVoice, card  # noqa: F401 (card is a fixture)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def at(hour, minute=0):
    return datetime(2026, 12, 17, hour, minute)


@pytest.fixture
def clock():
    """Wind the PC's clock to any time; put the real one back afterwards."""
    def wind(hour, minute=0):
        mood.set_clock(lambda: at(hour, minute))
    yield wind
    mood.set_clock(None)


@pytest.mark.parametrize("hour, minute, expected", [
    (23, 0, "night"), (22, 0, "night"), (0, 30, "night"), (4, 59, "night"),
    (5, 0, "morning"), (8, 15, "morning"), (10, 59, "morning"),
    (11, 0, "day"), (14, 0, "day"), (16, 59, "day"),
    (17, 0, "evening"), (21, 59, "evening"),
])
def test_the_hour_picks_the_mood(hour, minute, expected):
    assert mood.mood_at(at(hour, minute)) == expected


def test_the_clock_hook_drives_the_current_mood(clock):
    clock(23)
    assert mood.current({"mode": "auto"}) == "night"
    clock(7, 30)
    assert mood.current({"mode": "auto"}) == "morning"
    mood.set_clock(None)
    assert mood.now().year >= 2026, "the real clock is back"


def test_the_setting_turns_it_off_or_holds_one(clock):
    clock(23)
    assert mood.current({"mode": "off"}) is None
    assert mood.current({"mode": "morning"}) == "morning", "held, whatever the hour"
    assert mood.current({"mode": "nonsense"}) == "night", "an unknown value is auto"
    assert mood.current(None) == "night" and mood.current({}) == "night"
    from backend.db.settings_store import DEFAULTS

    assert DEFAULTS["mood"] == {"mode": "auto"}


def test_the_late_night_voice_is_slower_lower_and_quieter():
    night = mood.voice_args("night")
    assert night == {"rate": "-12%", "pitch": "-4Hz", "volume": "-18%"}
    assert mood.voice_args("day") == {"rate": "+0%", "pitch": "+0Hz", "volume": "+0%"}
    assert mood.voice_args(None) == {"rate": "+0%", "pitch": "+0Hz", "volume": "+0%"}, "off: plain"
    assert mood.voice_args("morning")["rate"] == "+6%"
    assert mood.voice_args("night", rate=1.2)["rate"] == "+6%", "on top of the owner's own speed"


def test_describe_says_the_mood_and_the_pc_time(clock):
    clock(23, 5)
    said = mood.describe({"mode": "auto"})
    assert said["mood"] == "night" and said["mode"] == "auto" and said["pc_time"].endswith("23:05:00")
    assert said["voice"]["rate"] < 1


# -- what JARVIS is told ----------------------------------------------------------------------------------
class _Store:
    def __init__(self, data=None):
        self.data = data or {}

    def get_cached(self, key, default=None):
        return self.data.get(key, default)

    async def get(self, key, default=None):
        return self.data.get(key, default)


def _prompts(monkeypatch, data):
    from backend.ai import prompt
    from backend.ai.tools import build_registry

    async def no_context(*a, **k):
        return ""

    monkeypatch.setattr(prompt, "_live_context", no_context)
    store = _Store(data)
    settings = SimpleNamespace(ASSISTANT_NAME="JARVIS", OWNER_NAME="Sam", local_only=False)
    personality = {"tone": "composed", "response_length": "concise"}
    compact = _run(prompt.build_compact_prompt(settings, personality, None, store))
    full = _run(prompt.build_system_prompt(settings, personality, "", build_registry({"settings_store": store}),
                                           None, store))
    return compact, full


def test_late_at_night_the_prompt_asks_for_a_sleepy_manner_and_keeps_every_rule(monkeypatch, clock):
    clock(23)
    compact, full = _prompts(monkeypatch, {})
    for prompt_text in (compact, full):
        assert "late at night" in prompt_text and "mm, it's late" in prompt_text
        assert "never skip, shorten or soften a confirmation" in prompt_text
    assert "NEVER invent numbers" in compact and "Operating rules:" in full, "the rules are untouched"


def test_in_the_day_or_off_or_in_ultron_mode_there_is_no_mood_line(monkeypatch, clock):
    clock(13)
    compact, full = _prompts(monkeypatch, {})
    assert "late at night" not in compact + full and "It's morning" not in compact + full
    clock(23)
    compact, full = _prompts(monkeypatch, {"mood": {"mode": "off"}})
    assert "late at night" not in compact + full
    compact, full = _prompts(monkeypatch, {"ultron": {"on": True}})
    assert "late at night" not in compact + full, "Ultron's manner wins"


def test_a_held_morning_is_bright(monkeypatch, clock):
    clock(23)
    compact, _ = _prompts(monkeypatch, {"mood": {"mode": "morning"}})
    assert "It's morning" in compact and "late at night" not in compact


# -- how it sounds -----------------------------------------------------------------------------------------
def test_the_speak_route_uses_the_mood_voice(monkeypatch, clock):
    from backend.api import ai_routes
    from backend.container import container

    made = []

    class Voice:
        async def synthesise(self, text, voice=None, rate=1.0, **shaped):
            made.append(shaped)
            return b"mp3"

    monkeypatch.setitem(container.services, "voice", Voice())
    monkeypatch.setitem(container.services, "settings_store", _Store({}))
    clock(23)
    _run(ai_routes.speak(ai_routes.SpeakRequest(text="Done."), user={}))
    assert made[-1] == {"pitch": "-4Hz", "volume": "-18%", "rate_arg": "-12%"}
    monkeypatch.setitem(container.services, "settings_store", _Store({"mood": {"mode": "off"}}))
    _run(ai_routes.speak(ai_routes.SpeakRequest(text="Done again.", rate=1.1), user={}))
    assert made[-1] == {"pitch": "+0Hz", "volume": "+0%", "rate_arg": "+10%"}


@pytest.mark.asyncio
async def test_the_pc_speaker_sounds_sleepy_at_night_too(card, clock):
    from backend.voice import pc_speaker as ps

    made = []

    class Voice(_PcVoice):
        async def synthesise(self, text, voice=None, rate=1.0, **shaped):
            made.append(shaped)
            return b"mp3"

    speaker = ps.PcSpeaker(Voice(), _PcStore({"rate": 1.0}))
    try:
        clock(23)
        assert await speaker.say("All done.") is True
        assert made[-1] == {"pitch": "-4Hz", "volume": "-18%", "rate_arg": "-12%"}
        clock(13)
        assert await speaker.say("All done again.") is True
        assert made[-1] == {}, "in the day it speaks as it always did"
    finally:
        speaker.close()


def test_the_edge_voice_takes_the_pitch_and_volume(monkeypatch):
    """The real synthesise passes them to edge-tts (its Communicate takes rate, volume and pitch)."""
    import edge_tts

    from backend.voice.service import VoiceService

    seen = {}

    class Communicate:
        def __init__(self, text, voice, **kwargs):
            seen.update(kwargs)

        async def stream(self):
            yield {"type": "audio", "data": b"mp3"}

    monkeypatch.setattr(edge_tts, "Communicate", Communicate)
    service = VoiceService.__new__(VoiceService)
    service._tts_error, service._tts_ok_at = None, 0.0
    _run(service.synthesise("Hello.", "en-GB-RyanNeural", 1.0, pitch="-4Hz", volume="-18%", rate_arg="-12%"))
    assert seen == {"rate": "-12%", "pitch": "-4Hz", "volume": "-18%"}
    _run(service.synthesise("Hello.", "en-GB-RyanNeural", 1.25))
    assert seen == {"rate": "+25%", "pitch": "+0Hz", "volume": "+0%"}, "plain speech is unchanged"
