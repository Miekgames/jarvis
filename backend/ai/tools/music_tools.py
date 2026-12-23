"""More Spotify (2.1): a song, artist or album by name, what's playing, the volume and shuffle.

Said plainly, and only taken as Spotify's when Spotify is connected and the words say music: "play the
song Yellow", "play Yellow by Coldplay", "play some Daft Punk", "play the album Random Access Memories",
"what's playing", "turn the music up", "set the Spotify volume to 40", "shuffle on". These use the
permissions JARVIS already has, so nobody signs in to Spotify again.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_ON = r"(?:\s+on\s+spotify)?"
_NOT_MUSIC = re.compile(r"(?i)\b(?:youtube|video|videos|netflix|movie|film|podcast|game|games|chess|catch|"
                        r"tag|outside|with\s+(?:me|you|him|her|them)|role)\b")
_SONG = re.compile(rf"play\s+(?:the\s+)?(?:song|track|single)\s+(?:called\s+|named\s+)?(?P<name>.+?)"
                   rf"(?:\s+by\s+(?P<by>.+?))?{_ON}", re.I)
_ALBUM = re.compile(rf"play\s+(?:the\s+)?(?:album|record|ep)\s+(?:called\s+|named\s+)?(?P<name>.+?)"
                    rf"(?:\s+by\s+(?P<by>.+?))?{_ON}"
                    rf"|play\s+(?P<by2>.+?)'s\s+(?:new\s+|latest\s+)?album\s+(?P<name2>.+?){_ON}", re.I)
_ARTIST = re.compile(rf"play\s+(?:some\s+|more\s+)?(?:songs?|music|tracks|stuff|something)\s+(?:by|from)\s+(?P<by>.+?){_ON}"
                     rf"|play\s+(?:the\s+)?(?:artist|band|singer|rapper)\s+(?:called\s+|named\s+)?(?P<by2>.+?){_ON}"
                     rf"|play\s+some\s+(?P<by3>(?!music\b|songs?\b|tunes\b|stuff\b|thing\b|of\b).+?){_ON}", re.I)
_BY = re.compile(rf"play\s+(?!my\b|the\s+(?:song|album|track)\b)(?P<name>.+?)\s+by\s+(?P<by>.+?){_ON}", re.I)

_NOW = re.compile(r"what(?:'?s|\s+is)\s+(?:this\s+|the\s+|that\s+)?(?:song|track|tune)(?:\s+(?:called|playing|on))?(?:\s+now|\s+right\s+now)?"
                  r"|what\s+(?:song|track)\s+is\s+(?:this|that|playing|on)(?:\s+now|\s+right\s+now)?"
                  r"|what(?:'?s|\s+is)\s+playing(?:\s+on\s+spotify|\s+now|\s+right\s+now)?"
                  r"|what\s+am\s+i\s+listening\s+to(?:\s+(?:now|right\s+now|on\s+spotify))?"
                  r"|who(?:'s|\s+is)\s+(?:this|singing(?:\s+this)?|this\s+song\s+by|the\s+artist)(?:\s+song)?"
                  r"|who\s+sings\s+this(?:\s+song)?|(?:name|tell\s+me)\s+(?:this|the)\s+(?:song|track)", re.I)
_MUSICAL = r"(?:the\s+)?(?:music|spotify|song|songs)"
_VOLUME_TO = re.compile(rf"(?:set|turn|put|change|make)\s+(?:the\s+)?(?:spotify|music|song)(?:'s)?\s+(?:volume\s+)?(?:to|at)\s+"
                        rf"(?P<n>\d{{1,3}})\s*(?:%|percent)?"
                        rf"|(?:spotify|music)\s+volume\s+(?:to\s+)?(?P<n2>\d{{1,3}})\s*(?:%|percent)?", re.I)
_VOLUME_STEP = re.compile(rf"turn\s+{_MUSICAL}\s+(?P<d>up|down)(?P<amt>\s+a\s+(?:bit|little|lot|tad))?"
                          rf"|turn\s+(?P<d2>up|down)\s+{_MUSICAL}(?P<amt2>\s+a\s+(?:bit|little|lot|tad))?"
                          rf"|(?:make\s+)?{_MUSICAL}\s+(?P<w>louder|quieter|softer)(?:\s+please)?", re.I)
_SHUFFLE = re.compile(r"(?:turn|switch|put)\s+(?P<a>on|off)\s+shuffle|(?:turn|switch|put)\s+shuffle\s+(?P<b>on|off)"
                      r"|shuffle\s+(?P<c>on|off)|(?P<d>stop|don't|do\s+not|no\s+more)\s+shuffl\w*(?:\s+(?:it|the\s+music|my\s+music))?"
                      r"|(?P<e>shuffle)\s+(?:it|my\s+(?:music|songs|playlist|spotify)|the\s+(?:music|songs|playlist))"
                      r"|(?P<f>unshuffle)(?:\s+it)?", re.I)


# "play Yellow next", "queue up Mr. Brightside by The Killers", "add Yellow to the queue" (2.1).
_QUEUE = re.compile(rf"play\s+(?P<a>.+?)\s+(?:up\s+)?next{_ON}(?:\s+next)?"
                    rf"|(?:queue|cue)\s+(?:up\s+)?(?P<b>.+?){_ON}"
                    rf"|(?:add|put|stick)\s+(?P<c>.+?)\s+(?:to|in|on|onto|into)\s+(?:the\s+|my\s+)?(?:spotify\s+)?"
                    rf"(?:queue|up\s+next){_ON}"
                    rf"|put\s+(?P<d>.+?)\s+on\s+next{_ON}", re.I)


# "like this song", "save this song", "add this to my liked songs"; "remove this song from my likes", "unlike
# this" (2.1.1): what's playing, saved to Liked Songs or taken out.
_MINE = r"my\s+(?:likes|liked\s+songs|library|favou?rites|saved\s+songs)"
_LIKE = re.compile(rf"(?:like|heart|save|love)\s+(?:this|that|the)\s+(?:song|track|tune|one)(?:\s+(?:on\s+spotify|to\s+{_MINE}))?"
                   rf"|(?:add|save|put)\s+(?:this|that|it)(?:\s+(?:song|track|tune|one))?\s+(?:to|in|into)\s+{_MINE}", re.I)
_UNLIKE = re.compile(rf"(?:unlike|unheart|unsave)\s+(?:this|that|it)(?:\s+(?:song|track|tune|one))?"
                     rf"|(?:remove|take|delete)\s+(?:this|that|it)(?:\s+(?:song|track|tune|one))?\s+(?:out\s+)?(?:of|from)\s+{_MINE}",
                     re.I)


def _clean(text: Optional[str]) -> str:
    return " ".join((text or "").split()).strip(" ,'\"“”")


def music_said(message: str, dj: bool = False) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(tool, arguments) for plainly worded music requests -- only called when Spotify is connected."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:ok(?:ay)?|alright|so)[,\s]+|^(?:please\s+|can\s+you\s+|could\s+you\s+|will\s+you\s+)", "",
                  said, flags=re.I)
    said = re.sub(r",?\s+(?:please|jarvis|for\s+me)$", "", said, flags=re.I)
    if not said:
        return None
    # 3.0: the DJ first, so "play something chill" is a mood, not a band called "something chill".
    from .dj_tools import dj_said

    djed = dj_said(said, active=dj)
    if djed is not None:
        return djed
    if _NOW.fullmatch(said):
        return "spotify_now_playing", {}
    if _LIKE.fullmatch(said):
        return "spotify_like", {"on": True}
    if _UNLIKE.fullmatch(said):
        return "spotify_like", {"on": False}
    m = _QUEUE.fullmatch(said)
    if m and not _NOT_MUSIC.search(said):
        wanted = _clean(m.group("a") or m.group("b") or m.group("c") or m.group("d"))
        wanted = re.sub(r"^(?:the\s+)?(?:song|track)\s+(?:called\s+|named\s+)?", "", wanted, flags=re.I)
        name, _, by = wanted.partition(" by ")
        if name and name.lower() not in ("it", "this", "that", "something", "a song", "music", "songs", "the music"):
            return "spotify_queue", {"name": _clean(name), "artist": _clean(by)}
    m = _VOLUME_TO.fullmatch(said)
    if m:
        return "spotify_volume", {"level": min(100, int(m.group("n") or m.group("n2")))}
    m = _VOLUME_STEP.fullmatch(said)
    if m:
        way = (m.group("d") or m.group("d2") or "").lower()
        size = (m.group("amt") or m.group("amt2") or "").lower()
        step = 25 if "lot" in size else 5 if ("bit" in size or "little" in size or "tad" in size) else 10
        louder = way == "up" or (m.group("w") or "").lower() == "louder"
        return "spotify_volume", {"change": step if louder else -step}
    m = _SHUFFLE.fullmatch(said)
    if m:
        off = (m.group("a") or m.group("b") or m.group("c") or "").lower() == "off" or bool(m.group("d") or m.group("f"))
        return "spotify_shuffle", {"on": not off}
    if not said.lower().startswith("play ") or _NOT_MUSIC.search(said):
        return None
    m = _SONG.fullmatch(said)
    if m:
        return "spotify_play_music", {"name": _clean(m.group("name")), "kind": "track", "artist": _clean(m.group("by"))}
    m = _ALBUM.fullmatch(said)
    if m:
        return "spotify_play_music", {"name": _clean(m.group("name") or m.group("name2")), "kind": "album",
                                      "artist": _clean(m.group("by") or m.group("by2"))}
    m = _ARTIST.fullmatch(said)
    if m:
        return "spotify_play_music", {"name": _clean(m.group("by") or m.group("by2") or m.group("by3")),
                                      "kind": "artist", "artist": ""}
    m = _BY.fullmatch(said)
    if m:
        return "spotify_play_music", {"name": _clean(m.group("name")), "kind": "track", "artist": _clean(m.group("by"))}
    return None


def _clock(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def register(registry: ToolRegistry) -> None:
    from ...integrations.spotify import SpotifyError

    async def _spotify(ctx):
        spotify = ctx.get("spotify")
        if spotify is None:
            return None, fail("Spotify isn't available here.")
        if not await spotify.connected():
            return None, fail("Spotify isn't connected yet. Say “connect Spotify” to set it up.")
        return spotify, None

    @registry.add(
        "spotify_play_music",
        "Play a song, an artist or an album on Spotify by name, on the device Spotify is using (else the phone): "
        "'play Yellow by Coldplay', 'play some Daft Punk', 'play the album Discovery'. kind: track, artist or "
        "album ('' = best match). For the owner's own playlists use spotify_play.",
        {"type": "object", "properties": {
            "name": {"type": "string", "description": "the song, artist or album"},
            "kind": {"type": "string", "enum": ["track", "artist", "album", ""]},
            "artist": {"type": "string", "description": "who it's by, for a song or album"}},
         "required": ["name"]},
        permission="media.control",
        category="spotify play song artist album music by name",
    )
    async def spotify_play_music(ctx, name: str = "", kind: str = "", artist: str = ""):
        spotify, problem = await _spotify(ctx)
        if problem:
            return problem
        try:
            played = await spotify.play_named(name, kind if kind in ("track", "artist", "album") else "", artist)
        except SpotifyError as exc:
            return fail(str(exc))
        what = {"track": "", "album": "the album ", "artist": ""}.get(played["kind"], "")
        by = f" by {played['by']}" if played.get("by") and played["kind"] != "artist" else ""
        return ok(played, f"🎵 Playing {what}**{played['name']}**{by} on {played['device'] or 'Spotify'}.")

    @registry.add(
        "spotify_queue",
        "Add a song to Spotify's queue so it plays next, after the one that's on: 'play Yellow next', 'queue up "
        "Mr. Brightside by The Killers', 'add Yellow to the queue'. Something must be playing on Spotify.",
        {"type": "object", "properties": {
            "name": {"type": "string", "description": "the song"},
            "artist": {"type": "string", "description": "who it's by, if said"}},
         "required": ["name"]},
        permission="media.control",
        category="spotify queue next up song after this play next",
    )
    async def spotify_queue(ctx, name: str = "", artist: str = ""):
        spotify, problem = await _spotify(ctx)
        if problem:
            return problem
        try:
            found = await spotify.queue_named(name, artist)
        except SpotifyError as exc:
            return fail(str(exc))
        by = f" by {found['by']}" if found.get("by") else ""
        return ok(found, f"⏭️ **{found['name']}**{by} plays next.")

    @registry.add(
        "spotify_like",
        "Save the song that's playing on Spotify to the owner's Liked Songs ('like this song', 'save this song', "
        "on=true), or take it out of them ('remove this song from my likes', 'unlike this', on=false).",
        {"type": "object", "properties": {"on": {"type": "boolean", "description": "true saves it, false removes it"}}},
        permission="media.control",
        category="spotify like save heart liked songs library favourite this song remove unlike",
    )
    async def spotify_like(ctx, on: bool = True):
        spotify, problem = await _spotify(ctx)
        if problem:
            return problem
        try:
            done = await spotify.like_playing(bool(on))
        except SpotifyError as exc:
            return fail(str(exc))
        by = f" by {done['by']}" if done.get("by") else ""
        if done["liked"]:
            return ok(done, f"💚 Saved **{done['name']}**{by} to your Liked Songs.")
        return ok(done, f"Took **{done['name']}**{by} out of your Liked Songs.")

    @registry.add(
        "spotify_now_playing",
        "What's playing on Spotify right now (song, artist, album, device, volume): 'what's playing', "
        "'what song is this'.",
        {"type": "object", "properties": {}},
        permission="media.control",
        category="spotify now playing current song what is this track artist",
    )
    async def spotify_now_playing(ctx):
        spotify, problem = await _spotify(ctx)
        if problem:
            return problem
        try:
            now = await spotify.now_playing()
        except SpotifyError as exc:
            return fail(str(exc))
        if now is None:
            return ok({"playing": False}, "Nothing is playing on Spotify right now.")
        by = f" by {now['by']}" if now["by"] else ""
        album = f", from *{now['album']}*" if now["album"] and now["kind"] == "track" else ""
        state = "Playing" if now["playing"] else "Paused on"
        where = f" on {now['device']}" if now["device"] else ""
        timing = f" ({_clock(now['at'])} of {_clock(now['length'])})" if now["length"] else ""
        return ok(now, f"🎵 {state} **{now['name']}**{by}{album}{where}{timing}.")

    @registry.add(
        "spotify_volume",
        "Spotify's volume on the device that's playing: level 0-100, or change by a step (+10 up, -10 down). "
        "'turn the music up', 'set the Spotify volume to 40'. Not the PC's volume (that's volume_control).",
        {"type": "object", "properties": {"level": {"type": "integer", "minimum": 0, "maximum": 100},
                                          "change": {"type": "integer", "minimum": -100, "maximum": 100}}},
        permission="media.control",
        category="spotify volume louder quieter music up down",
    )
    async def spotify_volume(ctx, level: Optional[int] = None, change: int = 0):
        spotify, problem = await _spotify(ctx)
        if problem:
            return problem
        if level is None and not change:
            return fail("To what volume?")
        try:
            done = await spotify.set_volume(level, change)
        except SpotifyError as exc:
            return fail(str(exc))
        return ok(done, f"🔊 Spotify's volume is {done['volume']}% on {done['device']}.")

    @registry.add(
        "spotify_shuffle",
        "Turn Spotify's shuffle on or off: 'shuffle on', 'stop shuffling'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        permission="media.control",
        category="spotify shuffle random order music",
    )
    async def spotify_shuffle(ctx, on: bool = True):
        spotify, problem = await _spotify(ctx)
        if problem:
            return problem
        try:
            done = await spotify.set_shuffle(bool(on))
        except SpotifyError as exc:
            return fail(str(exc))
        return ok(done, "🔀 Shuffle is on." if done["shuffle"] else "Shuffle is off -- songs play in order.")
