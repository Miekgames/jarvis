"""The owner's teams (2.0.3) -- tools and phrases. The scores are services/sports.py.

  "follow the Yankees"   "my favourite teams are the Bears, the Cubs and the Bulls"   "unfollow the Cubs"
  "how are my teams doing?"   "any games tonight?"   "what's the score of the Yankees game?"
  "did the Bears win?"   "when do the Bears play next?"
  "only tell me final scores"   "stop score alerts"   "tell me every score"

A question about a team with no score feed is left alone, so it's looked up on the web as before.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ...services.sports import ALERTS, SportsError, WhichTeam, _when
from ...services.sports_teams import LEAGUES, Team, resolve, split_names
from .registry import ToolRegistry, fail, ok

_TEAM = r"(?:the\s+)?(?P<team>[\w0-9][\w0-9 .&'-]{1,40}?)"
_MINE = re.compile(
    r"(?:(?:how|what)(?:'s|\s+is|\s+are|\s+did|\s+have)?\s+(?:all\s+)?(?:my|our)\s+teams?(?:'s|')?\s*(?:doing|do|done|scores?|up\s+to|playing)?"
    r"(?:\s+(?:today|tonight|yesterday|last\s+night|this\s+week(?:end)?|right\s+now))?"
    r"|(?:check|show(?:\s+me)?|open|give\s+me|get)\s+(?:me\s+)?(?:my|our)\s+teams?(?:'s|')?(?:\s+scores?)?"
    r"|(?:any|what(?:'s|\s+are)\s+the|give\s+me\s+the|show\s+me\s+the|check\s+the)\s+scores?(?:\s+(?:today|tonight|yet|now))?"
    r"|(?:any|are\s+there\s+any)\s+games?\s+(?:on\s+)?(?:today|tonight|now|this\s+week(?:end)?)"
    r"|(?:are|is|do|did)\s+(?:any\s+of\s+)?(?:my|our)\s+teams?\s+(?:play(?:ing)?|win(?:ning)?)(?:\s+(?:today|tonight|yesterday|last\s+night|now))?"
    r"|(?:which|what)\s+teams?\s+(?:do|am)\s+i\s+follow(?:ing)?)", re.I)
_WHEN = r"(?:\s+(?:today|tonight|yesterday|last\s+night|now|right\s+now|this\s+(?:morning|afternoon|evening|week|weekend)|" \
        r"on\s+(?:mon|tues|wednes|thurs|fri|satur|sun)day))?"
# These words only make sense about a team ("win", "score", "play").
_ABOUT = tuple(re.compile(p + r"\??", re.I) for p in (
    r"(?:what(?:'s|\s+is|\s+was)|check|give\s+me|tell\s+me|get)\s+(?:the\s+)?score\s+(?:of|in|for|on)\s+" + _TEAM
    + r"(?:\s+(?:game|match))?" + _WHEN,
    r"(?:what(?:'s|\s+is|\s+was)|check|give\s+me|tell\s+me|get)\s+" + _TEAM + r"\s+score" + _WHEN,
    _TEAM + r"\s+(?:score|game\s+score)" + _WHEN,
    r"(?:did|have)\s+" + _TEAM + r"\s+(?:win|won|lose|lost)" + _WHEN,
    r"how\s+did\s+" + _TEAM + r"\s+(?:do|get\s+on)" + _WHEN,
    r"(?:is|are)\s+" + _TEAM + r"\s+(?:winning|losing|playing)" + _WHEN,
    r"when\s+(?:do|does|are|is)\s+" + _TEAM + r"\s+(?:play(?:ing)?|on)(?:\s+(?:next|again))?",
    r"when(?:'s|\s+is)\s+(?:the\s+)?(?:next\s+)?" + _TEAM + r"(?:'s?)?\s+(?:next\s+)?(?:game|match)",
    r"who\s+(?:do|does|are|is)\s+" + _TEAM + r"\s+play(?:ing)?(?:\s+(?:next|today|tonight))?",
    r"(?:do|does)\s+" + _TEAM + r"\s+play" + _WHEN,
))
# "How are the Heat doing?" could be the weather: only for a team they follow, or one that can't be anything else.
_DOING = re.compile(r"how(?:'s|\s+is|\s+are|'re)\s+" + _TEAM + r"\s+(?:doing|getting\s+on|looking)" + _WHEN + r"\??", re.I)
_COMMON = {"heat", "storm", "sun", "suns", "sky", "fire", "dream", "wild", "magic", "jazz", "thunder", "stars", "kings", "flames",
           "lightning", "wings", "fever", "liberty", "mercury", "blues", "cs", "as", "os", "pack", "cards", "hawks", "nets",
           "rockets", "spurs", "bucks", "angels", "saints", "giants", "jets", "ducks", "sharks", "lions", "bears",
           "tigers", "dolphins", "eagles", "ravens", "penguins", "rays", "twins", "reds", "browns", "bills", "chiefs",
           "rangers", "pirates", "knights", "wolves", "rams", "colts", "texans", "titans", "royals", "devils", "senators",
           "capitals", "caps", "warriors", "nuggets", "pistons", "athletics", "tempo", "aces", "sparks", "lynx"}
_FOLLOW = re.compile(
    r"(?:(?:please\s+)?(?:follow|track|keep\s+(?:an\s+eye\s+on|up\s+with)|keep\s+track\s+of)\s+(?P<a>.{2,120}?)(?:\s+for\s+me)?"
    r"|add\s+(?P<b>.{2,120}?)\s+to\s+(?:my|our)\s+(?:favou?rite\s+)?teams"
    r"|(?:my|our)\s+(?:favou?rite\s+)(?:(?:\w+\s+)?teams?)\s+(?:is|are)\s+(?P<c>.{2,160}?)"
    r"|i(?:'m|\s+am)\s+an?\s+(?:(?:big|huge|massive|die-?hard|lifelong)\s+)?(?P<d>.{2,40}?)\s+(?:fan|supporter))", re.I)
_UNFOLLOW = re.compile(r"(?:unfollow|stop\s+(?:following|tracking))\s+(?P<a>.{2,60}?)"
                       r"|(?:remove|take|drop|delete)\s+(?P<b>.{2,60}?)\s+(?:from|off)\s+(?:my|our)\s+teams", re.I)
_ALERTS: Tuple[Tuple[str, "re.Pattern"], ...] = (
    ("off", re.compile(r"(?:stop|turn\s+off|no\s+more|don'?t\s+send(?:\s+me)?|disable|mute)\s+(?:the\s+|any\s+|my\s+)?"
                       r"(?:score|scores|game|sports?|team)\s*(?:alerts|notifications|updates|scores)?", re.I)),
    ("final", re.compile(r"(?:only|just)\s+(?:tell|send|give|notify)\s+me\s+(?:about\s+|the\s+|of\s+)?(?:the\s+)?final\s+scores?"
                         r"|(?:final\s+scores?\s+only|only\s+final\s+scores?)", re.I)),
    ("scores", re.compile(r"(?:tell|send|give|notify|text)\s+me\s+(?:about\s+|of\s+)?(?:every|each|all)\s+(?:the\s+)?(?:scores?|goals?|runs?)"
                          r"|(?:turn\s+on|start|enable)\s+(?:the\s+|my\s+)?(?:live\s+)?(?:score|game|sports?)\s+(?:alerts|notifications|updates)"
                          r"|(?:tell|text|notify)\s+me\s+when\s+(?:my\s+teams?|they)\s+scores?", re.I)),
)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?(?:jarvis[,:]?\s+)?(?:(?:ok(?:ay)?|so|and|also|now)[,]?\s+)*", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?)+", "", said, flags=re.I)
    return re.sub(r"[\s?.!]*(?:,?\s*(?:please|jarvis|thanks))*[\s?.!]*$", "", said, flags=re.I)


def _is_team(words: str) -> List[Team]:
    """Either side of "Bears v Lions", or the one named."""
    for side in re.split(r"\s+(?:v|vs|versus|against|at|and)\.?\s+", words, flags=re.I):
        found = resolve(side)
        if found:
            return found
    return []


def sports_said(message: str, followed: Tuple[str, ...] = (), feeds: Tuple[str, ...] = ("mlb", "nhl", "nfl")
                ) -> Optional[Tuple[str, Dict[str, Any]]]:
    """`followed` is the keys of their teams; `feeds` the leagues there are scores for."""
    said = _said(message)
    if not said or len(said) > 220:
        return None
    for level, pattern in _ALERTS:
        if pattern.fullmatch(said):
            return "score_alerts", {"level": level}
    found = _UNFOLLOW.fullmatch(said)
    if found:
        name = found.group("a") or found.group("b")
        return ("follow_team", {"team": name, "follow": False}) if resolve(name) or found.group("b") or followed else None
    found = _FOLLOW.fullmatch(said)
    if found:
        names = split_names(next(g for g in found.groups() if g))
        # "Follow the recipe" isn't a team; "my favourite teams are ..." always is.
        if names and (found.group("c") or found.group("b") or any(resolve(n) for n in names)):
            return "follow_team", {"team": ", ".join(names)}
        return None
    if _MINE.fullmatch(said):
        # "Any scores?" with no teams followed is a question for the web.
        return ("team_scores", {}) if followed or re.search(r"\b(?:my|our)\b", said, re.I) else None
    for pattern in (*_ABOUT, _DOING):
        found = pattern.fullmatch(said)
        if not found:
            continue
        teams = _is_team(found.group("team"))
        theirs = [t for t in teams if t.key in followed]
        if pattern is _DOING and not theirs and re.sub(r"^the\s+", "", found.group("team").lower()) in _COMMON:
            return None
        if any(t.league in feeds for t in theirs or teams):
            return "team_scores", {"team": found.group("team").strip()}
        return None
    return None


async def sports_match(message: str, service) -> Optional[Tuple[str, Dict[str, Any]]]:
    if service is None:
        return None
    teams = await service.teams()
    keys = {k["service"]: k["set"] for k in await service.keys()} if len(message or "") <= 260 else {}
    feeds = ("mlb", "nhl", "nfl", *(("nba", "wnba") if keys.get("balldontlie") else ()),
             *(("soccer",) if keys.get("football_data") else ()))
    found = sports_said(message, tuple(t.key for t in teams), feeds)
    if found is None and keys.get("football_data"):
        for pattern in (*_ABOUT, _DOING):                 # "did Arsenal win?": a soccer team they follow
            hit = pattern.fullmatch(_said(message))
            if hit and any(t.league == "soccer" for t in await service.meant(hit.group("team"))):
                return "team_scores", {"team": hit.group("team").strip()}
    return found


def _lines(summary: Dict[str, Any]) -> List[str]:
    out = [summary[kind]["says"] for kind in ("live", "last", "next") if summary[kind]]
    live = summary["live"]
    if live and not live["scores_live"]:
        out[0] += " I get NFL scores when the game ends; a free key (the You page says how) gets them live."
    return out


def register(registry: ToolRegistry) -> None:

    def _service(ctx):
        service = ctx.get("sports")
        if service is None:
            raise SportsError("Scores aren't available here.")
        return service

    @registry.add(
        "team_scores",
        "Live scores, the last result and the next game for one sports team, or for every team the owner follows "
        "('how are my teams doing', 'did the Bears win', 'when do the Yankees play next'). Real scores from the "
        "leagues: never guess one.",
        {"type": "object", "properties": {
            "team": {"type": "string", "description": "The team; empty for all the teams they follow"},
        }},
        category="sports team score scores game win won play next live nfl nba mlb nhl football baseball hockey basketball",
        timeout=60.0,
    )
    async def team_scores(ctx, team: str = ""):
        try:
            service = _service(ctx)
            if not team.strip():
                teams = await service.teams()
                if not teams:
                    return ok({"teams": []}, "You aren't following any teams yet. Say “follow the Yankees”, or “get to "
                                             "know me” and I'll ask.")
            else:
                teams = []
                for side in re.split(r"\s+(?:v|vs|versus|against)\.?\s+", team, flags=re.I):
                    teams = await service.meant(side)
                    if teams:
                        break
                if not teams:
                    return fail(f"I don't know a team called “{team}” that I can get scores for.")
        except SportsError as exc:
            return fail(str(exc))
        summaries = [s for s in await asyncio.gather(*(service.summary(t, fresh=True) for t in teams[:20]))]
        if team.strip() and len(summaries) > 1:
            # "Did the Giants win?": the one with a game nearest to now.
            now = datetime.now(timezone.utc)

            def nearest(s: Dict[str, Any]) -> timedelta:
                gaps = [abs(now - _when(s[k]["start"])) for k in ("live", "last", "next") if s[k]]
                return min(gaps, default=timedelta(days=9999))

            summaries = [min(summaries, key=nearest)]
        blocks, credits, quiet = [], [], []
        for item in summaries:
            lines = _lines(item)
            if item["no_feed"]:
                quiet.append((item["name"], item["no_feed"]))
                continue
            if item["problem"]:
                lines.append(item["problem"] + (" That's from a little while ago." if lines else ""))
            if not lines:
                lines = [f"No {item['league_name']} games for the {item['name']} in the last few days or the next month."]
            blocks.append(f"{item['ball']} " + " ".join(lines))
            if item["credit"] and item["credit"] not in credits:
                credits.append(item["credit"])
        for reason in dict.fromkeys(r for _, r in quiet):
            blocks.append(", ".join(n for n, r in quiet if r == reason) + f": {reason}")
        if not blocks:
            return fail("I couldn't get any scores just now.")
        source = f"\n\nScores from {' and '.join(credits)}." if credits else ""
        return ok({"teams": [{k: s[k] for k in ("name", "league", "live", "last", "next", "problem")} for s in summaries]},
                  "\n\n".join(blocks) + source)

    @registry.add(
        "follow_team",
        "Follow (or stop following) the owner's favourite sports teams: their scores, alerts and games in the morning "
        "brief ('follow the Yankees', 'my favourite teams are the Bears and the Cubs', 'unfollow the Cubs').",
        {"type": "object", "properties": {
            "team": {"type": "string", "description": "The team, or several separated by commas"},
            "follow": {"type": "boolean", "description": "False to stop following"},
        }, "required": ["team"]},
        category="sports team follow favourite favorite unfollow fan",
        timeout=60.0,
    )
    async def follow_team(ctx, team: str, follow: bool = True):
        try:
            service = _service(ctx)
            if not follow:
                gone = await service.unfollow(team)
                return ok({"team": gone.name}, f"You're not following the {gone.name} any more.")
            added, unsure, notes = [], [], []
            for name in split_names(team):
                try:
                    got = await service.follow(name)
                    added.append(got)
                    why = await service.can_score(got)
                    if why and why not in notes:
                        notes.append(why)
                except WhichTeam as exc:
                    unsure.append(f"“{name}”: {exc}")
        except SportsError as exc:
            return fail(str(exc))
        if not added and not unsure:
            return fail("Which team?")
        level = await service.alerts()
        says = ""
        if added:
            names = [("the " if t.league not in ("soccer", "other") else "") + t.name for t in added]
            says = "Following " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]) + ". "
            if any([not await service.can_score(t) for t in added]):
                says += (f"I'll tell you {ALERTS[level]}, and put results and today's games in your morning brief."
                         + (" Say “tell me every score” to hear as it happens." if level == "final" else "")
                         if level != "off" else "Results and today's games go in your morning brief; score alerts are off.")
            says = says.strip() + "".join(f"\n\n{n}" for n in notes)
        if unsure:
            says = (says + "\n\n" if says else "") + "\n".join(unsure) + " Say “follow the …” with its full name."
        return ok({"following": [t.name for t in added]}, says)

    @registry.add(
        "score_alerts",
        "How often to tell the owner about their teams: every score, only final scores, or not at all.",
        {"type": "object", "properties": {"level": {"type": "string", "enum": list(ALERTS)}}, "required": ["level"]},
        category="sports score alerts notifications final every off",
    )
    async def score_alerts(ctx, level: str):
        try:
            service = _service(ctx)
            await service.set_alerts(level)
            teams = await service.teams()
        except SportsError as exc:
            return fail(str(exc))
        says = {"scores": "I'll tell you when your teams' games start, at each score and when they end (half-time and the "
                          "end for basketball).",
                "final": "I'll only tell you the final scores.", "off": "Score alerts are off. You can still ask."}[level]
        return ok({"level": level}, says + ("" if teams or level == "off" else " You aren't following any teams yet: say "
                                                                              "“follow the Yankees”."))


__all__ = ["register", "sports_match", "sports_said", "LEAGUES"]
