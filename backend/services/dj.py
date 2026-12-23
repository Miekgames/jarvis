"""The DJ (3.0, the owner's list 32): "be my DJ", "DJ something chill", "play something for studying".

JARVIS picks the mood (from what was said, else from what the owner is doing: a focus session, a game, a
workout, the time of day), builds a set of songs for it from Spotify's own search (by genre and mood words,
no two by one artist back to back), and plays it. Every few songs it says what's on, like a radio DJ -- out
loud by the same rules as everything it says by itself (not in calls, games, focus or quiet hours), and only
the song and artist Spotify gives: nothing made up about them. "More like this" builds the next set around the
song that's on; "change it up" moves to another mood; "stop the DJ" ends it (the music keeps playing).

Only the Spotify permissions JARVIS already has (search, and controlling playback): nobody signs in again.
Spotify's own recommendations aren't open to apps like this one any more, so the set comes from search.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.dj")

SETTING = "dj"
DEFAULTS = {"talk": True, "talk_every": 3}
POLL_S = 15
TALK_GAP_S = 6 * 60          # at most once every 6 minutes, however short the songs
IDLE_END_S = 10 * 60         # nothing playing this long: the set is over
OFF_SET_CHECKS = 3           # something else playing this many checks running: the owner moved on
SET_SIZE = 40
PER_ARTIST = 2

# mood: (what it's called, Spotify searches for it)
MOODS: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "focus": ("focus", ("genre:lo-fi", "genre:ambient", "genre:study", "lofi hip hop", "genre:chillhop",
                        "instrumental focus", "genre:classical piano")),
    "chill": ("chill", ("genre:chill", "genre:indie-pop", "genre:acoustic", "chill vibes", "genre:soul",
                        "genre:r-n-b", "genre:bossanova")),
    "workout": ("workout", ("genre:work-out", "genre:edm", "genre:hip-hop", "genre:hard-rock", "workout hype",
                            "genre:drum-and-bass", "genre:trap")),
    "party": ("party", ("genre:dance", "genre:pop", "genre:house", "party hits", "genre:latin", "genre:disco",
                        "genre:dancehall")),
    "happy": ("feel-good", ("genre:happy", "genre:pop", "genre:funk", "feel good", "genre:indie", "genre:soul",
                            "genre:power-pop")),
    "calm": ("calm", ("genre:sleep", "genre:piano", "genre:ambient", "genre:classical", "calm", "genre:new-age",
                      "genre:guitar")),
    "mellow": ("mellow", ("genre:sad", "genre:acoustic", "genre:singer-songwriter", "rainy day", "genre:folk",
                          "genre:piano", "genre:indie")),
    "gaming": ("gaming", ("genre:electronic", "genre:synth-pop", "genre:edm", "video game", "genre:dubstep",
                          "genre:techno", "genre:drum-and-bass")),
    "morning": ("morning", ("genre:indie", "genre:folk", "good morning", "genre:acoustic", "genre:pop",
                            "genre:soul", "genre:indie-pop")),
}
ORDER = ("chill", "happy", "focus", "party", "mellow", "workout", "gaming", "calm", "morning")

_MOOD_WORDS = (
    ("focus", r"focus(?:ing)?|study(?:ing)?|homework|cod(?:e|ing)|work(?:ing)?|concentrat\w*|lo-?fi|reading"),
    ("workout", r"work(?:ing)?\s*out|workouts?|gym|run(?:ning)?|lifting|hype|pump(?:ed)?(?:\s+up)?|energ(?:y|etic)|cardio"),
    ("party", r"part(?:y|ies)|danc(?:e|ing)|club|pregame"),
    ("happy", r"happy|upbeat|feel[\s-]?good|good\s+mood|sunny|cheerful|fun"),
    ("calm", r"calm|sleep(?:ing)?|bed(?:time)?|wind(?:ing)?\s+down|peaceful|quiet|relax(?:ing|ed)?\s+(?:at\s+)?night"),
    ("mellow", r"sad|rainy|mellow|melancholy|moody|heartbreak|cry(?:ing)?"),
    ("gaming", r"gam(?:e|es|ing)"),
    ("morning", r"morning|wak(?:e|ing)\s+up"),
    ("chill", r"chill(?:ing|ed)?|relax(?:ing|ed)?|laid[\s-]?back|easy|cozy|cosy|vibes?|background"),
)

LINES = ("Here's {name} by {by}.", "Up next on your {label} set: {name}, by {by}.",
         "Still with you. This one's {name}, by {by}.", "Keeping it {label}: {name} by {by}.",
         "That was {prev}. Now, {name} by {by}.")


def mood_in(words: str) -> str:
    """The mood these words ask for, or ""."""
    text = (words or "").lower()
    if "workout" in text.replace(" ", "") or re.search(r"\b(?:gym|work(?:ing)?\s+out)\b", text):
        return "workout"
    for mood, pattern in _MOOD_WORDS:
        if re.search(r"\b(?:" + pattern + r")\b", text):
            return mood
    return ""


def _key(track: Dict[str, Any]) -> str:
    name = re.sub(r"\s*[-(\[].*$", "", str(track.get("name") or "").lower())       # "Song - Remastered 2011"
    return re.sub(r"\W+", "", name) + "|" + re.sub(r"\W+", "", str(track.get("by") or "").lower().split(",")[0])


def build_set(found: List[List[Dict[str, Any]]], rng: random.Random, size: int = SET_SIZE,
              skip: Optional[set] = None) -> List[Dict[str, Any]]:
    """Songs from several searches: no repeats (a remaster is the same song), at most two by one artist,
    shuffled so the same artist doesn't play twice in a row."""
    skip = set(skip or ())
    seen, per_artist, pool = set(skip), {}, []
    for results in found:
        for track in results:
            if not track.get("uri") or track.get("kind", "track") != "track":
                continue
            key = _key(track)
            artist = key.split("|", 1)[1]
            if track["uri"] in seen or key in seen or per_artist.get(artist, 0) >= PER_ARTIST:
                continue
            seen.update((track["uri"], key))
            per_artist[artist] = per_artist.get(artist, 0) + 1
            pool.append(track)
    rng.shuffle(pool)
    artist = lambda track: _key(track).split("|", 1)[1]
    ordered: List[Dict[str, Any]] = []
    while pool and len(ordered) < size:
        last = artist(ordered[-1]) if ordered else None
        left: Dict[str, int] = {}
        for track in pool:
            left[artist(track)] = left.get(artist(track), 0) + 1
        choices = [i for i, track in enumerate(pool) if artist(track) != last]
        # The artist with the most songs left goes first, so none is left to play twice in a row at the end.
        pick = max(choices, key=lambda i: (left[artist(pool[i])], -i)) if choices else 0
        ordered.append(pool.pop(pick))
    return ordered


