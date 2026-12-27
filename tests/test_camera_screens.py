"""3.0: camera mode opens only on the screen that asked.

From the owner, 2026-12-23: "only on the screen that asked, each version that everyone has should always be
seperate". Before this, "activate camera mode" turned camera mode on in every open ORION screen at once, and any
screen that couldn't open a camera switched it off for all of them. Now each screen (one browser tab) makes up its
own id, sends it with what it asks, and camera mode names the one screen it's on. Nothing real is opened here: the
camera, the vision model and the screens are stand-ins.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from backend.core.ws import Connection, WebSocketHub
from backend.security import context as security_context
from backend.services import camera_mode
from backend.services.camera_mode import CameraMode

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend" / "src"


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _src(rel: str) -> str:
    return (FRONT / rel).read_text(encoding="utf-8")


class _Vision:
    async def describe_frame(self, *a, **k):
        return ""


class _Permissions:
    def allowed(self, key):
        return True


class _Orchestrator:
    active_conversation_id = "conv1"

    async def _save_message(self, *a, **k):
        return "m1"


class _Store:
    def get_cached(self, key, default=None):
        return default


def _hub(*screens):
    """A hub with these screens connected, oldest first: (screen id, on this PC?). Made inside a running loop: a
    connection's queue needs one, and after other tests there may be no current loop to find."""
    async def made():
        hub = WebSocketHub()
        for screen, here in screens:
            hub._connections.add(Connection(None, 1, here=here, screen=screen))
        return hub
    return _run(made())


def _camera(hub=None):
    services = {"vision": _Vision(), "permissions": _Permissions(), "orchestrator": _Orchestrator(),
                "settings_store": _Store()}
    if hub is not None:
        services["hub"] = hub
    return CameraMode(services)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(camera_mode, "CURRENT", None)        # building one sets the global: don't leak "on"
    request = security_context._REQUEST.set(None)
    origin = security_context._ORIGIN.set({})
    yield
    security_context._REQUEST.reset(request)
    security_context._ORIGIN.reset(origin)


@pytest.fixture()
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(camera_mode.bus, "publish", lambda kind, data, source="": seen.append((kind, data)))
    return seen


# -- the screen's id ---------------------------------------------------------------------------------------------
def test_a_screen_id_is_kept_only_when_it_looks_like_one():
    assert security_context.clean_screen("s-0f3a9c2e-1b2d-4e5f-8a9b-0c1d2e3f4a5b") == \
        "s-0f3a9c2e-1b2d-4e5f-8a9b-0c1d2e3f4a5b"
    assert security_context.clean_screen("  s-abc123  ") == "s-abc123"
    for bad in ("", None, "abc", "s-<script>", "s-" + "a" * 80, "../../etc", "s-abc 123"):
        assert security_context.clean_screen(bad) == "", bad


def test_the_request_carries_the_screen_that_sent_it():
    security_context.set_origin(local=True, screen="s-phone-123")
    assert security_context.screen() == "s-phone-123"
    security_context.begin("activate camera mode", source="text")
    assert security_context.current()["screen"] == "s-phone-123"
    assert security_context.screen() == "s-phone-123"
    security_context.set_origin(local=True)                  # voice / a text: no screen
    security_context.begin("activate camera mode", source="wake_word")
    assert security_context.screen() == ""
    security_context.set_origin(local=True, screen="not a screen id!")
    assert security_context.screen() == ""


# -- which screen ------------------------------------------------------------------------------------------------
def test_the_screen_that_asked_wins():
    hub = _hub(("s-pc-tab-1", True), ("s-phone-1", False))
    assert hub.pick_screen("s-phone-1") == "s-phone-1"
    assert hub.pick_screen("s-pc-tab-1") == "s-pc-tab-1"


def test_with_no_screen_asking_the_newest_one_on_the_pc():
    hub = _hub(("s-pc-old", True), ("s-pc-new", True), ("s-phone-1", False))
    assert hub.pick_screen("") == "s-pc-new"
    assert _hub(("s-phone-1", False), ("s-phone-2", False)).pick_screen("") == "s-phone-2"
    assert _hub().pick_screen("") == ""
    assert _hub(("", True)).pick_screen("") == "", "an old page with no id isn't picked"


