"""
Automation engine: TRIGGER -> CONDITIONS -> STEPS.

Automations subscribe to the event bus, so anything the system publishes can be
a trigger; a "schedule" trigger fires on a cron time instead. Conditions are
evaluated against both the event payload and live state (time of day, active
mode, metrics). The steps are a workflow (2.0 stage 9): actions, If/otherwise
branches, "ask me first" approvals and waits.

Each run happens in the background with an id: it can be watched step by step
(automation.step events, `live()`), stopped (`stop_run`), and every run --
fired, skipped, failed, stopped or not approved -- is recorded with a trace of
what each step did, so the owner can see why something did or didn't happen.
A test run (`test`) checks the conditions and Ifs for real and does nothing else.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from ..core.events import Event, Events, bus
from ..core.util import as_float, new_id, now_iso
from ..db.database import dumps, loads
from .actions import describe_action
from .conditions import CONDITION_KINDS, compare as _compare, describe as describe_condition  # noqa: F401
from .conditions import parse_time as _parse_time, passes  # noqa: F401

logger = logging.getLogger("orion.automations")


TRIGGER_KINDS = {
    "event": "Any system event (task.completed, notification.new, system.alert, ...)",
    "schedule": "At set times (a cron expression: minute hour day month weekday)",
    "metric": "A system metric crossing a threshold",
    "calendar_before": "N minutes before a calendar event starts",
    "mode_change": "When the active mode changes",
    "manual": "Only when run by hand",
    "phrase": "When the owner says its words (a routine: 'set up for homework')",
}

# How a finished run is filed.
_STATUS_WORDS = {
    "fired": "ran", "partial": "ran, with some steps failing", "failed": "failed",
    "stopped": "was stopped", "not_approved": "stopped: not approved", "skipped": "skipped",
}


class AutomationEngine:
    def __init__(self, db, activity, actions, settings_store, metrics=None):
        self.db = db
        self.activity = activity
        self.actions = actions
        self.settings_store = settings_store
        self.metrics = metrics
        self._unsubscribe = None
        self._last_fired: Dict[str, float] = {}
        self._running = False
        self._clock: Optional[asyncio.Task] = None
        self._live: Dict[str, Dict[str, Any]] = {}          # run id -> what it's doing now
        self._minute_done: Dict[str, str] = {}               # schedule: the minute it last fired
        self._skips: Dict[str, Dict[str, Any]] = {}          # automation id -> the stretch of skipped runs it's in

    # ==================================================================
    async def start(self) -> None:
        if self._running:
            return
        self._unsubscribe = bus.subscribe("*", self._on_event)
        self._running = True
        try:
            await self._fold_skips()
        except Exception:
            logger.debug("couldn't fold the skipped runs", exc_info=True)
        self._clock = asyncio.create_task(self._schedule_loop())
        count = int(await self.db.fetch_value("SELECT COUNT(*) FROM automations WHERE enabled = 1", default=0))
        logger.info("automation engine started (%s enabled)", count)

    async def stop(self) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        if self._clock is not None:
            self._clock.cancel()
            self._clock = None
        for run in list(self._live.values()):
            task = run.get("task")
            if task is not None and not task.done():
                task.cancel()
        for automation_id in list(self._skips):
            await self._end_skips(automation_id)
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    # ==================================================================
    async def _on_event(self, event: Event) -> None:
        # Ignore our own events (fired, each step, finished) to avoid feedback loops.
        if event.type.startswith("automation.") or event.type == Events.ACTIVITY:
            return

        rows = await self.db.fetch_all("SELECT * FROM automations WHERE enabled = 1")
        for row in rows:
            automation = _decode(row)
            try:
                if not self._trigger_matches(automation["trigger"], event):
                    continue
                if not await self._conditions_pass(automation["conditions"], event):
                    await self._skipped(automation["id"], event.type)
                    continue
                cooldown = int(automation.get("cooldown") or 0)
                if cooldown and time.monotonic() - self._last_fired.get(automation["id"], 0) < cooldown:
                    continue
                self._last_fired[automation["id"]] = time.monotonic()
                self.start_run(automation, event)
            except Exception:
                logger.exception("automation %s failed while handling %s", automation["id"], event.type)

    async def _schedule_loop(self) -> None:
        """Once a minute: fire the automations whose time it is."""
        while True:
            try:
                await asyncio.sleep(60.5 - datetime.now().second - datetime.now().microsecond / 1e6)
                await self.tick(datetime.now())
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("automation schedule check failed")

    async def tick(self, moment: datetime) -> List[str]:
        """Fire every enabled schedule automation whose cron matches this minute (once per minute)."""
        from ..scheduler.cron import CronError, CronExpression

        minute = moment.strftime("%Y-%m-%d %H:%M")
        fired: List[str] = []
        for row in await self.db.fetch_all("SELECT * FROM automations WHERE enabled = 1"):
            automation = _decode(row)
            trigger = automation["trigger"]
            if trigger.get("kind") != "schedule" or self._minute_done.get(automation["id"]) == minute:
                continue
            try:
                if not CronExpression(trigger.get("cron", "")).matches(moment):
                    continue
            except CronError:
                continue
            self._minute_done[automation["id"]] = minute
            if not await passes(automation["conditions"], {}, self.settings_store, self.metrics):
                await self._skipped(automation["id"], "schedule")
                continue
            self.start_run(automation, None, via="schedule")
            fired.append(automation["id"])
        return fired

    # ==================================================================
    def _trigger_matches(self, trigger: Dict[str, Any], event: Event) -> bool:
        kind = trigger.get("kind", "event")

        if kind == "manual":
            return False

        if kind == "event":
            pattern = trigger.get("event", "")
            if not pattern:
                return False
            if pattern.startswith("jarvis."):
                pattern = "orion." + pattern[len("jarvis."):]    # saved while it was JARVIS (before 3.0)
            if pattern.endswith(".*"):
                return event.type.startswith(pattern[:-1])
            return event.type == pattern

        if kind == "metric":
            if event.type != Events.METRICS:
                return False
            metric = trigger.get("metric", "cpu")
            value = event.data.get(metric)
            if value is None:
                return False
            threshold = as_float(trigger.get("value"), 0)
            return (
                float(value) > threshold if trigger.get("op", "above") == "above" else float(value) < threshold
            )

        if kind == "mode_change":
            return event.type == Events.MODE_CHANGED

        if kind == "calendar_before":
            # Driven by the calendar watcher, which publishes calendar.upcoming
            # with the lead time already computed.
            if event.type != "calendar.upcoming":
                return False
            lead = int(trigger.get("minutes", 15))
            return int(event.data.get("minutes_until", -1)) <= lead

        return False

    async def _conditions_pass(self, conditions: List[Dict[str, Any]], event: Event) -> bool:
        return await passes(conditions, event.data if event else {}, self.settings_store, self.metrics)

    # ==================================================================
    # runs
    # ==================================================================
    def start_run(self, automation: Dict[str, Any], event: Optional[Event] = None, via: str = "") -> str:
        """Run it in the background (an approval or a wait mustn't hold anything else up)."""
        run_id = new_id("run")
        self._live[run_id] = {"run_id": run_id, "automation_id": automation["id"], "name": automation["name"],
                              "started": now_iso(), "step": "", "status": "running", "done": 0}
        self._live[run_id]["task"] = asyncio.create_task(self.fire(automation, event, run_id=run_id, via=via))
        return run_id

    def live(self) -> List[Dict[str, Any]]:
        """The runs going on now, and the step each is on."""
        return [{k: v for k, v in run.items() if k != "task"} for run in self._live.values()]

    def stop_run(self, run_id: str) -> bool:
        run = self._live.get(run_id)
        task = run.get("task") if run else None
        if task is None or task.done():
            return False
        task.cancel()
        return True

    def stop_all_runs(self) -> int:
        """Every run going on now, stopped (lockdown)."""
        return sum(self.stop_run(r["run_id"]) for r in list(self._live.values()))

    def stop_automation(self, automation_id: str) -> int:
        """Stop every run of one automation that's going on now."""
        return sum(self.stop_run(r["run_id"]) for r in list(self._live.values())
                   if r["automation_id"] == automation_id)

    async def fire(self, automation: Dict[str, Any], event: Optional[Event] = None,
                   run_id: str = "", via: str = "") -> Dict[str, Any]:
        run_id = run_id or new_id("run")
        live = self._live.setdefault(run_id, {"run_id": run_id, "automation_id": automation["id"],
                                              "name": automation["name"], "started": now_iso(),
                                              "step": "", "status": "running", "done": 0})
        trigger = event.type if event else (via or "manual")

        def on_step(says: str, status: str, kind: str) -> None:
            if status == "running":
                live["step"] = says
            else:
                live["done"] = live.get("done", 0) + (0 if kind in ("if", "sequence") else 1)
            bus.publish("automation.step", {"run_id": run_id, "automation_id": automation["id"],
                                            "name": automation["name"], "step": says, "status": status,
                                            "kind": kind}, source="automations")

        context = {
            "automation_id": automation["id"],
            "automation_name": automation["name"],
            "event": trigger,
            "event_data": dict(event.data or {}) if event else {},
            "source": "automation",
            "run_id": run_id,
            "on_step": on_step,
        }
        logger.info("automation '%s' firing (%s)", automation["name"], run_id)
        bus.publish(
            Events.AUTOMATION_FIRED,
            {"id": automation["id"], "name": automation["name"], "trigger": trigger, "run_id": run_id},
            source="automations",
        )

        results: List[Dict[str, Any]] = []
        started = time.monotonic()
        try:
            results = await self.actions.run_all(automation["actions"], context)
            status = _status_of(results)
        except asyncio.CancelledError:
            status = "stopped"
        finally:
            self._live.pop(run_id, None)

        await self.db.execute(
            "UPDATE automations SET last_fired = ?, fire_count = fire_count + 1 WHERE id = ?",
            (now_iso(), automation["id"]),
        )
        detail = {"results": results, "trigger": trigger, "run_id": run_id,
                  "seconds": round(time.monotonic() - started, 1)}
        if status == "stopped" and not any(r.get("status") == "stopped" for r in results):
            detail["reason"] = "Stopped by you while it was running."
        await self._record_run(automation["id"], status, detail)
        failures = [r for r in _flat(results) if r.get("status") == "error"]
        await self.activity.record(
            f"Automation '{automation['name']}' {_STATUS_WORDS.get(status, status)}"
            + (f" ({len(failures)} step(s) failed)" if failures else ""),
            level="error" if status == "failed" else "info",
            source="automations",
        )
        bus.publish("automation.finished", {"run_id": run_id, "automation_id": automation["id"],
                                            "name": automation["name"], "status": status}, source="automations")
        return {"status": status, "results": results, "run_id": run_id}

    async def run_manually(self, automation_id: str, wait: Optional[float] = None) -> Dict[str, Any]:
        """Run it now. wait=None: until it finishes; a number: at most that long, then it carries on."""
        record = await self.get(automation_id)
        if not record:
            raise KeyError(automation_id)
        run_id = self.start_run(record, None)
        task = self._live[run_id]["task"]
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=wait)
        except asyncio.TimeoutError:
            return {"status": "running", "run_id": run_id,
                    "message": "Still running (it may be waiting for your OK). It's in the Automations panel."}

    async def test(self, automation: Dict[str, Any]) -> Dict[str, Any]:
        """A test run: are the conditions met right now, which way each If goes, and what each
        step would do. Nothing is done, nothing is asked, nothing is recorded."""
        conditions = []
        for condition in automation.get("conditions") or []:
            met = await passes([condition], {}, self.settings_store, self.metrics)
            conditions.append({"says": describe_condition(condition), "met": met})
        context = {"automation_id": automation.get("id", ""), "automation_name": automation.get("name", ""),
                   "event": "test", "event_data": {}, "source": "automation", "dry_run": True}
        results = await self.actions.run_all(automation.get("actions") or [], context)
        return {"conditions_met": all(c["met"] for c in conditions), "conditions": conditions,
                "when": self.preview(automation)["when"], "results": results}

    SKIPS_WRITTEN_EVERY_S = 60.0

    async def _skipped(self, automation_id: str, event: str) -> None:
        """It was triggered, but its conditions weren't met. One line for a whole stretch of those, with how often.

        "When an app opens" is triggered by every process Windows starts: that wrote 27,000 lines in five days, and
        the last real runs were nowhere to be seen between them (2.4.1)."""
        stretch = self._skips.get(automation_id)
        if stretch is None or stretch["event"] != event:
            at = now_iso()
            new = {"row": None, "event": event, "times": 1, "since": at, "last": at, "written": time.monotonic(),
                   "told": 1}
            self._skips[automation_id] = new                # before anything is awaited: events come in bunches
            if stretch is not None:
                await self._write_skips(stretch)
            await self.db.execute(
                "INSERT INTO automation_runs (automation_id, ts, status, detail) VALUES (?,?,?,?)",
                (automation_id, at, "skipped", dumps({"reason": "conditions not met", "event": event})))
            new["row"] = await self.db.fetch_value(
                "SELECT MAX(id) FROM automation_runs WHERE automation_id = ? AND ts = ? AND status = 'skipped'",
                (automation_id, at))
            return
        stretch["times"] += 1
        stretch["last"] = now_iso()
        if time.monotonic() - stretch["written"] >= self.SKIPS_WRITTEN_EVERY_S:
            await self._write_skips(stretch)

    async def _write_skips(self, stretch: Dict[str, Any]) -> None:
        if stretch["row"] is None or stretch["times"] == stretch["told"]:
            return
        stretch["written"], stretch["told"] = time.monotonic(), stretch["times"]
        await self.db.execute(
            "UPDATE automation_runs SET ts = ?, detail = ? WHERE id = ?",
            (stretch["last"], dumps({"reason": "conditions not met", "event": stretch["event"],
                                     "times": stretch["times"], "since": stretch["since"]}), stretch["row"]))

    async def _end_skips(self, automation_id: str) -> None:
        stretch = self._skips.pop(automation_id, None)
        if stretch is not None:
            await self._write_skips(stretch)

    async def _fold_skips(self) -> int:
        """The lines written one by one before 2.4.1: each kind becomes one line that says how often, and since when."""
        groups = await self.db.fetch_all(
            "SELECT automation_id, detail, COUNT(*) AS n, MIN(ts) AS since, MAX(id) AS last FROM automation_runs"
            " WHERE status = 'skipped' AND detail NOT LIKE '%\"times\"%' GROUP BY automation_id, detail HAVING n > 20")
        folded = 0
        for group in groups:
            detail = loads(group["detail"], {}) or {}
            detail.update(times=group["n"], since=group["since"])
            folded += await self.db.execute(
                "DELETE FROM automation_runs WHERE status = 'skipped' AND automation_id = ? AND detail = ? AND id != ?",
                (group["automation_id"], group["detail"], group["last"]))
            await self.db.execute("UPDATE automation_runs SET detail = ? WHERE id = ?", (dumps(detail), group["last"]))
        if folded:
            logger.info("folded %s lines about skipped automation runs into %s", folded, len(groups))
        return folded

    async def _record_run(self, automation_id: str, status: str, detail: Dict[str, Any]) -> None:
        await self._end_skips(automation_id)
        await self.db.execute(
            "INSERT INTO automation_runs (automation_id, ts, status, detail) VALUES (?,?,?,?)",
            (automation_id, now_iso(), status, dumps(detail)),
        )

    # ==================================================================
    # CRUD
    # ==================================================================
    async def create(
        self,
        name: str,
        trigger: Dict[str, Any],
        actions: List[Dict[str, Any]],
        conditions: Optional[List[Dict[str, Any]]] = None,
        description: str = "",
        enabled: bool = True,
        cooldown: int = 0,
    ) -> Dict[str, Any]:
        if not actions:
            raise ValueError("An automation needs at least one action.")
        actions = _stamped(actions)
        automation_id = new_id("auto")
        await self.db.execute(
            "INSERT INTO automations (id, name, description, enabled, trigger, conditions, actions,"
            " created_at, cooldown) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                automation_id, name, description, 1 if enabled else 0,
                dumps(trigger), dumps(conditions or []), dumps(actions), now_iso(), cooldown,
            ),
        )
        await self.activity.record(f"Automation created: {name}", source="automations")
        return await self.get(automation_id)

    async def get(self, automation_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM automations WHERE id = ?", (automation_id,))
        return _decode(row) if row else {}

    async def list(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM automations ORDER BY created_at DESC")
        return [_decode(r) for r in rows]

    async def update(self, automation_id: str, **fields: Any) -> Dict[str, Any]:
        allowed = {"name", "description", "enabled", "trigger", "conditions", "actions", "cooldown"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return await self.get(automation_id)
        if isinstance(updates.get("actions"), list):
            updates["actions"] = _stamped(updates["actions"])
        for json_field in ("trigger", "conditions", "actions"):
            if json_field in updates:
                updates[json_field] = dumps(updates[json_field])
        if "enabled" in updates:
            updates["enabled"] = 1 if updates["enabled"] else 0
        assignments = ", ".join(f"{key} = ?" for key in updates)
        await self.db.execute(
            f"UPDATE automations SET {assignments} WHERE id = ?", (*updates.values(), automation_id)
        )
        return await self.get(automation_id)

    async def delete(self, automation_id: str) -> bool:
        return await self.db.execute("DELETE FROM automations WHERE id = ?", (automation_id,)) > 0

    async def runs(self, automation_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        if automation_id in self._skips:
            await self._write_skips(self._skips[automation_id])
        rows = await self.db.fetch_all(
            "SELECT * FROM automation_runs WHERE automation_id = ? ORDER BY id DESC LIMIT ?",
            (automation_id, limit),
        )
        for row in rows:
            row["detail"] = loads(row.get("detail"), {})
        return rows

    # ==================================================================
    @staticmethod
    def preview(automation: Dict[str, Any]) -> Dict[str, Any]:
        """Plain-English rendering shown before an automation is enabled."""
        trigger = automation.get("trigger", {})
        kind = trigger.get("kind", "event")
        if kind == "event":
            when = _EVENT_WORDS.get(trigger.get("event", ""), f"When the event '{trigger.get('event', '?')}' occurs")
        elif kind == "schedule":
            when = _cron_words(trigger.get("cron", ""))
        elif kind == "metric":
            when = f"When {trigger.get('metric', 'cpu')} goes {trigger.get('op', 'above')} {trigger.get('value')}"
        elif kind == "calendar_before":
            when = f"{trigger.get('minutes', 15)} minutes before a calendar event"
        elif kind == "mode_change":
            when = "When the active mode changes"
        elif kind == "phrase":
            said = " or ".join(f"“{p}”" for p in trigger.get("phrases") or [])
            when = f"When you say {said}" if said else "When you say its words"
        else:
            when = "Only when run manually"

        condition_text = [describe_condition(c) for c in automation.get("conditions") or []]

        return {
            "when": when,
            "conditions": condition_text,
            "actions": [describe_action(a) for a in automation.get("actions", [])],
            "summary": (
                f"{when}"
                + (f", and {' and '.join(condition_text)}" if condition_text else "")
                + ", then: "
                + "; ".join(describe_action(a) for a in automation.get("actions", []))
            ),
        }


# ---------------------------------------------------------------------------
def _decode(row: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(row)
    item["trigger"] = loads(item.get("trigger"), {})
    item["conditions"] = loads(item.get("conditions"), [])
    item["actions"] = loads(item.get("actions"), [])
    item["enabled"] = bool(item.get("enabled"))
    return item


def _flat(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every step that ran, steps inside If and sequence steps included."""
    out: List[Dict[str, Any]] = []
    for result in results or []:
        inner = result.get("results")
        if isinstance(inner, list):
            out.extend(_flat(inner))
        else:
            out.append(result)
    return out


def _status_of(results: List[Dict[str, Any]]) -> str:
    flat = _flat(results)
    if any(r.get("status") == "stopped" and r.get("approved") is False for r in flat):
        return "not_approved"
    if any(r.get("status") == "stopped" for r in flat):
        return "stopped"
    failures = [r for r in flat if r.get("status") == "error"]
    if failures and len(failures) == len(flat):
        return "failed"
    return "partial" if failures else "fired"


_EVENT_WORDS = {
    "app.launched": "When an app opens", "app.closed": "When an app closes", "app.crashed": "When an app crashes",
    "awareness.idle": "When you step away", "awareness.active": "When you come back",
    "awareness.first_today": "The first time you're at the PC each day",
    "gaming.started": "When you start a game", "gaming.ended": "When you stop playing",
    "network.offline": "When the internet drops", "network.online": "When the internet comes back",
    "file.changed": "When a file arrives in a watched folder", "task.completed": "When a task finishes",
    "task.failed": "When a task fails", "notification.new": "When a notification arrives",
}
_DAY_NAMES = ["Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays"]


def _cron_words(cron: str) -> str:
    """"0 8 * * 1-5" -> "Weekdays at 08:00"; anything fancier is shown as it is."""
    parts = (cron or "").split()
    if len(parts) != 5 or not parts[0].isdigit() or not parts[1].isdigit() or parts[2] != "*" or parts[3] != "*":
        return f"At the times “{cron}” (cron)"
    clock = f"{int(parts[1]):02d}:{int(parts[0]):02d}"
    days = parts[4]
    if days == "*":
        return f"Every day at {clock}"
    if days == "1-5":
        return f"Weekdays at {clock}"
    if days in ("0,6", "6,0"):
        return f"Weekends at {clock}"
    names = [_DAY_NAMES[int(d) % 7] for d in days.split(",") if d.isdigit()]
    return f"{', '.join(names) or days} at {clock}"


def _stamped(actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Set up from a phone (or another device): each step keeps that device's limits when it runs."""
    from ..security.context import device_key
    from ..security.device_permissions import stamp

    return stamp(actions, device_key())
