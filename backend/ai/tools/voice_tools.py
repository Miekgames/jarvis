"""Listening controls (2.0, voice): pause the wake word for a while or until told,
and say what it's doing -- including when it's waiting on its own during a call or
a game. Everything here reads or changes the real detector; nothing is pretended."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15,
            "twenty": 20, "thirty": 30, "forty five": 45, "half an": 0.5, "a half": 0.5, "couple of": 2,
            "a couple of": 2, "few": 3, "a few": 3}

_FOR = r"(?:\s+for\s+(?P<amount>\d+(?:\.\d+)?|an?|one|two|three|four|five|ten|fifteen|twenty|thirty|forty\s+five|half\s+an|(?:a\s+)?couple\s+of|(?:a\s+)?few)\s+(?P<unit>minutes?|mins?|hours?|hrs?))"
_SAID = [
    ("pause", re.compile(
        # "Mute the mic" is left to the Windows microphone mute (sound_output).
        r"(?:(?:stop|quit|pause|don'?t\s+(?:be\s+)?|do\s+not\s+(?:be\s+)?)\s*listening(?:\s+(?:to\s+me|for\s+(?:the\s+)?wake\s+word))?"
        r"|(?:don'?t|do\s+not)\s+listen(?:\s+to\s+me)?"
        r"|(?:pause|mute|snooze)\s+(?:the\s+)?(?:wake\s+word|hey\s+jarvis))"
        + _FOR + r"?(?:\s+until\s+i\s+(?:say|tell\s+you)(?:\s+so)?)?", re.I)),
    ("resume", re.compile(
        r"(?:start|resume)\s+listening(?:\s+(?:again|to\s+me))?|you\s+can\s+listen\s+(?:again|now)"
        r"|(?:unpause|unmute|resume)\s+(?:the\s+)?(?:wake\s+word|hey\s+jarvis)|listen\s+(?:again|for\s+me\s+again)", re.I)),
    ("compare", re.compile(
        r"(?:would|could)\s+(?:a\s+)?(?:bigger|better|larger)\s+(?:speech\s+)?model\s+(?:hear|understand)\s+me\s+better"
        r"|(?:compare|test|measure)\s+(?:the\s+)?(?:speech|voice|whisper)\s+(?:recognition\s+)?models?"
        r"|(?:try|test)\s+(?:the\s+)?small(?:\.en|\s+en)?\s+(?:speech\s+)?model", re.I)),
    ("status", re.compile(
        r"are\s+you\s+(?:still\s+)?listening(?:\s+(?:to\s+me|right\s+now|now))?|is\s+the\s+wake\s+word\s+on"
        r"|(?:is|are)\s+(?:the\s+)?(?:wake\s+word|you)\s+paused|why\s+(?:aren'?t|are\s+you\s+not)\s+you\s+listening", re.I)),
]


def _minutes(amount: str, unit: str) -> Optional[float]:
    amount = " ".join((amount or "").lower().split())
    if not amount:
        return None
    try:
        value = float(amount)
    except ValueError:
        value = float(_NUMBERS.get(amount, 1))
    return value * 60 if (unit or "").lower().startswith(("h", "hr")) else value


def voice_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    said = re.sub(r"\s+please$", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        if action == "pause":
            minutes = _minutes(m.group("amount") or "", m.group("unit") or "")
            return "wake_word_pause", ({"action": "pause", "minutes": minutes} if minutes
                                       else {"action": "pause"})
        if action == "compare":
            return "compare_speech_models", {}
        return "wake_word_pause", {"action": action}
    return None


def listening_said(state: Dict[str, Any]) -> str:
    if state.get("held"):
        until = state.get("held_until") or ""
        when = "until you say “start listening again”" if until == "until you say" else "for now"
        return (f"The wake word is paused {when}, and the microphone is off. "
                + (state.get("detail") or ""))
    if not state.get("running"):
        return "The wake word is off. Say “turn on the wake word” to have me listen for “hey JARVIS”."
    if state.get("auto_paused"):
        return (f"The microphone is on, but I'm not reacting to the wake word while you're "
                f"{state['auto_paused']}. It comes back by itself when that ends.")
    return "I'm listening for “hey JARVIS”. Say “stop listening for an hour” to pause me."


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "wake_word_pause",
        "Pause the wake word (the microphone is let go) for some minutes or until told, start it again, or "
        "say whether it's listening -- including when it's waiting by itself during a call or a game. "
        "action: pause (minutes, empty = until told), resume, status.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["pause", "resume", "status"]},
            "minutes": {"type": "number", "description": "How long to pause; leave out for 'until I say'"}}},
        category="wake word listening microphone mic pause mute stop listening hey jarvis voice",
    )
    async def wake_word_pause(ctx, action: str = "status", minutes: Optional[float] = None):
        hotword = ctx.get("hotword")
        if hotword is None:
            return fail("The wake word isn't available here.")
        action = (action or "status").strip().lower()
        if action == "pause":
            if minutes is not None and not (0 < float(minutes) <= 24 * 60):
                return fail("I can pause it for up to 24 hours, or until you say.")
            state = await hotword.hold(float(minutes) if minutes else None)
            if minutes:
                span = (f"{int(minutes) if float(minutes).is_integer() else minutes} minutes" if minutes < 90
                        else f"{round(minutes / 60, 1):g} hours")
                return ok(state, f"🔇 Not listening for {span}: the microphone is off. I'll start again by myself, "
                                 "or say “start listening again”.")
            return ok(state, "🔇 Not listening until you say “start listening again” (or press the mic button). "
                             "The microphone is off.")
        if action == "resume":
            state = await hotword.release()
            if state.get("running"):
                return ok(state, "🎙️ Listening again for “hey JARVIS”.")
            return ok(state, "The pause is over, but the wake word itself is switched off. Say “turn on the wake "
                             "word” to have me listen.")
        state = hotword.status()
        return ok(state, listening_said(state))

    # -- would a bigger speech model hear better? -------------------------------------------
    def _download(ctx, arguments) -> Optional[str]:
        from ...core.permissions import Risk
        from ...voice.model_check import download_note

        return Risk.HIGH if download_note(_models(ctx, arguments)) else Risk.LOW

    def _models(ctx, arguments) -> list:
        settings = ctx.get("settings")
        current = getattr(settings, "WHISPER_MODEL", "base.en") or "base.en"
        other = (arguments.get("model") or "small.en").strip()
        return [current] if other == current else [current, other]

    def _summary(arguments) -> str:
        from ...voice.model_check import SIZES_MB

        model = (arguments.get("model") or "small.en").strip()
        return (f"Download the {model} speech model (about {SIZES_MB.get(model, '?')} MB, from Hugging Face, kept on "
                "this PC) to measure it against the one in use? Nothing switches unless you say.")

    @registry.add(
        "compare_speech_models",
        "Measure whether a bigger speech-recognition model (small.en by default) would hear the owner better than "
        "the one in use: ordinary sentences spoken by JARVIS's voice are written down by each, and the words "
        "right and the time taken are reported. Never switches by itself. Asks first if the model has to be "
        "downloaded.",
        {"type": "object", "properties": {"model": {"type": "string", "enum": ["tiny.en", "base.en", "small.en", "medium.en"]}}},
        risk_for=_download,
        confirm_summary=_summary,
        category="speech recognition whisper model accuracy hear better small base compare voice",
        timeout=1200.0,
    )
    async def compare_speech_models(ctx, model: str = "small.en"):
        from ...voice.model_check import compare, said

        voice = ctx.get("voice")
        if voice is None:
            return fail("Speech isn't available here.")
        models = _models(ctx, {"model": model})
        try:
            result = await compare(voice, models)
        except ImportError:
            return fail("Speech recognition (faster-whisper) isn't installed, so there's nothing to measure.")
        except Exception as exc:
            return fail(f"The measurement stopped: {type(exc).__name__}: {exc}")
        return ok(result, said(result, models[0]))
