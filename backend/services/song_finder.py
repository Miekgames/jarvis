"""The song finder (3.0, the owner's list 69): "what's the song that goes 'is this the real life'", "find the song
about a girl from Ipanema".

JARVIS searches the web (the owner's own search settings, services/web.py) for the words with "lyrics", or for a
song about the description, and reads only the titles of the pages that come up: lyrics sites, video sites and
encyclopedias name their pages "Artist - Song Lyrics", "Song by Artist" and so on. The song named by the most pages
is the best guess, and the card says how many agreed. If Spotify is connected, JARVIS also looks the guess up there,
so it can be played with one press. The lyrics themselves are never shown or kept: only the song's name, who sings
it, and links to the pages.

When the pages don't agree on anything, JARVIS says so and shows what came up, rather than guess.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.song_finder")

_DASH = r"\s+[-–—]\s+"
_CLEAN = re.compile(r"\s*[(\[][^)\]]*(?:official|lyric|audio|video|remaster|live|hd|4k|visuali[sz]er|explicit)[^)\]]*[)\]]",
                    re.I)
_SITE = re.compile(r"\s*[|·]\s*.*$|" + _DASH + r"(?:YouTube|Wikipedia|Genius(?: Lyrics)?|AZLyrics\.com|Musixmatch|"
                   r"Lyrics\.com|Songfacts|Spotify|Apple Music|SongMeanings|LyricFind|Shazam|Last\.fm)\s*$", re.I)
_PATTERNS = [
    # Shazam: "Bohemian Rhapsody – Queen: Song Lyrics, Music Videos & Concerts"
    re.compile(r"^(?P<title>[^|–—]{1,80}?)" + _DASH + r"(?P<artist>[^:|]{1,60}?):\s+song\s+lyrics\b.*$", re.I),
    # "Queen – Bohemian Rhapsody Lyrics", "Queen - Bohemian Rhapsody (Official Video)"
    re.compile(r"^(?P<artist>[^|–—]{1,60}?)" + _DASH + r"(?P<title>[^|–—]{1,80}?)(?:\s+lyrics\b.*)?$", re.I),
    # "Bohemian Rhapsody lyrics by Queen", "Bohemian Rhapsody by Queen"
    re.compile(r"^(?P<title>.{1,80}?)\s+(?:lyrics\s+|song\s+)?by\s+(?P<artist>.{1,60}?)$", re.I),
    # "Queen: Bohemian Rhapsody"
    re.compile(r"^(?P<artist>[^:]{1,60}?):\s+(?P<title>.{1,80}?)(?:\s+lyrics\b.*)?$", re.I),
]
_NOT_A_SONG = re.compile(r"^(?:lyrics|songs?|top|best|the\s+\d+|\d+\s+songs|home|search|music|playlist|album|"
                         r"what\s+song|who\s+sings|song\s+lyrics)\b|\?", re.I)


def ask_for(words: str, about: bool) -> str:
    words = " ".join((words or "").strip().strip("\"'“”‘’").split())[:200]
    return f"song about {words}" if about else f"\"{words}\" lyrics song"


def _tidy(text: str) -> str:
    text = _CLEAN.sub("", text or "")
    text = re.sub(r"\s+lyrics\s*$", "", text, flags=re.I)
    return " ".join(text.strip(" \"'“”‘’-–—:").split())


def song_in(title: str) -> Optional[Tuple[str, str]]:
    """(song, artist) named by one page title, or None."""
    text = " ".join((title or "").split())
    text = _SITE.sub("", _CLEAN.sub("", text)).strip()
    text = re.sub(r",\s*\d+\s+meanings?\b.*$|\s+song\s+meaning.*$", "", text, flags=re.I).strip()   # SongMeanings
    for pattern in _PATTERNS:
        found = pattern.match(text)
        if not found:
            continue
        song, artist = _tidy(found.group("title")), _tidy(found.group("artist"))
        if not song or not artist or _NOT_A_SONG.search(song) or _NOT_A_SONG.search(artist):
            continue
        if len(song) > 70 or len(artist) > 50:
            continue
        return song, artist
    return None


def _key(song: str, artist: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", f"{song} {artist}".lower()).strip()


def guesses(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The songs the pages name, the most-named first. The singer is given only when the pages agree on one: a
    famous song has many covers, and naming the first cover found as the singer would be wrong."""
    order: List[str] = []
    named: Dict[str, Dict[str, Any]] = {}
    for result in results:
        found = song_in(str(result.get("title") or ""))
        if found is None:
            continue
        key = _key(found[0], "")
        if key not in named:
            order.append(key)
            named[key] = {"song": found[0], "votes": 0, "singers": Counter(), "pages": []}
        entry = named[key]
        entry["votes"] += 1
        entry["singers"][found[1]] += 1
        url = str(result.get("url") or "")
        if url.startswith(("https://", "http://")) and len(entry["pages"]) < 4:
            entry["pages"].append({"title": str(result.get("title") or "")[:120], "url": url})
    out = []
    for key in sorted(order, key=lambda k: -named[k]["votes"])[:5]:
        entry = named[key]
        ranked = [name for name, _ in entry["singers"].most_common()]
        top = entry["singers"].most_common(1)[0][1]
        agreed = ranked[0] if top * 2 > entry["votes"] or len(ranked) == 1 else ""
        out.append({"song": entry["song"], "artist": agreed, "artists": ranked[:5], "votes": entry["votes"],
                    "pages": entry["pages"]})
    return out


