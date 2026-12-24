"""Sleep mode turns the monitor off and wakes at a key press; the PC restarts once a night and
comes back asleep if it was asleep (services/presence.py, services/night_restart.py)."""
from __future__ import annotations

import asyncio
import inspect
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

import pytest

from backend.ai.tools import night_tools
from backend.ai.tools.night_tools import night_said
from backend.core.permissions import Risk
from backend.services import night_restart as nr
from backend.services import presence as presence_module
from backend.services.night_restart import NightRestart, night_of, parse_time, say_time
from backend.services.presence import PresenceService

ROOT = Path(__file__).resolve().parents[1]
MIDNIGHT = datetime(2026, 12, 12, 0, 0)


class Restarts:
    def __init__(self, works: bool = True):
        self.calls: List[tuple] = []
        self.works = works

    def __call__(self, delay: int, note: str) -> Dict[str, Any]:
        self.calls.append((delay, note))
        return {"ok": self.works, "message": "Restarting in 120 seconds." if self.works else "Access is denied."}


class Asleep:
    def __init__(self, sleeping: bool = False):
        self.sleeping = sleeping

    async def is_sleeping(self) -> bool:
        return self.sleeping


class Tasks:
    def __init__(self, running: int = 0):
        self.running = running

    async def stats(self) -> Dict[str, Any]:
        return {"counts": {"running": self.running}}


class Allowed:
    def __init__(self, on: bool = True):
        self.on = on

    def allowed(self, key: str) -> bool:
        return self.on


def night(settings_store, activity=None, audit=None, *, idle: float = 3600, sleeping: bool = False, running: int = 0,
          allowed: bool = True, restart: Restarts = None, booted=None) -> NightRestart:
    return NightRestart(settings_store, activity=activity, audit=audit, permissions=Allowed(allowed),
                        presence=Asleep(sleeping), tasks=Tasks(running), restart=restart or Restarts(),
                        idle=lambda: idle, signs_in=lambda: None, booted=booted)


# -- times -----------------------------------------------------------------------------------
@pytest.mark.parametrize("said, wanted", [
    ("12 am", "00:00"), ("midnight", "00:00"), ("1:30 am", "01:30"), ("1:30 a.m.", "01:30"), ("2am", "02:00"),
    ("3 in the morning", "03:00"), ("11 at night", "23:00"), ("12 at night", "00:00"), ("11 pm", "23:00"),
    ("00:30", "00:30"), ("23:15", "23:15"), ("12", "00:00"), ("1", "01:00"), ("11", "23:00"), ("noon", "12:00"),
    ("12 pm", "12:00"), ("at 4", "04:00"),
])
def test_times_are_read_the_way_a_night_restart_is_said(said, wanted):
    assert parse_time(said) == wanted


@pytest.mark.parametrize("said", ["", "soon", "25:00", "every night"])
def test_what_isnt_a_time_isnt_one(said):
    assert parse_time(said) is None


def test_times_are_said_back_plainly():
    assert [say_time(t) for t in ("00:00", "01:30", "12:00", "23:00")] == ["12 AM", "1:30 AM", "12 PM", "11 PM"]


def test_the_night_a_restart_belongs_to():
    assert night_of("00:00", MIDNIGHT + timedelta(minutes=5)) == MIDNIGHT
    assert night_of("23:30", MIDNIGHT + timedelta(minutes=30)) == datetime(2026, 12, 11, 23, 30)
    assert night_of("00:00", datetime(2026, 12, 11, 19, 0)) == datetime(2026, 12, 11, 0, 0)


# -- the night ---------------------------------------------------------------------------------
async def test_off_unless_turned_on(settings_store):
    restarts = Restarts()
    assert await night(settings_store, restart=restarts).tick(MIDNIGHT) == "off"
    assert restarts.calls == []


async def test_it_restarts_at_the_time_set_with_two_minutes_warning(settings_store, activity, audit, db):
    restarts = Restarts()
    service = night(settings_store, activity, audit, restart=restarts)
    await settings_store.patch(nr.SETTING, {"on": True, "at": "00:00"})
    assert await service.tick(MIDNIGHT - timedelta(minutes=1)) == "too late"     # yesterday's, long gone
    assert await service.tick(MIDNIGHT + timedelta(seconds=20)) == "restarting"
    assert restarts.calls == [(120, nr.NOTE)] and "cancel shutdown" in nr.NOTE
    # Once a night: the next check that night does nothing.
    assert await service.tick(MIDNIGHT + timedelta(minutes=1)) == "done"
    assert len(restarts.calls) == 1
    logged = await db.fetch_all("SELECT event, result FROM audit_log WHERE event = 'night_restart.restart'")
    assert [dict(r) for r in logged] == [{"event": "night_restart.restart", "result": "ok"}]
    assert any("Nightly restart" in e["message"] for e in await activity.recent(limit=10))


