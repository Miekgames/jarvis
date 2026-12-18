"""2.0 stage 11: reliability -- a checked backup every day on another drive (14 kept),
a daily database check, and a Discord DM plus a notification on screen for the
problems restarting can't fix: crashing again and again, a part that stays down,
a nearly full drive, a damaged database."""
from __future__ import annotations

import sqlite3
import time
from collections import namedtuple
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.util import iso
from backend.systemmon import reliability as reliability_module
from backend.systemmon.reliability import (KEEP, SETTING, BackupError, Reliability, _crash_lines, _drive,
                                           default_folder, verify)

NOW = datetime(2026, 12, 5, 14, 0).astimezone()
Usage = namedtuple("Usage", "total used free")
GB = 1024 ** 3


class Notes:
    def __init__(self):
        self.made = []

    async def create(self, **fields):
        self.made.append(fields)


class Discord:
    def __init__(self):
        self.sent = []

    async def dm_owners(self, text):
        self.sent.append(text)
        return 1


class Health:
    def __init__(self, checks=None):
        self.checks = checks or {}

    def last(self):
        return {"checks": self.checks}


@pytest.fixture
async def rel(db, settings, settings_store, activity, audit, tmp_path):
    folder = tmp_path / "other drive" / "JARVIS Backups"
    await settings_store.set(SETTING, {"folder": str(folder)})
    services = {"audit": audit, "discord": Discord()}
    made = Reliability(db, settings, settings_store, activity, Notes(), services)
    made.backup_folder = folder
    yield made
    await made.stop()


def _said(rel):
    return [n["title"] for n in rel.notifications.made], rel.services["discord"].sent


# ---------------------------------------------------------------------------
# backups
# ---------------------------------------------------------------------------
async def test_a_backup_is_a_checked_copy_in_the_backup_folder(rel, db):
    await db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('probe', '1', 'x')")
    result = await rel.backup_now(note="manual")
    path = Path(result["path"])
    assert path.parent == rel.backup_folder and path.name.startswith("jarvis_") and path.suffix == ".db"
    assert result["verified"] and "sound" in result["detail"]
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name], "one file: no -wal or -shm beside it"
    copy = sqlite3.connect(str(path))
    assert copy.execute("SELECT value FROM settings WHERE key = 'probe'").fetchone() == ("1",), "a real copy"
    assert copy.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    copy.close()
    assert result["size"] == path.stat().st_size
    status = await rel.status()
    assert status["last"]["path"] == str(path) and status["last"]["verified"]
    assert status["backups"][0]["note"] == "manual" and status["backups"][0]["exists"]
    assert status["next_due"] and status["keep"] == KEEP == 14
    assert status["folder"] == str(rel.backup_folder)
    assert len(status["disks"]) == 1, "the data and the backups share a drive here: listed once"


@pytest.mark.windows            # drive letters: C: and M: are Windows'
def test_it_goes_to_another_drive_by_default():
    """JARVIS's data is on M:, so the default folder is in the Windows home folder on C:."""
    assert default_folder() == Path.home() / "JARVIS Backups"
    assert _drive(Path("C:/Users/someone/JARVIS Backups")) == "C:"
    assert _drive(Path("M:/somewhere/data")) == "M:"


async def test_the_status_says_whether_the_copies_are_on_another_drive(rel, monkeypatch):
    status = await rel.status()
    assert status["other_drive"] is False, "the test folder shares the data's drive, and it says so"
    monkeypatch.setattr(reliability_module, "_drive", lambda path: "C:" if "Backups" in str(path) else "M:")
    status = await rel.status()
    assert status["other_drive"] is True and status["drive"] == "C:" and status["data_drive"] == "M:"


def test_a_broken_copy_fails_its_check(tmp_path):
    broken = tmp_path / "jarvis_broken.db"
    broken.write_bytes(b"this is not a database" * 100)
    good, detail = verify(broken)
    assert not good and detail


