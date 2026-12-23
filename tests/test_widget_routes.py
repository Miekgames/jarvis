"""What the widget screen asks the PC for: the cards, dragging, sets, the weather, the timers near the core,
and the two model buttons (2.4)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.ai.tools import build_registry
from backend.api import command_routes, widget_routes
from backend.api.deps import current_user
from backend.core.util import ahead
from backend.services import last_action, timers
from backend.services import widgets as w
from backend.services.checklists import Checklists
from backend.services.countdowns import Countdowns
from backend.services.custom_pages import CustomPages


class _Model:
    async def ask(self, prompt, **_kw):
        return '{"title": "Reading", "parts": [{"kind": "counter", "label": "Pages"}]}'


class _Weather:
    def __init__(self):
        self.asked = []
        self.ok = True

    async def current(self, place=None):
        self.asked.append(place)
        if not self.ok:
            return {"ok": False, "message": "The weather service didn't answer."}
        return {"ok": True, "location": place or "Home", "conditions": "Clear", "temperature": 61, "feels_like": 60,
                "unit": "F", "forecast": [{"day": n} for n in range(7)]}


@pytest.fixture
async def page(db, settings_store, scheduler, monkeypatch):
    last_action.reset()
    widget_routes._weather.clear()
    services = {"db": db, "settings_store": settings_store, "widgets": w.Widgets(db), "custom_pages": CustomPages(db),
                "checklists": Checklists(db), "countdowns": Countdowns(db), "scheduler": scheduler, "orchestrator": _Model(),
                "weather": _Weather(), "permissions": SimpleNamespace(allowed=lambda _name: True)}
    registry = build_registry(services)
    services["orchestrator"].registry = registry
    monkeypatch.setattr(widget_routes.container, "get", lambda name: services.get(name))
    monkeypatch.setattr(command_routes.container, "services", services)
    app = FastAPI()
    app.include_router(widget_routes.router, prefix="/api")
    app.include_router(command_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(client=client, services=services, registry=registry)
    last_action.reset()


async def test_none_to_start_with_and_every_kind_to_choose_from(page):
    got = (await page.client.get("/api/widgets")).json()
    assert got["widgets"] == [] and got["removed"] == [] and got["presets"] == []
    kinds = {k["kind"]: k for k in got["kinds"]}
    assert set(kinds) == set(w.offered())                         # the Santa tracker only at Christmas
    for name, kind in kinds.items():
        assert kind["min_w"] <= kind["w"] <= w.MAX_W and kind["min_h"] <= kind["h"] <= w.MAX_H, name
        assert kind["label"] and kind["about"]


async def test_a_widget_there_is_one_of_is_taken_off_once(page):
    """Adding and removing "Now playing" a few times doesn't fill the list of taken-off ones with it."""
    async def put(kind):
        return (await page.client.post("/api/widgets", json={"kind": kind})).json()["widget"]["id"]

    async def off():
        return [r["kind"] for r in (await page.client.get("/api/widgets")).json()["removed"]]
    for _ in range(3):
        await page.client.delete(f"/api/widgets/{await put('music')}")
    for _ in range(2):
        await page.client.delete(f"/api/widgets/{await put('note')}")
    assert sorted(await off()) == ["music", "note", "note"]              # two notes are two different notes
    await put("music")
    assert await off() == ["note", "note"]