async def test_it_waits_while_the_pc_is_in_use_then_goes_once_it_isnt(settings_store):
    restarts = Restarts()
    service = night(settings_store, idle=60, restart=restarts)
    await settings_store.patch(nr.SETTING, {"on": True})
    assert await service.tick(MIDNIGHT + timedelta(minutes=1)) == "waiting"
    assert service.waiting == "the PC is in use" and restarts.calls == []
    assert "Tonight's is waiting: the PC is in use" in await service.describe()
    service.idle = lambda: nr.IDLE_NEEDED + 5
    assert await service.tick(MIDNIGHT + timedelta(minutes=40)) == "restarting"
    assert len(restarts.calls) == 1


async def test_sleep_mode_counts_as_nobody_using_it(settings_store):
    service = night(settings_store, idle=5, sleeping=True)
    await settings_store.patch(nr.SETTING, {"on": True})
    assert await service.tick(MIDNIGHT + timedelta(minutes=1)) == "restarting"


async def test_it_waits_for_a_job_to_finish(settings_store):
    service = night(settings_store, running=2)
    await settings_store.patch(nr.SETTING, {"on": True})
    assert await service.tick(MIDNIGHT + timedelta(minutes=1)) == "waiting"
    assert service.waiting == "JARVIS is in the middle of 2 jobs"


async def test_it_never_restarts_once_the_permission_is_taken_away(settings_store):
    restarts = Restarts()
    service = night(settings_store, allowed=False, restart=restarts)
    await settings_store.patch(nr.SETTING, {"on": True})
    assert await service.tick(MIDNIGHT + timedelta(minutes=1)) == "waiting"
    assert "isn't allowed" in service.waiting and restarts.calls == []


async def test_still_busy_three_hours_later_it_skips_the_night(settings_store, activity):
    restarts = Restarts()
    service = night(settings_store, activity, idle=30, restart=restarts)
    await settings_store.patch(nr.SETTING, {"on": True})
    assert await service.tick(MIDNIGHT + timedelta(minutes=5)) == "waiting"
    assert await service.tick(MIDNIGHT + timedelta(hours=3, minutes=1)) == "too late"
    assert restarts.calls == []
    assert any("Skipped the nightly restart: the PC is in use until 3 AM" in e["message"]
               for e in await activity.recent(limit=10))
    # And the morning after a night JARVIS wasn't running for, it says nothing about it.
    quiet = night(settings_store, activity)
    before = len(await activity.recent(limit=50))
    assert await quiet.tick(datetime(2026, 12, 13, 9, 0)) == "too late"
    assert len(await activity.recent(limit=50)) == before


async def test_turning_it_on_during_the_night_doesnt_restart_a_minute_later(settings_store):
    restarts = Restarts()
    service = night(settings_store, restart=restarts)
    await service.change(on=True, at="12 am")
    # Set at 7 pm for midnight: tonight's counts.
    assert (await service.settings())["at"] == "00:00"
    later = datetime.now().replace(second=0, microsecond=0)
    due = night_of("00:00", later)
    assert (await settings_store.get(nr.STATE, {}))["last"] == due.date().isoformat()
    assert await service.tick(later) == "done" and restarts.calls == []


async def test_a_bad_time_is_refused(settings_store):
    with pytest.raises(ValueError, match="isn't a time"):
        await night(settings_store).change(on=True, at="whenever")


async def test_a_failed_restart_is_said_not_hidden(settings_store, activity):
    service = night(settings_store, activity, restart=Restarts(works=False))
    await settings_store.patch(nr.SETTING, {"on": True})
    assert await service.tick(MIDNIGHT + timedelta(minutes=1)) == "failed"
    assert any("didn't happen: Access is denied" in e["message"] for e in await activity.recent(limit=10))