async def test_only_the_newest_14_checked_copies_are_kept(rel, db, tmp_path):
    rel.backup_folder.mkdir(parents=True)
    for n in range(16):
        old = rel.backup_folder / f"jarvis_old_{n:02d}.db"
        old.write_bytes(b"x")
        await db.execute("INSERT INTO backups (id, ts, path, size, verified, note) VALUES (?,?,?,?,1,'')",
                         (f"old{n}", iso(NOW - timedelta(days=30 - n)), str(old), 1))
    failed = rel.backup_folder / "jarvis_failed.db"
    failed.write_bytes(b"x")
    (rel.backup_folder / "jarvis_old_00.db-wal").write_bytes(b"x")
    await db.execute("INSERT INTO backups (id, ts, path, size, verified, note) VALUES (?,?,?,?,0,'')",
                     ("bad", iso(NOW - timedelta(days=1)), str(failed), 1))
    someone_elses = tmp_path / "notes.db"
    someone_elses.write_bytes(b"keep me")
    await db.execute("INSERT INTO backups (id, ts, path, size, verified, note) VALUES (?,?,?,?,1,'')",
                     ("odd", iso(NOW - timedelta(days=60)), str(someone_elses), 1))

    result = await rel.backup_now()
    rows = await db.fetch_all("SELECT id FROM backups")
    assert len(rows) == KEEP, "the new copy and the 13 newest old ones"
    assert result["pruned"] == 16 + 1 + 1 - (KEEP - 1)
    on_disk = sorted(p.name for p in rel.backup_folder.glob("jarvis*.db"))
    assert len(on_disk) == KEEP and "jarvis_failed.db" not in on_disk
    assert "jarvis_old_00.db" not in on_disk and "jarvis_old_15.db" in on_disk
    assert not (rel.backup_folder / "jarvis_old_00.db-wal").exists(), "its leftovers go with it"
    assert someone_elses.exists(), "only JARVIS's own backup files are ever deleted"


async def test_no_room_means_no_backup_and_a_clear_reason(rel, monkeypatch):
    monkeypatch.setattr(reliability_module.shutil, "disk_usage", lambda path: Usage(100 * GB, 100 * GB, 1024))
    with pytest.raises(BackupError, match="There isn't room"):
        await rel.backup_now()


async def test_a_backup_is_made_once_a_day(rel, db):
    assert await rel._backup_if_due(NOW) == "done"
    assert await rel._backup_if_due(NOW) == "not due"
    await db.execute("UPDATE backups SET ts = ?", (iso(NOW - timedelta(hours=25)),))
    assert await rel._backup_if_due(NOW) == "done"
    assert len(await db.fetch_all("SELECT id FROM backups")) == 2
    assert _said(rel) == ([], []), "a backup that works says nothing"


async def test_a_failed_backup_is_said_once_retried_in_an_hour_then_cleared(rel, monkeypatch):
    real = rel.backup_now

    async def broken(note=""):
        raise BackupError("The C: drive couldn't be written to.")

    monkeypatch.setattr(rel, "backup_now", broken)
    assert await rel._backup_if_due(NOW) == "failed"
    titles, dms = _said(rel)
    assert titles == ["JARVIS's daily backup failed"]
    assert len(dms) == 1 and dms[0].startswith("⚠️ **JARVIS's daily backup failed**")
    assert "try again in an hour" in dms[0] and str(rel.backup_folder) in dms[0]
    assert rel.notifications.made[0]["priority"] == "high" and rel.notifications.made[0]["source"] == "reliability"

    assert (await rel.status())["problems"][0]["dm"] is True, "the panel can say it went to Discord"

    assert await rel._backup_if_due(NOW) == "waiting to retry"
    assert len(_said(rel)[1]) == 1, "said once, not every ten minutes"

    rel._backup_failed_at = time.time() - 3700
    monkeypatch.setattr(rel, "backup_now", real)
    assert await rel._backup_if_due(NOW) == "done"
    assert _said(rel)[1][-1] == "✅ JARVIS's backups are working again."
    assert (await rel.status())["problems"] == []


# ---------------------------------------------------------------------------
# the database check
# ---------------------------------------------------------------------------
async def test_a_damaged_database_is_said_with_the_last_good_backup(rel, monkeypatch):
    await rel.backup_now()

    async def damaged():
        return "*** in database main ***\nPage 7 is never used"

    monkeypatch.setattr(rel.db, "integrity_check", damaged)
    assert await rel._integrity_if_due(NOW) == "damaged"
    titles, dms = _said(rel)
    assert titles == ["JARVIS's database is damaged"]
    assert "Page 7 is never used" in dms[0] and "last good backup is from" in dms[0]
    assert str(rel.backup_folder) in dms[0]
    assert await rel._integrity_if_due(NOW) == "not due", "once a day"
    status = await rel.status()
    assert status["integrity"]["result"].startswith("***") and status["problems"][0]["key"] == "database"

    async def sound():
        return "ok"

    monkeypatch.setattr(rel.db, "integrity_check", sound)
    rel.integrity["checked_at"] = iso(NOW - timedelta(hours=25))
    assert await rel._integrity_if_due(NOW) == "ok"
    assert _said(rel)[1][-1].startswith("✅") and (await rel.status())["problems"] == []


async def test_a_sound_database_says_nothing(rel):
    assert await rel._integrity_if_due(NOW) == "ok"
    assert _said(rel) == ([], [])


