"""Study mode (2.5): "study mode for 45 minutes" -- a timer, a quiet screen, nothing that interrupts."""
from __future__ import annotations

import asyncio

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools.screen_mode_tools import screen_mode_said
from backend.core import attention
from backend.core.events import Events, bus
from backend.integrations.spotify import NoSuchPlaylist, SpotifyError
from backend.services import study as study_module
from backend.services import timers
from backend.services.study import Study


class Music:
    def __init__(self, on=True, trouble=None):
        self.on, self.trouble, self.played = on, trouble, []

    async def connected(self):
        return self.on

    async def find_playlist(self, name):
        return {"name": "Lo-fi Beats", "uri": "u"} if "lo-fi" in name.lower() else None

    async def play_playlist(self, name="", prefer="phone"):
        if self.trouble:
            raise self.trouble
        self.played.append((name, prefer))
        return {"playlist": "Lo-fi Beats", "device": "PC"}


@pytest.fixture
async def world(db, settings_store, scheduler, notifications, monkeypatch):
    # The owner's own screen isn't part of it: a film full screen on the PC made "you're busy" true.
    from backend.core import attention

    monkeypatch.setattr(attention, "fullscreen_app", lambda: "")
    monkeypatch.setattr("backend.intelligence.awareness.idle_seconds", lambda: 0.0)
    services = {"db": db, "settings_store": settings_store, "scheduler": scheduler, "notifications": notifications, "spotify": Music()}
    services["study"] = Study(services)

    async def state():
        return await attention.attention(services)

    notifications.attention = state
    services["registry"] = build_registry(services)
    yield services
    await services["study"].close()


@pytest.mark.parametrize("words, wanted", [
    ("study mode", {"on": True}), ("Jarvis, start studying", {"on": True}), ("let's study", {"on": True}),
    ("study mode for 45 minutes", {"on": True, "minutes": 45}), ("study mode for an hour and a half", {"on": True, "minutes": 90}),
    ("start a 25 minute study session", {"on": True, "minutes": 25}), ("study biology for an hour", {"on": True, "minutes": 60, "about": "biology"}),
    ("I need to study my spanish for half an hour", {"on": True, "minutes": 30, "about": "spanish"}),
    ("study mode for 2 hours with my lo-fi playlist", {"on": True, "minutes": 120, "playlist": "lo-fi"}),
    ("done studying", {"on": False}), ("I'm done studying", {"on": False}), ("stop studying", {"on": False}), ("end study mode", {"on": False}),
])
def test_the_words(words, wanted):
    assert screen_mode_said(words) == ("study_mode", wanted)


@pytest.mark.parametrize("words, playlist", [
    ("my study playlist is Lo-fi Beats", "Lo-fi Beats"), ("use my chill mix playlist when I study", "chill mix"),
    ("play lo-fi beats when I'm studying", "lo-fi beats"), ("no music when I study", ""),
])
def test_choosing_the_music(words, playlist):
    assert screen_mode_said(words) == ("study_playlist", {"playlist": playlist})


@pytest.mark.parametrize("words", [
    "study the effects of caffeine", "do a study on sleep", "what did the study say", "help me study for my test", "study hall is at 3",
    "play some study music", "remind me to study for 2 hours tomorrow", "how long should I study",
])
def test_other_things_are_left_alone(words):
    assert screen_mode_said(words) is None


async def test_a_timer_with_its_name_and_it_ends_itself(world, db, monkeypatch):
    monkeypatch.setattr(study_module, "LOOK_EVERY_S", 0.05)
    study = world["study"]
    said = await world["registry"].dispatch("study_mode", {"on": True, "minutes": 45, "about": "biology"})
    assert said.ok and said.message.startswith("Study mode: 45 minutes of biology.") and "done studying" in said.message
    running = await timers.running(db)
    assert len(running) == 1 and running[0]["label"].startswith("Biology") and study.on
    # Its time is up: nobody has to say so.
    await db.execute("UPDATE timers SET ends_at = '2026-01-01T00:00:00+00:00'")
    for _ in range(60):
        if not study.on:
            break
        await asyncio.sleep(0.05)
    assert not study.on
    assert len(await timers.finished(db, 10 ** 9)) == 1, "it finished, it wasn't cancelled"


