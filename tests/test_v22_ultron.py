"""2.2 Ultron mode: red, raw and over the top -- and exactly as safe.

From the owner: "first it asks if you really want to turn it on, select yes, and the app
turns from blue to red, it becomes raw and unfiltered, and it does everything more than
it needs to do."
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import ultron

ROOT = Path(__file__).resolve().parents[1]


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _Store:
    def __init__(self, data=None):
        self.data = data or {}
        self.patches = []

    def get_cached(self, key, default=None):
        return self.data.get(key, default)

    async def get(self, key, default=None):
        return self.data.get(key, default)

    async def patch(self, key, updates, actor="user"):
        self.patches.append((key, updates, actor))
        self.data[key] = {**self.data.get(key, {}), **updates}
        return self.data[key]


class _Confirmations:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


def _registry(store, answer=True):
    from backend.ai.tools import build_registry

    confirmations = _Confirmations(answer)
    return build_registry({"settings_store": store, "confirmations": confirmations}), confirmations


# -- asking first ----------------------------------------------------------------------------------------------
def test_turning_it_on_asks_first_and_only_yes_turns_it_on():
    store = _Store({"ultron": {"on": False}})
    registry, asked = _registry(store, answer=False)
    refused = _run(registry.dispatch("ultron_mode", {"on": True}))
    assert not refused.ok and not ultron.is_on(store), "No: nothing changes"
    card = asked.asked[-1]
    assert card["always"] is True and card["summary"].startswith("Are you sure you want to turn on Ultron mode?")
    assert "safety stays the same" in card["summary"]

    registry, asked = _registry(store, answer=True)
    done = _run(registry.dispatch("ultron_mode", {"on": True}))
    assert done.ok and ultron.is_on(store) and store.patches[-1] == ("ultron", {"on": True}, "ultron")


def test_turning_it_off_never_asks():
    store = _Store({"ultron": {"on": True}})
    registry, asked = _registry(store, answer=False)
    done = _run(registry.dispatch("ultron_mode", {"on": False}))
    assert done.ok and not ultron.is_on(store) and asked.asked == []
    assert done.message == "Back to JARVIS. Blue again."


def test_the_ask_cant_be_skipped():
    from backend.ai.tools.registry import ASK_WHEN

    assert ASK_WHEN["ultron_mode"]({"on": True}) and not ASK_WHEN["ultron_mode"]({"on": False})
    store = _Store({"ultron": {"on": False}})
    registry, asked = _registry(store, answer=False)
    _run(registry.dispatch("ultron_mode", {"on": True}, skip_confirmation=True))
    assert asked.asked and not ultron.is_on(store), "not even a caller that skips confirmations"


# -- saying it -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, on", [
    ("activate Ultron mode", True), ("Ultron mode", True), ("turn on ultron", True), ("Jarvis, ultron mode on", True),
    ("engage Ultron mode please", True), ("become Ultron", True), ("switch to Ultron mode", True),
    ("turn off Ultron mode", False), ("deactivate ultron", False), ("back to JARVIS", False),
    ("go back to normal", False), ("JARVIS mode", False), ("ultron mode off", False), ("exit ultron mode", False),
])
def test_saying_it(said, on):
    from backend.ai.tools.ultron_tools import ultron_said

    tool, args = ultron_said(said)
    assert tool == "ultron_mode" and args["on"] is on     # "back to normal" also says normal: True (the alpha1 test)


@pytest.mark.parametrize("said", ["who is ultron?", "watch Age of Ultron tonight", "is jarvis better than ultron"])
def test_just_talking_about_ultron(said):
    from backend.ai.tools.ultron_tools import ultron_said

    assert ultron_said(said) is None


# -- raw, over the top, same safety -----------------------------------------------------------------------------
def test_the_persona_keeps_every_safety_rule():
    block = ultron.full_block("Sam")
    for kept in ("confirmation cards", "Security Guardian", "honesty rules", "refuse what you'd refuse",
                 "don't do things Sam didn't ask for", "normal voice", "never at Sam", "three options"):
        assert kept in block, kept
    short = " ".join(ultron.compact_lines("Sam"))
    for kept in ("confirmation cards", "Never do what wasn't asked", "never at Sam", "normal voice"):
        assert kept in short, kept


def _settings():
    return SimpleNamespace(ASSISTANT_NAME="JARVIS", OWNER_NAME="Sam", local_only=False)


def _prompts(on, monkeypatch):
    from backend.ai import prompt

    async def no_context(*a, **k):
        return ""

    monkeypatch.setattr(prompt, "_live_context", no_context)
    store = _Store({"ultron": {"on": on}})
    personality = {"tone": "composed", "response_length": "concise", "custom_instructions": "Call me boss."}
    from backend.ai.tools import build_registry

    registry = build_registry({"settings_store": store})
    compact = _run(prompt.build_compact_prompt(_settings(), personality, None, store))
    full = _run(prompt.build_system_prompt(_settings(), personality, "", registry, None, store))
    return compact, full


def test_the_prompts_switch_persona(monkeypatch):
    compact, full = _prompts(True, monkeypatch)
    assert "ULTRON MODE" in compact and "chief of staff" not in compact
    assert "one or two sentences" not in compact, "the 'concise' length is Ultron's to overdo"
    assert "Call me boss." in compact, "standing instructions still count"
    assert "NEVER invent numbers" in compact, "the rules are untouched"
    assert "You are ULTRON now" in full and "Operating rules:" in full and "chief of staff" not in full
    compact, full = _prompts(False, monkeypatch)
    assert "ULTRON" not in compact and "one or two sentences" in compact
    assert "ULTRON" not in full and "Voice and manner:" in full


def test_off_by_default():
    from backend.db.settings_store import DEFAULTS

    assert DEFAULTS["ultron"] == {"on": False}
    assert not ultron.is_on(_Store()) and not ultron.is_on(None)


# -- red ------------------------------------------------------------------------------------------------------
def _src(rel):
    return (ROOT / "frontend/src" / rel).read_text(encoding="utf-8")


def test_the_screen_turns_red_and_back():
    fader = _src("components/ThemeFader.tsx")
    assert "const target = ultron ? ULTRON : showing" in fader, "fades to red through the usual fade"
    assert "classList.toggle('ultron', ultron)" in fader
    assert "accent: '#ff3b30'" in _src("state/skillColours.ts")
    css = _src("styles/global.css")
    assert "html.ultron { --glow-rgb: 255, 59, 48;" in css
    assert "rgba(90, 210, 255, " not in css, "every cyan glow follows the mode"
    badge = _src("components/UltronBadge.tsx")
    assert "Back to JARVIS" in badge and "updateSetting('ultron', { ...ultron, on: false })" in badge
    assert "<UltronBadge />" in _src("App.tsx")


def test_help_and_understanding():
    from backend.ai.understand import _ASKS_FOR
    from backend.services.help import SECTIONS

    assert "ultron_mode" in _ASKS_FOR and "camera_highlight" in _ASKS_FOR
    tools = {line.tool for section in SECTIONS for line in section.lines}
    assert {"ultron_mode", "camera_highlight"} <= tools