# ---------------------------------------------------------------------------
# drives
# ---------------------------------------------------------------------------
async def test_a_nearly_full_drive_is_said_once_reminded_then_cleared(rel, monkeypatch):
    free = {"value": 2 * GB}
    monkeypatch.setattr(reliability_module.shutil, "disk_usage",
                        lambda path: Usage(400 * GB, 400 * GB - free["value"], free["value"]))
    disks = await rel._disks()
    assert disks[0]["low"] and disks[0]["free_gb"] == 2.0
    titles, dms = _said(rel)
    assert len(titles) == 1 and "nearly full" in titles[0] and "2.0 GB free of 400.0 GB" in dms[0]

    await rel._disks()
    assert len(_said(rel)[1]) == 1, "not again on every pass"
    for problem in rel.problems.values():
        problem["said_at"] -= 13 * 3600
    await rel._disks()
    assert len(_said(rel)[1]) == 2, "a reminder after 12 hours while it lasts"

    free["value"] = 80 * GB
    await rel._disks()
    assert "has room again" in _said(rel)[1][-1] and rel.problems == {}


async def test_a_big_drive_with_a_little_left_counts_as_nearly_full(rel, monkeypatch):
    monkeypatch.setattr(reliability_module.shutil, "disk_usage", lambda path: Usage(4000 * GB, 0, 30 * GB))
    assert not (await rel._disks())[0]["low"], "30 GB free is plenty, whatever the share"
    monkeypatch.setattr(reliability_module.shutil, "disk_usage", lambda path: Usage(400 * GB, 0, 15 * GB))
    assert (await rel._disks())[0]["low"], "under 5% and under 20 GB"
    monkeypatch.setattr(reliability_module.shutil, "disk_usage", lambda path: Usage(40 * GB, 0, 4.5 * GB))
    assert (await rel._disks())[0]["low"], "under 5 GB, whatever the share"


# ---------------------------------------------------------------------------
# parts that stay down after the health monitor's restarts
# ---------------------------------------------------------------------------
async def test_a_part_that_stays_down_ten_minutes_is_said(rel):
    rel.services["health"] = Health({"tasks": {"status": "offline", "detail": "The task engine stopped"},
                                     "realtime": {"status": "offline", "detail": "No dashboard connected"}})
    assert await rel._parts_down() == [], "not straight away: the health monitor restarts it first"
    rel._down_since["tasks"] -= 601
    assert await rel._parts_down() == ["tasks"]
    titles, dms = _said(rel)
    assert titles == ["The task engine has stopped working"]
    assert "Restarting it didn't help" in dms[0]
    assert "realtime" not in rel._down_since, "no dashboard open isn't a fault"

    rel.services["health"].checks["tasks"] = {"status": "online", "detail": "running"}
    assert await rel._parts_down() == []
    assert _said(rel)[1][-1] == "✅ The task engine is working again."


async def test_the_ai_being_down_says_what_it_means(rel):
    rel.services["health"] = Health({"ai": {"status": "error", "detail": "no AI provider is reachable. Is Ollama running?"}})
    await rel._parts_down()
    rel._down_since["ai"] -= 700
    await rel._parts_down()
    assert "No AI provider is reachable. Is Ollama running? JARVIS can't answer until it's running again." \
        in _said(rel)[1][0]


async def test_a_part_that_comes_back_quickly_says_nothing(rel):
    rel.services["health"] = Health({"scheduler": {"status": "offline", "detail": "stopped"}})
    await rel._parts_down()
    rel.services["health"].checks["scheduler"] = {"status": "online", "detail": "running"}
    await rel._parts_down()
    assert _said(rel) == ([], []) and rel._down_since == {}


# ---------------------------------------------------------------------------
# crashing again and again
# ---------------------------------------------------------------------------
def _log(settings, *lines):
    folder = Path(settings.DATA_DIR) / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "autostart.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


RESTARTS = ("2026-12-05 13:46:00  backend exited with code 1 after 5m -- restarting",
            "2026-12-05 13:51:00  backend exited with code 4294967295 after 4m -- restarting",
            "2026-12-05 13:55:00  backend exited with code 1 after 4m -- restarting")
CRASHES = ("2026-12-05 13:52:10  backend exited with code 1 after 12s (crash 1/6) -- retrying in 5s",
           "2026-12-05 13:52:30  backend exited with code 1 after 14s (crash 2/6) -- retrying in 10s",
           "2026-12-05 13:53:00  backend is up on 8000 (pid 1234)")