async def test_back_after_the_restart_is_logged_only_when_windows_really_restarted(settings_store, activity):
    went = datetime.now() - timedelta(minutes=6)
    await settings_store.set(nr.STATE, {"last": "x", "restarted_at": went.isoformat(timespec="seconds")})
    cancelled = night(settings_store, activity, booted=lambda: went - timedelta(days=1))
    assert await cancelled.came_back() is False
    service = night(settings_store, activity, booted=lambda: went + timedelta(minutes=3))
    assert await service.came_back() is True
    assert any("Back after the nightly restart" in e["message"] for e in await activity.recent(limit=10))
    assert (await settings_store.get(nr.STATE))["restarted_at"] == ""
    assert await service.came_back() is False


async def test_it_says_when_windows_may_not_sign_back_in(settings_store):
    service = night(settings_store)
    await service.change(on=True, at="1 am")
    line = await service.describe()
    assert line.startswith("Your PC restarts every night at 1 AM")
    assert "Use my sign-in info to automatically finish setting up after an update" in line
    service.signs_in = lambda: True
    assert "sign-in" not in await service.describe()


# -- what's said -------------------------------------------------------------------------------
@pytest.mark.parametrize("said, wanted", [
    ("restart my pc every night at 12 am", ("on", "00:00")),
    ("Jarvis, reboot my computer every night at 1:30 am", ("on", "01:30")),
    ("restart my pc every night", ("on", "")),
    ("restart my computer at midnight every night", ("on", "00:00")),
    ("set the nightly restart to 2 am", ("on", "02:00")),
    ("change the nightly restart to 11 at night", ("on", "23:00")),
    ("turn on the nightly restart", ("on", "")),
    ("turn off the nightly restart", ("off", None)),
    ("stop restarting my pc every night", ("off", None)),
    ("don’t restart my pc at night anymore", ("off", None)),
    ("when does my pc restart?", ("status", None)),
    ("is the nightly restart on", ("status", None)),
])
def test_the_nightly_restart_is_heard(said, wanted):
    tool, arguments = night_said(said)
    assert tool == "night_restart" and arguments["action"] == wanted[0]
    if wanted[1] is not None:
        assert arguments["at"] == wanted[1]


@pytest.mark.parametrize("said", ["restart my pc", "restart my pc in 5 minutes", "what is the restart button",
                                  "restart the music", "go to sleep", "shut down my pc tonight"])
def test_other_restarts_are_left_alone(said):
    assert night_said(said) is None


def test_it_comes_before_the_other_plain_phrases():
    source = (ROOT / "backend/ai/tools/assist_phrases.py").read_text(encoding="utf-8")
    assert "for matcher in (night_said," in source


async def test_turning_it_on_asks_first_turning_it_off_doesnt(registry, settings_store, everything_granted):
    night_tools.register(registry)
    tool = registry.get("night_restart")
    assert tool.permission == "system.power"
    assert tool.risk_for(None, {"action": "on"}) == Risk.HIGH
    assert tool.risk_for(None, {"action": "off"}) is None and tool.risk == Risk.LOW
    assert "every night at 1 AM" in tool.confirm_summary({"action": "on", "at": "1 am"})
    service = night(settings_store)
    await service.change(on=True)
    registry.context._services["night_restart"] = service
    result = await registry.dispatch("night_restart", {"action": "off"})
    assert result.ok and result.message == "The nightly restart is off."
    assert (await service.settings())["on"] is False
    status = await registry.dispatch("night_restart", {"action": "status"})
    assert status.ok and status.message == "The nightly restart is off."


# -- sleep mode and the monitor -----------------------------------------------------------------
class Screen:
    def __init__(self):
        self.offs = 0
        self.idle_now = 100.0

    def off(self) -> Dict[str, Any]:
        self.offs += 1
        return {"ok": True, "message": "Display off."}

    def idle(self) -> float:
        self.idle_now += 0.05
        return self.idle_now


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(presence_module, "GRACE_SECONDS", 0.0)
    monkeypatch.setattr(presence_module, "POLL_SECONDS", 0.01)


async def _until(check, seconds: float = 2.0) -> bool:
    for _ in range(int(seconds / 0.01)):
        if check():
            return True
        await asyncio.sleep(0.01)
    return check()


