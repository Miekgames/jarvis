"""The owner's teams (2.0.3): names, the five score services' replies, what's said about a game, alerts, keys, and
the phrases. Nothing here goes online: each service is a saved or made-up reply in its own shape."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.ai.tools import sports_tools
from backend.ai.tools.sports_tools import sports_match, sports_said
from backend.services import sports as sp
from backend.services.sports import Sports, SportsError, WhichTeam, changes, eastern, say_game
from backend.services.sports_teams import BY_KEY, TEAMS, resolve, split_names

NOW = datetime(2026, 12, 9, 23, 0, tzinfo=timezone.utc)
KEY = "k" * 12 + "0123456789"

NFL_CSV = """game_id,season,game_type,week,gameday,weekday,gametime,away_team,away_score,home_team,home_score,location,result,total,overtime
1999_01_KC_CHI,1999,REG,1,1999-09-12,Sunday,,KC,17,CHI,20,Home,3,37,0
2026_12_CHI_DET,2026,REG,12,2026-11-26,Thursday,13:00,CHI,39,DET,35,Home,-4,74,1
2026_13_JAX_CHI,2026,REG,13,2026-12-06,Sunday,13:00,JAX,9,CHI,27,Home,18,36,0
2026_13_SF_NYG,2026,REG,13,2026-12-06,Sunday,13:00,SF,33,NYG,23,Home,-10,56,0
2026_14_CHI_MIA,2026,REG,14,2026-12-13,Sunday,13:00,CHI,,MIA,,Home,,,
2026_14_NYG_SEA,2026,REG,14,2026-12-13,Sunday,16:25,NYG,,SEA,,Home,,,
"""


def mlb(state="Live", home=3, away=2, detail="In Progress", start="2026-09-12T23:05:00Z", half="Top", inning="7th"):
    return {"dates": [{"games": [{
        "gamePk": 777, "gameDate": start, "status": {"abstractGameState": state, "detailedState": detail},
        "teams": {"home": {"team": {"id": 147, "name": "New York Yankees"}, "score": home},
                  "away": {"team": {"id": 111, "name": "Boston Red Sox"}, "score": away}},
        "linescore": {"inningState": half, "currentInningOrdinal": inning}}]}]}


class Reply:
    def __init__(self, data=None, status=200, text="", headers=None):
        self.status_code, self._data, self.text, self.headers = status, data, text, headers or {}

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


class Http:
    """Answers by the start of the address; keeps what was asked."""

    def __init__(self, **by):
        self.by, self.asked = by, []

    async def get(self, address, params=None, headers=None):
        self.asked.append((address, params, dict(headers or {})))
        for part, reply in self.by.items():
            if {"mlb": "statsapi", "nhl": "nhle.com", "nfl": "nflverse", "bdl": "balldontlie", "fdo": "football-data"}[part] in address:
                return reply(address, params) if callable(reply) else reply
        raise AssertionError(f"not expected: {address}")


class Notes:
    def __init__(self):
        self.sent = []

    async def create(self, title, body="", **kw):
        self.sent.append((title, body))


def make(store, tmp_path, http=None, now=NOW):
    clock = {"now": now}
    notes = Notes()
    made = Sports(store, tmp_path, notes, http=http or Http(), now=lambda: clock["now"])
    made.clock, made.notes = clock, notes
    return made


# ===========================================================================
# names
# ===========================================================================
def test_every_team_has_its_own_key_and_can_be_found_by_its_full_name():
    assert len({t.key for t in TEAMS}) == len(TEAMS)
    counts = {league: sum(t.league == league for t in TEAMS) for league in ("mlb", "nhl", "nfl", "nba")}
    assert counts == {"mlb": 30, "nhl": 32, "nfl": 32, "nba": 30}
    for team in TEAMS:
        assert [t.key for t in resolve(team.name)] == [team.key], team.name


def test_names_people_really_say():
    assert [t.name for t in resolve("the Yankees")] == ["New York Yankees"]
    assert [t.name for t in resolve("yanks")] == ["New York Yankees"]
    assert {t.league for t in resolve("the Giants")} == {"nfl", "mlb"}
    assert resolve("the recipe") == [] and resolve("my diet") == []


def test_a_list_of_names():
    assert [n.lower().replace("the ", "") for n in split_names("the Bears, the Cubs and the Bulls")] == ["bears", "cubs", "bulls"]


# ===========================================================================
# reading what the services send
# ===========================================================================
def test_east_coast_times_in_summer_and_winter():
    assert eastern("2026-12-13", "13:00") == datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
    assert eastern("2026-09-13", "13:00") == datetime(2026, 9, 13, 17, 0, tzinfo=timezone.utc)
    assert eastern("2026-11-01", "13:00") == datetime(2026, 11, 1, 18, 0, tzinfo=timezone.utc)      # the day it changes
    assert eastern("soon", "13:00") is None


def test_the_nfl_file():
    games = {g["id"]: g for g in sp.read_nfl(NFL_CSV, NOW)}
    assert "nfl:1999_01_KC_CHI" not in games
    won = games["nfl:2026_13_JAX_CHI"]
    assert won["state"] == "final" and say_game(won, "CHI", NOW) == "Bears beat the Jaguars 27–9 last Sunday."
    assert "in overtime" in say_game(games["nfl:2026_12_CHI_DET"], "CHI", NOW)
    assert say_game(games["nfl:2026_13_SF_NYG"], "NYG", NOW).startswith("Giants lost to the 49ers 33–23")
    assert games["nfl:2026_14_CHI_MIA"]["state"] == "scheduled"


def test_an_nfl_game_thats_on_doesnt_pretend_to_know_the_score():
    during = eastern("2026-12-13", "13:00") + timedelta(hours=1)
    on = next(g for g in sp.read_nfl(NFL_CSV, during) if g["id"].endswith("CHI_MIA"))
    assert on["state"] == "live" and on["scores_live"] is False
    assert "started at" in say_game(on, "CHI", during) and "lead" not in say_game(on, "CHI", during)
    later = next(g for g in sp.read_nfl(NFL_CSV, during + timedelta(hours=12)) if g["id"].endswith("CHI_MIA"))
    assert later["state"] == "off"


def test_baseball():
    now = datetime(2026, 9, 13, 1, 0, tzinfo=timezone.utc)
    live = sp.read_mlb(mlb())[0]
    assert say_game(live, "147", now) == "Yankees lead the Red Sox 3–2 (top of the 7th)."
    assert say_game(live, "111", now).startswith("Red Sox trail the Yankees 3–2")
    assert sp.read_mlb(mlb(state="Final", detail="Postponed"))[0]["state"] == "off"
    assert sp.read_mlb({}) == []


def test_hockey():
    def nhl(**kw):
        return sp.read_nhl({"games": [{"id": 5, "startTimeUTC": "2026-12-10T00:00:00Z", "gameScheduleState": "OK",
                                       "homeTeam": {"abbrev": "BOS", "score": 2}, "awayTeam": {"abbrev": "NYR", "score": 1}, **kw}]})[0]

    on = nhl(gameState="LIVE", periodDescriptor={"number": 2, "periodType": "REG"}, clock={"timeRemaining": "08:12"})
    assert say_game(on, "BOS", NOW) == "Bruins lead the Rangers 2–1 (2nd period, 08:12 left)."
    done = nhl(gameState="OFF", gameOutcome={"lastPeriodType": "SO"})
    assert "in a shootout" in say_game(done, "BOS", NOW + timedelta(hours=5))
    assert nhl(gameState="FUT", gameScheduleState="PPD")["state"] == "off"


def test_basketball_and_soccer():
    ball = sp.read_bdl("nba", {"data": [{"id": 9, "datetime": "2026-12-09T22:00:00Z", "status_state": "in_progress", "status": "3rd Qtr",
                                         "time": "4:10", "home_team": {"id": 5, "name": "Bulls"}, "home_team_score": 71,
                                         "visitor_team": {"id": 2, "name": "Celtics"}, "visitor_team_score": 71}]})[0]
    assert say_game(ball, "5", NOW) == "Bulls are level with the Celtics 71–71 (3rd Qtr, 4:10)."
    match = sp.read_soccer({"matches": [{"id": 1, "utcDate": "2026-12-08T20:00:00Z", "status": "FINISHED",
                                         "homeTeam": {"id": 57, "shortName": "Arsenal"}, "awayTeam": {"id": 61, "shortName": "Chelsea"},
                                         "score": {"fullTime": {"home": 1, "away": 1}}}]})[0]
    assert say_game(match, "57", NOW).startswith("Arsenal drew with Chelsea 1–1")


# ===========================================================================
# alerts
# ===========================================================================
def test_what_is_worth_telling():
    now = datetime(2026, 9, 13, 1, 0, tzinfo=timezone.utc)
    live, more = sp.read_mlb(mlb())[0], sp.read_mlb(mlb(home=5))[0]
    over = sp.read_mlb(mlb(state="Final", home=5, detail="Final"))[0]
    assert changes(live, more, "147", "scores", now)[0].endswith("Yankees 5, Red Sox 2")
    assert changes(more, live, "147", "scores", now) is None                       # a run taken back
    assert changes(live, more, "147", "final", now) is None                        # only the end
    assert "Final: Yankees 5, Red Sox 2" in changes(more, over, "147", "final", now)[0]
    assert changes(None, over, "147", "final", now) is None                        # was over before we looked
    assert changes(more, over, "147", "off", now) is None


async def test_looking_tells_each_thing_once(settings_store, tmp_path):
    start = datetime(2026, 9, 12, 23, 5, tzinfo=timezone.utc)
    page = {"now": mlb(state="Preview", home=None, away=None, detail="Scheduled")}
    service = make(settings_store, tmp_path, Http(mlb=lambda a, p: Reply(page["now"])), start - timedelta(hours=1))
    await service.follow("Yankees")
    assert await service.alerts() == "final"
    await service.set_alerts("scores")

    async def look(minutes, reply):
        page["now"], service.clock["now"] = reply, start + timedelta(minutes=minutes)
        service._seen.clear()
        return await service.look()

    assert await service.look() == 0
    assert await look(5, mlb(home=0, away=0)) == 1 and "under way" in service.notes.sent[-1][0]
    assert await look(6, mlb(home=0, away=0)) == 0
    assert await look(40, mlb(home=2, away=0)) == 1
    assert await look(170, mlb(state="Final", home=2, away=1, detail="Final")) == 1
    assert await look(175, mlb(state="Final", home=2, away=1, detail="Final")) == 0
    assert await look(176, mlb(home=2, away=1)) == 0                              # the service catching up with itself
    assert "Final" in service.notes.sent[-1][0] and len(service.notes.sent) == 3


async def test_nothing_is_asked_when_no_team_is_followed(settings_store, tmp_path):
    http = Http()
    assert await make(settings_store, tmp_path, http).look() == 0
    assert http.asked == []


# ===========================================================================
# following, and what's kept
# ===========================================================================
async def test_follow_and_unfollow(settings_store, tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "protect", lambda text: "enc:" + text[::-1])
    monkeypatch.setattr(sp, "reveal", lambda text: text[4:][::-1] if text.startswith("enc:") else text)
    service = make(settings_store, tmp_path)
    assert (await service.follow("the bears")).name == "Chicago Bears"
    with pytest.raises(WhichTeam) as which:
        await service.follow("Giants")
    assert "New York Giants (NFL)" in str(which.value) and "San Francisco Giants (MLB)" in str(which.value)
    await service.follow("New York Giants")
    await service.follow("new york giants")
    assert [t.name for t in await service.teams()] == ["Chicago Bears", "New York Giants"]
    assert [t.league for t in await service.meant("the Giants")] == ["nfl"]          # theirs, now
    assert (await service.unfollow("bears")).name == "Chicago Bears"
    with pytest.raises(SportsError):
        await service.unfollow("bears")
    raw = json.dumps(await settings_store.get("sports", {}))
    assert "giants" not in raw.lower()                                              # kept encrypted


async def test_the_nfl_file_is_downloaded_once_and_survives_a_bad_connection(settings_store, tmp_path):
    http = Http(nfl=Reply(text=NFL_CSV, headers={"etag": "abc"}))
    service = make(settings_store, tmp_path, http)
    bears, giants = BY_KEY["nfl:CHI"], BY_KEY["nfl:NYG"]
    seen = await service.summary(bears)
    assert seen["last"]["says"] == "Bears beat the Jaguars 27–9 last Sunday." and "Dolphins" in seen["next"]["says"]
    assert "nflverse" in seen["credit"]
    await service.summary(giants)
    assert len(http.asked) == 1
    again = make(settings_store, tmp_path, Http(nfl=Reply(status=503)))              # a restart, and it's down
    assert (await again.summary(bears))["last"]


async def test_a_service_thats_down_is_said_and_old_scores_are_kept(settings_store, tmp_path):
    state = {"reply": Reply(mlb(state="Final", detail="Final", start="2026-12-09T01:00:00Z"))}
    service = make(settings_store, tmp_path, Http(mlb=lambda a, p: state["reply"]))
    team = resolve("New York Yankees")[0]
    assert (await service.summary(team))["last"]
    state["reply"] = Reply(status=500)
    service._seen[team.key]["at"] -= 10 ** 6
    after = await service.summary(team)
    assert after["last"] and "isn't answering" in after["problem"]


async def test_the_morning_has_last_nights_result_and_todays_game(settings_store, tmp_path):
    service = make(settings_store, tmp_path, Http(nfl=Reply(text=NFL_CSV)), datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc))
    await service.follow("Bears")
    assert await service.morning_lines() == ["🏈 Bears beat the Jaguars 27–9 yesterday."]
    service.clock["now"] = NOW
    assert await service.morning_lines() == []                                      # nothing near: nothing said


# ===========================================================================
# keys
# ===========================================================================
@pytest.mark.windows                    # kept with Windows' own encryption (DPAPI)
async def test_a_key_is_checked_then_sealed_and_never_given_back(settings_store, tmp_path):
    http = Http(bdl=lambda a, p: Reply(status=401))
    service = make(settings_store, tmp_path, http)
    with pytest.raises(SportsError, match="isn't right"):
        await service.set_key("balldontlie", KEY)
    with pytest.raises(SportsError, match="doesn't look like"):
        await service.set_key("balldontlie", "two words")
    assert not (await service.keys())[0]["set"]
    http.by["bdl"] = lambda a, p: Reply({"data": [{"id": 5, "name": "Bulls"}]})
    await service.set_key("balldontlie", KEY)
    assert KEY not in json.dumps(await settings_store.get("sports_keys", {}))
    assert KEY not in json.dumps(await service.overview())
    assert (await service.keys())[0]["set"] and http.asked[-1][2]["Authorization"] == KEY
    await service.set_key("balldontlie", "")
    assert not (await service.keys())[0]["set"]


async def test_basketball_says_what_it_needs_until_theres_a_key(settings_store, tmp_path):
    service = make(settings_store, tmp_path)
    await service.follow("Chicago Bulls")
    seen = (await service.overview())["teams"][0]
    assert "balldontlie.io key" in seen["no_feed"] and seen["last"] is None


# ===========================================================================
# tools and phrases
# ===========================================================================
async def test_the_tools(registry, settings_store, tmp_path, everything_granted):
    service = make(settings_store, tmp_path, Http(nfl=Reply(text=NFL_CSV)))
    sports_tools.register(registry)
    registry.context._services["sports"] = service
    none = await registry.dispatch("team_scores", {})
    assert none.ok and "aren't following any" in none.message
    done = await registry.dispatch("follow_team", {"team": "Bears, Giants"})
    assert "Following the Chicago Bears" in done.message and "Which one" in done.message
    scores = await registry.dispatch("team_scores", {})
    assert "Bears beat the Jaguars 27–9" in scores.message and "nflverse" in scores.message
    assert not (await registry.dispatch("team_scores", {"team": "the Wibblers"})).ok
    assert (await registry.dispatch("score_alerts", {"level": "off"})).ok and await service.alerts() == "off"


@pytest.mark.parametrize("said, tool, args", [
    ("follow the Yankees", "follow_team", {"team": "the Yankees"}),
    ("hey jarvis, did the Bears win?", "team_scores", {"team": "Bears"}),
    ("what’s the score of the Yankees game", "team_scores", {"team": "Yankees"}),
    ("when do the Bears play next?", "team_scores", {"team": "Bears"}),
    ("how are my teams doing?", "team_scores", {}),
    ("only tell me final scores", "score_alerts", {"level": "final"}),
    ("stop score alerts", "score_alerts", {"level": "off"}),
    ("tell me every score", "score_alerts", {"level": "scores"}),
])
def test_phrases(said, tool, args):
    found = sports_said(said)
    assert found and found[0] == tool, found
    for name, value in args.items():
        assert str(found[1][name]).lower().replace("the ", "") == str(value).lower().replace("the ", "")


@pytest.mark.parametrize("said", [
    "follow the recipe", "follow up with Sam tomorrow", "keep track of my spending", "any scores?",
    "how's the heat doing?", "is the storm getting worse", "did the download win", "when do the shops open",
    "what's my credit score", "track my package", "i'm a big fan of cooking", "did the Bulls win?",
])
def test_things_that_arent_about_their_teams(said):
    """The Bulls too: no key, so there's no feed, and it goes to the web as before."""
    assert sports_said(said) is None


async def test_once_theres_a_key_basketball_is_answered(settings_store, tmp_path):
    service = make(settings_store, tmp_path, Http(bdl=lambda a, p: Reply({"data": []})))
    assert await sports_match("did the Bulls win?", service) is None
    await service.set_key("balldontlie", KEY)
    assert (await sports_match("did the Bulls win?", service))[0] == "team_scores"
