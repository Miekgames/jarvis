"""Wake word training and the mic room test (3.0, the owner's list 39 and 52): "tune the wake word", "train the wake
word to my voice", "test my mic". This only opens the tuning card; the microphone opens when Start is pressed there
(services/wake_tuning.py)."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, ok

_TUNE = re.compile(r"(?:tune|train|teach|calibrate|set\s+up)\s+(?:the\s+|my\s+|your\s+)?wake\s*word(?:\s+(?:to|for)\s+my\s+voice)?"
                   r"|(?:teach|train)\s+(?:you|it)\s+(?:to\s+hear\s+)?my\s+voice"
                   r"|(?:test|check)\s+(?:my|the)\s+(?:mic|microphone)(?:\s+(?:in\s+this\s+room|level))?"
                   r"|(?:mic|microphone|room)\s+(?:test|check)", re.I)


def tune_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you|let's|lets)\s+", "", said, flags=re.I)
    said = re.sub(r",?\s+(?:please|jarvis)$", "", said, flags=re.I)
    return ("tune_wake_word", {}) if _TUNE.fullmatch(said) else None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "tune_wake_word",
        "Open the card that tunes the wake word to the owner's voice and tests the microphone in this room (how loud "
        "the room and their voice are). It runs at the PC when they press Start. 'tune the wake word', 'test my mic'.",
        {"type": "object", "properties": {}},
        permission="system.info",
        risk=Risk.LOW,
        category="wake word microphone mic test tune train voice room",
    )
    async def tune_wake_word(ctx):
        from ...core.events import bus

        bus.publish("wake_tune.open", {}, source="wake_tuning")
        return ok({}, "Here's the tuning card. Press Start at the PC: it takes about 40 seconds, and the microphone "
                      "is on only while it runs.")
