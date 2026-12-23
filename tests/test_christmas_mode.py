"""Christmas mode: a Santa hat, falling snow and Christmas music -- on and off by voice, the top bar or the route.

From the owner: "add a christmas mode for a bit, when you activate it, it plays iheart christmas or spotify
christmas songs (both are fine) and it gives jarvis a santa hat, and a snow falling animation". No real Spotify,
browser or music is used here.
"""
from __future__ import annotations

import asyncio
import copy
import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools.christmas_tools import christmas_said
from backend.integrations.spotify import Spotify, SpotifyError
from backend.services import christmas

ROOT = Path(__file__).resolve().parents[1]


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Store:
    def __init__(self, data=None):
        self.data = copy.deepcopy(data or {})

    def get_cached(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    async def get(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    async def set(self, key, value, actor="user"):
        self.data[key] = copy.deepcopy(value)
        return value

    async def patch(self, key, updates, actor="user"):
        self.data[key] = {**self.data.get(key, {}), **updates}
        return self.data[key]


class Permissions:
    def __init__(self, off=()):
        self.off = set(off)

    def allowed(self, key):
        return key not in self.off


class FakeSpotify:
    def __init__(self, linked=True, fails=False, playing_context="spotify:playlist:xmas1", playing=True):
        self.linked, self.fails = linked, fails
        self.now = {"playing": playing, "context": playing_context, "name": "Jingle Bell Rock"}
        self.calls = []

    async def connected(self):
        return self.linked

    async def play_christmas(self):
        self.calls.append("play_christmas")
        if self.fails:
            raise SpotifyError("Spotify only lets apps control music on Premium accounts.")
        return {"from": "yours", "name": "Christmas Mix", "by": "", "uri": "spotify:playlist:xmas1", "device": "Phone"}

    async def now_playing(self):
        return self.now

    async def control(self, action):
        self.calls.append(action)
        return "Paused."


class Pages:
    def __init__(self, works=True):
        self.works, self.opened = works, []

    async def __call__(self, url):
        self.opened.append(url)
        return (True, "Opened www.iheart.com in your browser.") if self.works else (False, "no browser")


def world(spotify=None, off=(), data=None):
    store = Store(data)
    return {"settings_store": store, "spotify": spotify, "permissions": Permissions(off)}, store


# -- the words ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, music", [
    ("Christmas mode", "ask"), ("turn on Christmas mode", "ask"), ("make it Christmas", "ask"),
    ("let's get festive", "ask"), ("Let’s get festive!", "ask"), ("put on your Santa hat", "ask"),
    ("activate Christmas mode.", "ask"),
    ("Jarvis, Christmas mode with Spotify", "spotify"), ("turn on Christmas mode with iHeart", "iheart"),
    ("christmas mode with iheartradio", "iheart"), ("put on your Santa hat with no music", "none"),
    ("make it Christmas without music", "none"), ("could you turn on christmas mode please", "ask"),
])
def test_the_on_words(said, music):
    assert christmas_said(said) == ("christmas_mode", {"on": True, "music": music})


@pytest.mark.parametrize("said", ["turn off Christmas mode", "Christmas mode off", "Christmas is over",
                                  "no more Christmas", "take off your Santa hat", "take your santa hat off",
                                  "Jarvis, stop Christmas mode", "exit christmas mode"])
def test_the_off_words(said):
    assert christmas_said(said) == ("christmas_mode", {"on": False})


@pytest.mark.parametrize("said", ["it's Christmas", "play Christmas music", "how many days until Christmas",
                                  "merry Christmas", "what should I get my mom for Christmas", "christmas is coming"])
def test_words_that_stay_chat_or_music(said):
    assert christmas_said(said) is None


def test_the_season():
    assert christmas.in_season(dt.date(2026, 12, 1)) and christmas.in_season(dt.date(2027, 1, 6))
    assert not christmas.in_season(dt.date(2026, 11, 30)) and not christmas.in_season(dt.date(2027, 1, 7))


# -- on ------------------------------------------------------------------------------------------------------------
def test_on_plays_spotify_and_keeps_the_state():
    spotify = FakeSpotify()
    services, store = world(spotify)
    pages = Pages()
    result = _run(christmas.switch(services, True, "auto", pages))
    assert result["on"] and result["playing"] == "spotify"
    assert "Santa hat on, lights up, snow falling" in result["message"] and "your playlist **Christmas Mix** on Phone" in result["message"]
    saved = store.data["christmas"]
    assert saved["on"] is True and saved["playing"] == "spotify" and saved["context"] == "spotify:playlist:xmas1"
    assert saved["since"] and pages.opened == []
    assert christmas.is_on(store)


