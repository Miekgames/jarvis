"""3.0 personality styles: four ready-made ways for JARVIS to talk, words that nudge one part a step, the same undo
as every other setting, and the local model told about formality and humour too."""
from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai import prompt
from backend.ai.orchestrator import Orchestrator
from backend.ai.tools import control_tools, personality_tools
from backend.ai.tools.personality_tools import style_said
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.services import personality as styles

ROOT = Path(__file__).resolve().parents[1]
USUAL = {"name": "JARVIS", "address_user_as": "", "tone": "composed", "formality": "formal", "humour": 0.2,
         "response_length": "concise", "custom_instructions": "", "description": "", "emojis": True}


class Store:
    def __init__(self, **changes):
        self.data = {"personality": {**USUAL, **changes}}

    async def get(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    async def set(self, key, value):
        self.data[key] = copy.deepcopy(value)

    async def patch(self, key, updates):
        self.data.setdefault(key, {}).update(updates)
        return self.data[key]

    def get_cached(self, key, default=None):
        return self.data.get(key, default)


class Audit:
    def __init__(self):
        self.records = []

    async def record(self, action, subject="", detail=None, **_):
        self.records.append((action, subject, detail or {}))


@pytest.fixture(autouse=True)
def fresh_undo(monkeypatch):
    monkeypatch.setattr(control_tools, "_CHANGES", [])


def mine(store):
    return store.data["personality"]


@pytest.mark.parametrize("said, means", [
    ("be my coach", ("style", "coach")),
    ("talk like a friend", ("style", "friend")),
    ("be my friend", ("style", "friend")),
    ("use the coach style", ("style", "coach")),
    ("switch to the straight to the point style", ("style", "straight")),
    ("set your personality to coach", ("style", "coach")),
    ("be yourself again", ("style", "usual")),
    ("go back to your usual personality", ("style", "usual")),
    ("what personality styles do you have?", ("styles", "")),
    ("What personalities can you do", ("styles", "")),
    ("be more playful", ("adjust", "humour:more")),
    ("from now on, be more playful", ("adjust", "humour:more")),
    ("be funnier", ("adjust", "humour:more")),
    ("more jokes", ("adjust", "humour:more")),
    ("fewer jokes", ("adjust", "humour:less")),
    ("stop joking", ("adjust", "humour:less")),
    ("be serious", ("adjust", "humour:less")),
    ("be more formal", ("adjust", "formality:more")),
    ("be less formal", ("adjust", "formality:less")),
    ("Jarvis, can you be a bit more casual please", ("adjust", "formality:less")),
    ("talk less", ("adjust", "length:less")),
    ("say less", ("adjust", "length:less")),
    ("keep it short", ("adjust", "length:less")),
    ("talk more", ("adjust", "length:more")),
    ("be more detailed", ("adjust", "length:more")),
    ("be straight to the point", ("style", "straight")),
    ("get straight to the point from now on", ("style", "straight")),
    ("be direct", ("style", "straight")),
    ("be brief", ("style", "straight")),
])
def test_the_words(said, means):
    assert style_said(said) == means
    assert style_said(said.replace("'", "’")) == means


@pytest.mark.parametrize("said", ["tell me more", "say more", "be quiet", "be careful", "be honest", "talk to me",
                                  "be right back", "more detail", "more playful", "be straight with me",
                                  "get the mail", "be ready at five", "what's the time",
                                  "keep it short and send it to Sam", "make your answers shorter"])
def test_words_that_are_not_these(said):
    assert style_said(said) is None


def test_the_usual_is_what_jarvis_starts_as():
    assert styles.style_of(USUAL) == "usual"
    assert "JARVIS (the usual)" in styles.summary(USUAL)
    assert styles.style_of({**USUAL, "description": "a pirate"}) == "", "the owner's own words aren't a style"
    assert styles.style_of({**USUAL, "humour": 0.5}) == ""
    assert "Your own mix: a composed tone" in styles.summary({**USUAL, "humour": 0.5})
    assert "Your own mix: an encouraging tone" in styles.summary({**USUAL, "tone": "encouraging"})
    assert {s["key"] for s in styles.listed()} == {"usual", "friend", "coach", "straight"}
    assert all(s["example"] and s["blurb"] for s in styles.listed())


async def test_a_style_sets_every_part_and_undo_puts_it_back():
    store = Store(description="a pirate", humour=0.8)
    done, said = await styles.apply_style(store, "coach")
    assert done and said.startswith("Coach from now on") and "put aside" in said and "undo that" in said
    assert {k: mine(store)[k] for k in styles.KNOBS} == styles.STYLES["coach"]["set"]
    assert mine(store)["description"] == ""
    assert styles.style_of(mine(store)) == "coach"
    done, said = await control_tools.undo_last(store)
    assert done and "a pirate" in said
    assert mine(store)["description"] == "a pirate" and mine(store)["humour"] == 0.8


async def test_already_in_it_and_unknown_ones():
    store = Store()
    assert await styles.apply_style(store, "usual") == (True, "I'm already in the JARVIS (the usual) style.")
    done, said = await styles.apply_style(store, "pirate")
    assert not done and "Coach" in said and "Straight to the point" in said
    assert (await styles.apply_style(store, "the friend style"))[0]
    assert styles.style_of(mine(store)) == "friend"


async def test_one_step_at_a_time():
    store = Store()
    assert (await styles.adjust(store, "humour", "more"))[1].startswith("A bit more humour")
    assert mine(store)["humour"] == 0.4
    for _ in range(2):
        await styles.adjust(store, "humour", "less")
    assert mine(store)["humour"] == 0.0
    assert (await styles.adjust(store, "humour", "less"))[1] == "No jokes already."
    for _ in range(5):
        await styles.adjust(store, "humour", "more")
    assert mine(store)["humour"] == 1.0
    assert "already" in (await styles.adjust(store, "humour", "more"))[1]

    assert (await styles.adjust(store, "formality", "more"))[1] == "I'm already as formal as I get."
    await styles.adjust(store, "formality", "less")
    assert mine(store)["formality"] == "neutral"
    await styles.adjust(store, "formality", "less")
    assert mine(store)["formality"] == "casual"
    assert (await styles.adjust(store, "formality", "less"))[1] == "I'm already as casual as I get."

    assert (await styles.adjust(store, "length", "less"))[1].startswith("My answers are already as short as they go;")
    await styles.adjust(store, "length", "more")
    await styles.adjust(store, "length", "more")
    assert mine(store)["response_length"] == "detailed"
    assert "already" in (await styles.adjust(store, "length", "more"))[1]
    assert not (await styles.adjust(store, "volume", "more"))[0]

    done, said = await control_tools.undo_last(store)
    assert done and mine(store)["response_length"] == "balanced", "undo takes back the last step"


async def test_set_your_personality_to_a_style_or_a_step_or_words():
    store = Store()
    await control_tools.set_personality_text(store, "coach")
    assert styles.style_of(mine(store)) == "coach"
    await control_tools.set_personality_text(store, "more playful")
    assert mine(store)["humour"] == 0.5
    await control_tools.set_personality_text(store, "calm, dry wit, a bit like a butler")
    assert mine(store)["description"] == "calm, dry wit, a bit like a butler", "a description is still a description"
    await control_tools.set_personality_text(store, "encouraging")
    assert mine(store)["tone"] == "encouraging", "the new tone is a tone word too"


def world():
    store = Store()
    registry = ToolRegistry(ToolContext(settings_store=store, audit=Audit()))
    control_tools.register(registry)
    personality_tools.register(registry)
    return store, registry


async def test_the_commands():
    store, registry = world()
    done = await registry.dispatch("personality_style", {"style": "friend"})
    assert done.ok and styles.style_of(mine(store)) == "friend"
    step = await registry.dispatch("personality_adjust", {"knob": "humour", "direction": "less"})
    assert step.ok and mine(store)["humour"] == 0.4
    listed = await registry.dispatch("personality_styles", {})
    assert listed.ok and "Coach:" in listed.message and "Right now: Your own mix" in listed.message
    bad = await registry.dispatch("personality_style", {"style": "pirate"})
    assert not bad.ok
    for name in ("personality_style", "personality_adjust", "personality_styles"):
        assert registry.get(name).permission in (None, ""), "changing how JARVIS talks needs no permission"


async def test_said_plainly_it_happens_without_the_model():
    store, registry = world()
    me = SimpleNamespace(registry=registry, settings_store=store)
    said = await Orchestrator._plain_setting(me, "be my coach", None)
    assert said.startswith("Coach from now on")
    said = await Orchestrator._plain_setting(me, "what's your personality?", None)
    assert "The Coach style" in said
    said = await Orchestrator._plain_setting(me, "be more casual", None)
    assert "casual" in said and mine(store)["formality"] == "casual"
    said = await Orchestrator._plain_setting(me, "undo that", None)
    assert mine(store)["formality"] == "neutral" and "Back to how I talked before" in said


def test_the_local_model_hears_about_formality_and_humour():
    usual = prompt._manner(USUAL, "Sam")
    assert not any("casual" in line.lower() or "jokes" in line.lower() for line in usual), "the usual adds nothing"
    relaxed = prompt._manner({**USUAL, "formality": "casual", "humour": 0.0}, "Sam")
    assert any(line.startswith("- Talk casually") for line in relaxed)
    assert "- No jokes or wisecracks." in relaxed
    funny = prompt._manner({**USUAL, "formality": "neutral", "humour": 0.6}, "Sam")
    assert any("Plain and natural" in line for line in funny)
    assert any(line.startswith("- Humour is welcome") and "confirmations" in line for line in funny)
    assert "encouraging" in prompt._TONE
    assert prompt._manner({**USUAL, "tone": "encouraging"}, "Sam")[0] == f"- Manner: {prompt._TONE['encouraging']}"
    assert control_tools.SETTINGS["tone"][3]["upbeat"] == "encouraging"


async def test_settings_screen_route(monkeypatch):
    from fastapi import HTTPException

    from backend.api import config_routes

    store, audit = Store(), Audit()
    monkeypatch.setattr(config_routes, "container",
                        SimpleNamespace(get=lambda name: {"settings_store": store, "audit": audit}[name]))
    info = await config_routes.personality_styles(user={})
    assert info["current"] == "usual" and len(info["styles"]) == 4
    done = await config_routes.personality_style(config_routes.StyleRequest(style="straight"), user={})
    assert done["current"] == "straight" and done["message"].startswith("Straight to the point from now on")
    assert audit.records[-1][:2] == ("personality.style", "straight")
    with pytest.raises(HTTPException) as refused:
        await config_routes.personality_style(config_routes.StyleRequest(style="pirate"), user={})
    assert refused.value.status_code == 400


def test_the_screen_and_help():
    panels = (ROOT / "frontend/src/components/Panels.tsx").read_text(encoding="utf-8")
    picker = (ROOT / "frontend/src/components/panels/PersonalityStyles.tsx").read_text(encoding="utf-8")
    assert "<PersonalityStyles personality={personality} />" in panels
    assert '<option value="encouraging">Encouraging</option>' in panels
    assert "formality: e.target.value" in panels and 'label="Humour"' in panels and 'label="Emojis"' in panels
    assert "key={`description:" in panels, "the description box shows it was put aside"
    assert "'/personality/style'" in picker and "For example:" in picker and "aria-pressed" in picker
    helped = (ROOT / "backend/services/help.py").read_text(encoding="utf-8")
    assert "'personality_style')" in helped and "'personality_adjust')" in helped
