"""2.0 stage 9: workflows with Ifs, approvals and waits; live runs; test runs; schedules;
templates, export/import; "ask me first" sentences; suggestions a no keeps away."""
from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from backend.automations import sharing
from backend.automations.actions import ActionRunner, describe_action
from backend.automations.builder import parse
from backend.automations.engine import AutomationEngine, _cron_words, _status_of
from backend.core.events import Event, bus
from backend.security import context as sc
from backend.security.device_permissions import TASK_KEY, stamp, unstamped


class Asked:
    """Stands in for the confirmation service: answers every approval with `answer`."""

    def __init__(self, answer: bool):
        self.answer = answer
        self.asked = []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


@pytest.fixture
async def flows(db, activity, settings_store, notifications):
    asked = Asked(True)
    services = {"notifications": notifications, "settings_store": settings_store, "confirmations": asked}
    engine = AutomationEngine(db, activity, ActionRunner(services), settings_store)
    engine.asked = asked
    yield engine
    await engine.stop()


def _note(title):
    return {"kind": "notify", "title": title, "priority": "normal"}


async def _titles(notifications):
    return [n["title"] for n in await notifications.list()]


# ---------------------------------------------------------------------------
# If / otherwise
# ---------------------------------------------------------------------------
async def test_an_if_step_goes_the_way_the_event_says(flows, notifications):
    record = await flows.create("Branch", {"kind": "event", "event": "app.launched"}, [
        {"kind": "if", "conditions": [{"kind": "field", "field": "app", "op": "contains", "value": "spotify"}],
         "then": [_note("music")], "else": [_note("not music")]},
    ])
    done = await flows.fire(record, Event(type="app.launched", data={"app": "Spotify.exe"}))
    assert done["status"] == "fired" and done["results"][0]["branch"] == "then"
    done = await flows.fire(record, Event(type="app.launched", data={"app": "notepad.exe"}))
    assert done["results"][0]["branch"] == "else"
    assert sorted(await _titles(notifications)) == ["music", "not music"]


async def test_any_of_the_conditions_is_enough_with_match_any(flows, settings_store):
    await settings_store.set("active_mode", "work")
    record = await flows.create("Any", {"kind": "manual"}, [
        {"kind": "if", "match": "any",
         "conditions": [{"kind": "mode_is", "modes": ["gaming"]}, {"kind": "mode_is", "modes": ["work"]}],
         "then": [_note("yes")]},
    ])
    assert (await flows.fire(record))["results"][0]["branch"] == "then"


# ---------------------------------------------------------------------------
# approvals
# ---------------------------------------------------------------------------
async def test_a_no_stops_the_run_before_the_next_step(flows, notifications):
    flows.asked.answer = False
    record = await flows.create("Ask first", {"kind": "manual"},
                                [{"kind": "approve", "question": "Clean up now?"}, _note("cleaned")])
    done = await flows.fire(record)
    assert done["status"] == "not_approved"
    assert "cleaned" not in await _titles(notifications)
    asked = flows.asked.asked[0]
    assert asked["always"] is True and asked["detail"]["approve_on"] == "discord"   # Discord and the screen
    assert "Ask first" in asked["summary"] and "Clean up now?" in asked["summary"]
    runs = await flows.runs(record["id"])
    assert runs[0]["status"] == "not_approved"


async def test_a_yes_carries_on(flows, notifications):
    record = await flows.create("Ask first", {"kind": "manual"},
                                [{"kind": "approve", "question": "Go?"}, _note("went")])
    assert (await flows.fire(record))["status"] == "fired"
    assert "went" in await _titles(notifications)


async def test_a_no_inside_an_if_stops_everything_after_it(flows, notifications):
    flows.asked.answer = False
    record = await flows.create("Nested", {"kind": "manual"}, [
        {"kind": "if", "conditions": [], "then": [{"kind": "approve", "question": "?"}, _note("inner")]},
        _note("after"),
    ])
    done = await flows.fire(record)
    assert done["status"] == "not_approved"
    assert not {"inner", "after"} & set(await _titles(notifications))


