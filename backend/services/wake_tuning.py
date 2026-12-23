"""Wake word training and the mic room test (3.0, the owner's list 39 and 52).

At the PC, the owner presses Start on the tuning card. Only then does the microphone open (the wake word's own
detector, services in voice/hotword.py, which keeps no audio: just each 80 ms frame's loudness and its wake-word
score). Four steps, each a few seconds:

1. quiet   -- stay quiet: how loud the room is.
2. voice   -- read a sentence: how loud the owner's voice comes in over the room (the mic room test).
3. wake    -- say "Hey Jarvis" five times: how strongly the detector hears *this* voice in *this* room.
4. talk    -- read a sentence without the wake word: how high ordinary talk scores.

The wake threshold is then set between the quietest "Hey Jarvis" and the loudest ordinary talk -- only when the
owner presses "Use it", and it can be put back to the default. While tuning, the wake word doesn't wake JARVIS.
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.wake_tuning")

QUIET_S = 4.0
VOICE_S = 6.0
WAKE_TRIES = 5
WAKE_WINDOW_S = 3.5
TALK_S = 8.0
DEFAULT_THRESHOLD = 0.5
LOWEST, HIGHEST = 0.15, 0.85
VOICE_LINE = "The quick brown fox jumps over the lazy dog, and then it takes a nap in the sun."
TALK_LINE = "I'd like a coffee in a minute, and could someone check the weather for later today?"


def dbfs(rms: float) -> float:
    """An int16 frame's loudness in dB below full scale (-96 is silence)."""
    return -96.0 if rms <= 1.0 else round(20.0 * math.log10(rms / 32768.0), 1)


def _middle(values: List[float]) -> float:
    ordered = sorted(values)
    return ordered[len(ordered) // 2] if ordered else 0.0


def _upper(values: List[float], part: float = 0.9) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * part))] if ordered else 0.0


def room_verdict(room_db: float, voice_db: float) -> Tuple[str, str]:
    """(how the room and the voice are, what to do about it -- empty when nothing)."""
    gap = voice_db - room_db
    room = "quiet" if room_db < -55 else "a little noisy" if room_db < -42 else "noisy"
    if voice_db <= -90:
        return (f"The room is {room}, but no voice came through at all.",
                "Check the microphone is plugged in and not muted (Windows Sound settings, Input).")
    if voice_db > -3:
        return (f"The room is {room}; your voice is so loud it clips.",
                "Turn the microphone's input level down a little in Windows Sound settings, or sit a bit further away.")
    if gap >= 20:
        return f"The room is {room} and your voice comes in {gap:.0f} dB above it: that's good.", ""
    if gap >= 12:
        return (f"The room is {room}; your voice comes in {gap:.0f} dB above it: that works, just.",
                "Moving a little closer to the microphone, or turning its input level up, will make it more reliable.")
    return (f"The room is {room} and your voice is only {max(0, gap):.0f} dB above it: the microphone barely tells "
            "you apart.", "Move closer to the microphone, turn its input level up in Windows Sound settings, or "
            "turn down whatever is making noise.")


def pick_threshold(wake_peaks: List[float], talk_peak: float) -> Tuple[Optional[float], str]:
    """(the threshold to use, or None with why not)."""
    heard = [p for p in wake_peaks if p >= 0.05]
    if len(heard) < 3:
        return None, (f"Only {len(heard)} of your {len(wake_peaks)} “Hey Jarvis” were heard at all, which isn't "
                      "enough to tune from. Check the microphone (the room test above), then try again.")
    low = min(heard)
    if low <= talk_peak + 0.05:
        return None, ("Ordinary talk scored about as high as your quietest “Hey Jarvis”, so a lower setting would "
                      "wake JARVIS by mistake. The setting stays as it is; a quieter spot or a closer microphone "
                      "will help.")
    threshold = round(min(HIGHEST, max(LOWEST, (low + talk_peak) / 2)), 2)
    return threshold, ""


