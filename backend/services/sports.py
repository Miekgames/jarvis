"""The owner's teams: live scores, results and what's next (2.0.3).

Where the scores come from, all of them free:

  MLB    statsapi.mlb.com, MLB's own (no key; personal, non-commercial use)
  NHL    api-web.nhle.com, the NHL's own (no key)
  NFL    nflverse's schedule file (no key; CC BY 4.0): every fixture and final score. It has no
         scores while a game is on, unless the owner adds the balldontlie key below.
  NBA, WNBA and live NFL    balldontlie.io, with a free key the owner gets themselves
  soccer                    football-data.org, with a free key the owner gets themselves

A team with none of those ("Ohio State football") can still be followed: asking about it looks it
up on the web as before, and JARVIS says that's what it does.

Only the team's number and dates are sent, never anything about the owner. While a followed team is
playing it looks about once a minute; otherwise every few hours. Alerts are the owner's choice: the
final score (unless they say otherwise), every score, or none. Teams are kept encrypted; keys are sealed and never leave the backend.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..core.events import bus
from ..security.vault import protect, reveal
from .sports_teams import BALL, BY_KEY, LEAGUES, Team, plain, resolve

logger = logging.getLogger("jarvis.sports")

STORE = "sports"
KEYS = "sports_keys"
SEEN = "sports_seen"
MAX_TEAMS = 20
ALERTS = {"scores": "when a game starts, at each score and at the end", "final": "when a game ends", "off": "never"}
TICK = 30.0
LIVE_EVERY = 55.0                       # seconds between looks while a game is on
QUIET_EVERY = 3 * 3600.0
FILE_EVERY = 10 * 60.0                  # the NFL file, on a game day
PAST, AHEAD = timedelta(days=12), timedelta(days=30)
LONGEST_GAME = timedelta(hours=6)

MLB = "https://statsapi.mlb.com/api/v1/schedule"
NHL = "https://api-web.nhle.com/v1"
NFL = "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv"
BDL = "https://api.balldontlie.io"
FDO = "https://api.football-data.org/v4"
COMPETITIONS = ("PL", "ELC", "PD", "BL1", "SA", "FL1", "DED", "PPL")

KEY_SERVICES: Dict[str, Dict[str, Any]] = {
    "balldontlie": {"name": "balldontlie.io", "gives": "NBA and WNBA scores, and NFL scores while a game is on",
                    "url": "https://app.balldontlie.io", "leagues": ("nba", "wnba", "nfl")},
    "football_data": {"name": "football-data.org", "gives": "soccer scores for the big European leagues (a little "
                      "behind live on the free plan)", "url": "https://www.football-data.org/client/register",
                      "leagues": ("soccer",)},
}
CREDIT = {"mlb": "MLB", "nhl": "the NHL", "nfl": "nflverse (CC BY 4.0)", "nba": "balldontlie.io",
          "wnba": "balldontlie.io", "soccer": "football-data.org"}


class SportsError(Exception):
    """Something the owner should be told plainly."""


class NeedsKey(SportsError):
    pass


class WhichTeam(SportsError):
    """The name fits more than one team."""

    def __init__(self, teams: List[Team]):
        self.teams = teams
        names = [f"the {t.name} ({LEAGUES[t.league]})" for t in teams[:4]]
        super().__init__(f"Which one: {', '.join(names[:-1])} or {names[-1]}?")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _when(text: Any) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def eastern(day: str, clock: str) -> Optional[datetime]:
    """An American east-coast date and time as UTC, worked out here: Windows has no time-zone
    list of its own. Summer time is from 2am on the second Sunday of March to the first of November."""
    try:
        local = datetime.strptime(f"{day} {clock or '13:00'}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None

    def sunday(month: int, nth: int) -> datetime:
        first = datetime(local.year, month, 1)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1), hours=2)

    summer = sunday(3, 2) <= local < sunday(11, 1)
    return (local + timedelta(hours=4 if summer else 5)).replace(tzinfo=timezone.utc)


def _number(value: Any) -> Optional[int]:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _clean(text: Any, most: int = 60) -> str:
    """Words from a score service, safe to show: one short line."""
    return re.sub(r"[^\w .,:'’&()/+-]", "", " ".join(str(text or "").split()))[:most]


def game(game_id: str, league: str, start: Optional[datetime], state: str, home: str, away: str,
         home_score: Any = None, away_score: Any = None, detail: str = "", home_ref: str = "", away_ref: str = "",
         scores_live: bool = True) -> Dict[str, Any]:
    """One game, the same shape whoever it came from. state: scheduled, live, final or off (postponed)."""
    return {"id": f"{league}:{game_id}", "league": league, "start": start.isoformat() if start else "", "state": state,
            "home": _clean(home), "away": _clean(away), "home_ref": str(home_ref), "away_ref": str(away_ref),
            "home_score": _number(home_score), "away_score": _number(away_score), "detail": _clean(detail),
            "scores_live": scores_live}


def _ordinal(number: int) -> str:
    return f"{number}{'th' if 10 <= number % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')}"


# ===========================================================================
# reading each service
# ===========================================================================
def _nick(league: str, name: str) -> str:
    """"New York Yankees" -> "Yankees"."""
    found = [t for t in resolve(name) if t.league == league]
    return found[0].nick if len(found) == 1 else name


def read_mlb(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for day in data.get("dates") or []:
        for item in day.get("games") or []:
            status = item.get("status") or {}
            detail, line = str(status.get("detailedState") or ""), item.get("linescore") or {}
            state = {"Live": "live", "Final": "final"}.get(status.get("abstractGameState"), "scheduled")
            if re.search(r"postponed|cancel|suspended", detail, re.I):
                state = "off"
            words = detail if state == "off" else ""
            if state == "live":
                half, inning = str(line.get("inningState") or ""), line.get("currentInningOrdinal") or ""
                words = f"{half.lower()} of the {inning}".strip() if inning and half else detail
            home, away = (item.get("teams") or {}).get("home") or {}, (item.get("teams") or {}).get("away") or {}
            out.append(game(item.get("gamePk"), "mlb", _when(item.get("gameDate")), state,
                            _nick("mlb", (home.get("team") or {}).get("name", "")),
                            _nick("mlb", (away.get("team") or {}).get("name", "")),
                            home.get("score"), away.get("score"), words,
                            (home.get("team") or {}).get("id"), (away.get("team") or {}).get("id")))
    return out


def read_nhl(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Either a team's season or a day's scores: the games look the same in both."""
    def name(side: Dict[str, Any]) -> str:
        team = BY_KEY.get(f"nhl:{side.get('abbrev', '')}")
        if team is not None:
            return team.nick
        given = side.get("name") or side.get("commonName") or side.get("placeName") or {}
        return str((given.get("default") if isinstance(given, dict) else given) or side.get("abbrev", ""))

    out = []
    for item in data.get("games") or []:
        home, away = item.get("homeTeam") or {}, item.get("awayTeam") or {}
        said = str(item.get("gameState") or "")
        state = "live" if said in ("LIVE", "CRIT") else "final" if said in ("OFF", "FINAL", "OVER") else "scheduled"
        words = ""
        if str(item.get("gameScheduleState") or "OK") in ("PPD", "CNCL", "SUSP"):
            state, words = "off", "postponed"
        period = item.get("periodDescriptor") or {}
        number, kind = _number(period.get("number")) or 0, str(period.get("periodType") or "")
        if state == "live" and number:
            label = "shootout" if kind == "SO" else "overtime" if kind == "OT" else f"{_ordinal(number)} period"
            clock = item.get("clock") or {}
            left = str(clock.get("timeRemaining") or "")
            words = (f"after the {label}" if clock.get("inIntermission") else f"{label}, {left} left" if left else label)
        elif state == "final":
            ended = str((item.get("gameOutcome") or {}).get("lastPeriodType") or kind)
            words = {"OT": "in overtime", "SO": "in a shootout"}.get(ended, "")
        out.append(game(item.get("id"), "nhl", _when(item.get("startTimeUTC")), state, name(home), name(away),
                        home.get("score"), away.get("score"), words, home.get("abbrev", ""), away.get("abbrev", "")))
    return out


