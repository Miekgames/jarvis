"""2.1 items 26 and 30: Spotify under its 2026 rules, and more Spotify (by name, what's playing, volume, shuffle).

Everything here talks to a stand-in for Spotify (httpx.MockTransport): nothing reaches the real service or plays.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

import httpx
import pytest

from backend.integrations import spotify as sp


class _Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value):
        self.values[key] = value


def _spotify(handler):
    spotify = sp.Spotify(_Store(), 8000, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    spotify._access = ("A", 10 ** 12)                      # signed in already (a stand-in token)
    return spotify


def _run(coro):
    """Run one coroutine on a loop of its own (asyncio.run would leave no current loop for later tests)."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# -- item 26: the song count, under the new rules ------------------------------------------------------------
def test_the_song_count_is_read_from_items_now():
    assert sp.song_count({"items": {"href": "x", "total": 42}}) == 42          # 2026: `tracks` became `items`
    assert sp.song_count({"tracks": {"total": 7}}) == 7                          # an app still on the old rules
    assert sp.song_count({"name": "Someone else's"}) is None                     # not the owner's: no count given


def test_playlists_come_back_with_their_song_counts():
    def server(request):
        assert request.url.path == "/v1/me/playlists"
        return httpx.Response(200, json={"items": [
            {"name": "Gym Hype", "uri": "spotify:playlist:2", "items": {"href": "h", "total": 42}},
            {"name": "Followed", "uri": "spotify:playlist:3"}], "next": None})

    lists = _run(_spotify(server).playlists())
    assert [(p["name"], p["songs"]) for p in lists] == [("Gym Hype", 42), ("Followed", None)]


def test_playing_a_playlist_says_how_many_songs_it_has():
    from backend.ai.tools import registry as reg
    from backend.ai.tools import workout_tools

    def server(request):
        if request.url.path == "/v1/me/playlists":
            return httpx.Response(200, json={"items": [{"name": "Gym Hype", "uri": "u", "items": {"total": 42}}],
                                             "next": None})
        if request.url.path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": [{"id": "ph", "name": "iPhone", "type": "Smartphone"}]})
        return httpx.Response(204)

    registry = reg.ToolRegistry(reg.ToolContext(spotify=_spotify(server), workouts=None))
    workout_tools.register(registry)
    result = _run(registry.get("spotify_play").handler(registry.context, playlist="gym hype"))
    assert result.ok and "(42 songs)" in result.message


def test_not_on_the_apps_user_list_is_said_plainly():
    def server(request):
        return httpx.Response(403, text="Check settings on developer.spotify.com/dashboard, the user may not be "
                                        "registered.")

    with pytest.raises(sp.SpotifyError) as caught:
        _run(_spotify(server).playlists())
    said = str(caught.value)
    assert "user list" in said and "User Management" in said and "5 people" in said

    def server2(request):
        return httpx.Response(403, text="User not registered in the Developer Dashboard")

    with pytest.raises(sp.SpotifyError, match="user list"):
        _run(_spotify(server2).play_playlist("gym"))


def test_premium_is_still_its_own_message():
    def server(request):
        if request.url.path == "/v1/me/playlists":
            return httpx.Response(200, json={"items": [{"name": "Gym", "uri": "u"}], "next": None})
        if request.url.path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": [{"id": "ph", "type": "Smartphone"}]})
        return httpx.Response(403, json={"error": {"status": 403, "reason": "PREMIUM_REQUIRED"}})

    with pytest.raises(sp.SpotifyError, match="Premium"):
        _run(_spotify(server).play_playlist("gym"))


def test_a_used_up_allowance_is_said_and_not_retried():
    calls = []

    def server(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "1800"},
                              json={"error": {"status": 429, "message": "quota", "reason": "QUOTA_EXCEEDED"}})

    with pytest.raises(sp.SpotifyError) as caught:
        _run(_spotify(server).playlists())
    assert "used up its Spotify allowance" in str(caught.value) and "30 minutes" in str(caught.value)
    assert len(calls) == 1, "a used-up allowance isn't asked again"


