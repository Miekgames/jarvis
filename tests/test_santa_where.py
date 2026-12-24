"""Where Santa is, said from Google's Santa Tracker (the owner, 2026-12-24: "when i ask jarvis where santa is, it
checks santa tracker on google and tells me"). Google's two files are stand-ins here: nothing goes online."""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools.assist_phrases import assist_said
from backend.ai.tools.christmas_tools import santa_said
from backend.services import santa
from backend.services.help import SECTIONS

EST = timezone(timedelta(hours=-5))
ROUTE_URL = "https://firebasestorage.googleapis.com/v0/b/santa-api.appspot.com/o/route%2Fsanta.json?alt=media"
MIN = 60_000
OLD_TAKEOFF = 1577181600000                  # 24 Dec 2019, 10:00 UTC: the route's own clock
TAKEOFF = 1798106400000                      # 24 Dec 2026, 10:00 UTC (5 AM here)
ROUTE = {"destinations": [
    {"id": "takeoff", "arrival": OLD_TAKEOFF, "departure": OLD_TAKEOFF, "presentsDelivered": 0,
     "city": "Santa's Village", "region": "North Pole"},
    {"id": "tokyo", "arrival": OLD_TAKEOFF + 10 * MIN, "departure": OLD_TAKEOFF + 12 * MIN,
     "presentsDelivered": 2_000_000, "city": "Tokyo", "region": "Japan"},
    {"id": "osaka", "arrival": OLD_TAKEOFF + 20 * MIN, "departure": OLD_TAKEOFF + 22 * MIN,
     "presentsDelivered": 1_234_000_000, "city": "Osaka", "region": "Japan"},
    {"id": "hilo", "arrival": OLD_TAKEOFF + 30 * MIN, "departure": OLD_TAKEOFF + 31 * MIN,
     "presentsDelivered": 7_700_000_000, "city": "Hilo", "region": "Hawaii, USA"},
    {"id": "landing", "arrival": OLD_TAKEOFF + 40 * MIN, "departure": OLD_TAKEOFF + 400 * 24 * 60 * MIN,
     "presentsDelivered": 7_700_000_000, "city": "Santa's Village", "region": "North Pole"},
]}


class Google:
    """Stands in for Google's info and route files, and keeps what was asked for."""

    def __init__(self, now_ms: float, route_url: str = ROUTE_URL, down: bool = False):
        self.now_ms, self.route_url, self.down, self.asked = now_ms, route_url, down, []

    async def __call__(self, url: str):
        self.asked.append(url)
        if self.down:
            raise OSError("offline")
        if url == santa.INFO_URL:
            return {"status": "OK", "now": self.now_ms, "takeoff": TAKEOFF, "duration": 40 * MIN,
                    "location": "1.0,2.0", "route": [self.route_url]}
        if url == ROUTE_URL:
            return ROUTE
        raise AssertionError(f"not one of Google's files: {url}")


async def where(now_ms: float, **google):
    return await santa.Santa(fetch=Google(now_ms, **google), tz=EST).where()


@pytest.mark.parametrize("now_ms, state, message", [
    (TAKEOFF - 3 * 60 * MIN, "before",
     "Santa hasn't left the North Pole yet. He takes off today at 5 AM, in about 3 hours."),
    (TAKEOFF - 3 * 24 * 60 * MIN, "before", "Santa hasn't left the North Pole yet. He takes off on Thursday, December 24 at 5 AM."),
    (TAKEOFF + 4 * MIN, "flying",
     "Santa just took off from the North Pole and is flying to Tokyo, Japan. He lands there in about 6 minutes."),
    (TAKEOFF + 11 * MIN, "stop", "Santa's in Tokyo, Japan right now, delivering presents. Next stop: Osaka, Japan. "
                                 "He's delivered about 1 million presents so far."),
    (TAKEOFF + 15 * MIN, "flying", "Santa's flying from Tokyo, Japan to Osaka, Japan, and lands in about 5 minutes. "
                                   "He's delivered about 2 million presents so far."),
    (TAKEOFF + 25 * MIN, "flying", "Santa's flying from Osaka, Japan to Hilo, Hawaii, USA, and lands in about 5 minutes. "
                                   "He's delivered about 1.2 billion presents so far."),
    (TAKEOFF + 39 * MIN + 50_000, "flying", "Santa's on his way home to the North Pole from Hilo, Hawaii, USA, and is "
                                            "home any moment now. He's delivered about 7.7 billion presents so far."),
    (TAKEOFF + 41 * MIN, "home", "Santa's back at the North Pole. He got home today at 5:40 AM, with about 7.7 billion "
                                 "presents delivered."),
    (TAKEOFF + 5 * 24 * 60 * MIN, "home", "Santa's back at the North Pole. His trip is over for this year, with about "
                                          "7.7 billion presents delivered."),
])
async def test_where_santa_is(now_ms, state, message):
    found = await where(now_ms)
    assert found["ok"] and found["state"] == state
    assert found["message"] == message
    assert "location" not in found and "1.0,2.0" not in str(found)        # Google's guess at where the owner is


