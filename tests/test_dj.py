"""The DJ (3.0, the owner's list 32). Spotify is pretend: nothing is played and nothing goes online."""
from __future__ import annotations

import random

import pytest

from backend.ai.tools.dj_tools import dj_said
from backend.integrations.spotify import SpotifyError
from backend.services import dj as dj_module
from backend.services.dj import DJ, build_set, mood_in


def _track(n, artist):
    return {"name": f"Song {n}", "by": artist, "uri": f"spotify:track:{artist.replace(' ', '').lower()}{n}", "kind": "track"}


class PretendSpotify:
    def __init__(self, linked=True, empty=False):
        self.linked, self.empty, self.searched, self.played, self.now = linked, empty, [], [], None

    async def connected(self):
        return self.linked

    async def search(self, query, kinds="track"):
        self.searched.append(query)
        if self.empty:
            return {"track": []}
        artist = f"Artist {len(self.searched)}"
        return {"track": [_track(n, artist) for n in range(4)]}

    async def play_uris(self, uris, prefer="active"):
        self.played.append(list(uris))
        return {"device": "Phone", "type": "Smartphone", "count": len(uris)}

    async def now_playing(self):
        return self.now


class PretendAnnouncer:
    def __init__(self):
        self.said = []

    async def speak(self, kind, text, now=None):
        self.said.append((kind, text))
        return "pc"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def made(settings_store):
    def make(**kw):
        spotify, announcer, clock = PretendSpotify(**kw), PretendAnnouncer(), Clock()
        services = {"settings_store": settings_store, "spotify": spotify, "announcer": announcer}
        return DJ(services, rng=random.Random(7), clock=clock), spotify, announcer, clock
    return make


def test_the_mood_in_what_was_said():
    assert mood_in("for studying") == "focus" and mood_in("chill") == "chill" and mood_in("for working out") == "workout"
    assert mood_in("for the gym") == "workout" and mood_in("upbeat") == "happy" and mood_in("for sleep") == "calm"
    assert mood_in("for gaming") == "gaming" and mood_in("") == ""


def test_said_instantly():
    assert dj_said("be my DJ") == ("dj", {"action": "start", "mood": ""})
    assert dj_said("play something chill") == ("dj", {"action": "start", "mood": "chill"})
    assert dj_said("music for studying") == ("dj", {"action": "start", "mood": "focus"})
    assert dj_said("play some lofi beats") == ("dj", {"action": "start", "mood": "focus"})
    assert dj_said("stop the DJ") == ("dj", {"action": "stop"})
    assert dj_said("more like this") is None and dj_said("more like this", active=True) == ("dj", {"action": "more"})
    assert dj_said("change it up", active=True) == ("dj", {"action": "change"})
    # A song or band of that name, and other places, are left to the music phrases.
    assert dj_said("play happy") is None and dj_said("play Happy by Pharrell") is None
    assert dj_said("play something on youtube") is None


def test_a_set_has_no_repeats_and_no_artist_twice_in_a_row():
    found = [[_track(1, "A"), _track(2, "A"), _track(3, "A"), {**_track(1, "A"), "name": "Song 1 - Remastered 2011",
                                                                "uri": "spotify:track:remaster"}],
             [_track(1, "B"), _track(1, "B")], [_track(1, "C"), _track(2, "C")]]
    songs = build_set(found, random.Random(1))
    keys = [(s["name"].split(" - ")[0], s["by"]) for s in songs]
    assert len(keys) == len(set(keys)) == 5, "two by A at most, no remaster of one already in, no repeat"
    assert all(songs[i]["by"] != songs[i + 1]["by"] for i in range(len(songs) - 1))


async def test_start_builds_a_set_and_plays_it(made):
    dj, spotify, _, _ = made()
    started = await dj.start("focus")
    assert started["label"] == "focus" and started["device"] == "Phone"
    assert spotify.searched[:2] == ["genre:lo-fi", "genre:ambient"]
    assert len(spotify.played[0]) == started["count"] and len(set(spotify.played[0])) == started["count"]
    assert dj.state()["on"] and dj.state()["mood"] == "focus"
    assert await dj.stop() and not dj.state()["on"]


async def test_it_says_plainly_when_it_cant(made):
    dj, _, _, _ = made(linked=False)
    with pytest.raises(SpotifyError, match="isn't connected"):
        await dj.start("chill")
    dj, _, _, _ = made(empty=True)
    with pytest.raises(SpotifyError, match="search didn't answer"):
        await dj.start("chill")


async def test_every_few_songs_it_says_whats_on_and_steps_back_when_you_play_something_else(made):
    dj, spotify, announcer, clock = made()
    await dj.start("chill")
    await dj.stop_watching()                       # the test drives it, one look at a time
    songs = dj.session["songs"]
    for n, song in enumerate(songs[1:4], 1):
        clock.t += 200
        spotify.now = {**song, "playing": True}
        assert await dj.tick()
    assert len(announcer.said) == 1 and announcer.said[0][0] == "dj"
    assert songs[3]["name"] in announcer.said[0][1] and songs[3]["by"] in announcer.said[0][1]
    clock.t += 60
    spotify.now = {**songs[4], "playing": True}
    await dj.tick()
    assert len(announcer.said) == 1, "not again so soon"
    spotify.now = {"name": "Something else", "by": "Elsewhere", "uri": "spotify:track:other", "playing": True}
    assert await dj.tick() and await dj.tick()
    assert not await dj.tick() and dj.session is None, "they put something else on"


async def test_nothing_playing_for_ten_minutes_ends_it(made):
    dj, spotify, _, clock = made()
    await dj.start("party")
    await dj.stop_watching()
    spotify.now = None
    assert await dj.tick()
    clock.t += dj_module.IDLE_END_S
    assert not await dj.tick() and dj.session is None


async def test_more_like_this_builds_around_the_song_thats_on(made):
    dj, spotify, _, _ = made()
    await dj.start("chill")
    spotify.now = {"name": "Yellow", "by": "Coldplay", "uri": "spotify:track:yellow", "kind": "track", "playing": True}
    started = await dj.more_like_this()
    assert spotify.searched[-7:][:2] == ['artist:"Coldplay"', "Coldplay"]
    assert started["around"]["name"] == "Yellow" and "spotify:track:yellow" not in spotify.played[-1]
    changed = await dj.change()
    assert changed["mood"] != "chill"
    await dj.stop()


async def test_the_tool_says_what_it_did(made):
    from backend.ai.tools import dj_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    dj, _, _, _ = made()
    registry = ToolRegistry(ToolContext(dj=dj))
    dj_tools.register(registry)
    result = await registry.get("dj").handler(registry.context, action="start", mood="workout")
    assert result.ok and result.message.startswith("DJ JARVIS here. A workout set,")
    assert "on Phone" in result.message and "stop the DJ" in result.message
    stopped = await registry.get("dj").handler(registry.context, action="stop")
    assert "music keeps playing" in stopped.message
