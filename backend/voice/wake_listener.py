"""Waits for "wake up, Orion" while ORION is closed, and opens it in the browser (2.4).

    pythonw -m backend.voice.wake_listener --config data/wake_listener.json

A small program of its own, started when you sign in to Windows and only when it's switched on (Settings -> Voice).

  * While ORION is running it does nothing but look, every few seconds, whether ORION is still there: the
    microphone stays closed, because ORION listens for itself.
  * While ORION is closed it listens for the name on this PC. Nothing is recorded or kept, and it never uses the
    network: the last seconds of sound are in memory only and are thrown away.
  * Switched off, or ORION's listening paused: it stops, or keeps the microphone closed until the pause is over.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .claps import CLAP_LOOK_AFTER_S, CLAP_WINDOW_S, CLAPPED_CANDIDATE, ClapDetector
from .wake_phrase import AFTER_S, BEFORE_S, CANDIDATE, EVERY_S, is_wake_phrase

logger = logging.getLogger("orion.wake_listener")
ROOT = Path(__file__).resolve().parents[2]

SAMPLE_RATE, FRAME = 16000, 1280
LOOK_EVERY_S = 4.0            # is ORION running, and what does the settings file say?
GONE_AFTER = 2                # looks in a row without an answer before the microphone opens
OPEN_WITHIN_S = 240.0         # how long ORION gets to start before this listens again
OPEN_MIC_AGAIN_S = 15.0


def read_config(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def paused(config: Dict[str, Any], now: float) -> bool:
    """The owner's own "stop listening": for a while, or (-1) until told."""
    until = float(config.get("hold_until") or 0)
    return until == -1.0 or until > now


