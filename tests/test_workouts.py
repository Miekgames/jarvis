"""Workout mode and the Workout checklist resetting itself on gym days."""
from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from backend.ai.tools import checklist_tools, workout_tools
from backend.ai.tools.workout_tools import workout_said
from backend.services.checklists import Checklists
from backend.services.workouts import Workouts, describe_set, digits, set_said, suggestion

WORKOUT = ["Pull-down", "Chest Press", "Leg Curl", "Bench Press"]


@pytest.fixture
async def gym(registry, db, scheduler):
    lists = Checklists(db)
    await lists.create("Workout", WORKOUT)
    workouts = Workouts(db, lists)
    checklist_tools.register(registry)
    workout_tools.register(registry)
    registry.context._services.update(checklists=lists, workouts=workouts, scheduler=scheduler)
    return SimpleNamespace(registry=registry, lists=lists, workouts=workouts, scheduler=scheduler, db=db)


async def _ticked(gym):
    found = await gym.lists.find("Workout")
    return [i["text"] for i in (await gym.lists.get(found["id"]))["items"] if i["done"]]


# -- resetting by itself on gym days -------------------------------------------------

async def test_the_workout_list_resets_itself_on_the_days_said(gym):
    from backend.automations.actions import ActionRunner

    made = await gym.registry.dispatch("auto_reset_checklist", {"checklist": "workout",
                                                                 "days": "monday, wednesday and friday"})
    assert made.ok and "every Mon, Wed and Fri at 05:00" in made.message
    schedules = [s for s in await gym.scheduler.list() if s["name"] == "Checklist reset: Workout"]
    assert len(schedules) == 1 and schedules[0]["cron"] == "0 5 * * 1,3,5"

    # When it goes off, the list really is unticked.
    await gym.registry.dispatch("check_off", {"item": "chest press", "checklist": "workout"})
    assert await _ticked(gym) == ["Chest Press"]
    action = schedules[0]["action"] if isinstance(schedules[0]["action"], dict) else json.loads(schedules[0]["action"])
    await ActionRunner({"registry": gym.registry}).run(action)
    assert await _ticked(gym) == []

    again = await gym.registry.dispatch("auto_reset_checklist", {"checklist": "workout", "days": "weekdays at 6am"})
    assert "every weekday at 06:00" in again.message
    assert [s["cron"] for s in await gym.scheduler.list() if s["name"] == "Checklist reset: Workout"] == \
        ["0 6 * * 1,2,3,4,5"], "new days replace the old ones"
    shown = await gym.registry.dispatch("auto_reset_checklist", {"checklist": "workout"})
    assert "every weekday at 06:00" in shown.message
    stopped = await gym.registry.dispatch("auto_reset_checklist", {"checklist": "workout", "stop": True})
    assert "won't reset" in stopped.message
    assert not [s for s in await gym.scheduler.list() if s["name"] == "Checklist reset: Workout"]


def test_reset_days_are_understood():
    from backend.ai.tools.checklist_tools import checklist_said, days_of

    assert days_of("mon wed fri") == [1, 3, 5] and days_of("weekends") == [0, 6] and days_of("next month") == []
    assert checklist_said("reset my workout list every monday, wednesday and friday")[0] == "auto_reset_checklist"
    assert checklist_said("stop auto resetting my workout list") == ("auto_reset_checklist",
                                                                     {"checklist": "workout", "stop": True})
    assert checklist_said("reset my workout list") == ("reset_checklist", {"checklist": "workout", "mode": "uncheck"})


# -- logging a workout --------------------------------------------------------------

def test_sets_said_out_loud():
    assert digits("ten at fifty five") == "10 at 55"
    said = set_said("chest press 3 sets of 10 at 50 pounds")
    assert (said["exercise"], said["sets"], said["reps"], said["weight"], said["unit"]) == ("chest press", 3, 10, 50.0, "lb")
    assert set_said("did 10 at 50")["exercise"] == ""
    assert set_said("did 10 at 50 on chest press")["exercise"] == "chest press"
    assert workout_said("table for 4 at 7") is None, "not a lift outside a workout"
    assert workout_said("what's next?") is None and workout_said("what's next?", active=True)[0] == "next_exercise"
    assert workout_said("skip this song", active=True) is None
    assert workout_said("skip this song", active=True, music=True) == ("spotify_control", {"action": "next"})
    assert workout_said("rest ninety seconds", active=True) == ("rest_timer", {"seconds": 90})


