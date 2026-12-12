"""The teams JARVIS knows by name (2.0.3), and working out which one is meant: "the Yankees", "Chicago
football", "the Niners", "Giants" (two of them, so it asks, or goes by who's playing)."""
from __future__ import annotations

import re
import unicodedata
from typing import Dict, List, NamedTuple, Tuple


class Team(NamedTuple):
    key: str            # "nfl:CHI"
    league: str
    name: str           # "Chicago Bears"
    nick: str           # "Bears"
    ref: str            # what the league's own data calls it

    @property
    def city(self) -> str:
        return self.name[:-len(self.nick)].strip() if self.name.endswith(self.nick) else ""


LEAGUES: Dict[str, str] = {"nfl": "NFL", "nba": "NBA", "mlb": "MLB", "nhl": "NHL", "wnba": "WNBA", "soccer": "soccer",
                           "other": ""}
BALL: Dict[str, str] = {"nfl": "🏈", "nba": "🏀", "wnba": "🏀", "mlb": "⚾", "nhl": "🏒", "soccer": "⚽", "other": "🏅"}

# league: "ref|city|nickname"
_RAW: Dict[str, str] = {
    "nfl": "ARI|Arizona|Cardinals,ATL|Atlanta|Falcons,BAL|Baltimore|Ravens,BUF|Buffalo|Bills,CAR|Carolina|Panthers,"
           "CHI|Chicago|Bears,CIN|Cincinnati|Bengals,CLE|Cleveland|Browns,DAL|Dallas|Cowboys,DEN|Denver|Broncos,"
           "DET|Detroit|Lions,GB|Green Bay|Packers,HOU|Houston|Texans,IND|Indianapolis|Colts,"
           "JAX|Jacksonville|Jaguars,KC|Kansas City|Chiefs,LA|Los Angeles|Rams,LAC|Los Angeles|Chargers,"
           "LV|Las Vegas|Raiders,MIA|Miami|Dolphins,MIN|Minnesota|Vikings,NE|New England|Patriots,"
           "NO|New Orleans|Saints,NYG|New York|Giants,NYJ|New York|Jets,PHI|Philadelphia|Eagles,"
           "PIT|Pittsburgh|Steelers,SEA|Seattle|Seahawks,SF|San Francisco|49ers,TB|Tampa Bay|Buccaneers,"
           "TEN|Tennessee|Titans,WAS|Washington|Commanders",
    "nba": "ATL|Atlanta|Hawks,BOS|Boston|Celtics,BKN|Brooklyn|Nets,CHA|Charlotte|Hornets,CHI|Chicago|Bulls,"
           "CLE|Cleveland|Cavaliers,DAL|Dallas|Mavericks,DEN|Denver|Nuggets,DET|Detroit|Pistons,"
           "GSW|Golden State|Warriors,HOU|Houston|Rockets,IND|Indiana|Pacers,LAC|LA|Clippers,LAL|Los Angeles|Lakers,"
           "MEM|Memphis|Grizzlies,MIA|Miami|Heat,MIL|Milwaukee|Bucks,MIN|Minnesota|Timberwolves,"
           "NOP|New Orleans|Pelicans,NYK|New York|Knicks,OKC|Oklahoma City|Thunder,ORL|Orlando|Magic,"
           "PHI|Philadelphia|76ers,PHX|Phoenix|Suns,POR|Portland|Trail Blazers,SAC|Sacramento|Kings,"
           "SAS|San Antonio|Spurs,TOR|Toronto|Raptors,UTA|Utah|Jazz,WAS|Washington|Wizards",
    "wnba": "ATL|Atlanta|Dream,CHI|Chicago|Sky,CON|Connecticut|Sun,DAL|Dallas|Wings,GSV|Golden State|Valkyries,"
            "IND|Indiana|Fever,LVA|Las Vegas|Aces,LAS|Los Angeles|Sparks,MIN|Minnesota|Lynx,NYL|New York|Liberty,"
            "PHX|Phoenix|Mercury,POR|Portland|Fire,SEA|Seattle|Storm,TOR|Toronto|Tempo,WAS|Washington|Mystics",
    "mlb": "109|Arizona|Diamondbacks,133||Athletics,144|Atlanta|Braves,110|Baltimore|Orioles,111|Boston|Red Sox,"
           "112|Chicago|Cubs,145|Chicago|White Sox,113|Cincinnati|Reds,114|Cleveland|Guardians,115|Colorado|Rockies,"
           "116|Detroit|Tigers,117|Houston|Astros,118|Kansas City|Royals,108|Los Angeles|Angels,"
           "119|Los Angeles|Dodgers,146|Miami|Marlins,158|Milwaukee|Brewers,142|Minnesota|Twins,121|New York|Mets,"
           "147|New York|Yankees,143|Philadelphia|Phillies,134|Pittsburgh|Pirates,135|San Diego|Padres,"
           "137|San Francisco|Giants,136|Seattle|Mariners,138|St. Louis|Cardinals,139|Tampa Bay|Rays,"
           "140|Texas|Rangers,141|Toronto|Blue Jays,120|Washington|Nationals",
    "nhl": "ANA|Anaheim|Ducks,BOS|Boston|Bruins,BUF|Buffalo|Sabres,CGY|Calgary|Flames,CAR|Carolina|Hurricanes,"
           "CHI|Chicago|Blackhawks,COL|Colorado|Avalanche,CBJ|Columbus|Blue Jackets,DAL|Dallas|Stars,"
           "DET|Detroit|Red Wings,EDM|Edmonton|Oilers,FLA|Florida|Panthers,LAK|Los Angeles|Kings,MIN|Minnesota|Wild,"
           "MTL|Montreal|Canadiens,NSH|Nashville|Predators,NJD|New Jersey|Devils,NYI|New York|Islanders,"
           "NYR|New York|Rangers,OTT|Ottawa|Senators,PHI|Philadelphia|Flyers,PIT|Pittsburgh|Penguins,"
           "SJS|San Jose|Sharks,SEA|Seattle|Kraken,STL|St. Louis|Blues,TBL|Tampa Bay|Lightning,"
           "TOR|Toronto|Maple Leafs,UTA|Utah|Mammoth,VAN|Vancouver|Canucks,VGK|Vegas|Golden Knights,"
           "WSH|Washington|Capitals,WPG|Winnipeg|Jets",
}


