"""2.0 stage 8: what each device may do (security/device_permissions.py and where it's enforced)."""
from __future__ import annotations

import asyncio

import pytest

from backend.ai.tools.registry import ToolContext, ToolRegistry, ok
from backend.core.permissions import Risk
from backend.remote.devices import Devices
from backend.security import context as sc
from backend.security import device_permissions as dp


# -- who is asking ------------------------------------------------------------------------------------
@pytest.mark.parametrize("origin,expected", [
    (None, None),                                                         # nobody: JARVIS's own work
    ({}, None),
    ({"local": True, "device": ""}, None),                                # at the PC
    ({"local": False, "device": ""}, None),                               # background turn, no device
    ({"local": False, "device": "100.64.0.10"}, "unpaired"),
    ({"local": False, "device": "ip:100.64.0.10"}, "unpaired"),
    ({"local": False, "device": "discord:42"}, "discord"),
    ({"local": False, "device": "dev_1", "authorized": {"id": "dev_1"}}, "dev_1"),
    ({"local": False, "device": "saved", "device_key": "dev_9"}, "dev_9"),   # saved work runs as its device
])
def test_which_device_a_request_is(origin, expected):
    assert dp.device_of(origin) == expected


# -- the switches ---------------------------------------------------------------------------------------
def test_the_riskiest_things_are_off_away_from_the_pc():
    blocked = {tool: dp.check({}, "unpaired", tool, perm) for tool, perm in (
        ("power_control", "system.power"), ("delete_file", "files.delete"), ("run_command", "shell.execute"),
        ("apply_edit", "code.self_modify"))}
    assert {k: v.key for k, v in blocked.items()} == {
        "power_control": "power", "delete_file": "delete", "run_command": "terminal", "apply_edit": "self_edit"}
    for tool, perm in (("app_click", "apps.control"), ("send_email", "email.send"), ("run_tests", "dev.execute"),
                       ("weather", ""), ("read_file", "files.read")):
        assert dp.check({}, "dev_1", tool, perm) is None


def test_making_the_pc_safer_and_reading_code_always_work():
    assert dp.check({}, "unpaired", "power_control", "system.power", {"action": "lock"}) is None
    assert dp.check({}, "unpaired", "power_control", "system.power", {"action": "cancel"}) is None
    assert dp.check({}, "unpaired", "power_control", "system.power", {"action": "shutdown"}).key == "power"
    assert dp.check({}, "unpaired", "read_source", "code.self_modify") is None


def test_the_pc_and_background_work_are_not_limited():
    assert dp.check({}, None, "power_control", "system.power", {"action": "shutdown"}) is None


def test_taking_away_works_anywhere_giving_only_at_the_pc():
    stored = dp.change({}, "dev_1", {"email": False}, at_pc=False)          # tighten from the phone
    assert dp.allowed_for(stored, "dev_1")["email"] is False
    with pytest.raises(PermissionError):
        dp.change(stored, "dev_1", {"email": True}, at_pc=False)           # put back from the phone: no
    with pytest.raises(PermissionError):
        dp.change({}, "dev_1", {"power": True}, at_pc=False)
    stored = dp.change(stored, "dev_1", {"power": True}, at_pc=True)       # at the PC: yes
    assert dp.allowed_for(stored, "dev_1")["power"] is True
    assert dp.allowed_for(stored, "dev_2")["power"] is False               # only that device
    stored = dp.change(stored, "dev_1", {"email": True, "power": False}, at_pc=True)
    assert "dev_1" not in stored                                            # back to defaults: nothing kept
    with pytest.raises(KeyError):
        dp.change({}, "dev_1", {"fly": True}, at_pc=True)


def test_a_disconnected_devices_switches_go_with_it():
    stored = dp.change({}, "dev_1", {"power": True}, at_pc=True)
    assert dp.forget(stored, "dev_1") == {}


# -- enforced in the tool runner -------------------------------------------------------------------------
class _Store:
    def __init__(self, value=None):
        self.value = {dp.SETTING: value or {}}

    def get_cached(self, key, default=None):
        return self.value.get(key, default)

    async def get(self, key, default=None):
        return self.value.get(key, default)

    async def set(self, key, value, actor="user"):
        self.value[key] = value
        return value


def _registry(store, audit=None):
    registry = ToolRegistry(ToolContext(settings_store=store, audit=audit))
    ran = []

    @registry.add("power_control", "power", {"type": "object", "properties": {"action": {"type": "string"}}},
                  permission="system.power", risk=Risk.LOW)
    async def power(ctx, action: str = "shutdown"):
        ran.append(action)
        return ok({}, f"did {action}")

    return registry, ran