def orion_is_up(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as answer:
            return answer.status == 200
    except Exception:
        return False


def on_a_call() -> bool:
    try:
        from .hotword import apps_using_microphone, call_app

        return bool(call_app(apps_using_microphone()))
    except Exception:
        return False


def open_orion(config: Dict[str, Any]) -> None:
    """Start ORION the way signing in to Windows does (scripts/autostart.py): it opens in the browser once it's up."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([sys.executable, str(ROOT / "scripts" / "autostart.py"), "run", "--delay", "0"],
                     cwd=str(ROOT), creationflags=flags, close_fds=True)


class Ears:
    """The models and the microphone. Made only when ORION is closed, so this costs next to nothing otherwise."""

    def __init__(self, config: Dict[str, Any]):
        from .hotword import MODELS
        from .light_imports import wake_word

        self.config = config
        self._whisper = None
        key = config.get("model") or "orion"
        if key not in MODELS or MODELS[key] is None:
            # "Orion" (3.0): no model knows the name, so the words are looked at whenever something short was said.
            from .name_spotter import SpeechEnds

            self.model = SpeechEnds()
            return
        wake_word()
        from openwakeword.model import Model

        self.model = Model(wakeword_models=[MODELS[key]], inference_framework="onnx")

    def score(self, frame) -> float:
        return float(max(self.model.predict(frame).values()))

    def forget(self) -> None:
        self.model.reset()

    def words(self, samples) -> str:
        import numpy as np

        if self._whisper is None:
            from .light_imports import speech_to_text

            # Only what's on this PC already: this never downloads anything.
            self._whisper = speech_to_text().WhisperModel(self.config.get("whisper") or "base.en", device="cpu",
                                                          compute_type="int8", local_files_only=True)
        segments, _ = self._whisper.transcribe(samples.astype(np.float32) / 32768.0, language="en", beam_size=1,
                                               vad_filter=False, condition_on_previous_text=False,
                                               initial_prompt="Orion.")
        return " ".join(s.text for s in segments).strip()

    def microphone(self):
        import sounddevice as sd

        from .hotword import choose_device, probe_devices

        device = self.config.get("device")
        if device is None:
            picked = choose_device(probe_devices(duration=0.4), preferred=self.config.get("device_proven"))
            if picked is None:
                raise OSError("no microphone could be opened")
            device = picked["index"]
        return sd.InputStream(device=device, samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME)


class Listener:
    def __init__(self, config_path: Path, *, ears: Callable[[Dict[str, Any]], Any] = Ears,
                 is_up: Callable[[int], bool] = orion_is_up, launch: Callable[[Dict[str, Any]], None] = open_orion,
                 busy: Callable[[], bool] = on_a_call, look_every: float = LOOK_EVERY_S):
        self.path = Path(config_path)
        self.config = read_config(self.path)
        self.status_path = self.path.with_suffix(".status.json")
        self._make_ears, self._is_up, self._launch, self._busy = ears, is_up, launch, busy
        self.look_every = look_every
        self.misses = 0               # looks in a row that found ORION closed
        self.calling = False
        self._said: Dict[str, Any] = {}
        self._stop = threading.Event()

    # -- what it's doing, for Settings ------------------------------------------------------
    def say(self, state: str, detail: str = "") -> None:
        now = time.time()
        if self._said.get("state") == state and now - self._said.get("at", 0) < 20:
            return
        if self._said.get("state") != state:
            logger.info("%s%s", state, f": {detail}" if detail else "")
        self._said = {"state": state, "detail": detail, "at": now, "pid": os.getpid()}
        try:
            self.status_path.write_text(json.dumps(self._said), encoding="utf-8")
        except OSError:
            pass

    def look(self) -> None:
        """The settings file, whether ORION is running, and whether a call has the microphone."""
        self.config = read_config(self.path)
        if self._is_up(int(self.config.get("port") or 8000)):
            self.misses = 0
        else:
            self.misses += 1
        # Only when it would listen: while ORION runs, who has the microphone is ORION's business.
        self.calling = self.misses >= GONE_AFTER and bool(self.config.get("pause_calls", True)) and self._busy()

    def wanted(self) -> bool:
        return bool(self.config.get("on"))

    def may_listen(self) -> bool:
        return (self.wanted() and self.misses >= GONE_AFTER and not self.calling
                and not paused(self.config, time.time()))

    # -- the loop -----------------------------------------------------------------------------
    def run(self) -> str:
        """Returns "off" (switched off) or "opened" (ORION is running again: start fresh, to give the memory back)."""
        while True:
            self.look()
            if not self.wanted():
                self.say("off")
                return "off"
            if not self.may_listen():
                self.say("waiting", "ORION is running" if self.misses == 0 else "on a call" if self.calling
                         else "paused" if self.misses >= GONE_AFTER else "")
                time.sleep(self.look_every)
                continue
            outcome = self.listen()
            if outcome == "heard":
                self.say("opening")
                self._launch(self.config)
                return "opened" if self._wait_until_up() else "again"
            if outcome == "failed":
                time.sleep(OPEN_MIC_AGAIN_S)

    def _wait_until_up(self) -> bool:
        until = time.time() + OPEN_WITHIN_S
        while time.time() < until:
            if self._is_up(int(self.config.get("port") or 8000)):
                return True
            time.sleep(min(2.0, self.look_every))
        logger.info("ORION didn't start in time")
        return False

    def listen(self) -> str:
        """Listen until the phrase is said ("heard"), or there's no reason to any more ("stop")."""
        import numpy as np

        try:
            ears = self._make_ears(self.config)
        except Exception as exc:
            self.say("can't listen", str(exc)[:200])
            return "failed"
        done = threading.Event()

        def watch() -> None:                              # off the audio loop: a look can take two seconds
            while not done.wait(self.look_every):
                self.look()

        watcher = threading.Thread(target=watch, name="orion-look", daemon=True)
        recent: deque = deque(maxlen=int((BEFORE_S + AFTER_S) * SAMPLE_RATE / FRAME))
        tail = int(AFTER_S * SAMPLE_RATE / FRAME)
        left, checked_at, best = 0, 0.0, 0.0
        # 3.0 (82): two claps first make the name easier to hear for a few seconds, and the words are looked at
        # once even if it scored low. With "only after two claps", nothing else opens ORION.
        claps, clapped_at, clap_looked, clap_best = ClapDetector(SAMPLE_RATE), -1e9, True, 0.0
        try:
            with ears.microphone() as stream:
                watcher.start()
                self.say("listening")
                while self.may_listen():
                    self.say("listening")
                    data, _ = stream.read(FRAME)
                    frame = np.asarray(data).reshape(-1)
                    recent.append(frame)
                    score = ears.score(frame)
                    now = time.time()
                    if claps.feed(frame):
                        clapped_at, clap_looked, clap_best = now, False, 0.0
                        logger.info("two claps")
                    armed = now - clapped_at <= CLAP_WINDOW_S
                    clap_best = max(clap_best, score) if armed else 0.0
                    if self.config.get("clap_only") and not armed and left == 0:
                        continue
                    best = max(best, score) if left else score
                    if left == 0 and not clap_looked and now - clapped_at >= CLAP_LOOK_AFTER_S:
                        clap_looked, checked_at = True, now
                        if is_wake_phrase(ears.words(np.concatenate(list(recent))), clap_best):
                            return "heard"
                        ears.forget()
                    elif left == 0 and score >= (CLAPPED_CANDIDATE if armed else CANDIDATE) \
                            and now - checked_at >= EVERY_S:
                        left = tail                       # "Orion, …": the rest of it, then look closer
                    elif left > 0:
                        left -= 1
                        if left == 0:
                            checked_at = time.time()
                            # A look this late after the claps is the one they were owed.
                            clap_looked = clap_looked or (armed and checked_at - clapped_at >= CLAP_LOOK_AFTER_S)
                            if is_wake_phrase(ears.words(np.concatenate(list(recent))), best):
                                return "heard"
                            # What was said isn't written down anywhere, only that it wasn't the phrase.
                            logger.info("something a little like the name, but not the phrase")
                            ears.forget()
            return "stop"
        except Exception as exc:
            self.say("can't listen", str(exc)[:200])
            return "failed"
        finally:
            done.set()


def _only_one(path: Path):
    """Held for as long as this runs, so there's never a second one. None when there already is."""
    handle = path.open("a+")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return handle
    except OSError:
        handle.close()
        return None


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description='Opens ORION when you say "wake up, Orion".')
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    config_path = Path(args.config)
    log = config_path.parent / "logs" / "wake_listener.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and log.stat().st_size > 200_000:
        log.unlink()
    logging.basicConfig(filename=str(log), level=logging.INFO, format="%(asctime)s  %(message)s", encoding="utf-8")
    for noisy in ("faster_whisper", "httpx", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    lock = None
    for _ in range(10):                                   # a fresh copy starts while the old one is leaving
        lock = _only_one(config_path.with_suffix(".lock"))
        if lock is not None:
            break
        time.sleep(0.5)
    if lock is None:
        return 0
    outcome = "again"
    while outcome == "again":
        outcome = Listener(config_path).run()
    lock.close()
    if outcome == "opened":
        subprocess.Popen([sys.executable, "-m", "backend.voice.wake_listener", "--config", str(config_path)],
                         cwd=str(ROOT), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