def test_a_short_slow_down_is_waited_out(monkeypatch):
    calls, slept = [], []

    async def no_wait(seconds):
        slept.append(seconds)

    monkeypatch.setattr(sp.asyncio, "sleep", no_wait)

    def server(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json={"items": [{"name": "Gym", "uri": "u"}], "next": None})

    assert _run(_spotify(server).playlists())[0]["name"] == "Gym"
    assert slept == [2.0, 2.0]


def test_a_long_slow_down_says_how_long():
    def server(request):
        return httpx.Response(429, headers={"Retry-After": "120"})

    with pytest.raises(sp.SpotifyError, match="slow down.*2 minutes"):
        _run(_spotify(server).playlists())


def test_signing_in_while_the_allowance_is_used_up_says_so():
    def server(request):
        return httpx.Response(429, headers={"Retry-After": "60"}, json={"error": {"reason": "QUOTA_EXCEEDED"}})

    spotify = _spotify(server)
    spotify._access = ("", 0.0)
    _run(spotify._save(refresh="plain:R", client_id="0123456789abcdef0123456789abcdef"))
    with pytest.raises(sp.SpotifyError, match="allowance"):
        _run(spotify.playlists())


def test_no_new_sign_in_is_needed():
    """The player commands use what JARVIS was already allowed: nobody has to sign in to Spotify again for them.
    Only saving songs (2.1.1) needs one more permission, and it says so when it's missing."""
    assert sp.SCOPES.split()[:4] == ["user-read-playback-state", "user-modify-playback-state",
                                     "playlist-read-private", "playlist-read-collaborative"]
    assert sp.SCOPES.split()[4:] == [sp.LIBRARY_SCOPE] == ["user-library-modify"]


# -- item 30: a song, artist or album by name, what's playing, volume, shuffle -------------------------------
def _connected(handler):
    spotify = _spotify(handler)
    spotify.store.values["spotify"] = {"refresh": "R", "client_id": "C"}    # stand-ins, never sent anywhere
    return spotify


def _music_registry(spotify):
    from backend.ai.tools import music_tools
    from backend.ai.tools import registry as reg
    from backend.ai.tools import workout_tools

    registry = reg.ToolRegistry(reg.ToolContext(spotify=spotify, workouts=None))
    workout_tools.register(registry)
    music_tools.register(registry)
    return registry


@pytest.mark.parametrize("said,expected", [
    ("play Yellow by Coldplay", ("spotify_play_music", {"name": "Yellow", "kind": "track", "artist": "Coldplay"})),
    ("play the song Yellow", ("spotify_play_music", {"name": "Yellow", "kind": "track", "artist": ""})),
    ("Jarvis, play some Daft Punk", ("spotify_play_music", {"name": "Daft Punk", "kind": "artist", "artist": ""})),
    ("play the album Discovery by Daft Punk",
     ("spotify_play_music", {"name": "Discovery", "kind": "album", "artist": "Daft Punk"})),
    ("whats playing", ("spotify_now_playing", {})),
    ("what song is this?", ("spotify_now_playing", {})),
    ("turn the music up", ("spotify_volume", {"change": 10})),
    ("set the Spotify volume to 40%", ("spotify_volume", {"level": 40})),
    ("shuffle on", ("spotify_shuffle", {"on": True})),
    ("stop shuffling", ("spotify_shuffle", {"on": False})),
])
def test_music_said_plainly_when_spotify_is_connected(said, expected):
    from backend.ai.tools.workout_tools import workout_said

    assert workout_said(said, spotify=True) == expected
    assert workout_said(said, spotify=False) != expected          # not Spotify's unless it's connected


@pytest.mark.parametrize("said", ["play a game with me", "play the video by MrBeast on YouTube",
                                  "turn up the volume", "what's on my calendar", "set a timer for 5 minutes"])
def test_other_requests_are_not_spotifys(said):
    from backend.ai.tools.music_tools import music_said

    assert music_said(said) is None