# ---------------------------------------------------------------------------
# watching and stopping a run
# ---------------------------------------------------------------------------
async def test_a_running_automation_can_be_watched_and_stopped(flows, notifications):
    steps = []
    stop_watching = bus.subscribe("automation.step", lambda event: steps.append(event.data))
    try:
        record = await flows.create("Slow", {"kind": "manual"}, [{"kind": "wait", "seconds": 30}, _note("late")])
        run_id = flows.start_run(record)
        await asyncio.sleep(0.2)
        live = flows.live()
        assert live and live[0]["run_id"] == run_id and live[0]["step"].startswith("Wait")
        assert "task" not in live[0]                       # nothing unserialisable goes out
        assert flows.stop_run(run_id) is True
        await asyncio.sleep(0.2)
        assert flows.live() == []
        runs = await flows.runs(record["id"])
        assert runs[0]["status"] == "stopped" and "Stopped by you" in runs[0]["detail"]["reason"]
        assert "late" not in await _titles(notifications)
        assert any(s["status"] == "running" and s["run_id"] == run_id for s in steps)
    finally:
        stop_watching()


async def test_run_manually_gives_up_waiting_but_the_run_carries_on(flows):
    record = await flows.create("Slow", {"kind": "manual"}, [{"kind": "wait", "seconds": 30}])
    result = await flows.run_manually(record["id"], wait=0.1)
    assert result["status"] == "running" and flows.live()
    flows.stop_automation(record["id"])
    await asyncio.sleep(0.1)


# ---------------------------------------------------------------------------
# test runs
# ---------------------------------------------------------------------------
async def test_a_test_run_does_nothing_and_asks_nothing(flows, notifications, settings_store):
    await settings_store.set("sleeping", True)
    record = await flows.create("Try", {"kind": "event", "event": "awareness.active"}, [
        {"kind": "approve", "question": "?"},
        {"kind": "if", "conditions": [{"kind": "not_sleeping"}], "then": [_note("awake")], "else": [_note("asleep")]},
        {"kind": "wait", "seconds": 600},
    ], conditions=[{"kind": "time_between", "start": "00:00", "end": "23:59"}])
    report = await flows.test(record)
    assert report["conditions_met"] is True and report["when"] == "When you come back"
    assert flows.asked.asked == []                         # no approval asked in a test
    assert report["results"][1]["branch"] == "else"         # the If was checked for real
    assert report["results"][1]["results"][0]["status"] == "dry"
    assert report["results"][0]["status"] == "dry" and report["results"][2]["status"] == "dry"
    assert await notifications.list() == []
    assert await flows.runs(record["id"]) == []             # not recorded as a run


# ---------------------------------------------------------------------------
# schedule triggers
# ---------------------------------------------------------------------------
async def test_a_schedule_fires_once_in_its_minute(flows, notifications):
    record = await flows.create("Weekday 8", {"kind": "schedule", "cron": "0 8 * * 1-5"}, [_note("brief")])
    monday_8 = datetime(2026, 6, 1, 8, 0, 5)
    assert await flows.tick(monday_8) == [record["id"]]
    assert await flows.tick(monday_8) == []                  # once per minute
    assert await flows.tick(datetime(2026, 6, 6, 8, 0)) == []  # Saturday
    await asyncio.sleep(0.2)
    assert (await _titles(notifications)).count("brief") == 1


def test_schedules_read_as_words():
    assert _cron_words("0 8 * * 1-5") == "Weekdays at 08:00"
    assert _cron_words("30 17 * * 5") == "Fridays at 17:30"
    assert _cron_words("0 21 * * *") == "Every day at 21:00"
    assert "cron" in _cron_words("*/5 * * * *")


async def test_the_engine_ignores_its_own_events(flows, notifications):
    await flows.create("Loop?", {"kind": "event", "event": "automation.finished"}, [_note("loop")])
    await flows.start()
    await bus.publish_and_wait("automation.finished", {"name": "x"})
    await asyncio.sleep(0.2)
    assert "loop" not in await _titles(notifications)


