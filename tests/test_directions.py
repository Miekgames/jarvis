"""Driving directions: OSM place search and routing (all HTTP mocked), the
spoken instructions, the chat phrases, the "where from?" question, and the
tools that open navigation on the screen that asked."""
from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx
import pytest

from backend.ai.tools import directions_tools as dt
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.core.events import bus
from backend.services import directions as dirs

BRANDENBURG = {"lat": 52.51627, "lon": 13.3777}
STATION = {"lat": 52.52508, "lon": 13.3694}
GATE_ROWS = [{"lat": "52.51627", "lon": "13.3777", "name": "Brandenburger Tor",
              "display_name": "Brandenburger Tor, Pariser Platz, Mitte, Berlin, Germany", "type": "attraction"}]

NOMINATIM_ROWS = [
    {"lat": "52.5250840", "lon": "13.3694020", "name": "Berlin Hauptbahnhof",
     "display_name": "Berlin Hauptbahnhof, Europaplatz, Moabit, Mitte, Berlin, 10557, Germany",
     "type": "station"},
    {"lat": "not a number", "lon": "1", "name": "broken row", "display_name": "broken"},
]

OSRM_OK = {
    "code": "Ok",
    "routes": [{
        "distance": 2915.4, "duration": 412.0,
        "geometry": {"type": "LineString",
                     "coordinates": [[13.377704, 52.516275], [13.3770, 52.5190], [13.3700, 52.5240],
                                     [13.369402, 52.525084]]},
        "legs": [{"steps": [
            {"name": "Pariser Platz", "ref": "", "distance": 300.0, "duration": 60.0,
             "maneuver": {"type": "depart", "bearing_after": 2, "location": [13.377704, 52.516275]}},
            {"name": "Ebertstraße", "ref": "B 96", "distance": 900.0, "duration": 120.0,
             "maneuver": {"type": "turn", "modifier": "left", "location": [13.3770, 52.5190]}},
            {"name": "Invalidenstraße", "distance": 700.0, "duration": 100.0,
             "maneuver": {"type": "roundabout", "modifier": "right", "exit": 2, "location": [13.3700, 52.5240]}},
            {"name": "", "distance": 0.0, "duration": 0.0,
             "maneuver": {"type": "arrive", "modifier": "right", "location": [13.369402, 52.525084]}},
        ]}],
    }],
}


class Recorder:
    """A fake OpenStreetMap: answers like the real servers, remembers every request."""

    def __init__(self, nominatim=None, osrm=None, status=200, boom=False):
        self.requests = []
        self.nominatim = NOMINATIM_ROWS if nominatim is None else nominatim
        self.osrm = OSRM_OK if osrm is None else osrm
        self.status, self.boom = status, boom

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.boom:
            raise httpx.ConnectError("no internet", request=request)
        if request.url.host == "nominatim.openstreetmap.org":
            wanted = request.url.params.get("q", "").lower()
            if self.status == 200 and ("brandenburg" in wanted or "mitte" in wanted):
                return httpx.Response(200, json=GATE_ROWS)
            return httpx.Response(self.status, json=self.nominatim)
        if request.url.host == "routing.openstreetmap.de":
            return httpx.Response(self.status, json=self.osrm)
        return httpx.Response(404, json={})


def service(recorder: Recorder, fast: bool = True) -> dirs.DirectionsService:
    svc = dirs.DirectionsService(transport=httpx.MockTransport(recorder))
    if fast:
        svc._nominatim_pace.gap = 0.0
        svc._router_pace.gap = 0.0
    return svc