async def test_the_owner_restarting_it_is_not_crashing(rel, settings):
    _log(settings, *RESTARTS)
    assert await rel._crash_loop(NOW) == 0
    assert _said(rel) == ([], [])


async def test_dying_right_after_starting_twice_is_said_once(rel, settings, db, settings_store, activity, audit):
    _log(settings, *RESTARTS, *CRASHES)
    assert await rel._crash_loop(NOW) == 2
    titles, dms = _said(rel)
    assert titles == ["JARVIS keeps crashing"] and "the last at 13:52" in dms[0]
    assert await rel._crash_loop(NOW) == 2
    assert len(_said(rel)[1]) == 1

    again = Reliability(db, settings, settings_store, activity, Notes(), {"discord": Discord()})
    await again._crash_loop(NOW)
    assert again.services["discord"].sent == [], "a restart doesn't say the same crashes again"


async def test_old_crashes_are_left_alone(rel, settings):
    _log(settings, *CRASHES)
    assert await rel._crash_loop(NOW + timedelta(hours=2)) == 0
    assert _said(rel) == ([], [])


async def test_the_supervisor_giving_up_is_said_when_jarvis_is_back(rel, settings):
    _log(settings, *[f"2026-12-05 09:0{n}:00  backend exited with code 1 after 9s (crash {n}/6) -- retrying"
                     for n in range(1, 7)],
         "2026-12-05 09:06:30  ! the backend has died 6 times in a row within 120s each. Giving up rather than looping.",
         "2026-12-05 13:58:00  --- autostart: waiting 8s for the desktop to settle")
    assert await rel._crash_loop(NOW) == 6
    titles, dms = _said(rel)
    assert titles == ["JARVIS kept crashing and stopped"]
    assert "died 6 times in a row" in dms[0] and "09:06" in dms[0]
    await rel._crash_loop(NOW)
    assert len(_said(rel)[1]) == 1


async def test_a_give_up_from_weeks_ago_isnt_news(rel, settings):
    _log(settings, "2026-11-01 09:06:30  ! the backend has died 6 times in a row within 120s each.")
    await rel._crash_loop(NOW)
    assert _said(rel) == ([], [])


def test_the_crash_lines_come_from_the_real_log_format(tmp_path):
    log = tmp_path / "autostart.log"
    log.write_text("\n".join(RESTARTS + CRASHES) + "\n", encoding="utf-8")
    crashes, gave_up = _crash_lines(log, NOW)
    assert crashes == ["2026-12-05 13:52:10", "2026-12-05 13:52:30"] and gave_up is None
    assert _crash_lines(tmp_path / "missing.log", NOW) == ([], None)


# ---------------------------------------------------------------------------
# telling the owner
# ---------------------------------------------------------------------------
async def test_without_discord_it_still_shows_on_screen(rel):
    rel.services.pop("discord")
    assert await rel.alert("x", "Something's wrong", "Details.")
    assert [n["title"] for n in rel.notifications.made] == ["Something's wrong"]
    assert rel.problems["x"]["dm"] is False, "never claims a DM that didn't go"


async def test_a_problem_is_audited(rel, db):
    await rel.alert("x", "Something's wrong", "Details.")
    rows = await db.fetch_all("SELECT * FROM audit_log")
    assert any("reliability.problem" in str(dict(row).values()) for row in rows)


async def test_one_pass_does_everything(rel, settings):
    _log(settings, *RESTARTS)
    done = await rel.check(NOW)
    assert done["backup"] == "done" and done["integrity"] == "ok" and done["crashes"] == 0
    assert done["disks"] and done["down"] == []


async def test_it_starts_and_stops(rel, monkeypatch):
    monkeypatch.setattr(reliability_module, "FIRST_CHECK_SECONDS", 3600)
    await rel.start()
    assert rel._task is not None
    await rel.stop()
    assert rel._task is None


# ---------------------------------------------------------------------------
# Discord, the routes, the tools, the backup task and the words
# ---------------------------------------------------------------------------
async def test_problems_reach_every_paired_owner_whatever_the_notify_switch(settings_store):
    from tests.test_discord_bridge import Confirmations, DMUser, Orchestrator, Permissions
    from backend.integrations.discord_bridge import DiscordBridge

    bridge = DiscordBridge(settings_store, Orchestrator(), Permissions(), Confirmations())
    users = {42: DMUser(), 43: DMUser()}
    bridge.client = SimpleNamespace(user=SimpleNamespace(id=999), is_closed=lambda: False, guilds=[],
                                    get_user=lambda uid: users.get(uid))
    await bridge._save(owners=[{"id": "42", "name": "a"}, {"id": "43", "name": "b"}])
    assert (await bridge.config())["notify"] is False
    assert await bridge.dm_owners("⚠️ **Drive C: is nearly full**") == 2
    assert users[42].dm_channel.sent == ["⚠️ **Drive C: is nearly full**"] == users[43].dm_channel.sent

    await bridge.set_notify(True)
    await bridge._on_notification(SimpleNamespace(data={"title": "Drive C: is nearly full", "source": "reliability"}))
    assert len(users[42].dm_channel.sent) == 1, "not twice: it went as its own DM already"

    bridge.permissions.on = False
    assert await bridge.dm_owners("x") == 0, "the Discord permission still gates it"


