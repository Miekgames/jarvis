"""v3 idea 56: God's eye view (services/gods_eye.py, api/globe_routes.py, ai/tools/globe_tools.py, GodsEye.tsx).
Pretend sources: nothing here reaches adsb.lol, CelesTrak or aisstream.io."""
from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.ai.tools import globe_tools
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.services import gods_eye as ge

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)
ISS = {"OBJECT_NAME": "ISS (ZARYA)", "OBJECT_ID": "1998-067A", "EPOCH": "2026-12-23T06:03:40.942080",
       "MEAN_MOTION": 15.49963127, "ECCENTRICITY": 0.00067087, "INCLINATION": 51.6325, "RA_OF_ASC_NODE": 84.3206,
       "ARG_OF_PERICENTER": 158.3556, "MEAN_ANOMALY": 201.7718, "CLASSIFICATION_TYPE": "U", "NORAD_CAT_ID": 25544}


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Store:
    def __init__(self):
        self.kept = {}

    def get_cached(self, name, default=None):
        return self.kept.get(name, default)

    async def get(self, name, default=None):
        return self.kept.get(name, default)

    async def set(self, name, value, actor=""):
        self.kept[name] = value


def _eye(flights=None, satellites=None, heard=None):
    asked, listened = [], []

    async def fetch(url):
        asked.append(url)
        if "adsb.lol" in url:
            return flights if flights is not None else {"ac": []}
        if satellites is None:
            raise RuntimeError("down")
        return satellites

    async def listen(key, box, seconds):
        listened.append((key, box, seconds))
        return heard or []

    return ge.GodsEye(_Store(), fetch=fetch, listen=listen, clock=lambda: NOW), asked, listened


def test_the_iss_is_where_its_orbit_says():
    """Checked on 23 Dec 2026 against a live ISS tracker: 24 km apart. Here: the shape of the answer."""
    at = ge.satellite_at(ISS, NOW)
    assert 405 < at["alt_km"] < 430 and abs(at["lat"]) <= 51.7 and -180 <= at["lon"] <= 180
    assert 7.6 < at["speed_kms"] < 7.7 and 92 < at["period_min"] < 94
    later = ge.satellite_at(ISS, NOW + timedelta(minutes=at["period_min"]))
    assert abs(later["lat"] - at["lat"]) < 1.5                      # once round, it's back at about the same latitude


def test_flights_leave_military_out_and_send_only_a_rough_middle():
    eye, asked, _ = _eye(flights={"ac": [
        {"hex": "a1", "flight": "UAL2051 ", "r": "N457UA", "t": "A320", "alt_baro": 36000, "gs": 438.6, "track": 275,
         "lat": 39.85, "lon": -100.87},
        {"hex": "ae1", "flight": "RCH123", "t": "C17", "alt_baro": 30000, "lat": 39.9, "lon": -100.5, "dbFlags": 1},
        {"hex": "a2", "r": "N1", "alt_baro": "ground", "lat": 39.7, "lon": -100.1},
        {"hex": "a3", "flight": "NOPOS"},
    ]})
    got = _run(eye.flights(39.8567, -100.8812, 999))
    assert asked == ["https://api.adsb.lol/v2/point/39.9/-100.9/250"]
    assert [f["name"] for f in got["flights"]] == ["UAL2051", "N1"] and got["left_out"] == 1
    assert got["flights"][1]["on_ground"] is True and got["flights"][1]["altitude_ft"] == 0
    _run(eye.flights(39.86, -100.88))
    assert len(asked) == 1                                           # asked again within 10 s: the same answer


