"""Measuring a bigger speech model against the one in use, before anyone switches (2.0).

"Would small.en hear me better than base.en?" is a question with a number for an
answer, so this measures it: the same sentences -- ordinary commands, spoken by
ORION's own voice (edge-tts, which already speaks every reply; nothing personal is
sent) -- are written down by each model on this PC, and the words it got right and
the time it took are reported. It never switches: that stays the owner's decision.
"""
from __future__ import annotations

import asyncio
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SENTENCES = (
    "Remind me to call the dentist at three thirty tomorrow.",
    "Add oat milk, eggs and spinach to my grocery list.",
    "What's on my calendar for Thursday afternoon?",
    "Build me a habit tracker app with a dark theme.",
    "How long until my sister's birthday?",
    "Summarise my inbox and tell me what's important.",
    "Turn the volume down to twenty percent.",
    "Start a forty five minute focus session.",
)
VOICES = ("en-US-ChristopherNeural", "en-US-JennyNeural")
SIZES_MB = {"tiny.en": 75, "base.en": 145, "small.en": 485, "medium.en": 1530}


_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                       "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def words(text: str) -> List[str]:
    """Words to compare, with numbers said either way ("three thirty", "3:30") counted the same."""
    text = text.lower().replace("’", "'").replace("%", " percent ")
    text = re.sub(r"(\d+)", lambda m: f" {m.group(1)} ", text)
    out: List[str] = []
    for word in re.findall(r"[a-z0-9']+", text):
        if len(word) > 5:
            word = re.sub(r"is(e|ed|es|ing)$", r"iz\1", word)    # summarise / summarize: the same word
        if word in _UNITS:
            word = str(_UNITS[word])
        elif word in _TENS:
            word = str(_TENS[word])
        if word.isdigit() and out and out[-1].isdigit() and int(out[-1]) % 10 == 0 and 20 <= int(out[-1]) <= 90 \
                and int(word) < 10:
            out[-1] = str(int(out[-1]) + int(word))              # "forty five" -> 45
            continue
        out.append(word)
    return out


def accuracy(expected: str, heard: str) -> float:
    """1 - word error rate: how many words came out right, from 0 to 1."""
    a, b = words(expected), words(heard)
    if not a:
        return 1.0 if not b else 0.0
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return max(0.0, 1 - row[len(b)] / len(a))


def on_disk(model: str) -> bool:
    """Is this faster-whisper model already downloaded (so measuring it downloads nothing)?"""
    home = Path(os.getenv("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"
    return (home / f"models--Systran--faster-whisper-{model}").is_dir()


async def compare(voice, models: Sequence[str] = ("base.en", "small.en"),
                  sentences: Sequence[str] = SENTENCES) -> Dict[str, Any]:
    """{'models': {name: {'accuracy', 'seconds', 'misheard': [...]}}, 'clips': n} -- measured, not guessed."""
    folder = Path(tempfile.mkdtemp(prefix="orion-stt-check-"))
    clips: List[tuple] = []
    try:
        for index, sentence in enumerate(sentences):
            audio = await voice.synthesise(sentence, voice=VOICES[index % len(VOICES)])
            path = folder / f"clip{index}.mp3"
            path.write_bytes(audio)
            clips.append((sentence, path))
        out: Dict[str, Any] = {}
        for model in models:
            out[model] = await asyncio.get_running_loop().run_in_executor(None, _measure, model, clips)
        return {"models": out, "clips": len(clips)}
    finally:
        for path in folder.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            folder.rmdir()
        except OSError:
            pass


def _measure(model: str, clips: List[tuple]) -> Dict[str, Any]:
    from .light_imports import speech_to_text

    WhisperModel = speech_to_text().WhisperModel

    started = time.perf_counter()
    whisper = WhisperModel(model, device="cpu", compute_type="int8")
    loaded = time.perf_counter() - started
    scores, seconds, misheard = [], [], []
    for sentence, path in clips:
        began = time.perf_counter()
        segments, _ = whisper.transcribe(str(path), language="en", beam_size=1, vad_filter=True,
                                         condition_on_previous_text=False)
        heard = "".join(s.text for s in segments).strip()
        seconds.append(time.perf_counter() - began)
        score = accuracy(sentence, heard)
        scores.append(score)
        if score < 1:
            misheard.append({"said": sentence, "heard": heard})
    return {"accuracy": round(sum(scores) / len(scores), 3), "seconds": round(sum(seconds) / len(seconds), 2),
            "load_seconds": round(loaded, 1), "misheard": misheard[:4]}


def said(result: Dict[str, Any], current: str) -> str:
    lines = [f"I had {result['clips']} ordinary sentences spoken and written down by each model, on this PC:"]
    for model, m in result["models"].items():
        mark = " (in use)" if model == current else ""
        lines.append(f"- {model}{mark}: {round(m['accuracy'] * 100)}% of words right, "
                     f"{m['seconds']} s a sentence")
    ranked = sorted(result["models"].items(), key=lambda kv: kv[1]["accuracy"], reverse=True)
    best, best_m = ranked[0]
    now = result["models"].get(current)
    if now is not None and best != current and best_m["accuracy"] - now["accuracy"] >= 0.03:
        lines.append(f"{best} heard better. To switch, set WHISPER_MODEL={best} in .env and restart me; "
                     "I won't switch by myself.")
    elif now is not None and len(result["models"]) > 1:
        lines.append(f"{current} is doing as well, so there's no reason to switch.")
    return "\n".join(lines)


def download_note(models: Sequence[str]) -> Optional[str]:
    missing = [m for m in models if not on_disk(m)]
    if not missing:
        return None
    return ", ".join(f"{m} (about {SIZES_MB.get(m, '?')} MB)" for m in missing)
