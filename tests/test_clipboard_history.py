"""Clipboard history (3.0, the owner's list 27). The real clipboard is never read or written here: the reader and
the writer are pretend ones."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from backend.services import clipboard as cb
from backend.services.clipboard import ClipboardService, password_app, seal, unseal

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def quiet(monkeypatch):
    """No real clipboard: reading finds nothing, writing is written down."""
    written = []
    monkeypatch.setattr(ClipboardService, "_read_clipboard", lambda self: None)
    from backend.systemmon import control

    monkeypatch.setattr(control, "clipboard_write", lambda text: written.append(text) or {"ok": True, "message": "ok"})
    from backend.core.events import bus

    monkeypatch.setattr(bus, "publish", lambda name, data=None, source="": None)
    return written


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows' own")
def test_sealed_on_disk():
    sealed = seal("Meet at the north entrance")
    assert sealed.startswith("seal1:") and "north" not in sealed
    assert unseal(sealed) == "Meet at the north entrance"
    assert unseal("an old plain clip") == "an old plain clip" and unseal("") == ""


def test_password_managers():
    for app in ("1Password.exe", "Bitwarden.exe", "KeePassXC.exe", "LastPass", "Dashlane.exe"):
        assert password_app(app), app
    assert not password_app("chrome.exe") and not password_app("")


async def test_keeping_searching_and_skipping(db, settings_store, activity, quiet):
    clips = ClipboardService(db, settings_store, activity)
    assert (await clips.add("https://example.com/recipes/lemon-cake", "chrome.exe"))["stored"]
    assert (await clips.add("Meet at the north entrance, 6:30", "Discord.exe"))["stored"]
    hidden = await clips.add("correct-horse-battery", "1Password.exe")
    assert not hidden["stored"] and clips.skipped_private == 1
    assert (await clips.add("password: hunter2hunter2", "notepad.exe"))["secret"]
    row = await db.fetch_one("SELECT content, preview FROM clips WHERE source_app = 'Discord.exe'")
    if sys.platform == "win32":
        assert row["content"].startswith("seal1:") and "north" not in row["content"] + row["preview"]
    listed = await clips.history()
    assert [c["preview"] for c in listed] == ["Meet at the north entrance, 6:30", "https://example.com/recipes/lemon-cake"]
    assert [c["preview"] for c in await clips.history(query="LEMON")] == ["https://example.com/recipes/lemon-cake"]
    assert (await clips.get(listed[0]["id"]))["content"] == "Meet at the north entrance, 6:30"
    stats = await clips.stats()
    assert stats["entries"] == 2 and stats["private_skipped"] == 1 and stats["secrets_skipped"] == 1


async def test_turning_it_on_and_off(db, settings_store, activity, quiet):
    clips = ClipboardService(db, settings_store, activity)
    await clips.start()
    assert not clips.running                                  # off until the owner turns it on
    assert (await clips.switch(True))["capturing"] and (await settings_store.get("clipboard"))["capture"] is True
    assert not (await clips.switch(False))["capturing"] and (await settings_store.get("clipboard"))["capture"] is False
    assert not clips.running


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows' own")
async def test_old_plain_clips_are_sealed(db, settings_store, activity, quiet):
    await db.execute("INSERT INTO clips (id, content, preview, kind, bytes, source_app, created_at) "
                     "VALUES ('clip_old', 'an old note', 'an old note', 'text', 11, '', '2026-12-01T10:00:00+00:00')")
    clips = ClipboardService(db, settings_store, activity)
    assert await clips.seal_old() == 1
    row = await db.fetch_one("SELECT content FROM clips WHERE id = 'clip_old'")
    assert row["content"].startswith("seal1:")
    assert (await clips.history())[0]["preview"] == "an old note"


async def test_the_phrases_and_tools(db, settings_store, activity, quiet):
    from backend.ai.tools import clipboard_history_tools as tools
    from backend.ai.tools.clipboard_history_tools import clip_said
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core.permissions import Risk

    assert clip_said("turn on clipboard history") == ("clipboard_history", {"action": "on"})
    assert clip_said("Jarvis, what did I copy earlier?") == ("clipboard_history", {"action": "list"})
    assert clip_said("show my clipboard history") == ("clipboard_history", {"action": "show"})
    assert clip_said("stop keeping my clipboard") == ("clipboard_history", {"action": "off"})
    assert clip_said("clear my clipboard history") == ("clear_clipboard_history", {})
    assert clip_said("copy this file to the desktop") is None
    assert clip_said("copy number 2 again") == ("copy_clip_again", {"number": 2})
    assert clip_said("copy the third one again") == ("copy_clip_again", {"number": 3})
    clips = ClipboardService(db, settings_store, activity)
    registry = ToolRegistry(ToolContext(clipboard=clips))
    tools.register(registry)
    run = lambda name, **kw: registry.get(name).handler(registry.context, **kw)  # noqa: E731
    off = await run("clipboard_history", action="list")
    assert "Clipboard history is off" in off.message
    await clips.add("https://example.com/recipes/lemon-cake", "chrome.exe")
    await clips.add("sam@example.com", "outlook.exe")
    listed = await run("clipboard_history", action="list")
    assert listed.message.startswith("The last things you copied:\n1. sam@example.com (")
    assert "from outlook)" in listed.message and "2. https://example.com/recipes/lemon-cake" in listed.message
    again = await run("copy_clip_again", number=2)
    assert again.ok and quiet == ["https://example.com/recipes/lemon-cake"]
    assert clips._last_seen == "https://example.com/recipes/lemon-cake"     # not kept a second time
    assert not (await run("copy_clip_again", number=5)).ok
    clear = registry.get("clear_clipboard_history")
    assert clear.risk == Risk.HIGH and "can't be undone" in clear.confirm_summary({})
    assert (await run("clear_clipboard_history")).message == "Cleared 2 things from your clipboard history."


def test_the_card_and_routes():
    card = (ROOT / "frontend/src/components/ClipboardCard.tsx").read_text(encoding="utf-8")
    assert "'/clipboard/switch'" in card and "/copy`" in card and "'jarvis:clipboard'" in card
    assert "window.confirm(" in card                          # Clear all asks first
    assert "<ClipboardCard />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    from backend.api import personal_routes

    paths = {getattr(r, "path", "") for r in personal_routes.router.routes}
    assert {"/clipboard/switch", "/clipboard/{clip_id}/copy"} <= paths
    assert cb.DEFAULT_KEEP == 200