def test_a_song_by_an_artist_is_searched_and_played_on_the_device_in_use():
    seen = {}

    def server(request):
        path = request.url.path
        if path == "/v1/search":
            seen["q"], seen["type"], seen["limit"] = (request.url.params["q"], request.url.params["type"],
                                                      request.url.params["limit"])
            return httpx.Response(200, json={"tracks": {"items": [
                {"name": "Yellow - Live", "uri": "spotify:track:live", "artists": [{"name": "Coldplay"}]},
                {"name": "Yellow", "uri": "spotify:track:yellow", "artists": [{"name": "Coldplay"}]}]}})
        if path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": [
                {"id": "ph", "name": "iPhone", "type": "Smartphone"},
                {"id": "pc", "name": "PC", "type": "Computer", "is_active": True}]})
        if path == "/v1/me/player/play":
            seen["device"], seen["body"] = request.url.params["device_id"], json.loads(request.content)
            return httpx.Response(204)
        return httpx.Response(404)

    registry = _music_registry(_connected(server))
    result = _run(registry.get("spotify_play_music").handler(registry.context, name="Yellow", kind="track",
                                                              artist="Coldplay"))
    assert result.ok and "**Yellow** by Coldplay" in result.message
    assert seen["q"] == "track:Yellow artist:Coldplay" and seen["type"] == "track" and int(seen["limit"]) <= 10
    assert seen["device"] == "pc" and seen["body"] == {"uris": ["spotify:track:yellow"]}


def test_an_artist_or_album_plays_as_a_whole():
    bodies = []

    def server(request):
        path = request.url.path
        if path == "/v1/search":
            kind = request.url.params["type"]
            if kind == "artist":
                return httpx.Response(200, json={"artists": {"items": [{"name": "Daft Punk", "uri": "spotify:artist:dp"}]}})
            return httpx.Response(200, json={"albums": {"items": [
                {"name": "Discovery", "uri": "spotify:album:disc", "artists": [{"name": "Daft Punk"}]}]}})
        if path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": [{"id": "ph", "name": "iPhone", "type": "Smartphone"}]})
        if path == "/v1/me/player/play":
            bodies.append(json.loads(request.content))
            return httpx.Response(204)
        return httpx.Response(404)

    registry = _music_registry(_connected(server))
    tool = registry.get("spotify_play_music")
    assert _run(tool.handler(registry.context, name="Daft Punk", kind="artist")).ok
    album = _run(tool.handler(registry.context, name="Discovery", kind="album"))
    assert album.ok and "the album **Discovery** by Daft Punk" in album.message
    assert bodies == [{"context_uri": "spotify:artist:dp"}, {"context_uri": "spotify:album:disc"}]


def test_a_name_that_isnt_a_playlist_is_played_as_music():
    def server(request):
        path = request.url.path
        if path == "/v1/me/playlists":
            return httpx.Response(200, json={"items": [{"name": "Gym Hype", "uri": "u", "items": {"total": 3}}],
                                             "next": None})
        if path == "/v1/search":
            return httpx.Response(200, json={"tracks": {"items": [
                {"name": "Bohemian Rhapsody", "uri": "spotify:track:bo", "artists": [{"name": "Queen"}]}]},
                "artists": {"items": []}, "albums": {"items": []}})
        if path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": [{"id": "ph", "name": "iPhone", "type": "Smartphone"}]})
        return httpx.Response(204)

    registry = _music_registry(_connected(server))
    result = _run(registry.get("spotify_play").handler(registry.context, playlist="bohemian rhapsody"))
    assert result.ok and "**Bohemian Rhapsody** by Queen" in result.message


def test_whats_playing_and_nothing_playing():
    state = {"code": 200}

    def server(request):
        if request.url.path == "/v1/me/player":
            if state["code"] == 204:
                return httpx.Response(204)
            return httpx.Response(200, json={
                "is_playing": True, "progress_ms": 61_000, "shuffle_state": False,
                "device": {"id": "ph", "name": "iPhone", "volume_percent": 70, "supports_volume": False},
                "item": {"type": "track", "name": "Yellow", "duration_ms": 266_000,
                         "artists": [{"name": "Coldplay"}], "album": {"name": "Parachutes"}}})
        return httpx.Response(404)

    registry = _music_registry(_connected(server))
    tool = registry.get("spotify_now_playing")
    result = _run(tool.handler(registry.context))
    assert result.ok and result.message == "🎵 Playing **Yellow** by Coldplay, from *Parachutes* on iPhone (1:01 of 4:26)."
    state["code"] = 204
    assert _run(tool.handler(registry.context)).message == "Nothing is playing on Spotify right now."