async def test_add_move_remove_and_back(page):
    put = (await page.client.post("/api/widgets", json={"kind": "clock"})).json()["widget"]
    assert (put["x"], put["y"]) == (9, 0)
    again = await page.client.post("/api/widgets", json={"kind": "clock"})
    assert again.status_code == 400 and "already" in again.json()["detail"]
    assert (await page.client.post("/api/widgets", json={"kind": "rocket"})).status_code == 400

    moved = (await page.client.post("/api/widgets/layout", json={"places": [
        {"id": put["id"], "x": 0, "y": 3, "w": 4, "h": 2}, {"id": "wdg_nope", "x": 0, "y": 0, "w": 1, "h": 1}]})).json()
    assert [moved["widgets"][0][k] for k in "xywh"] == [0, 3, 4, 2]
    huge = (await page.client.post("/api/widgets/layout", json={"places": [{"id": put["id"], "x": 40, "y": -3, "w": 99, "h": 99}]})).json()
    card = huge["widgets"][0]
    assert card["w"] * card["h"] <= w.MAX_CELLS and card["x"] + card["w"] <= w.COLUMNS and card["y"] == 0

    assert (await page.client.delete(f"/api/widgets/{put['id']}")).status_code == 200
    got = (await page.client.get("/api/widgets")).json()
    assert got["widgets"] == [] and got["removed"][0]["id"] == put["id"]
    assert (await page.client.post(f"/api/widgets/{put['id']}/back")).json()["w"] == card["w"]
    assert (await page.client.delete("/api/widgets/wdg_nope")).status_code == 404


async def test_taken_off_by_mistake_then_undo_that(page):
    note = (await page.client.post("/api/widgets", json={"kind": "note", "settings": {"text": "milk"}})).json()["widget"]
    await page.client.post("/api/widgets", json={"kind": "stats"})
    await page.client.delete(f"/api/widgets/{note['id']}")
    assert (await page.registry.dispatch("undo_that", {})).ok
    assert {c["kind"] for c in (await page.client.get("/api/widgets")).json()["widgets"]} == {"note", "stats"}
    assert (await page.client.post("/api/widgets/reset")).json() == {"removed": 2}
    assert (await page.registry.dispatch("undo_that", {})).ok
    assert len((await page.client.get("/api/widgets")).json()["widgets"]) == 2


async def test_the_screen_says_how_tall_it_is(page):
    for what in ("a", "b", "c", "d", "e"):
        assert (await page.client.post("/api/widgets", json={"kind": "note", "title": what})).status_code == 200
    while (await page.client.post("/api/widgets", json={"kind": "note"})).status_code == 200:
        pass
    full = len(await page.services["widgets"].all())
    assert (await page.client.post("/api/widgets/screen", json={"rows": 15})).json() == {"rows": 15}
    more = await page.client.post("/api/widgets", json={"kind": "note"})
    assert more.status_code == 200 and more.json()["widget"]["y"] >= 6 and len(await page.services["widgets"].all()) == full + 1
    assert (await page.client.post("/api/widgets/screen", json={"rows": 999})).json()["rows"] == w.MOST_ROWS


async def test_made_from_words(page):
    put = (await page.client.post("/api/widgets", json={"what": "counts my pushups today"})).json()
    assert put["made"] and put["widget"]["kind"] == "counter" and put["widget"]["title"] == "Pushups"
    plain = (await page.client.post("/api/widgets", json={"kind": "counter"})).json()
    assert plain["widget"]["settings"].get("page_id"), "a counter has something to count in"
    tick = (await page.client.post("/api/widgets", json={"kind": "checklist"})).json()
    assert tick["widget"]["settings"].get("checklist_id")


async def test_a_note_is_kept_as_it_is_typed(page):
    note = (await page.client.post("/api/widgets", json={"kind": "note"})).json()["widget"]
    changed = (await page.client.patch(f"/api/widgets/{note['id']}", json={"settings": {"text": "buy milk"}, "title": "Shop"})).json()
    assert changed["settings"]["text"] == "buy milk" and changed["title"] == "Shop"
    assert (await page.client.patch(f"/api/widgets/{note['id']}", json={"settings": {"text": "x" * 20000}})).status_code == 400


async def test_a_phone_keeps_its_own_places(page):
    clock = (await page.client.post("/api/widgets", json={"kind": "clock"})).json()["widget"]
    got = (await page.client.post("/api/widgets/layout", json={"small": True, "places": [
        {"id": clock["id"], "x": 2, "y": 1, "w": 2, "h": 1}]})).json()["widgets"][0]
    assert got["small"] == {"x": 2, "y": 1, "w": 2, "h": 1} and (got["x"], got["y"]) == (9, 0)


