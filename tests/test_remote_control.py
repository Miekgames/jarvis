"""JARVIS 2.0, stage 2: the Remote Control Engine.

Only for a task the owner started; a banner and Ctrl+Alt+End while in control;
paused the moment the owner touches the mouse; stopping always works; other
devices only what the owner authorized at the PC. These tests never move the
real mouse: the desktop, banner and hotkey are stand-ins.
"""
from __future__ import annotations

import asyncio
import contextvars
from types import SimpleNamespace

import pytest

from backend.remote import engine as engine_module
from backend.remote.devices import Devices
from backend.remote.engine import RemoteControl, Stopped
from backend.security import context as security_context
from backend.security import rules


class _Banner:
    def __init__(self):
        self.showing, self.said = False, []

    def show(self, text):
        self.showing = True
        self.said.append(text)

    def say(self, text):
        self.said.append(text)

    def state(self, state):
        self.said.append("state " + state)

    def hide(self):
        self.showing = False


class _Hotkey:
    registered = False

    def start(self):
        self.registered = True
        return True

    def stop(self):
        self.registered = False


class _Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value):
        self.values[key] = value


@pytest.fixture
def fake_desktop(monkeypatch):
    state = {"cursor": (100, 100), "tick": 1000}
    monkeypatch.setattr(engine_module.desktop, "cursor", lambda: state["cursor"])
    monkeypatch.setattr(engine_module.desktop, "tick", lambda: state["tick"])
    monkeypatch.setattr(engine_module.desktop, "last_input_tick", lambda: state["tick"])
    return state


async def _engine(db, tmp_path, enabled=True, guardian=None):
    rc = RemoteControl(db, _Store(), tmp_path)
    rc.banner, rc.hotkey, rc.available = _Banner(), _Hotkey(), True
    await rc.boot(guardian)
    if enabled:
        await rc.enable(local=True)
    return rc


# -- switching it on ------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_it_is_switched_on_only_at_the_pc_and_stays_on(db, tmp_path, fake_desktop):
    rc = await _engine(db, tmp_path, enabled=False)
    with pytest.raises(PermissionError):
        await rc.begin("open notepad")                               # off: nothing happens
    with pytest.raises(PermissionError):
        await rc.enable(local=False)                                 # not from the phone
    await rc.enable(local=True)
    assert rc.enabled and rc.store.values["remote_control"]["enabled"]
    assert not hasattr(rc, "disable")                                # there's no off switch


# -- a session ------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_banner_and_stop_key_while_in_control_and_gone_after(db, tmp_path, fake_desktop):
    rc = await _engine(db, tmp_path)
    await rc.begin("open notepad", "text")
    assert rc.banner.showing and rc.hotkey.registered and "Ctrl+Alt+End" in rc.banner.said[0]
    await rc.act("did a thing", lambda: None)
    await rc.end("done")
    assert not rc.banner.showing and not rc.hotkey.registered
    row = await db.fetch_one("SELECT goal, outcome, steps FROM remote_sessions")
    assert row["goal"] == "open notepad" and row["outcome"] == "done" and "did a thing" in row["steps"]


@pytest.mark.asyncio
async def test_the_owners_hand_wins(db, tmp_path, fake_desktop, monkeypatch):
    monkeypatch.setattr(engine_module, "SETTLE_S", 0.0)
    rc = await _engine(db, tmp_path)
    await rc.begin("tidy the desktop", "text")
    fake_desktop["cursor"] = (900, 700)                             # the owner moves the mouse
    await asyncio.sleep(0.5)
    assert rc.state == "paused" and "moved the mouse" in rc.pause_reason
    acting = asyncio.ensure_future(rc.act("next step", lambda: "ran"))
    await asyncio.sleep(0.4)
    assert not acting.done()                                         # held while paused
    await rc.resume()
    assert await acting == "ran"
    await rc.end("done")


@pytest.mark.asyncio
async def test_stopping_always_works_and_nothing_runs_after(db, tmp_path, fake_desktop):
    rc = await _engine(db, tmp_path)
    await rc.begin("tidy the desktop", "text")
    rc.session["running"] = True
    await rc.stop("you said stop")
    with pytest.raises(Stopped):
        await rc.act("one more", lambda: None)
    await rc.end("stopped")
    assert (await rc.stop("again"))["stopped"] is False              # nothing to stop: still fine


