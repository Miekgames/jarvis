"""Closing an app is not a crash (found 2026-12-09).

Every watched app that closed was published as "app.crashed" and counted as a crash, because
the "JARVIS closed it" mark was never set -- so an automation "when Discord crashes, reopen it"
reopened Discord whenever it was closed. Now only Windows' own crash record (Application Error
1000 / hang 1002, close to when it ended) makes it a crash.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

import pytest

from backend.intelligence import watchers
from backend.intelligence.watchers import WatcherService


@pytest.fixture
def service(db, monkeypatch):
    monkeypatch.setattr(watchers, "CRASH_LOG_DELAY_SECONDS", 0)
    made = WatcherService(db, None, None, None)
    return made


def _iso(seconds_ago: float) -> str:
    return datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc).astimezone().isoformat()


async def test_closing_an_app_is_not_a_crash(service, monkeypatch):
    async def log(name):
        return []                                           # Windows logged nothing
    monkeypatch.setattr(service, "_recent_crashes", log)
    assert await service._crash_check("Discord.exe", 10, time.time()) is False


async def test_a_crash_windows_logged_is_one(service, db, monkeypatch):
    await db.execute("INSERT INTO app_stats (app, launches, crashes) VALUES (?,?,?)", ("Discord.exe", 1, 0))

    async def log(name):
        return [{"when": _iso(5), "kind": "crashed", "app": "Discord.exe"}]
    monkeypatch.setattr(service, "_recent_crashes", log)
    assert await service._crash_check("Discord.exe", 10, time.time()) is True
    assert await db.fetch_value("SELECT crashes FROM app_stats WHERE app = ?", ("Discord.exe",)) == 1


async def test_an_old_crash_doesnt_count_for_todays_close(service, monkeypatch):
    async def log(name):
        return [{"when": _iso(3 * 3600), "kind": "crashed", "app": "Discord.exe"}]
    monkeypatch.setattr(service, "_recent_crashes", log)
    assert await service._crash_check("Discord.exe", 10, time.time()) is False


def test_event_log_times_are_read():
    now = time.time()
    iso = datetime.fromtimestamp(now).astimezone().isoformat(timespec="microseconds")
    assert watchers._after(iso[:26] + "1" + iso[26:], now - 1)       # Windows writes 7 digits
    assert watchers._after("2026-12-09T06:27:51.1234567-05:00", 0)
    assert not watchers._after("2020-01-01T00:00:00.0000000-05:00", now - 60)
    assert not watchers._after("", 0) and not watchers._after(None, 0)


async def _no_crashes(name, limit=5):
    return []


async def test_a_close_jarvis_made_is_never_checked(service, monkeypatch):
    checked = []

    async def check(name, pid, ended_at, rows=None):
        checked.append(pid)
    monkeypatch.setattr(service, "_crash_check", check)
    monkeypatch.setattr(service, "_recent_crashes", _no_crashes)
    monkeypatch.setattr(watchers, "_interesting", lambda name: True)
    service._processes = {10: "Discord.exe", 11: "Steam.exe"}
    service.mark_clean_exit(11)
    monkeypatch.setattr(watchers.psutil, "process_iter", lambda attrs: iter([]))
    await service._scan_processes()
    for task in list(service._crash_checks):
        await task
    assert checked == [10]


def _procs(*pairs):
    from types import SimpleNamespace

    return [SimpleNamespace(info={"pid": pid, "name": name}) for pid, name in pairs]


async def test_jarvis_own_helpers_are_never_apps(service, monkeypatch):
    """The crash check's own PowerShell ending set off the next check, nonstop (34 reads in 15 s, live)."""
    checked, published = [], []

    async def check(name, pid, ended_at, rows=None):
        checked.append(pid)
    monkeypatch.setattr(service, "_crash_check", check)
    monkeypatch.setattr(service, "_recent_crashes", _no_crashes)
    monkeypatch.setattr(watchers, "_interesting", lambda name: True)
    monkeypatch.setattr(watchers.bus, "publish", lambda topic, data, source="": published.append((topic, data["pid"])))
    running = _procs((20, "Discord.exe"), (21, "powershell.exe"))
    own = {21}
    monkeypatch.setattr(watchers.psutil, "process_iter", lambda attrs: iter(running))
    monkeypatch.setattr(watchers, "_own_pids", lambda: set(own))
    await service._scan_processes()                              # the first look
    running = _procs((20, "Discord.exe"), (21, "powershell.exe"), (22, "powershell.exe"), (23, "Steam.exe"))
    own = {21, 22}
    await service._scan_processes()
    assert published == [("app.launched", 23)]                   # not JARVIS's own PowerShell
    running, own = [], set()
    await service._scan_processes()                              # everything ends
    for task in list(service._crash_checks):
        await task
    assert sorted(checked) == [20, 23]
    assert sorted(p for t, p in published if t == "app.closed") == [20, 23]


async def test_one_crash_log_read_for_every_app_that_closed(service, monkeypatch):
    checked, reads = [], []

    async def check(name, pid, ended_at, rows=None):
        checked.append(name)

    async def log(name, limit=5):
        reads.append((name, limit))
        return []
    monkeypatch.setattr(service, "_crash_check", check)
    monkeypatch.setattr(service, "_recent_crashes", log)
    monkeypatch.setattr(watchers, "_interesting", lambda name: True)
    monkeypatch.setattr(watchers, "_own_pids", lambda: set())
    service._processes = {30: "chrome.exe", 31: "chrome.exe", 32: "Steam.exe"}
    monkeypatch.setattr(watchers.psutil, "process_iter", lambda attrs: iter([]))
    await service._scan_processes()
    for task in list(service._crash_checks):
        await task
    assert sorted(checked) == ["Steam.exe", "chrome.exe"]       # chrome once, for both windows
    assert reads == [("", 200)]                                  # one read for all of them
    assert service._crash_pending == {}


async def test_a_batched_read_still_finds_the_crash(service, db, monkeypatch):
    await db.execute("INSERT INTO app_stats (app, launches, crashes) VALUES (?,?,?)", ("Discord.exe", 1, 0))

    async def log(name, limit=5):
        return [{"when": _iso(5), "kind": "crashed", "app": "Discord.exe"},
                {"when": _iso(4), "kind": "crashed", "app": "Other.exe"}]
    monkeypatch.setattr(service, "_recent_crashes", log)
    monkeypatch.setattr(watchers, "_interesting", lambda name: True)
    monkeypatch.setattr(watchers, "_own_pids", lambda: set())
    service._processes = {40: "Discord.exe", 41: "Steam.exe"}
    monkeypatch.setattr(watchers.psutil, "process_iter", lambda attrs: iter([]))
    await service._scan_processes()
    for task in list(service._crash_checks):
        await task
    assert await db.fetch_value("SELECT crashes FROM app_stats WHERE app = ?", ("Discord.exe",)) == 1


def test_tools_are_never_apps():
    assert not watchers._interesting("nvidia-smi.exe") and watchers._interesting("Discord.exe")
    import subprocess
    import sys

    helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        assert helper.pid in watchers._own_pids()                 # a real child of this process
    finally:
        helper.kill()
        helper.wait()