class DJ:
    def __init__(self, services: Dict[str, Any], rng: Optional[random.Random] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.services = services
        self.rng = rng or random.Random()
        self.clock = clock
        self.session: Optional[Dict[str, Any]] = None
        self._task: Optional[asyncio.Task] = None

    async def config(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        stored = (await store.get(SETTING, {}) or {}) if store is not None else {}
        return {**DEFAULTS, **(stored if isinstance(stored, dict) else {})}

    # -- the mood ---------------------------------------------------------------------------------------
    async def mood_now(self) -> str:
        """No mood said: what the owner is doing says it, else the time of day."""
        guard = self.services.get("focus_guard")
        if guard is not None and getattr(guard, "session", None):
            return "focus"
        gaming = self.services.get("gaming")
        if gaming is not None and getattr(gaming, "on", False):
            return "gaming"
        workouts = self.services.get("workouts")
        if workouts is not None:
            try:
                if await workouts.current() is not None:
                    return "workout"
            except Exception:
                pass
        hour = datetime.now().hour
        if 5 <= hour < 11:
            return "morning"
        if 11 <= hour < 17:
            return "happy"
        if 17 <= hour < 22:
            return "chill"
        return "calm"

    # -- a set ---------------------------------------------------------------------------------------------
    async def _search_all(self, spotify, queries) -> List[List[Dict[str, Any]]]:
        async def one(query: str) -> List[Dict[str, Any]]:
            try:
                return (await spotify.search(query, "track")).get("track") or []
            except Exception as exc:
                logger.info("a DJ search didn't answer: %s", exc)
                return []
        return list(await asyncio.gather(*(one(q) for q in queries)))

    async def start(self, mood: str = "", around: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Build a set and play it. `around`: a song to build it around ("more like this")."""
        from ..integrations.spotify import SpotifyError

        spotify = self.services.get("spotify")
        if spotify is None:
            raise SpotifyError("Spotify isn't available here.")
        if not await spotify.connected():
            raise SpotifyError("Spotify isn't connected yet. Say “connect Spotify” to set it up.")
        mood = mood if mood in MOODS else await self.mood_now()
        label, queries = MOODS[mood]
        queries = list(queries)
        if around and around.get("by"):
            artist = str(around["by"]).split(",")[0].strip()
            queries = [f'artist:"{artist}"', artist] + queries[:5]
        found = await self._search_all(spotify, queries)
        skip = {around["uri"]} if around and around.get("uri") else set()
        songs = build_set(found, self.rng, skip=skip)
        if len(songs) < 3:
            if not any(found):
                raise SpotifyError("Spotify's search didn't answer, so I couldn't build a set. Try again in a minute.")
            raise SpotifyError(f"Spotify only found {len(songs)} song{'s' if len(songs) != 1 else ''} for a {label} "
                               "set. Try another mood.")
        played = await spotify.play_uris([s["uri"] for s in songs])
        await self.stop_watching()
        now = self.clock()
        self.session = {"mood": mood, "label": label, "songs": songs, "uris": {s["uri"] for s in songs},
                        "started": now, "talked_at": now, "since_talk": 0, "last_uri": songs[0]["uri"],
                        "last": songs[0], "idle_since": None, "off_set": 0, "device": played.get("device", "")}
        self._task = asyncio.create_task(self._watch(), name="dj")
        self._publish(True)
        return {"mood": mood, "label": label, "count": len(songs), "first": songs[0], "device": played.get("device", ""),
                "around": around}

    async def change(self) -> Dict[str, Any]:
        """Another mood than the one on."""
        now = (self.session or {}).get("mood") or ""
        others = [m for m in ORDER if m != now]
        start = (ORDER.index(now) + 1) if now in ORDER else 0
        return await self.start((list(ORDER[start:]) + list(ORDER[:start]))[0] if now else self.rng.choice(others))

    async def more_like_this(self) -> Dict[str, Any]:
        from ..integrations.spotify import SpotifyError

        spotify = self.services.get("spotify")
        playing = await spotify.now_playing() if spotify is not None else None
        if not playing or playing.get("kind", "track") != "track":
            raise SpotifyError("Nothing is playing, so I don't know what to build on. Say “be my DJ” to start.")
        mood = (self.session or {}).get("mood") or await self.mood_now()
        return await self.start(mood, around=playing)

    async def stop(self) -> bool:
        was = self.session is not None
        await self.stop_watching()
        self.session = None
        if was:
            self._publish(False)
        return was

    async def stop_watching(self) -> None:
        task, self._task = self._task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    def _publish(self, on: bool) -> None:
        from ..core.events import bus

        session = self.session or {}
        bus.publish("dj.changed", {"on": on, "mood": session.get("mood", ""), "label": session.get("label", "")},
                    source="dj")

    # -- between songs ------------------------------------------------------------------------------------------
    async def _watch(self) -> None:
        while self.session is not None:
            await asyncio.sleep(POLL_S)
            try:
                if not await self.tick():
                    break
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("DJ check failed", exc_info=True)

    async def tick(self) -> bool:
        """One look at what's playing. Returns False when the set is over."""
        session = self.session
        spotify = self.services.get("spotify")
        if session is None or spotify is None:
            return False
        now = self.clock()
        playing = await spotify.now_playing()
        if not playing or not playing.get("playing"):
            session["idle_since"] = session["idle_since"] or now
            if now - session["idle_since"] >= IDLE_END_S:
                await self._over()
                return False
            return True
        session["idle_since"] = None
        if playing.get("uri") not in session["uris"]:
            session["off_set"] += 1
            if session["off_set"] >= OFF_SET_CHECKS:            # they put something else on: the DJ steps back
                await self._over()
                return False
            return True
        session["off_set"] = 0
        if playing["uri"] == session["last_uri"]:
            return True
        previous = session["last"]
        session["last_uri"], session["since_talk"] = playing["uri"], session["since_talk"] + 1
        session["last"] = {"name": playing.get("name", ""), "by": playing.get("by", ""), "uri": playing["uri"]}
        config = await self.config()
        if (config.get("talk", True) and session["since_talk"] >= max(1, int(config.get("talk_every") or 3))
                and now - session["talked_at"] >= TALK_GAP_S):
            await self.say(self.line(session, playing, previous))
            session["since_talk"], session["talked_at"] = 0, now
        return True

    def line(self, session: Dict[str, Any], playing: Dict[str, Any], previous: Dict[str, Any]) -> str:
        options = LINES if previous.get("name") else LINES[:4]
        template = self.rng.choice(options)
        return template.format(name=playing.get("name", "this one"), by=playing.get("by", "someone"),
                               label=session["label"], prev=previous.get("name", ""))

    async def say(self, text: str) -> str:
        announcer = self.services.get("announcer")
        if announcer is None:
            return ""
        try:
            return await announcer.speak("dj", text)
        except Exception:
            logger.debug("DJ line not said", exc_info=True)
            return ""

    async def _over(self) -> None:
        self.session = None
        self._task = None
        self._publish(False)

    def state(self) -> Dict[str, Any]:
        session = self.session
        if session is None:
            return {"on": False}
        return {"on": True, "mood": session["mood"], "label": session["label"], "count": len(session["songs"]),
                "playing": session["last"]}