# -- the wording of turns ---------------------------------------------------
@pytest.mark.parametrize("step, said", [
    ({"name": "Main Street", "maneuver": {"type": "turn", "modifier": "left"}}, "Turn left onto Main Street"),
    ({"name": "", "maneuver": {"type": "turn", "modifier": "sharp right"}}, "Turn sharp right"),
    ({"name": "High St", "ref": "A40", "maneuver": {"type": "turn", "modifier": "slight left"}},
     "Turn slight left onto High St (A40)"),
    ({"name": "Oak Road", "maneuver": {"type": "depart", "bearing_after": 92}}, "Head east on Oak Road"),
    ({"maneuver": {"type": "arrive", "modifier": "left"}}, "You have arrived, on the left"),
    ({"name": "Ring", "maneuver": {"type": "roundabout", "exit": 3}}, "At the roundabout, take the third exit onto Ring"),
    ({"name": "", "rotary_name": "Place de l'Étoile", "maneuver": {"type": "rotary", "exit": 1}},
     "At Place de l'Étoile, take the first exit"),
    ({"name": "M4", "maneuver": {"type": "merge", "modifier": "slight right"}}, "Merge slight right onto M4"),
    ({"name": "", "destinations": "A1: Leeds, York", "maneuver": {"type": "off ramp", "modifier": "slight right"}},
     "Take the exit on the right towards Leeds"),
    ({"name": "", "maneuver": {"type": "fork", "modifier": "slight left"}}, "Keep left at the fork"),
    ({"name": "Elm St", "maneuver": {"type": "end of road", "modifier": "right"}},
     "At the end of the road, turn right onto Elm St"),
    ({"name": "Elm St", "maneuver": {"type": "new name", "modifier": "straight"}}, "Continue onto Elm St"),
    ({"name": "Bridge Rd", "maneuver": {"type": "continue", "modifier": "uturn"}}, "Make a U-turn onto Bridge Rd"),
    ({"name": "", "maneuver": {"type": "something new", "modifier": "right"}}, "Turn right"),
])
def test_turns_are_said_plainly(step, said):
    assert dirs.instruction(step) == said


def test_distances_and_times_read_naturally():
    assert dirs.describe_distance(12400) == "12.4 km (7.7 miles)"
    assert dirs.describe_distance(840) == "840 m (0.5 miles)"
    assert dirs.describe_distance(90) == "90 m (100 yards)"
    assert dirs.describe_duration(412) == "about 7 minutes"
    assert dirs.describe_duration(30) == "about 1 minute"
    assert dirs.describe_duration(3900) == "about 1 hour 5 minutes"
    assert dirs.describe_duration(7200) == "about 2 hours"


def test_positions_are_checked():
    assert dirs.point_of({"lat": "52.5", "lon": 13.4}) == (52.5, 13.4)
    assert dirs.point_of({"lat": 95, "lon": 0}) is None
    assert dirs.point_of({"lat": float("nan"), "lon": 0}) is None
    assert dirs.point_of({"query": "Paris"}) is None
    assert dirs.point_of(None) is None


@pytest.mark.parametrize("words", ["here", "From here", "my location", "my current location", "where I'm standing",
                                   "use my GPS", "this phone", "Here."])
def test_here_means_gps(words):
    assert dirs.is_here(words)


@pytest.mark.parametrize("words", ["Heathrow", "here street", "the airport"])
def test_places_are_not_here(words):
    assert not dirs.is_here(words)


# -- place search --------------------------------------------------------------
async def test_search_identifies_the_app_and_nothing_else():
    recorder = Recorder()
    svc = service(recorder)
    places = await svc.search("Berlin Hauptbahnhof")
    assert places == [{"name": "Berlin Hauptbahnhof", "label": NOMINATIM_ROWS[0]["display_name"],
                       "lat": 52.525084, "lon": 13.369402, "kind": "station"}]   # the broken row is dropped
    request = recorder.requests[0]
    assert request.headers["user-agent"] == "JARVIS-directions/2.0"
    assert "@" not in request.headers["user-agent"]
    assert request.url.path == "/search"
    assert request.url.params["format"] == "jsonv2"
    assert "viewbox" not in request.url.params
    await svc.close()


async def test_search_near_a_start_sends_only_a_rough_area():
    recorder = Recorder()
    svc = service(recorder)
    await svc.search("Tesco", near=(52.516275, 13.377704))
    params = recorder.requests[0].url.params
    assert params["viewbox"] == "12.88,53.02,13.88,52.02"
    assert params["bounded"] == "0"
    assert "52.516275" not in str(recorder.requests[0].url)
    await svc.close()


