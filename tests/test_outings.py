"""The outing planner (3.0, idea 68). Pretend OpenStreetMap, Overpass and Wikimedia Commons: nothing goes online."""
import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs

import httpx

from backend.services import outings as out
from backend.services.outings import OutingError, Outings, kinds_for, metres, plan_from, place_of, query, say

ROOT = Path(__file__).resolve().parent.parent
LEEDS = (53.7997, -1.5492)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _el(i, name, amenity, dlat, dlon, **tags):
    return {"type": "node", "id": i, "lat": LEEDS[0] + dlat, "lon": LEEDS[1] + dlon,
            "tags": {"name": name, "amenity": amenity, **tags}}


ELEMENTS = [
    _el(1, "Far Restaurant", "restaurant", 0.010, 0.0),
    _el(2, "The Olive", "restaurant", 0.001, 0.0, cuisine="italian;pizza", opening_hours="Mo-Su 12:00-23:00",
        website="https://olive.example", **{"addr:street": "Briggate", "addr:housenumber": "12"}),
    _el(3, "The Swan", "pub", 0.0015, 0.0005),
    _el(4, "Far Bar", "bar", 0.009, 0.009),
    _el(5, "Hyde Park Picture House", "cinema", 0.003, 0.002, website="javascript:alert(1)"),
    {"type": "way", "id": 6, "center": {"lat": LEEDS[0] + 0.004, "lon": LEEDS[1]},
     "tags": {"name": "Grand Theatre", "amenity": "theatre"}},
    _el(7, "", "restaurant", 0.0, 0.0),                       # no name: left out
    _el(8, "The Olive", "restaurant", 0.001, 0.0),            # the same place twice: once
    _el(9, "A Bank", "bank", 0.0, 0.0),                       # not an outing
]

PAGES = {"1": {"index": 1, "title": "File:Briggate at night.jpg", "imageinfo": [{
    "mime": "image/jpeg", "thumburl": "https://upload.wikimedia.org/x/640px-Briggate.jpg",
    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Briggate_at_night.jpg",
    "extmetadata": {"Artist": {"value": '<a href="//x">Sam &amp; Co</a>'}, "LicenseShortName": {"value": "CC BY-SA 4.0"}}}]},
         "2": {"index": 2, "title": "File:Map.svg", "imageinfo": [{"mime": "image/svg+xml", "thumburl": "https://u/x.png"}]},
         "3": {"index": 3, "title": "File:Arcade.jpg", "imageinfo": [{
             "mime": "image/jpeg", "thumburl": "https://upload.wikimedia.org/y/640px-Arcade.jpg",
             "descriptionurl": "https://commons.wikimedia.org/wiki/File:Arcade.jpg", "extmetadata": {}}]}}


class Servers:
    def __init__(self, elements=ELEMENTS, overpass_status=200, commons_down=False):
        self.elements, self.overpass_status, self.commons_down = elements, overpass_status, commons_down
        self.asked = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        assert request.headers["user-agent"] == "JARVIS-outings/3.0"
        if "overpass" in request.url.host:
            body = parse_qs(request.content.decode("utf-8"))["data"][0]
            assert "around:1500,53.800,-1.549" in body, "the spot, to about 100 metres"
            if self.overpass_status != 200:
                return httpx.Response(self.overpass_status)
            return httpx.Response(200, json={"elements": self.elements})
        if "wikimedia" in request.url.host:
            if self.commons_down:
                raise httpx.ConnectError("down")
            return httpx.Response(200, json={"query": {"pages": PAGES}})
        raise AssertionError(f"nothing else is asked: {request.url}")


class Directions:
    def __init__(self):
        self.asked = []

    async def place(self, where):
        self.asked.append(where)
        if where == "Nowhere":
            from backend.services.directions import DirectionsError

            raise DirectionsError("I couldn't find “Nowhere” on OpenStreetMap.")
        return {"name": "Leeds", "label": "Leeds, West Yorkshire, England", "lat": LEEDS[0], "lon": LEEDS[1]}