def test_without_spotify_it_opens_iheart():
    services, store = world(FakeSpotify(linked=False))
    pages = Pages()
    result = _run(christmas.switch(services, True, "auto", pages))
    assert pages.opened == [christmas.IHEART] and result["playing"] == "iheart"
    assert "Spotify isn't connected." in result["message"] and "iHeart's Christmas Pop" in result["message"]


def test_when_spotify_fails_it_falls_back_to_iheart_unless_spotify_was_asked_for():
    services, _ = world(FakeSpotify(fails=True))
    pages = Pages()
    result = _run(christmas.switch(services, True, "auto", pages))
    assert result["playing"] == "iheart" and "Premium" in result["message"] and pages.opened
    services, store = world(FakeSpotify(fails=True))
    pages = Pages()
    result = _run(christmas.switch(services, True, "spotify", pages))
    assert result["on"] and result["playing"] == "" and pages.opened == []
    assert "with iHeart" in result["message"] and store.data["christmas"]["on"] is True


def test_with_iheart_or_no_music():
    spotify = FakeSpotify()
    services, _ = world(spotify)
    pages = Pages()
    assert _run(christmas.switch(services, True, "iheart", pages))["playing"] == "iheart" and spotify.calls == []
    services, store = world(FakeSpotify())
    result = _run(christmas.switch(services, True, "none", Pages()))
    assert result["playing"] == "" and "No music" in result["message"] and store.data["christmas"]["on"]


def test_without_the_permissions_the_hat_and_snow_still_come():
    spotify = FakeSpotify()
    services, store = world(spotify, off=("media.control", "apps.launch"))
    pages = Pages()
    result = _run(christmas.switch(services, True, "auto", pages))
    assert result["on"] and store.data["christmas"]["on"] and result["playing"] == ""
    assert "Control media" in result["message"] and "Launch applications" in result["message"]
    assert spotify.calls == [] and pages.opened == []


def test_already_on_says_so_and_more_music_can_be_asked_for():
    services, store = world(FakeSpotify(linked=False))
    _run(christmas.switch(services, True, "none", Pages()))
    since = store.data["christmas"]["since"]
    again = _run(christmas.switch(services, True, "ask", Pages()))
    assert again["message"] == "Christmas mode is already on. Want some Christmas music?" and again["asked"]
    pages = Pages()
    again = _run(christmas.switch(services, True, "iheart", pages))
    assert again["playing"] == "iheart" and store.data["christmas"]["since"] == since
    playing = _run(christmas.switch(services, True, "ask", Pages()))
    assert playing["message"] == "Christmas mode is already on, with the Christmas music going." and not playing["asked"]


# -- it asks before playing music (the owner, 2026-12-23) ----------------------------------------------------------
def test_on_asks_about_music_first():
    spotify = FakeSpotify()
    services, store = world(spotify)
    pages = Pages()
    at = dt.datetime(2026, 12, 23, 7, 30, 0)
    result = _run(christmas.switch(services, True, "ask", pages, now=at))
    assert result == {"ok": True, "on": True, "playing": "", "asked": True,
                      "message": "Christmas mode is on: Santa hat on, lights up, snow falling. Want some Christmas music?"}
    assert spotify.calls == [] and pages.opened == [] and store.data["christmas"]["on"] is True
    assert store.data["christmas"]["offered"] == "2026-12-23T07:30:00"
    assert christmas.offer_open(store, at + dt.timedelta(seconds=90))
    assert not christmas.offer_open(store, at + dt.timedelta(seconds=121)), "two minutes, then “yes” means what it usually does"


@pytest.mark.parametrize("said, wanted", [
    ("yes", ("christmas_music", {"play": True, "music": "auto"})),
    ("Yes please!", ("christmas_music", {"play": True, "music": "auto"})),
    ("sure", ("christmas_music", {"play": True, "music": "auto"})),
    ("yeah, play some music", ("christmas_music", {"play": True, "music": "auto"})),
    ("go ahead", ("christmas_music", {"play": True, "music": "auto"})),
    ("with iHeart", ("christmas_music", {"play": True, "music": "iheart"})),
    ("yes, on Spotify", ("christmas_music", {"play": True, "music": "spotify"})),
    ("no thanks", ("christmas_music", {"play": False})),
    ("nah", ("christmas_music", {"play": False})),
    ("not now", ("christmas_music", {"play": False})),
    ("what's the weather", None),
])
def test_the_answers_while_it_waits(said, wanted):
    services, store = world(FakeSpotify())
    _run(christmas.switch(services, True, "ask", Pages()))
    assert christmas_said(said, store) == wanted
    assert christmas_said(said) is None or said == "what's the weather", "without the settings it's never an answer"