class SongFinder:
    def __init__(self, web: Any = None, spotify: Any = None) -> None:
        self.web, self.spotify = web, spotify

    async def find(self, words: str, about: bool = False) -> Dict[str, Any]:
        words = " ".join((words or "").strip().strip("\"'“”‘’").split())[:200]
        if len(words) < 3:
            raise ValueError("Say some of the words, or what it's about: “what's the song that goes …”.")
        if self.web is None:
            raise ValueError("Web search isn't available here.")
        try:
            results = await self.web.search(ask_for(words, about), 10)
        except RuntimeError as exc:
            raise ValueError(str(exc))
        found = guesses(results or [])
        best = found[0] if found else None
        sure = bool(best) and (best["votes"] >= 2 or len(found) == 1)
        view: Dict[str, Any] = {"words": words, "about": about, "best": best if sure else None,
                                "others": found[1:4] if sure else found[:4], "searched": len(results or []),
                                "results": [{"title": str(r.get("title") or "")[:120], "url": str(r.get("url") or "")}
                                            for r in (results or [])[:5] if str(r.get("url") or "").startswith("http")],
                                "spotify": None, "spotify_note": ""}
        if sure:
            view["spotify"], view["spotify_note"] = await self._on_spotify(best)
        return view

    async def _on_spotify(self, best: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
        if self.spotify is None:
            return None, ""
        try:
            if not await self.spotify.connected():
                return None, "Connect Spotify in Settings to play it from here."
            # With no agreed singer, Spotify's own top match for the song is usually the best-known version.
            tracks = (await self.spotify.search(f"{best['song']} {best['artist']}".strip(), "track")).get("track") or []
        except Exception as exc:                                  # noqa: BLE001 -- said plainly, not hidden
            logger.info("spotify lookup for the song finder failed: %s", type(exc).__name__)
            return None, "Spotify didn't answer just now."
        want = _key(best["song"], "")
        for track in tracks[:5]:
            if _key(track.get("name", ""), "").startswith(want[:20]) and track.get("uri", "").startswith("spotify:track:"):
                return {"name": track["name"], "by": track.get("by", ""), "uri": track["uri"]}, ""
        return None, "It isn't on Spotify under that name."


def say(view: Dict[str, Any]) -> str:
    best = view["best"]
    if best is None:
        if view["others"]:
            names = "; ".join(f"{g['song']} by {g['artist']}" if g["artist"] else g["song"] for g in view["others"][:3])
            return f"The pages don't agree, so I can't be sure. They name: {names}. The search is on the screen."
        return ("I couldn't work out which song that is from what came up. Try a few more of the words, "
                "or say what it's about.")
    agreed = f"{best['votes']} pages name it" if best["votes"] > 1 else "one page names it"
    found = view["spotify"]
    tail = (f" Spotify has it by {found['by']}: press Play." if found and found.get("by") else
            " It's on Spotify: press Play." if found else (f" {view['spotify_note']}" if view["spotify_note"] else ""))
    if best["artist"]:
        return f"That sounds like {best['song']} by {best['artist']} ({agreed}).{tail}"
    singers = ", ".join(best["artists"][:3])
    return (f"That sounds like {best['song']} ({agreed}), but the pages name different singers ({singers}): "
            f"some will be covers.{tail}")


__all__ = ["SongFinder", "song_in", "guesses", "ask_for", "say"]
