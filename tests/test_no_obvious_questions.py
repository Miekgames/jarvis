"""v3 idea 54: no obvious questions (ai/obvious.py) -- JARVIS doesn't ask what it already knows or can plainly see."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from backend.ai import obvious, prompt


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Store:
    def __init__(self, data=None):
        self.data = data or {}

    def get_cached(self, key, default=None):
        return self.data.get(key, default)

    async def get(self, key, default=None):
        return self.data.get(key, default)


class _Db:
    async def fetch_all(self, sql, params=()):
        return []

    async def fetch_value(self, sql, params=(), default=None):
        return default


SETTINGS = SimpleNamespace(ASSISTANT_NAME="JARVIS", OWNER_NAME="Sam", local_only=False)


def test_both_prompts_have_the_rule(monkeypatch):
    from backend.ai.tools import build_registry

    async def no_context(*a, **k):
        return ""

    monkeypatch.setattr(prompt, "_live_context", no_context)
    store = _Store()
    personality = {"tone": "composed", "response_length": "concise"}
    compact = _run(prompt.build_compact_prompt(SETTINGS, personality, None, store))
    full = _run(prompt.build_system_prompt(SETTINGS, personality, "", build_registry({"settings_store": store}), None, store))
    for text in (compact, full):
        assert obvious.OBVIOUS in text
    assert "what's on their screen or in view of the camera" in obvious.OBVIOUS


def test_where_home_is_is_a_fact_it_has():
    facts = _run(prompt._live_context(_Db(), _Store({"weather_location": "Leeds"}), SETTINGS))
    assert "- Home: Leeds (what “the weather”, “near me” and “around here” mean" in facts


def test_a_found_place_reads_as_its_name():
    from backend.services.weather import place_name

    place = {"name": "Leeds", "admin1": "England", "country": "United Kingdom", "latitude": 53.8, "longitude": -1.55}
    lines = _run(obvious.known_lines(_Store({"weather_location": place})))
    assert lines == [f"- Home: {place_name(place)} (what “the weather”, “near me” and “around here” mean unless they "
                     f"name a place)"]


def test_nothing_known_nothing_said():
    assert _run(obvious.known_lines(_Store())) == []
    assert _run(obvious.known_lines(None)) == []


def test_in_show_mode_home_stays_private(monkeypatch):
    from backend.services import show_mode

    monkeypatch.setattr(show_mode, "hushed", lambda store: True)
    facts = _run(prompt._live_context(_Db(), _Store({"weather_location": "Leeds"}), SETTINGS))
    assert "Leeds" not in facts
