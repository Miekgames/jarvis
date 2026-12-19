"""A quick start (2.4.1): the speech libraries load without what they don't need, and nobody waits for the wake word.

No microphone and no speech model here: the detector's own thread is replaced.
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.container import Container
from backend.voice import light_imports
from backend.voice.hotword import HotwordService

ROOT = Path(__file__).resolve().parents[1]


class _Quiet:
    def __init__(self, **kept):
        self.kept = kept

    async def get(self, key, default=None):
        await asyncio.sleep(0)
        return self.kept.get(key, default)

    async def record(self, *_a, **_k):
        return None


def _service(**voice):
    service = HotwordService(SimpleNamespace(), _Quiet(voice=voice), _Quiet(), _Quiet(), _Quiet())
    service._supervise = lambda _device: service._stop.wait(5)             # never the microphone
    service._stt_available = lambda: True
    return service


def _in_a_new_python(code: str) -> str:
    found = subprocess.run([sys.executable, "-c", "import backend\n" + code], cwd=ROOT, capture_output=True, text=True,
                           timeout=180)
    assert found.returncode == 0, found.stderr[-800:]
    return found.stdout.strip()


def test_speech_to_text_loads_without_pytorch_and_leaves_it_for_others():
    pytest.importorskip("faster_whisper")
    said = _in_a_new_python(
        "import sys\nfrom backend.voice.light_imports import speech_to_text\nm = speech_to_text()\n"
        "print(m.__name__, hasattr(m, 'WhisperModel'), 'torch' in sys.modules, 'transformers' in sys.modules)")
    assert said == "faster_whisper True False False"


def test_the_wake_word_loads_without_its_training_part():
    pytest.importorskip("openwakeword")
    said = _in_a_new_python(
        "import sys\nfrom backend.voice.light_imports import wake_word\nwake_word()\n"
        "from openwakeword.model import Model\nprint(Model.__name__, 'sklearn' in sys.modules, 'scipy' in sys.modules)")
    assert said == "Model False False"


def test_a_missing_package_is_still_said_to_be_missing(monkeypatch):
    class _None:
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in ("faster_whisper", "openwakeword"):
                raise ModuleNotFoundError(f"No module named {name!r}", name=name)
    for name in [n for n in sys.modules if n.split(".")[0] in ("faster_whisper", "openwakeword")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "meta_path", [_None(), *sys.meta_path])
    for load in (light_imports.speech_to_text, light_imports.wake_word):
        with pytest.raises(ImportError):
            load()
    assert light_imports._TRAINING not in sys.modules
    assert all(sys.modules.get(name, 0) is not None for name in light_imports._NOT_NEEDED)
    ready = _service().availability()
    assert not ready["available"] and "openwakeword" in ready["missing"]


async def test_nothing_waits_while_the_wake_word_loads():
    service, loading = _service(wake_word_enabled=True), threading.Event()

    def slow():
        loading.wait(5)
        service._availability = {"available": True, "missing": [], "detail": ""}
        return service._availability
    service.availability = slow
    job = asyncio.create_task(service.begin())
    began = time.monotonic()
    await asyncio.sleep(0.05)
    state = service.status()
    assert time.monotonic() - began < 1, "the event loop went on"
    # Said as it is, and as running: the page keeps the browser's own microphone closed meanwhile.
    assert state["running"] and state["phase"] == "starting" and "Getting ready" in state["detail"]
    loading.set()
    service._supervise = lambda _device: setattr(service, "_phase", "listening") or service._stop.wait(5)
    assert (await job)["phase"] == "listening" and not service._getting_ready
    await service.stop()


async def test_the_page_starting_it_at_the_same_moment_is_one_start():
    service, started = _service(wake_word_enabled=True), []
    service._availability = {"available": True, "missing": [], "detail": ""}
    service._supervise = lambda _device: (started.append(1), setattr(service, "_phase", "listening"), service._stop.wait(5))
    await asyncio.wait_for(asyncio.gather(service.begin(), service.start(), service.start()), 5)
    assert started == [1]
    await service.stop()


async def test_a_wake_word_that_cannot_start_says_so_and_jarvis_goes_on():
    service = _service(wake_word_enabled=True)
    service._availability = {"available": False, "missing": ["openwakeword"], "detail": "It needs openwakeword."}
    box, steps = Container.__new__(Container), []
    box._step = lambda *a, **k: steps.append((a, k))
    preloaded = []

    async def preload():
        preloaded.append(1)
    await box._start_wake_word(service, SimpleNamespace(preload=preload), service.settings_store)
    (key, label, state, detail), more = steps[0]
    assert (key, label, state, detail) == ("hotword", "WAKE WORD", "degraded", "It needs openwakeword.")
    assert more["since"] > 0 and not service.status()["running"]


async def test_switched_off_its_library_is_not_even_loaded():
    service = _service(wake_word_enabled=False)
    service.availability = lambda: pytest.fail("loaded for nothing")
    service._installed = lambda: True
    box, steps = Container.__new__(Container), []
    box._step = lambda *a, **k: steps.append(a)
    await box._start_wake_word(service, None, service.settings_store)
    assert steps[0][2] == "offline" and "Turn it on" in steps[0][3]