def read_nfl(text: str, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """This season from nflverse's file. A game with no score yet that should have started is "live"
    with scores_live False: it's on, but this file doesn't know how it's going."""
    now = now or _utc_now()
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        day = row.get("gameday") or ""
        if day < (now - timedelta(days=200)).date().isoformat():
            continue
        start = eastern(day, row.get("gametime") or "")
        home, away = _number(row.get("home_score")), _number(row.get("away_score"))
        state, words = "scheduled", ""
        if home is not None and away is not None:
            state, words = "final", "in overtime" if row.get("overtime") == "1" else ""
        elif start is not None and start <= now:
            state = "live" if now - start < timedelta(hours=8) else "off"
            words = "" if state == "live" else "no result yet"
        names = [BY_KEY[f"nfl:{row[side]}"].nick if f"nfl:{row.get(side)}" in BY_KEY else str(row.get(side) or "")
                 for side in ("home_team", "away_team")]
        out.append(game(row.get("game_id"), "nfl", start, state, names[0], names[1], home, away, words,
                        row.get("home_team"), row.get("away_team"), scores_live=state == "final"))
    return out


def read_bdl(league: str, data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for item in data.get("data") or []:
        home, away = item.get("home_team") or {}, item.get("visitor_team") or {}
        said = str(item.get("status_state") or "").lower()
        state = ("live" if said in ("in_progress", "live", "halftime", "delayed") else "final" if said == "final"
                 else "off" if re.match(r"postponed|cancel|suspend|abandon", said) else "scheduled")
        words = ""
        if state == "live":
            words = str(item.get("period_detail") or item.get("status") or "").strip()
            clock = str(item.get("time") or "").strip()
            if clock and clock.lower() not in words.lower() and not re.search(r"half|end", words, re.I):
                words = f"{words}, {clock}" if words else clock
        elif state == "off":
            words = said.replace("_", " ")
        start = _when(item.get("datetime") or item.get("date"))
        out.append(game(item.get("id"), league, start, state, home.get("name", ""), away.get("name", ""),
                        item.get("home_team_score", item.get("home_score")) if state != "scheduled" else None,
                        item.get("visitor_team_score", item.get("away_score")) if state != "scheduled" else None,
                        words, home.get("id", ""), away.get("id", "")))
    return out


def read_soccer(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for item in data.get("matches") or []:
        home, away = item.get("homeTeam") or {}, item.get("awayTeam") or {}
        said = str(item.get("status") or "")
        state = ("live" if said in ("IN_PLAY", "PAUSED", "LIVE", "EXTRA_TIME", "PENALTY_SHOOTOUT") else "final"
                 if said in ("FINISHED", "AWARDED") else "off" if said in ("POSTPONED", "CANCELLED", "SUSPENDED")
                 else "scheduled")
        score = item.get("score") or {}
        full = score.get("fullTime") or {}
        words = {"PAUSED": "half-time", "EXTRA_TIME": "extra time", "PENALTY_SHOOTOUT": "penalties",
                 "POSTPONED": "postponed", "CANCELLED": "called off", "SUSPENDED": "suspended"}.get(said, "")
        if state == "final" and score.get("duration") == "PENALTY_SHOOTOUT":
            words = "on penalties"
        out.append(game(item.get("id"), "soccer", _when(item.get("utcDate")), state,
                        home.get("shortName") or home.get("name", ""), away.get("shortName") or away.get("name", ""),
                        full.get("home"), full.get("away"), words, home.get("id", ""), away.get("id", "")))
    return out


# ===========================================================================
# putting it in words
# ===========================================================================
def mine(item: Dict[str, Any], ref: str) -> Tuple[str, Optional[int], str, Optional[int], bool]:
    """(us, our score, them, their score, at home)."""
    if str(item["home_ref"]) == str(ref):
        return item["home"], item["home_score"], item["away"], item["away_score"], True
    return item["away"], item["away_score"], item["home"], item["home_score"], False


def _the(league: str, name: str) -> str:
    return name if league in ("soccer", "other") else f"the {name}"


def clock(moment: datetime) -> str:
    local = moment.astimezone()
    return local.strftime("%I:%M %p").lstrip("0")


def day_words(moment: datetime, now: datetime) -> str:
    day, today = moment.astimezone().date(), now.astimezone().date()
    gap = (day - today).days
    if gap in (0, 1, -1):
        return {0: "today", 1: "tomorrow", -1: "yesterday"}[gap]
    if 1 < gap < 7 or -7 < gap < -1:
        return ("on " if gap > 0 else "last ") + day.strftime("%A")
    return f"on {day.strftime('%a')} {day.day} {day.strftime('%b')}"


def say_game(item: Dict[str, Any], ref: str, now: datetime) -> str:
    us, ours, them, theirs, at_home = mine(item, ref)
    league, start = item["league"], _when(item["start"])
    detail = f" {item['detail']}" if item["detail"] else ""
    if item["state"] == "live":
        if not item["scores_live"] or ours is None or theirs is None:
            return f"{us} v {them} started at {clock(start)}." if start else f"{us} v {them} is on now."
        how = "lead" if ours > theirs else "trail" if ours < theirs else "are level with"
        return (f"{us} {how} {_the(league, them)} {max(ours, theirs)}–{min(ours, theirs)}"
                + (f" ({item['detail']})." if item["detail"] else "."))
    if item["state"] == "final" and ours is not None and theirs is not None:
        how = "beat" if ours > theirs else "lost to" if ours < theirs else "drew with" if league == "soccer" else "tied with"
        return (f"{us} {how} {_the(league, them)} {max(ours, theirs)}–{min(ours, theirs)}{detail}"
                + (f" {day_words(start, now)}." if start else "."))
    if item["state"] == "off":
        return f"{us} v {them}" + (f" {day_words(start, now)}" if start else "") + f": {item['detail'] or 'postponed'}."
    where = f"host {_the(league, them)}" if at_home else f"play at {_the(league, them)}"
    return f"{us} {where}" + (f" {day_words(start, now)} at {clock(start)}." if start else ".")


def pick(games: List[Dict[str, Any]], now: datetime) -> Dict[str, Optional[Dict[str, Any]]]:
    """The one on now, the last one and the next one."""
    out: Dict[str, Optional[Dict[str, Any]]] = {"live": None, "last": None, "next": None}
    for item in sorted((g for g in games if g["start"]), key=lambda g: g["start"]):
        if item["state"] == "live":
            out["live"] = item
        elif item["state"] in ("final", "off") and _when(item["start"]) <= now:
            out["last"] = item
        elif out["next"] is None and item["state"] == "scheduled" and _when(item["start"]) > now - LONGEST_GAME:
            out["next"] = item
    return out


def changes(old: Optional[Dict[str, Any]], new: Dict[str, Any], ref: str, level: str, now: datetime
            ) -> Optional[Tuple[str, str]]:
    """The alert this change is worth: (title, body), or None. `old` is what was last seen of the game."""
    if level == "off":
        return None
    ball, start = BALL.get(new["league"], ""), _when(new["start"])
    us, ours, them, theirs, _ = mine(new, ref)
    score = f"{us} {ours}, {them} {theirs}" if ours is not None and theirs is not None else f"{us} v {them}"
    before = (old or {}).get("state")
    if new["state"] == "final":
        if before in ("live", "scheduled"):
            return f"{ball} Final: {score}", say_game(new, ref, now)
        return None                                 # first seen when it was already over: old news
    if new["state"] == "off" and before in ("live", "scheduled"):
        return f"{ball} {us} v {them}: {new['detail'] or 'postponed'}", ""
    if new["state"] != "live" or level != "scores":
        return None
    if before == "scheduled" or (before is None and start is not None and now - start < timedelta(minutes=15)):
        return f"{ball} {us} v {them} is under way", new["detail"]
    if before != "live" or not new["scores_live"]:
        return None
    if new["league"] in ("nba", "wnba"):
        # A basket every few seconds isn't news: half-time is.
        half = re.compile(r"half\s*-?time|^half$", re.I)
        if half.search(new["detail"]) and not half.search(str(old.get("detail") or "")):
            return f"{ball} Half-time: {score}", ""
        return None
    old_home, old_away = old.get("home_score"), old.get("away_score")
    if None in (old_home, old_away, new["home_score"], new["away_score"]):
        return None
    if new["home_score"] > old_home or new["away_score"] > old_away:
        return f"{ball} {score}", new["detail"]
    return None                                     # unchanged, or a score taken back


# ===========================================================================
class Sports:
    def __init__(self, store, data_dir, notifications=None, http: Any = None,
                 now: Callable[[], datetime] = _utc_now):
        self.store = store
        self.folder = Path(data_dir) / "sports"
        self.notifications = notifications
        self.now = now
        self._http = http
        self._own_http = http is None
        # team key -> {"at": monotonic, "when": datetime, "games": [...], "problem": ""}
        self._seen: Dict[str, Dict[str, Any]] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._bdl_calls: List[float] = []
        self._task: Optional[asyncio.Task] = None

    # -- the owner's choices -------------------------------------------------------
    async def _config(self) -> Dict[str, Any]:
        raw = await self.store.get(STORE, {}) or {}
        try:
            teams = json.loads(reveal(raw.get("teams") or "[]"))
        except (ValueError, TypeError):
            teams = []
        alerts = raw.get("alerts", "final")
        return {"teams": teams, "alerts": alerts if alerts in ALERTS else "final"}

    async def _save(self, config: Dict[str, Any]) -> None:
        await self.store.set(STORE, {"teams": protect(json.dumps(config["teams"], ensure_ascii=False)),
                                     "alerts": config["alerts"]}, actor="user")
        self._changed()

    def _changed(self) -> None:
        bus.publish("sports.changed", {}, source="sports")

    async def teams(self) -> List[Team]:
        return [BY_KEY.get(t["key"]) or Team(t["key"], t["league"], t["name"], t["name"], t.get("ref", ""))
                for t in (await self._config())["teams"]]

    async def alerts(self) -> str:
        return (await self._config())["alerts"]

    async def set_alerts(self, level: str) -> str:
        if level not in ALERTS:
            raise SportsError("Alerts can be: every score, final scores only, or off.")
        config = await self._config()
        config["alerts"] = level
        await self._save(config)
        return level

    async def meant(self, words: str) -> List[Team]:
        """Who these words mean: a team they follow first, then the ones JARVIS knows."""
        followed = await self.teams()
        known = resolve(words)
        theirs = [t for t in known if t.key in {f.key for f in followed}]
        if len(theirs) == 1:
            return theirs
        name = plain(re.sub(r"^(?:the|my)\s+", "", (words or "").strip(), flags=re.I))
        for team in followed:
            if team.key not in BY_KEY and name and name in (plain(team.name), plain(team.name).replace(" fc", "")):
                return [team]
        return theirs or known

    async def follow(self, words: str) -> Team:
        """Follow a team. More than one it could be is a question, not a guess."""
        found = await self.meant(words)
        if len(found) > 1:
            raise WhichTeam(found)
        config = await self._config()
        if found:
            team = found[0]
        else:
            name = " ".join((words or "").split()).strip(" .!?\"'“”")
            name = re.sub(r"^(?:the|my)\s+", "", name, flags=re.I)[:50]
            if len(name) < 2 or not re.search(r"[A-Za-z]", name):
                raise SportsError("Which team?")
            team = await self._soccer_team(name) or Team(f"other:{plain(name)}", "other", name, name, "")
        if team.key in {t["key"] for t in config["teams"]}:
            return team
        if len(config["teams"]) >= MAX_TEAMS:
            raise SportsError(f"You're following {MAX_TEAMS} teams already. Unfollow one first.")
        config["teams"].append({"key": team.key, "league": team.league, "name": team.name, "ref": team.ref})
        await self._save(config)
        return team

    async def unfollow(self, words: str) -> Team:
        followed = await self.teams()
        wanted = {t.key for t in await self.meant(words)} | {t.key for t in followed if t.key == words}
        found = [t for t in followed if t.key in wanted]
        if len(found) != 1:
            raise SportsError(f"You're not following “{words}”." + (
                " You follow " + ", ".join(t.name for t in followed) + "." if followed else ""))
        config = await self._config()
        config["teams"] = [t for t in config["teams"] if t["key"] != found[0].key]
        await self._save(config)
        self._seen.pop(found[0].key, None)
        return found[0]

    # -- keys ------------------------------------------------------------------------
    async def _key(self, service: str) -> str:
        from ..core.secrets import unseal

        stored = (await self.store.get(KEYS, {}) or {}).get(service, "")
        try:
            return unseal(stored) if stored else ""
        except ValueError:
            return ""

    async def keys(self) -> List[Dict[str, Any]]:
        """Which services have a key -- never the key."""
        return [{"service": s, "name": i["name"], "gives": i["gives"], "url": i["url"], "set": bool(await self._key(s))}
                for s, i in KEY_SERVICES.items()]

    async def set_key(self, service: str, key: str) -> None:
        """Checked with the service first, then sealed. An empty key takes it away."""
        from ..core.secrets import seal

        if service not in KEY_SERVICES:
            raise SportsError("I don't know that service.")
        stored = dict(await self.store.get(KEYS, {}) or {})
        key = (key or "").strip()
        if not key:
            stored.pop(service, None)
        else:
            if not re.fullmatch(r"[A-Za-z0-9._-]{16,128}", key):
                raise SportsError("That doesn't look like a key: it's one long run of letters and numbers.")
            address, headers = ((f"{BDL}/nba/v1/teams", {"Authorization": key}) if service == "balldontlie"
                                else (f"{FDO}/competitions/PL/teams", {"X-Auth-Token": key}))
            reply = await self._request(address, headers=headers)
            if reply.status_code in (400, 401, 403):
                raise SportsError(f"{KEY_SERVICES[service]['name']} says that key isn't right.")
            if reply.status_code != 200:
                raise SportsError(f"{KEY_SERVICES[service]['name']} isn't answering properly just now "
                                  f"({reply.status_code}). The key wasn't saved; try again in a minute.")
            stored[service] = seal(key)
        await self.store.set(KEYS, stored, actor="user")
        for team in await self.teams():
            if team.league in KEY_SERVICES[service]["leagues"]:
                self._seen.pop(team.key, None)
        if key and service == "football_data":
            await self._name_soccer_teams()
        self._changed()

    async def _name_soccer_teams(self) -> None:
        """Teams followed by name before there was a soccer key: joined up now."""
        config = await self._config()
        for item in config["teams"]:
            if item["league"] == "other":
                try:
                    found = await self._soccer_team(item["name"])
                except SportsError:
                    continue
                if found is not None:
                    item.update(key=found.key, league="soccer", name=found.name, ref=found.ref)
        await self._save(config)

    # -- asking the services --------------------------------------------------------------
    async def _request(self, address: str, params: Any = None, headers: Optional[Dict[str, str]] = None):
        import httpx

        if self._http is None:
            self._http = httpx.AsyncClient(timeout=20.0, follow_redirects=True,
                                           headers={"User-Agent": "JARVIS personal assistant"})
        try:
            return await self._http.get(address, params=params, headers=headers or {})
        except httpx.HTTPError as exc:
            raise SportsError(f"I couldn't reach the scores ({type(exc).__name__}).")

    async def _json(self, address: str, params: Any = None, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        reply = await self._request(address, params, headers)
        if reply.status_code in (401, 403) and headers:
            raise NeedsKey("The scores service no longer accepts your key. Put a new one in on the You page.")
        if reply.status_code == 429:
            raise SportsError("The scores service wants me to slow down; I'll look again in a minute.")
        if reply.status_code != 200:
            raise SportsError(f"The scores service isn't answering properly just now ({reply.status_code}).")
        try:
            data = reply.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise SportsError("The scores service sent something I can't read.")
        return data

    async def _bdl(self, path: str, params: Any = None) -> Dict[str, Any]:
        key = await self._key("balldontlie")
        if not key:
            raise NeedsKey("That needs a free balldontlie.io key: put it in on the You page.")
        now = time.monotonic()
        self._bdl_calls = [t for t in self._bdl_calls if now - t < 60]
        if len(self._bdl_calls) >= 5:                  # what the free plan allows a minute
            raise SportsError("I've asked as often as the free plan allows; I'll look again in a minute.")
        self._bdl_calls.append(now)
        return await self._json(BDL + path, params, {"Authorization": key})

    async def _kept(self, name: str, days: float, fetch) -> Any:
        """A list that hardly changes (team numbers), kept on disk."""
        path = self.folder / f"{name}.json"

        def read() -> Any:
            try:
                if time.time() - path.stat().st_mtime < days * 86400:
                    return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            return None

        def write(data: Any) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")

        data = await asyncio.to_thread(read)
        if data is None:
            data = await fetch()
            await asyncio.to_thread(write, data)
        return data

    async def _bdl_id(self, team: Team) -> str:
        async def fetch() -> Dict[str, int]:
            out: Dict[str, int] = {}
            for item in (await self._bdl(f"/{team.league}/v1/teams")).get("data") or []:
                nick = plain(item.get("name", ""))
                out[nick] = min(int(item["id"]), out.get(nick, 1 << 30))     # old clubs share a name; today's came first
            return out

        ids = await self._kept(f"{team.league}_teams", 60, fetch)
        found = ids.get(plain(team.nick))
        if found is None:
            raise SportsError(f"balldontlie.io doesn't list the {team.name}.")
        return str(found)

    async def _soccer_team(self, name: str) -> Optional[Team]:
        key = await self._key("football_data")
        if not key:
            return None

        async def fetch() -> List[Dict[str, Any]]:
            out: Dict[int, Dict[str, Any]] = {}
            for code in COMPETITIONS:
                for item in (await self._json(f"{FDO}/competitions/{code}/teams", None, {"X-Auth-Token": key})).get("teams") or []:
                    out[item["id"]] = {"id": item["id"], "name": item.get("name", ""), "short": item.get("shortName") or ""}
            return list(out.values())

        wanted = re.sub(r"\b(?:fc|cf|afc|ac|sc|soccer|football|club)\b", " ", plain(name)).split()
        found = []
        for item in await self._kept("soccer_teams", 30, fetch):
            names = [re.sub(r"\b(?:fc|cf|afc|ac|sc|club)\b", " ", plain(n)).split() for n in (item["name"], item["short"])]
            if wanted and wanted in names:
                return self._soccer(item)
            if wanted and any(set(wanted) <= set(n) for n in names):
                found.append(item)
        return self._soccer(found[0]) if len(found) == 1 else None

    @staticmethod
    def _soccer(item: Dict[str, Any]) -> Team:
        name = _clean(item["short"] or item["name"])
        return Team(f"soccer:{item['id']}", "soccer", name, name, str(item["id"]))

    async def can_score(self, team: Team) -> str:
        """"" when there's a source for this team's scores, else why not."""
        if team.league in ("mlb", "nhl", "nfl"):
            return ""
        if team.league in ("nba", "wnba"):
            return "" if await self._key("balldontlie") else (
                f"{LEAGUES[team.league]} scores need a free balldontlie.io key (the You page says how). Until then I look "
                "them up on the web when you ask.")
        if team.league == "soccer":
            return "" if await self._key("football_data") else "Soccer scores need your football-data.org key back."
        return "There's no free live feed for this one, so I look it up on the web when you ask."

    async def _fetch(self, team: Team) -> List[Dict[str, Any]]:
        now = self.now()
        first, last = (now - PAST).date().isoformat(), (now + AHEAD).date().isoformat()
        if team.league == "mlb":
            return read_mlb(await self._json(MLB, {"sportId": 1, "teamId": team.ref, "startDate": first, "endDate": last,
                                                   "hydrate": "linescore"}))
        if team.league == "nhl":
            games = read_nhl(await self._json(f"{NHL}/club-schedule-season/{team.ref}/now"))
            soon = [g for g in games if g["start"] and timedelta(0) <= now - _when(g["start"]) < LONGEST_GAME
                    and g["state"] != "final"]
            if soon:                                   # the clock and the score to the minute are in the day's scores
                today = {g["id"]: g for g in read_nhl(await self._json(f"{NHL}/score/now"))}
                games = [today.get(g["id"], g) for g in games]
            return games
        if team.league == "nfl" and not await self._key("balldontlie"):
            return [g for g in await self._nfl() if team.ref in (g["home_ref"], g["away_ref"])]
        if team.league in ("nfl", "nba", "wnba"):
            number = await self._bdl_id(team)
            params: Dict[str, Any] = {"team_ids[]": number, "per_page": 100}
            if team.league == "nfl":
                params["seasons[]"] = now.year if now.month >= 4 else now.year - 1
            else:
                params.update(start_date=first, end_date=last)
            games = read_bdl(team.league, await self._bdl(f"/{team.league}/v1/games", params))
            for item in games:                         # back to the league's own names, so every source reads the same
                for side in ("home", "away"):
                    if item[side + "_ref"] == number:
                        item[side + "_ref"] = team.ref
            return games
        if team.league == "soccer":
            return read_soccer(await self._json(f"{FDO}/teams/{team.ref}/matches", {"dateFrom": first, "dateTo": last},
                                                {"X-Auth-Token": await self._key("football_data")}))
        raise SportsError("There's no free live feed for this one.")

    async def _nfl(self) -> List[Dict[str, Any]]:
        """nflverse's file, kept on disk and only downloaded again when it has changed."""
        path, mark = self.folder / "nfl_games.csv", self.folder / "nfl_games.etag"

        def kept() -> Tuple[str, str, float]:
            try:
                return (path.read_text(encoding="utf-8"), mark.read_text(encoding="utf-8").strip() if mark.exists() else "",
                        time.time() - max(path.stat().st_mtime, mark.stat().st_mtime if mark.exists() else 0))
            except OSError:
                return "", "", 1e9

        text, tag, age = await asyncio.to_thread(kept)
        if age > FILE_EVERY:
            try:
                reply = await self._request(NFL, headers={"If-None-Match": tag} if text and tag else None)
                if reply.status_code == 200 and reply.text.startswith("game_id,"):
                    text, tag = reply.text, reply.headers.get("etag", "")
                elif reply.status_code != 304:
                    raise SportsError(f"The NFL schedule isn't available just now ({reply.status_code}).")

                def write() -> None:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    if reply.status_code == 200:
                        path.write_bytes(text.encode("utf-8"))
                    mark.write_text(tag, encoding="utf-8")

                await asyncio.to_thread(write)
            except SportsError:
                if not text:
                    raise
                logger.info("using the NFL file from %.0f minutes ago", age / 60)
        return await asyncio.to_thread(read_nfl, text, self.now())

    def _fresh_for(self, games: List[Dict[str, Any]]) -> float:
        """How long what we have is good for: a minute while a game's on, hours when nothing is."""
        now = self.now()
        for item in games:
            start = _when(item["start"])
            if start is None or item["state"] in ("final", "off"):
                continue
            if item["state"] == "live" or timedelta(minutes=-2) <= now - start < LONGEST_GAME:
                # nflverse's file only gains the score at the end: no use asking every minute.
                return LIVE_EVERY if item["scores_live"] else FILE_EVERY / 2
        starts = [(_when(g["start"]) - now).total_seconds() for g in games if g["state"] == "scheduled" and g["start"]]
        ahead = [s for s in starts if s > 0]
        return min([QUIET_EVERY, *(max(30.0, s) for s in ahead)])

    async def games(self, team: Team, fresh: bool = False) -> Dict[str, Any]:
        """This team's games, from the service or from a moment ago."""
        lock = self._locks.setdefault(team.key, asyncio.Lock())
        async with lock:
            held = self._seen.get(team.key)
            most = min(45.0, self._fresh_for(held["games"])) if held and fresh else self._fresh_for(held["games"]) if held else 0
            if held and not held["problem"] and time.monotonic() - held["at"] < most:
                return held
            if held and held["problem"] and time.monotonic() - held["at"] < 45:
                return held
            try:
                games = await self._fetch(team)
                held = {"at": time.monotonic(), "when": self.now(), "games": games, "problem": ""}
            except SportsError as exc:
                held = {"at": time.monotonic(), "when": held["when"] if held else None,
                        "games": held["games"] if held else [], "problem": str(exc)}
            except Exception as exc:
                logger.warning("couldn't read %s's games", team.key, exc_info=True)
                held = {"at": time.monotonic(), "when": held["when"] if held else None,
                        "games": held["games"] if held else [],
                        "problem": f"The scores came back in a shape I can't read ({type(exc).__name__})."}
            self._seen[team.key] = held
            return held

    async def summary(self, team: Team, fresh: bool = False) -> Dict[str, Any]:
        """Everything a card needs about one team."""
        out: Dict[str, Any] = {"key": team.key, "name": team.name, "nick": team.nick, "league": team.league,
                               "league_name": LEAGUES.get(team.league, ""), "ball": BALL.get(team.league, ""),
                               "live": None, "last": None, "next": None, "problem": "", "no_feed": "", "credit": ""}
        out["no_feed"] = await self.can_score(team)
        if out["no_feed"]:
            return out
        held = await self.games(team, fresh)
        now = self.now()
        for kind, item in pick(held["games"], now).items():
            if item is not None:
                us, ours, them, theirs, at_home = mine(item, team.ref)
                out[kind] = {"says": say_game(item, team.ref, now), "us": us, "ours": ours, "them": them, "theirs": theirs,
                             "at_home": at_home, "detail": item["detail"], "start": item["start"], "state": item["state"],
                             "scores_live": item["scores_live"]}
        if out["last"] and now - _when(out["last"]["start"]) > timedelta(days=12) and team.league != "nfl":
            out["last"] = None
        credit = "balldontlie.io" if team.league == "nfl" and await self._key("balldontlie") else CREDIT.get(team.league, "")
        out.update(problem=held["problem"], credit=credit)
        return out

    async def overview(self, fresh: bool = False) -> Dict[str, Any]:
        teams = await self.teams()
        listed = await asyncio.gather(*(self.summary(t, fresh) for t in teams))
        return {"teams": list(listed), "alerts": await self.alerts(), "keys": await self.keys()}

    # -- the morning ------------------------------------------------------------------------
    async def morning_lines(self) -> List[str]:
        """Last night's results and today's games, for the morning brief."""
        now, lines = self.now(), []
        today = now.astimezone().date()
        for summary in await asyncio.gather(*(self.summary(t) for t in await self.teams())):
            for kind in ("live", "last", "next"):
                item = summary[kind]
                if item is None:
                    continue
                day = _when(item["start"]).astimezone().date()
                if kind == "live" or (kind == "last" and today - day <= timedelta(days=1)) or (kind == "next" and day == today):
                    lines.append(f"{summary['ball']} {item['says']}")
        return list(dict.fromkeys(lines))[:8]

    # -- watching ------------------------------------------------------------------------------
    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="sports")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        if self._http is not None and self._own_http:
            await self._http.aclose()
            self._http = None

    async def _loop(self) -> None:
        await asyncio.sleep(20)
        while True:
            try:
                await self.look()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("looking at the scores failed")
            await asyncio.sleep(TICK)

    async def look(self) -> int:
        """One look at the followed teams: only asks a service when it's due. Returns alerts sent."""
        teams = [t for t in await self.teams() if not await self.can_score(t)]
        if not teams:
            return 0
        level = await self.alerts()
        seen = dict(await self.store.get(SEEN, {}) or {})
        now, sent, moved, told = self.now(), 0, False, set()
        for team in teams:
            held = await self.games(team)
            for item in held["games"]:
                start = _when(item["start"])
                if start is None or not timedelta(hours=-18) < now - start < timedelta(hours=18) or item["id"] in told:
                    continue
                told.add(item["id"])                   # two followed teams playing each other: told once
                old = seen.get(item["id"])
                kept = {k: item[k] for k in ("state", "home_score", "away_score", "detail", "start")}
                if old is not None and all(old.get(k) == kept[k] for k in kept):
                    continue
                if old is not None and old.get("state") == "final" and item["state"] != "final":
                    continue                           # a service catching up with itself
                alert = changes(old, item, team.ref, level, now)
                seen[item["id"]] = kept
                moved = True
                if alert is not None and self.notifications is not None:
                    await self.notifications.create(title=alert[0], body=alert[1], priority="normal", source="sports")
                    sent += 1
        if moved:
            recent = {k: v for k, v in seen.items() if (_when(v.get("start")) or now) > now - timedelta(days=3)}
            await self.store.set(SEEN, recent, actor="sports")
            self._changed()
        return sent