def test_satellites_leave_military_and_classified_ones_out():
    spy = {**ISS, "OBJECT_NAME": "USA 224", "NORAD_CAT_ID": 37348}
    nro = {**ISS, "OBJECT_NAME": "NROL-39", "NORAD_CAT_ID": 39462}
    secret = {**ISS, "OBJECT_NAME": "SOMETHING", "NORAD_CAT_ID": 1, "CLASSIFICATION_TYPE": "C"}
    hubble = {**ISS, "OBJECT_NAME": "HST", "NORAD_CAT_ID": 20580}
    eye, asked, _ = _eye(satellites=[ISS, spy, nro, secret, hubble])
    got = _run(eye.satellites())
    assert sorted(s["name"] for s in got["satellites"]) == ["HST", "ISS (ZARYA)"]
    assert "about right" in got["about"]
    assert len(asked) == len(ge.SATELLITE_GROUPS)
    _run(eye.satellites())
    assert len(asked) == len(ge.SATELLITE_GROUPS)                    # CelesTrak: at most once every two hours
    path = _run(eye.path("25544"))
    assert len(path) == 32 and all(-90 <= la <= 90 and -180 <= lo <= 180 for la, lo in path)
    with pytest.raises(ge.GodsEyeError):
        _run(eye.path("37348"))


def test_celestrak_down_is_said():
    eye, *_ = _eye(satellites=None)
    with pytest.raises(ge.GodsEyeError, match="CelesTrak didn't answer"):
        _run(eye.satellites())


def test_ships_need_the_owners_key_and_leave_navies_out(monkeypatch):
    monkeypatch.setattr(ge, "protect", lambda v: "SEALED:" + v[::-1])
    monkeypatch.setattr(ge, "reveal", lambda v: v[7:][::-1] if str(v).startswith("SEALED:") else v)
    heard = [
        {"MetaData": {"MMSI": 1, "ShipName": "EVER GIVEN ", "latitude": 51.9, "longitude": 4.1},
         "Message": {"PositionReport": {"Sog": 12.1, "Cog": 80}}},
        {"MetaData": {"MMSI": 2, "ShipName": "HMS EXAMPLE", "latitude": 51.8, "longitude": 4.0},
         "Message": {"PositionReport": {}}},
        {"MetaData": {"MMSI": 3, "ShipName": "", "latitude": 51.7, "longitude": 3.9}, "Message": {}},
    ]
    eye, _, listened = _eye(heard=heard)
    off = _run(eye.ships(51.9, 4.1))
    assert off["ships"] == [] and "aisstream.io key" in off["off"] and listened == []
    key = "abcdefghijklmnopqrstuvwxyz012345"
    _run(eye.set_ship_key(key))
    assert key not in str(eye.store.kept) and _run(eye.has_ship_key())
    got = _run(eye.ships(51.93, 4.14))
    assert [s["name"] for s in got["ships"]] == ["EVER GIVEN", "MMSI 3"]
    assert listened[0][0] == key and listened[0][1] == [[46.9, -0.9], [56.9, 9.1]]
    with pytest.raises(ge.GodsEyeError):
        _run(eye.set_ship_key("not a key!"))


def test_the_tools_and_phrases(monkeypatch):
    from backend.ai.tools import globe_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core import events

    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    eye, *_ = _eye(satellites=[ISS])
    store = _Store()
    store.kept["weather_location"] = {"name": "Leeds", "latitude": 53.80, "longitude": -1.55}
    registry = ToolRegistry(ToolContext(gods_eye=eye, settings_store=store))
    globe_tools.register(registry)
    assert registry.get("gods_eye_view").permission == "web.fetch"
    assert _run(registry.get("gods_eye_view").handler(registry.context, show="flights")).ok
    assert published == [("globe.open", {"show": "flights", "lat": 53.8, "lon": -1.6})]
    where = _run(registry.get("where_is_satellite").handler(registry.context, name="the space station"))
    assert where.ok and where.message.startswith("ISS (ZARYA) is about over") and "about right" in where.message
    assert not _run(registry.get("where_is_satellite").handler(registry.context, name="USA 224")).ok
    for said, wanted in [("god's eye view", ("gods_eye_view", {"show": "everything"})),
                         ("Jarvis, show me the globe", ("gods_eye_view", {"show": "everything"})),
                         ("show me the planes", ("gods_eye_view", {"show": "flights"})),
                         ("where's the space station?", ("where_is_satellite", {"name": "ISS"})),
                         ("show me the way home", None)]:
        assert globe_tools.globe_said(said) == wanted, said


