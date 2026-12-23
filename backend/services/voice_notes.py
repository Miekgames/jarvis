"""Voice notes (3.0, the owner's list 28): "take a voice note".

The screen records (components/VoiceNotesCard.tsx: Record, then Stop), the recording comes here, JARVIS's own
Whisper writes it down on the PC, and it is kept as a note (kind "voice", tagged "voice") with the recording
beside it in the data folder, so it can be played back, read out, searched with the other notes, or deleted.
Nothing leaves the PC. If writing it down isn't possible right now, the recording is still kept and the note says
why, rather than losing what was said.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("jarvis.voice_notes")

MAX_BYTES = 40_000_000             # about 40 minutes of speech in webm/opus
_EXTENSIONS = {"webm", "ogg", "mp4", "m4a", "wav", "mp3"}
_SAFE_ID = re.compile(r"^note_[0-9a-f]{12}$")


def title_from(text: str, when: Optional[datetime] = None) -> str:
    """The first few words ("Pick up the dry cleaning before…"), or "Voice note, Dec 23, 4:30 PM"."""
    words = re.sub(r"\s+", " ", text or "").strip().split(" ")
    words = [w for w in words if w]
    if len(words) >= 2:
        head = " ".join(words[:8]).rstrip(",.;:!?")
        return head + ("…" if len(words) > 8 else "")
    moment = (when or datetime.now()).astimezone()
    return "Voice note, " + moment.strftime("%b %d, %I:%M %p").replace(" 0", " ")


class VoiceNotes:
    def __init__(self, services: Dict[str, Any], folder: Optional[Path] = None) -> None:
        self.services = services
        self._folder = folder

    @property
    def folder(self) -> Path:
        if self._folder is None:
            settings = self.services.get("settings")
            self._folder = Path(getattr(settings, "DATA_DIR", "data")) / "voice_notes"
        self._folder.mkdir(parents=True, exist_ok=True)
        return self._folder

    def audio_path(self, note_id: str) -> Optional[Path]:
        if not _SAFE_ID.match(note_id or ""):
            return None
        for path in self.folder.glob(note_id + ".*"):
            if path.suffix.lstrip(".") in _EXTENSIONS:
                return path
        return None

    async def save(self, audio: bytes, filename: str = "voice.webm") -> Dict[str, Any]:
        if not audio:
            raise ValueError("Nothing was recorded.")
        if len(audio) > MAX_BYTES:
            raise ValueError("That recording is too long to keep (about 40 minutes at most).")
        extension = (Path(filename).suffix.lstrip(".").lower() or "webm")
        if extension not in _EXTENSIONS:
            extension = "webm"
        text, problem, seconds = "", "", 0.0
        voice = self.services.get("voice")
        if voice is None:
            problem = "speech-to-text isn't available in this build"
        else:
            try:
                heard = await voice.transcribe(audio, f"voice.{extension}")
                text = str(heard.get("text") or "").strip()
                seconds = float(heard.get("duration") or 0)
            except Exception as exc:                       # kept anyway: the recording is what matters
                problem = str(exc)[:160] or "it couldn't be written down"
        notes = self.services["notes"]
        if text:
            body = text
        elif problem:
            body = f"(Not written down: {problem}. The recording is kept — play it on the voice notes card.)"
        else:
            body = "(Nothing clear was heard in this recording.)"
        note = await notes.create(title_from(text), body, tags=["voice"], kind="voice")
        (self.folder / f"{note['id']}.{extension}").write_bytes(audio)
        activity = self.services.get("activity")
        if activity is not None:
            try:
                await activity.record("voice note kept: " + note["title"], source="voice_notes")
            except Exception:
                pass
        from ..core.events import bus

        bus.publish("voicenotes.changed", {"id": note["id"]}, source="voice_notes")
        return {"id": note["id"], "title": note["title"], "text": text, "seconds": round(seconds, 1),
                "problem": problem}

    async def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        notes = self.services["notes"]
        found = await notes.list(kind="voice", limit=max(1, min(int(limit), 100)))
        found.sort(key=lambda n: n.get("created_at") or "", reverse=True)
        return [{"id": n["id"], "title": n["title"], "text": n.get("body", ""), "created_at": n.get("created_at", ""),
                 "audio": self.audio_path(n["id"]) is not None} for n in found]

    async def delete(self, note_id: str) -> Dict[str, Any]:
        notes = self.services["notes"]
        note = await notes.get(note_id)
        if note.get("kind") != "voice":
            raise LookupError("That isn't a voice note.")
        await notes.delete(note_id)
        path = self.audio_path(note_id)
        if path is not None:
            path.unlink(missing_ok=True)
        from ..core.events import bus

        bus.publish("voicenotes.changed", {"deleted": note_id}, source="voice_notes")
        return {"deleted": True, "title": note["title"]}
