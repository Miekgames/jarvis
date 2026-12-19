"""Show mode and study mode, asked for (2.5). services/show_mode.py and services/study.py do it.

  "show mode", "I'm showing someone"  /  "I'm done showing"
  "study mode for 45 minutes", "study biology for an hour with my lo-fi playlist"  /  "done studying"
  "my study playlist is Lo-fi Beats"
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_PERSON = (r"(?:friends?|family|mum|mom|mother|dad|father|parents?|brothers?|sisters?|teachers?|class(?:mates?)?|boss|team|guests?|cousins?|uncle|aunt|"
           r"grand(?:ma|pa|mother|father|parents)|girlfriend|boyfriend|wife|husband|kids?|sons?|daughters?|room\s*mates?|neighbou?rs?|people|guys|visitors?|coworkers?|colleagues?)")
_WHO = rf"(?:someone|somebody|people|everyone|everybody|them|him|her|(?:a|some|my|our|the|these)\s+(?:[\w'-]+\s+){{0,2}}{_PERSON})"
_SHOW = re.compile(
    r"(?:(?:turn\s+on|switch\s+on|start|activate|enter|go\s+(?:in)?to|use|switch\s+to)\s+)?(?:the\s+)?(?:show|demo|guest)\s+mode(?:\s+on)?"
    rf"|i(?:'m|\s+am)\s+(?:going\s+to\s+|about\s+to\s+|gonna\s+)?show(?:ing)?\s+(?:(?:you|jarvis|this)\s+(?:off\s+)?to\s+)?{_WHO}(?:\s+(?:you|jarvis|this|how\s+you\s+work))?"
    r"|i(?:'m|\s+am)\s+(?:going\s+to\s+|about\s+to\s+|gonna\s+)?show(?:ing)?\s+(?:you|jarvis)\s+off"
    r"|hide\s+(?:all\s+)?(?:my|the)\s+(?:private|personal)\s+(?:stuff|things|info(?:rmation)?|data)"
    r"|hide\s+my\s+stuff", re.I)
_SHOWN = re.compile(
    r"(?:i(?:'m|\s+am)\s+|we(?:'re|\s+are)\s+)?(?:all\s+)?(?:done|finished)\s+(?:with\s+)?show(?:ing)?(?:\s+(?:mode|you|jarvis|this|people|them|off|everyone|someone|somebody))?(?:\s+off)?"
    r"|(?:turn\s+off|switch\s+off|stop|end|exit|leave|quit|deactivate)\s+(?:the\s+)?(?:show|demo|guest)\s+mode|(?:show|demo|guest)\s+mode\s+off"
    r"|(?:show|bring\s+back|unhide)\s+my\s+(?:private\s+|personal\s+)?(?:stuff|things)(?:\s+(?:again|back))?", re.I)

_LONG = (r"(?:(?:the\s+next\s+)?(?P<n>\d+(?:\.\d+)?|an?|one|two|three|four|five|ten|fifteen|twenty|thirty|forty(?:[\s-]five)?|fifty|sixty|ninety|half\s+an)"
         r"[\s-]*(?P<u>minutes?|mins?|m|hours?|hrs?|h)(?P<half>\s+and\s+a\s+half)?)")
_WITH = r"(?:\s+(?:with|and\s+play|playing|to)\s+(?:my\s+|the\s+|some\s+)?(?P<list>[^,]{2,60}?)(?:\s+(?:playlist|music|on))?)?"
_ABOUT = r"(?P<about>[\w' &-]{2,40}?)"
_STUDY = re.compile(
    rf"(?:(?:turn\s+on|switch\s+on|start|activate|enter|go\s+(?:in)?to|begin|switch\s+to)\s+)?(?:the\s+|a\s+)?study(?:ing)?\s+(?:mode|session|time)(?:\s+on)?(?:\s+for\s+{_LONG})?{_WITH}"
    rf"|(?:start|begin)\s+(?:a\s+)?{_LONG.replace('?P<n>', '?P<n2>').replace('?P<u>', '?P<u2>').replace('?P<half>', '?P<half2>')}\s+study\s+(?:session|mode|timer){_WITH.replace('?P<list>', '?P<list2>')}"
    rf"|(?:i(?:'m|\s+am)\s+(?:going\s+to|gonna|about\s+to)\s+|i\s+(?:need|want|have)\s+to\s+|let(?:'?s|\s+me)\s+|help\s+me\s+)study(?:\s+(?:my\s+)?{_ABOUT})?\s+for\s+{_LONG.replace('?P<n>', '?P<n3>').replace('?P<u>', '?P<u3>').replace('?P<half>', '?P<half3>')}{_WITH.replace('?P<list>', '?P<list3>')}"
    rf"|study\s+(?:my\s+)?{_ABOUT.replace('?P<about>', '?P<about2>')}\s+for\s+{_LONG.replace('?P<n>', '?P<n4>').replace('?P<u>', '?P<u4>').replace('?P<half>', '?P<half4>')}{_WITH.replace('?P<list>', '?P<list4>')}"
    r"|(?:start|begin)\s+studying|(?:let'?s|help\s+me)\s+study|i(?:'m|\s+am)\s+(?:going\s+to|gonna|about\s+to)\s+study(?:\s+now)?", re.I)
_STUDIED = re.compile(
    r"(?:i(?:'m|\s+am)\s+)?(?:all\s+)?(?:done|finished)\s+(?:with\s+)?(?:studying|my\s+(?:studying|study\s+session)|study\s+mode)(?:\s+(?:now|for\s+(?:now|today|tonight)))?"
    r"|(?:stop|end|finish|quit|exit|leave|turn\s+off|switch\s+off|cancel)\s+(?:the\s+|my\s+)?(?:studying|study\s+(?:mode|session|time))|study\s+mode\s+off", re.I)
_LIST = re.compile(
    r"(?:my\s+)?study(?:ing)?\s+(?:playlist|music)\s+is\s+(?P<name>.{2,80})"
    r"|(?:use|play|put\s+on)\s+(?:my\s+|the\s+)?(?P<name2>.{2,80}?)(?:\s+playlist)?\s+(?:as\s+my\s+study(?:ing)?\s+(?:playlist|music)|(?:when(?:ever)?|while)\s+i(?:'m)?\s+study(?:ing)?|for\s+study(?:ing|\s+mode))"
    r"|(?:no|stop|don'?t\s+(?:play|use)(?:\s+(?:any|a|the))?)\s+(?:the\s+)?(?:music|playlist|study\s+(?:music|playlist))\s+(?:when\s+i(?:'m)?\s+study(?:ing)?|for\s+study(?:ing|\s+mode))(?P<none>)", re.I)
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30,
            "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "half an": 0.5}


def _plain(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?", "", said, flags=re.I)
    said = re.sub(r"^(?:(?:please|can\s+you|could\s+you|would\s+you)\s+)+|(?:,?\s+(?:please|jarvis|now))$", "", said, flags=re.I)
    return said


def _minutes(n: Optional[str], unit: Optional[str], half: Optional[str]) -> int:
    if not n or not unit:
        return 0
    word = re.sub(r"[\s-]+", " ", n.lower())
    count = float(_NUMBERS[word]) if word in _NUMBERS else float(word)
    return round((count + (0.5 if half else 0)) * (60 if unit.lower().startswith("h") else 1))


def _long(minutes: int) -> str:
    """90 -> "1 hour 30 minutes": it's said out loud."""
    hours, left = divmod(minutes, 60)
    return " ".join(f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in ((hours, "hour"), (left, "minute")) if n)