async def test_searches_are_cached_so_the_same_question_is_asked_once():
    recorder = Recorder()
    svc = service(recorder)
    first = await svc.search("Berlin Hauptbahnhof")
    again = await svc.search("  berlin   HAUPTBAHNHOF ")
    assert first == again
    assert len(recorder.requests) == 1
    await svc.close()


async def test_at_most_one_search_a_second():
    recorder = Recorder()
    svc = service(recorder, fast=False)
    svc._nominatim_pace.gap = 0.3            # the real gap is 1.05 s; the rule is the same
    stamps = []
    original = recorder.__call__

    def stamped(request):
        stamps.append(time.monotonic())
        return original(request)

    svc._transport = httpx.MockTransport(stamped)
    await asyncio.gather(svc.search("one"), svc.search("two"), svc.search("three"))
    assert len(stamps) == 3
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert all(gap >= 0.28 for gap in gaps), gaps
    await svc.close()


async def test_nothing_found_says_so():
    svc = service(Recorder(nominatim=[]))
    with pytest.raises(dirs.DirectionsError, match="couldn't find “Nowhereville”"):
        await svc.place("Nowhereville")
    await svc.close()


async def test_refusal_and_no_internet_are_explained():
    svc = service(Recorder(status=429))
    with pytest.raises(dirs.DirectionsError, match="refusing requests"):
        await svc.search("Paris")
    await svc.close()
    svc = service(Recorder(boom=True))
    with pytest.raises(dirs.DirectionsError, match="couldn't be reached"):
        await svc.search("Paris")
    await svc.close()


async def test_home_and_work_are_never_looked_up_from_memory():
    recorder = Recorder()
    svc = service(recorder)
    for place in ("home", "my house", "Work", "my mom's house"):
        with pytest.raises(dirs.DirectionsError, match="Type the address"):
            await svc.resolve(place)
    assert recorder.requests == []
    await svc.close()


# -- routes ----------------------------------------------------------------------
async def test_a_route_with_every_turn():
    recorder = Recorder()
    svc = service(recorder)
    route = await svc.directions(BRANDENBURG, {"query": "Berlin Hauptbahnhof"})
    osrm = [r for r in recorder.requests if r.url.host == "routing.openstreetmap.de"][0]
    # OSRM wants longitude first.
    assert osrm.url.path == "/routed-car/route/v1/driving/13.37770,52.51627;13.36940,52.52508"
    assert osrm.url.params["steps"] == "true" and osrm.url.params["geometries"] == "geojson"
    assert osrm.headers["user-agent"] == "JARVIS-directions/2.0"
    # The destination was looked up near the start.
    assert "viewbox" in [r for r in recorder.requests if r.url.host.startswith("nominatim")][0].url.params
    assert route["distance_text"] == "2.9 km (1.8 miles)"
    assert route["duration_text"] == "about 7 minutes"
    assert route["geometry"][0] == [52.516275, 13.377704]               # lat, lon for the map
    assert [s["instruction"] for s in route["steps"]] == [
        "Head north on Pariser Platz", "Turn left onto Ebertstraße (B 96)",
        "At the roundabout, take the second exit onto Invalidenstraße", "You have arrived, on the right"]
    assert route["steps"][1]["location"] == [52.519, 13.377]
    assert route["start"]["name"] == "Your location" and route["end"]["name"] == "Berlin Hauptbahnhof"
    assert dirs.summary(route) == ("Driving to Berlin Hauptbahnhof: 2.9 km (1.8 miles), about 7 minutes. "
                                   "First, head north on Pariser Platz.")
    await svc.close()


async def test_routes_are_cached_for_a_few_minutes():
    recorder = Recorder()
    svc = service(recorder)
    await svc.route(BRANDENBURG, STATION)
    await svc.route(BRANDENBURG, STATION)
    assert len(recorder.requests) == 1
    await svc.close()