def test_volume_up_down_and_to_a_level_on_the_playing_device():
    sent = []

    def server(request):
        if request.url.path == "/v1/me/player":
            return httpx.Response(200, json={"device": {"id": "pc", "name": "PC", "volume_percent": 95}})
        if request.url.path == "/v1/me/player/volume":
            sent.append((int(request.url.params["volume_percent"]), request.url.params["device_id"]))
            return httpx.Response(204)
        return httpx.Response(404)

    registry = _music_registry(_connected(server))
    tool = registry.get("spotify_volume")
    assert "100%" in _run(tool.handler(registry.context, change=10)).message      # never above 100
    assert _run(tool.handler(registry.context, level=40)).ok
    assert sent == [(100, "pc"), (40, "pc")]


def test_a_phone_that_spotify_cant_set_the_volume_on_is_said_plainly():
    def server(request):
        if request.url.path == "/v1/me/player":
            return httpx.Response(200, json={"device": {"id": "ph", "name": "iPhone", "volume_percent": None,
                                                        "supports_volume": False}})
        raise AssertionError("no volume change should be sent")

    registry = _music_registry(_connected(server))
    result = _run(registry.get("spotify_volume").handler(registry.context, change=10))
    assert not result.ok and "can't change the volume on iPhone" in result.message


def test_shuffle_on_and_off():
    sent = []

    def server(request):
        if request.url.path == "/v1/me/player":
            return httpx.Response(200, json={"device": {"id": "pc", "name": "PC"}})
        if request.url.path == "/v1/me/player/shuffle":
            sent.append(request.url.params["state"])
            return httpx.Response(204)
        return httpx.Response(404)

    registry = _music_registry(_connected(server))
    tool = registry.get("spotify_shuffle")
    assert _run(tool.handler(registry.context, on=True)).message == "🔀 Shuffle is on."
    assert "in order" in _run(tool.handler(registry.context, on=False)).message
    assert sent == ["true", "false"]


def test_not_connected_says_how_and_no_new_permissions_are_asked_for():
    def server(request):
        raise AssertionError("nothing should reach Spotify")

    registry = _music_registry(_spotify(server))
    result = _run(registry.get("spotify_now_playing").handler(registry.context))
    assert not result.ok and "connect Spotify" in result.message
    assert sp.SCOPES == ("user-read-playback-state user-modify-playback-state playlist-read-private "
                         "playlist-read-collaborative user-library-modify")      # 2.1.1: saving songs


# -- 2.1, second list: "play X next", the limit's "try again at", Spotify on screen -------------------------
@pytest.mark.parametrize("said,expected", [
    ("play Yellow next", ("spotify_queue", {"name": "Yellow", "artist": ""})),
    ("Jarvis, play Mr. Brightside by The Killers next",
     ("spotify_queue", {"name": "Mr. Brightside", "artist": "The Killers"})),
    ("queue up Yellow by Coldplay", ("spotify_queue", {"name": "Yellow", "artist": "Coldplay"})),
    ("add Yellow to the queue", ("spotify_queue", {"name": "Yellow", "artist": ""})),
])
def test_play_next_is_a_queue(said, expected):
    from backend.ai.tools.workout_tools import workout_said

    assert workout_said(said, spotify=True) == expected
    assert workout_said(said, spotify=False) != expected


@pytest.mark.parametrize("said", ["play tag next", "queue it", "what's up next on my calendar", "play the next song"])
def test_not_a_song_for_the_queue(said):
    from backend.ai.tools.music_tools import music_said

    assert (music_said(said) or ("",))[0] != "spotify_queue"


def test_play_next_adds_the_song_after_the_one_thats_on():
    asked = []

    def server(request):
        asked.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/v1/search":
            return httpx.Response(200, json={"tracks": {"items": [
                {"name": "Yellow", "uri": "spotify:track:y", "artists": [{"name": "Coldplay"}]}]}})
        if request.url.path == "/v1/me/player/queue":
            return httpx.Response(204)
        return httpx.Response(404)

    registry = _music_registry(_connected(server))
    result = _run(registry.get("spotify_queue").handler(registry.context, name="Yellow", artist="Coldplay"))
    assert result.ok and result.message == "⏭️ **Yellow** by Coldplay plays next."
    assert asked[-1] == ("POST", "/v1/me/player/queue", {"uri": "spotify:track:y"})