async def test_notifications_wait_but_not_what_was_set_for_a_time(world, notifications):
    came = []

    async def heard(event):
        came.append(event.data["title"])

    off = bus.subscribe(Events.NOTIFICATION, heard)
    await world["study"].start(45)
    for title, source, priority in (("New mail", "email", "normal"), ("Score", "sports", "high"), ("Take the pizza out", "reminder", "high"),
                                    ("Timer finished: Tea", "timer", "high"), ("Sign-in blocked", "security", "critical")):
        await notifications.create(title=title, body="", source=source, priority=priority)
    await asyncio.sleep(0.05)
    assert came == ["Take the pizza out", "Timer finished: Tea", "Sign-in blocked"]
    done = await world["registry"].dispatch("study_mode", {"on": False})
    await asyncio.sleep(0.05)
    off()
    assert "2 notifications came in" in done.message and came[3:] == ["New mail", "Score"]


async def test_done_early_stops_the_timer_and_a_second_time_says_so(world, db):
    study = world["study"]
    await study.start(30)
    said = await world["registry"].dispatch("study_mode", {"on": False})
    assert said.message.startswith("Done: that was 1 minute of studying") and await timers.running(db) == [] and not study.on
    assert (await world["registry"].dispatch("study_mode", {"on": False})).message == "Study mode isn't on."


async def test_the_last_length_is_used_again_and_a_new_one_replaces_it(world, db):
    study = world["study"]
    assert (await study.start())["minutes"] == study_module.USUAL_MINUTES
    assert (await study.start(20))["again"] is True
    assert [t["duration"] for t in await timers.running(db)] == [20 * 60], "the first timer went with it"
    await study.stop()
    assert (await study.start())["minutes"] == 20
    assert (await study.start(100000))["minutes"] == study_module.MOST_MINUTES


async def test_cancelling_the_timer_ends_it_and_pausing_does_not(world, db, scheduler):
    study = world["study"]
    began = await study.start(30)
    timer = (await timers.running(db))[0]["id"]
    await timers.pause(db, scheduler, timer)
    assert await study.look() == study_module.LOOK_EVERY_S and study.on
    await timers.stop(db, scheduler, timer)
    assert await study.look() is None and not study.on and began["label"] == "Study"


async def test_it_goes_on_after_a_restart(world, db):
    await world["study"].start(30)
    await world["study"].close()
    again = Study(world)
    again.watch()
    assert again.on and again._watching is not None
    await again.close()


async def test_the_music_that_was_chosen(world):
    registry, music = world["registry"], world["spotify"]
    said = await registry.dispatch("study_mode", {"on": True, "minutes": 10})
    assert "Playing" not in said.message and not music.played, "no music unless it was asked for"
    assert "Lo-fi Beats" in (await registry.dispatch("study_playlist", {"playlist": "lo-fi"})).message
    said = await registry.dispatch("study_mode", {"on": True, "minutes": 10})
    assert "Playing **Lo-fi Beats**" in said.message and music.played == [("Lo-fi Beats", "active")]
    assert not (await registry.dispatch("study_playlist", {"playlist": "opera"})).ok
    await registry.dispatch("study_playlist", {"playlist": ""})
    assert "Playing" not in (await registry.dispatch("study_mode", {"on": True, "minutes": 10})).message


@pytest.mark.parametrize("music, said", [
    (Music(on=False), "Spotify isn't connected"),
    (Music(trouble=SpotifyError("Spotify doesn't see a device to play on.")), "The music didn't start: Spotify doesn't see a device"),
    (Music(trouble=NoSuchPlaylist("I couldn't find a playlist called “x”.")), "couldn't find a playlist"),
])
async def test_study_mode_starts_even_when_the_music_does_not(world, music, said):
    world["spotify"] = music
    result = await build_registry(world).dispatch("study_mode", {"on": True, "minutes": 10, "playlist": "x"})
    assert result.ok and world["study"].on and said in result.message
