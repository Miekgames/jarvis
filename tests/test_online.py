"""3.0 JARVIS online: who can reach JARVIS, and a public link for AI apps that leads to the connector door only.
Off by default, needs its permission, asks first, is believed only when Tailscale lists it, never takes over a
Funnel port used for something else, and always turns off (a lockdown too). Tailscale itself is pretended."""
from __future__ import annotations

import asyncio
import copy
import json
import socket
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.ai.tools import online_tools
from backend.ai.tools.online_tools import online_said
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.core import permissions as perms
from backend.online import door as door_module
from backend.online.door import Door
from backend.services import online as online_module
from backend.services.online import LINK_PORT, Online

ROOT = Path(__file__).resolve().parents[1]
NAME = "pc.example.ts.net"


class Store:
    def __init__(self):
        self.data = {}

    async def get(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    async def set(self, key, value):
        self.data[key] = copy.deepcopy(value)


class Audit:
    def __init__(self):
        self.records = []

    async def record(self, action, subject="", detail=None, result="ok", **_):
        self.records.append((action, result, detail or {}))


class Notes:
    def __init__(self):
        self.made = []

    async def create(self, **note):
        self.made.append(note)


class Permissions:
    def __init__(self, on=True):
        self.on = on

    def allowed(self, key):
        return self.on if key == "online.link" else True


class Tailscale:
    """Pretends to be the Tailscale command line."""

    def __init__(self, installed=True, running=True, takes=True, lets_go=True, funnel=None):
        self.installed, self.running, self.takes, self.lets_go = installed, running, takes, lets_go
        self.funnel = funnel if funnel is not None else {}
        self.ran = []

    async def __call__(self, *args, timeout=30.0):
        self.ran.append(args)
        if not self.installed:
            return 127, "Tailscale isn't installed on this PC."
        if args[:2] == ("status", "--json"):
            return 0, json.dumps({"BackendState": "Running" if self.running else "NeedsLogin",
                                  "Self": {"DNSName": NAME + "."}})
        if args[:3] == ("funnel", "status", "--json"):
            return 0, json.dumps(self.funnel)
        if args[0] == "funnel" and args[-1] == "off":
            if self.lets_go:
                self.funnel = {}
            return 0, "" if self.lets_go else "something went wrong"
        if args[0] == "funnel":
            if not self.takes:
                return 1, "Funnel is not enabled on your tailnet."
            key = f"{NAME}:{LINK_PORT}"
            self.funnel = {"TCP": {str(LINK_PORT): {"HTTPS": True}},
                           "Web": {key: {"Handlers": {"/": {"Proxy": args[-1]}}}}, "AllowFunnel": {key: True}}
            return 0, "Available on the internet"
        return 1, "?"

    def funnel_runs(self):
        return [a for a in self.ran if a[0] == "funnel" and a[1] != "status"]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(online_module.bus, "publish", lambda name, data=None, **_: seen.append((name, data)))
    return seen


def world(tailscale=None, allowed=True, settings=None):
    services = {"settings_store": Store(), "audit": Audit(), "notifications": Notes(),
                "permissions": Permissions(allowed)}
    online = Online(services, settings or SimpleNamespace(PORT=8000, HOST="127.0.0.1", TRUST_TAILNET=False))
    port = free_port()
    online.door_port, online.door = port, Door(port)
    online._exec = tailscale or Tailscale()
    services["online"] = online
    return online, services


def fetch(port, path="/"):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as answer:
        return json.loads(answer.read())


@pytest.mark.parametrize("said, tool", [
    ("put JARVIS online", "online_link_on"), ("turn on the public link", "online_link_on"),
    ("Jarvis, can you put yourself online please", "online_link_on"), ("give JARVIS a public link", "online_link_on"),
    ("take JARVIS offline", "online_link_off"), ("turn off the public link", "online_link_off"),
    ("close the connector door", "online_link_off"),
    ("is JARVIS online?", "online_status"), ("what's my public link", "online_status"),
    ("how can I reach you from outside", "online_status"), ("is the public link on", "online_status"),
])
def test_the_words(said, tool):
    assert online_said(said)[0] == tool
    assert online_said(said.replace("'", "’"))[0] == tool


@pytest.mark.parametrize("said", ["go online and buy milk", "is the shop online", "put it online", "take it offline",
                                  "are you there", "open the link", "turn on the lights"])
def test_words_that_are_not_these(said):
    assert online_said(said) is None


async def test_on_then_off(events):
    tailscale = Tailscale()
    online, services = world(tailscale)
    try:
        done, said = await online.link_on("screen")
        assert done and f"https://{NAME}:{LINK_PORT}/" in said and "only the connector door" in said
        assert tailscale.funnel_runs() == [("funnel", "--bg", "--yes", f"--https={LINK_PORT}",
                                            f"http://127.0.0.1:{online.door_port}")]
        assert online.door.running
        hello = await asyncio.get_running_loop().run_in_executor(None, fetch, online.door_port)
        assert hello == {"service": "JARVIS connector door", "behind_it": []}
        saved = services["settings_store"].data["online"]
        assert saved["link"] is True and saved["url"] == f"https://{NAME}:{LINK_PORT}/"
        assert services["audit"].records[-1][:2] == ("online.link.on", "ok")
        assert services["notifications"].made[-1]["source"] == "security"
        assert events[-1][0] == "online.changed" and events[-1][1]["link"] is True
        assert "The public link is on" in await online.summary()

        done, said = await online.link_off("voice")
        assert done and said.startswith("The public link is off")
        assert tailscale.funnel_runs()[-1] == ("funnel", f"--https={LINK_PORT}", "off")
        assert not online.door.running
        assert services["settings_store"].data["online"]["link"] is False
        assert services["audit"].records[-1][:2] == ("online.link.off", "ok")
        assert events[-1][1]["link"] is False
    finally:
        online.door.stop()


async def test_refused_without_the_permission(events):
    tailscale = Tailscale()
    online, services = world(tailscale, allowed=False)
    done, said = await online.link_on()
    assert not done and "“Public link” permission" in said
    assert tailscale.ran == [] and not online.door.running


@pytest.mark.parametrize("tailscale, words", [
    (Tailscale(installed=False), "Tailscale isn't installed"),
    (Tailscale(running=False), "sign in to it on this PC"),
])
async def test_refused_without_tailscale(events, tailscale, words):
    online, _ = world(tailscale)
    done, said = await online.link_on()
    assert not done and words in said and not tailscale.funnel_runs()


async def test_never_takes_over_a_port_used_for_something_else(events):
    key = f"{NAME}:{LINK_PORT}"
    tailscale = Tailscale(funnel={"Web": {key: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}},
                                  "AllowFunnel": {key: True}})
    online, _ = world(tailscale)
    done, said = await online.link_on()
    assert not done and "for something else" in said
    assert not tailscale.funnel_runs() and not online.door.running
    plain_tcp = Tailscale(funnel={"TCP": {str(LINK_PORT): {"TCPForward": "127.0.0.1:22"}}})
    online, _ = world(plain_tcp)
    assert not (await online.link_on())[0] and not plain_tcp.funnel_runs()


