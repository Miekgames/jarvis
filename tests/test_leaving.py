"""Telling JARVIS you're leaving (2.0.2): locking up, its upkeep, the leaving list, keeping watch,
and the catch-up when you're back.

Nothing here locks the real PC, pauses real music or reads the real idle clock: the tool
registry, the builder, the backups and Tailscale-free phones are all stand-ins.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from backend.ai.tools.leaving_tools import describe_overview, leave_said
from backend.ai.tools.registry import ToolResult
from backend.services import leaving as leaving_module
from backend.services.leaving import Leaving, LeavingError, how_long


class Store:
    def __init__(self):
        self.values: Dict[str, Any] = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value, actor="user"):
        self.values[key] = value
        return value


class Registry:
    """Records what would have run; answers like the real tools."""

    def __init__(self, lock_ok=True, paused=("Spotify",)):
        self.calls: List = []
        self.lock_ok, self.paused = lock_ok, list(paused)

    async def dispatch(self, name, arguments, skip_confirmation=False, **_):
        self.calls.append((name, dict(arguments), skip_confirmation))
        if name == "media_control":
            return ToolResult(True, {"paused": self.paused},
                              ("Paused " + ", ".join(self.paused) + ".") if self.paused else "Nothing was playing.")
        if name == "power_control":
            return ToolResult(self.lock_ok, None, "Workstation locked." if self.lock_ok else "Access is denied.")
        return ToolResult(False, None, "no such tool")


class Autonomy:
    def __init__(self, busy=False):
        self.busy = busy
        self.current = SimpleNamespace(prompt="an earlier build") if busy else None
        self.started: List = []

    async def start(self, prompt, away, work, allow_shell=False):
        self.started.append((prompt, away, work))
        return {}


class SelfRelease:
    def __init__(self, store):
        self.store = store
        self._checking = False
        self.checks = 0
        self.info = {"stars": 3, "forks": 1, "downloads": 10,
                     "issues": [{"number": 4, "title": "Old issue"}]}

    def checking(self):
        return self._checking

    async def start_check(self, report=None):
        self.checks += 1
        self._checking = True

    async def github(self, fresh=False):
        return dict(self.info)


class Reliability:
    def __init__(self):
        self.notes: List[str] = []

    async def backup_now(self, note="", spare=""):
        self.notes.append(note)
        return {"id": "b1", "path": "X:/backups/jarvis_test.db", "size": 1024, "verified": True}


class Watches:
    def __init__(self, watches):
        self.watches, self.ran = watches, []

    async def list(self):
        return self.watches

    async def run_now(self, watch_id):
        self.ran.append(watch_id)
        return {}


class Notifications:
    def __init__(self):
        self.made: List[Dict[str, Any]] = []
        self.listed: List[Dict[str, Any]] = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        record = {"title": title, "body": body, "priority": priority, "source": source, "action": action}
        self.made.append(record)
        return record

    async def list(self, include_dismissed=False, limit=100, priority=None):
        return list(self.listed)


class Phones:
    def __init__(self, count):
        self.count = count

    async def devices(self):
        return [{"label": f"phone {i}"} for i in range(self.count)]


def _leaving(phones=1, busy=False, lock_ok=True, watches=None):
    store = Store()
    parts = SimpleNamespace(
        store=store, registry=Registry(lock_ok=lock_ok), autonomy=Autonomy(busy=busy),
        self_release=SelfRelease(store), reliability=Reliability(),
        watches=Watches(watches if watches is not None else [
            {"id": "w1", "topic": "GPU prices", "last_run": "2026-01-01T00:00:00+00:00"},
            {"id": "w2", "topic": "fresh one", "last_run": leaving_module.now_iso()},
            {"id": "w3", "topic": "never run", "last_run": None},
        ]),
        notifications=Notifications(), phones=Phones(phones))
    service = Leaving(store, notifications=parts.notifications, registry=parts.registry, autonomy=parts.autonomy,
                      self_release=parts.self_release, reliability=parts.reliability,
                      research_watches=parts.watches, web_push=parts.phones)
    service.lock_after_s = 0
    service.idle_seconds = lambda: 0.0
    parts.service = service
    return parts


async def _settle(service):
    for _ in range(20):
        await asyncio.sleep(0)
    if service._jobs:
        await asyncio.gather(*list(service._jobs), return_exceptions=True)


# -- leaving ----------------------------------------------------------------------------

async def test_leaving_locks_up_does_its_upkeep_builds_from_the_list_and_keeps_watch():
    parts = _leaving()
    service = parts.service
    await service.add("build me a habit tracker")
    await service.add("make a snake game")

    done = await service.leave(minutes=120)
    await _settle(service)

    said = done["said"]
    assert "paused Spotify" in said and "lock the PC" in said
    assert "build" in said.lower() and "habit tracker" in said
    assert "backup" in said and "check myself for bugs" in said and "2 research watches" in said
    assert "alerts go to your phone" in said and "I'm back" in said

    names = [(c[0], c[1], c[2]) for c in parts.registry.calls]
    assert ("media_control", {"action": "pause"}, True) in names          # only what's playing
    assert ("power_control", {"action": "lock"}, True) in names           # "I'm leaving" was the go-ahead
    assert parts.reliability.notes == ["while you were out"]
    assert parts.self_release.checks == 1
    assert parts.watches.ran == ["w1", "w3"]                              # not the one that just ran
    assert parts.autonomy.started == [("build me a habit tracker", 120, 90)]
    assert [i["task"] for i in await service.queue()] == ["make a snake game"]   # taken off once started
    assert service.out is True

    record = await service.record()
    assert record["upkeep"]["backup"]["verified"] is True
    assert {s["what"] for s in record["steps"]} == {"pause", "lock"}


async def test_a_task_said_while_leaving_is_built_instead_of_the_list():
    parts = _leaving()
    await parts.service.add("make a snake game")
    done = await parts.service.leave(task="build me a budgeting app")
    assert parts.autonomy.started[0][0] == "build me a budgeting app"
    assert [i["task"] for i in await parts.service.queue()] == ["make a snake game"]
    assert "budgeting app" in done["said"]


async def test_each_part_can_be_switched_off():
    parts = _leaving()
    await parts.service.add("make a snake game")
    await parts.service.set_options({"secure": False, "upkeep": False, "todo": False, "watch": False})
    done = await parts.service.leave()
    await _settle(parts.service)
    assert parts.registry.calls == [] and parts.autonomy.started == [] and parts.reliability.notes == []
    assert parts.self_release.checks == 0 and parts.watches.ran == []
    assert "switched off" in done["said"]
    with pytest.raises(LeavingError):
        await parts.service.set_options({"lights": True})


async def test_it_says_plainly_what_it_could_not_do():
    parts = _leaving(phones=0, busy=True)
    await parts.service.add("make a snake game")
    done = await parts.service.leave()
    assert "still building “an earlier build”" in done["said"] and "waits for next time" in done["said"]
    assert "can't reach your phone" in done["said"]
    assert [i["task"] for i in await parts.service.queue()] == ["make a snake game"]   # still waiting


# -- coming back ------------------------------------------------------------------------

async def test_input_after_the_pc_was_left_alone_means_back(monkeypatch):
    parts = _leaving()
    service = parts.service
    monkeypatch.setattr(leaving_module, "WATCH_EVERY_S", 0)
    idle = iter([5, 300, 400, 3])                       # just left; then alone; then someone's at it
    service.idle_seconds = lambda: next(idle)
    await service.leave()
    await asyncio.wait_for(service._watcher, timeout=5)
    await _settle(service)
    record = await service.record()
    assert record["returned_by"] == "pc" and service.out is False
    welcome = [n for n in parts.notifications.made if n["title"] == "Welcome back"]
    assert len(welcome) == 1 and "I'm back" in welcome[0]["body"]


async def test_moving_the_mouse_right_after_leaving_is_not_coming_back(monkeypatch):
    parts = _leaving()
    monkeypatch.setattr(leaving_module, "WATCH_EVERY_S", 0)
    ticks = {"n": 0}

    def idle():
        ticks["n"] += 1
        if ticks["n"] > 6:
            parts.service._out = False                  # end the loop for the test
        return 2.0                                     # never left alone
    parts.service.idle_seconds = idle
    await parts.service.leave()
    await asyncio.wait_for(parts.service._watcher, timeout=5)
    assert (await parts.service.record())["returned_at"] is None


async def test_im_back_tells_what_happened_from_the_record(monkeypatch):
    parts = _leaving(lock_ok=False)
    service = parts.service
    await service.leave()
    await _settle(service)
    left = (await service.record())["left_at"]
    parts.notifications.listed = [
        {"ts": "9999-01-01T00:00:00+00:00", "title": "Too late",
         "priority": "high", "source": "x"},
        {"ts": "2000-01-01T00:00:00+00:00", "title": "Before you left", "priority": "high", "source": "x"},
        {"ts": left, "title": "Security alert", "priority": "high", "source": "security"},
        {"ts": left, "title": "Task finished: research", "priority": "normal", "source": "tasks"},
        {"ts": left, "title": "Welcome back", "priority": "normal", "source": "leaving"},
    ]
    parts.self_release._checking = False
    await parts.store.set("self_check", {"passed": True, "summary": "2,345 passed", "at": "9999-01-01T00:00:00"})
    parts.self_release.info = {"stars": 5, "forks": 1, "downloads": 14,
                               "issues": [{"number": 4, "title": "Old issue"}, {"number": 9, "title": "Crash on start"}]}

    told = await service.back()
    text = told["said"]
    assert text.startswith("You were out for")
    assert "2 notifications came in, 1 important: Security alert" in text
    assert "Before you left" not in text and "Too late" not in text
    assert "Locking the PC didn't work: Access is denied" in text
    assert "I made a backup and checked it" in text
    assert "I checked myself for bugs: 2,345 passed" in text
    assert "GPU prices" in text and "never run" in text
    assert "+2 stars" in text and "+4 downloads" in text and "#9 Crash on start" in text and "#4" not in text
    assert service.out is False and (await service.record())["told"] is True


async def test_im_back_without_a_trip_falls_through_to_the_builder():
    parts = _leaving()
    assert await parts.service.back() is None


async def test_the_welcome_back_tool_puts_the_trip_first(tmp_path):
    from backend.ai.tools import build_registry
    from backend.autonomy.service import AutonomyService

    class _Settings:
        DATA_DIR = tmp_path

    parts = _leaving()
    await parts.service.set_options({"todo": False, "upkeep": False})
    await parts.service.leave()
    registry = build_registry({"autonomy": AutonomyService(_Settings()), "leaving": parts.service})
    result = await registry.get("welcome_back").handler(registry.context)
    assert result.ok and result.message.startswith("Welcome back. You were out for")
    assert result.data["while_out"]["left_at"]


# -- the leaving list -------------------------------------------------------------------

async def test_the_leaving_list():
    service = _leaving().service
    await service.add("build me a habit tracker.")
    with pytest.raises(LeavingError):
        await service.add("Build me a habit tracker")             # already on it
    with pytest.raises(LeavingError):
        await service.add("x")
    await service.add("make a snake game")
    assert (await service.find("the snake game"))["task"] == "make a snake game"
    assert await service.find("a weather station") is None
    removed = await service.remove("snake")
    assert removed["task"] == "make a snake game"
    with pytest.raises(LeavingError):
        await service.remove("snake")
    assert await service.clear() == 1 and await service.queue() == []
    view = await service.overview()
    assert "The leaving list is empty" in describe_overview(view)


# -- what counts as leaving -------------------------------------------------------------

@pytest.mark.parametrize("said, expected", [
    ("I'm leaving", ("im_leaving", {})),
    ("I’m heading out for 2 hours", ("im_leaving", {"minutes": 120})),
    ("Bye Jarvis, I'm off", ("im_leaving", {})),
    ("leaving now", ("im_leaving", {})),
    ("okay I'm off to work", ("im_leaving", {})),
    ("I'm going out for half an hour, bye!", ("im_leaving", {"minutes": 30})),
    ("I'm leaving, build me a habit tracker", ("im_leaving", {"task": "build me a habit tracker"})),
    ("I'm going out for a couple of hours, can you make me a budgeting app?",
     ("im_leaving", {"minutes": 120, "task": "make me a budgeting app"})),
    ("I'm back", ("welcome_back", {})),
    ("hey jarvis I'm home now", ("welcome_back", {})),
    ("what happened while I was out?", ("welcome_back", {})),
    ("never mind, I'm staying", ("leaving_call_off", {})),
    ("actually I'm not leaving after all", ("leaving_call_off", {})),
    ("I changed my mind, I'm staying", ("leaving_call_off", {})),
    ("Jarvis, cancel I'm leaving", ("leaving_call_off", {})),
    ("I'm not going", None),
    ("so what did I miss while I was gone", ("welcome_back", {})),
    ("what happened while I was asleep", None),
    ("next time I leave, build me a habit tracker", ("leaving_add", {"task": "build me a habit tracker"})),
    ("add a snake game to my leaving list", ("leaving_add", {"task": "a snake game"})),
    ("what's on my leaving list?", ("leaving_list", {})),
    ("take the snake game off my leaving list", ("leaving_remove", {"which": "the snake game"})),
    ("clear my leaving list", ("leaving_remove", {"which": "everything"})),
    ("don't lock the PC when I leave", ("leaving_setting", {"part": "secure", "on": False})),
    ("lock my computer when I leave", ("leaving_setting", {"part": "secure", "on": True})),
    # not leaving now
    ("I'm leaving for Paris next week", None),
    ("I'm going out tonight", None),
    ("I'm off work today", None),
    ("I'm out of milk", None),
    ("I'm off to bed", None),
    ("I'm leaving it to you", None),
    ("I'm back to work on the project", None),
    ("when I'm back, remind me to call the bank", ("leaving_remind", {"text": "call the bank"})),
    ("remind me to take the bins in when I get home", ("leaving_remind", {"text": "take the bins in"})),
    ("can you remind me about the parcel when I’m back?", ("leaving_remind", {"text": "about the parcel"})),
    ("don't remind me to call the bank when I'm back", ("leaving_forget_reminder", {"which": "call the bank"})),
    ("remind me to call mum at 5", None),
])
def test_what_counts_as_leaving(said, expected):
    assert leave_said(said) == expected


def test_how_long():
    assert how_long(0) == "under a minute" and how_long(45) == "45 min"
    assert how_long(130) == "2 h 10 min" and how_long(60) == "1 h" and how_long(26 * 60) == "1 d 2 h"


# -- the rest of JARVIS while you're out ------------------------------------------------

async def test_nothing_waits_for_the_owner_once_they_have_left():
    from backend.core import attention as attention_module

    out = SimpleNamespace(out=True)
    state = await attention_module.attention({"leaving": out})
    assert state["away"] is True and state["busy"] == ""


async def test_pause_only_pauses_what_is_playing(monkeypatch):
    from backend.ai.tools import build_registry
    from backend.systemmon import control

    monkeypatch.setattr(control, "pause_playing", lambda: {"ok": True, "paused": ["Spotify"], "message": "Paused Spotify."})
    monkeypatch.setattr(control, "media", lambda action: pytest.fail("the play/pause key must not be pressed"))
    registry = build_registry({})
    result = await registry.get("media_control").handler(registry.context, action="pause")
    assert result.ok and result.data == {"paused": ["Spotify"]} and result.message == "Paused Spotify."


# -- "when I'm back, remind me to …" ------------------------------------------------------

async def test_reminders_for_when_you_are_back_come_with_the_catch_up():
    parts = _leaving()
    service = parts.service
    await service.remind("call the bank.")
    await service.remind("about the parcel")
    with pytest.raises(LeavingError):
        await service.remind("Call the bank")                     # already kept
    with pytest.raises(LeavingError):
        await service.remind(" ")
    assert "When you're back I'll remind you: call the bank; about the parcel." in describe_overview(
        await service.overview())
    removed = await service.forget_reminder("the parcel")
    assert removed["text"] == "about the parcel"
    with pytest.raises(LeavingError):
        await service.forget_reminder("the parcel")

    await service.set_options({"todo": False, "upkeep": False, "secure": False})
    left = await service.leave()
    assert "when you're back I'll remind you of what you asked" in left["said"]
    await _settle(service)
    service.idle_seconds = lambda: 600.0
    await service.came_back(by="pc")
    note = parts.notifications.made[-1]
    assert note["title"] == "Welcome back"
    told = await service.back()
    assert told["said"].startswith("You asked me to remind you when you got back: call the bank.")
    assert await service.reminders() == []                        # said once, then gone
    await service.remind("feed the cat")                          # asked for once already back
    told_again = await service.back()
    assert told_again["said"].count("call the bank") == 1 and "feed the cat" in told_again["said"]
    assert await service.reminders() == []


async def test_a_reminder_without_a_trip_is_given_on_im_back():
    service = _leaving().service
    await service.remind("water the plants")
    told = await service.back()
    assert told["said"] == "You asked me to remind you when you got back: water the plants."
    assert await service.back() is None


async def test_the_leaving_words_are_encrypted_on_disk():
    from backend.security import vault

    parts = _leaving()
    service = parts.service
    vault.activate(vault.Vault(bytes(range(32))))
    try:
        await service.add("build me a secret diary")
        await service.remind("call the doctor about my results")
        stored = parts.store.values
        assert stored["leaving_todo"][0]["task"].startswith(vault.PREFIX)
        assert stored["leaving_when_back"][0]["text"].startswith(vault.PREFIX)
        assert (await service.queue())[0]["task"] == "build me a secret diary"
        await service.set_options({"upkeep": False, "secure": False})
        await service.leave()
        await _settle(service)
        record = parts.store.values["leaving_state"]
        assert record["todo"]["task"].startswith(vault.PREFIX)
        assert (await service.record())["todo"]["task"] == "build me a secret diary"
    finally:
        vault.activate(None)


async def test_the_reminder_tools_reply_plainly():
    from backend.ai.tools import build_registry

    parts = _leaving()
    registry = build_registry({"leaving": parts.service})
    made = await registry.get("leaving_remind").handler(registry.context, text="about the parcel")
    assert made.ok and made.message == "I'll remind you about the parcel when you're back."
    made = await registry.get("leaving_remind").handler(registry.context, text="call the bank")
    assert made.message == "I'll remind you to call the bank when you're back."
    gone = await registry.get("leaving_forget_reminder").handler(registry.context, which="bank")
    assert gone.ok and gone.message == "Okay, I won't remind you to call the bank."


# -- "back in an hour" / "back at 6" -------------------------------------------------------

@pytest.mark.parametrize("said, minutes", [
    ("I'm heading out, back in an hour", 60),
    ("I'm off, be back in 20 minutes. Bye!", 20),
    ("I'm leaving, I'll be back at 6", 30),               # 17:30 now: 6pm is next
    ("I'm going out, back by 9am", 15 * 60 + 30),
    ("I'm off out, back around 5:45pm", 15),
    ("I'm leaving now, back at 5", 11 * 60 + 30),          # 5pm has passed: 5am
    ("I'm leaving, back for dinner", 30),
    ("I'm heading out for 2 hours, back at 6", 120),       # said both: the "for" wins
])
def test_when_they_will_be_back(said, minutes, monkeypatch):
    from datetime import datetime

    from backend.ai.tools import leaving_tools

    monkeypatch.setattr(leaving_tools, "_now", lambda: datetime(2026, 12, 9, 17, 30))
    found = leave_said(said)
    assert found is not None and found[0] == "im_leaving"
    assert found[1].get("minutes") == minutes


def test_back_at_with_a_task_still_builds_it(monkeypatch):
    from datetime import datetime

    from backend.ai.tools import leaving_tools

    monkeypatch.setattr(leaving_tools, "_now", lambda: datetime(2026, 12, 9, 17, 30))
    assert leave_said("I'm heading out, back in 2 hours, build me a snake game") == (
        "im_leaving", {"minutes": 120, "task": "build me a snake game"})
    assert leave_said("I'm leaving, back at 25") == ("im_leaving", {})   # still leaving; just no time to go by


# -- a 3D model on the leaving list is made with the 3D tool ------------------------------

async def test_a_3d_model_on_the_list_is_made_not_built_as_an_app():
    parts = _leaving()
    service = parts.service
    calls = []
    registry = parts.registry
    original = registry.dispatch

    async def dispatch(tool, arguments, **kwargs):
        if tool == "make_3d_model":
            calls.append(arguments)
            return ToolResult(ok=True, message="Made it.", data={"model": {"id": "m3d_abcd1234", "title": "Castle"}})
        return await original(tool, arguments, **kwargs)

    registry.dispatch = dispatch
    registry.get = lambda name: object()
    await service.set_options({"upkeep": False, "secure": False})
    await service.add("make me a 3D model of a castle")
    left = await service.leave()
    assert "I'm making the 3D model of a castle" in left["said"]
    await _settle(service)
    assert calls == [{"description": "a castle"}]
    assert parts.autonomy.started == []                        # not the app builder
    assert await service.queue() == []
    told = await service.back()
    assert "I made the 3D model “Castle”: it's in 3D models." in told["said"]


# -- "never mind, I'm staying" ------------------------------------------------------------

async def test_calling_it_off_skips_the_lock_and_keeps_what_started():
    parts = _leaving()
    service = parts.service
    service.lock_after_s = 0.05
    await service.set_options({"upkeep": False})
    await service.remind("call the bank")
    await service.add("build me a habit tracker")
    await service.leave()
    assert service.out
    done = await service.call_off()
    assert not service.out
    assert "you're out of away mode" in done["said"]
    assert "I'm still building “build me a habit tracker”; say “stop the away work” to stop it." in done["said"]
    assert "I'll still remind you of what you asked when you're back." in done["said"]
    await asyncio.sleep(0.15)
    await _settle(service)
    assert [c for c in parts.registry.calls if c[0] == "power_control"] == []      # the lock was skipped
    assert [r["text"] for r in await service.reminders()] == ["call the bank"]       # kept for the real trip
    assert await service.call_off() is None                                          # once
    record = await service.record()
    assert record["called_off"] and record["returned_by"] == "stayed"


async def test_calling_it_off_through_the_tool(registry, everything_granted):
    from backend.ai.tools import leaving_tools

    parts = _leaving()
    leaving_tools.register(registry)
    registry.context._services["leaving"] = parts.service
    nothing = await registry.dispatch("leaving_call_off", {})
    assert nothing.ok and nothing.message == "You're not out, so there's nothing to call off."
    await parts.service.set_options({"upkeep": False, "todo": False})
    await parts.service.leave()
    await _settle(parts.service)
    stayed = await registry.dispatch("leaving_call_off", {})
    assert stayed.ok and stayed.message.startswith("Okay, you're staying")
    assert "The PC was already locked." in stayed.message


async def test_back_before_the_lock_skips_it():
    parts = _leaving()
    service = parts.service
    service.lock_after_s = 0.05
    await service.set_options({"upkeep": False, "todo": False})
    await service.leave()
    await service.back()                                   # "I'm back" a moment later
    await asyncio.sleep(0.15)
    await _settle(service)
    assert [c for c in parts.registry.calls if c[0] == "power_control"] == []
    assert [c[0] for c in parts.registry.calls] == ["media_control"]     # pausing still happened