@pytest.mark.asyncio
async def test_a_lockdown_stops_it_and_refuses_new_ones(db, tmp_path, fake_desktop):
    from backend.security.guardian import Guardian

    guardian = Guardian(db, _Store())
    rc = await _engine(db, tmp_path, guardian=guardian)
    await rc.begin("tidy the desktop", "text")
    rc.session["running"] = True
    await guardian.lockdown("test")
    assert rc.state == "stopping"
    await rc.end("stopped")
    with pytest.raises(PermissionError):
        await rc.begin("again", "text")


@pytest.mark.asyncio
async def test_one_job_at_a_time(db, tmp_path, fake_desktop):
    rc = await _engine(db, tmp_path)
    await rc.begin("first", "text")
    with pytest.raises(RuntimeError):
        await rc.begin("second", "text")
    await rc.end("done")


# -- devices ------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_pairing_a_phone_with_a_code(db):
    devices = Devices(db)
    pairing = devices.start_pairing("phone")
    assert len(pairing["code"]) == 6
    with pytest.raises(PermissionError):
        await devices.pair("000000" if pairing["code"] != "000000" else "111111")
    device, token = await devices.pair(pairing["code"], "Sam's phone")
    assert device["can_control"] and (await devices.by_token(token))["id"] == device["id"]
    stored = await db.fetch_one("SELECT token_hash FROM remote_devices")
    assert token not in stored["token_hash"]                          # only a hash is kept
    with pytest.raises(PermissionError):
        await devices.pair(pairing["code"])                           # a code works once


@pytest.mark.asyncio
async def test_disconnecting_devices(db):
    devices = Devices(db)
    _, token = await devices.pair(devices.start_pairing()["code"])
    await devices.authorize_discord("12345", "Discord: Sam")
    assert await devices.revoke_all() == 2
    assert await devices.by_token(token) is None and await devices.find_discord("12345") is None


@pytest.mark.asyncio
async def test_an_expired_device_is_nobody(db):
    devices = Devices(db)
    device, token = await devices.pair(devices.start_pairing()["code"])
    await db.execute("UPDATE remote_devices SET expires_at = '2000-01-01' WHERE id = ?", (device["id"],))
    assert await devices.by_token(token) is None


# -- the device rule (fixed: the Guardian's AI can't argue past it) --------------------------------------
@pytest.mark.parametrize("tool,request_,expected", [
    ("do_on_pc", {"local": True}, "allow"),
    ("do_on_pc", {"local": False, "authorized": {"can_control": True}}, "allow"),
    ("do_on_pc", {"local": False, "authorized": {"can_view": True}}, "block"),
    ("do_on_pc", {"local": False, "authorized": {}}, "block"),
    ("pc_screenshot", {"local": False, "authorized": {"can_view": True}}, "allow"),
    ("pc_click", None, "block"),                                     # background work never takes the mouse
    ("remote_stop", {"local": False, "authorized": {}}, "allow"),     # stopping always works
])
def test_device_rule(tool, request_, expected):
    assert rules.rule_devices(tool, request_).action == expected


def test_stop_pause_and_disconnect_work_even_in_a_lockdown():
    for tool in ("remote_stop", "remote_pause", "remote_disconnect", "security_lockdown"):
        assert rules.check(tool, {}, "", "low", locked=True).action == "allow", tool


# -- saying it -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,tool", [
    ("on my PC, open Notepad and write a shopping list", "do_on_pc"),
    ("use my mouse to close the test pad", "do_on_pc"),
    ("take control and open notepad", "do_on_pc"),
    ("turn on remote control", "remote_enable"),
    ("disconnect all devices", "remote_disconnect"),
])
def test_said_plainly(said, tool):
    from backend.ai.tools.remote_tools import remote_said

    assert remote_said(said, SimpleNamespace(session=None))[0] == tool


@pytest.mark.parametrize("said,control", [
    ("authorize my phone", True),                                    # the model once guessed watch-only here
    ("authorize my phone so I can watch and control from bed", True),
    ("let my phone watch only", False),
    ("authorize my phone but it can’t control anything", False),
])
def test_the_owners_words_decide_watch_or_control(said, control):
    from backend.ai.tools.remote_tools import _authorizing

    def run():
        security_context.set_origin(local=True)
        security_context.begin(said, source="text")
        return _authorizing(None, {"kind": "phone", "control": not control})

    assert contextvars.copy_context().run(run)["control"] is control