def test_yes_means_nothing_here_once_it_stops_waiting():
    services, store = world(FakeSpotify())
    _run(christmas.switch(services, True, "ask", Pages(), now=dt.datetime.now() - dt.timedelta(minutes=5)))
    assert christmas_said("yes", store) is None and christmas_said("no thanks", store) is None
    services, store = world(FakeSpotify())
    assert christmas_said("yes", store) is None, "never asked"


def test_yes_plays_and_no_does_not():
    spotify = FakeSpotify()
    services, store = world(spotify)
    _run(christmas.switch(services, True, "ask", Pages()))
    played = _run(christmas.answer(services, True, "auto", Pages()))
    assert played["playing"] == "spotify" and "your playlist **Christmas Mix** on Phone" in played["message"]
    assert store.data["christmas"]["offered"] == "" and not christmas.offer_open(store)
    services, store = world(FakeSpotify())
    _run(christmas.switch(services, True, "ask", Pages()))
    declined = _run(christmas.answer(services, False))
    assert declined["message"].startswith("Okay, no music.") and declined["playing"] == ""
    assert store.data["christmas"]["on"] is True and not christmas.offer_open(store)
    services, _ = world(FakeSpotify())
    assert not _run(christmas.answer(services, True))["ok"], "nothing to answer with the mode off"


# -- off -----------------------------------------------------------------------------------------------------------
def test_off_pauses_the_christmas_music_it_started():
    spotify = FakeSpotify()
    services, store = world(spotify)
    _run(christmas.switch(services, True, "auto", Pages()))
    result = _run(christmas.switch(services, False))
    assert not result["on"] and "pause" in spotify.calls and "Paused the Christmas music" in result["message"]
    assert store.data["christmas"]["on"] is False and store.data["christmas"]["playing"] == ""
    assert not christmas.is_on(store)


def test_off_leaves_other_music_alone():
    spotify = FakeSpotify()
    services, _ = world(spotify)
    _run(christmas.switch(services, True, "auto", Pages()))
    spotify.now = {"playing": True, "context": "spotify:album:something-else"}
    result = _run(christmas.switch(services, False))
    assert "pause" not in spotify.calls and "hat off, lights down, snow gone" in result["message"]


def test_off_after_iheart_says_to_close_the_tab():
    services, _ = world(FakeSpotify(linked=False))
    _run(christmas.switch(services, True, "auto", Pages()))
    result = _run(christmas.switch(services, False))
    assert "Close the iHeart tab" in result["message"] and "can't close browser tabs" in result["message"]


def test_off_when_it_was_not_on():
    services, _ = world(FakeSpotify())
    assert _run(christmas.switch(services, False))["message"] == "Christmas mode wasn't on."


# -- Spotify's Christmas music ---------------------------------------------------------------------------------------
class Reply:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.text, self.headers = status, body or {}, "", {}

    def json(self):
        return self._body


def spotify_with(answers, playlists):
    spotify = Spotify(Store(), 8000)
    played = []

    async def api(method, path, **kwargs):
        if path == "/me/player/devices":
            return Reply(200, {"devices": [{"id": "d1", "name": "PC", "type": "Computer", "is_active": True}]})
        if path.startswith("/me/playlists"):
            return Reply(200, {"items": playlists, "next": None})
        if path.startswith("/search"):
            kind = "playlist" if "type=playlist" in path else "album"
            items = [{"name": f"Christmas {kind} {i}", "uri": f"spotify:{kind}:{i}", "artists": [{"name": "Various"}]}
                     for i in range(3)]
            return Reply(200, {kind + "s": {"items": items}})
        if path.startswith("/me/player/play"):
            played.append(kwargs["json"]["context_uri"])
            return answers.pop(0)
        raise AssertionError(path)

    spotify._api = api
    return spotify, played


def test_spotify_plays_the_owners_own_christmas_playlist_first():
    spotify, played = spotify_with([Reply(204)], [{"name": "Gym", "uri": "spotify:playlist:gym"},
                                                  {"name": "My XMAS faves", "uri": "spotify:playlist:mine"}])
    got = _run(spotify.play_christmas())
    assert played == ["spotify:playlist:mine"] and got["from"] == "yours" and got["device"] == "PC"