def test_status_counts_steps_inside_ifs():
    assert _status_of([{"status": "ok", "kind": "if", "results": [{"status": "error"}]}]) == "failed"
    assert _status_of([{"status": "ok"}, {"status": "error"}]) == "partial"
    assert _status_of([{"status": "stopped", "approved": False}]) == "not_approved"


def test_steps_read_as_words():
    words = describe_action({"kind": "if", "match": "any", "conditions": [{"kind": "not_sleeping"},
                             {"kind": "day_of_week", "days": [5, 6]}], "then": [_note("x")], "else": [{"kind": "wait", "seconds": 120}]})
    assert words.startswith("If JARVIS is awake or it's Saturday, Sunday:") and "otherwise: Wait 2 minutes" in words
    assert "a no stops it" in describe_action({"kind": "approve", "question": "Go?"})


# ---------------------------------------------------------------------------
# devices: steps inside steps keep the device's limits
# ---------------------------------------------------------------------------
async def test_nested_steps_are_stamped_with_the_device(flows):
    token = sc._ORIGIN.set({"local": False, "device": "phone-1", "device_key": "phone-1", "authorized": {}})
    try:
        record = await flows.create("From the phone", {"kind": "manual"}, [
            {"kind": "if", "conditions": [], "then": [{"kind": "run_tool", "tool": "x", TASK_KEY: "pc-ish"}]},
        ])
    finally:
        sc._ORIGIN.reset(token)
    inner = record["actions"][0]["then"][0]
    assert record["actions"][0][TASK_KEY] == "phone-1" and inner[TASK_KEY] == "phone-1"   # no smuggled key
    assert TASK_KEY not in unstamped(record["actions"])[0]["then"][0]


def test_stamp_leaves_pc_work_alone():
    steps = [{"kind": "notify"}]
    assert stamp(steps, None) is steps


# ---------------------------------------------------------------------------
# templates, export, import
# ---------------------------------------------------------------------------
def test_every_template_passes_the_import_check():
    for item in sharing.TEMPLATES:
        verdict = sharing.check({**item, "format": sharing.FORMAT, "version": 1})
        assert verdict["ok"], (item["key"], verdict["errors"])
    assert all(t["steps"] for t in sharing.templates())


def test_export_takes_out_what_belongs_to_this_pc():
    file, removed = sharing.export({"name": "Hook", "trigger": {"kind": "manual"}, "actions": [
        {"kind": "webhook", "url": "https://example.com", "headers": {"Authorization": "x"}, TASK_KEY: "p"},
        {"kind": "if", "conditions": [], "then": [{"kind": "command", "text": "hi", "conversation_id": "c1"}]},
    ]})
    text = str(file)
    assert "Authorization" not in text and TASK_KEY not in text and "c1" not in text
    assert file["format"] == sharing.FORMAT and any("headers" in r for r in removed)


@pytest.mark.parametrize("file,why", [
    ({"format": "something else"}, "isn't a JARVIS automation"),
    ({"format": sharing.FORMAT, "trigger": {"kind": "manual"}, "actions": [{"kind": "format_disk"}]}, "Unknown step"),
    ({"format": sharing.FORMAT, "trigger": {"kind": "telepathy"}, "actions": [_note("x")]}, "Unknown trigger"),
    ({"format": sharing.FORMAT, "trigger": {"kind": "schedule", "cron": "nonsense"}, "actions": [_note("x")]},
     "valid time"),
    ({"format": sharing.FORMAT, "trigger": {"kind": "manual"}, "actions": []}, "no steps"),
    ({"format": sharing.FORMAT, "trigger": {"kind": "manual"},
      "actions": [{"kind": "if", "then": [{"kind": "if", "then": [{"kind": "if", "then": [
          {"kind": "if", "then": [{"kind": "if", "then": [_note("deep")]}]}]}]}]}]}, "nested"),
])
def test_bad_files_are_refused(file, why):
    verdict = sharing.check(file)
    assert not verdict["ok"] and why in " ".join(verdict["errors"])


def test_a_big_file_is_refused():
    assert not sharing.check({}, raw_size=sharing.MAX_BYTES + 1)["ok"]