def test_play_next_with_nothing_playing_says_so():
    def server(request):
        if request.url.path == "/v1/search":
            return httpx.Response(200, json={"tracks": {"items": [{"name": "Yellow", "uri": "spotify:track:y"}]}})
        return httpx.Response(404, json={"error": {"status": 404, "reason": "NO_ACTIVE_DEVICE"}})

    registry = _music_registry(_connected(server))
    result = _run(registry.get("spotify_queue").handler(registry.context, name="Yellow"))
    assert not result.ok and "Play something first" in result.message


# -- 2.1.1: "like this song", and the wait outlives a restart ----------------------------------------------------
def _playing_server(seen, library_status=200, library_text=""):
    def server(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/v1/me/player":
            return httpx.Response(200, json={"is_playing": True, "device": {"name": "Phone"}, "item": {
                "name": "Yellow", "type": "track", "uri": "spotify:track:1", "artists": [{"name": "Coldplay"}],
                "album": {"name": "Parachutes"}, "duration_ms": 1000}})
        if request.url.path == "/v1/me/library":
            return httpx.Response(library_status, text=library_text)
        raise AssertionError(request.url.path)
    return server


@pytest.mark.parametrize("on, method, said", [(True, "PUT", "Saved **Yellow** by Coldplay to your Liked Songs"),
                                              (False, "DELETE", "Took **Yellow** by Coldplay out of your Liked Songs")])
def test_like_this_song_saves_whats_playing(on, method, said):
    seen = []
    spotify = _connected(_playing_server(seen))
    spotify.store.values["spotify"]["scope"] = sp.SCOPES
    registry = _music_registry(spotify)
    result = _run(registry.get("spotify_like").handler(registry.context, on=on))
    assert result.ok and said in result.message
    assert (method, "/v1/me/library", {"uris": "spotify:track:1"}) in seen


def test_a_connection_from_before_asks_to_connect_again():
    seen = []
    old = _connected(_playing_server(seen))
    old.store.values["spotify"]["scope"] = "user-read-playback-state user-modify-playback-state"
    with pytest.raises(sp.SpotifyError, match="connect Spotify"):
        _run(old.like_playing(True))
    assert seen == [], "not asked when the permission is plainly missing"
    unknown = _connected(_playing_server(seen, 403, '{"error": {"status": 403, "message": "Insufficient client scope"}}'))
    with pytest.raises(sp.SpotifyError, match="connect Spotify"):
        _run(unknown.like_playing(True))


@pytest.mark.parametrize("said, on", [("like this song", True), ("save this song", True), ("Jarvis, like this track", True),
                                      ("add this to my liked songs", True), ("heart this song", True),
                                      ("remove this song from my likes", False), ("unlike this", False),
                                      ("take this song out of my liked songs", False)])
def test_liking_said_plainly(said, on):
    from backend.ai.tools.music_tools import music_said

    assert music_said(said) == ("spotify_like", {"on": on})


@pytest.mark.parametrize("said", ["i like this song", "do you like this song", "save this file", "like what"])
def test_not_liking_a_song(said):
    from backend.ai.tools.music_tools import music_said

    assert (music_said(said) or ("",))[0] != "spotify_like"


def test_liking_is_in_the_help():
    from backend.services import help as help_text

    lines = [line for section in help_text.SECTIONS for line in section.lines if line.tool == "spotify_like"]
    assert {line.say for line in lines} == {"like this song", "remove this song from my likes"}


def test_spotifys_wait_outlives_a_restart():
    def server(request):
        return httpx.Response(429, headers={"Retry-After": "1200"},
                              json={"error": {"status": 429, "message": "quota", "reason": "QUOTA_EXCEEDED"}})

    first = _spotify(server)
    with pytest.raises(sp.SpotifyError):
        _run(first.now_playing())
    kept = first.store.values["spotify"]["held"]
    assert kept["used_up"] and kept["until"] > time.time() + 1000

    def never(request):
        raise AssertionError("Spotify isn't asked again before the time it gave")

    again = sp.Spotify(first.store, 8000, http=httpx.AsyncClient(transport=httpx.MockTransport(never)))
    again._access = ("A", 10 ** 12)
    _run(again.restore_hold())
    assert again.limited()["used_up"]
    with pytest.raises(sp.SpotifyError, match="isn't asking it again until"):
        _run(again.now_playing())

    first.store.values["spotify"]["held"]["until"] = time.time() - 5             # the time has passed
    later = sp.Spotify(first.store, 8000)
    _run(later.restore_hold())
    assert later.limited() is None


def test_out_of_requests_is_remembered_and_spotify_isnt_asked_again_until_then():
    calls = []

    def server(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "1200"},
                              json={"error": {"status": 429, "message": "quota", "reason": "QUOTA_EXCEEDED"}})

    spotify = _spotify(server)
    with pytest.raises(sp.SpotifyError):
        _run(spotify.now_playing())
    held = spotify.limited()
    assert held["used_up"] and held["wait"] == "20 minutes"
    with pytest.raises(sp.SpotifyError) as caught:                         # not asked again before then
        _run(spotify.now_playing())
    assert len(calls) == 1 and "isn't asking it again until" in str(caught.value)
    assert re.search(r"until \d{1,2}(?::\d{2})? [AP]M \(about", str(caught.value)), "12-hour time (2.1.1); on the hour it's '9 PM'"
    spotify._held["until"] = 0                                             # the time has passed: asked again
    assert spotify.limited() is None
    with pytest.raises(sp.SpotifyError):
        _run(spotify.now_playing())
    assert len(calls) == 2