async def test_only_believed_when_tailscale_lists_it(events):
    tailscale = Tailscale(takes=False)
    online, services = world(tailscale)
    done, said = await online.link_on()
    assert not done and "Funnel is not enabled on your tailnet." in said and "admin page" in said
    assert not online.door.running, "the door is shut again"
    assert services["settings_store"].data.get("online", {}).get("link") is not True
    assert services["audit"].records[-1][:2] == ("online.link.on", "failed")


async def test_off_always_works_even_when_tailscale_keeps_the_link(events):
    tailscale = Tailscale(lets_go=False)
    online, services = world(tailscale)
    try:
        assert (await online.link_on())[0]
        done, said = await online.link_off()
        assert done and "the door is shut" in said and f"tailscale funnel --https={LINK_PORT} off" in said
        assert not online.door.running and services["settings_store"].data["online"]["link"] is False
    finally:
        online.door.stop()


async def test_off_with_nothing_on(events):
    online, services = world()
    done, said = await online.link_off()
    assert done and said.startswith("There's no public link")
    assert services["audit"].records == []


async def test_after_a_restart_the_door_comes_back_or_the_link_is_marked_off(events):
    tailscale = Tailscale()
    online, services = world(tailscale)
    try:
        await online.link_on()
        online.door.stop()                                  # JARVIS stopped; Tailscale kept the link
        again = Online(services, SimpleNamespace(PORT=8000))
        again.door_port, again.door, again._exec = online.door_port, Door(online.door_port), tailscale
        await again.boot()
        assert again.door.running
        again.door.stop()
        tailscale.funnel = {}                               # the owner reset Tailscale meanwhile
        await again.boot()
        assert not again.door.running and services["settings_store"].data["online"]["link"] is False
    finally:
        online.door.stop()


