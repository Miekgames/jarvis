"""The DJ (3.0, the owner's list 32): "be my DJ", "DJ something chill", "play something for studying",
"more like this", "change it up", "stop the DJ". The set itself is services/dj.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_MOODY = (r"chill|relax(?:ing)?|laid[\s-]?back|upbeat|happy|feel[\s-]?good|sad|mellow|calm|sleepy|sleep|energetic|hype|"
          r"party|dance|focus|study|studying|lo-?fi|workout|gym|gaming|morning|cozy|cosy|rainy|easy|background")
_FOR = (r"(?:for|to)\s+(?:the\s+|a\s+|my\s+)?(?:studying|study|focus(?:ing)?|homework|work(?:ing)?|coding|reading|"
        r"working\s+out|the\s+gym|gym|a\s+workout|workout|running|a\s+party|party|partying|dancing|sleep(?:ing)?|bed(?:time)?|"
        r"gaming|game|chilling|relaxing|the\s+morning|morning|waking\s+up|a\s+rainy\s+day|rainy\s+day|cleaning|cooking|driving)")
_START = re.compile(
    r"(?:(?:can\s+you\s+|could\s+you\s+|will\s+you\s+)?be\s+my\s+dj|dj\s+mode(?:\s+on)?|(?:turn\s+on|start|put\s+on)\s+(?:the\s+)?dj(?:\s+mode)?"
    r"|(?:can\s+you\s+)?dj(?:\s+for\s+me|\s+something|\s+for\s+a\s+bit)?|surprise\s+me\s+with\s+(?:some\s+)?music"
    r"|play\s+(?:me\s+)?something(?:\s+good|\s+new|\s+different|\s+nice)?|play\s+(?:me\s+)?some\s+(?:good\s+)?music)"
    r"(?:\s+(?P<mood>" + _MOODY + r"|" + _FOR + r"))?", re.I)
_NOUN = r"(?:music|songs|tunes|vibes|mix|set|playlist|beats)"
_MOOD_ASK = re.compile(
    r"dj\s+(?:me\s+)?(?:some(?:thing)?\s+|a\s+)?(?P<m1>" + _MOODY + r")(?:\s+" + _NOUN + r")?"
    r"|(?:play|put\s+on|queue\s+up)\s+(?:me\s+)?(?:some(?:thing)?|a)\s+(?P<m2>" + _MOODY + r")(?:\s+" + _NOUN + r")?"
    r"|(?:play|put\s+on|queue\s+up)\s+(?:me\s+)?(?P<m3>" + _MOODY + r")\s+" + _NOUN +
    r"|(?:play|put\s+on)\s+(?:me\s+)?(?:some\s+)?(?:music|something|songs|tunes)\s+(?P<m4>" + _FOR + r")"
    r"|(?:i\s+(?:need|want)\s+)?(?:some\s+)?(?:music|songs|tunes)\s+(?P<m5>" + _FOR + r")", re.I)
_STOP = re.compile(r"(?:stop|end|turn\s+off|quit|cancel)\s+(?:the\s+)?dj(?:\s+(?:mode|set))?|dj\s+(?:mode\s+)?off|no\s+more\s+dj", re.I)
_MORE = re.compile(r"(?:dj,?\s+)?(?:play\s+)?more\s+(?:like\s+(?:this|that)(?:\s+(?:one|song|track))?|songs\s+like\s+(?:this|that)(?:\s+one)?)", re.I)
_CHANGE = re.compile(r"(?:dj,?\s+)?(?:(?:change|switch|mix)\s+it\s+up|(?:play\s+)?something\s+(?:else|different)"
                     r"|(?:play\s+)?(?:a\s+)?different\s+(?:mood|vibe|music))", re.I)


def dj_said(message: str, active: bool = False) -> Optional[Tuple[str, Dict[str, Any]]]:
    """`active`: a DJ set is on, so "change it up" and "more like this" are for it."""
    from ...services.dj import mood_in

    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please\s+)", "", said, flags=re.I)
    said = re.sub(r",?\s+(?:please|jarvis|for\s+me)$", "", said, flags=re.I)
    if not said:
        return None
    if _STOP.fullmatch(said):
        return "dj", {"action": "stop"}
    if _MORE.fullmatch(said) and (active or said.lower().startswith("dj")):
        return "dj", {"action": "more"}
    if _CHANGE.fullmatch(said) and (active or said.lower().startswith("dj")):
        return "dj", {"action": "change"}
    found = _START.fullmatch(said)
    if found:
        return "dj", {"action": "start", "mood": mood_in(found.group("mood") or "")}
    found = _MOOD_ASK.fullmatch(said)
    if found:
        words = next((found.group(g) for g in ("m1", "m2", "m3", "m4", "m5") if found.group(g)), "")
        mood = mood_in(words)
        if mood:
            return "dj", {"action": "start", "mood": mood}
    return None


def register(registry: ToolRegistry) -> None:
    from ...integrations.spotify import SpotifyError
    from ...services.dj import MOODS

    @registry.add(
        "dj",
        "JARVIS as a DJ on Spotify: builds a set of songs for a mood and plays it, saying what's on every few "
        "songs. action 'start' (mood: focus, chill, workout, party, happy, calm, mellow, gaming, morning -- or "
        "empty to pick from what the owner is doing and the time of day), 'more' (more like the song that's on), "
        "'change' (another mood), 'stop' (the DJ stops talking; the music keeps playing), 'status'. Use for "
        "'be my DJ', 'DJ something chill', 'play something for studying', 'more like this', 'change it up'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["start", "more", "change", "stop", "status"]},
            "mood": {"type": "string", "enum": [""] + list(MOODS)},
        }, "required": ["action"]},
        permission="media.control",
        risk=Risk.LOW,
        category="music",
        timeout=60.0,
    )
    async def dj(ctx, action: str = "start", mood: str = ""):
        service = ctx.get("dj")
        if service is None:
            return fail("The DJ isn't available in this build.")
        if action == "stop":
            was = await service.stop()
            return ok({"on": False}, "The DJ's done. The music keeps playing — say “pause” to stop it."
                      if was else "The DJ isn't on. Say “be my DJ” to start.")
        if action == "status":
            state = service.state()
            if not state["on"]:
                return ok(state, "The DJ isn't on. Say “be my DJ” to start.")
            playing = state["playing"]
            return ok(state, f"The DJ's playing a {state['label']} set: {playing.get('name', '')} by "
                             f"{playing.get('by', '')} right now.")
        try:
            if action == "more":
                started = await service.more_like_this()
            elif action == "change":
                started = await service.change()
            else:
                started = await service.start(mood)
        except SpotifyError as exc:
            return fail(str(exc))
        first, where = started["first"], (f" on {started['device']}" if started.get("device") else "")
        talk = (await service.config()).get("talk", True)
        if started.get("around"):
            head = (f"More like {started['around'].get('name', 'this')}: a {started['label']} set of {started['count']} "
                    f"songs{where}, starting with {first['name']} by {first['by']}.")
        else:
            head = (f"DJ JARVIS here. A {started['label']} set, {started['count']} songs{where}, starting with "
                    f"{first['name']} by {first['by']}.")
        tail = (" I'll say what's on every few songs." if talk else "") + \
            " Say “skip”, “more like this”, “change it up” or “stop the DJ”."
        return ok(started, head + tail)
