"""Two claps, heard on this PC (3.0, the owner's list 82): clap twice, then say "wake up, Jarvis".

A clap is short and sharp: the sound jumps up from the room's own level in a hundredth of a second and has died
away again within about a tenth. Talk, music and a closing door do one or the other, rarely both. Two of them, a
fifth of a second to most of a second apart, with quiet before the first and no third straight after, are a double
clap: applause and a beat are three or more, so they never count.

The microphone's sound is looked at here in memory, 10 ms at a time, and nothing is kept: only when the last few
claps were. Used by the closed-JARVIS listener (voice/wake_listener.py) and by the running one (voice/hotword.py):
after a double clap the name is listened for more readily for a few seconds, and the words are looked at once even
if the name scored low. With "only after two claps" on, the closed listener opens JARVIS only that way.
"""
from __future__ import annotations

from collections import deque
from typing import Deque, Optional

import numpy as np

MIN_LEVEL = 1500.0        # a clap is at least this loud (RMS of 16-bit samples, over 10 ms)
RISE = 5.0                # ... and this many times the room's own level
SHARP = 3.0               # ... and this many times the 10 ms before it
PEAK_BLOCKS = 3           # its loudest moment is within its first 30 ms
DECAY = 0.3               # it has fallen to this much of that ...
LONGEST_BLOCKS = 15       # ... within 150 ms, or it wasn't a clap
GAP_MIN, GAP_MAX = 0.12, 0.8
QUIET_BEFORE_S = 1.0      # no clap this long before the first of the two
CLAP_WINDOW_S = 8.0       # after two claps, how long the name is listened for more readily
CLAP_LOOK_AFTER_S = 3.0   # and when, if it hasn't been heard yet, the words are looked at anyway
CLAPPED_CANDIDATE = 0.01  # the wake-word score worth a closer look in that time (0.04 otherwise)


class ClapDetector:
    """feed() the microphone's samples as they come; it returns True once a double clap is certain."""

    def __init__(self, sample_rate: int = 16000, block_s: float = 0.01):
        self.rate = int(sample_rate)
        self.block = max(1, int(sample_rate * block_s))
        self.t = 0.0                                   # seconds of sound fed so far
        self.floor = 200.0                             # the room's own level, followed slowly
        self.prev = 0.0
        self._clap: Optional[dict] = None              # a sound that may be a clap, being watched
        self.claps: Deque[float] = deque(maxlen=8)     # when the last claps began
        self._pending: Optional[float] = None          # the second of two claps, waiting for no third
        self._wait = 0.0
        self._carry = np.zeros(0, dtype=np.int16)

    def feed(self, samples) -> bool:
        data = np.concatenate([self._carry, np.asarray(samples, dtype=np.int16).reshape(-1)])
        whole = len(data) // self.block * self.block
        self._carry = data[whole:]
        heard = False
        if whole:
            blocks = data[:whole].astype(np.float32).reshape(-1, self.block)
            for level in np.sqrt((blocks ** 2).mean(axis=1)):
                heard = self._step(float(level)) or heard
                self.t += self.block / self.rate
        return heard

    def _step(self, level: float) -> bool:
        clap = self._clap
        if clap is None:
            if level >= max(MIN_LEVEL, self.floor * RISE) and level >= max(self.prev, 1.0) * SHARP:
                self._clap = {"start": self.t, "peak": level, "blocks": 1}
            else:
                self.floor += (level - self.floor) * (0.05 if level < self.floor else 0.01)
        else:
            clap["blocks"] += 1
            if clap["blocks"] <= PEAK_BLOCKS:
                clap["peak"] = max(clap["peak"], level)
            if clap["blocks"] >= 2 and level < clap["peak"] * DECAY:
                self._clap = None
                self._clapped(clap["start"])
            elif clap["blocks"] > LONGEST_BLOCKS:
                self._clap = None                      # it went on: talk, music, a door -- not a clap
        self.prev = level
        if self._pending is not None and self.t - self._pending >= self._wait:
            self._pending = None
            return True
        return False

    def _clapped(self, at: float) -> None:
        earlier = [c for c in self.claps if at - c <= GAP_MAX + QUIET_BEFORE_S]
        self.claps.append(at)
        if self._pending is not None:                  # a third: applause or a beat, not a signal
            self._pending = None
            return
        if not earlier:
            return
        first = earlier[-1]
        gap = at - first
        before = [c for c in earlier[:-1] if first - c <= QUIET_BEFORE_S]
        if GAP_MIN <= gap <= GAP_MAX and not before:
            self._pending, self._wait = at, max(0.5, gap * 1.5)


__all__ = ["ClapDetector", "CLAP_WINDOW_S", "CLAP_LOOK_AFTER_S", "CLAPPED_CANDIDATE"]
