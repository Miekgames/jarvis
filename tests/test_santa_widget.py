"""The Santa tracker widget (the owner, 2026-12-23: "i want a widget exclusive to christmas where it shows me googles
santa tracker"): Google's Santa Tracker on the main screen, only from 1 December to 6 January, and with Christmas mode."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools.widget_tools import widget_match
from backend.services import christmas, last_action
from backend.services import widgets as w

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def season(monkeypatch):
    """Christmas, or not: set_to(True) / set_to(False)."""
    def set_to(on: bool):
        monkeypatch.setattr(christmas, "in_season", lambda today=None: on)
    set_to(True)
    return set_to


@pytest.fixture
async def jarvis(db, settings_store, season):
    last_action.reset()
    services = {"db": db, "settings_store": settings_store, "widgets": w.Widgets(db), "spotify": None, "permissions": None}
    yield build_registry(services), services
    last_action.reset()


@pytest.mark.parametrize("said", ["Santa tracker", "the Santa tracker", "Google's Santa Tracker", "santa", "where's Santa",
                                  "track Santa", "NORAD Santa tracker"])
def test_its_names(said):
    assert w.kind_of(said) == "santa"


def test_only_at_christmas(season):
    assert "santa" in w.offered()
    season(False)
    assert "santa" not in w.offered() and "clock" in w.offered()
    assert set(w.offered()) == set(w.KINDS) - {"santa"}


async def test_it_can_only_be_added_at_christmas(jarvis, season):
    _registry, services = jarvis
    shelf = services["widgets"]
    season(False)
    with pytest.raises(w.WidgetError, match="only at Christmas, from 1 December to 6 January"):
        await shelf.add("santa")
    season(True)
    widget = await shelf.add("santa")
    assert widget["kind"] == "santa" and (widget["w"], widget["h"]) == (4, 6)
    assert not w.on_core(widget["x"], widget["w"])


async def test_when_christmas_is_over_it_comes_off_and_is_back_in_its_place_next_year(jarvis, season):
    _registry, services = jarvis
    shelf = services["widgets"]
    widget = await shelf.add("santa", where="top left")
    await shelf.add("clock")
    season(False)
    assert [s["kind"] for s in await shelf.all()] == ["clock"]
    assert await shelf.all(hidden=True) == []                     # not offered back out of season either
    with pytest.raises(w.WidgetError, match="only at Christmas"):
        await shelf.bring_back(widget["id"])
    season(True)
    back = await shelf.bring_back(widget["id"])
    assert (back["x"], back["y"]) == (widget["x"], widget["y"]) and not back["hidden"]


async def test_christmas_mode_puts_it_up_and_takes_it_down(jarvis):
    _registry, services = jarvis
    shelf = services["widgets"]
    on = await christmas.switch(services, True)
    assert on["message"] == ("Christmas mode is on: Santa hat on, lights up, snow falling, Santa tracker up. "
                             "Want some Christmas music?")
    up = [s for s in await shelf.all() if s["kind"] == "santa"]
    assert len(up) == 1
    again = await christmas.switch(services, True)              # already on: no second one
    assert again["message"] == "Christmas mode is already on. Want some Christmas music?"
    assert len([s for s in await shelf.all() if s["kind"] == "santa"]) == 1
    off = await christmas.switch(services, False)
    assert off["message"].startswith("Christmas mode is off: hat off, lights down, snow gone, Santa tracker down.")
    assert [s for s in await shelf.all() if s["kind"] == "santa"] == []
    await christmas.switch(services, True)                       # the same one, back where it was
    back = [s for s in await shelf.all() if s["kind"] == "santa"]
    assert [b["id"] for b in back] == [up[0]["id"]] and (back[0]["x"], back[0]["y"]) == (up[0]["x"], up[0]["y"])


async def test_with_music_said_up_front_it_comes_too(jarvis):
    _registry, services = jarvis
    on = await christmas.switch(services, True, "none")
    assert on["message"].startswith("Christmas mode is on: Santa hat on, lights up, snow falling, Santa tracker up.")
    assert any(s["kind"] == "santa" for s in await services["widgets"].all())


async def test_out_of_season_christmas_mode_has_no_tracker(jarvis, season):
    _registry, services = jarvis
    season(False)
    on = await christmas.switch(services, True)
    assert on["message"] == "Christmas mode is on: Santa hat on, lights up, snow falling. Want some Christmas music?"
    assert await services["widgets"].all() == []
    off = await christmas.switch(services, False)
    assert "Santa tracker" not in off["message"]


async def test_one_put_up_by_hand_goes_with_christmas_mode_too(jarvis):
    _registry, services = jarvis
    await services["widgets"].add("santa")
    on = await christmas.switch(services, True)
    assert "Santa tracker up" not in on["message"]               # it was already there
    await christmas.switch(services, False)
    assert await services["widgets"].all() == []


async def test_no_room_still_turns_christmas_mode_on(jarvis, monkeypatch):
    _registry, services = jarvis
    monkeypatch.setattr(w, "free_spot", lambda *a, **k: None)
    on = await christmas.switch(services, True)
    assert on["ok"] and christmas.is_on(services["settings_store"])
    assert on["message"] == ("Christmas mode is on: Santa hat on, lights up, snow falling. No Santa tracker: there's no "
                             "room left for another widget. Remove one or make one smaller first. Want some Christmas music?")


async def test_without_widgets_christmas_mode_is_as_before(settings_store, season):
    on = await christmas.switch({"settings_store": settings_store}, True)
    assert on["message"] == "Christmas mode is on: Santa hat on, lights up, snow falling. Want some Christmas music?"


@pytest.mark.parametrize("said", ["show me the Santa tracker", "Show me Google's Santa tracker", "open the Santa tracker",
                                  "show me where Santa is", "track Santa", "santa tracker",
                                  "Jarvis, pull up the Santa tracker please"])
async def test_asking_for_it(jarvis, said):
    registry, _services = jarvis
    assert await widget_match(said, registry.context) == ("add_widget", {"what": "Santa tracker"})


@pytest.mark.parametrize("said", ["put on your Santa hat", "take off your Santa hat", "where's my phone", "track my package"])
async def test_words_that_are_not_it(jarvis, said):
    registry, _services = jarvis
    found = await widget_match(said, registry.context)
    assert found is None or found[1].get("what") != "Santa tracker"


async def test_asked_for_it_goes_up_and_out_of_season_says_why(jarvis, season):
    registry, services = jarvis
    done = await registry.dispatch("add_widget", {"what": "Santa tracker"})
    assert done.ok, done.message
    assert [s["kind"] for s in await services["widgets"].all()] == ["santa"]
    await registry.dispatch("remove_widget", {"widget": "Santa tracker"})
    season(False)
    done = await registry.dispatch("add_widget", {"what": "Santa tracker"})
    assert not done.ok and "only at Christmas" in done.message


def test_the_screen_shows_googles_page_and_nothing_more():
    santa = (ROOT / "frontend/src/components/Widgets/kinds/Santa.tsx").read_text(encoding="utf-8")
    assert "https://santatracker.google.com/tracker.html" in santa
    sandbox = re.search(r'sandbox="([^"]*)"', santa).group(1).split()
    assert "allow-top-navigation" not in " ".join(sandbox) and "allow-scripts" in sandbox
    assert 'referrerPolicy="no-referrer"' in santa                # Google isn't told JARVIS's address
    assert "allow=" not in santa                                  # no camera, microphone or sound before a click
    index = (ROOT / "frontend/src/components/Widgets/kinds/index.ts").read_text(encoding="utf-8")
    assert "santa: SantaWidget" in index
    css = (ROOT / "frontend/src/styles/widgets.css").read_text(encoding="utf-8")
    assert ".widgets--editing .w-santa iframe { pointer-events: none; }" in css


def test_on_christmas_eve_only_the_clear_map_is_seen():
    """The owner, 24 Dec 2026: "the thing that says where santas going next is blocking the tracker". While Santa's
    out, Google's page is drawn wide (its stop card goes beside Santa, not over him) and only the map above its cards
    is seen, scaled to the widget's height."""
    santa = (ROOT / "frontend/src/components/Widgets/kinds/Santa.tsx").read_text(encoding="utf-8")
    clear, page_w, page_h = (int(re.search(rf"const {name} = (\d+);", santa).group(1)) for name in ("CLEAR", "PAGE_W", "PAGE_H"))
    assert clear < 500 and page_w >= 1000 and page_h > clear      # Google's cards start at about 490px down
    assert "const scale = Math.max(0.1, boxH / CLEAR);" in santa
    assert "const width = Math.max(PAGE_W, boxW / scale);" in santa
    assert "left: (boxW - width * scale) / 2" in santa             # the middle of the map, where Santa is
    assert "now.getMonth() === 11 && (now.getDate() === 24 || now.getDate() === 25)" in santa
    assert santa.count("<iframe") == 1                              # one frame: resizing doesn't reload Google's page
    css = (ROOT / "frontend/src/styles/widgets.css").read_text(encoding="utf-8")
    assert ".w-santa { position: relative;" in css and ".w-santa--map iframe { position: absolute; top: 0;" in css