def test_risky_steps_are_pointed_out():
    verdict = sharing.check({"format": sharing.FORMAT, "trigger": {"kind": "manual"}, "actions": [
        {"kind": "run_tool", "tool": "run_command"}, {"kind": "webhook", "url": "https://x.example"}]})
    assert verdict["ok"] and any("run_command" in w for w in verdict["warnings"])
    assert any("x.example" in w for w in verdict["warnings"])


async def test_an_import_is_saved_switched_off(db, settings_store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import work_routes
    from backend.api.deps import current_user

    class Engine:
        created = None

        async def create(self, name, trigger, actions, conditions, description="", enabled=True, cooldown=0):
            Engine.created = {"name": name, "enabled": enabled, "actions": actions}
            return {"id": "auto_1", "name": name, "enabled": enabled, "trigger": trigger, "conditions": conditions,
                    "actions": actions}

        @staticmethod
        def preview(record):
            return {"summary": "x"}

    monkeypatch.setattr(work_routes.container, "get", lambda name, default=None: Engine() if name == "automations" else default)
    app = FastAPI()
    app.include_router(work_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    file, _ = sharing.export({"name": "Shared", "trigger": {"kind": "manual"}, "actions": [_note("hi")]})
    checked = client.post("/api/automations-import/check", json={"file": file}).json()
    assert checked["ok"] and checked["steps"]
    saved = client.post("/api/automations-import", json={"file": file})
    assert saved.status_code == 200 and Engine.created["enabled"] is False
    refused = client.post("/api/automations-import", json={"file": {"format": "nope"}})
    assert refused.status_code == 400


# ---------------------------------------------------------------------------
# sentences
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("sentence", [
    "every sunday at 6pm, ask me first, then check for software updates",
    "when I open Spotify, set the volume to 30% but ask me first",
    "when I open Spotify, check with me first, then set the volume to 30%",
])
def test_ask_me_first_adds_an_approval_step(sentence):
    plan = parse(sentence)
    assert plan is not None and plan.actions[0]["kind"] == "approve"
    assert plan.actions[0]["question"].endswith("now?") and "after asking you" in plan.says
    assert len(plan.actions) == 2


def test_no_approval_unless_asked():
    plan = parse("when I open Spotify, set the volume to 30%")
    assert [a["kind"] for a in plan.actions] == ["run_tool"]


# ---------------------------------------------------------------------------
# suggestions: a no to automating a routine is remembered for good
# ---------------------------------------------------------------------------
async def test_a_no_to_automating_a_routine_is_kept(db, settings_store, activity, notifications):
    from backend.intelligence.proactive import ProactiveEngine

    service = ProactiveEngine(db, settings_store, activity, notifications, {})
    long_ago = "2020-01-01T00:00:00+00:00"
    for kind in ("workflow", "routine"):
        await db.execute("INSERT INTO suggestions (id, ts, kind, title, body, action, confidence, reason, status)"
                         " VALUES (?,?,?,?,?,?,?,?,?)",
                         (f"sug_{kind}", long_ago, kind, "Automate it?", "", "{}", 0.8, "", "dismissed"))
    assert await service._recently_dismissed("workflow", "Automate it?") is True
    assert await service._recently_dismissed("routine", "Automate it?") is False


# ---------------------------------------------------------------------------
# asking JARVIS about automations
# ---------------------------------------------------------------------------
async def test_found_by_name_and_explained_step_by_step(flows):
    from backend.ai.tools.work_tools import _find_automation, _trace

    record = await flows.create("Game mode", {"kind": "manual"}, [
        {"kind": "if", "conditions": [{"kind": "not_sleeping"}], "then": [{"kind": "set_mode", "mode": "gaming"}]}])
    assert (await _find_automation(flows, "game mode automation"))["id"] == record["id"]
    assert (await _find_automation(flows, "game"))["id"] == record["id"]
    assert await _find_automation(flows, "nothing like it") is None
    done = await flows.fire(record)                 # no modes service here: the step fails, and says why
    lines = _trace(done["results"])
    assert lines[0].startswith("✗ If JARVIS is awake") and "went the “if” way" in lines[0]
    assert lines[1].startswith("  ✗ Switch to gaming mode") and "modes" in lines[1]