async def test_a_workout_from_start_to_finish_and_the_next_one(gym, db):
    from backend.services.life_goals import LifeGoals

    started = await gym.registry.dispatch("start_workout", {})
    assert started.ok and "First up: **Pull-down**" in started.message
    first = await gym.registry.dispatch("log_set", {"reps": 10, "weight": 100})
    assert first.ok and first.message.startswith("✅ Pull-down: 10 at 100 lb.")
    assert await _ticked(gym) == ["Pull-down"], "a logged exercise is ticked off the list"
    await gym.registry.dispatch("next_exercise", {})
    await gym.registry.dispatch("log_set", {"reps": 10, "weight": 50, "sets": 3})
    skipped = await gym.registry.dispatch("skip_exercise", {"exercise": "leg curl"})
    assert "Skipping Leg Curl" in skipped.message and "Bench Press" in skipped.message
    ended = await gym.registry.dispatch("end_workout", {})
    assert "2 exercise(s), 4 set(s)" in ended.message and "Chest Press: 3 set(s), best 10 at 50 lb" in ended.message
    assert "Leg Curl" not in await _ticked(gym), "skipping doesn't tick it"

    # Next time: last time's numbers, what to aim for, a new best, and the goal about it.
    goals = LifeGoals(db)
    gym.registry.context._services["life_goals"] = goals
    goal = await goals.create("Chest press 80 pounds by March")
    stale = await gym.registry.dispatch("start_workout", {})
    assert "2 on your Workout list are still ticked from before" in stale.message, "not reset today: said so"
    await gym.registry.dispatch("end_workout", {})
    await gym.registry.dispatch("reset_checklist", {"checklist": "workout", "mode": "uncheck"})   # the morning reset
    again = await gym.registry.dispatch("start_workout", {})
    assert "First up: **Pull-down** (last time 10 at 100 lb: try 105 lb today)" in again.message
    assert "still ticked" not in again.message
    best = await gym.registry.dispatch("log_set", {"exercise": "chest press", "reps": 8, "weight": 60})
    assert "🏆 New best on Chest Press, up from 10 at 50 lb!" in best.message
    assert (await goals.get(goal["id"]))["current_value"] == 60 and "Chest press 80 pounds" in best.message
    history = await gym.registry.dispatch("exercise_progress", {"exercise": "chest press"})
    assert "Up 10 lb over 2 workouts." in history.message
    counts = await gym.registry.dispatch("workout_history", {})
    assert "2 workout(s) in the last 7 days" in counts.message


def test_what_to_aim_for():
    assert suggestion({"weight": 50, "reps": 10, "unit": "lb"}) == "try 55 lb today"
    assert suggestion({"weight": 20, "reps": 12, "unit": "kg"}) == "try 22.5 kg today"
    assert suggestion({"weight": 50, "reps": 4, "unit": "lb"}) == "stay at 50 lb and aim for 6 reps"
    assert describe_set({"reps": 12, "weight": None}) == "12 reps"


async def test_rest_is_up_on_the_call_or_as_a_notification():
    spoken, notified = [], []

    class Calls:
        active = True

        async def speak(self, text):
            spoken.append(text)
            return True

    class Notes:
        async def create(self, title, body="", priority="normal", source="", action=None, say=""):
            notified.append(body)

    on_call = SimpleNamespace(get=lambda key: {"discord": SimpleNamespace(calls=Calls()), "notifications": Notes()}.get(key))
    await workout_tools._rest_then_say(on_call, 0, "Chest Press")
    assert spoken == ["Rest's up. Next set of Chest Press."] and notified == []
    off_call = SimpleNamespace(get=lambda key: {"notifications": Notes()}.get(key))
    await workout_tools._rest_then_say(off_call, 0, "")
    assert notified == ["Rest's up. Next set."]


# -- Spotify -----------------------------------------------------------------------

class _Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value):
        self.values[key] = value


def _spotify(handler):
    from backend.integrations.spotify import Spotify

    return Spotify(_Store(), 8000, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_spotify_signs_in_without_a_secret_and_plays_on_the_phone():
    from backend.core.secrets import unseal

    seen = []

    def server(request: httpx.Request):
        seen.append((request.method, request.url.path, request.content))
        if request.url.path == "/api/token":
            form = parse_qs(request.content.decode())
            assert "client_secret" not in form, "PKCE: no secret anywhere"
            assert form.get("code_verifier") or form.get("refresh_token")
            return httpx.Response(200, json={"access_token": "A", "refresh_token": "R", "expires_in": 3600})
        if request.url.path == "/v1/me/playlists":
            return httpx.Response(200, json={"items": [{"name": "Chill", "uri": "spotify:playlist:1"},
                                                       {"name": "Gym Hype", "uri": "spotify:playlist:2"}], "next": None})
        if request.url.path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": [{"id": "pc", "name": "DESKTOP", "type": "Computer", "is_active": True},
                                                         {"id": "ph", "name": "iPhone", "type": "Smartphone"}]})
        if request.url.path == "/v1/me/player/play":
            assert request.url.params["device_id"] == "ph" and json.loads(request.content)["context_uri"] == "spotify:playlist:2"
            return httpx.Response(204)
        return httpx.Response(404)

    spotify = _spotify(server)
    await spotify.set_client_id("0123456789abcdef0123456789abcdef")
    link = urlparse(await spotify.sign_in_link())
    query = parse_qs(link.query)
    assert query["code_challenge_method"] == ["S256"] and query["redirect_uri"] == ["http://127.0.0.1:8000/api/spotify/callback"]
    await spotify.finish("CODE", query["state"][0])
    stored = (await spotify.config())["refresh"]
    assert stored != "R" and unseal(stored) == "R", "the refresh token is sealed"
    played = await spotify.play_playlist("")                 # no name: the playlist that sounds like a workout
    assert played == {"playlist": "Gym Hype", "device": "iPhone", "type": "Smartphone", "songs": None}