async def test_sets_and_the_times_they_come_up(page):
    shelf = page.services["widgets"]
    assert (await page.client.post("/api/widgets/presets", json={"name": "Night"})).status_code == 400, "nothing to save"
    await page.client.post("/api/widgets", json={"kind": "clock"})
    await page.client.post("/api/widgets/presets", json={"name": "Night"})
    await page.client.post("/api/widgets", json={"kind": "stats"})
    await page.client.post("/api/widgets/presets", json={"name": "Gaming"})
    got = (await page.client.post("/api/widgets/presets/when", json={"name": "Night", "moods": ["night"]})).json()
    assert {p["name"]: p["moods"] for p in got["presets"]} == {"Night": ["night"], "Gaming": []}
    assert (await page.client.post("/api/widgets/presets/when", json={"name": "Night", "moods": ["teatime"]})).status_code == 400

    async def up():
        return {c["kind"] for c in (await page.client.get("/api/widgets")).json()["widgets"]}
    assert await shelf.follow_mood("night") is None, "the first time of day it sees changes nothing"
    assert await up() == {"clock", "stats"}
    assert await shelf.follow_mood("morning") is None and await up() == {"clock", "stats"}
    assert await shelf.follow_mood("night") == "Night" and await up() == {"clock"}
    await page.client.post("/api/widgets/presets/use", json={"name": "Gaming"})
    assert await shelf.follow_mood("night") is None and await up() == {"clock", "stats"}, "one picked by hand stays"
    assert await shelf.follow_mood(None) is None
    assert (await page.registry.dispatch("undo_that", {})).ok
    assert await up() == {"clock"}, "undo goes back to the set before"
    assert (await page.client.post("/api/widgets/presets/delete", json={"name": "Gaming"})).status_code == 200
    assert (await page.client.post("/api/widgets/presets/use", json={"name": "Gaming"})).status_code == 404


async def test_the_weather_is_asked_for_once(page):
    weather = page.services["weather"]
    first = (await page.client.get("/api/widgets/weather?place=Paris")).json()
    assert first["ok"] and first["temperature"] == 61 and len(first["forecast"]) == 5
    await page.client.get("/api/widgets/weather?place=paris")
    assert weather.asked == ["Paris"]
    weather.ok = False
    failed = (await page.client.get("/api/widgets/weather")).json()
    assert not failed["ok"] and "didn't answer" in failed["message"]
    await page.client.get("/api/widgets/weather")
    assert len(weather.asked) == 3, "a failure isn't kept"
    page.services["permissions"].allowed = lambda _name: False
    off = (await page.client.get("/api/widgets/weather?place=Paris")).json()
    assert not off["ok"] and "Permissions" in off["message"] and len(weather.asked) == 3


async def test_timers_near_the_core(page):
    db, scheduler = page.services["db"], page.services["scheduler"]
    assert (await page.client.get("/api/timers")).json() == {"timers": [], "done": []}
    made = await timers.start(db, scheduler, 600, "pasta")
    one = (await page.client.get("/api/timers")).json()["timers"][0]
    assert one["label"] == "Pasta timer" and 595 <= one["seconds"] <= 600 and not one["paused"]
    paused = (await page.client.post(f"/api/timers/{made['timer_id']}/pause")).json()["timers"][0]
    assert paused["paused"]
    going = (await page.client.post(f"/api/timers/{made['timer_id']}/resume")).json()["timers"][0]
    assert not going["paused"]
    assert (await page.client.post(f"/api/timers/{made['timer_id']}/explode")).status_code == 404
    assert (await page.client.post(f"/api/timers/{made['timer_id']}/cancel")).json() == {"timers": [], "done": []}
    assert (await page.client.post(f"/api/timers/{made['timer_id']}/cancel")).status_code == 404


