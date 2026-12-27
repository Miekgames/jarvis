"""Saying "activate sleep mode" puts ORION to sleep, exactly like the button (2.2 fix).

The owner: "i say activate sleep mode, but orion doesnt turn it on, i have to manually push the button".
It reached set_mode("sleep"), which only switched a quiet-notifications profile and said "Sleep mode
active" with the screen still on, and the real sleep_mode command was held back because "activate"
isn't a word for stopping something. Every test here checks the state, not the reply.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.ai.tools.work_tools import sleep_said
from backend.services.presence import PresenceService

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("said", [
    "activate sleep mode", "Activate sleep mode.", "sleep mode", "sleep mode on", "turn on sleep mode",
    "go to sleep", "sleep", "Orion, go to sleep", "hey orion sleep mode", "enter sleep mode", "go into sleep mode",
    "switch to sleep mode", "start sleep mode please", "sleep now", "time to sleep", "you can go to sleep now",
    "put yourself in sleep mode", "night night",
])
def test_saying_sleep(said):
    assert sleep_said(said) == ("sleep_mode", {"action": "sleep"})


@pytest.mark.parametrize("said", [
    "wake up", "Wake up!", "orion wake up", "wake", "turn off sleep mode", "exit sleep mode", "stop sleep mode",
    "sleep mode off", "deactivate sleep mode", "end sleep mode",
])
def test_saying_wake(said):
    assert sleep_said(said) == ("sleep_mode", {"action": "wake"})


@pytest.mark.parametrize("said", [
    "wake me up at 6 tomorrow morning", "put my computer to sleep", "how much sleep did I get", "I can't sleep",
    "what is sleep mode", "remind me to sleep at 11", "sleep mode settings", "my phone's in sleep mode",
])
def test_not_mistaken_for_it(said):
    assert sleep_said(said) is None


async def test_the_plain_chain_routes_them():
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said("activate sleep mode", None) == ("sleep_mode", {"action": "sleep"})
    assert await assist_said("wake up", None) == ("sleep_mode", {"action": "wake"})


@pytest.fixture
def seen(monkeypatch):
    from backend.services import presence as presence_module

    events = []
    monkeypatch.setattr(presence_module.bus, "publish",
                        lambda kind, data, source="": events.append((str(getattr(kind, "value", kind)), data)))
    return events


@pytest.fixture
async def presence(db, settings, settings_store, activity):
    return PresenceService(db, settings, settings_store, activity)      # no screen: the display is left alone


@pytest.fixture
async def modes(db, settings_store, activity, presence):
    from backend.services.modes import ModeService

    service = ModeService(db, settings_store, activity)
    await service.bootstrap()
    service.presence = presence
    return service


def _registry(**services):
    from backend.ai.tools import build_registry

    return build_registry(services)


async def test_saying_it_puts_orion_to_sleep_like_the_button(presence, settings_store, seen):
    from backend.ai.tools.assist_phrases import assist_said

    registry = _registry(presence=presence, settings_store=settings_store)
    tool, args = await assist_said("activate sleep mode", None)
    done = await registry.dispatch(tool, args)
    assert done.ok and await presence.is_sleeping() and await settings_store.get("sleeping") is True
    told = [data for kind, data in seen if kind == "orion.sleep"]
    assert told and told[-1]["reason"] == "voice", "the screen is told, as with the button"

    tool, args = await assist_said("wake up", None)
    assert (await registry.dispatch(tool, args)).ok and not await presence.is_sleeping()
    assert any(kind == "orion.wake" for kind, _ in seen)


async def test_set_mode_sleep_is_the_real_sleep(presence, modes, settings_store, seen):
    registry = _registry(presence=presence, modes=modes, settings_store=settings_store)
    done = await registry.dispatch("set_mode", {"mode": "Sleep mode"})
    assert done.ok and await presence.is_sleeping(), "the bug: it said so and stayed awake"
    assert "Sleep mode active" not in done.message
    await presence.wake()


async def test_choosing_the_sleep_mode_is_the_real_sleep(presence, modes, settings_store):
    before = await settings_store.get("notifications")
    record = await modes.activate("sleep")
    assert record["sleeping"] and await presence.is_sleeping()
    assert await settings_store.get("notifications") == before, "no critical-only notifications left behind"
    assert await modes.active() != "sleep"
    await presence.wake()
    other = await modes.activate("focus")
    assert other["key"] == "focus" and not await presence.is_sleeping()


async def test_camera_has_its_own_switch(presence, modes, settings_store):
    registry = _registry(presence=presence, modes=modes, settings_store=settings_store)
    refused = await registry.dispatch("set_mode", {"mode": "camera"})
    assert not refused.ok and "_mode with on true" in refused.message
    # Ultron mode is gone (3.0): asking for it is no mode at all.
    assert not (await registry.dispatch("set_mode", {"mode": "ultron"})).ok


async def test_camera_phrases_change_its_state(settings_store):
    from types import SimpleNamespace

    from backend.ai.tools.assist_phrases import assist_said
    from backend.services import camera_mode

    class Asker:
        async def request(self, **kwargs):
            return True

    camera = camera_mode.CameraMode({"vision": object(), "settings_store": settings_store,
                                     "permissions": SimpleNamespace(allowed=lambda key: True)})
    registry = _registry(settings_store=settings_store, confirmations=Asker(), camera=camera,
                         hub=SimpleNamespace(client_count=1))
    assert await assist_said("activate ultron mode", None) is None, "gone in 3.0"

    tool, args = await assist_said("activate camera mode", None)
    assert (await registry.dispatch(tool, args)).ok and camera.on
    tool, args = await assist_said("stop camera mode", None)
    assert (await registry.dispatch(tool, args)).ok and not camera.on


def test_activate_counts_as_asking_for_it():
    from backend.ai.understand import allowed

    assert allowed("sleep_mode", "activate sleep mode") and allowed("sleep_mode", "wake up")
    assert not allowed("sleep_mode", "I'm done with my essay"), "still never from unrelated words"


def test_the_screen_goes_to_sleep_like_the_button():
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'orion.sleep':\n      set({ sleeping: true, state: 'sleep', cameraOn: false, panel: null });" in \
        store.replace("\r\n", "\n")
