"""The two speech libraries, loaded without the big ones they bring along for nothing (2.4.1).

Measured on this PC, with everything already in memory: `faster_whisper` took 4.2 s and 186 MB, because its engine
(ctranslate2) also loads PyTorch and transformers when they happen to be installed -- only for converting models, which
JARVIS never does. `openwakeword` took 1.2 s and 75 MB, because it also loads its training part, with scikit-learn and
SciPy. At sign-in, with the disk busy, that was most of the 40 seconds before anyone could reach JARVIS. Without them:
0.6 s and 43 MB, 0.2 s and 20 MB, and the same words from the same recording.

They work without those libraries by design (both are optional there), and anything else that wants PyTorch later still
gets it: it's only left out while these load.
"""
from __future__ import annotations

import logging
import sys
import threading
import types
from typing import Any

logger = logging.getLogger("jarvis.voice")

_LOCK = threading.RLock()
_NOT_NEEDED = ("torch", "transformers")
_TRAINING = "openwakeword.custom_verifier_model"


def speech_to_text() -> Any:
    """The `faster_whisper` module. Raises ImportError when it isn't installed, as a plain import does."""
    with _LOCK:
        if "faster_whisper" in sys.modules:
            import faster_whisper
            return faster_whisper
        held = [name for name in _NOT_NEEDED if name not in sys.modules]
        for name in held:
            sys.modules[name] = None  # type: ignore[assignment]  # "not installed", for this one import
        try:
            import faster_whisper
            return faster_whisper
        finally:
            for name in held:
                if sys.modules.get(name, 0) is None:
                    del sys.modules[name]


def _no_training(*_args: Any, **_kwargs: Any) -> None:
    raise RuntimeError("JARVIS loads openwakeword without its training part")


def wake_word() -> Any:
    """The `openwakeword` module. Raises ImportError when it isn't installed."""
    with _LOCK:
        if "openwakeword" in sys.modules:
            import openwakeword
            return openwakeword
        if _TRAINING not in sys.modules:
            stand_in = types.ModuleType(_TRAINING)
            stand_in.train_custom_verifier = _no_training  # type: ignore[attr-defined]
            sys.modules[_TRAINING] = stand_in
            try:
                import openwakeword
                return openwakeword
            except ModuleNotFoundError as exc:
                sys.modules.pop(_TRAINING, None)
                if exc.name == "openwakeword":
                    raise
                logger.info("openwakeword needs all of itself here (%s); loading it whole", exc)
            except Exception as exc:
                sys.modules.pop(_TRAINING, None)
                logger.info("openwakeword needs all of itself here (%s); loading it whole", exc)
            for name in [n for n in sys.modules if n == "openwakeword" or n.startswith("openwakeword.")]:
                del sys.modules[name]
        import openwakeword
        return openwakeword