async def test_no_route_is_said_plainly():
    svc = service(Recorder(osrm={"code": "NoRoute", "routes": []}, status=400))
    with pytest.raises(dirs.DirectionsError, match="no driving route"):
        await svc.route(BRANDENBURG, STATION)
    await svc.close()
    svc = service(Recorder())
    with pytest.raises(dirs.DirectionsError, match="same place"):
        await svc.route(BRANDENBURG, dict(BRANDENBURG))
    await svc.close()


async def test_failures_never_log_a_place_or_a_position(caplog):
    caplog.set_level(logging.DEBUG)
    svc = service(Recorder(status=503, osrm={"code": "Error"}, nominatim=[]))
    with pytest.raises(dirs.DirectionsError):
        await svc.search("221B Baker Street")
    with pytest.raises(dirs.DirectionsError):
        await svc.route(BRANDENBURG, STATION)
    await svc.close()
    svc = service(Recorder(boom=True))
    with pytest.raises(dirs.DirectionsError):
        await svc.route(BRANDENBURG, STATION)
    await svc.close()
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "Baker" not in logged
    assert "52.5" not in logged and "13.3" not in logged


async def test_switched_off_servers_say_so(monkeypatch):
    config = dirs.DirectionsService.config()
    assert config["tiles"] == "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    assert "OpenStreetMap" in config["attribution"] and "fixthemap" in config["attribution"]
    assert config["search"] and config["routing"]
    monkeypatch.setattr(dirs, "NOMINATIM_URL", "")
    monkeypatch.setattr(dirs, "ROUTER_URL", "")
    recorder = Recorder()
    svc = dirs.DirectionsService(transport=httpx.MockTransport(recorder))
    with pytest.raises(dirs.DirectionsError, match="switched off"):
        await svc.search("Paris")
    with pytest.raises(dirs.DirectionsError, match="switched off"):
        await svc.route(BRANDENBURG, STATION)
    assert recorder.requests == []
    assert not dirs.DirectionsService.config()["search"] and not dirs.DirectionsService.config()["routing"]
    await svc.close()


def test_off_in_env_means_off(monkeypatch):
    monkeypatch.setenv("JARVIS_TEST_SERVER", "off")
    assert dirs._server("JARVIS_TEST_SERVER", "https://example.org") == ""
    monkeypatch.setenv("JARVIS_TEST_SERVER", "https://other.example/")
    assert dirs._server("JARVIS_TEST_SERVER", "https://example.org") == "https://other.example"


# -- what the owner says ---------------------------------------------------------
@pytest.mark.parametrize("said, expected", [
    ("directions to Heathrow Airport", ("get_directions", {"destination": "Heathrow Airport"})),
    ("Give me directions to the Eiffel Tower please", ("get_directions", {"destination": "the Eiffel Tower"})),
    ("navigate to 10 Downing Street, London", ("get_directions", {"destination": "10 Downing Street, London"})),
    ("Hey Jarvis, take me to Central Park", ("get_directions", {"destination": "Central Park"})),
    ("can you navigate me to the nearest Tesco?", ("get_directions", {"destination": "the nearest Tesco"})),
    ("how do I drive to Bath", ("get_directions", {"destination": "Bath"})),
    ("directions to the airport from here", ("get_directions", {"destination": "the airport", "start": "here"})),
    ("directions from Paddington Station to Big Ben",
     ("get_directions", {"destination": "Big Ben", "start": "Paddington Station"})),
    ("driving directions to Leeds", ("get_directions", {"destination": "Leeds"})),
    ("stop navigation", ("navigation_view", {"action": "stop"})),
    ("end navigation please", ("navigation_view", {"action": "stop"})),
    ("cancel the navigation", ("navigation_view", {"action": "stop"})),
    ("open directions", ("navigation_view", {"action": "open"})),
    ("show me the map", ("navigation_view", {"action": "open"})),
])
def test_phrases(said, expected):
    assert dt.phrase(said) == expected


