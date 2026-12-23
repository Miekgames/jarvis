"""Permissions for a while (2.0 security: temporary permissions, permission expiration)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.core import permissions as perms
from backend.remote.devices import Devices
from backend.security import context as sc
from backend.security import device_permissions as dp
from backend.security.expiry import PermissionExpiry

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


# ----------------------------------------------------------------------
# device switches
# ----------------------------------------------------------------------
def test_a_device_switch_for_an_hour():
    stored = dp.change({}, "phone", {"delete": True}, at_pc=True, minutes=60, now=NOW)
    assert dp.allowed_for(stored, "phone", NOW)["delete"] is True
    assert dp.allowed_for(stored, "phone", NOW + timedelta(minutes=59))["delete"] is True
    # the moment it runs out it reads as the default again, before anything tidies it
    assert dp.allowed_for(stored, "phone", NOW + timedelta(minutes=60))["delete"] is False
    assert dp.until_for(stored, "phone", NOW) == {"delete": (NOW + timedelta(hours=1)).isoformat()}
    assert dp.until_for(stored, "phone", NOW + timedelta(hours=2)) == {}
    # other devices and other switches are untouched
    assert dp.allowed_for(stored, "tablet", NOW)["delete"] is False
    assert dp.allowed_for(stored, "phone", NOW)["apps"] is True


def test_check_enforces_the_time():
    real_now = datetime.now(timezone.utc)
    running = dp.change({}, "phone", {"power": True}, at_pc=True, minutes=30, now=real_now)
    assert dp.check(running, "phone", "power_control", "system.power", {"action": "shutdown"}) is None
    ran_out = dp.change({}, "phone", {"power": True}, at_pc=True, minutes=30, now=real_now - timedelta(hours=2))
    assert dp.check(ran_out, "phone", "power_control", "system.power", {"action": "shutdown"}).key == "power"


def test_making_it_lasting_or_default_drops_the_time():
    timed = dp.change({}, "phone", {"delete": True}, at_pc=True, minutes=60, now=NOW)
    lasting = dp.change(timed, "phone", {"delete": True}, at_pc=True, now=NOW)
    assert lasting == {"phone": {"delete": True}}
    assert dp.allowed_for(lasting, "phone", NOW + timedelta(days=30))["delete"] is True
    back = dp.change(timed, "phone", {"delete": False}, at_pc=False, now=NOW)
    assert back == {}


def test_taking_away_for_a_while():
    stored = dp.change({}, "phone", {"apps": False}, at_pc=False, minutes=120, now=NOW)
    assert dp.allowed_for(stored, "phone", NOW)["apps"] is False
    assert dp.allowed_for(stored, "phone", NOW + timedelta(hours=2))["apps"] is True
    kept, gone = dp.sweep(stored, NOW + timedelta(hours=3))
    assert kept == {} and gone == [("phone", "apps", True)]


def test_giving_more_for_a_while_is_still_only_at_the_pc():
    with pytest.raises(PermissionError):
        dp.change({}, "phone", {"delete": True}, at_pc=False, minutes=5, now=NOW)


@pytest.mark.parametrize("minutes", [0, -5, dp.LONGEST_MINUTES + 1])
def test_times_out_of_range(minutes):
    with pytest.raises(ValueError):
        dp.change({}, "phone", {"delete": True}, at_pc=True, minutes=minutes, now=NOW)


def test_sweep_takes_back_only_what_ran_out():
    stored = dp.change({}, "phone", {"delete": True}, at_pc=True, minutes=10, now=NOW)
    stored = dp.change(stored, "phone", {"terminal": True}, at_pc=True, minutes=120, now=NOW)
    stored = dp.change(stored, "tablet", {"power": True}, at_pc=True, now=NOW)
    kept, gone = dp.sweep(stored, NOW + timedelta(minutes=30))
    assert gone == [("phone", "delete", False)]
    assert dp.allowed_for(kept, "phone", NOW + timedelta(minutes=30)) == {
        **dp.defaults(), "terminal": True}
    assert kept["tablet"] == {"power": True}
    assert dp.sweep(stored, NOW) == (stored, [])


def test_an_unreadable_time_counts_as_run_out():
    stored = {"phone": {"delete": True, dp.UNTIL: {"delete": "not a time"}}}
    assert dp.allowed_for(stored, "phone", NOW)["delete"] is False


def test_describe_shows_until():
    stored = dp.change({}, "phone", {"delete": True}, at_pc=True, minutes=60, now=datetime.now(timezone.utc))
    rows = {r["key"]: r for r in dp.describe(stored, "phone")}
    assert rows["delete"]["allowed"] is True and rows["delete"]["until"]
    assert rows["apps"]["until"] == ""


@pytest.mark.parametrize("minutes, said", [(1, "for a minute"), (30, "for 30 minutes"), (60, "for an hour"),
                                           (120, "for 2 hours"), (1440, "for a day"), (2880, "for 2 days")])
def test_for_a_while_words(minutes, said):
    assert dp.for_a_while(minutes) == said


# ----------------------------------------------------------------------
# capability switches
# ----------------------------------------------------------------------
@pytest.fixture
def gated(monkeypatch):
    monkeypatch.setattr(perms, "ALL_GRANTED", False)


async def test_a_capability_for_a_while(permissions, gated, audit, db, monkeypatch):
    key = "shell.execute"
    await permissions.set(key, False)
    item = await permissions.set(key, True, minutes=60)
    assert permissions.allowed(key) and item["enabled"] is True and item["expires_at"]
    listed = {p["key"]: p for p in await permissions.list()}
    assert listed[key]["expires_at"] and listed[key]["enabled"] is True

    later = datetime.now(timezone.utc) + timedelta(minutes=61)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return later

    monkeypatch.setattr(perms, "datetime", Later)
    assert permissions.allowed(key) is False                       # straight away, before the watch runs
    gone = await permissions.expire_due(later)
    assert [g["key"] for g in gone] == [key] and gone[0]["enabled"] is False
    row = await db.fetch_one("SELECT enabled, expires_at FROM permissions WHERE key = ?", (key,))
    assert row["enabled"] == 0 and row["expires_at"] == ""
    events = [r["event"] for r in await db.fetch_all("SELECT event FROM audit_log WHERE subject = ?", (key,))]
    assert "permission.expired" in events
    assert await permissions.expire_due(later) == []


async def test_a_lasting_change_drops_the_time(permissions, gated):
    key = "shell.execute"
    await permissions.set(key, False)
    await permissions.set(key, True, minutes=60)
    await permissions.set(key, True)
    assert (await permissions.get(key))["expires_at"] == ""


async def test_no_time_when_nothing_changes(permissions, gated):
    key = "web.search"
    await permissions.set(key, True)
    item = await permissions.set(key, True, minutes=60)              # already on: nothing to time
    assert item["expires_at"] == ""


async def test_the_time_survives_a_restart(permissions, gated, db, audit):
    key = "shell.execute"
    await permissions.set(key, False)
    await permissions.set(key, True, minutes=60)
    again = perms.PermissionService(db, audit)
    await again.refresh()
    assert again.allowed(key) and again.until(key)


async def test_revoke_all_ends_every_time(permissions, gated, db):
    key = "shell.execute"
    await permissions.set(key, False)
    await permissions.set(key, True, minutes=60)
    await permissions.revoke_all()
    assert not permissions.allowed(key) and permissions.until(key) == ""
    assert await permissions.expire_due(datetime.now(timezone.utc) + timedelta(days=1)) == []


async def test_capability_times_out_of_range(permissions, gated):
    with pytest.raises(ValueError):
        await permissions.set("shell.execute", True, minutes=0)


# ----------------------------------------------------------------------
# the expiry watch
# ----------------------------------------------------------------------
class _Store:
    def __init__(self, value=None):
        self.value = {dp.SETTING: value or {}}

    def get_cached(self, key, default=None):
        return self.value.get(key, default)

    async def get(self, key, default=None):
        return self.value.get(key, default)

    async def set(self, key, value, actor="user"):
        self.value[key] = value
        return value


class Notes:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        self.made.append({"title": title, "body": body, "source": source})
        return {}


async def test_the_watch_takes_back_and_tells(db, audit, permissions, gated):
    devices = Devices(db)
    phone, _ = await devices.pair(devices.start_pairing()["code"], "Pixel")
    store = _Store(dp.change({}, phone["id"], {"delete": True}, at_pc=True, minutes=5, now=NOW))
    notes = Notes()
    watch = PermissionExpiry({"settings_store": store, "devices": devices, "audit": audit,
                              "notifications": notes, "permissions": permissions})
    assert await watch.run(NOW) == [] and notes.made == []
    said = await watch.run(NOW + timedelta(minutes=6))
    assert said == ["Pixel may no longer delete files: the time you gave it is up."]
    assert store.value[dp.SETTING] == {}
    assert notes.made[0]["title"] == "Permission time is up" and notes.made[0]["source"] == "security"
    rows = await db.fetch_all("SELECT event, subject FROM audit_log WHERE event = 'device.switch_expired'")
    assert [(r["event"], r["subject"]) for r in rows] == [("device.switch_expired", phone["id"])]
    assert await watch.run(NOW + timedelta(minutes=7)) == []


# ----------------------------------------------------------------------
# saying it
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said, args", [
    ("let my phone delete files for an hour", {"device": "my phone", "switch": "delete", "allowed": True, "minutes": 60}),
    ("allow my iPhone to use the terminal for 30 minutes",
     {"device": "my iPhone", "switch": "terminal", "allowed": True, "minutes": 30}),
    ("stop my phone using apps for 2 hours", {"device": "my phone", "switch": "apps", "allowed": False, "minutes": 120}),
    ("stop my phone from deleting files", {"device": "my phone", "switch": "delete", "allowed": False}),
    ("let my work phone delete files for 15 mins",
     {"device": "my work phone", "switch": "delete", "allowed": True, "minutes": 15}),
    ("let discord send emails", {"device": "discord", "switch": "email", "allowed": True}),
    ("allow my phone to shut down the pc for half an hour",
     {"device": "my phone", "switch": "power", "allowed": True, "minutes": 30}),
])
def test_said_plainly(said, args):
    from backend.ai.tools.device_tools import device_said

    assert device_said(said) == ("device_permission", args)


@pytest.mark.parametrize("said", ["let my phone ring", "let my phone delete files for a while",
                                  "let me know when it's done", "stop the music", "allow pop-ups"])
def test_not_mistaken_for_it(said):
    from backend.ai.tools.device_tools import device_said

    assert device_said(said) is None


@pytest.mark.parametrize("text, minutes", [("for an hour", 60), ("for half an hour", 30), ("for 45 minutes", 45),
                                           ("for 3 hours", 180), ("for a day", 1440), ("for the next 2 hours", 120),
                                           ("for a bit", None)])
def test_minutes_said(text, minutes):
    from backend.ai.tools.device_tools import minutes_said

    assert minutes_said(text) == minutes


async def test_the_plain_chain_routes_it():
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said("let my phone delete files for an hour", None) == (
        "device_permission", {"device": "my phone", "switch": "delete", "allowed": True, "minutes": 60})


async def test_the_tool_for_a_while(db, audit):
    from backend.ai.tools import device_tools

    devices = Devices(db)
    phone, _ = await devices.pair(devices.start_pairing()["code"], "Pixel")
    store = _Store()
    registry = ToolRegistry(ToolContext(settings_store=store, devices=devices, audit=audit))
    device_tools.register(registry)

    async def said(origin, args):
        sc.set_origin(**origin)
        return await registry.dispatch("device_permission", args, skip_confirmation=True)

    phone_origin = {"local": False, "device": phone["id"], "authorized": {**phone}}
    refused = await asyncio.create_task(said(phone_origin, {"device": "my phone", "switch": "delete",
                                                            "allowed": True, "minutes": 60}))
    assert not refused.ok and "only be done at the PC" in refused.message
    done = await asyncio.create_task(said({"local": True}, {"device": "Pixel", "switch": "delete",
                                                            "allowed": True, "minutes": 60}))
    assert done.ok and "for an hour (until" in done.message and "goes back by itself" in done.message
    assert done.data["until"] and dp.allowed_for(store.value[dp.SETTING], phone["id"])["delete"] is True
    remote = await asyncio.create_task(said({"local": True}, {"device": "Pixel", "switch": "control",
                                                              "allowed": True, "minutes": 60}))
    assert not remote.ok and "can't be set for a while" in remote.message
    bad = await asyncio.create_task(said({"local": True}, {"device": "Pixel", "switch": "delete",
                                                           "allowed": True, "minutes": 99999}))
    assert not bad.ok and "a minute to a week" in bad.message
    rows = await db.fetch_all("SELECT detail FROM audit_log WHERE event = 'device.switches_changed'")
    assert any("until" in (r["detail"] or "") for r in rows)


def test_the_report_says_it():
    from backend.security.permission_report import describe_change

    assert describe_change("permission.expired", "shell.execute", {"back_to": False}) == \
        "shell.execute went back off: its time was up"
    assert describe_change("device.switch_expired", "dev_1", {"switch": "delete", "back_to": False}) == \
        "dev_1: delete went back off: its time was up"
    assert "for a while" in describe_change("device.switches_changed", "dev_1",
                                            {"delete": True, "until": {"delete": "2026-12-09T11:00:00"}})
    assert "until 2026-12-09 11:00 UTC" in describe_change("permission.changed", "shell.execute",
                                                           {"enabled": True, "until": "2026-12-09T11:00:00+00:00"})


async def test_the_report_lists_what_is_timed(db, audit):
    from backend.security.permission_report import PermissionReport, text

    devices = Devices(db)
    phone, _ = await devices.pair(devices.start_pairing()["code"], "Pixel")
    store = _Store(dp.change({}, phone["id"], {"delete": True}, at_pc=True, minutes=60,
                             now=datetime.now(timezone.utc)))
    report = await PermissionReport({"settings_store": store, "devices": devices, "audit": audit, "db": db}).build()
    pixel = next(d for d in report["devices"] if d["name"] == "Pixel")
    assert list(pixel["for_a_while"]) == ["Delete files"]
    assert "For a while: delete files, until" in text(report)
