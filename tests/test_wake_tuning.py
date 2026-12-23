"""Wake word tuning and the mic room test (3.0, the owner's list 39 and 52). A pretend detector feeds made-up scores
and loudness: no microphone is opened."""
from __future__ import annotations

import pytest

from backend.ai.tools.wake_tuning_tools import tune_said
from backend.services.wake_tuning import WakeTuning, dbfs, pick_threshold, room_verdict


class PretendHotword:
    def __init__(self, running=False):
        self.running, self.taps, self.tuning, self._threshold = running, [], False, 0.5
        self.started = self.stopped = 0

    def status(self):
        return {"available": True, "running": self.running, "threshold": self._threshold, "device": {"name": "Mic"}}

    async def start(self):
        self.running, self.started = True, self.started + 1
        return {"running": True}

    async def stop(self):
        self.running, self.stopped = False, self.stopped + 1
        return {"running": False}


def _feeder(hotword, script):
    """A pretend sleep: while a step 'waits', the detector hears the next part of the script."""
    async def sleep(seconds):
        frames = script.pop(0)
        for score, rms in frames:
            for tap in hotword.taps:
                tap(score, rms)
    return sleep


def test_the_numbers():
    assert dbfs(0) == -96.0 and dbfs(32768) == 0.0 and -47 < dbfs(150) < -46
    said, advice = room_verdict(-60, -25)
    assert "quiet" in said and "good" in said and advice == ""
    said, advice = room_verdict(-40, -34)
    assert "barely" in said and "Move closer" in advice
    assert pick_threshold([0.9, 0.7, 0.8, 0.95, 0.6], 0.04) == (0.32, "")
    assert pick_threshold([0.9, 0.01, 0.02, 0.0, 0.03], 0.0)[0] is None
    assert pick_threshold([0.3, 0.35, 0.4], 0.3)[0] is None, "talk scoring as high isn't tuned lower"


async def test_a_whole_tuning_run_and_using_it(settings_store):
    hotword = PretendHotword(running=False)
    script = [[(0.0, 20.0)] * 50,                                    # quiet room
              [(0.0, 900.0)] * 60 + [(0.0, 30.0)] * 10,             # reading a sentence
              *[[(0.0, 600.0), (peak, 1500.0), (0.1, 700.0)] for peak in (0.92, 0.71, 0.88, 0.97, 0.64)],
              [(0.03, 800.0), (0.06, 900.0)] * 30]                 # ordinary talk
    tuner = WakeTuning({"hotword": hotword, "settings_store": settings_store}, sleep=_feeder(hotword, script))
    begun = await tuner.begin()
    assert hotword.started == 1 and hotword.tuning and begun["tries"] == 5
    assert (await tuner.quiet())["room_db"] < -60
    voice = await tuner.voice()
    assert "good" in voice["said"]
    peaks = [(await tuner.wake())["peak"] for _ in range(5)]
    assert peaks == [0.92, 0.71, 0.88, 0.97, 0.64]
    assert (await tuner.talk())["talk_peak"] == 0.06
    result = tuner.result()
    assert result["threshold"] == 0.35 and "lower than now (0.50)" in result["said"]
    done = await tuner.finish(use=True)
    assert done["used"] and hotword._threshold == 0.35
    assert (await settings_store.get("voice", {}))["wake_threshold"] == 0.35
    assert hotword.stopped == 1 and not hotword.tuning and hotword.taps == [], "the microphone is as it was"


async def test_keeping_the_old_setting_changes_nothing(settings_store):
    hotword = PretendHotword(running=True)
    script = [[(0.0, 20.0)]] * 2 + [[(0.8, 1000.0)]] * 5 + [[(0.02, 500.0)]]
    tuner = WakeTuning({"hotword": hotword, "settings_store": settings_store}, sleep=_feeder(hotword, script))
    await tuner.begin()
    for name in ("quiet", "voice", "wake", "wake", "wake", "wake", "wake", "talk"):
        await getattr(tuner, name)()
    await tuner.finish(use=False)
    assert hotword._threshold == 0.5 and "wake_threshold" not in (await settings_store.get("voice", {}) or {})
    assert hotword.stopped == 0 and hotword.running, "it was on before, so it stays on"


async def test_a_step_needs_start_first(settings_store):
    tuner = WakeTuning({"hotword": PretendHotword(), "settings_store": settings_store})
    with pytest.raises(RuntimeError, match="Press Start"):
        await tuner.quiet()


def test_said_instantly():
    for said in ("tune the wake word", "train the wake word to my voice", "test my mic", "mic test"):
        assert tune_said(said) == ("tune_wake_word", {}), said
    assert tune_said("turn on the wake word") is None and tune_said("test the wake word") is None


async def test_not_while_the_wake_word_is_paused(settings_store):
    hotword = PretendHotword(running=True)
    hotword.status = lambda: {"available": True, "running": True, "suspended": True, "threshold": 0.5}
    tuner = WakeTuning({"hotword": hotword, "settings_store": settings_store})
    with pytest.raises(RuntimeError, match="paused right now"):
        await tuner.begin()
    assert not hotword.tuning and hotword.taps == []
