"""Tools for JARVIS's own machinery: tasks, schedules, automations, memory,
notifications, modes and sleep."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from ...automations.actions import describe_action
from ...core.permissions import Risk
from ...core.util import iso, parse_iso, utcnow
from ...tasks.handlers import catalogue
from ...voice.wake_phrase import is_wake_phrase
from ..plainly import listed
from .registry import ToolRegistry, fail, ok


# "Activate sleep mode" used to reach set_mode("sleep"), which only switched a quiet profile: JARVIS said it was
# asleep and the screen stayed on. These go straight to sleep_mode -- the same presence.sleep() as the button.
_SLEEP = re.compile(r"(?:please\s+)?(?:(?:activate|start|turn\s+on|switch\s+on|enable|enter|engage|go\s+(?:in)?to|"
                    r"switch\s+to|put\s+(?:yourself|jarvis)\s+in(?:to)?)\s+)?(?:the\s+)?sleep\s+mode(?:\s+on)?"
                    # "activate sleep." (the owner, 2026-12-23)
                    r"(?:\s+(?:now|please))?|(?:activate|enable|engage)\s+sleep"
                    r"(?:\s+(?:now|please))?|(?:you\s+can\s+)?(?:go\s+(?:to\s+)?)?sleep(?:\s+(?:now|please))?|"
                    r"time\s+(?:to|for\s+you\s+to)\s+sleep|(?:go\s+)?night\s+night", re.I)
_WAKE = re.compile(r"(?:please\s+)?(?:wake\s+up|wake|(?:turn\s+off|switch\s+off|stop|end|exit|leave|quit|"
                   r"deactivate|disable|cancel)\s+(?:the\s+)?sleep(?:\s+mode)?|sleep\s+mode\s+off)"
                   r"(?:\s+(?:now|please))?", re.I)


def _next_time(schedule: Dict[str, Any]) -> str:
    """When a schedule next runs, as it's said: "tomorrow at 9 AM"."""
    from ...services.reminders import _local, _when_said

    if not schedule.get("enabled"):
        return "switched off"
    at = _local(schedule.get("next_run"))
    return _when_said(at) if at else "no further times"