def test_it_is_in_the_help_and_the_guide():
    from backend.services import help as helps

    lines = [line for section in helps.SECTIONS for line in section.lines if "Santa tracker" in line.say]
    assert [line.tool for line in lines] == ["add_widget"]
    guide = (ROOT / "docs/WHAT-JARVIS-CAN-DO.md").read_text(encoding="utf-8")
    assert "“show me the Santa tracker”" in guide


async def test_said_again_while_on_it_comes_back_up(jarvis):
    _registry, services = jarvis
    shelf = services["widgets"]
    await christmas.switch(services, True)
    up = [s for s in await shelf.all() if s["kind"] == "santa"][0]
    await shelf.remove(up["id"])
    again = await christmas.switch(services, True)
    assert again["message"] == "Christmas mode is already on, Santa tracker up. Want some Christmas music?"
    assert [s["id"] for s in await shelf.all() if s["kind"] == "santa"] == [up["id"]]


async def test_on_from_before_it_goes_up_once_as_jarvis_starts(jarvis, season):
    _registry, services = jarvis
    shelf, store = services["widgets"], services["settings_store"]
    await christmas.santa_at_start(services)                        # Christmas mode off: nothing
    assert await shelf.all() == []
    await store.set(christmas.SETTING, {**christmas.DEFAULT, "on": True})   # turned on before there was a tracker
    season(False)
    await christmas.santa_at_start(services)                        # not at Christmas: nothing
    assert await shelf.all() == []
    season(True)
    await christmas.santa_at_start(services)
    up = [s for s in await shelf.all() if s["kind"] == "santa"]
    assert len(up) == 1
    await shelf.remove(up[0]["id"])                                 # taken down: it stays down
    await christmas.santa_at_start(services)
    assert await shelf.all() == []


def test_it_is_looked_at_as_jarvis_starts():
    container = (ROOT / "backend/container.py").read_text(encoding="utf-8")
    assert "_christmas.santa_at_start(" in container