def _build() -> List[Team]:
    out = []
    for league, raw in _RAW.items():
        for item in raw.split(","):
            ref, city, nick = item.split("|")
            out.append(Team(f"{league}:{ref}", league, f"{city} {nick}".strip(), nick, ref))
    return out


TEAMS: List[Team] = _build()
BY_KEY: Dict[str, Team] = {t.key: t for t in TEAMS}

# What people call them. Two keys where the name really is shared.
_ALSO: Dict[str, Tuple[str, ...]] = {
    "niners": ("nfl:SF",), "san fran": ("nfl:SF",), "pats": ("nfl:NE",), "philly eagles": ("nfl:PHI",),
    "fins": ("nfl:MIA",), "jags": ("nfl:JAX",), "vikes": ("nfl:MIN",), "bucs": ("nfl:TB",), "hawks": ("nba:ATL",),
    "pack": ("nfl:GB",), "gmen": ("nfl:NYG",), "g men": ("nfl:NYG",), "da bears": ("nfl:CHI",),
    "sixers": ("nba:PHI",), "cavs": ("nba:CLE",), "mavs": ("nba:DAL",), "wolves": ("nba:MIN",), "dubs": ("nba:GSW",),
    "blazers": ("nba:POR",), "okc": ("nba:OKC",), "grizz": ("nba:MEM",), "la lakers": ("nba:LAL",),
    "los angeles clippers": ("nba:LAC",), "cs": ("nba:BOS",),
    "yanks": ("mlb:147",), "dbacks": ("mlb:109",), "d backs": ("mlb:109",), "as": ("mlb:133",), "jays": ("mlb:141",),
    "nats": ("mlb:120",), "phils": ("mlb:143",), "os": ("mlb:110",), "sox": ("mlb:111", "mlb:145"),
    "halos": ("mlb:108",), "oakland athletics": ("mlb:133",), "cards": ("mlb:138", "nfl:ARI"),
    "habs": ("nhl:MTL",), "leafs": ("nhl:TOR",), "canes": ("nhl:CAR",), "caps": ("nhl:WSH",), "preds": ("nhl:NSH",),
    "bolts": ("nhl:TBL",), "avs": ("nhl:COL",), "pens": ("nhl:PIT",), "isles": ("nhl:NYI",), "nucks": ("nhl:VAN",),
    "sens": ("nhl:OTT",), "knights": ("nhl:VGK",), "vegas golden knights": ("nhl:VGK",), "vgk": ("nhl:VGK",),
    "las vegas golden knights": ("nhl:VGK",),
}