class Weather:
    def __init__(self, home=None):
        class Store:
            async def get(self, key, default=None):
                assert key == "weather_location"
                return home
        self.settings_store = Store()


def _outings(servers=None, home=None):
    servers = servers or Servers()
    return Outings(Directions(), Weather(home), transport=httpx.MockTransport(servers)), servers


def test_places_as_mapped():
    centre = LEEDS
    olive = place_of(ELEMENTS[1], centre)
    assert olive["name"] == "The Olive" and olive["what"] == "Dinner" and olive["cuisine"] == "italian, pizza"
    assert olive["street"] == "12 Briggate" and olive["hours"] == "Mo-Su 12:00-23:00"
    assert olive["website"] == "https://olive.example" and olive["osm"] == "https://www.openstreetmap.org/node/2"
    assert place_of(ELEMENTS[4], centre)["website"] == "", "only a real web address is linked"
    assert place_of(ELEMENTS[5], centre)["lat"] == LEEDS[0] + 0.004, "a building's middle"
    assert place_of(ELEMENTS[6], centre) is None and place_of(ELEMENTS[8], centre) is None
    assert kinds_for("dinner") == (("restaurant",), "Somewhere to eat")
    assert kinds_for("a drink")[0] == ("bar", "pub") and kinds_for("")[1] == "A night out"
    assert '"amenity"~"^(restaurant)$"' in query(53.79971, -1.54921, ("restaurant",))
    assert 100 < metres(LEEDS, (LEEDS[0] + 0.001, LEEDS[1])) < 120


def test_a_night_out_planned(monkeypatch):
    monkeypatch.setattr(out, "OVERPASS_URL", "https://overpass-api.de/api/interpreter")
    monkeypatch.setattr(out, "COMMONS_URL", "https://commons.wikimedia.org/w/api.php")
    outings, servers = _outings()
    plan = _run(outings.plan("Leeds"))
    stops = plan["stops"]
    assert [s["name"] for s in stops] == ["The Olive", "The Swan", "Hyde Park Picture House"]
    assert [s["at"] for s in stops] == ["7:00 pm", "8:45 pm", "9:45 pm"] and stops[2]["what"] == "A late film"
    assert stops[1]["walk"] == "1 min walk" and "walk" not in stops[0]
    assert plan["count"] == 6 and {p["name"] for p in plan["others"]} == {"Far Restaurant", "Far Bar", "Grand Theatre"}
    assert [p["by"] for p in plan["photos"]] == ["Sam & Co", "Unknown"] and plan["photos"][0]["licence"] == "CC BY-SA 4.0"
    assert all(p["src"].startswith("https://upload.wikimedia.org/") for p in plan["photos"]), "no drawings, only photos"
    said = say(plan)
    assert "7:00 pm, dinner at The Olive" in said and "nothing is booked" in said
    for word in ("star", "rating", "review"):
        assert word not in json.dumps(plan).lower(), "no ratings: OpenStreetMap has none"
    assert outings.recent() is plan
    again = _run(outings.plan("Leeds"))
    assert again["stops"][0]["name"] == "The Olive" and len(servers.asked) == 2, "the second time is from memory"


def test_one_kind_and_home(monkeypatch):
    monkeypatch.setattr(out, "OVERPASS_URL", "https://overpass-api.de/api/interpreter")
    monkeypatch.setattr(out, "COMMONS_URL", "https://commons.wikimedia.org/w/api.php")
    outings, servers = _outings(home={"name": "Leeds", "latitude": LEEDS[0], "longitude": LEEDS[1]})
    plan = _run(outings.plan("", "dinner"))
    assert [s["name"] for s in plan["stops"]] == ["The Olive"] and not plan["night_out"]
    assert outings.directions.asked == [], "the city the weather is for: nothing looked up"
    assert "OpenStreetMap has its hours as Mo-Su 12:00-23:00" in say(plan)