@pytest.mark.parametrize("said", [
    "take me to settings", "navigate to the reminders", "directions to it", "what's the route to success?",
    "remember the directions to the cabin", "route to /api/users", "how do I get to level 5", "tell me a joke",
])
def test_not_directions(said):
    assert dt.phrase(said) is None


async def _ask(last: str):
    async def reply():
        return last
    return reply


async def test_where_from_is_answered():
    svc = service(Recorder())
    question = dt.where_from_question("Heathrow")
    assert question.endswith("?")                  # so the next message is read as its answer
    last = await _ask(question)
    for said, start in [("from here", "here"), ("my location", "here"), ("From Paddington station.", "Paddington station"),
                        ("I'm starting from Reading", "Reading"), ("Oxford", "Oxford")]:
        svc.ask_where_from("c1", "Heathrow")
        assert await dt.directions_said(said, "c1", last, svc) == (
            "get_directions", {"destination": "Heathrow", "start": start}), said
    svc.ask_where_from("c1", "Heathrow")
    assert await dt.directions_said("never mind", "c1", last, svc) == ("navigation_view", {"action": "stop"})
    # Something else entirely: not taken as a place, and the question is dropped.
    svc.ask_where_from("c1", "Heathrow")
    assert await dt.directions_said("what's the weather like tomorrow?", "c1", last, svc) is None
    assert svc.pending("c1") is None
    # The conversation moved on: "Oxford" is just "Oxford".
    svc.ask_where_from("c1", "Heathrow")
    assert await dt.directions_said("Oxford", "c1", await _ask("It's 12 degrees."), svc) is None
    # Another conversation isn't waiting on anything.
    svc.ask_where_from("c1", "Heathrow")
    assert await dt.directions_said("Oxford", "c2", last, svc) is None
    await svc.close()


async def test_the_question_expires(monkeypatch):
    svc = service(Recorder())
    svc.ask_where_from("c1", "Heathrow")
    later = time.monotonic() + svc.PENDING_SECONDS + 1
    monkeypatch.setattr(dirs.time, "monotonic", lambda: later)
    assert svc.pending("c1") is None
    await svc.close()


# -- the tools ---------------------------------------------------------------------
class Hub:
    def __init__(self, screens: int):
        self.client_count = screens


def tools(svc, screens: int = 1) -> ToolRegistry:
    registry = ToolRegistry(ToolContext(directions=svc, hub=Hub(screens)))
    dt.register(registry)
    return registry


class Seen:
    def __init__(self):
        self.events = []
        self._off = bus.subscribe("directions.*", self._got)

    async def _got(self, event):
        self.events.append((event.type, event.data))

    async def settle(self):
        for _ in range(5):
            await asyncio.sleep(0)
        self._off()
        return self.events


async def test_directions_without_a_start_ask_where_from():
    svc = service(Recorder())
    seen = Seen()
    result = await tools(svc).dispatch("get_directions", {"destination": "Heathrow"}, conversation_id="c9")
    assert result.ok and result.message == dt.where_from_question("Heathrow")
    assert svc.pending("c9") == "Heathrow"
    assert await seen.settle() == []
    await svc.close()


async def test_from_here_opens_navigation_with_gps():
    svc = service(Recorder())
    svc.ask_where_from("c9", "Heathrow")
    seen = Seen()
    result = await tools(svc).dispatch("get_directions", {"destination": "Heathrow", "start": "from here"},
                                       conversation_id="c9")
    assert result.ok and "GPS position" in result.message and "type a start" in result.message
    assert await seen.settle() == [("directions.open", {"to": {"query": "Heathrow"}, "from": "gps"})]
    assert svc.pending("c9") is None
    await svc.close()


async def test_from_here_with_no_screen_says_so():
    svc = service(Recorder())
    result = await tools(svc, screens=0).dispatch("get_directions", {"destination": "Heathrow", "start": "here"})
    assert not result.ok and "No JARVIS screen" in result.message
    await svc.close()