async def _ended(db, timer_id, seconds_ago):
    await db.execute("UPDATE timers SET ends_at = ? WHERE id = ?", (ahead(-seconds_ago), timer_id))


async def test_a_finished_timer_stays_for_a_minute(page):
    """2.5: at zero it used to be gone at once, so nobody could see which one had rung."""
    db, scheduler = page.services["db"], page.services["scheduler"]
    pasta = (await timers.start(db, scheduler, 600, "pasta"))["timer_id"]
    cancelled = (await timers.start(db, scheduler, 60, "tea"))["timer_id"]
    await page.client.post(f"/api/timers/{cancelled}/cancel")
    await _ended(db, pasta, 10)
    got = (await page.client.get("/api/timers")).json()
    assert got["timers"] == [] and [(d["label"], d["duration"]) for d in got["done"]] == [("Pasta timer", 600)]
    assert 45 <= got["done"][0]["stays"] <= 50
    # "Again": the same name and length, and the finished one is gone.
    after = (await page.client.post(f"/api/timers/{pasta}/again")).json()
    assert after["done"] == [] and after["timers"][0]["label"] == "Pasta timer" and 595 <= after["timers"][0]["seconds"] <= 600
    assert any((s.get("action") or {}).get("timer_id") == after["timers"][0]["id"] for s in await scheduler.list(enabled_only=True, limit=50))
    # × puts it away; a minute does it by itself.
    second = after["timers"][0]["id"]
    await _ended(db, second, 5)
    assert (await page.client.post(f"/api/timers/{second}/done")).json() == {"timers": [], "done": []}
    assert (await page.client.post(f"/api/timers/{second}/done")).status_code == 404
    third = (await timers.start(db, scheduler, 60, "egg"))["timer_id"]
    await _ended(db, third, 61)
    assert (await page.client.get("/api/timers")).json() == {"timers": [], "done": []}


async def test_start_it_again_by_asking(page):
    from backend.ai.tools import build_registry

    db, scheduler = page.services["db"], page.services["scheduler"]
    registry = build_registry({"db": db, "scheduler": scheduler})
    none = await registry.dispatch("timer", {"action": "again"})
    assert not none.ok and "How long" in none.message
    for label, ago in (("pasta", 600), ("egg", 20)):
        await _ended(db, (await timers.start(db, scheduler, 300, label))["timer_id"], ago)
    assert (await registry.dispatch("timer", {"action": "list"})).message == "No timers running."
    assert (await registry.dispatch("timer", {"action": "again", "label": "pasta"})).message == "Pasta timer set again for 5m."
    for row in await timers.rows(db):
        await timers.stop(db, scheduler, row["id"])
    assert "put it away" in (await registry.dispatch("timer", {"action": "stop"})).message      # the egg one, still flashing
    assert await timers.finished(db) == []


@pytest.mark.parametrize("words, label", [
    ("start the timer again", ""), ("set that pasta timer again", "pasta"), ("same timer again", ""), ("repeat the timer", ""),
    ("Jarvis, start the same timer again", ""),
])
def test_the_words_for_again(words, label):
    from backend.ai.tools.personal_tools import timer_said

    assert timer_said(words) == ("timer", {"action": "again", "label": label})
    assert timer_said("set a timer again tomorrow") is None and timer_said("pause the timer")[1]["action"] == "pause"


async def test_the_model_buttons_are_the_commands(page, monkeypatch):
    ran = []

    async def dispatch(tool, arguments=None, **_kw):
        ran.append((tool, arguments))
        return SimpleNamespace(ok=True, message="Done.")
    monkeypatch.setattr(page.registry, "dispatch", dispatch)
    assert (await page.client.post("/api/models/ollama/start")).json() == {"ok": True, "message": "Done."}
    await page.client.post("/api/models/coding/get")
    await page.client.post("/api/models/coding/get?stop=true")
    assert ran == [("start_ollama", {}), ("get_coding_model", {}), ("get_coding_model", {"stop": True})]