def sleep_said(message: str):
    """("sleep_mode", {"action": "sleep" | "wake"}) for "activate sleep mode", "go to sleep", "wake up"..."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("\u2019", "'").split())
    if is_wake_phrase(said):                              # "wake up, Jarvis"
        return "sleep_mode", {"action": "wake"}
    said = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    if _WAKE.fullmatch(said):
        return "sleep_mode", {"action": "wake"}
    if _SLEEP.fullmatch(said):
        return "sleep_mode", {"action": "sleep"}
    return None


def register(registry: ToolRegistry) -> None:

    # ==================================================================
    # background tasks
    # ==================================================================
    @registry.add(
        "create_task",
        "Queue long-running work as a background task so it survives page reloads and keeps going while "
        "the user does other things. Use this for research, multi-step preparation, bulk file work and "
        "anything that will take more than a few seconds.\n\nAvailable task types:\n" + catalogue(),
        {"type": "object", "properties": {
            "name": {"type": "string", "description": "Short human-readable name shown in the task list"},
            "type": {"type": "string", "description": "One of the task types listed above"},
            "params": {"type": "object", "description": "Parameters for that task type"},
            "priority": {"type": "string", "enum": ["critical", "high", "normal", "low", "background"]},
            "description": {"type": "string"},
        }, "required": ["name", "type"]},
        permission="tasks.create",
        category="tasks",
    )
    async def create_task(ctx, name: str, type: str, params: Optional[Dict[str, Any]] = None,
                          priority: str = "normal", description: str = ""):
        engine = ctx.get("tasks")
        try:
            record = await engine.create(
                name=name, task_type=type, params=params or {}, description=description,
                priority=priority, conversation_id=ctx.get("conversation_id"),
            )
        except ValueError as exc:
            return fail(str(exc))
        return ok(
            {"task_id": record["id"], "name": record["name"], "status": record["status"]},
            f"Started background task '{name}' (id {record['id']}). It will keep running "
            f"and I'll report when it finishes.",
        )

    @registry.add(
        "list_tasks",
        "List background tasks and their live status, progress and current step.",
        {"type": "object", "properties": {
            "active_only": {"type": "boolean", "description": "Only queued/running/paused (default true)"},
            "limit": {"type": "integer"},
        }},
        permission="tasks.create",
        category="tasks",
    )
    async def list_tasks(ctx, active_only: bool = True, limit: int = 20):
        tasks = await ctx.get("tasks").list(active_only=active_only, limit=min(limit, 50))
        if not tasks:
            return ok({"tasks": []}, "No tasks are running." if active_only else "No tasks recorded.")
        return ok(
            {"tasks": [
                {"id": t["id"], "name": t["name"], "type": t["type"], "status": t["status"],
                 "progress": round(t["progress"] * 100), "current_step": t["current_step"],
                 "eta": t["eta"], "error": t["error"]}
                for t in tasks
            ]},
            f"{len(tasks)} task(s).",
        )

    @registry.add(
        "task_detail",
        "Get the full state and recent log of one background task, including its result if finished.",
        {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]},
        permission="tasks.create",
        category="tasks",
    )
    async def task_detail(ctx, task_id: str):
        engine = ctx.get("tasks")
        record = await engine.get(task_id)
        if not record:
            return fail(f"No task with id '{task_id}'.")
        logs = await engine.logs(task_id, limit=40)
        return ok({
            "task": {k: v for k, v in record.items() if k not in ("checkpoint", "params")},
            "result": record.get("result"),
            "logs": [{"ts": l["ts"], "level": l["level"], "message": l["message"]} for l in logs[-25:]],
        })

    @registry.add(
        "control_task",
        "Pause, resume, cancel, retry or reprioritise a background task.",
        {"type": "object", "properties": {
            "task_id": {"type": "string"},
            "action": {"type": "string", "enum": ["pause", "resume", "cancel", "retry", "prioritise"]},
            "priority": {"type": "string", "enum": ["critical", "high", "normal", "low", "background"]},
        }, "required": ["task_id", "action"]},
        permission="tasks.create",
        category="tasks",
    )
    async def control_task(ctx, task_id: str, action: str, priority: str = "normal"):
        engine = ctx.get("tasks")
        try:
            if action == "pause":
                record = await engine.pause(task_id)
            elif action == "resume":
                record = await engine.resume(task_id)
            elif action == "cancel":
                record = await engine.cancel(task_id)
            elif action == "retry":
                record = await engine.retry(task_id)
            elif action == "prioritise":
                record = await engine.prioritise(task_id, priority)
            else:
                return fail(f"Unknown action '{action}'.")
        except KeyError:
            return fail(f"No task with id '{task_id}'.")
        except (PermissionError, ValueError) as exc:
            return fail(str(exc))
        return ok({"task_id": task_id, "status": record.get("status")},
                  f"Task '{record.get('name')}' is now {record.get('status')}.")

    @registry.add(
        "stop_all_tasks",
        "Emergency stop: cancel every cancellable background task immediately.",
        {"type": "object", "properties": {}},
        permission="tasks.create",
        risk=Risk.HIGH,
        confirm_summary=lambda a: "Cancel every running background task right now?",
        category="tasks",
    )
    async def stop_all_tasks(ctx):
        result = await ctx.get("tasks").stop_all()
        return ok(result, f"Cancelled {result['count']} task(s)."
                          + (f" Could not cancel: {', '.join(result['skipped'])}." if result["skipped"] else ""))

    # ==================================================================
    # scheduling and reminders
    # ==================================================================
    @registry.add(
        "create_schedule",
        "Create a recurring or one-off schedule that runs an action. Use for 'every Monday at 8am give "
        "me my schedule', 'every night at 2am back up', 'every 30 minutes check X'.",
        {"type": "object", "properties": {
            "name": {"type": "string"},
            "kind": {"type": "string", "enum": ["once", "interval", "cron"]},
            "cron": {"type": "string", "description": "5-field cron, e.g. '0 8 * * 1' for Mondays at 08:00"},
            "interval_seconds": {"type": "integer"},
            "run_at": {"type": "string", "description": "ISO datetime or relative phrase, for kind='once'"},
            "action": {"type": "object", "description":
                       "What to do. Examples: {'kind':'notify','title':...,'body':...}, "
                       "{'kind':'create_task','type':'briefing','name':'Daily briefing'}, "
                       "{'kind':'ai','prompt':...,'speak':true}"},
        }, "required": ["name", "kind", "action"]},
        permission="automation.manage",
        category="scheduling",
    )
    async def create_schedule(ctx, name: str, kind: str, action: Dict[str, Any], cron: str = "",
                              interval_seconds: int = 0, run_at: str = ""):
        if kind == "once" and run_at:
            parsed = _parse_when(run_at)
            if parsed is None:
                return fail(f"Couldn't parse '{run_at}' as a time.")
            run_at = iso(parsed)
        try:
            record = await ctx.get("scheduler").create(
                name=name, action=action, kind=kind, cron=cron,
                interval_seconds=interval_seconds, run_at=run_at or None,
            )
        except ValueError as exc:
            return fail(str(exc))
        return ok(
            {"schedule_id": record["id"], "next_run": record["next_run"]},
            f"Schedule '{name}' created. Next run: {record['next_run'] or 'not scheduled'}.",
        )

    @registry.add(
        "list_schedules",
        "List scheduled jobs and reminders, soonest first.",
        {"type": "object", "properties": {"limit": {"type": "integer"}}},
        permission="tasks.create",
        category="scheduling",
    )
    async def list_schedules(ctx, limit: int = 20):
        schedules = await ctx.get("scheduler").list(limit=min(limit, 50))
        return ok({"schedules": [
            {"id": s["id"], "name": s["name"], "kind": s["kind"], "next_run": s["next_run"],
             "enabled": s["enabled"], "action": s["action"].get("kind")}
            for s in schedules
        ]}, listed("schedule", [f"{s['name']}: {_next_time(s)}" for s in schedules
                                # A timer that has already gone off isn't scheduled any more.
                                if s["enabled"] or s["next_run"] or s["kind"] in ("cron", "interval")],
                   empty="Nothing is scheduled."))

    @registry.add(
        "delete_schedule",
        "Delete a schedule or reminder.",
        {"type": "object", "properties": {"schedule_id": {"type": "string"}}, "required": ["schedule_id"]},
        permission="automation.manage",
        risk=Risk.HIGH,
        confirm_summary=lambda a: f"Delete schedule {a.get('schedule_id')}?",
        category="scheduling",
    )
    async def delete_schedule(ctx, schedule_id: str):
        deleted = await ctx.get("scheduler").delete(schedule_id)
        return ok({"deleted": deleted}, "Schedule deleted." if deleted else "No such schedule.")

    # ==================================================================
    # automations
    # ==================================================================
    @registry.add(
        "create_automation",
        "Create a TRIGGER -> CONDITIONS -> ACTIONS automation. Always describe it back to the user "
        "afterwards so they can see exactly what will happen.\n"
        "Triggers: {'kind':'event','event':'task.completed'|'notification.new'|'system.alert'|...}, "
        "{'kind':'metric','metric':'cpu','op':'above','value':90}, "
        "{'kind':'calendar_before','minutes':15}, {'kind':'mode_change'}, {'kind':'manual'}.\n"
        "Conditions: time_between, day_of_week, mode_is, metric_above, metric_below, field, not_sleeping.\n"
        "Actions: notify, speak, create_task, run_tool, ai, launch_app, set_mode, sleep, wake, webhook.",
        {"type": "object", "properties": {
            "name": {"type": "string"},
            "trigger": {"type": "object"},
            "actions": {"type": "array", "items": {"type": "object"}},
            "conditions": {"type": "array", "items": {"type": "object"}},
            "description": {"type": "string"},
            "enabled": {"type": "boolean"},
        }, "required": ["name", "trigger", "actions"]},
        permission="automation.manage",
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: (
            f"Create the automation '{a.get('name')}'? It will run: "
            + "; ".join(describe_action(x) for x in (a.get("actions") or []))
        ),
        category="automation",
    )
    async def create_automation(ctx, name: str, trigger: Dict[str, Any], actions: List[Dict[str, Any]],
                                conditions: Optional[List[Dict[str, Any]]] = None,
                                description: str = "", enabled: bool = True):
        engine = ctx.get("automations")
        try:
            record = await engine.create(
                name=name, trigger=trigger, actions=actions, conditions=conditions or [],
                description=description, enabled=enabled,
            )
        except ValueError as exc:
            return fail(str(exc))
        preview = engine.preview(record)
        return ok(
            {"automation_id": record["id"], "preview": preview, "enabled": record["enabled"]},
            f"Automation created. {preview['summary']}",
        )

    @registry.add(
        "list_automations",
        "List automations with what triggers them and what they do.",
        {"type": "object", "properties": {}},
        permission="automation.manage",
        category="automation",
    )
    async def list_automations(ctx):
        engine = ctx.get("automations")
        records = await engine.list()
        return ok({"automations": [
            {"id": a["id"], "name": a["name"], "enabled": a["enabled"],
             "fire_count": a["fire_count"], "last_fired": a["last_fired"],
             "summary": engine.preview(a)["summary"]}
            for a in records
        ]}, listed("automation", [f"{a['name']}{'' if a['enabled'] else ' (off)'}: {engine.preview(a)['summary']}"
                                  for a in records],
                   empty="You have no automations yet. Say one like “when I open Spotify, set the volume to 40”."))

    @registry.add(
        "control_automation",
        "Enable, disable, run, stop (while it's running), test (a dry run that does nothing) or delete "
        "an automation. `automation` is its id or its name.",
        {"type": "object", "properties": {
            "automation": {"type": "string", "description": "The automation's id or (part of) its name"},
            "action": {"type": "string", "enum": ["enable", "disable", "run", "stop", "test", "delete"]},
        }, "required": ["automation", "action"]},
        permission="automation.manage",
        risk=Risk.MEDIUM,
        risk_for=lambda ctx, a: (Risk.HIGH if a.get("action") == "delete"
                                 else Risk.LOW if a.get("action") in ("stop", "test", "disable") else None),
        confirm_summary=lambda a: f"{a.get('action', '').capitalize()} the automation “{a.get('automation')}”?",
        category="automation",
    )
    async def control_automation(ctx, automation: str = "", action: str = "", automation_id: str = ""):
        engine = ctx.get("automations")
        record = await _find_automation(engine, automation or automation_id)
        running = engine.live()
        if record is None and action == "stop" and len(running) == 1:
            record = await engine.get(running[0]["automation_id"])      # "stop that automation"
        if record is None:
            if action == "stop" and len(running) > 1:
                return fail("More than one automation is running: "
                            + ", ".join(f"“{r['name']}”" for r in running) + ". Which one?")
            return fail(f"I don't have an automation called “{automation or automation_id}”.")
        name = record["name"]
        if action == "enable":
            await engine.update(record["id"], enabled=True)
            return ok({"enabled": True}, f"“{name}” is on.")
        if action == "disable":
            await engine.update(record["id"], enabled=False)
            return ok({"enabled": False}, f"“{name}” is off.")
        if action == "stop":
            stopped = engine.stop_automation(record["id"])
            return ok({"stopped": stopped}, f"Stopped “{name}”." if stopped else f"“{name}” isn't running.")
        if action == "test":
            report = await engine.test(record)
            return ok(report, _test_words(name, report))
        if action == "run":
            result = await engine.run_manually(record["id"], wait=60)
            if result["status"] == "running":
                return ok(result, f"“{name}” is running; it's waiting on a step (maybe your OK). "
                                  "You can watch or stop it in Automations.")
            return ok(result, f"“{name}” {_RAN.get(result['status'], result['status'])}.")
        if action == "delete":
            deleted = await engine.delete(record["id"])
            return ok({"deleted": deleted}, f"Deleted “{name}”." if deleted else "It was already gone.")
        return fail(f"Unknown action '{action}'.")

    @registry.add(
        "automation_history",
        "What an automation did when it last ran, step by step (what each step did, which way each "
        "If went, what failed and why, whether it was stopped or not approved), and which automations "
        "are running right now. Use for 'why didn't my automation work', 'what did X do', 'is anything running'.",
        {"type": "object", "properties": {
            "automation": {"type": "string", "description": "Its id or name; empty for what's running now"},
            "runs": {"type": "integer", "description": "How many recent runs (default 3)"},
        }},
        permission="automation.manage",
        category="automation",
    )
    async def automation_history(ctx, automation: str = "", runs: int = 3):
        engine = ctx.get("automations")
        running = engine.live()
        if not automation:
            if not running:
                return ok({"running": []}, "No automation is running right now.")
            return ok({"running": running}, "Running now: " + "; ".join(
                f"“{r['name']}” ({r.get('step') or 'starting'})" for r in running))
        record = await _find_automation(engine, automation)
        if record is None:
            return fail(f"I don't have an automation called “{automation}”.")
        history = await engine.runs(record["id"], limit=max(1, min(int(runs or 3), 10)))
        if not history:
            return ok({"runs": []}, f"“{record['name']}” hasn't run yet.")
        lines = []
        for run in history:
            detail = run.get("detail") or {}
            head = f"{run['ts'][:16].replace('T', ' ')} UTC: {_RAN.get(run['status'], run['status'])}"
            if detail.get("reason"):
                head += f" ({detail['reason']})"
            steps = _trace(detail.get("results") or [])
            lines.append(head + ("\n" + "\n".join(steps) if steps else ""))
        return ok({"runs": history, "running": [r for r in running if r["automation_id"] == record["id"]]},
                  f"“{record['name']}”:\n" + "\n\n".join(lines))

    # ==================================================================
    # memory
    # ==================================================================
    @registry.add(
        "remember",
        "Store something durable about the user: a preference, a fact, a routine, a project detail. "
        "Only store things worth recalling in future conversations.",
        {"type": "object", "properties": {
            "value": {"type": "string", "description": "The fact, written so it makes sense on its own"},
            "category": {"type": "string",
                         "enum": ["preference", "project", "person", "command", "fact", "routine", "general"]},
            "key": {"type": "string", "description": "Optional short key; reusing one updates that memory"},
            "importance": {"type": "integer", "description": "1-5"},
            "lasts": {"type": "string",
                      "description": "Only for something true for a while ('I'm in Paris this week'): how long -- "
                                     "today, tomorrow, this week, next week, this month, or until YYYY-MM-DD. "
                                     "Empty for lasting facts."},
        }, "required": ["value"]},
        permission="memory.write",
        category="memory",
    )
    async def remember(ctx, value: str, category: str = "general", key: str = "", importance: int = 3,
                       lasts: str = ""):
        from ..learning import repeats
        from ..memory_care import candidates_for, compare, replaced_note, said_back, until_from

        memory = ctx.get("memory")
        expires = until_from(lasts) if lasts else None
        old = None
        try:
            if not key and await memory.enabled():
                # Something that makes an earlier memory untrue ("I moved to Denver") replaces
                # it -- the old one is kept in history and can be put back. Something already
                # remembered isn't kept twice; if it was only assumed, the owner just said it.
                before = await memory.list(limit=500)
                same = next((r for r in before if repeats(value, r["value"])), None)
                orchestrator = ctx.get("orchestrator")
                if same is None and orchestrator is not None:
                    async def ask(prompt: str) -> str:
                        return await orchestrator.ask(prompt, system="", purpose="fast", max_tokens=8,
                                                      temperature=0.0)

                    pool = [r for r in before if bool(r.get("expires_at")) == bool(expires)]
                    found, said_again = await compare(ask, {"value": value, "category": category},
                                                      candidates_for({"value": value, "category": category}, pool))
                    same, old = (found, None) if said_again else (None, found)
                if same is not None and not expires:
                    if not same.get("confirmed", True):
                        await memory.confirm([same["id"]])
                    return ok({"id": same["id"], "category": same["category"], "replaced": "", "until": ""},
                              f"I already had that: {said_back(same['value'])}.")
            record = await memory.remember(value, category, key, importance, source="jarvis", expires_at=expires)
        except PermissionError as exc:
            return fail(str(exc))
        old = record.get("replaced") or old
        if old is not None and not record.get("replaced"):
            await memory.replace(old["id"], record["id"])
        message = "Noted."
        if expires:
            message = f"Noted, until {parse_iso(expires).astimezone().strftime('%a %d %b')}."
        if old:
            message += " " + replaced_note(old, record)
        return ok({"id": record["id"], "category": record["category"], "replaced": (old or {}).get("id", ""),
                   "until": expires or ""}, message)

    @registry.add(
        "recall",
        "Search what you remember about the user.",
        {"type": "object", "properties": {
            "query": {"type": "string"},
            "category": {"type": "string"},
        }, "required": ["query"]},
        category="memory",
    )
    async def recall(ctx, query: str, category: str = ""):
        hits = await ctx.get("memory").search(query, limit=10, category=category or None)
        if not hits:
            return ok({"memories": []}, "Nothing stored about that.")
        return ok({"memories": [
            {"id": h["id"], "category": h["category"], "key": h["key"], "value": h["value"]} for h in hits
        ]})

    @registry.add(
        "forget",
        "Delete a stored memory by id.",
        {"type": "object", "properties": {"memory_id": {"type": "string"}}, "required": ["memory_id"]},
        permission="memory.write",
        risk=Risk.HIGH,                # permanent: asks
        confirm_summary=lambda a: f"Permanently delete memory {a.get('memory_id')}?",
        category="memory",
    )
    async def forget(ctx, memory_id: str):
        deleted = await ctx.get("memory").forget(memory_id)
        return ok({"deleted": deleted}, "Forgotten." if deleted else "No such memory.")

    # ==================================================================
    # notifications, modes, presence
    # ==================================================================
    @registry.add(
        "notify",
        "Post a notification to the notification centre.",
        {"type": "object", "properties": {
            "title": {"type": "string"},
            "body": {"type": "string"},
            "priority": {"type": "string", "enum": ["low", "normal", "high", "critical"]},
        }, "required": ["title"]},
        category="notifications",
    )
    async def notify(ctx, title: str, body: str = "", priority: str = "normal"):
        record = await ctx.get("notifications").create(title, body, priority, source="jarvis")
        return ok({"id": record["id"]}, "Notification posted.")

    @registry.add(
        "check_notifications",
        "Read JARVIS's OWN alerts -- the ones this assistant raised itself about tasks, "
        "schedules, disk space and the like. NOT the notifications other applications "
        "sent to this computer: those are desktop_notifications. Use when asked about "
        "'your alerts' or 'what JARVIS flagged'.",
        {"type": "object", "properties": {"summarise": {"type": "boolean"}}},
        category="notifications",
    )
    async def check_notifications(ctx, summarise: bool = True):
        service = ctx.get("notifications")
        if summarise:
            summary = await service.summarise(ctx.get("orchestrator"))
            return ok(summary, summary["summary"])
        items = await service.list(limit=20)
        return ok({"notifications": items}, listed("notification", [i.get("title") or i.get("body") for i in items],
                                                   empty="No notifications waiting."))

    @registry.add(
        "set_mode",
        "Switch JARVIS into a mode: normal, focus, work, gaming, study, meeting, away, developer, "
        "privacy or sleep. Each mode changes notifications, voice and AI routing.",
        {"type": "object", "properties": {"mode": {"type": "string"}}, "required": ["mode"]},
        category="modes",
    )
    async def set_mode(ctx, mode: str):
        wanted = re.sub(r"\s+mode$", "", mode.lower().strip())
        if wanted == "sleep":
            # The real sleep -- the button's own presence.sleep() -- not just a quiet profile.
            result = await ctx.get("presence").sleep(reason="voice")
            return ok(result, result["message"])
        if wanted in ("study", "show") and ctx.get("study") is not None:
            # The real ones (2.5): the timer, the quiet screen, what's private put away.
            from .screen_mode_tools import screen_mode_said

            tool, arguments = screen_mode_said(f"{wanted} mode") or ("", {})
            return await registry.dispatch(tool, arguments)
        if wanted in ("christmas", "xmas"):
            return await registry.dispatch("christmas_mode", {"on": True})
        if wanted in ("camera", "ultron"):
            return fail(f"{wanted.title()} mode has its own switch: call {wanted}_mode with on true"
                        + (" (it asks the owner first)." if wanted == "ultron" else "."))
        try:
            record = await ctx.get("modes").activate(wanted)
        except KeyError as exc:
            available = [m["key"] for m in await ctx.get("modes").list()]
            return fail(f"{exc} Available modes: {', '.join(available)}.")
        said = f"{record['name']} mode active. {(record.get('config') or {}).get('description', '')}"
        if record.get("key") == "gaming" and ctx.get("gaming_mode") is not None:
            from ...services.gaming_mode import line as _card_line   # 3.0: the graphics card goes to the game
            said = f"{said} {_card_line(await ctx.get('gaming_mode').begin())}".strip()
        return ok({"mode": record["key"]}, said)

    @registry.add(
        "sleep_mode",
        "Put JARVIS to sleep (the monitor turns off and the PC stays on; any key or mouse move wakes it; "
        "background services keep running) or wake it up again.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["sleep", "wake", "status"]}
        }, "required": ["action"]},
        category="modes",
    )
    async def sleep_mode(ctx, action: str):
        presence = ctx.get("presence")
        if action == "sleep":
            result = await presence.sleep(reason="voice")
            return ok(result, result["message"])
        if action == "wake":
            result = await presence.wake(reason="voice")
            return ok(result, result["message"])
        return ok(await presence.status())

    # ==================================================================
    # command history / activity
    # ==================================================================
    @registry.add(
        "recent_activity",
        "Read JARVIS's own activity log -- what it has been doing recently.",
        {"type": "object", "properties": {
            "limit": {"type": "integer"},
            "level": {"type": "string", "enum": ["info", "warn", "error"]},
            "search": {"type": "string"},
        }},
        category="system",
    )
    async def recent_activity(ctx, limit: int = 25, level: str = "", search: str = ""):
        entries = await ctx.get("activity").recent(
            limit=min(limit, 100), level=level or None, search=search or None
        )
        return ok({"activity": [
            {"ts": e["ts"], "level": e["level"], "source": e["source"], "message": e["message"]}
            for e in entries
        ]}, f"{len(entries)} entries.")


# ---------------------------------------------------------------------------
def _parse_when(text: str) -> Optional[datetime]:
    """Accept ISO datetimes and the relative phrasing people actually use."""
    import re

    text = (text or "").strip().lower()
    if not text:
        return None

    parsed = parse_iso(text)
    if parsed:
        return parsed

    now = utcnow().astimezone()

    match = re.match(r"in\s+(\d+(?:\.\d+)?)\s*(second|sec|minute|min|hour|hr|day|week)s?", text)
    if match:
        amount = float(match.group(1))
        unit = match.group(2)
        seconds = {
            "second": 1, "sec": 1, "minute": 60, "min": 60,
            "hour": 3600, "hr": 3600, "day": 86400, "week": 604800,
        }[unit]
        return now + timedelta(seconds=amount * seconds)

    time_match = re.search(r"(\d{1,2})[:.](\d{2})\s*(am|pm)?|(\d{1,2})\s*(am|pm)", text)
    if time_match:
        if time_match.group(1):
            hour, minute = int(time_match.group(1)), int(time_match.group(2))
            meridiem = time_match.group(3)
        else:
            hour, minute = int(time_match.group(4)), 0
            meridiem = time_match.group(5)
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0

        target = now.replace(hour=min(hour, 23), minute=min(minute, 59), second=0, microsecond=0)
        if "tomorrow" in text:
            target += timedelta(days=1)
        elif target <= now:
            target += timedelta(days=1)
        return target

    if "tomorrow" in text:
        return (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    if "tonight" in text:
        return now.replace(hour=20, minute=0, second=0, microsecond=0)

    return None


_RAN = {"fired": "ran", "partial": "ran, but some steps failed", "failed": "failed", "stopped": "was stopped",
        "not_approved": "stopped because it wasn't approved", "skipped": "was skipped (its conditions weren't met)"}
_MARK = {"ok": "✓", "error": "✗", "stopped": "■", "dry": "·"}


async def _find_automation(engine, wanted: str) -> Optional[Dict[str, Any]]:
    """By id, then by name (exact, then the only one containing the words)."""
    wanted = (wanted or "").strip()
    if not wanted:
        return None
    record = await engine.get(wanted)
    if record:
        return record
    everything = await engine.list()
    low = wanted.lower().removesuffix(" automation").strip() if hasattr(str, "removesuffix") else wanted.lower()
    exact = [a for a in everything if a["name"].lower() == low]
    if exact:
        return exact[0]
    partial = [a for a in everything if low in a["name"].lower()]
    return partial[0] if len(partial) == 1 else None


def _trace(results: List[Dict[str, Any]], depth: int = 0) -> List[str]:
    lines = []
    for result in results:
        mark = _MARK.get(result.get("status", ""), "?")
        text = result.get("says") or result.get("kind", "?")
        if result.get("kind") == "if":
            text = f"{text} → went the “{'if' if result.get('branch') == 'then' else 'otherwise'}” way"
        if result.get("status") in ("error", "stopped") and result.get("message"):
            text += f" — {result['message']}"
        lines.append(f"{'  ' * depth}{mark} {text}")
        if isinstance(result.get("results"), list):
            lines.extend(_trace(result["results"], depth + 1))
    return lines


def _test_words(name: str, report: Dict[str, Any]) -> str:
    lines = [f"Test run of “{name}” (nothing was done): {report['when']}."]
    if report["conditions"]:
        lines.append(("Its conditions are met right now: " if report["conditions_met"]
                      else "Its conditions are NOT met right now, so it wouldn't run: ")
                     + "; ".join(f"{c['says']} ({'yes' if c['met'] else 'no'})" for c in report["conditions"]))
    lines.extend(_trace(report["results"]))
    return "\n".join(lines)