async def test_spotify_says_plainly_what_stops_it():
    from backend.integrations.spotify import SpotifyError

    def no_premium(request):
        if request.url.path == "/v1/me/playlists":
            return httpx.Response(200, json={"items": [{"name": "Gym", "uri": "u"}], "next": None})
        if request.url.path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": [{"id": "ph", "type": "Smartphone"}]})
        return httpx.Response(403, json={"error": {"reason": "PREMIUM_REQUIRED"}})

    spotify = _spotify(no_premium)
    spotify._access = ("A", 10 ** 12)
    with pytest.raises(SpotifyError, match="Premium"):
        await spotify.play_playlist("gym")

    def no_device(request):
        if request.url.path == "/v1/me/playlists":
            return httpx.Response(200, json={"items": [{"name": "Gym", "uri": "u"}], "next": None})
        return httpx.Response(200, json={"devices": []})

    spotify = _spotify(no_device)
    spotify._access = ("A", 10 ** 12)
    with pytest.raises(SpotifyError, match="Open the Spotify app on your phone"):
        await spotify.play_playlist("gym")
    with pytest.raises(SpotifyError):
        await spotify.finish("CODE", "a state JARVIS never made")


async def test_signing_in_on_the_phone_finishes_from_the_pasted_address_even_after_a_restart(registry):
    """Signed in on the phone, Spotify sends it to 127.0.0.1 -- this PC -- and that page fails.
    The address is pasted into JARVIS instead, maybe after JARVIS restarted."""
    from backend.core.secrets import unseal
    from backend.integrations.spotify import Spotify

    def server(request: httpx.Request):
        form = parse_qs(request.content.decode())
        assert form["code"] == ["THE-CODE"] and form["code_verifier"]
        return httpx.Response(200, json={"access_token": "A", "refresh_token": "R", "expires_in": 3600})

    store = _Store()
    before = Spotify(store, 8000, http=httpx.AsyncClient(transport=httpx.MockTransport(server)))
    await before.set_client_id("0123456789abcdef0123456789abcdef")
    state = parse_qs(urlparse(await before.sign_in_link()).query)["state"][0]

    after_restart = Spotify(store, 8000, http=httpx.AsyncClient(transport=httpx.MockTransport(server)))
    workout_tools.register(registry)
    registry.context._services.update(spotify=after_restart)
    pasted = f"here http://127.0.0.1:8000/api/spotify/callback?code=THE-CODE&state={state}"
    tool, args = workout_said(pasted)
    done = await registry.dispatch(tool, args)
    assert done.ok and "Spotify is connected" in done.message
    assert unseal((await after_restart.config())["refresh"]) == "R"
    again = await registry.dispatch("connect_spotify", {"landing": pasted.split(" ")[1]})
    assert not again.ok and "expired" in again.message, "a sign-in code works once"


async def test_the_sign_in_link_is_shown_bare_with_every_underscore_and_a_landing_with_them_survives(registry):
    from backend.integrations.spotify import Spotify, from_landing_page

    workout_tools.register(registry)
    spotify = Spotify(_Store(), 8000, http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    registry.context._services.update(spotify=spotify)
    done = await registry.dispatch("connect_spotify", {"client_id": "0123456789abcdef0123456789abcdef"})
    assert done.ok
    link = done.data["link"]
    assert f"\n{link}\n" in done.message, "on a line of its own, not wrapped in markdown"
    for part in ("response_type=code", "redirect_uri=", "code_challenge_method=S256", "code_challenge="):
        assert part in link
    pasted = "http://127.0.0.1:8000/api/spotify/callback?code=AQ_x-y_z&state=st_a-te_1"
    tool, args = workout_said("it failed: " + pasted)
    assert tool == "connect_spotify" and args["landing"] == pasted
    got = from_landing_page(pasted)
    assert got["code"] == "AQ_x-y_z" and got["state"] == "st_a-te_1"
