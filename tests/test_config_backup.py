"""The settings files outside the database, kept sealed with each backup (2.0 security:
configuration backups), and put back on request -- at the PC only, asked first, undoable."""
from __future__ import annotations

import json
import sys

import pytest

from backend.ai.tools.reliability_tools import restore_said
from backend.systemmon import config_backup
from backend.systemmon import restore as restoring
from backend.systemmon.reliability import SETTING, BackupError, Reliability

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
KEY = "sk-" + "test-" + "abcdef123456"


class Notes:
    async def create(self, **fields):
        pass


class Asker:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


@pytest.fixture
async def rel(db, settings, settings_store, activity, audit, tmp_path, monkeypatch):
    folder = tmp_path / "other drive" / "JARVIS Backups"
    await settings_store.set(SETTING, {"folder": str(folder)})
    monkeypatch.setattr(restoring, "supervised", lambda: False)
    made = Reliability(db, settings, settings_store, activity, Notes(), {"audit": audit})
    yield made
    await made.stop()


def _files(settings, env="JARVIS_PORT=8000\n"):
    (settings.ROOT / ".env").write_text(env + f"ANTHROPIC_API_KEY={KEY}\n", encoding="utf-8")
    (settings.DATA_DIR / "email.json").write_text(json.dumps({"address": "me@example.org"}), encoding="utf-8")


# ----------------------------------------------------------------------
# kept with every backup
# ----------------------------------------------------------------------
@windows_only
async def test_a_backup_keeps_the_settings_files_sealed(rel, settings):
    _files(settings)
    done = await rel.backup_now(note="daily")
    assert sorted(done["settings"]) == [".env", "email.json"] and done["settings_error"] == ""
    copy = config_backup.beside(__import__("pathlib").Path(done["path"]))
    assert copy.exists()
    raw = copy.read_text(encoding="utf-8")
    assert raw.startswith("dpapi:") and KEY not in raw and "me@example.org" not in raw     # never plain
    assert config_backup.read(copy)["root/.env"].endswith(f"ANTHROPIC_API_KEY={KEY}\n")
    status = await rel.status()
    assert status["backups"][0]["settings"] is True


async def test_without_sealing_no_settings_copy_is_made(rel, settings, monkeypatch):
    from backend.core import secrets

    _files(settings)
    monkeypatch.setattr(secrets, "_dpapi", lambda data, protect: None)
    done = await rel.backup_now(note="daily")
    assert done["verified"] and done["settings"] == [] and "can't seal" in done["settings_error"]
    assert not config_backup.beside(__import__("pathlib").Path(done["path"])).exists()


async def test_nothing_to_keep_is_fine(rel):
    done = await rel.backup_now(note="daily")
    assert done["settings"] == [] and done["settings_error"] == ""


@windows_only
async def test_the_settings_copy_goes_with_its_backup(rel, settings, db, monkeypatch):
    from backend.systemmon import reliability as module

    _files(settings)
    monkeypatch.setattr(module, "KEEP", 1)
    first = await rel.backup_now(note="one")
    second = await rel.backup_now(note="two")
    from pathlib import Path

    assert not Path(first["path"]).exists() and not config_backup.beside(Path(first["path"])).exists()
    assert config_backup.beside(Path(second["path"])).exists()


# ----------------------------------------------------------------------
# putting them back
# ----------------------------------------------------------------------
@windows_only
async def test_putting_them_back_keeps_how_they_were(rel, settings):
    _files(settings, env="JARVIS_PORT=8000\n")
    then = await rel.backup_now(note="daily")
    _files(settings, env="JARVIS_PORT=9999\n")
    (settings.ROOT / ".env.sealed").write_text("{}", encoding="utf-8")          # not in that backup: left alone
    done = await rel.restore_settings(then["id"])
    assert sorted(done["restored"]) == [".env", "email.json"] and "the backup from" in done["said"]
    assert (settings.ROOT / ".env").read_text(encoding="utf-8").startswith("JARVIS_PORT=8000\n")
    assert (settings.ROOT / ".env.sealed").read_text(encoding="utf-8") == "{}"
    assert done["before"] and config_backup.read(__import__("pathlib").Path(done["before"]))["root/.env"].startswith(
        "JARVIS_PORT=9999")
    undone = await rel.restore_settings(undo=True)
    assert (settings.ROOT / ".env").read_text(encoding="utf-8").startswith("JARVIS_PORT=9999\n")
    assert "before the last settings restore" in undone["said"]


async def test_a_backup_without_settings_says_so(rel, settings):
    then = await rel.backup_now(note="daily")             # nothing to keep
    with pytest.raises(BackupError, match="no copy of the settings files"):
        await rel.restore_settings(then["id"])
    with pytest.raises(BackupError, match="no settings restore to undo"):
        await rel.restore_settings(undo=True)


def test_a_copy_from_elsewhere_is_refused(tmp_path):
    odd = tmp_path / "x.config"
    odd.write_text("not sealed", encoding="utf-8")
    with pytest.raises(config_backup.ConfigBackupError, match="couldn't be opened"):
        config_backup.read(odd)


# ----------------------------------------------------------------------
# the tool and the phrases
# ----------------------------------------------------------------------
@windows_only
async def test_the_tool_only_at_the_pc_and_asked_first(rel, settings, monkeypatch):
    from backend.ai.tools import reliability_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.security import context as security_context

    _files(settings, env="JARVIS_PORT=8000\n")
    await rel.backup_now(note="daily")
    _files(settings, env="JARVIS_PORT=9999\n")
    asker = Asker(False)
    registry = ToolRegistry(ToolContext(reliability=rel, confirmations=asker))
    reliability_tools.register(registry)

    monkeypatch.setattr(security_context, "is_local", lambda: False)
    away = await registry.dispatch("restore_settings_files", {"which": ""})
    assert not away.ok and "only done at the PC" in away.message and asker.asked == []

    monkeypatch.setattr(security_context, "is_local", lambda: True)
    refused = await registry.dispatch("restore_settings_files", {"which": ""})
    assert not refused.ok and "Put the settings files" in asker.asked[0]["summary"]
    assert (settings.ROOT / ".env").read_text(encoding="utf-8").startswith("JARVIS_PORT=9999")

    registry.context._services["confirmations"] = Asker(True)
    done = await registry.dispatch("restore_settings_files", {"which": ""})
    assert done.ok and "take effect the next time JARVIS starts" in done.message
    assert (settings.ROOT / ".env").read_text(encoding="utf-8").startswith("JARVIS_PORT=8000")
    undone = await registry.dispatch("restore_settings_files", {"which": "before the settings restore"})
    assert undone.ok and (settings.ROOT / ".env").read_text(encoding="utf-8").startswith("JARVIS_PORT=9999")


@pytest.mark.parametrize("said, expected", [
    ("put my settings files back from yesterday's backup", ("restore_settings_files", {"which": "yesterday"})),
    ("restore my .env from backup #3", ("restore_settings_files", {"which": "#3"})),
    ("undo the settings restore", ("restore_settings_files", {"which": "before the settings restore"})),
    ("restore yesterday's backup", ("restore_backup", {"which": "yesterday"})),
    ("restore my files from yesterday", None),
])
def test_the_phrases(said, expected):
    assert restore_said(said) == expected