async def test_the_presents_count_up_at_a_stop():
    found = await where(TAKEOFF + 21 * MIN)                 # halfway through Osaka
    assert found["state"] == "stop" and found["at"] == "Osaka, Japan"
    assert found["presents"] == 2_000_000 + (1_234_000_000 - 2_000_000) // 2
    assert "Next stop: Hilo, Hawaii, USA." in found["message"]


async def test_the_last_stop_has_no_next_stop():
    found = await where(TAKEOFF + 30 * MIN + 30_000)
    assert found["state"] == "stop" and "Next stop" not in found["message"]


async def test_only_googles_two_files_and_no_fingerprint():
    google = Google(TAKEOFF + 15 * MIN)
    finder = santa.Santa(fetch=google, tz=EST)
    await finder.where()
    await finder.where()
    assert google.asked == [santa.INFO_URL, ROUTE_URL, santa.INFO_URL]    # the route is kept, the info isn't
    assert "fingerprint=&" in santa.INFO_URL


@pytest.mark.parametrize("route_url", ["https://example.com/route.json", "http://firebasestorage.googleapis.com/x",
                                       "https://firebasestorage.googleapis.com.example.com/x"])
async def test_a_route_anywhere_but_google_is_never_fetched(route_url):
    google = Google(TAKEOFF + 15 * MIN, route_url=route_url)
    found = await santa.Santa(fetch=google, tz=EST).where()
    assert not found["ok"] and found["message"] == santa.UNREACHABLE
    assert google.asked == [santa.INFO_URL]


async def test_offline_says_so():
    found = await where(TAKEOFF, down=True)
    assert found == {"ok": False, "message": "I couldn't reach Google's Santa Tracker just now, so I can't say where "
                                             "Santa is."}


@pytest.mark.parametrize("said", [
    "where's Santa?", "Where is Santa right now?", "where is santa", "Jarvis, where's Santa?", "where's Santa now",
    "where is Santa Claus", "where in the world is Santa?", "where is Santa at", "where's Santa's sleigh",
    "can you tell me where Santa is right now?", "do you know where Santa is", "check where Santa is",
    "check the Santa tracker", "check Google's Santa tracker", "where is Santa on Google's Santa tracker",
    "has Santa left yet?", "has Santa left the North Pole yet", "has Santa taken off", "is Santa on his way",
    "when does Santa take off?", "when does Santa take flight?", "has Santa taken flight yet", "what time is Santa leaving",
    "how many presents has Santa delivered so far?", "where's Father Christmas",
    "okay, where's Santa?", "hey Jarvis, where is Santa right now please", "Jarvis, can you check where Santa is?",
])
async def test_the_words(said):
    assert santa_said(said) == ("santa_where", {})
    assert await assist_said(said, {}) == ("santa_where", {})


@pytest.mark.parametrize("said", ["show me the Santa tracker", "track Santa", "show me where Santa is",
                                  "open the Santa tracker"])
async def test_the_map_is_still_the_widget(said, db, settings_store, monkeypatch):
    from backend.services import christmas
    from backend.services import widgets as w

    monkeypatch.setattr(christmas, "in_season", lambda today=None: True)
    registry = build_registry({"db": db, "settings_store": settings_store, "widgets": w.Widgets(db)})
    assert santa_said(said) is None
    assert await assist_said(said, registry.context) == ("add_widget", {"what": "Santa tracker"})


@pytest.mark.parametrize("said", ["put on your Santa hat", "where's my phone", "where is my Santa hat",
                                  "don't tell me where Santa is", "I saw Santa at the mall", "Santa is coming tonight"])
async def test_words_that_are_not_it(said):
    assert santa_said(said) is None
    assert await assist_said(said, {}) != ("santa_where", {})


async def test_the_tool_says_it_and_says_when_it_cant(db, settings_store):
    services = {"db": db, "settings_store": settings_store,
                "santa": santa.Santa(fetch=Google(TAKEOFF + 15 * MIN), tz=EST)}
    done = await build_registry(services).dispatch("santa_where", {})
    assert done.ok and done.message.startswith("Santa's flying from Tokyo, Japan to Osaka, Japan")
    services["santa"] = santa.Santa(fetch=Google(TAKEOFF, down=True), tz=EST)
    done = await build_registry(services).dispatch("santa_where", {})
    assert not done.ok and done.message == santa.UNREACHABLE


def test_its_on_the_help_list():
    lines = [line for section in SECTIONS for line in section.lines if line.tool == "santa_where"]
    assert lines and "Google’s Santa Tracker" in lines[0].what
