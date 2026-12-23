"""3.0 (the owner's list 81): room memory and the lost-item finder (services/room_memory.py, ai/tools/room_tools.py).

From the owner: "81's pictures stay on the PC." No test here opens the webcam or uses a real vision model: the
stills are a few made-up bytes and what was "seen" is written by the test. Nothing is written outside tmp_path.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.ai.tools import room_tools
from backend.ai.tools.assist_phrases import assist_said
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.api import camera_routes
from backend.core.events import bus
from backend.security import context as security_context
from backend.services import camera_mode as cm
from backend.services.room_memory import RoomMemory, matches, when

ROOT = Path(__file__).resolve().parents[1]
JPEG = b"\xff\xd8\xff\xe0" + b"room" * 40
KEYS = {"name": "keys", "key": "keys", "where": "bottom left", "box": [5, 70, 20, 90], "rough": False}
MUG = {"name": "blue mug", "key": "mug", "where": "middle", "box": [40, 40, 55, 60], "rough": True}


@pytest.fixture(autouse=True)
def _fresh_security_context():
    request = security_context._REQUEST.set(None)
    origin = security_context._ORIGIN.set({})
    yield
    security_context._REQUEST.reset(request)
    security_context._ORIGIN.reset(origin)


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Store:
    def __init__(self, **values):
        self.values = dict(values)

    def get_cached(self, key, default=None):
        return self.values.get(key, default)

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value, actor=""):
        self.values[key] = json.loads(json.dumps(value))
        return value


class Clock:
    def __init__(self, at=None):
        self.at = at or datetime(2026, 12, 23, 15, 12).timestamp()

    def __call__(self):
        return self.at


def room(tmp_path, on=True, **settings):
    clock = Clock()
    memory = RoomMemory(Store(room_memory={"on": on, **settings}), tmp_path / "room", clock_s=clock)
    return memory, clock


# -- what counts as the same thing ----------------------------------------------------------------------------
@pytest.mark.parametrize("item, seen", [
    ("keys", "keys"), ("keys", "a set of keys"), ("keys", "keychain"), ("key", "car keys"), ("phone", "black smartphone"),
    ("phone", "iPhone"), ("glasses", "sunglasses"), ("wallet", "brown leather wallet"), ("headphones", "AirPods"),
    ("remote", "TV remote control"), ("mug", "blue coffee mug"), ("water bottle", "bottle"), ("charger", "USB cable")])
def test_the_same_thing_by_other_names(item, seen):
    assert matches(item, seen)


@pytest.mark.parametrize("item, seen", [
    ("cup", "cupboard"), ("keys", "keyboard"), ("phone", "headphones"), ("wallet", "wall"), ("glasses", "glass door"),
    ("remote", "laptop"), ("mug", "monitor"), ("", "keys"), ("keys", "")])
def test_not_the_same_thing(item, seen):
    assert not matches(item, seen)


def test_when_it_was_seen_is_said_plainly():
    now = datetime(2026, 12, 23, 15, 30).timestamp()
    assert when(now - 30, now) == "just now"
    assert when(now + 600, now) == "at 3:40 PM today"            # a clock put back isn't "just now"
    assert when(datetime(2026, 12, 23, 15, 12).timestamp(), now) == "at 3:12 PM today"
    assert when(datetime(2026, 12, 22, 9, 40).timestamp(), now) == "yesterday at 9:40 AM"
    assert when(datetime(2026, 12, 21, 18, 0).timestamp(), now) == "on Monday at 6 PM"
    assert when(datetime(2026, 12, 14, 8, 0).timestamp(), now) == "on 14 December at 8 AM"


# -- keeping pictures -----------------------------------------------------------------------------------------
def test_off_keeps_nothing_and_writes_nothing(tmp_path):
    memory, _ = room(tmp_path, on=False)
    assert memory.seen(JPEG, [KEYS]) is None
    assert not (tmp_path / "room").exists()
    assert memory.latest["things"] == [KEYS]                  # only in memory, for "remember where my keys are"


def test_on_keeps_a_picture_with_what_was_in_it(tmp_path):
    memory, _ = room(tmp_path)
    name = memory.seen(JPEG, [KEYS, MUG])
    assert name == "20261223-151200.jpg"
    assert (tmp_path / "room" / name).read_bytes() == JPEG
    index = json.loads((tmp_path / "room" / "index.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in index[0]["things"]] == ["keys", "blue mug"] and index[0]["things"][0]["box"] == [5, 70, 20, 90]


def test_not_every_still_is_kept(tmp_path):
    memory, clock = room(tmp_path)
    assert memory.seen(JPEG, [KEYS])
    clock.at += 5
    assert memory.seen(JPEG, [KEYS]) is None                  # the same things, seconds later
    clock.at += 20
    assert memory.seen(JPEG, [KEYS, MUG]) is None             # something new, but too soon
    clock.at += 30
    assert memory.seen(JPEG, [KEYS, MUG]) is not None          # something new, 50 s on
    clock.at += 60
    assert memory.seen(JPEG, [KEYS, MUG]) is None
    clock.at += 5 * 60
    assert memory.seen(JPEG, [KEYS, MUG]) is not None          # every five minutes anyway
    assert memory.seen(JPEG, []) is None                      # an empty view is never kept
    assert memory.status()["pictures"] == 3


def test_a_week_then_gone(tmp_path):
    memory, clock = room(tmp_path, keep_days=7)
    first = memory.seen(JPEG, [KEYS])
    clock.at += 8 * 86400
    second = memory.seen(JPEG, [MUG])
    assert not (tmp_path / "room" / first).exists() and (tmp_path / "room" / second).exists()
    assert memory.status()["pictures"] == 1


def test_forget_deletes_every_picture(tmp_path):
    memory, clock = room(tmp_path)
    memory.seen(JPEG, [KEYS])
    clock.at += 400
    memory.seen(JPEG, [MUG])
    assert memory.forget() == 2
    assert sorted(p.name for p in (tmp_path / "room").iterdir()) == ["index.json"]
    assert memory.find("keys") == {"found": False, "pictures": 0}


def test_only_its_own_pictures_are_given_out(tmp_path):
    memory, _ = room(tmp_path)
    name = memory.seen(JPEG, [KEYS])
    (tmp_path / "room" / "20260101-000000.jpg").write_bytes(JPEG)      # not in its list
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    assert memory.picture(name) == tmp_path / "room" / name
    for bad in ("20260101-000000.jpg", "../secret.txt", "index.json", "..\\secret.txt", "", "a.jpg"):
        assert memory.picture(bad) is None


def test_remember_now_keeps_the_view_once_even_when_off(tmp_path):
    memory, clock = room(tmp_path, on=False)
    assert memory.remember_now() == {"ok": False, "why": "camera"}
    memory.seen(JPEG, [KEYS])
    kept = memory.remember_now()
    assert kept["ok"] and kept["things"] == ["keys"] and (tmp_path / "room" / kept["file"]).exists()
    clock.at += 60
    assert memory.remember_now()["why"] == "camera"            # a still a minute old isn't "now"


# -- finding ---------------------------------------------------------------------------------------------------
def test_in_view_now_comes_first(tmp_path):
    memory, clock = room(tmp_path)
    memory.seen(JPEG, [KEYS])
    clock.at += 600
    moved = {**KEYS, "where": "top right", "box": [70, 5, 90, 20]}
    found = memory.find("keys", [MUG, moved])
    assert found["now"] and found["where"] == "top right"
    assert "right there, top right" in memory.say("keys", found, True)


def test_else_the_newest_picture_with_it(tmp_path):
    memory, clock = room(tmp_path)
    memory.seen(JPEG, [KEYS])
    clock.at += 400
    newer = memory.seen(JPEG, [{**KEYS, "name": "keychain", "where": "top middle"}, MUG])
    clock.at += 400
    memory.seen(JPEG, [MUG])
    found = memory.find("key")
    assert found["file"] == newer and found["where"] == "top middle" and found["when"] == "at 3:18 PM today"
    said = memory.say("key", found, False)
    assert said.startswith("I last saw your key at 3:18 PM today, top middle")


def test_not_seen_is_said_honestly(tmp_path):
    memory, _ = room(tmp_path)
    nothing = memory.find("passport")
    assert "camera mode" in memory.say("passport", nothing, False).lower()
    memory.seen(JPEG, [KEYS])
    assert "last 7 days" in memory.say("passport", memory.find("passport"), False)


# -- by voice ------------------------------------------------------------------------------------------------
def test_switching_it_by_voice(tmp_path):
    memory, _ = room(tmp_path, on=False)
    for said, action in [("turn on room memory", "on"), ("Jarvis, remember my room", "on"), ("turn off room memory", "off"),
                         ("forget my room", "forget"), ("delete the room pictures", "forget"),
                         ("is room memory on?", "status")]:
        assert room_tools.room_said(said, memory) == ("room_memory", {"action": action}), said


def test_the_finder_only_speaks_up_with_something_to_go_on(tmp_path):
    memory, _ = room(tmp_path)
    camera_off, camera_on = SimpleNamespace(on=False), SimpleNamespace(on=True)
    assert room_tools.room_said("where are my keys?", memory, camera_off) is None      # nothing seen: the AI answers
    assert room_tools.room_said("where are my keys?", memory, camera_on) == ("find_item", {"item": "keys"})
    memory.seen(JPEG, [KEYS])
    for said in ("Where are my keys?", "where did I leave my keys", "have you seen my keys", "I can't find my keys",
                 "Jarvis, find my keys please", "where did I put my keys?", "I lost my keys"):
        assert room_tools.room_said(said, memory, camera_off) == ("find_item", {"item": "keys"}), said
    assert room_tools.room_said("where is my wallet", memory, camera_off) is None       # never seen it


@pytest.mark.parametrize("said", [
    "where are my files", "find my downloads", "where's my package", "where is my order", "have you seen my notes",
    "find my photos", "where are my messages", "where did I put my password", "where's my car", "find my friends"])
def test_things_that_are_not_lying_about_the_room(tmp_path, said):
    memory, _ = room(tmp_path)
    assert room_tools.room_said(said, memory, SimpleNamespace(on=True)) is None


def test_remember_this_needs_the_camera(tmp_path):
    memory, _ = room(tmp_path)
    assert room_tools.room_said("remember where my keys are", memory, SimpleNamespace(on=False)) is None
    assert room_tools.room_said("remember where my keys are", memory, SimpleNamespace(on=True)) == \
        ("room_memory", {"action": "remember"})


def test_the_phrases_reach_it_through_assist(tmp_path):
    memory, _ = room(tmp_path)
    memory.seen(JPEG, [KEYS])
    assert run(assist_said("where are my keys?", {"room_memory": memory, "camera": SimpleNamespace(on=False)})) == \
        ("find_item", {"item": "keys"})
    assert run(assist_said("where's my budget spreadsheet?", {"room_memory": memory}))[0] == "find_files"


# -- the tools -----------------------------------------------------------------------------------------------
def _registry():
    registry = ToolRegistry(ToolContext())
    room_tools.register(registry)
    return registry


def _call(registry, name, services, source="text", **args):
    async def go():
        security_context.set_origin(local=True)
        security_context.begin("x", source=source)
        return await registry.get(name).handler(ToolContext(**services), **args)
    return run(go())


@pytest.fixture
def published(monkeypatch):
    sent = []
    monkeypatch.setattr(room_tools.bus, "publish", lambda kind, data=None, **kw: sent.append((kind, data)))
    return sent


def test_the_picture_only_goes_to_the_pc(tmp_path, published, monkeypatch):
    memory, _ = room(tmp_path)
    memory.seen(JPEG, [KEYS])
    services = {"room_memory": memory, "camera": SimpleNamespace(on=False)}
    monkeypatch.setattr(security_context, "is_local", lambda: True)
    at_pc = _call(_registry(), "find_item", services, item="keys")
    assert at_pc.ok and published[-1][0] == "room.found" and published[-1][1]["file"].endswith(".jpg")
    monkeypatch.setattr(security_context, "is_local", lambda: False)
    phone = _call(_registry(), "find_item", services, item="keys")
    assert phone.ok and published[-1][1]["file"] == "" and phone.message.endswith("The picture is on the PC.")


def test_in_view_is_marked_on_the_camera(tmp_path, published):
    memory, _ = room(tmp_path)
    marked = []
    camera = SimpleNamespace(on=True, in_view=[KEYS], _highlight=lambda thing, label: marked.append((thing, label)))
    result = _call(_registry(), "find_item", {"room_memory": memory, "camera": camera}, item="keys")
    assert result.ok and marked and marked[0][0]["box"] == KEYS["box"] and not published


def test_nobody_else_is_told_where_things_are(tmp_path, published):
    memory, _ = room(tmp_path)
    memory.seen(JPEG, [KEYS])
    for source in ("discord", "connector", "texts"):
        result = _call(_registry(), "find_item", {"room_memory": memory}, source=source, item="keys")
        assert not result.ok, source
    assert not published


def test_only_the_owner_switches_it(tmp_path, monkeypatch):
    memory, _ = room(tmp_path, on=False)
    monkeypatch.setattr(room_tools, "owner_speaking", lambda: False)
    assert not _call(_registry(), "room_memory", {"room_memory": memory}, action="on").ok
    assert memory.config()["on"] is False
    monkeypatch.setattr(room_tools, "owner_speaking", lambda: True)
    turned = _call(_registry(), "room_memory", {"room_memory": memory, "camera": SimpleNamespace(on=False)}, action="on")
    assert turned.ok and memory.config()["on"] and "camera mode is on" in turned.message
    assert _call(_registry(), "room_memory", {"room_memory": memory}, action="off").message == "Room memory off."
    memory.seen(JPEG, [KEYS])
    assert memory.remember_now()["ok"]                          # kept once, though it's off
    assert "The 1 picture already kept" in _call(_registry(), "room_memory", {"room_memory": memory}, action="off").message


def test_both_tools_need_the_camera_permission():
    registry = _registry()
    assert registry.get("find_item").permission == "camera.view"
    assert registry.get("room_memory").permission == "camera.view"


# -- camera mode hands it the stills -------------------------------------------------------------------------
def test_camera_mode_gives_each_look_to_room_memory(tmp_path, monkeypatch):
    memory, _ = room(tmp_path)

    class Vision:
        async def describe_frame(self, frame, prompt, allow_cloud=False, media_type=""):
            return "keys | bottom left | small silver keys | 5,70,20,90\nmug | middle | white round cup | 40,40,55,60"

    class Permissions:
        def allowed(self, _name):
            return True

    services = {"vision": Vision(), "room_memory": memory, "permissions": Permissions(),
                "settings_store": Store(camera={"cloud": False})}
    monkeypatch.setattr(cm, "CURRENT", None)              # put back afterwards: other files read it
    camera = cm.CameraMode(services)
    camera.on = True
    monkeypatch.setattr(camera, "_settings", lambda: {"cloud": False})
    looked = run(camera.look(JPEG))
    assert looked["ok"], looked
    assert memory.latest and memory.latest["frame"] == JPEG
    assert memory.status()["pictures"] == 1


# -- the routes ----------------------------------------------------------------------------------------------
def _client(memory, monkeypatch, host="127.0.0.1"):
    from backend.api.deps import current_user

    app = FastAPI()
    app.include_router(camera_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    monkeypatch.setattr(camera_routes.container, "get", lambda key, default=None: {"room_memory": memory}.get(key, default))
    return AsyncClient(transport=ASGITransport(app=app, client=(host, 5000)), base_url="http://jarvis")


def test_the_picture_route_is_for_the_pc_only(tmp_path, monkeypatch):
    memory, _ = room(tmp_path)
    name = memory.seen(JPEG, [KEYS])

    async def go():
        async with _client(memory, monkeypatch) as pc:
            here = await pc.get(f"/api/room/picture/{name}")
            proxied = await pc.get(f"/api/room/picture/{name}", headers={"X-Forwarded-For": "192.0.2.9"})
            missing = await pc.get("/api/room/picture/20200101-000000.jpg")
        async with _client(memory, monkeypatch, host="192.0.2.9") as phone:
            away = await phone.get(f"/api/room/picture/{name}")
        return here, proxied, missing, away
    here, proxied, missing, away = run(go())
    assert here.status_code == 200 and here.content == JPEG and here.headers["cache-control"] == "no-store"
    assert proxied.status_code == 403 and away.status_code == 403 and missing.status_code == 404


def test_the_switch_and_forget_routes(tmp_path, monkeypatch):
    memory, _ = room(tmp_path, on=False)

    async def go():
        async with _client(memory, monkeypatch) as pc:
            on = (await pc.post("/api/room", json={"on": True})).json()
            memory.seen(JPEG, [KEYS])
            gone = (await pc.delete("/api/room")).json()
            return on, gone
    on, gone = run(go())
    assert on["on"] is True and gone["deleted"] == 1 and gone["pictures"] == 0


# -- what it never does --------------------------------------------------------------------------------------
def test_it_never_asks_or_sends_anything_by_itself():
    source = (ROOT / "backend" / "services" / "room_memory.py").read_text(encoding="utf-8")
    for never in ("bus.publish", "httpx", "requests", "urllib", "notifications", "speak(", "ask("):
        assert never not in source, never


def test_the_screen_shows_the_picture_marked_and_settings_has_the_switch():
    card = (ROOT / "frontend" / "src" / "components" / "RoomCard.tsx").read_text(encoding="utf-8")
    assert "/api/room/picture/" in card and "room-card__mark" in card and "The picture is on the PC." in card
    store = (ROOT / "frontend" / "src" / "state" / "store.ts").read_text(encoding="utf-8")
    assert "case 'room.found'" in store and "jarvis:room" in store
    assert "<RoomCard />" in (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "<RoomMemorySettings />" in (ROOT / "frontend" / "src" / "components" / "Panels.tsx").read_text(encoding="utf-8")


def test_help_mentions_it():
    help_text = (ROOT / "backend" / "services" / "help.py").read_text(encoding="utf-8")
    assert "turn on room memory" in help_text and "where are my keys?" in help_text
