"""Voice notes (3.0, the owner's list 28). Pretend recordings and a pretend Whisper: no microphone is opened and no
model is loaded."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from backend.services.notes import NotesService
from backend.services.voice_notes import VoiceNotes, title_from

ROOT = Path(__file__).resolve().parents[1]


class PretendVoice:
    def __init__(self, text="Pick up the dry cleaning before five and call the dentist about Tuesday", fail=None):
        self.text, self.fail, self.heard = text, fail, []

    async def transcribe(self, audio, filename="audio.webm"):
        self.heard.append((len(audio), filename))
        if self.fail:
            raise RuntimeError(self.fail)
        return {"text": self.text, "duration": 6.2}


@pytest.fixture()
def made(db, activity, tmp_path, monkeypatch):
    from backend.core.events import bus

    published = []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, source="": published.append((name, data)))
    voice = PretendVoice()
    keeper = VoiceNotes({"notes": NotesService(db, activity), "voice": voice, "activity": activity},
                        folder=tmp_path / "voice_notes")
    return keeper, voice, published, tmp_path / "voice_notes"


def test_titles():
    assert title_from("Pick up the dry cleaning before five and call the dentist") == \
        "Pick up the dry cleaning before five and…"
    assert title_from("Buy milk.") == "Buy milk"
    assert title_from("", datetime(2026, 12, 23, 16, 30)).startswith("Voice note, Dec 23, 4:30 PM")


async def test_a_note_is_written_down_and_kept(made):
    keeper, voice, published, folder = made
    kept = await keeper.save(b"\x1aE\xdf\xa3 pretend webm", "voice.webm")
    assert kept["text"].startswith("Pick up the dry cleaning") and kept["seconds"] == 6.2 and not kept["problem"]
    assert voice.heard == [(len(b"\x1aE\xdf\xa3 pretend webm"), "voice.webm")]
    assert (folder / f"{kept['id']}.webm").read_bytes() == b"\x1aE\xdf\xa3 pretend webm"
    note = await keeper.services["notes"].get(kept["id"])
    assert note["kind"] == "voice" and note["tags"] == ["voice"] and note["body"] == voice.text
    assert ("voicenotes.changed", {"id": kept["id"]}) in published
    listed = await keeper.recent()
    assert listed[0]["id"] == kept["id"] and listed[0]["audio"] is True
    assert (await keeper.delete(kept["id"]))["deleted"]
    assert not (folder / f"{kept['id']}.webm").exists() and await keeper.recent() == []


async def test_the_recording_is_kept_even_if_it_cant_be_written_down(made):
    keeper, voice, published, folder = made
    voice.fail = "Server-side transcription needs 'faster-whisper'"
    kept = await keeper.save(b"pretend ogg", "voice.ogg")
    assert kept["problem"].startswith("Server-side transcription") and kept["text"] == ""
    note = await keeper.services["notes"].get(kept["id"])
    assert note["body"].startswith("(Not written down:") and note["title"].startswith("Voice note, ")
    assert (folder / f"{kept['id']}.ogg").exists()


async def test_what_is_refused(made):
    keeper, voice, published, folder = made
    with pytest.raises(ValueError, match="Nothing was recorded"):
        await keeper.save(b"", "voice.webm")
    kept = await keeper.save(b"pretend", "../../evil.exe")             # a strange name is kept as webm
    assert (folder / f"{kept['id']}.webm").exists()
    assert keeper.audio_path("../../windows/win.ini") is None and keeper.audio_path("note_zz") is None
    other = await keeper.services["notes"].create("Shopping", "milk")
    with pytest.raises(LookupError, match="isn't a voice note"):
        await keeper.delete(other["id"])


async def test_the_phrases_and_tool(made):
    keeper, voice, published, folder = made
    from backend.ai.tools import voice_note_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.ai.tools.voice_note_tools import voice_note_said

    assert voice_note_said("take a voice note") == ("voice_notes", {"action": "record"})
    assert voice_note_said("Jarvis, record a voice memo") == ("voice_notes", {"action": "record"})
    assert voice_note_said("show my voice notes") == ("voice_notes", {"action": "show"})
    assert voice_note_said("what was my last voice note?") == ("voice_notes", {"action": "read"})
    assert voice_note_said("take a note") is None and voice_note_said("leave a voice message for Sam") is None
    registry = ToolRegistry(ToolContext(voice_notes=keeper))
    voice_note_tools.register(registry)
    run = lambda **kw: registry.get("voice_notes").handler(registry.context, **kw)  # noqa: E731
    assert "don't have any voice notes yet" in (await run(action="read")).message
    opened = await run(action="record")
    assert opened.ok and published[-1] == ("voicenotes.open", {"record": True}) and "press Record" in opened.message
    await keeper.save(b"pretend", "voice.webm")
    assert (await run(action="read")).message == "Your last voice note: " + voice.text


def test_the_card_and_routes():
    card = (ROOT / "frontend/src/components/VoiceNotesCard.tsx").read_text(encoding="utf-8")
    assert "'/voice-notes'" in card and "/audio`" in card and "'jarvis:voicenotes'" in card
    assert "listenOnce(" in card and "secureOrWhy()" in card and "window.confirm(" in card
    assert "<VoiceNotesCard />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    from backend.api import work_routes

    paths = {getattr(r, "path", "") for r in work_routes.router.routes}
    assert {"/voice-notes", "/voice-notes/{note_id}/audio", "/voice-notes/{note_id}"} <= paths
