"""The song finder by chat (3.0, idea 69): services/song_finder.py.

"what's the song that goes 'is this the real life'", "what song has the lyrics …", "find the song about a girl
from Ipanema", "which song is about …"."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?(?:tell\s+me\s+|help\s+me\s+find\s+)?)?", re.I)
_SONG = re.compile(r"(?:what(?:'s|\s+is|\s+was)\s+(?:the|that|this)\s+song|what\s+song|which\s+song|"
                   r"find\s+(?:me\s+)?(?:the|that|a)\s+song|name\s+(?:the|that)\s+song|i'?m\s+looking\s+for\s+(?:the|a)\s+song|"
                   r"what(?:'s|\s+is)\s+the\s+name\s+of\s+(?:the|that)\s+song)\s+(?:that\s+|which\s+)?"
                   r"(?:(?P<lyric>goes|says|sings|has\s+the\s+(?:lyrics?|words|line)|with\s+the\s+(?:lyrics?|words|line))"
                   r"|(?P<about>is\s+about|was\s+about|about))\s*[,:]?\s*(?P<words>.{3,200})", re.I)


def song_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _LEAD.sub("", said).strip(" ,")
    found = _SONG.fullmatch(said)
    if not found:
        return None
    words = found.group("words").strip().strip("\"'“”‘’").strip()
    if len(words) < 3:
        return None
    return "find_song", {"words": words, "about": bool(found.group("about"))}


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus
    from ...services.song_finder import say

    @registry.add(
        "find_song",
        "Find a song from some of its words, or from what it's about: searches the web and names the song the "
        "pages agree on (and finds it on Spotify if that's connected). words: the lyric or description. "
        "about: true for a description ('the song about a girl from Ipanema'), false for its words.",
        {"type": "object", "properties": {"words": {"type": "string"}, "about": {"type": "boolean"}},
         "required": ["words"]},
        permission="web.search",
        category="song music lyrics find name what song goes about which song",
        timeout=60.0,
    )
    async def find_song(ctx, words: str = "", about: bool = False):
        finder = ctx.get("song_finder")
        if finder is None:
            return fail("The song finder isn't available here.")
        try:
            view = await finder.find(words, about)
        except ValueError as exc:
            return fail(str(exc))
        bus.publish("song.found", view, source="song_finder")
        best = view["best"]
        return ok({"song": best["song"] if best else "", "artist": best["artist"] if best else ""}, say(view))


__all__ = ["register", "song_said"]
