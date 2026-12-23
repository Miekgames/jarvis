"""JARVIS answering its wake word out loud, from the PC itself.

The PC hears "Jarvis", but the reply used to be spoken by a browser tab. With
no tab open, a tab whose sound the browser blocks after a reload, a tab with
voice off, or the phone's tab holding the speaker, the reply was silent. "I
didn't catch that" was only a pop-up. It looked like JARVIS ignoring its name.

So the PC answers its own wake word:
  - a short chime the moment the name is heard, so you know it's listening;
  - the reply, spoken from the PC's speakers;
  - "Sorry, I didn't catch that" out loud when nothing usable followed.

Talking over it stops it, the same way as before: the wake word asks for
silence, and this listens for that.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any, Callable, Optional

from ..core.events import Events, bus

logger = logging.getLogger("jarvis.pc_speaker")

RATE = 48000
CHANNELS = 2
CHUNK_S = 0.05                 # how often playback checks for "stop"
CHIME_S = 0.22                 # the chime's length; the command recording skips it
CHIME_LEVEL = 0.18             # quiet: a cue, not an alarm
NOT_CAUGHT = "Sorry, I didn't catch that."


def _chime_pcm(notes=((880.0, 0.09), (1320.0, 0.13))) -> bytes:
    """Soft notes, 48 kHz 16-bit stereo: rising for "listening", falling for "never mind"."""
    import numpy as np

    out = []
    for freq, length in notes:
        t = np.arange(int(RATE * length)) / RATE
        tone = np.sin(2 * np.pi * freq * t)
        fade = np.minimum(1.0, np.minimum(t, length - t) / 0.012)      # no clicks
        out.append(tone * fade)
    wave = (np.concatenate(out) * CHIME_LEVEL * 32767).astype(np.int16)
    return np.repeat(wave[:, None], CHANNELS, axis=1).tobytes()


def _louder(pcm: bytes, volume: float) -> bytes:
    """The "volume" voice setting, 0 to 1."""
    if volume >= 0.999:
        return pcm
    import numpy as np

    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) * max(0.0, volume)
    return samples.astype(np.int16).tobytes()


class PcSpeaker:
    def __init__(self, voice: Any, settings_store: Any):
        self.voice = voice
        self.settings_store = settings_store
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._chime: Optional[bytes] = None
        self.playing = False
        self.chime_until = 0.0              # when the chime is over: the recording starts after it
        self.last_spoken = ""               # what the last reply said out loud (the follow-up reads it)
        self._unsubscribe = bus.subscribe(Events.SPEAKING_STOP, self._on_stop)

    # -- whether it's on ------------------------------------------------------------------
    def _voice(self) -> dict:
        return (self.settings_store.get_cached("voice", {}) or {}) if self.settings_store is not None else {}

    def _mood(self):
        from ..services import mood

        if self.settings_store is None:
            return None
        try:
            return mood.current(self.settings_store.get_cached(mood.SETTING, mood.DEFAULT))
        except Exception:
            return None

    @property
    def enabled(self) -> bool:
        """On unless "voice replies" or "speaking from the PC" is switched off."""
        voice = self._voice()
        return bool(voice.get("enabled", True)) and bool(voice.get("pc_speaks", True)) and self.available()

    @staticmethod
    def available() -> bool:
        try:
            import sounddevice as sd

            sd.query_devices(kind="output")
            return True
        except Exception:
            return False

    # -- sounds ---------------------------------------------------------------------------
    def chime(self) -> float:
        """The "I heard you" cue. Returns at once (it plays on its own thread)
        with how long it lasts, so the recording can start after it."""
        if not self.enabled:
            return 0.0
        if self._chime is None:
            self._chime = _chime_pcm()
        self.chime_until = time.monotonic() + CHIME_S + 0.05
        threading.Thread(target=self._play, args=(self._chime, False), name="jarvis-chime", daemon=True).start()
        return CHIME_S + 0.05

    def closing(self) -> None:
        """Woken, but nothing was said: a falling tone, "never mind". Not a
        spoken apology every time something sounded a bit like "Jarvis"."""
        if self.enabled:
            pcm = _chime_pcm(((1320.0, 0.09), (880.0, 0.13)))
            threading.Thread(target=self._play, args=(pcm, False), name="jarvis-closing", daemon=True).start()

    def missed(self, problem: str) -> Optional[str]:
        """What to do when nothing usable followed the wake word: "closing"
        when nothing was said, "sorry" when something was but couldn't be
        made out (or speech-to-text failed)."""
        if not self.enabled:
            return None
        return "closing" if "nothing was said" in (problem or "") else "sorry"

    async def say(self, text: str) -> bool:
        """Speak `text` from the PC. False if it couldn't (off, no speakers, no voice)."""
        if not self.enabled or not (text or "").strip() or self.voice is None:
            return False
        from ..integrations.discord_voice import for_the_ear, mp3_to_pcm, speakable

        # Read like speech (no "**", links or check boxes), and a long answer
        # is cut to its first sentences -- the whole of it is on the screen.
        spoken = speakable(for_the_ear(text)).replace("The rest is in our messages.", "The rest is on the screen.")
        # What was actually said out loud (a long reply is cut short): a question at the end of the written
        # reply that wasn't spoken isn't one to listen for an answer to.
        self.last_spoken = spoken
        if not spoken:
            return False
        settings = self._voice()
        try:
            rate = float(settings.get("rate", 1.0) or 1.0)
            hour_mood = self._mood()
            if hour_mood and hour_mood != "day":       # the time-of-day mood: sleepy late at night (services/mood.py)
                from ..services import mood

                shaped = mood.voice_args(hour_mood, rate)
                mp3 = await self.voice.synthesise(spoken, rate=rate, pitch=shaped["pitch"], volume=shaped["volume"],
                                                  rate_arg=shaped["rate"])
            else:
                mp3 = await self.voice.synthesise(spoken, rate=rate)
            pcm = await asyncio.get_event_loop().run_in_executor(None, mp3_to_pcm, mp3)
        except Exception as exc:
            logger.warning("couldn't make the reply into speech: %s", exc)
            return False
        pcm = _louder(pcm, float(settings.get("volume", 1.0) if settings.get("volume") is not None else 1.0))
        # 3.0 one voice: the PC's speakers take their turn -- a screen saying something else stops; a screen
        # already saying this same line is left to say it (it's being said, so True).
        take = getattr(self.voice, "take_floor", None)
        if take is not None and not take("pc", spoken):
            return True
        still = (lambda: getattr(self.voice, "floor_holder", "pc") == "pc") if take is not None else None
        # What's coming out of the speakers, so the wake word can tell JARVIS
        # saying its own name apart from being talked over.
        self.voice.speaking_elsewhere(spoken)
        try:
            return await asyncio.get_event_loop().run_in_executor(None, self._play, pcm, True, still)
        finally:
            release = getattr(self.voice, "release_floor", None)
            if release is None or release("pc"):
                self.voice.done_speaking_elsewhere()       # (not when a screen took over: that one is talking now)

    def stop(self) -> None:
        self._stop.set()

    async def _on_stop(self, event) -> None:
        if self.playing:
            logger.info("talked over: stopping")
            self.stop()

    # -- playback -------------------------------------------------------------------------
    def _play(self, pcm: bytes, is_speech: bool, still: Optional[Callable[[], bool]] = None) -> bool:
        """Blocking: plays 48 kHz 16-bit stereo PCM, stopping early on stop() -- or, for a reply, as soon as `still`
        says another place started speaking (3.0 one voice)."""
        import numpy as np
        import sounddevice as sd

        with self._lock:                         # one thing at a time out of the speakers
            self._stop.clear()
            self.playing = is_speech
            samples = np.frombuffer(pcm, dtype=np.int16).reshape(-1, CHANNELS)
            step = int(RATE * CHUNK_S)
            try:
                with sd.OutputStream(samplerate=RATE, channels=CHANNELS, dtype="int16") as stream:
                    for start in range(0, len(samples), step):
                        if self._stop.is_set() or (still is not None and not still()):
                            return False
                        stream.write(samples[start:start + step])
                return True
            except Exception as exc:
                logger.warning("couldn't play through the PC's speakers: %s", exc)
                return False
            finally:
                self.playing = False

    def close(self) -> None:
        self.stop()
        try:
            self._unsubscribe()
        except Exception:
            pass