def test_the_routes(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import reliability_routes
    from backend.api.deps import current_user

    class Fake:
        fail = False

        async def status(self):
            return {"folder": "C:/backups", "problems": []}

        async def backup_now(self, note=""):
            if self.fail:
                raise BackupError("There isn't room on C: for a backup: 0.1 GB free.")
            return {"path": "C:/backups/jarvis_1.db", "size": 10, "verified": True}

    fake = Fake()
    monkeypatch.setattr(reliability_routes.container, "get",
                        lambda name, default=None: fake if name == "reliability" else default)
    app = FastAPI()
    app.include_router(reliability_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    assert client.get("/api/reliability").json()["folder"] == "C:/backups"
    made = client.post("/api/reliability/backup").json()
    assert made["verified"] and made["status"]["problems"] == []
    fake.fail = True
    refused = client.post("/api/reliability/backup")
    assert refused.status_code == 500 and "There isn't room" in refused.json()["detail"]


async def test_the_tools(rel, registry):
    from backend.ai.tools import reliability_tools

    reliability_tools.register(registry)
    registry.context._services["reliability"] = rel
    told = await registry.dispatch("backups", {})
    assert told.ok and "no checked backup yet" in told.message and "No problems right now." in told.message
    made = await registry.dispatch("backup_jarvis", {})
    assert made.ok and "Backed up and checked" in made.message
    told = await registry.dispatch("backups", {})
    assert "Last backup:" in told.message and "1 checked copy on disk" in told.message


async def test_the_backup_task_uses_the_same_folder(rel):
    from backend.tasks.handlers.maintenance import backup_handler

    class Ctx:
        params = {"note": "manual"}
        services = {"reliability": rel, "db": rel.db, "settings": rel.settings}

        async def progress(self, *args, **kwargs):
            pass

    result = await backup_handler(Ctx())
    assert Path(result["path"]).parent == rel.backup_folder and result["verified"]


@pytest.mark.parametrize("said, tool", [
    ("back up jarvis", "backup_jarvis"),
    ("make a backup of your data", "backup_jarvis"),
    ("back up everything now", "backup_jarvis"),
])
def test_back_up_jarvis_means_its_own_data(said, tool):
    from backend.ai.orchestrator import _OWN_DATA
    from backend.ai.tools.dev_tools import dev_said

    found = dev_said(said)
    assert found and found[0] == "snapshot_project" and _OWN_DATA.fullmatch(found[1]["project"])


def test_back_up_my_game_is_still_a_project_snapshot():
    from backend.ai.orchestrator import _OWN_DATA
    from backend.ai.tools.dev_tools import dev_said

    assert not _OWN_DATA.fullmatch(dev_said("back up my snake game")[1]["project"])


def test_the_words_bring_the_backup_tools():
    from backend.ai.tools.registry import _BACKUPS

    for said in ("when was the last backup?", "are my backups working", "is anything wrong with you"):
        assert _BACKUPS.search(said), said
    for said in ("back up my snake game", "how are you", "what's the weather"):
        assert not _BACKUPS.search(said), said


def test_help_lists_them():
    from backend.services import help as help_module

    section = next(s for s in help_module.SECTIONS if s.key == "backups")
    assert {line.tool for line in section.lines} == {"backups", "backup_jarvis", "restore_backup",
                                                     "restore_settings_files", "open_panel"}


async def test_saying_back_up_jarvis_runs_the_backup_not_a_code_snapshot():
    from backend.ai.orchestrator import Orchestrator

    class Registry:
        context = None

        def __init__(self):
            self.calls = []

        def get(self, name):
            return object()

        async def dispatch(self, tool, arguments, conversation_id=None):
            self.calls.append((tool, arguments))
            return SimpleNamespace(ok=True, message="Backed up and checked.", data=None, meta={})

    brain = Orchestrator.__new__(Orchestrator)
    brain.registry = Registry()
    assert await brain._plain_dev("back up JARVIS now") == "Backed up and checked."
    assert brain.registry.calls == [("backup_jarvis", {})]