def test_honest_when_it_cannot(monkeypatch):
    monkeypatch.setattr(out, "OVERPASS_URL", "https://overpass-api.de/api/interpreter")
    monkeypatch.setattr(out, "COMMONS_URL", "https://commons.wikimedia.org/w/api.php")

    def fails(outings, *args):
        try:
            _run(outings.plan(*args))
        except OutingError as exc:
            return str(exc)
        return "planned"

    assert "Where?" in fails(_outings()[0], "")
    assert "couldn't find" in fails(_outings()[0], "Nowhere")
    assert "where you live" in fails(_outings()[0], "my house")
    assert "busy" in fails(_outings(Servers(overpass_status=429))[0], "Leeds")
    assert "doesn't have any" in fails(_outings(Servers(elements=[]))[0], "Leeds", "dancing")
    plan = _run(_outings(Servers(commons_down=True))[0].plan("Leeds"))
    assert plan["photos"] == [] and plan["stops"], "no photos isn't a failure"
    monkeypatch.setattr(out, "OVERPASS_URL", "")
    assert "switched off" in fails(_outings()[0], "Leeds")


def test_said_and_shown(monkeypatch):
    from backend.ai.tools import outing_tools
    from backend.ai.tools.outing_tools import outing_said
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core.events import bus

    assert outing_said("plan a night out in Leeds") == ("plan_outing", {"where": "Leeds"})
    assert outing_said("Jarvis, plan us a night out") == ("plan_outing", {"where": ""})
    assert outing_said("plan a date night near York tonight") == ("plan_outing", {"where": "York"})
    assert outing_said("find somewhere for dinner near York") == ("plan_outing", {"where": "York", "what": "dinner"})
    assert outing_said("where should we go for drinks in Bath?") == ("plan_outing", {"where": "Bath", "what": "drinks"})
    assert outing_said("plan my day") is None and outing_said("show me more") is None

    monkeypatch.setattr(out, "OVERPASS_URL", "https://overpass-api.de/api/interpreter")
    monkeypatch.setattr(out, "COMMONS_URL", "https://commons.wikimedia.org/w/api.php")
    published = []
    monkeypatch.setattr(bus, "publish", lambda kind, data=None, source="": published.append(kind))
    outings, _ = _outings()
    registry = ToolRegistry(ToolContext(outings=outings))
    outing_tools.register(registry)
    nothing = _run(registry.get("outing_photos").handler(registry.context))
    assert not nothing.ok
    planned = _run(registry.get("plan_outing").handler(registry.context, where="Leeds"))
    assert planned.ok and "The Olive" in planned.message
    assert outing_said("show me more", outings) == ("outing_photos", {})
    more = _run(registry.get("outing_photos").handler(registry.context))
    assert more.ok and "may not show the place itself" in more.message
    assert published == ["outing.open", "outing.more"]

    from backend.ai.tools.assist_phrases import assist_said

    assert _run(assist_said("plan a night out in Leeds", None)) == ("plan_outing", {"where": "Leeds"})
    assert _run(assist_said("plan an evening in York", None)) == ("plan_outing", {"where": "York"})
    assert outing_said("plan my evening") is None and outing_said("plan my night") is None, "planning time, not an outing"
    assert _run(assist_said("find somewhere for dinner near York", None)) == \
        ("plan_outing", {"where": "York", "what": "dinner"})
    assert _run(assist_said("show me more", ToolContext(outings=outings))) == ("outing_photos", {})


def test_the_card():
    card = (ROOT / "frontend/src/components/OutingCard.tsx").read_text(encoding="utf-8")
    for words in ("flyTo", "outing__pin", "Show me more", "OpenStreetMap says:", "nothing is booked", "Wikimedia Commons",
                  "/directions/config", "may not show the place itself"):
        assert words in card, words
    css = (ROOT / "frontend/src/styles/global.css").read_text(encoding="utf-8")
    assert ".outing__tiles { filter: invert(1)" in css and "#ff3b30" in css, "a dark map, a red pin"
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'outing.open'" in store and "case 'outing.more'" in store
    assert "<OutingCard />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "Outings(" in (ROOT / "backend/container.py").read_text(encoding="utf-8")