def test_the_screen_and_routes():
    screen = (ROOT / "frontend/src/components/GodsEye.tsx").read_text(encoding="utf-8")
    routes = (ROOT / "backend/api/globe_routes.py").read_text(encoding="utf-8")
    assert "img.crossOrigin = 'anonymous'" in screen and "/globe/flights?lat=" in screen
    assert "three" not in (ROOT / "frontend/package.json").read_text(encoding="utf-8")       # no new library
    assert '"web.fetch"' in routes and "globe_routes" in (ROOT / "backend/app.py").read_text(encoding="utf-8")
    assert "case 'globe.open':" in (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")


def test_nothing_about_the_owner_goes_out():
    text = (ROOT / "backend/services/gods_eye.py").read_text(encoding="utf-8")
    assert ge.AGENT == "JARVIS home assistant (a personal, non-commercial globe)"
    assert "def _rough" in text and math.isclose(ge._rough(53.8049), 53.8)


# -- 3.0: "activate the globe view" (the owner, 2026-12-23: "it just doesnt show anything, nothing hapopens") ---------
@pytest.mark.parametrize("said", [
    "activate the globe view", "Jarvis, activate the globe view.", "turn on god's eye view", "open the globe",
    "start god's eye mode", "launch the 3d globe", "bring up the globe", "switch on the globe view", "globe mode on",
])
def test_every_way_of_asking_opens_it(said):
    assert globe_tools.globe_said(said) == ("gods_eye_view", {"show": "everything"})


@pytest.mark.parametrize("said", ["close the globe", "exit god's eye view", "turn off the globe view", "globe view off",
                                  "Jarvis, close god's eye view"])
def test_and_closes_it(said):
    assert globe_tools.globe_said(said) == ("close_gods_eye_view", {})     # works offline too


@pytest.mark.parametrize("said", ["what is a globe", "activate camera mode", "buy a globe", "show me the way home"])
def test_but_not_other_things(said):
    assert globe_tools.globe_said(said) is None


def test_it_opens_on_the_screen_that_asked_and_closes(monkeypatch):
    from backend.core import events
    from backend.core.ws import Connection, WebSocketHub
    from backend.security import context as security_context

    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    async def made():                                    # a connection's queue needs a running loop
        hub = WebSocketHub()
        hub._connections.add(Connection(None, 1, here=True, screen="s-pc-1"))
        hub._connections.add(Connection(None, 1, here=False, screen="s-phone-1"))
        return hub
    hub = _run(made())
    eye, *_ = _eye(satellites=[ISS])
    registry = ToolRegistry(ToolContext(gods_eye=eye, settings_store=_Store(), hub=hub))
    globe_tools.register(registry)
    request = security_context._REQUEST.set(None)
    origin = security_context._ORIGIN.set({})
    try:
        security_context.set_origin(local=False, screen="s-phone-1")
        assert _run(registry.get("gods_eye_view").handler(registry.context)).ok
        assert published[-1] == ("globe.open", {"show": "everything", "screen": "s-phone-1"})
        security_context.set_origin(local=True)                        # said out loud: the PC's screen
        _run(registry.get("gods_eye_view").handler(registry.context))
        assert published[-1][1]["screen"] == "s-pc-1"
        closed = _run(registry.get("gods_eye_view").handler(registry.context, on=False))
        assert closed.ok and published[-1] == ("globe.close", {})
    finally:
        security_context._REQUEST.reset(request)
        security_context._ORIGIN.reset(origin)
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "if (forThisScreen(event.data?.screen)) {" in store and "case 'globe.close':" in store
    view = (ROOT / "frontend/src/components/GodsEye.tsx").read_text(encoding="utf-8")
    assert "window.addEventListener('jarvis:globe-close', closed);" in view


def test_gods_view_without_eye_is_the_same_view():
    """The owner, 2026-12-23: "activate God's view." went to the model."""
    from backend.ai.tools import globe_tools

    assert globe_tools.globe_said("activate God's view.") == ("gods_eye_view", {"show": "everything"})
    assert globe_tools.globe_said("close god's view") == ("close_gods_eye_view", {})
    assert globe_tools.globe_said("god mode") is None