def test_devices_are_authorized_only_at_the_pc():
    from backend.ai.tools.remote_tools import _authorizing

    def run():
        security_context.set_origin(local=False, device="d1", authorized={"can_control": True})
        security_context.begin("authorize my phone", source="phone")
        return _authorizing(None, {"kind": "phone"})

    assert getattr(contextvars.copy_context().run(run), "ok", True) is False


def test_stop_means_stop_only_while_in_control():
    from backend.ai.tools.remote_tools import remote_said

    assert remote_said("stop", SimpleNamespace(session={"goal": "x"}))[0] == "remote_stop"
    assert remote_said("stop", SimpleNamespace(session=None)) is None
    assert remote_said("stop the music", SimpleNamespace(session={"goal": "x"})) is None


# -- the desktop loop ------------------------------------------------------------------------------------
class _Window:
    def __init__(self, title, process="testpad.exe", handle=1):
        self.title, self.process, self.handle = title, process, handle


class _Control:
    def __init__(self, name, kind, rect, value="", password=False):
        self.name, self.kind, self.rect, self.value, self.password, self.enabled = name, kind, rect, value, password, True


class _Pad:
    """A fake desktop with one window: a Name field and a Say hello button."""

    def __init__(self):
        self.name, self.status, self.window = "", "nothing pressed yet", _Window("JARVIS Test Pad")

    async def windows(self):
        return [self.window]

    async def foreground(self):
        return self.window

    async def _run(self, fn, *args):
        return fn(*args)

    def _controls(self, window):
        return [_Control("Name", 50004, (10, 35, 490, 55), self.name),
                _Control("Say hello", 50000, (10, 225, 160, 250)),
                _Control(self.status, 50020, (10, 300, 490, 320))]


class _Registry:
    def __init__(self, pad):
        self.pad, self.calls = pad, []

    async def dispatch(self, tool, arguments, conversation_id=None, **_):
        from backend.ai.tools.registry import ToolResult

        self.calls.append((tool, dict(arguments)))
        if tool == "pc_click" and arguments.get("target") == "Say hello":
            self.pad.status = "hello pressed: " + self.pad.name
        if tool == "pc_type":
            self.pad.name = arguments["text"]
        return ToolResult(True, None, "ok")


@pytest.mark.asyncio
async def test_the_loop_does_the_steps_and_checks_the_screen(db, tmp_path, fake_desktop):
    from backend.remote.agent import DesktopAgent

    rc = await _engine(db, tmp_path)
    await rc.begin("put Ada in the Name box and press Say hello", "text")
    pad = _Pad()
    registry = _Registry(pad)
    plans = ['{"do": "type", "text": "Ada", "n": 1}', '{"do": "click", "n": 2}']

    async def ask(prompt, system):
        if "Is EVERY part of the task finished?" in prompt:
            return '{"met": true, "proof": "hello pressed: Ada"}' if "hello pressed: Ada" in prompt else '{"met": false}'
        return plans.pop(0) if plans else '{"do": "stuck", "why": "no plan"}'

    agent = DesktopAgent(rc, pad, registry, ask)
    rc.shot = lambda *a, **k: asyncio.sleep(0, result=None)
    result = await agent.run("put Ada in the Name box and press Say hello")
    await rc.end(result["outcome"])
    assert result["outcome"] == "done" and pad.status == "hello pressed: Ada"
    tools = [tool for tool, _ in registry.calls]
    assert tools == ["pc_click", "pc_type", "pc_click"]               # clicked into the field, typed, pressed
    assert registry.calls[0][1]["x"] == 250 and registry.calls[2][1]["target"] == "Say hello"


@pytest.mark.asyncio
async def test_the_loop_never_types_a_password(db, tmp_path, fake_desktop):
    from backend.remote.agent import DesktopAgent

    rc = await _engine(db, tmp_path)
    await rc.begin("log in", "text")
    pad = _Pad()
    pad._controls = lambda window: [_Control("Password", 50004, (10, 35, 490, 55), password=True)]
    registry = _Registry(pad)

    async def ask(prompt, system):
        return '{"do": "type", "text": "hunter2", "n": 1}'

    agent = DesktopAgent(rc, pad, registry, ask)
    rc.shot = lambda *a, **k: asyncio.sleep(0, result=None)
    result = await agent.run("log in")
    await rc.end(result["outcome"])
    assert all(tool != "pc_type" for tool, _ in registry.calls)
    assert "password" in result["steps"][0]["result"]
