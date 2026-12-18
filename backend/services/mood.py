"""Time-of-day mood: how JARVIS sounds and moves at this hour.

Late at night (10 PM to 5 AM) it is a little sleepy: slower, lower and quieter speech, short soft lines, and on
screen the rings turn slowly and the glow dims. Mornings are brighter and quicker. The hour is the PC's own
clock, since that is where JARVIS runs.

Only the manner changes. Confirmations, warnings and safety steps are the same in every mood, and the setting
"mood" can turn it off or hold one mood ({"mode": "auto" | "off" | "morning" | "day" | "evening" | "night"}).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, Optional

SETTING = "mood"
MOODS = ("morning", "day", "evening", "night")
MODES = ("auto", "off") + MOODS
DEFAULT = {"mode": "auto"}

# The test hook: tests (and a check of the screen) can wind the clock to any hour.
_clock: Callable[[], datetime] = datetime.now


def set_clock(clock: Optional[Callable[[], datetime]] = None) -> None:
    """Use `clock` for the time of day (None puts the real clock back)."""
    global _clock
    _clock = clock or datetime.now


def now() -> datetime:
    return _clock()


def mood_at(when: datetime) -> str:
    """The mood for a time of day: night 10 PM - 5 AM, morning 5 - 11 AM, day 11 AM - 5 PM, evening 5 - 10 PM."""
    hour = when.hour + when.minute / 60
    if hour >= 22 or hour < 5:
        return "night"
    if hour < 11:
        return "morning"
    if hour < 17:
        return "day"
    return "evening"


def mode_of(setting: Any) -> str:
    mode = str((setting or {}).get("mode") or "auto").strip().lower() if isinstance(setting, dict) else "auto"
    return mode if mode in MODES else "auto"


def current(setting: Any, when: Optional[datetime] = None) -> Optional[str]:
    """The mood now, or None when the owner turned it off."""
    mode = mode_of(setting)
    if mode == "off":
        return None
    if mode in MOODS:
        return mode
    return mood_at(when or now())


# How the voice changes: a rate multiplier, pitch in Hz and volume in percent (edge-tts's own units).
VOICE: Dict[str, Dict[str, float]] = {
    "morning": {"rate": 1.06, "pitch": 1, "volume": 0},
    "day": {"rate": 1.0, "pitch": 0, "volume": 0},
    "evening": {"rate": 0.96, "pitch": -1, "volume": -5},
    "night": {"rate": 0.88, "pitch": -4, "volume": -18},
}
NEUTRAL = {"rate": 1.0, "pitch": 0, "volume": 0}

# What the model is told (nothing in the day: that's its normal manner).
WORDING: Dict[str, str] = {
    "morning": "It's morning. Be bright and quick: get to the point, with a little energy.",
    "day": "",
    "evening": "It's evening. Be a little calmer and unhurried.",
    "night": ("It's late at night. Sound a bit sleepy: short, soft lines and fewer words; now and then something "
              "like \"mm, it's late\"; if the owner is still going, you can gently suggest wrapping up for the "
              "night. This is manner only: never skip, shorten or soften a confirmation, a warning or a safety "
              "step because of it, and still do the whole job."),
}


def voice_for(mood: Optional[str]) -> Dict[str, float]:
    return dict(VOICE.get(mood or "", NEUTRAL))


def voice_args(mood: Optional[str], rate: float = 1.0) -> Dict[str, str]:
    """edge-tts arguments for this mood on top of the owner's own speed ("+0%", "-4Hz", "-18%")."""
    voice = voice_for(mood)
    percent = int(round((float(rate or 1.0) * voice["rate"] - 1.0) * 100))
    return {"rate": f"{percent:+d}%", "pitch": f"{int(voice['pitch']):+d}Hz", "volume": f"{int(voice['volume']):+d}%"}


def prompt_line(setting: Any, when: Optional[datetime] = None) -> str:
    return WORDING.get(current(setting, when) or "", "")


def describe(setting: Any, when: Optional[datetime] = None) -> Dict[str, Any]:
    """What the screen needs: the mood, how it was picked, the voice, and the PC's time it was worked out from."""
    at = when or now()
    mood = current(setting, at)
    return {"mood": mood, "mode": mode_of(setting), "voice": voice_for(mood),
            "pc_time": at.strftime("%Y-%m-%dT%H:%M:%S")}