class WakeTuning:
    def __init__(self, services: Dict[str, Any], sleep=asyncio.sleep) -> None:
        self.services = services
        self._sleep = sleep
        self.frames: Optional[List[Tuple[float, float]]] = None
        self.started_it = False
        self.on = False
        self.room_db: Optional[float] = None
        self.voice_db: Optional[float] = None
        self.wake_peaks: List[float] = []
        self.talk_peak: Optional[float] = None

    def _hotword(self):
        hotword = self.services.get("hotword")
        if hotword is None:
            raise RuntimeError("The wake word isn't available on this PC.")
        return hotword

    def _tap(self, score: float, rms: float) -> None:
        if self.frames is not None:
            self.frames.append((float(score), float(rms)))

    async def begin(self) -> Dict[str, Any]:
        hotword = self._hotword()
        status = hotword.status()
        if not status.get("available"):
            raise RuntimeError("The wake word's listening parts aren't installed on this PC.")
        if status.get("suspended"):
            raise RuntimeError("The wake word is paused right now (a call or a game is on), so tuning can't listen. "
                               "Try again once it's over.")
        self.room_db = self.voice_db = self.talk_peak = None
        self.wake_peaks = []
        if not status.get("running"):
            started = await hotword.start()
            if not (started or {}).get("running"):
                raise RuntimeError((started or {}).get("detail") or "The microphone couldn't be opened.")
            self.started_it = True
        hotword.tuning = True                       # heard, scored, but doesn't wake JARVIS meanwhile
        if self._tap not in hotword.taps:
            hotword.taps.append(self._tap)
        self.on = True
        return {"on": True, "voice_line": VOICE_LINE, "talk_line": TALK_LINE, "tries": WAKE_TRIES,
                "device": status.get("device")}

    async def _collect(self, seconds: float) -> List[Tuple[float, float]]:
        if not self.on:
            raise RuntimeError("Press Start first.")
        self.frames = []
        await self._sleep(seconds)
        frames, self.frames = self.frames, None
        return frames or []

    async def quiet(self) -> Dict[str, Any]:
        frames = await self._collect(QUIET_S)
        self.room_db = dbfs(_middle([rms for _, rms in frames]))
        return {"room_db": self.room_db, "frames": len(frames)}

    async def voice(self) -> Dict[str, Any]:
        frames = await self._collect(VOICE_S)
        self.voice_db = dbfs(_upper([rms for _, rms in frames]))
        said, advice = room_verdict(self.room_db if self.room_db is not None else -96.0, self.voice_db)
        return {"voice_db": self.voice_db, "said": said, "advice": advice}

    async def wake(self) -> Dict[str, Any]:
        frames = await self._collect(WAKE_WINDOW_S)
        peak = round(max([score for score, _ in frames] or [0.0]), 3)
        self.wake_peaks.append(peak)
        return {"try": len(self.wake_peaks), "of": WAKE_TRIES, "peak": peak, "heard": peak >= 0.05}

    async def talk(self) -> Dict[str, Any]:
        frames = await self._collect(TALK_S)
        self.talk_peak = round(max([score for score, _ in frames] or [0.0]), 3)
        return {"talk_peak": self.talk_peak}

    def result(self) -> Dict[str, Any]:
        current = float(self._hotword().status().get("threshold") or DEFAULT_THRESHOLD)
        threshold, why_not = pick_threshold(self.wake_peaks, self.talk_peak or 0.0)
        heard = [p for p in self.wake_peaks if p >= 0.05]
        if threshold is None:
            said = why_not
        else:
            change = ("the same as now" if abs(threshold - current) < 0.01
                      else f"{'lower' if threshold < current else 'higher'} than now ({current:.2f})")
            said = (f"Your “Hey Jarvis” scored {min(heard):.2f} to {max(heard):.2f}; ordinary talk peaked at "
                    f"{self.talk_peak or 0:.2f}. The best setting for you is {threshold:.2f}, {change}.")
        return {"threshold": threshold, "current": current, "said": said, "wake_peaks": self.wake_peaks,
                "talk_peak": self.talk_peak, "room_db": self.room_db, "voice_db": self.voice_db}

    async def finish(self, use: bool) -> Dict[str, Any]:
        """Ends the tuning (the microphone goes back to how it was) and, with `use`, keeps the new setting."""
        outcome = self.result() if self.wake_peaks else {"threshold": None, "said": ""}
        await self.stop()
        if use and outcome.get("threshold") is not None:
            await self.set_threshold(float(outcome["threshold"]))
            outcome["used"] = True
        return outcome

    async def set_threshold(self, value: float) -> float:
        value = round(min(0.99, max(0.05, float(value))), 2)
        store = self.services["settings_store"]
        stored = await store.get("voice", {}) or {}
        await store.set("voice", {**stored, "wake_threshold": value}, actor="owner")
        hotword = self.services.get("hotword")
        if hotword is not None:
            hotword._threshold = value                # takes effect at once, without restarting it
        audit = self.services.get("audit")
        if audit is not None:
            try:
                await audit.record("voice.wake_threshold", "wake word", {"value": value, "why": "wake word tuning"})
            except Exception:
                logger.debug("couldn't note the change", exc_info=True)
        return value

    async def stop(self) -> None:
        hotword = self.services.get("hotword")
        self.frames = None
        self.on = False
        if hotword is None:
            return
        hotword.tuning = False
        if self._tap in getattr(hotword, "taps", []):
            hotword.taps.remove(self._tap)
        if self.started_it:
            self.started_it = False
            try:
                await hotword.stop()                  # it was off before: off again
            except Exception:
                logger.info("the wake word couldn't be stopped after tuning", exc_info=True)
