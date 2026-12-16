"""Security follow-up: how long JARVIS keeps its own records (tidying, off until turned on), the
security check-up, keys sealed out of .env, keys removed from chats, and the permission report."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.security.checkup import (CheckUp, _plain_fields, clear_secrets_in_chats, find_secrets_in_chats,
                                      summary_line)
from backend.security.permission_report import PermissionReport, describe_change, save, text
from backend.security.retention import BY_KEY, KINDS, Retention, describe_days, kind_called, removal_line

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


# A token-shaped value made from pieces, so nothing that looks like a real key sits in the source.
FAKE_GITHUB = "gh" + "p_" + "A1b2C3d4E5" * 4


@pytest.fixture
def keep(db, settings_store, audit, activity):
    return Retention(db, settings_store, audit, activity)


async def _activity(db, days, n=1):
    for _ in range(n):
        await db.execute("INSERT INTO activity_log (ts, level, source, message, meta) VALUES (?,?,?,?,?)",
                         (ago(days), "info", "test", "something happened", "{}"))


# ----------------------------------------------------------------------
# what JARVIS keeps
# ----------------------------------------------------------------------
async def test_tidying_is_off_until_turned_on(keep, db):
    await _activity(db, 200, 3)
    await _activity(db, 1, 2)
    view = await keep.view()
    assert view["on"] is False
    activity = next(k for k in view["kinds"] if k["key"] == "activity")
    assert activity["rows"] == 5 and activity["past_limit"] == 3 and activity["days"] == 90
    assert view["would_remove"] >= 3
    assert await keep.run_if_due() == "off"
    assert await db.fetch_value("SELECT COUNT(*) FROM activity_log") == 5


async def test_turned_on_it_removes_only_what_is_past_its_limit(keep, db, audit):
    await _activity(db, 200, 3)
    await _activity(db, 1, 2)
    await keep.switch(True)
    removed = await keep.run()
    assert removed == {"activity": 3}
    assert await db.fetch_value("SELECT COUNT(*) FROM activity_log WHERE source = 'test'") == 2
    events = [r["event"] for r in await audit.recent(20)]
    assert "data.deleted" in events and "retention.switched" in events
    assert await keep.run_if_due() == "not due"          # once a day


async def test_only_finished_things_go(keep, db):
    for status, days in (("completed", 60), ("failed", 60), ("running", 60), ("completed", 2)):
        await db.execute("INSERT INTO tasks (id, name, type, status, created_at, finished_at) VALUES (?,?,?,?,?,?)",
                         (f"t-{status}-{days}", "x", "test", status, ago(days), ago(days)))
    await db.execute("INSERT INTO task_logs (task_id, ts, level, message) VALUES (?,?,?,?)",
                     ("t-completed-60", ago(60), "info", "log line"))
    for read, days in ((1, 120), (0, 120), (1, 5)):
        await db.execute("INSERT INTO notifications (id, ts, priority, title, body, source, read, dismissed)"
                         " VALUES (?,?,?,?,?,?,?,0)", (f"n{read}{days}", ago(days), "normal", "t", "b", "x", read))
    await keep.switch(True)
    removed = await keep.run()
    assert removed["tasks"] == 2 and removed["notifications"] == 1
    left = {r["id"] for r in await db.fetch_all("SELECT id FROM tasks")}
    assert left == {"t-running-60", "t-completed-2"}
    assert await db.fetch_value("SELECT COUNT(*) FROM task_logs") == 0          # its log went with it
    assert await db.fetch_value("SELECT COUNT(*) FROM notifications WHERE read = 0") == 1


async def test_the_audit_log_keeps_ninety_days_at_least(keep):
    with pytest.raises(ValueError, match="at least 3 months"):
        await keep.set_limit("audit", 30)
    with pytest.raises(ValueError, match="at least"):
        await keep.set_limit("guardian", 7)
    changed = await keep.set_limit("audit", 90)
    assert changed["days"] == 90
    assert (await keep.limits())["audit"] == 90
    # a stored value below the floor (hand-edited settings) is raised to it
    stored = await keep._stored()
    stored["days"] = {"audit": 3}
    await keep._save(stored)
    assert (await keep.limits())["audit"] == 90


async def test_chats_are_kept_for_ever_unless_a_limit_is_set(keep, db):
    for cid, days in (("c-old", 400), ("c-new", 3)):
        await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                         (cid, "t", ago(days), ago(days)))
        await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                         (f"m-{cid}", cid, "user", "hi", "[]", ago(days)))
    await keep.switch(True)
    assert "chats" not in await keep.run()
    assert (await keep.preview({"chats": 365})) == {"chats": 1}
    await keep.set_limit("chats", 365)
    assert (await keep.run(only="chats")) == {"chats": 1}
    assert [r["id"] for r in await db.fetch_all("SELECT id FROM conversations")] == ["c-new"]
    assert await db.fetch_value("SELECT COUNT(*) FROM messages") == 1


async def test_back_to_the_suggested_limit_forgets_the_choice(keep):
    await keep.set_limit("activity", 30)
    assert (await keep._stored())["days"] == {"activity": 30}
    await keep.set_limit("activity", 90)
    assert (await keep._stored())["days"] == {}


def test_words_for_kinds_and_lengths():
    from backend.ai.tools.privacy_tools import days_said

    assert kind_called("my chats").key == "chats"
    assert kind_called("the audit log").key == "audit"
    assert kind_called("the activity log").key == "activity"
    assert kind_called("the lights") is None
    assert describe_days(0) == "for ever" and describe_days(365) == "1 year" and describe_days(180) == "6 months"
    assert describe_days(14) == "2 weeks" and describe_days(30) == "30 days"
    assert days_said("for 30 days") == 30 and days_said("for a year") == 365 and days_said("forever") == 0
    assert days_said("for six months") == 180 and days_said("for 2 weeks") == 14 and days_said("for a while") is None
    assert removal_line({"activity": 3, "tasks": 1}) == "3 × activity log, 1 × finished background tasks"
    assert all(k.floor <= (k.default or k.floor) for k in KINDS)


@pytest.mark.parametrize("said, tool, args", [
    ("run a security check", "security_checkup", {}),
    ("Jarvis, how secure am I?", "security_checkup", {}),
    ("security check-up", "security_checkup", {}),
    ("permission report", "permission_report", {}),
    ("who can do what", "permission_report", {}),
    ("save the permission report", "permission_report", {"save": True}),
    ("what data do you keep", "data_kept", {}),
    ("how long do you keep my data?", "data_kept", {}),
    ("keep the activity log for 30 days", "set_data_limit", {"what": "activity", "days": 30}),
    ("keep my chats for a year", "set_data_limit", {"what": "chats", "days": 365}),
    ("keep my chats forever", "set_data_limit", {"what": "chats", "days": 0}),
    ("turn on tidying", "data_tidying", {"on": True}),
    ("turn tidying off", "data_tidying", {"on": False}),
    ("tidy old records", "data_tidying", {"on": True}),
    ("remove the keys from my chats", "clear_chat_secrets", {}),
    ("seal the keys in .env", "seal_env_secrets", {}),
])
def test_said_plainly(said, tool, args):
    from backend.ai.tools.privacy_tools import privacy_said

    assert privacy_said(said) == (tool, args)


@pytest.mark.parametrize("said", ["keep the lights on for an hour", "security status", "lock down",
                                  "keep going for a while", "what's the weather"])
def test_not_mistaken_for_it(said):
    from backend.ai.tools.privacy_tools import privacy_said

    assert privacy_said(said) is None


async def test_the_plain_chain_routes_them():
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said("run a security check", None) == ("security_checkup", {})
    assert await assist_said("what data do you keep", None) == ("data_kept", {})
    assert await assist_said("permission report", None) == ("permission_report", {})


# ----------------------------------------------------------------------
# tools: asking first when records would go
# ----------------------------------------------------------------------
@pytest.fixture
def tools(registry, keep, db, settings_store, audit):
    from backend.ai.tools import privacy_tools

    registry.context._services.update({"retention": keep, "db": db, "settings_store": settings_store,
                                       "audit": audit})
    privacy_tools.register(registry)
    return registry


class Asker:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


async def test_a_shorter_limit_asks_only_when_it_removes_something(tools, keep, db, everything_granted):
    asker = Asker(True)
    tools.context._services["confirmations"] = asker
    result = await tools.dispatch("set_data_limit", {"what": "activity", "days": 30})
    assert result.ok and not asker.asked                  # tidying is off: nothing goes, nothing asked
    await keep.switch(True)
    await _activity(db, 45, 2)
    result = await tools.dispatch("set_data_limit", {"what": "activity", "days": 14})
    assert result.ok and len(asker.asked) == 1
    assert "removes 2 older ones" in asker.asked[0]["summary"]
    assert await db.fetch_value("SELECT COUNT(*) FROM activity_log WHERE source = 'test'") == 0


async def test_a_no_keeps_everything(tools, keep, db, everything_granted):
    tools.context._services["confirmations"] = Asker(False)
    await _activity(db, 200, 4)
    result = await tools.dispatch("data_tidying", {"on": True})
    assert not result.ok
    assert await keep.is_on() is False
    assert await db.fetch_value("SELECT COUNT(*) FROM activity_log WHERE source = 'test'") == 4


async def test_a_yes_turns_it_on_and_tidies(tools, keep, db, everything_granted):
    asker = Asker(True)
    tools.context._services["confirmations"] = asker
    await _activity(db, 200, 4)
    result = await tools.dispatch("data_tidying", {"on": True})
    assert result.ok and await keep.is_on()
    assert "4 × activity log" in asker.asked[0]["summary"]
    assert "Removed now" in result.message


async def test_the_audit_floor_is_explained(tools, everything_granted):
    result = await tools.dispatch("set_data_limit", {"what": "audit log", "days": 7})
    assert not result.ok and "at least 3 months" in result.message


async def test_from_a_phone_without_delete_it_is_refused(tools, keep, db, everything_granted, monkeypatch):
    from backend.security import context as security_context

    await keep.switch(True)
    await _activity(db, 200, 2)
    tools.context._services["confirmations"] = Asker(True)
    monkeypatch.setattr(security_context, "device_key", lambda: "phone-1")
    monkeypatch.setattr(security_context, "origin", lambda: {"authorized": {"id": "phone-1", "name": "Phone"}})
    result = await tools.dispatch("set_data_limit", {"what": "activity", "days": 30})
    assert not result.ok and "delete files" in result.message
    assert await db.fetch_value("SELECT COUNT(*) FROM activity_log WHERE source = 'test'") == 2
    # making a limit longer removes nothing, so a phone may
    result = await tools.dispatch("set_data_limit", {"what": "activity", "days": 365})
    assert result.ok


# ----------------------------------------------------------------------
# keys in .env
# ----------------------------------------------------------------------
def test_plain_secrets_in_env_are_found_by_name(tmp_path):
    from backend.security.sealed_env import plain_secrets

    env = tmp_path / ".env"
    env.write_text("JARVIS_MAX_TOKENS=4096\nPICOVOICE_ACCESS_KEY=abc123xyz\nGITHUB_TOKEN=\n"
                   "OPENAI_API_KEY=${MY_KEY}\n# OLD_TOKEN=commented\nJARVIS_PASSWORD=\"hunter22\"\n"
                   "JARVIS_HOST=0.0.0.0\n", encoding="utf-8")
    assert plain_secrets(env) == ["PICOVOICE_ACCESS_KEY", "JARVIS_PASSWORD"]


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_sealing_moves_the_value_and_start_up_reads_it_back(tmp_path, monkeypatch):
    from backend.security import sealed_env

    env = tmp_path / ".env"
    env.write_text("A=1\nPICOVOICE_ACCESS_KEY=abc123xyz\nB=2\n", encoding="utf-8")
    assert sealed_env.seal(env, ["PICOVOICE_ACCESS_KEY", "A"]) == ["PICOVOICE_ACCESS_KEY"]
    after = env.read_text(encoding="utf-8")
    assert "abc123xyz" not in after and "PICOVOICE_ACCESS_KEY=\n" in after and after.startswith("A=1\n")
    assert "is sealed in .env.sealed" in after
    sealed = json.loads((tmp_path / ".env.sealed").read_text(encoding="utf-8"))
    assert sealed["PICOVOICE_ACCESS_KEY"].startswith("dpapi:") and "abc123xyz" not in sealed["PICOVOICE_ACCESS_KEY"]
    assert sealed_env.plain_secrets(env) == []
    monkeypatch.setenv("PICOVOICE_ACCESS_KEY", "")
    assert sealed_env.load(env) == ["PICOVOICE_ACCESS_KEY"]
    assert os.environ["PICOVOICE_ACCESS_KEY"] == "abc123xyz"
    monkeypatch.setenv("PICOVOICE_ACCESS_KEY", "typed-again")      # a value typed into .env wins
    assert sealed_env.load(env) == [] and os.environ["PICOVOICE_ACCESS_KEY"] == "typed-again"


def test_sealing_without_dpapi_moves_nothing(tmp_path, monkeypatch):
    from backend.core import secrets
    from backend.security import sealed_env

    env = tmp_path / ".env"
    env.write_text("SOME_API_KEY=abc123xyz\n", encoding="utf-8")
    monkeypatch.setattr(secrets, "_dpapi", lambda data, protect: None)
    with pytest.raises(RuntimeError, match="can't seal"):
        sealed_env.seal(env, ["SOME_API_KEY"])
    assert env.read_text(encoding="utf-8") == "SOME_API_KEY=abc123xyz\n"
    assert not (tmp_path / ".env.sealed").exists()


def test_old_copies_of_env_are_found(tmp_path):
    from backend.security.sealed_env import env_copies

    (tmp_path / ".env").write_text("PICOVOICE_ACCESS_KEY=abc123xyz\n", encoding="utf-8")
    (tmp_path / ".env.backup").write_text("ANTHROPIC_API_KEY=old-one-456\nJARVIS_PORT=8000\n", encoding="utf-8")
    (tmp_path / "backup.env").write_text("GITHUB_TOKEN=tok-789\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("ANTHROPIC_API_KEY=your-key-here\n", encoding="utf-8")
    (tmp_path / ".env.old").write_text("JARVIS_PORT=8000\n", encoding="utf-8")       # nothing secret
    (tmp_path / ".env.sealed").write_text("{}", encoding="utf-8")
    assert env_copies(tmp_path) == {".env.backup": ["ANTHROPIC_API_KEY"], "backup.env": ["GITHUB_TOKEN"]}


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_cleaning_an_old_copy_loses_nothing(tmp_path):
    from backend.core import secrets
    from backend.security import sealed_env

    same, older = "sk-" + "same-" + "1234567890", "sk-" + "older-" + "0987654321"
    env = tmp_path / ".env"
    env.write_text(f"ANTHROPIC_API_KEY={same}\n", encoding="utf-8")
    copy = tmp_path / ".env.backup"
    copy.write_text(f"ANTHROPIC_API_KEY={same}\nJARVIS_PORT=8000\nPICOVOICE_ACCESS_KEY={older}\n", encoding="utf-8")
    done = sealed_env.seal_copy(copy, env)
    assert done == {"removed": ["ANTHROPIC_API_KEY"], "sealed": ["PICOVOICE_ACCESS_KEY"]}
    after = copy.read_text(encoding="utf-8")
    assert same not in after and older not in after and "JARVIS_PORT=8000" in after
    assert "the same as the one JARVIS uses" in after and "sealed in .env.backup.sealed" in after
    kept = json.loads((tmp_path / ".env.backup.sealed").read_text(encoding="utf-8"))
    assert secrets.unseal(kept["PICOVOICE_ACCESS_KEY"]) == older and "ANTHROPIC_API_KEY" not in kept
    assert sealed_env.env_copies(tmp_path) == {}
    assert env.read_text(encoding="utf-8") == f"ANTHROPIC_API_KEY={same}\n"          # .env untouched
    said = sealed_env.copies_said({".env.backup": done})
    assert "took out ANTHROPIC_API_KEY" in said and "sealed PICOVOICE_ACCESS_KEY in .env.backup.sealed" in said


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_a_key_already_sealed_counts_as_in_use(tmp_path):
    from backend.security import sealed_env

    key = "pv-" + "abcdef" + "123456"
    env = tmp_path / ".env"
    env.write_text(f"PICOVOICE_ACCESS_KEY={key}\n", encoding="utf-8")
    sealed_env.seal(env, ["PICOVOICE_ACCESS_KEY"])
    copy = tmp_path / ".env.bak"
    copy.write_text(f"PICOVOICE_ACCESS_KEY={key}\n", encoding="utf-8")
    assert sealed_env.seal_copy(copy, env) == {"removed": ["PICOVOICE_ACCESS_KEY"], "sealed": []}
    assert not (tmp_path / ".env.bak.sealed").exists()


def test_cleaning_a_copy_without_dpapi_changes_nothing(tmp_path, monkeypatch):
    from backend.core import secrets
    from backend.security import sealed_env

    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    copy = tmp_path / ".env.backup"
    copy.write_text("SOME_API_KEY=abc123xyz\n", encoding="utf-8")
    monkeypatch.setattr(secrets, "_dpapi", lambda data, protect: None)
    with pytest.raises(RuntimeError, match="can't seal"):
        sealed_env.seal_copy(copy, env)
    assert copy.read_text(encoding="utf-8") == "SOME_API_KEY=abc123xyz\n"
    assert not (tmp_path / ".env.backup.sealed").exists()


async def test_the_checkup_names_old_copies(checkup):
    (checkup.root / ".env.backup").write_text("ANTHROPIC_API_KEY=old-one-456\n", encoding="utf-8")
    result = await checkup.run()
    found = by_id(result)["secrets_on_disk"]
    assert found["status"] == "warn" and ".env.backup (ANTHROPIC_API_KEY)" in found["detail"]
    assert "old-one-456" not in json.dumps(result)
    assert found["action"] == {"kind": "seal_env", "label": "Seal them", "names": [], "copies": [".env.backup"]}


def test_a_file_of_keys_by_name(tmp_path):
    from backend.security.checkup import _plain_in_files

    (tmp_path / "provider_keys.json").write_text(json.dumps({"openai": "dpapi:AAAA", "groq": "plain-key-value"}),
                                                 encoding="utf-8")
    (tmp_path / "settings.json").write_text(json.dumps({"theme": "dark-and-long"}), encoding="utf-8")
    assert _plain_in_files(tmp_path) == {"provider_keys.json": ["groq"]}


def test_plain_fields_in_files():
    data = {"password": "dpapi:AAAA", "token_sha256": "ab" * 32, "pairings": [{"token": "plain-token-value"}],
            "api_key": "", "name": "x", "refresh_token": "${REF}", "client_secret": "s3cr3t-value"}
    assert sorted(_plain_fields(data)) == ["client_secret", "token"]


# ----------------------------------------------------------------------
# keys in chats
# ----------------------------------------------------------------------
async def test_keys_in_chats_are_found_and_removed(db, audit):
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES ('c1','t',?,?)",
                     (ago(1), ago(1)))
    blocks = json.dumps([{"type": "text", "text": f"my token is {FAKE_GITHUB}"}])
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     ("m1", "c1", "user", f"my token is {FAKE_GITHUB}", blocks, ago(1)))
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     ("m2", "c1", "assistant", "nothing secret here", "[]", ago(1)))
    found = await find_secrets_in_chats(db)
    assert found["messages"] == 1 and found["ids"] == ["m1"] and found["kinds"] == {"github_token": 1}
    assert await clear_secrets_in_chats(db, audit) == 1
    row = await db.fetch_one("SELECT text, blocks FROM messages WHERE id = 'm1'")
    assert FAKE_GITHUB not in row["text"] and FAKE_GITHUB not in row["blocks"]
    assert "[a key was removed here]" in row["text"]
    assert json.loads(row["blocks"])[0]["text"] == "my token is [a key was removed here]"
    assert (await find_secrets_in_chats(db))["messages"] == 0


# ----------------------------------------------------------------------
# the check-up
# ----------------------------------------------------------------------
class FakeGuardian:
    def __init__(self, ai=True, locked=False):
        self.ai, self.locked = ai, locked

    async def status(self):
        return {"locked": self.locked, "ai": self.ai, "week": {"blocked": 1}, "since": "", "reason": ""}


class FakeDevices:
    def __init__(self, devices):
        self.devices = devices

    async def list(self):
        return self.devices


class FakeReliability:
    def __init__(self, last):
        self._last = last

    async def last_backup(self):
        return self._last


@pytest.fixture
def checkup_services(db, settings_store, audit, keep, notifications):
    return {"db": db, "settings_store": settings_store, "audit": audit, "retention": keep,
            "notifications": notifications, "guardian": FakeGuardian(),
            "devices": FakeDevices([]), "reliability": FakeReliability({"ts": ago(0.2)})}


@pytest.fixture
def checkup(checkup_services, settings, tmp_path, monkeypatch):
    from backend.security import checkup as checkup_module

    monkeypatch.setattr(checkup_module, "_defender", lambda: {"RealTimeProtectionEnabled": True,
                                                              "AntivirusSignatureAge": 0})
    root = tmp_path / "root"
    root.mkdir()
    (root / ".env").write_text("JARVIS_HOST=127.0.0.1\n", encoding="utf-8")
    settings.HOST, settings.AUTH_MODE, settings.TRUST_TAILNET = "127.0.0.1", "local", True
    return CheckUp(checkup_services, settings, root)


def by_id(result):
    return {c["id"]: c for c in result["checks"]}


@pytest.mark.windows                    # reads Windows' encryption and its antivirus
async def test_the_check_up_reads_what_is_really_there(checkup, monkeypatch):
    from backend.security import vault

    monkeypatch.setattr(vault, "active", lambda: True)
    result = await checkup.run()
    checks = by_id(result)
    assert set(checks) == {"encryption", "secrets_on_disk", "secrets_in_chats", "sign_in", "devices",
                           "remote_control", "browser_extension", "discord", "guardian", "permissions",
                           "web_filter", "backups", "audit_log", "tidying", "antivirus"}
    assert checks["encryption"]["status"] == "ok"
    assert checks["secrets_on_disk"]["status"] == "ok"
    assert checks["sign_in"]["status"] == "ok" and "Tailscale" in checks["sign_in"]["detail"]
    assert checks["guardian"]["status"] == "ok"
    assert checks["backups"]["status"] == "ok"
    assert checks["antivirus"]["status"] == "ok"
    assert checks["tidying"]["status"] == "info" and checks["tidying"]["action"]["section"] == "retention"
    assert result["summary"] in ("All clear",) or result["summary"].startswith("Nothing urgent")
    assert (await checkup.last())["ran_at"] == result["ran_at"]


async def test_problems_are_named_with_their_fix(checkup, checkup_services, db, monkeypatch):
    from backend.security import vault

    monkeypatch.setattr(vault, "active", lambda: True)
    (checkup.root / ".env").write_text("PICOVOICE_ACCESS_KEY=abc123xyz\n", encoding="utf-8")
    await db.execute("INSERT INTO notes (id, title, body, created_at, updated_at) VALUES ('n1','t','plain body',?,?)",
                     (ago(1), ago(1)))
    checkup_services["guardian"] = FakeGuardian(ai=False)
    checkup_services["reliability"] = FakeReliability({"ts": ago(5)})
    checkup_services["devices"] = FakeDevices([{"id": "d1", "name": "Old phone", "last_seen": ago(60),
                                                "created_at": ago(90), "can_control": False}])
    result = await checkup.run()
    checks = by_id(result)
    assert checks["secrets_on_disk"]["status"] == "warn"
    assert "PICOVOICE_ACCESS_KEY" in checks["secrets_on_disk"]["detail"]
    assert "abc123xyz" not in json.dumps(result)                       # never a value
    assert checks["secrets_on_disk"]["action"] == {"kind": "seal_env", "label": "Seal them",
                                                   "names": ["PICOVOICE_ACCESS_KEY"]}
    assert checks["encryption"]["status"] == "warn" and "notes" in checks["encryption"]["detail"]
    assert checks["guardian"]["status"] == "warn"
    assert checks["backups"]["status"] == "warn"
    assert checks["devices"]["status"] == "warn" and "Old phone" in checks["devices"]["detail"]


async def test_a_vault_that_isnt_open_is_bad(checkup, monkeypatch):
    from backend.security import vault

    monkeypatch.setattr(vault, "active", lambda: False)
    assert by_id(await checkup.run())["encryption"]["status"] == "bad"


async def test_a_check_that_breaks_says_so(checkup, checkup_services, monkeypatch):
    from backend.security import vault

    monkeypatch.setattr(vault, "active", lambda: True)

    class Broken:
        async def status(self):
            raise RuntimeError("no answer")

    checkup_services["guardian"] = Broken()
    check = by_id(await checkup.run())["guardian"]
    assert check["status"] == "unknown" and "Couldn't check" in check["detail"]


async def test_sign_in_on_the_home_network(checkup, settings, monkeypatch):
    from backend.security import checkup as checkup_module

    monkeypatch.setattr(checkup_module, "_lan_addresses", lambda: ["192.168.1.20"])
    settings.HOST = "0.0.0.0"
    check = await checkup.sign_in()
    assert check["status"] == "info" and "turned away" in check["detail"]
    settings.AUTH_MODE = "password"
    check = await checkup.sign_in()
    assert check["status"] == "bad"                                # password mode with no password set


async def test_the_weekly_run_notifies_a_new_problem_once(checkup, checkup_services, notifications, monkeypatch):
    from backend.security import vault

    monkeypatch.setattr(vault, "active", lambda: False)
    assert await checkup.run_if_due() != "not due"
    titles = [n["title"] for n in await notifications.list()]
    assert any("Security check-up" in t for t in titles)
    assert await checkup.run_if_due() == "not due"


def test_summary_lines():
    assert summary_line({"ok": 10}) == "All clear"
    assert summary_line({"ok": 8, "warn": 2}) == "Nothing urgent; 2 things are worth a look"
    assert summary_line({"bad": 1, "warn": 1}) == "1 thing needs fixing, 1 worth a look"


# ----------------------------------------------------------------------
# the permission report
# ----------------------------------------------------------------------
async def test_the_permission_report(db, settings_store, audit, permissions, tmp_path):
    await audit.record("tool.sensitive", subject="run_command", detail={"risk": "high"}, result="ok")
    await audit.record("permission.changed", subject="email.send", detail={"enabled": True})
    await audit.record("device.switches_changed", subject="d1", detail={"delete": True})
    await db.execute("INSERT INTO confirmations (id, ts, tool, summary, detail, risk, status) VALUES "
                     "('k1', ?, 'send_email', 's', '{}', 'high', 'approved')", (ago(1),))
    services = {"db": db, "settings_store": settings_store, "audit": audit, "permissions": permissions,
                "devices": FakeDevices([{"id": "d1", "name": "Phone", "kind": "phone", "last_seen": ago(1),
                                         "can_view": True, "can_control": False, "can_approve": True}])}
    report = await PermissionReport(services).build()
    assert report["used"]["sensitive"] == [{"tool": "run_command", "times": 1, "worked": 1}]
    assert report["used"]["approved"] == 1
    phone = next(d for d in report["devices"] if d["name"] == "Phone")
    assert phone["remote"] == ["see the screen", "answer approvals"]
    assert any("Shut down" in m or "shut down" in m.lower() for m in phone["may_not"])
    said = [c["said"] for c in report["changes"]]
    assert "email.send switched on" in said and "device switches changed (delete on)" in said
    body = text(report)
    assert "## Devices" in body and "**Phone**" in body and "run_command ×1" in body
    path = save(report, tmp_path)
    assert path.read_text(encoding="utf-8") == body and path.name.startswith("Permission report ")


def test_changes_read_plainly():
    assert describe_change("agents.permission", "research", {"permission": "web.fetch", "allowed": False}) == \
        "the research agent may no longer use web.fetch"
    assert describe_change("permission.revoke_all", "*", {}) == "every capability switched off"


# ----------------------------------------------------------------------
# the routes
# ----------------------------------------------------------------------
def test_the_routes(monkeypatch, keep, checkup, checkup_services, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import security_routes
    from backend.api.deps import current_user
    from backend.security import vault

    monkeypatch.setattr(vault, "active", lambda: True)
    services = dict(checkup_services, checkup=checkup, retention=keep,
                    permission_report=PermissionReport(checkup_services))
    monkeypatch.setattr(security_routes.container, "get", lambda name, default=None: services.get(name, default))
    monkeypatch.setattr(security_routes.container, "settings", SimpleNamespace(ROOT=checkup.root), raising=False)
    app = FastAPI()
    app.include_router(security_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)

    assert client.get("/api/security/checkup").json() == {"last": None}
    ran = client.post("/api/security/checkup").json()
    assert ran["summary"] and len(ran["checks"]) == 15
    assert client.get("/api/security/checkup").json()["last"]["ran_at"] == ran["ran_at"]

    view = client.get("/api/privacy/retention").json()
    assert view["on"] is False and {k["key"] for k in view["kinds"]} == set(BY_KEY)
    assert client.put("/api/privacy/retention", json={"key": "audit", "days": 10}).status_code == 400
    assert client.put("/api/privacy/retention", json={"key": "activity", "days": 30}).json()["changed"]["days"] == 30
    assert client.get("/api/privacy/retention/preview?key=activity&days=7").json() == {"would_remove": 0, "kinds": {}}

    report = client.get("/api/security/permission-report").json()
    assert report["text"].startswith("# Permission report")
    # sealing changes a file on the PC: refused unless the request is at the PC (TestClient is)
    refused = client.post("/api/security/checkup/seal-env", json={"names": ["X_API_KEY"]})
    assert refused.status_code in (400, 403)