def _as(origin):
    """Run a coroutine in a fresh context with this origin, as each request is."""
    async def go(coro_factory):
        if origin is not None:
            sc.set_origin(**origin)
        return await coro_factory()
    return go


@pytest.mark.asyncio
async def test_a_phone_cant_shut_the_pc_down_until_allowed_at_the_pc(audit):
    store = _Store()
    registry, ran = _registry(store, audit)

    async def from_phone():
        sc.set_origin(local=False, device="dev_1", authorized={"id": "dev_1", "name": "My phone"})
        return await registry.dispatch("power_control", {"action": "shutdown"})

    result = await asyncio.create_task(from_phone())
    assert not result.ok and "My phone" in result.message and "switched off" in result.message
    assert ran == []
    blocked = await audit.db.fetch_all("SELECT subject, detail FROM audit_log WHERE event = 'device.blocked'")
    assert [b["subject"] for b in blocked] == ["power_control"] and "dev_1" in blocked[0]["detail"]

    async def lock_from_phone():
        sc.set_origin(local=False, device="dev_1", authorized={"id": "dev_1", "name": "My phone"})
        return await registry.dispatch("power_control", {"action": "lock"})

    assert (await asyncio.create_task(lock_from_phone())).ok and ran == ["lock"]

    async def at_pc():
        sc.set_origin(local=True)
        return await registry.dispatch("power_control", {"action": "shutdown"})

    assert (await asyncio.create_task(at_pc())).ok and ran == ["lock", "shutdown"]

    store.value[dp.SETTING] = dp.change({}, "dev_1", {"power": True}, at_pc=True)
    assert (await asyncio.create_task(from_phone())).ok


@pytest.mark.asyncio
async def test_saved_work_keeps_the_device_it_came_from():
    store = _Store()
    registry, ran = _registry(store)

    async def later():
        with sc.acting_for("unpaired"):
            assert sc.device_key() == "unpaired"
            return await registry.dispatch("power_control", {"action": "restart"})

    result = await asyncio.create_task(later())
    assert not result.ok and ran == []
    assert sc.device_key() is None                       # and nothing leaks out of it


@pytest.mark.asyncio
async def test_a_task_started_from_a_phone_runs_as_the_phone(engine):
    seen = {}

    async def handler(task):
        seen["device"] = sc.device_key()
        return {"ok": True}

    engine.register("stage8_probe", handler)

    async def from_phone():
        sc.set_origin(local=False, device="dev_7", authorized={"id": "dev_7", "name": "Phone"})
        return await engine.create("probe", "stage8_probe", params={dp.TASK_KEY: ""})   # can't be wiped

    task = await asyncio.create_task(from_phone())
    assert task["params"][dp.TASK_KEY] == "dev_7"
    record = await engine.get(task["id"])
    await engine._run(record)
    for _ in range(50):
        if "device" in seen:
            break
        await asyncio.sleep(0.05)
    assert seen.get("device") == "dev_7"


@pytest.mark.asyncio
async def test_a_schedule_set_from_a_phone_is_stamped(scheduler):
    async def from_phone():
        sc.set_origin(local=False, device="100.64.0.10")
        return await scheduler.create_once("later", "2099-01-01T00:00:00+00:00", {"kind": "notify", "title": "x"})

    record = await asyncio.create_task(from_phone())
    action = record["action"] if isinstance(record["action"], dict) else __import__("json").loads(record["action"])
    assert action[dp.TASK_KEY] == "unpaired"


# -- the registry's own switches --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_remote_switches_tighten_anywhere_loosen_at_the_pc(db):
    devices = Devices(db)
    device, _ = await devices.pair(devices.start_pairing()["code"], "Phone")
    changed = await devices.set_remote(device["id"], {"can_control": False}, at_pc=False)
    assert changed["can_control"] is False
    with pytest.raises(PermissionError):
        await devices.set_remote(device["id"], {"can_control": True}, at_pc=False)
    assert (await devices.set_remote(device["id"], {"can_control": True}, at_pc=True))["can_control"]
    gone = await devices.set_remote(device["id"], {"can_view": False}, at_pc=False)
    assert not (gone["can_view"] or gone["can_control"] or gone["can_approve"])   # nothing without seeing


@pytest.mark.asyncio
async def test_finding_and_renaming_devices(db):
    devices = Devices(db)
    phone, token = await devices.pair(devices.start_pairing()["code"], "Pixel")
    await devices.authorize_discord("99", "Discord: owner")
    assert (await devices.find("pixel"))["id"] == phone["id"]
    assert (await devices.find("my phone"))["id"] == phone["id"]
    assert (await devices.find("discord"))["kind"] == "discord"
    renamed = await devices.rename(phone["id"], "  Work   phone ")
    assert renamed["name"] == "Work phone"
    assert (await devices.lookup(token))["name"] == "Work phone"
    await devices.revoke(phone["id"])
    assert await devices.lookup(token) is None                     # disconnecting forgets it at once