def test_the_spotify_card_says_when_it_can_try_again(monkeypatch):
    from backend.api import assist_routes
    from backend.container import container

    calls = []

    def server(request):
        calls.append(request.url.path)
        if request.url.path == "/v1/me/player":
            return httpx.Response(429, headers={"Retry-After": "600"}, json={"error": {"reason": "QUOTA_EXCEEDED"}})
        return httpx.Response(404)

    spotify = _connected(server)
    monkeypatch.setitem(container.services, "spotify", spotify)
    first = _run(assist_routes.spotify_state(user={}))
    assert first["connected"] and first["limited"]["used_up"] and first["limited"]["wait"] == "10 minutes"
    assert first["limited"]["until_ms"] > 0
    again = _run(assist_routes.spotify_state(user={}))
    assert again["limited"] and len(calls) == 1                            # the card doesn't ask Spotify again


def test_the_spotify_card_shows_whats_playing_and_its_buttons_use_the_tools(monkeypatch):
    from backend.api import assist_routes
    from backend.container import container

    def server(request):
        return httpx.Response(200, json={
            "is_playing": False, "progress_ms": 5_000, "shuffle_state": True,
            "device": {"id": "pc", "name": "This PC", "volume_percent": 40},
            "item": {"type": "track", "name": "Yellow", "duration_ms": 266_000, "artists": [{"name": "Coldplay"}]}})

    monkeypatch.setitem(container.services, "spotify", _connected(server))
    state = _run(assist_routes.spotify_state(user={}))
    assert state["playing"]["name"] == "Yellow" and state["playing"]["volume"] == 40 and state["limited"] is None
    dispatched = []

    class _Registry:
        async def dispatch(self, name, arguments, **_):
            dispatched.append((name, arguments))
            return type("R", (), {"ok": True, "message": "Done."})()

    monkeypatch.setitem(container.services, "orchestrator", type("O", (), {"registry": _Registry()})())
    _run(assist_routes.spotify_volume(assist_routes.SpotifyVolume(level=55), user={}))
    _run(assist_routes.spotify_shuffle(assist_routes.SpotifyShuffle(on=False), user={}))
    _run(assist_routes.spotify_control(assist_routes.SpotifyAction(action="next"), user={}))
    assert dispatched == [("spotify_volume", {"level": 55}), ("spotify_shuffle", {"on": False}),
                          ("spotify_control", {"action": "next"})]
    with pytest.raises(Exception):
        assist_routes.SpotifyAction(action="delete_everything")