_LEAGUE_WORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (r"\bwnba\b|\bwomen'?s\s+basketball\b", ("wnba",)), (r"\bnfl\b|\b(?:american\s+)?football\b", ("nfl",)),
    (r"\bnba\b|\bbasketball\b", ("nba",)), (r"\bmlb\b|\bbaseball\b", ("mlb",)), (r"\bnhl\b|\bhockey\b", ("nhl",)),
    (r"\bsoccer\b|\bfc\b|\bpremier\s+league\b", ("soccer",)),
)
_COLLEGE = re.compile(r"\b(?:state|college|university|ncaa|tech|a&m|crimson\s+tide|buckeyes|bulldogs|wolverines)\b", re.I)


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    text = re.sub(r"['’.]", "", text.replace("’", "'"))
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text).split())


def _names() -> Dict[str, Tuple[str, ...]]:
    out: Dict[str, List[str]] = {}
    for team in TEAMS:
        for name in {plain(team.name), plain(team.nick), plain(team.name.replace("Los Angeles", "LA"))}:
            out.setdefault(name, []).append(team.key)
    for name, keys in _ALSO.items():
        out.setdefault(name, []).extend(k for k in keys if k not in out.get(name, []))
    return {name: tuple(keys) for name, keys in out.items()}


_BY_NAME = _names()


def resolve(words: str) -> List[Team]:
    """The teams these words could mean: one when it's clear, several when it isn't, none when it isn't a team."""
    said = re.sub(r"\b(?:the|my|our|team|teams|game|games|match)\b", " ", " " + (words or "").lower() + " ")
    leagues: Tuple[str, ...] = ()
    for pattern, which in _LEAGUE_WORDS:
        if re.search(pattern, said, re.I):
            leagues = which
            said = re.sub(pattern, " ", said, flags=re.I)
            break
    name = plain(said)
    if not name:
        return []
    found = [BY_KEY[k] for k in _BY_NAME.get(name, ())]
    if not found and leagues and not _COLLEGE.search(said):
        # "Chicago football": the city will do when the sport's said. A city alone could be anyone.
        found = [t for t in TEAMS if plain(t.city) == name or (name in ("la", "los angeles") and t.city in ("LA", "Los Angeles"))]
    if leagues:
        found = [t for t in found if t.league in leagues]
    return found


def split_names(text: str) -> List[str]:
    """"the Bears, Cubs and the Bulls" -> three names."""
    parts = re.split(r"\s*(?:,|;|\n|\band\b|&|\+|\bplus\b|\balso\b)\s*", " ".join((text or "").split()), flags=re.I)
    out = []
    for part in parts:
        part = re.sub(r"^(?:i\s+(?:like|love|follow|support|watch|root\s+for)|i'?m\s+an?|mostly|mainly|probably|just|"
                      r"maybe|definitely|it'?s|the|my|our|a|an|big|huge)\s+", "", part.strip(" .!"), flags=re.I)
        part = re.sub(r"^(?:the|a|an|big|huge)\s+", "", part, flags=re.I)
        part = re.sub(r"\s+fan$", "", part, flags=re.I).strip()
        if 2 <= len(part) <= 50:
            out.append(part)
    return out