def _first(found: "re.Match[str]", *names: str) -> str:
    return next((found.group(name) for name in names if found.group(name)), "") or ""


def screen_mode_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _plain(message)
    if _SHOWN.fullmatch(said):
        return "show_mode", {"on": False}
    if _SHOW.fullmatch(said):
        return "show_mode", {"on": True}
    if _STUDIED.fullmatch(said):
        return "study_mode", {"on": False}
    music = _LIST.fullmatch(said)
    if music:
        return "study_playlist", {"playlist": _first(music, "name", "name2").strip()}
    study = _STUDY.fullmatch(said)
    if study is None:
        return None
    out: Dict[str, Any] = {"on": True}
    for i in ("", "2", "3", "4"):
        minutes = _minutes(study.group(f"n{i}"), study.group(f"u{i}"), study.group(f"half{i}"))
        if minutes:
            out["minutes"] = minutes
    about, playlist = _first(study, "about", "about2").strip(), _first(study, "list", "list2", "list3", "list4").strip()
    if about and about.lower() not in ("it", "this", "that", "mode", "session", "now"):
        out["about"] = about
    if playlist:
        out["playlist"] = playlist
    return "study_mode", out


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "show_mode",
        "Show mode, for when the owner shows JARVIS to somebody: email, notes, memory, chat history and private widgets are off "
        "the screen and notifications wait, until it's switched off. on=true for 'show mode' or 'I'm showing someone', on=false "
        "for 'I'm done showing'. Nothing is deleted.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        category="show mode hide private guest demo someone showing privacy screen",
    )
    async def show_mode(ctx, on: bool = True):
        from ...services import show_mode as mode

        if ctx.get("settings_store") is None:
            return fail("Settings are not available.")
        done = await mode.turn({name: ctx.get(name) for name in ("settings_store", "orchestrator", "notifications", "audit")}, bool(on))
        if on:
            return ok(done, "Show mode is on. Your email, notes, memory and chats are off the screen, and notifications wait, reminders "
                            "too. Say “I'm done showing” to put everything back." if done["changed"] else "Show mode is on already.")
        if not done["changed"]:
            return ok(done, "Show mode isn't on.")
        waited = done["waited"]
        return ok(done, "Everything is back." + (f" {waited} notification{'' if waited == 1 else 's'} came in meanwhile." if waited else ""))

    @registry.add(
        "study_mode",
        "Study mode: a named timer, a quiet screen and no interruptions until it ends. on=true starts it ('study mode for 45 "
        "minutes', 'study biology for an hour'), on=false ends it early ('done studying'). playlist: music they asked for with it.",
        {"type": "object", "properties": {
            "on": {"type": "boolean"}, "minutes": {"type": "integer", "description": "How long; leave out if they didn't say"},
            "about": {"type": "string", "description": "What they're studying, if they said"},
            "playlist": {"type": "string", "description": "A playlist of theirs, if they named one"}}, "required": ["on"]},
        category="study mode studying homework timer quiet playlist session",
        timeout=40.0,
    )
    async def study_mode(ctx, on: bool = True, minutes: int = 0, about: str = "", playlist: str = ""):
        study = ctx.get("study")
        if study is None:
            return fail("Study mode isn't available here.")
        if not on:
            done = await study.stop()
            if done is None:
                return ok(None, "Study mode isn't on.")
            waited = done["waited"]
            return ok(done, f"Done: that was {_long(done['studied'])} of studying."
                      + (f" {waited} notification{'' if waited == 1 else 's'} came in meanwhile." if waited else ""))
        started = await study.start(int(minutes or 0), about)
        from ...services.study import USUAL_MINUTES

        said = f"Study mode: {_long(started['minutes'])}" + (f" of {about}." if about else ".")
        if not minutes and started["minutes"] == USUAL_MINUTES:
            said += " Say a time with it for longer or shorter."
        said += " Notifications wait until it ends; reminders and alarms you set still come. Say “done studying” to stop early."
        music = await _music(ctx, study, playlist)
        return ok({**started, "music": music}, f"{said} {music}".strip())

    @registry.add(
        "study_playlist",
        "Choose the Spotify playlist study mode starts ('my study playlist is Lo-fi Beats'); empty for none.",
        {"type": "object", "properties": {"playlist": {"type": "string"}}, "required": ["playlist"]},
        category="study playlist music spotify choose",
    )
    async def study_playlist(ctx, playlist: str = ""):
        study, spotify = ctx.get("study"), ctx.get("spotify")
        if study is None:
            return fail("Study mode isn't available here.")
        if playlist.strip() and spotify is not None and await spotify.connected():
            from ...integrations.spotify import SpotifyError

            try:
                found = await spotify.find_playlist(playlist)
            except SpotifyError as exc:
                return fail(str(exc))
            if found is None:
                return fail(f"I couldn't find a playlist called “{playlist}” in your Spotify.")
            playlist = found["name"]
        await study.choose_playlist(playlist)
        if not playlist.strip():
            return ok({"playlist": ""}, "Study mode won't start any music.")
        later = "" if spotify is not None and await spotify.connected() else " Spotify isn't connected yet, so it plays once it is."
        return ok({"playlist": playlist}, f"Study mode will start **{playlist}**.{later}")


async def _music(ctx, study, asked: str) -> str:
    """Start the playlist that was asked for, or the one chosen before. What to say about it; "" for no music."""
    wanted = (asked or await study.playlist()).strip()
    if not wanted:
        return ""
    spotify, permissions = ctx.get("spotify"), ctx.get("permissions")
    if spotify is None or not await spotify.connected():
        return "Spotify isn't connected, so there's no music."
    if permissions is not None and not permissions.allowed("media.control"):
        return "Music control is off in Permissions, so there's no music."
    try:
        played = await spotify.play_playlist(wanted, prefer="active")
    except Exception as exc:
        return f"The music didn't start: {str(exc) or type(exc).__name__}"
    return f"Playing **{played['playlist']}**."