async def test_sleep_turns_the_monitor_off_and_a_key_wakes_jarvis(db, settings, settings_store, activity, quick):
    screen = Screen()
    presence = PresenceService(db, settings, settings_store, activity, screen=screen)
    said = await presence.sleep()
    assert "screen's going off" in said["message"] and "Press any key" in said["message"]
    presence._watch.cancel()
    presence.dark_soon(0)                       # (no 2 second wait in a test)
    assert await _until(lambda: screen.offs == 1)
    await asyncio.sleep(0.05)
    assert await presence.is_sleeping()         # the idle clock only went up: nobody's there
    screen.idle_now = 0.2                       # a key press
    for _ in range(200):
        if any("Woke from sleep (key)" in e["message"] for e in await activity.recent(limit=10)):
            break
        await asyncio.sleep(0.01)
    assert any("Woke from sleep (key)" in e["message"] for e in await activity.recent(limit=10))
    assert not await presence.is_sleeping()


async def test_without_a_screen_the_display_is_left_alone(db, settings, settings_store, activity):
    presence = PresenceService(db, settings, settings_store, activity)
    said = await presence.sleep()
    assert "click anywhere" in said["message"] and presence._watch is None
    await presence.wake()


async def test_after_a_restart_it_is_asleep_again_with_the_monitor_off(db, settings, settings_store, activity, quick):
    await settings_store.set("sleeping", True)
    await settings_store.set("slept_at", "2026-12-11T23:00:00+00:00")
    screen = Screen()
    presence = PresenceService(db, settings, settings_store, activity, screen=screen)
    assert await presence.resume(after=0) is True
    assert await _until(lambda: screen.offs == 1)
    assert await presence.is_sleeping()
    assert any("still in sleep mode" in e["message"] for e in await activity.recent(limit=10))
    presence._watch.cancel()


async def test_awake_before_a_restart_awake_after(db, settings, settings_store, activity):
    screen = Screen()
    presence = PresenceService(db, settings, settings_store, activity, screen=screen)
    assert await presence.resume(after=0) is False
    await asyncio.sleep(0.05)
    assert screen.offs == 0


async def test_waking_from_the_phone_stops_watching_for_a_key(db, settings, settings_store, activity, quick):
    screen = Screen()
    presence = PresenceService(db, settings, settings_store, activity, screen=screen)
    await presence.sleep()
    watch = presence._watch
    await presence.wake(reason="phone")
    await asyncio.sleep(0.02)
    assert watch.cancelled() or watch.done()


# -- the real PC is never touched by the tests ----------------------------------------------------
def test_the_real_display_and_restart_are_kept_from_the_tests():
    source = (ROOT / "backend/container.py").read_text(encoding="utf-8")
    # The screen, the restart (2), the GitHub update check (2.1), and the two loops that run by the clock (2.4:
    # widget sets and the nightly self-check), 3.0's two watchers (earlier days, proactive mode) and its text
    # checker (calls and texts), and 3.0's scheduled messages (55), which send at their time, are kept from the tests,
    # and so are 3.0's alarm, GitHub watcher, backups and weekly report (74, 76, 77, 80), which run by the clock,
    # the weekly Downloads clean-up (88), the smart plug timers, and phone alerts (87), which start the notification reader.
    assert source.count('"PYTEST_CURRENT_TEST" not in _os.environ') == 11
    assert ('if "PYTEST_CURRENT_TEST" not in _os.environ:\n'
            '            for _loop in ("wake_routine", "github_watch", "folder_backups", "weekly_report", "downloads_tidy",\n'
            '                          "smart_plugs"):') in source
    assert 'if "PYTEST_CURRENT_TEST" not in _os.environ:\n            await s["phone_alerts"].start()' in source
    assert 'if "PYTEST_CURRENT_TEST" not in _os.environ:\n            s["jarvis_update"].start()' in source
    assert "screen=WindowsScreen() if on_this_pc else None" in source
    assert "restart=_control.restart_signed_in if on_this_pc else None" in source


def test_the_restart_signs_back_in_and_can_be_cancelled(monkeypatch):
    from backend.systemmon import control

    ran: List[list] = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(control, "IS_WINDOWS", True)
    monkeypatch.setattr(control, "_run", lambda command, **kw: ran.append(command) or Done())
    result = control.restart_signed_in(120, "note")
    assert result["ok"] and ran == [["shutdown", "/g", "/t", "120", "/c", "note"]]
    assert "PostMessageW" in inspect.getsource(control.display_off)       # posted, never waited on