# -- the tools ------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_the_device_tools(db, audit):
    from backend.ai.tools import device_tools

    devices = Devices(db)
    phone, _ = await devices.pair(devices.start_pairing()["code"], "Pixel")
    store = _Store()
    registry = ToolRegistry(ToolContext(settings_store=store, devices=devices, audit=audit))
    device_tools.register(registry)

    async def said(origin, tool, args):
        sc.set_origin(**origin)
        return await registry.dispatch(tool, args, skip_confirmation=True)

    phone_origin = {"local": False, "device": phone["id"], "authorized": {**phone}}
    listed = await asyncio.create_task(said(phone_origin, "devices", {}))
    assert listed.ok and "Pixel" in listed.message and "You're asking from Pixel" in listed.message

    off = await asyncio.create_task(said(phone_origin, "device_permission",
                                         {"device": "this device", "switch": "email", "allowed": False}))
    assert off.ok and dp.allowed_for(store.value[dp.SETTING], phone["id"])["email"] is False
    on = await asyncio.create_task(said(phone_origin, "device_permission",
                                        {"device": "my phone", "switch": "power", "allowed": True}))
    assert not on.ok and "only be done at the PC" in on.message
    at_pc = await asyncio.create_task(said({"local": True}, "device_permission",
                                           {"device": "Pixel", "switch": "power", "allowed": True}))
    assert at_pc.ok and dp.allowed_for(store.value[dp.SETTING], phone["id"])["power"] is True

    gone = await asyncio.create_task(said(phone_origin, "disconnect_device", {"device": "pixel"}))
    assert gone.ok and phone["id"] not in store.value[dp.SETTING]
    assert await devices.get(phone["id"]) is not None and not await devices.list()


@pytest.mark.parametrize("said,wanted", [
    ("stop my phone from deleting files", True),
    ("what can my iphone do?", True),
    ("disconnect my tablet", True),
    ("which devices do you know", True),
    ("stop playing music on my phone", False),
    ("call my phone", False),
])
def test_device_requests_bring_the_device_tools(said, wanted):
    from backend.ai.tools.registry import _DEVICE_RULES

    assert bool(_DEVICE_RULES.search(said)) is wanted


# -- the API --------------------------------------------------------------------------------------------
def test_a_button_cant_do_what_asking_cant():
    """The panels' own routes carry the same switch (here: emptying the trash = deleting for good)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.device_guard import device_may

    app = FastAPI()

    @app.middleware("http")
    async def origin(request, call_next):
        sc.set_origin(local=request.headers.get("x-test-local") == "1",
                      device="" if request.headers.get("x-test-local") == "1" else "ip:100.64.0.10")
        return await call_next(request)

    @app.delete("/files/trash", dependencies=[device_may("delete")])
    async def empty():
        return {"emptied": True}

    client = TestClient(app)
    refused = client.delete("/files/trash")
    assert refused.status_code == 403 and "isn't paired" in refused.json()["detail"]
    assert client.delete("/files/trash", headers={"x-test-local": "1"}).json() == {"emptied": True}


def test_one_screen_speaks_per_place(monkeypatch):
    """Two screens at the PC: only one speaks; a phone is its own place; release hands it over."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import device_routes
    from backend.api.deps import current_user

    monkeypatch.setattr(device_routes, "_speakers", {})
    monkeypatch.setattr(device_routes, "at_the_pc", lambda request: request.headers.get("x-test-local") == "1")
    app = FastAPI()

    @app.middleware("http")
    async def origin(request, call_next):
        local = request.headers.get("x-test-local") == "1"
        sc.set_origin(local=local, device="" if local else "phone-1", authorized={"id": "phone-1"})
        return await call_next(request)

    app.include_router(device_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    pc = {"x-test-local": "1"}

    def lease(screen, headers=None, release=False):
        return client.post("/api/speaker/lease", json={"id": screen, "release": release},
                           headers=headers or {}).json()["speaker"]

    long_id = "a" * 80
    assert lease(long_id, pc) is True
    assert lease(long_id, pc) is True           # renewing its own lease, even with a long id
    assert lease("window-b", pc) is False       # a second screen at the PC stays quiet
    assert lease("phone-tab", None) is True     # the phone is a different place
    assert lease(long_id, pc, release=True) is False
    assert lease("window-b", pc) is True        # handed over once released