async def test_from_here_over_discord_says_gps_is_needed(monkeypatch):
    monkeypatch.setattr(dt, "_source", lambda: "discord")
    svc = service(Recorder())
    result = await tools(svc).dispatch("get_directions", {"destination": "Heathrow", "start": "here"})
    assert not result.ok and "Discord" in result.message
    await svc.close()


async def test_a_typed_start_gives_the_summary_and_opens_the_route():
    recorder = Recorder()
    svc = service(recorder)
    seen = Seen()
    result = await tools(svc).dispatch(
        "get_directions", {"destination": "Berlin Hauptbahnhof", "start": "Brandenburger Tor"})
    assert result.ok
    assert result.message.startswith("Driving to Berlin Hauptbahnhof from Brandenburger Tor: 2.9 km (1.8 miles), "
                                     "about 7 minutes. First, head north on Pariser Platz.")
    assert "open on the screen you asked from" in result.message
    events = await seen.settle()
    assert len(events) == 1 and events[0][0] == "directions.open"
    assert events[0][1]["route"]["steps"][1]["instruction"] == "Turn left onto Ebertstraße (B 96)"
    # What goes back to the model or the chat is short: no path, no coordinates.
    assert "geometry" not in json.dumps(result.data)
    await svc.close()


async def test_a_route_over_discord_is_told_not_opened(monkeypatch):
    monkeypatch.setattr(dt, "_source", lambda: "discord")
    svc = service(Recorder())
    seen = Seen()
    result = await tools(svc).dispatch("get_directions", {"destination": "Berlin Hauptbahnhof", "start": "Mitte"})
    assert result.ok and "open directions" in result.message
    assert await seen.settle() == []
    await svc.close()


async def test_home_is_refused_before_anything_is_sent():
    recorder = Recorder()
    svc = service(recorder)
    result = await tools(svc).dispatch("get_directions", {"destination": "Heathrow", "start": "home"})
    assert not result.ok and "from memory" in result.message and "from here" in result.message
    result = await tools(svc).dispatch("get_directions", {"destination": "my office", "start": "here"})
    assert not result.ok and "from memory" in result.message
    assert recorder.requests == []
    await svc.close()


async def test_stop_and_open():
    svc = service(Recorder())
    svc.ask_where_from("c3", "Heathrow")
    seen = Seen()
    stopped = await tools(svc).dispatch("navigation_view", {"action": "stop"}, conversation_id="c3")
    assert stopped.ok and stopped.message == "OK, no directions."
    assert svc.pending("c3") is None
    opened = await tools(svc).dispatch("navigation_view", {"action": "open"})
    assert opened.ok
    assert [e[0] for e in await seen.settle()] == ["directions.stop", "directions.open"]
    none = await tools(svc, screens=0).dispatch("navigation_view", {"action": "open"})
    assert not none.ok
    await svc.close()


def test_directions_is_a_part_of_jarvis_not_a_place():
    from backend.ai.tools.ui_tools import which_panel

    # "Go to directions" reaches the view through the open-panel path; it is never looked up as a place.
    assert which_panel("directions", exact=True) == "directions"
    assert which_panel("the navigation", exact=True) == "directions"
    assert dt.phrase("take me to directions") is None
    assert dt.phrase("take me to the directions station") == ("get_directions",
                                                              {"destination": "the directions station"})


# -- saved places (2.0.2): "save home as …", then "directions home" -------------------------

class _Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value, actor="user"):
        self.values[key] = value
        return value


def _saved(svc):
    from backend.services.saved_places import SavedPlaces

    store = _Store()
    svc.saved = SavedPlaces(store)
    return store


