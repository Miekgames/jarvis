""""Orion" as the wake word (3.0), on this PC, without a model trained on the name.

openWakeWord only ships models for the names it was trained on ("Hey Jarvis", "Alexa"...), and there is none for
"Orion". So the name is found the way the "look closer" step already found "wake up, Jarvis": by the words. The
microphone's sound is cut into things said (a rise in loudness over the room, ending in a pause), and the opening
of each -- the name comes first when someone speaks to ORION -- is turned into words on this PC (the Whisper model
ORION already uses for commands). The name at the start of it ("Orion", "Hey Orion, ...") is the wake word; the
name anywhere else ("I told Orion") isn't.

`NameSpotter` stands where the openWakeWord model stood in the listening loop: `predict(frame)` gives a score for
each 80 ms frame (1.0 for a couple of frames once the name has been found, 0.0 otherwise) and `reset()` starts
over. What it heard -- the whole of what was said, from just before the name -- is kept for the command, so
"Orion, what's the time" said in one breath loses nothing.

Nothing is recorded to disk; the sound is in memory for the length of one sentence.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable, Dict, List, Optional

from . import wake_phrase

SAMPLE_RATE = 16000
FRAME = 1280                                   # 80 ms, what the listening loop reads
KEY = "orion"

OPENING_S = 1.6                                # how much of what was said is looked at: the name is in it
END_S = 0.32                                   # a pause this long ends it
MIN_SPEECH_S = 0.16                            # shorter than this isn't a word (a knock, a click)
LEAD_S = 0.32                                  # kept from before the loudness rose: the start of the name
KEEP_S = 12.0                                  # the longest anything said is kept for
EVERY_S = 0.6                                  # not looked at more often than this
HIT_FRAMES = 3                                 # frames the score stays at 1.0 once the name is found
LOUD_MIN, LOUD_TIMES = 140.0, 3.2              # louder than this (int16 RMS) and this many times the room: talk
QUIET_MIN, QUIET_TIMES = 40.0, 2.6             # the same when quiet voices are heard (2.5.1's quieter mic, on by default)


KEEP_PART, KEEP_TIMES = 0.6, 1.7               # once talk has started, it goes on while above this (the soft parts)


def _loud(level: float, floor: float, quiet: bool, going: bool = False) -> bool:
    """Talk, by loudness: a higher bar to start than to go on, so the soft middle of a quiet word isn't a pause."""
    least, times = (QUIET_MIN, QUIET_TIMES) if quiet else (LOUD_MIN, LOUD_TIMES)
    if going:
        return level > max(least * KEEP_PART, floor * KEEP_TIMES)
    return level > max(least, floor * times)


def _rms(frame) -> float:
    import numpy as np

    audio = frame.astype(np.float32)
    return float(np.sqrt((audio ** 2).mean())) if len(audio) else 0.0


def said_to(text: str) -> Optional[str]:
    """Was ORION spoken to? What was said after the name ("" for the name alone), or None."""
    return wake_phrase.called(text)