async def test_said_out_loud_the_monitor_waits_for_the_goodbye(db, settings, settings_store, activity, quick):
    """"Activate sleep mode" by voice: the reply is said before the monitor goes off. The sound can come out of the
    monitor's own speakers, and the goodbye was cut off (tonight's log: "There is no driver installed")."""
    screen = Screen()
    presence = PresenceService(db, settings, settings_store, activity, screen=screen)
    presence.hold()                              # the spoken command's reply is being made
    await presence.sleep(reason="voice")
    presence._watch.cancel()
    presence.dark_soon(0)
    await asyncio.sleep(0.6)
    assert screen.offs == 0                      # still saying goodbye
    presence.release()
    assert await _until(lambda: screen.offs == 1)
    presence._watch.cancel()


async def test_the_monitor_never_waits_long_for_a_reply(db, settings, settings_store, activity, quick, monkeypatch):
    monkeypatch.setattr(presence_module, "HOLD_MAX_SECONDS", 0.3)
    screen = Screen()
    presence = PresenceService(db, settings, settings_store, activity, screen=screen)
    presence.hold()                              # a reply that never finishes
    await presence.sleep()
    presence._watch.cancel()
    presence.dark_soon(0)
    assert await _until(lambda: screen.offs == 1, seconds=3.0)
    presence._watch.cancel()
    presence.release()
    presence.release()                           # (one too many is harmless)
    assert presence._holds == 0


# -- skipping just tonight (the owner, 2026-12-23: "cancel the reset tonight") ----------------------
async def test_skip_tonight_skips_only_the_next_restart(settings_store, activity, audit):
    restarts = Restarts()
    service = night(settings_store, activity, audit, restart=restarts)
    await settings_store.patch(nr.SETTING, {"on": True, "at": "00:00"})
    evening = MIDNIGHT - timedelta(hours=2)
    assert await service.skip_next(now=evening) == MIDNIGHT
    assert (await service.status(evening))["skipped"] is True
    # The evening's own check marks last night (long gone): the skip isn't overwritten the way "last" would be.
    assert await service.tick(evening) == "too late"
    assert await service.tick(MIDNIGHT + timedelta(seconds=20)) == "skipped"
    assert await service.tick(MIDNIGHT + timedelta(hours=1)) == "done"
    assert restarts.calls == []
    assert any("Skipped tonight's restart" in e["message"] for e in await activity.recent(limit=10))
    # The night after is as it was.
    assert (await service.status(MIDNIGHT + timedelta(hours=12)))["skipped"] is False
    assert await service.tick(MIDNIGHT + timedelta(days=1, seconds=20)) == "restarting"
    assert len(restarts.calls) == 1
    assert (await service.settings())["on"] is True


async def test_unskipping_puts_tonights_back(settings_store):
    restarts = Restarts()
    service = night(settings_store, restart=restarts)
    await settings_store.patch(nr.SETTING, {"on": True, "at": "00:00"})
    evening = MIDNIGHT - timedelta(hours=2)
    await service.skip_next(now=evening)
    await service.skip_next(skip=False, now=evening)
    assert (await service.status(evening))["skipped"] is False
    assert await service.tick(MIDNIGHT + timedelta(seconds=20)) == "restarting"


@pytest.mark.parametrize("said, action", [
    ("skip tonight's restart", "skip"), ("cancel the reset tonight", "skip"), ("Cancel the restart on my pc tonight", "skip"),
    ("don't restart my pc tonight", "skip"), ("skip the nightly restart", "skip"),
    ("restart my pc tonight after all", "unskip"), ("don't skip tonight's restart", "unskip"),
    ("cancel the nightly restart", "off"), ("stop the nightly restart", "off"),
])
def test_skipping_tonight_is_heard_and_cancelling_the_nightly_one_still_turns_it_off(said, action):
    assert night_said(said) == ("night_restart", {"action": action})


async def test_skipping_doesnt_ask_and_says_the_nights_after_are_as_usual(registry, settings_store, everything_granted):
    night_tools.register(registry)
    tool = registry.get("night_restart")
    assert tool.risk_for(None, {"action": "skip"}) is None and tool.risk == Risk.LOW
    service = night(settings_store)
    registry.context._services["night_restart"] = service
    result = await registry.dispatch("night_restart", {"action": "skip"})
    assert result.ok and "nothing to skip" in result.message                  # it's off
    await service.change(on=True)
    result = await registry.dispatch("night_restart", {"action": "skip"})
    assert result.ok and "skip the restart" in result.message and "nights after are as usual" in result.message
    assert (await service.status())["skipped"] is True and (await service.settings())["on"] is True
    result = await registry.dispatch("night_restart", {"action": "unskip"})
    assert result.ok and "back on" in result.message and (await service.status())["skipped"] is False
