"""3.0 (83, the owner's list): the audio switcher's words -- "switch to my Beats" moves the PC's sound to them.

The switching itself is the sound_output tool (computer_tools.py, through Windows' own Core Audio); these are only
the plain ways of saying it, so it happens at once with no model. "Switch the sound to X" / "play it through X" always
mean sound. "Switch to my X" could mean anything ("switch to my work profile"), so it's only taken when X is the name
of one of the PC's speakers or headsets, or a paired Bluetooth one (connected first if it isn't).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

# Only words that plainly mean sound: "move it to the left" is a window, "put it on my calendar" isn't a speaker.
_SOUND = r"(?:the\s+)?(?:sound|audio|audio\s+output|sound\s+output|output|music)"
_PLAIN = re.compile(
    rf"(?:switch|change|move|send|swap)\s+{_SOUND}\s+(?:over\s+)?to\s+(?:my\s+|the\s+)?(?P<a>.+)"
    rf"|play\s+(?:{_SOUND}|it|everything)\s+(?:through|out\s+of|over)\s+(?:my\s+|the\s+)?(?P<b>.+)"
    r"|use\s+(?:my\s+|the\s+)?(?P<c>.+?)\s+for\s+(?:the\s+)?(?:sound|audio)"
    r"|(?:play\s+through|listen\s+(?:through|on))\s+(?:my\s+|the\s+)(?P<d>.+)", re.I)
_MAYBE = re.compile(r"(?:switch|change|move|swap)\s+(?:over\s+)?to\s+(?:my\s+|the\s+)(?P<e>.+)", re.I)
_WHICH = re.compile(
    r"what\s+am\s+i\s+(?:playing|listening)\s+(?:through|on)|where'?s\s+(?:the\s+)?(?:sound|audio)\s+(?:coming\s+out|going)"
    r"(?:\s+of)?|which\s+(?:speakers?|output|headphones?)\s+am\s+i\s+using|what'?s\s+(?:my\s+|the\s+)?(?:sound|audio)\s+"
    r"(?:coming\s+out\s+of|playing\s+(?:through|on))|(?:list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:sound|audio)\s+"
    r"(?:devices|outputs)", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you)\s+)?", "", said,
                  flags=re.I)
    return re.sub(r"\s+(?:please|for\s+me|now|instead)$", "", said, flags=re.I).strip()


def _device(words: str) -> str:
    return words.strip(" .,")


# Words that only ever mean something sound comes out of: no need to look the device up.
_AUDIO = re.compile(r".*\b(?:headphones?|headsets?|speakers?|earbuds?|earphones?|airpods?|soundbar|"
                    r"sound\s*bar|bluetooth\s+speaker)\b.*", re.I)
_SEEN: Dict[str, Any] = {"at": -1e9, "names": []}
SEEN_S = 60.0


async def _names() -> list:
    """The PC's speakers and headsets and its paired Bluetooth devices, looked up at most once a minute."""
    import time

    from ...services import peripherals as p

    if time.monotonic() - _SEEN["at"] < SEEN_S:
        return _SEEN["names"]
    names: list = []
    try:
        names += [d["name"] for d in (await p.sound_devices("output"))["devices"]]
    except Exception:
        pass
    try:
        names += [d["name"] for d in await p.bluetooth_devices()]
    except Exception:
        pass
    _SEEN.update(at=time.monotonic(), names=names)
    return names


async def _known(name: str) -> bool:
    """A speaker or headset the PC has, or a paired Bluetooth one, with a name like this."""
    from ...services import peripherals as p

    if _AUDIO.fullmatch(name):
        return True
    return p.best_match(name, await _names()) is not None


async def sound_match(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _said(message)
    if not said or len(said) > 80:
        return None
    if _WHICH.fullmatch(said):
        return "sound_output", {}
    found = _PLAIN.fullmatch(said)
    if found:
        name = next(g for g in found.groups() if g)
        return "sound_output", {"device": _device(name)}
    found = _MAYBE.fullmatch(said)
    if found and await _known(found.group("e")):
        return "sound_output", {"device": _device(found.group("e"))}
    return None


__all__ = ["sound_match"]
