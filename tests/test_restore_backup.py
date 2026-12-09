"""Restoring JARVIS's data from one of its own backups (follows 2.0 stage 11).

Asking for it makes a checked copy of now first and leaves a note; the next start
puts the chosen copy in place before the database opens -- only that exact file,
only if it's still sound -- and says how it went. Anything wrong leaves the data
exactly as it was.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.ai.tools.reliability_tools import restore_said
from backend.db.database import Database
from backend.systemmon import restore as restoring
from backend.systemmon.reliability import SETTING, BackupError, Reliability


class Notes:
    def __init__(self):
        self.made = []

    async def create(self, **fields):
        self.made.append(fields)


@pytest.fixture
async def rel(db, settings, settings_store, activity, audit, tmp_path, monkeypatch):
    folder = tmp_path / "other drive" / "JARVIS Backups"
    await settings_store.set(SETTING, {"folder": str(folder)})
    monkeypatch.setattr(restoring, "supervised", lambda: False)     # never stop the test run
    made = Reliability(db, settings, settings_store, activity, Notes(), {"audit": audit})
    yield made
    await made.stop()


async def _remember(db, key, value):
    await db.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?,?,?)", (key, value, "t"))


async def test_asking_makes_a_copy_of_now_and_leaves_a_note(rel, db, settings):
    await _remember(db, "probe", '"then"')
    then = await rel.backup_now(note="daily")
    await _remember(db, "probe", '"now"')

    result = await rel.restore(then["id"])
    assert result["restarting"] is False and Path(result["before"]).exists()
    note = restoring.pending(settings.DATA_DIR)
    assert note["path"] == then["path"] and note["before"] == result["before"]
    assert note["sha256"] == restoring.sha256(Path(then["path"]))

    status = await rel.status()
    assert status["restore_waiting"]["path"] == then["path"]
    befores = [b for b in status["backups"] if b["note"].startswith("before the restore of")]
    assert len(befores) == 1 and befores[0]["verified"]

    assert await rel.cancel_restore() is True
    assert restoring.pending(settings.DATA_DIR) is None and (await rel.status())["restore_waiting"] is None


async def test_only_jarvis_own_checked_copies_can_be_restored(rel, db, tmp_path):
    elsewhere = tmp_path / "Downloads" / "jarvis_2026.db"
    elsewhere.parent.mkdir()
    await db.backup_to(elsewhere)
    await db.execute("INSERT INTO backups (id, ts, path, size, verified, note) VALUES (?,?,?,?,?,?)",
                     ("bkp_out", "2026-12-01T03:00:00+00:00", str(elsewhere), 1, 1, ""))
    with pytest.raises(BackupError, match="Only JARVIS's own backups"):
        await rel.restore("bkp_out")

    made = await rel.backup_now()
    Path(made["path"]).write_bytes(b"not a database at all")
    with pytest.raises(BackupError, match="can't be used"):
        await rel.restore(made["id"])

    with pytest.raises(BackupError, match="no backup by that name"):
        await rel.restore("bkp_nothing")


async def test_the_next_start_puts_the_copy_in_place(settings, tmp_path):
    live = Database(settings.DB_PATH)
    await live.connect()
    await _remember(live, "probe", '"then"')
    copy = tmp_path / "jarvis_then.db"
    await live.backup_to(copy)
    await _remember(live, "probe", '"now"')
    await _remember(live, "added later", '"x"')
    restoring.write_pending(settings.DATA_DIR, copy, str(tmp_path / "jarvis_before.db"), "the backup from then")
    # Left as a crash would leave it: the write-ahead log still holding the newest writes.
    await live.close()

    result = restoring.apply_pending(settings.DATA_DIR, settings.DB_PATH)
    assert result["ok"] is True and restoring.pending(settings.DATA_DIR) is None

    again = Database(settings.DB_PATH)
    await again.connect()
    try:
        assert await again.fetch_value("SELECT value FROM settings WHERE key = 'probe'") == '"then"'
        assert await again.fetch_value("SELECT COUNT(*) FROM settings WHERE key = 'added later'") == 0
    finally:
        await again.close()
    told = restoring.take_result(settings.DATA_DIR)
    assert told["ok"] is True and told["said"] == "the backup from then"
    assert restoring.take_result(settings.DATA_DIR) is None              # said once


async def test_a_changed_or_missing_copy_leaves_the_data_alone(settings, tmp_path):
    live = Database(settings.DB_PATH)
    await live.connect()
    await _remember(live, "probe", '"then"')
    copy = tmp_path / "jarvis_then.db"
    await live.backup_to(copy)
    await _remember(live, "probe", '"now"')
    await live.close()

    restoring.write_pending(settings.DATA_DIR, copy, "", "the backup from then")
    with open(copy, "ab") as handle:
        handle.write(b"tampered")
    result = restoring.apply_pending(settings.DATA_DIR, settings.DB_PATH)
    assert result["ok"] is False and "changed after it was chosen" in result["why"]

    restoring.write_pending(settings.DATA_DIR, copy, "", "the backup from then")
    copy.unlink()
    result = restoring.apply_pending(settings.DATA_DIR, settings.DB_PATH)
    assert result["ok"] is False and "isn't there any more" in result["why"]

    again = Database(settings.DB_PATH)
    await again.connect()
    try:
        assert await again.fetch_value("SELECT value FROM settings WHERE key = 'probe'") == '"now"'
    finally:
        await again.close()
    assert restoring.apply_pending(settings.DATA_DIR, settings.DB_PATH) is None   # one attempt only


async def test_once_up_again_it_says_so_and_lists_every_copy(rel, db, settings):
    first = await rel.backup_now(note="daily")
    second = await rel.backup_now(note="asked for")
    before = await rel.backup_now(note="before the restore")
    # The restored database only knew the first copy.
    await db.execute("DELETE FROM backups WHERE id IN (?, ?)", (second["id"], before["id"]))
    (Path(settings.DATA_DIR) / restoring.RESULT).write_text(json.dumps(
        {"ok": True, "path": first["path"], "before": before["path"], "said": "the backup from Monday"}))

    await rel.start()
    note = rel.notifications.made[-1]
    assert note["title"] == "Restored the backup from Monday" and Path(before["path"]).name in note["body"]
    labels = {Path(b["path"]).name: b["note"] for b in (await rel.status())["backups"]}
    # Labels come back from the copy made just before, which knew them all.
    assert labels[Path(second["path"]).name] == "asked for"
    assert labels[Path(before["path"]).name] == "before the restore of the backup from Monday"
    assert labels[Path(first["path"]).name] == "daily"

    # ...so "undo the restore" finds that copy by name.
    from backend.services.snapshots import pick

    kept = [b for b in (await rel.status())["backups"] if b["verified"] and b["exists"]]
    listing = [{"number": n, "label": b["note"], "when": b["ts"], "path": b["path"]} for n, b in enumerate(kept, 1)]
    assert pick(listing, "before the restore")["path"] == before["path"]


async def test_a_failed_restore_is_said_too(rel, settings):
    (Path(settings.DATA_DIR) / restoring.RESULT).write_text(json.dumps(
        {"ok": False, "path": "x", "before": "", "said": "the backup from Monday", "why": "the backup isn't there any more"}))
    await rel.start()
    note = rel.notifications.made[-1]
    assert note["title"] == "The restore didn't happen" and "exactly as it was" in note["body"]
    assert note["priority"] == "high"


async def test_pruning_never_takes_the_copy_being_restored(rel, db, monkeypatch):
    from backend.systemmon import reliability as reliability_module

    monkeypatch.setattr(reliability_module, "KEEP", 1)
    oldest = await rel.backup_now(note="daily")
    await rel.restore(oldest["id"])                     # makes a newer "before" copy; KEEP is 1
    assert Path(oldest["path"]).exists()
    await rel.backup_now(note="daily")                  # still waiting: still kept
    assert Path(oldest["path"]).exists()


@pytest.mark.parametrize("said,which", [
    ("restore yesterday's backup", "yesterday"),
    ("Jarvis, go back to the backup from Monday morning", "Monday morning"),
    ("restore backup #3", "#3"),
    ("restore the backup", ""),
    ("restore your data from last night", "last night"),
    ("undo the restore", "before the restore"),
    ("restore the latest backup", "latest"),
])
def test_restore_is_understood(said, which):
    assert restore_said(said) == ("restore_backup", {"which": which})


@pytest.mark.parametrize("said", ["restore my files from backup", "restore the project snapshot",
                                  "restore my photos backup", "back up jarvis now"])
def test_other_restores_are_left_alone(said):
    assert restore_said(said) is None


async def test_the_tool_asks_about_the_exact_copy(rel, db):
    from backend.ai.tools.registry import ALWAYS_ASK, ToolContext, ToolRegistry
    from backend.ai.tools import reliability_tools

    registry = ToolRegistry(ToolContext())
    reliability_tools.register(registry)
    tool = registry.get("restore_backup")
    assert "restore_backup" in ALWAYS_ASK

    made = await rel.backup_now(note="daily")
    prepared = await tool.prepare({"reliability": rel}, {"which": ""})
    assert prepared["id"] == made["id"] and prepared["said"].startswith("the backup from ")
    summary = tool.confirm_summary(prepared)
    assert "can be undone" in summary and "restarts" in summary

    stopped = await tool.prepare({"reliability": rel}, {"which": "the purple one"})
    assert stopped.ok is False and "#1" in stopped.message


def test_a_phone_cant_restore_unless_its_switch_is_on():
    from backend.security import device_permissions as devices

    group = devices.group_for("restore_backup", "system.info", {"which": ""})
    assert group is not None and group.key == "restore" and group.default is False
    assert devices.check({}, "phone-1", "restore_backup", "system.info") is group
    assert devices.check({}, None, "restore_backup", "system.info") is None      # at the PC
    assert devices.group_for("backups", "system.info") is None                   # looking is fine anywhere


async def test_two_backups_in_one_second_are_two_files(rel):
    one = await rel.backup_now(note="daily")
    two = await rel.backup_now(note="asked for")
    assert one["path"] != two["path"] and Path(one["path"]).exists() and Path(two["path"]).exists()