class NameSpotter:
    """Finds "Orion" at the start of what's said, by its words. Used from the listening thread only."""

    key = KEY

    def __init__(self, transcribe: Callable[..., str], frame: int = FRAME, rate: int = SAMPLE_RATE,
                 on_phrase: Optional[Callable[[], None]] = None, quiet: Optional[Callable[[], bool]] = None) -> None:
        # transcribe(samples float32 16 kHz) -> text. It may take a moment: it runs on a thread of its own.
        # on_phrase: "wake up, Orion" was said (the name at the end), for whoever opens things up.
        self._transcribe = transcribe
        self._on_phrase = on_phrase
        self._quiet_on = quiet or (lambda: True)
        self._frame_s = frame / float(rate)
        self._rate = rate
        self._lock = threading.Lock()
        self._busy = False
        self._last_look = 0.0
        self._floor = 30.0                     # how loud the room is (int16 RMS), learnt as it listens
        self.heard: List = []                  # what was said, for the command: set when the name is found
        self.after: Optional[str] = None       # the words after the name, in the opening that was looked at
        self.since = 0                         # frames heard after that opening
        self.reset()

    # -- the listening loop's side ------------------------------------------------------------------------------
    def reset(self) -> None:
        with self._lock:
            self._lead = deque(maxlen=max(1, int(round(LEAD_S / self._frame_s))))
            self._frames: List = []
            self._speaking = False
            self._speech = 0
            self._quiet = 0
            self._looked_at = -1                # frames in `_frames` when the opening was sent to be looked at
            self._utterance = 0                 # which thing said this is: a late answer for an old one is dropped
            self._found = None                  # (utterance, words after the name) from the looking thread
            self._hit = 0

    def predict(self, frame) -> Dict[str, float]:
        level = _rms(frame)
        quiet = bool(self._quiet_on())
        loud = _loud(level, self._floor, quiet, going=self._speaking)
        if not self._speaking and not _loud(level, self._floor, quiet):
            self._floor = self._floor * 0.98 + min(level, 400.0) * 0.02      # the room, learnt only between talk
        with self._lock:
            if not self._speaking:
                self._lead.append(frame)
                if loud:
                    self._speaking, self._speech, self._quiet = True, 1, 0
                    self._frames = list(self._lead)
                    self._looked_at = -1
                    self._utterance += 1
            else:
                self._frames.append(frame)
                if loud:
                    self._speech, self._quiet = self._speech + 1, 0
                else:
                    self._quiet += 1
                if len(self._frames) * self._frame_s > KEEP_S:
                    del self._frames[: len(self._frames) - int(KEEP_S / self._frame_s)]
                opening = int(OPENING_S / self._frame_s) + len(self._lead)
                ended = self._quiet * self._frame_s >= END_S
                if (self._looked_at < 0 and self._speech * self._frame_s >= MIN_SPEECH_S
                        and (ended or len(self._frames) >= opening)):
                    self._looked_at = len(self._frames)
                    self._look(list(self._frames[:opening]), self._utterance)
                if ended:
                    self._speaking = False
                    self._lead.clear()
            found, self._found = self._found, None
            if found is not None and found[0] == self._utterance:
                self.heard = list(self._frames)
                self.after = found[1]
                self.since = max(0, len(self._frames) - max(self._looked_at, 0))
                self._hit = HIT_FRAMES
            score = 1.0 if self._hit > 0 else 0.0
            self._hit = max(0, self._hit - 1)
        return {KEY: score}

    # -- looking at the words, off the listening thread ---------------------------------------------------------
    def _look(self, frames: List, utterance: int) -> None:
        now = time.monotonic()
        if self._busy or now - self._last_look < EVERY_S or not frames:
            return                              # still looking at the last one: the room is busy talking
        self._busy, self._last_look = True, now

        def run() -> None:
            try:
                import numpy as np

                samples = np.concatenate(frames).astype(np.float32) / 32768.0
                text = self._transcribe(samples) or ""
                if self._on_phrase is not None and wake_phrase.is_wake_phrase(text):
                    self._on_phrase()
                    return
                after = said_to(text)
                if after is not None:
                    with self._lock:
                        self._found = (utterance, after)
            except Exception:
                pass
            finally:
                self._busy = False

        threading.Thread(target=run, name="orion-name-spotter", daemon=True).start()


class SpeechEnds:
    """For listening while ORION is closed ("wake up, Orion"): a middling score on the frame where something short
    was said and a pause followed, so the words are looked at -- only then. Same `predict`/`reset` as a model."""

    key = KEY
    SCORE = 0.3                                # worth a closer look; not "the name was certainly said"
    LONGEST_S = 3.5                            # "wake up, Orion" is short: a long stretch of talk isn't it

    def __init__(self, frame: int = FRAME, rate: int = SAMPLE_RATE, quiet: bool = False) -> None:
        self._frame_s = frame / float(rate)
        self._quiet_on = quiet
        self._floor = 30.0
        self.reset()

    def reset(self) -> None:
        self._speech, self._quiet, self._length, self._speaking = 0, 0, 0, False

    def predict(self, frame) -> Dict[str, float]:
        level = _rms(frame)
        loud = _loud(level, self._floor, self._quiet_on, going=self._speaking)
        if not self._speaking and not loud:
            self._floor = self._floor * 0.98 + min(level, 400.0) * 0.02
        score = 0.0
        if loud:
            if not self._speaking:
                self._speaking, self._speech, self._length = True, 0, 0
            self._speech, self._quiet = self._speech + 1, 0
        elif self._speaking:
            self._quiet += 1
        if self._speaking:
            self._length += 1
            if self._quiet * self._frame_s >= END_S:
                said = self._speech * self._frame_s
                if MIN_SPEECH_S <= said and self._length * self._frame_s <= self.LONGEST_S:
                    score = self.SCORE
                self._speaking = False
        return {KEY: score}
