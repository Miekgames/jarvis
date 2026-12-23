"""Voice notes (3.0, the owner's list 28): "take a voice note", "show my voice notes", "read my last voice note".

Recording happens on the screen the owner is using (press Record, then Stop); services/voice_notes.py writes it
down on the PC and keeps it.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please\s+|can\s+you\s+|could\s+you\s+|i\s+want\s+to\s+|"
                   r"let\s+me\s+|i'?d\s+like\s+to\s+)", re.I)
_NOTE = r"(?:voice\s+(?:note|memo|message\s+to\s+myself)|audio\s+note)"
_RECORD = re.compile(r"(?:take|record|make|start|leave)\s+(?:a\s+|me\s+a\s+)?(?:quick\s+)?" + _NOTE +
                     r"|(?:new\s+)?" + _NOTE, re.I)
_SHOW = re.compile(r"(?:show|open|bring\s+up|list)\s+(?:me\s+)?(?:my\s+|the\s+)?" + _NOTE + r"s?", re.I)
_READ = re.compile(r"(?:read|play|tell\s+me)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:last|latest|newest|recent)\s+" + _NOTE +
                   r"s?|what(?:'s|\s+is|\s+was)\s+(?:in\s+)?my\s+(?:last|latest)\s+" + _NOTE +
                   r"|what\s+(?:are|were)\s+my\s+" + _NOTE + r"s", re.I)


def voice_note_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = _LEAD.sub("", _LEAD.sub("", said))
    if _READ.fullmatch(said):
        return "voice_notes", {"action": "read"}
    if _SHOW.fullmatch(said):
        return "voice_notes", {"action": "show"}
    if _RECORD.fullmatch(said):
        return "voice_notes", {"action": "record"}
    return None


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus

    @registry.add(
        "voice_notes",
        "Voice notes. action 'record' opens the recorder on the screen (the owner presses Record, then Stop; it "
        "is written down on the PC and kept as a note); 'show' opens the list; 'read' says the latest ones. Use "
        "for 'take a voice note', 'record a voice memo', 'show my voice notes', 'read my last voice note'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["record", "show", "read"]},
            "limit": {"type": "integer", "description": "How many to read (default 1)"},
        }, "required": ["action"]},
        permission="memory.write",
        risk=Risk.LOW,
        category="personal",
    )
    async def voice_notes(ctx, action: str = "record", limit: int = 1):
        keeper = ctx.get("voice_notes")
        if keeper is None:
            return fail("Voice notes aren't available in this build.")
        if action in ("record", "show"):
            bus.publish("voicenotes.open", {"record": action == "record"}, source="voice_notes")
            if action == "record":
                return ok({"opened": True}, "The recorder is on the screen — press Record, say your note, then "
                                            "Stop. I'll write it down here on the PC and keep it.")
            return ok({"opened": True}, "Your voice notes are on the screen.")
        found = await keeper.recent(max(1, min(int(limit or 1), 5)))
        if not found:
            return ok({"notes": []}, "You don't have any voice notes yet. Say “take a voice note” to record one.")
        if len(found) == 1:
            note = found[0]
            return ok({"notes": found}, f"Your last voice note: {note['text']}")
        lines = "\n".join(f"{n}. {note['text']}" for n, note in enumerate(found, 1))
        return ok({"notes": found}, "Your latest voice notes:\n" + lines)