def test_spotify_passes_over_what_it_wont_play_then_tries_albums():
    spotify, played = spotify_with([Reply(404), Reply(404), Reply(404), Reply(204)], [])
    got = _run(spotify.play_christmas())
    assert played[:3] == ["spotify:playlist:0", "spotify:playlist:1", "spotify:playlist:2"]
    assert got["from"] == "album" and got["uri"] == "spotify:album:0"


def test_spotify_stops_at_a_problem_that_is_the_same_for_all():
    spotify, played = spotify_with([Reply(403, {"error": {"reason": "PREMIUM_REQUIRED"}})], [])
    with pytest.raises(SpotifyError, match="Premium"):
        _run(spotify.play_christmas())
    assert len(played) == 1


# -- the tool, the route and the wiring -----------------------------------------------------------------------------
def test_the_tool_through_the_registry(monkeypatch):
    from backend.ai.tools import build_registry
    from backend.systemmon import apps

    opened = []
    monkeypatch.setattr(apps, "shared_launcher", lambda: SimpleNamespace(
        open_site=lambda url: opened.append(url) or {"ok": True, "message": "Opened www.iheart.com in your browser."}))
    store = Store({"christmas": dict(christmas.DEFAULT)})
    registry = build_registry({"settings_store": store})
    asked = _run(registry.dispatch("christmas_mode", {"on": True}))
    assert asked.ok and asked.message.endswith("Want some Christmas music?") and opened == []
    on = _run(registry.dispatch("christmas_music", {"play": True, "music": "iheart"}))
    assert on.ok and opened == [christmas.IHEART] and store.data["christmas"]["playing"] == "iheart"
    off = _run(registry.dispatch("christmas_mode", {"on": False}))
    assert off.ok and store.data["christmas"]["on"] is False and "iHeart tab" in off.message
    mode = _run(registry.dispatch("set_mode", {"mode": "christmas mode"}))
    assert mode.ok and store.data["christmas"]["on"] is True


def test_the_wiring():
    from backend.db.settings_store import DEFAULTS
    from backend.ai.orchestrator import _NOT_AN_APP
    from backend.services import last_action

    assert DEFAULTS["christmas"]["on"] is False
    assert "christmas mode" in _NOT_AN_APP and "christmas_mode" in (ROOT / "backend/services/last_action.py").read_text(encoding="utf-8")
    routes = (ROOT / "backend/api/self_routes.py").read_text(encoding="utf-8")
    assert '@router.post("/christmas-mode"' in routes and '_tool("christmas_mode"' in routes
    assert 'music: str = "ask"' in routes, "the top bar's button asks about music too"
    understand = (ROOT / "backend/ai/understand.py").read_text(encoding="utf-8")
    assert '"christmas_mode":' in understand


def test_the_screen():
    snow = (ROOT / "frontend/src/components/Christmas.tsx").read_text(encoding="utf-8")
    assert "Math.min(1.5, window.devicePixelRatio" in snow and "Math.max(24, Math.min(110," in snow
    assert "onFrame(paint)" in snow and "on && !cameraOn" in snow and "if (still) paint(0)" in snow
    core = (ROOT / "frontend/src/components/HudCore.tsx").read_text(encoding="utf-8")
    assert "core__hat" in core and "<HatShape />" in core
    bar = (ROOT / "frontend/src/components/TopBar.tsx").read_text(encoding="utf-8")
    assert "(christmas || inSeason())" in bar and "'/christmas-mode'" in bar
    rail = (ROOT / "frontend/src/components/StatusRail.tsx").read_text(encoding="utf-8")
    assert "classicLook && <ClassicHat />" in rail


def test_the_lights():
    """A string of bulbs along the top: about one every 40 pixels (10 to 48), twinkling on the shared clock, steady
    with reduced motion, gone while the camera is up."""
    lights = (ROOT / "frontend/src/components/Christmas.tsx").read_text(encoding="utf-8")
    assert "Math.max(10, Math.min(48, Math.round(width / 40)))" in lights
    assert "export function ChristmasLights()" in lights and "if (!on || cameraOn) return null;" in lights
    app = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "<ChristmasLights />" in app
    css = (ROOT / "frontend/src/styles/global.css").read_text(encoding="utf-8")
    assert "infinite alternate" in css[css.index(".xmas-lights__glow"):]
    assert ".reduce-motion .xmas-lights__glow, .reduce-motion .xmas-lights__bulb { animation: none; }" in css
    assert "@media (prefers-reduced-motion: reduce) { .xmas-lights__glow, .xmas-lights__bulb { animation: none; } }" in css