@pytest.mark.parametrize("said, expected", [
    ("directions home", ("get_directions", {"destination": "home"})),
    ("take me home", ("get_directions", {"destination": "home"})),
    ("how do I get home", ("get_directions", {"destination": "home"})),
    ("directions home from the station", ("get_directions", {"destination": "home", "start": "the station"})),
    ("save home as 12 High Street, Leeds", ("save_place", {"name": "home", "address": "12 High Street, Leeds"})),
    ("set my work address to 1 Main St", ("save_place", {"name": "work", "address": "1 Main St"})),
    ("save a place called the gym as 5 Park Road", ("save_place", {"name": "the gym", "address": "5 Park Road"})),
    ("forget my home address", ("forget_place", {"name": "home"})),
    ("what places have you saved?", ("saved_places", {})),
    ("set the volume to 50", None),
    ("set a timer to 5 minutes", None),
    ("how long to get to the airport?", ("get_directions", {"destination": "the airport"})),
    ("how long does it take to drive home from work", ("get_directions", {"destination": "home", "start": "work"})),
    ("how long is the drive to Manchester from here", ("get_directions", {"destination": "Manchester", "start": "here"})),
    ("how long does it take to boil an egg", None),
    ("how long does it take to get to sleep", None),
    ("how long does it take to get to unreal in ranked", None),
    ("how long is a piece of string", None),
])
def test_saved_place_phrases(said, expected):
    assert dt.phrase(said) == expected


async def test_home_unsaved_is_refused_at_once_and_says_how_to_save_it():
    recorder = Recorder()
    svc = service(recorder)
    _saved(svc)
    result = await tools(svc).dispatch("get_directions", {"destination": "home"}, conversation_id="c1")
    assert not result.ok and "from memory" in result.message and "save home as" in result.message
    assert svc.pending("c1") is None and recorder.requests == []        # not "where from?" first
    await svc.close()


async def test_a_saved_place_is_looked_up_as_typed_and_kept_encrypted():
    from backend.security import vault

    recorder = Recorder()
    svc = service(recorder)
    store = _saved(svc)
    registry = tools(svc)
    vault.activate(vault.Vault(bytes(range(32))))
    try:
        saved = await registry.dispatch("save_place", {"name": "my house", "address": "Brandenburger Tor, Berlin"})
        assert saved.ok and saved.data == {"name": "home", "address": "Brandenburger Tor, Berlin"}
        assert "directions home" in saved.message and "OpenStreetMap" in saved.message
        assert store.values["directions_places"]["home"].startswith(vault.PREFIX)

        result = await registry.dispatch("get_directions", {"destination": "Berlin Hauptbahnhof", "start": "home"})
        assert result.ok, result.message
        assert result.message.startswith("Driving to Berlin Hauptbahnhof from Home:")
        asked = [r.url.params.get("q") for r in recorder.requests if r.url.host == "nominatim.openstreetmap.org"]
        assert asked[0] == "Brandenburger Tor, Berlin"                    # the saved words, nothing else
        assert "home" not in [a.lower() for a in asked]

        # The phone's form and the GPS flow send {"query": "home"}: resolved the same way.
        point = await svc.resolve({"query": "home"})
        assert point["name"] == "Home" and point["saved"] == "home"

        listed = await registry.dispatch("saved_places", {})
        assert listed.message == "Saved places: home: Brandenburger Tor, Berlin."
        gone = await registry.dispatch("forget_place", {"name": "home"})
        assert gone.ok and gone.message == "Forgot home."
        again = await registry.dispatch("forget_place", {"name": "home"})
        assert not again.ok and "no saved place" in again.message
    finally:
        vault.activate(None)
        await svc.close()


async def test_saving_a_place_is_checked():
    from backend.services.saved_places import MAX_PLACES, PlaceError, SavedPlaces

    places = SavedPlaces(_Store())
    with pytest.raises(PlaceError):
        await places.save("here", "1 Main St")
    with pytest.raises(PlaceError):
        await places.save("home", "..")
    with pytest.raises(PlaceError):
        await places.save("home", "x" * 201)
    assert await places.save("The Office", "1 Main St") == ("work", "1 Main St")
    assert await places.save("work", "2 Main St") == ("work", "2 Main St")       # changed, not added
    for n in range(MAX_PLACES - 1):
        await places.save(f"place {n}", f"{n} Road")
    with pytest.raises(PlaceError, match="saved places already"):
        await places.save("one more", "9 Road")