async def test_a_lockdown_takes_jarvis_offline(events):
    online, services = world()
    try:
        await online.link_on()
        assert await online.lockdown("locked down") == "the public link"
        assert not online.door.running and services["audit"].records[-1][2]["via"] == "lockdown"
        assert await online.lockdown("again") == ""
    finally:
        online.door.stop()


def test_the_door_lets_nothing_else_through(monkeypatch):
    door = Door(free_port())
    client = TestClient(door.app)
    hello = client.get("/")
    assert hello.status_code == 200 and hello.headers["cache-control"] == "no-store"
    assert client.get("/api/settings").status_code == 404 and client.get("/api/ai/chat").status_code == 404
    assert client.post("/", content=b"x", headers={"content-length": str(door_module.MAX_BODY + 1)}).status_code == 413
    monkeypatch.setattr(door_module, "PER_MINUTE", 3)
    door._window.clear()
    codes = [client.get("/").status_code for _ in range(4)]
    assert codes[-1] == 429 and door.refused >= 2
    source = (ROOT / "backend/online/door.py").read_text(encoding="utf-8")
    for never in ("current_user", "is_loopback", "from ..api", "container", "AUTH_MODE"):
        assert never not in source, f"the door has nothing to do with {never}"


def test_who_can_reach_jarvis():
    off = Online({}, SimpleNamespace(PORT=8000, HOST="127.0.0.1", TRUST_TAILNET=False)).devices()
    assert not off["on"] and "JARVIS_TRUST_TAILNET=true" in off["how"]
    on = Online({}, SimpleNamespace(PORT=8000, HOST="0.0.0.0", TRUST_TAILNET=True)).devices()
    assert on["on"] and "your phone included" in on["how"]
    password = Online({}, SimpleNamespace(PORT=8000, HOST="0.0.0.0", TRUST_TAILNET=False, AUTH_MODE="password"))
    assert "with your password" in password.devices()["how"]
    assert Online({}, SimpleNamespace(PORT=8019)).door_port == 8062, "its own port, never the main one"


async def test_the_commands(events):
    online, services = world()
    registry = ToolRegistry(ToolContext(**services))
    online_tools.register(registry)
    on = registry.get("online_link_on")
    assert on.risk == perms.Risk.HIGH and on.permission == "online.link", "asks first, and needs its permission"
    assert on.confirm_summary({}).startswith("Put JARVIS online? A public internet address")
    assert registry.get("online_link_off").permission in (None, ""), "taking JARVIS offline always works"
    status = await registry.dispatch("online_status", {})
    assert status.ok and "There's no public link." in status.message
    off = await registry.dispatch("online_link_off", {})
    assert off.ok and "no public link" in off.message
    source = (ROOT / "backend/core/permissions.py").read_text(encoding="utf-8")
    assert 'PermissionDef("online.link", "Public link"' in source
    block = source[source.index('PermissionDef("online.link"'):]
    assert block.index("Risk.HIGH, False)") < block.index("PermissionDef(", 10), "off by default"


async def test_the_settings_screen_route(monkeypatch, events):
    from fastapi import HTTPException

    from backend.api import config_routes

    online, _ = world(allowed=False)
    monkeypatch.setattr(config_routes, "container", SimpleNamespace(get=lambda name: {"online": online}.get(name)))
    with pytest.raises(HTTPException) as refused:
        await config_routes.online_link(config_routes.LinkRequest(on=True), user={})
    assert refused.value.status_code == 403
    online.services["permissions"].on = True
    try:
        done = await config_routes.online_link(config_routes.LinkRequest(on=True), user={})
        assert done["link"] is True and done["door"]["open"]
        brief = await config_routes.online_brief(user={})
        assert brief["link"] is True
        done = await config_routes.online_link(config_routes.LinkRequest(on=False), user={})
        assert done["link"] is False
    finally:
        online.door.stop()


def test_the_wiring():
    container = (ROOT / "backend/container.py").read_text(encoding="utf-8")
    assert "close_link" in container and '("online", "close")' in container and 's["online"] = Online(' in container
    top = (ROOT / "frontend/src/components/TopBar.tsx").read_text(encoding="utf-8")
    assert "pill--online" in top and "'/online/link', { on: false }" in top and "'/online/brief'" in top
    screen = (ROOT / "frontend/src/components/panels/OnlineSettings.tsx").read_text(encoding="utf-8")
    assert "Yes, put it online" in screen and "setAsking(true)" in screen, "turning it on takes two clicks"
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'online.changed':" in store