# -- camera mode --------------------------------------------------------------------------------------------------
def test_camera_mode_names_the_screen_that_asked(events):
    camera = _camera(_hub(("s-pc-1", True), ("s-phone-1", False)))
    security_context.set_origin(local=False, screen="s-phone-1")
    result = _run(camera.start())
    assert result["on"] is True
    assert events[-1] == ("camera.mode", {"on": True, "look_every_s": camera_mode.LOOK_EVERY_S,
                                          "screen": "s-phone-1"})
    assert _run(camera.status())["screen"] == "s-phone-1"


def test_said_out_loud_it_opens_on_the_pc_screen(events):
    camera = _camera(_hub(("s-pc-1", True), ("s-phone-1", False)))
    security_context.set_origin(local=True)
    security_context.begin("activate camera mode", source="wake_word")
    _run(camera.start())
    assert events[-1][1]["screen"] == "s-pc-1"


def test_asked_again_on_another_screen_it_moves_there(events):
    camera = _camera(_hub(("s-pc-1", True), ("s-phone-1", False)))
    security_context.set_origin(local=True, screen="s-pc-1")
    _run(camera.start())
    security_context.set_origin(local=True, screen="s-pc-1")
    assert _run(camera.start())["message"] == "Camera mode is already on."
    assert len(events) == 1, "asked twice on the same screen: nothing new is sent"
    security_context.set_origin(local=False, screen="s-phone-1")
    assert _run(camera.start())["message"] == "Camera mode is on this screen now."
    assert events[-1] == ("camera.mode", {"on": True, "look_every_s": camera_mode.LOOK_EVERY_S,
                                          "screen": "s-phone-1"})
    security_context.set_origin(local=True)                  # by voice while it's on: it stays where it is
    assert _run(camera.start())["message"] == "Camera mode is already on."
    assert camera.screen == "s-phone-1"


def test_stopping_names_the_screen_and_forgets_it(events):
    camera = _camera(_hub(("s-pc-1", True)))
    security_context.set_origin(local=True, screen="s-pc-1")
    _run(camera.start())
    _run(camera.stop())
    assert events[-1][0] == "camera.mode" and events[-1][1]["on"] is False
    assert events[-1][1]["screen"] == "s-pc-1"
    assert camera.screen == "" and _run(camera.status())["screen"] == ""


# -- the wiring: where the screen's id comes in -------------------------------------------------------------------
def test_every_request_and_the_live_connection_carry_the_screen():
    app = (ROOT / "backend" / "app.py").read_text(encoding="utf-8")
    assert 'screen=(request.headers.get("x-orion-screen") or request.headers.get("x-jarvis-screen", ""))' in app
    chat = (ROOT / "backend" / "api" / "ai_routes.py").read_text(encoding="utf-8")
    assert 'asking_screen = (request.headers.get("x-orion-screen") or request.headers.get("x-jarvis-screen", ""))' in chat
    assert "screen=asking_screen)" in chat, "the turn runs on its own: it must set the screen again"
    routes = (ROOT / "backend" / "api" / "core_routes.py").read_text(encoding="utf-8")
    assert 'screen=clean_screen(websocket.query_params.get("screen"))' in routes

    api = _src("lib/api.ts")
    assert api.count("'X-Orion-Screen': SCREEN_ID") == 2, "requests and the chat stream"
    assert "headers.set('X-Orion-Screen', SCREEN_ID);" in api, "raw requests too"
    assert "/ws?screen=${encodeURIComponent(SCREEN_ID)}" in api
    # The screen header comes after ...init, so a request's own options can't drop it.
    request = api[api.index("async function request"):api.index("export const api")]
    assert request.index("...init,") < request.index("headers: {")


def test_the_screen_keeps_its_id_through_a_reload_and_only_takes_its_own_camera():
    screen = _src("lib/screen.ts")
    assert "window.sessionStorage.getItem(KEY)" in screen, "one id per tab, kept through a reload"
    assert re.search(r"const SHAPE = /\^\[A-Za-z0-9_-\]\{6,64\}\$/;", screen), "the same shape the PC accepts"
    assert "return !screen || screen === SCREEN_ID;" in screen

    store = _src("state/store.ts")
    case = store[store.index("case 'camera.mode': {"):]
    case = case[:case.index("break;")]
    assert "const on = !!event.data.on && forThisScreen(event.data.screen);" in case
    app = _src("App.tsx")
    assert "if (status.on && forThisScreen(status.screen)) useStore.setState({ cameraOn: true });" in app
