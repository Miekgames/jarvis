"""Reaching the owner when something big happens (2.0, personal assistant).

The owner's rules (2026-12-05):

  * a Discord DM -- a text -- for every big event: project work finished,
    failed or stuck, deploys, tests that broke, and big emails (mail_watch);
  * a Discord call only when it can't wait: an email that needs an answer
    today, or a project that broke while JARVIS was working on it;
  * no calls 22:00-08:00: texts go any time, calls wait for the morning;
  * a lockdown is a DM only (a lockdown stops calls).

It goes through JARVIS's own Discord bot, never the owner's account. Each
reach-out is audited and listed in the Assist panel, and it can be switched
off (texts and calls) or calls alone switched off, from the panel or by
voice. While it is on, the Discord bridge leaves these notifications to it,
so nothing arrives twice.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from ..core.events import Events, bus
from ..core.util import truncate

logger = logging.getLogger("jarvis.reach_out")

SETTING = "reach_out"
DEFAULTS: Dict[str, Any] = {"enabled": True, "calls": True, "quiet_from": 22, "quiet_to": 8}
WORK_TYPES = {"project", "research", "deep_research", "long_research", "agent"}
URGENT_TYPES = {"project"}                  # "a project that broke while JARVIS was working on it"
CALL_GAP_SECONDS = 30 * 60                  # one call per half hour at most; the rest are texts
BATCH_SECONDS = 45                          # finished work arriving together goes out as one text
WAITING_SECONDS = 10 * 60                   # a job waiting this long for the owner's OK is "stuck"
REPEAT_SECONDS = 6 * 3600                   # the same thing isn't sent twice in this time
STALE_CALL_HOURS = 18                       # a call held for the morning is dropped after this
LOCKDOWN_TITLE = "🛡️ JARVIS is locked down"


def quiet_at(now: datetime, start: int, end: int) -> bool:
    """Inside quiet hours [start, end), which may run over midnight (22 -> 8)."""
    hour = now.hour
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def _clock(hour: int) -> str:
    return f"{int(hour) % 24:02d}:00"


class ReachOut:
    def __init__(self, services: Dict[str, Any], settings_store, audit=None, activity=None,
                 now: Optional[Callable[[], datetime]] = None) -> None:
        self.services = services
        self.settings_store = settings_store
        self.audit = audit
        self.activity = activity
        self._now = now or (lambda: datetime.now().astimezone())
        self.recent: List[Dict[str, Any]] = []      # this run only: what was sent (for the panel)
        self.last_call = 0.0
        self._said: Dict[str, float] = {}
        self._batch: List[str] = []
        self._flush: Optional[asyncio.Task] = None
        self._waiting: Dict[str, asyncio.Task] = {}
        self._loop_task: Optional[asyncio.Task] = None
        self._unsubscribe: List[Callable[[], None]] = []
        self._autonomy_said = ""

    # -- lifecycle --------------------------------------------------------------------
    async def start(self) -> None:
        if self._unsubscribe:
            return
        for pattern, handler in ((Events.TASK_COMPLETED, self._on_task_done),
                                 (Events.TASK_FAILED, self._on_task_failed),
                                 ("autonomy.progress", self._on_autonomy),
                                 ("deploy.result", self._on_deploy),
                                 (Events.CONFIRMATION_REQUESTED, self._on_asked),
                                 (Events.CONFIRMATION_RESOLVED, self._on_answered),
                                 (Events.NOTIFICATION, self._on_notification)):
            self._unsubscribe.append(bus.subscribe(pattern, handler))
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._morning_loop(), name="reach-out")

    async def stop(self) -> None:
        for off in self._unsubscribe:
            try:
                off()
            except Exception:
                pass
        self._unsubscribe = []
        for task in [self._loop_task, self._flush, *self._waiting.values()]:
            if task is not None and not task.done():
                task.cancel()
        self._loop_task, self._flush = None, None
        self._waiting.clear()

    # -- settings -----------------------------------------------------------------------
    async def config(self) -> Dict[str, Any]:
        stored = await self.settings_store.get(SETTING, {}) or {}
        out = {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}
        out["pending_calls"] = list(stored.get("pending_calls") or [])
        return out

    async def change(self, enabled: Optional[bool] = None, calls: Optional[bool] = None) -> Dict[str, Any]:
        updates: Dict[str, Any] = {}
        if enabled is not None:
            updates["enabled"] = bool(enabled)
        if calls is not None:
            updates["calls"] = bool(calls)
        if updates:
            await self.settings_store.patch(SETTING, updates, actor="user")
            await self._audit("reach_out.settings", "changed", updates)
        return await self.status()

    async def status(self) -> Dict[str, Any]:
        config = await self.config()
        discord = await self._discord_state()
        now = self._now()
        return {
            "enabled": config["enabled"], "calls": config["calls"],
            "quiet": f"{_clock(config['quiet_from'])}–{_clock(config['quiet_to'])}",
            "quiet_now": quiet_at(now, config["quiet_from"], config["quiet_to"]),
            "discord": discord,
            "held_calls": len(config["pending_calls"]),
            "last_call_at": (datetime.fromtimestamp(self.last_call).astimezone().isoformat()
                             if self.last_call else ""),
            "recent": list(reversed(self.recent[-15:])),
        }

    async def _discord_state(self) -> Dict[str, Any]:
        bridge = self.services.get("discord")
        if bridge is None:
            return {"ready": False, "why": "Discord isn't set up in JARVIS."}
        client = getattr(bridge, "client", None)
        if client is None or client.is_closed():
            return {"ready": False, "why": "JARVIS's Discord bot isn't connected."}
        try:
            owners = (await bridge.config()).get("owners") or []
        except Exception:
            owners = []
        if not owners:
            return {"ready": False, "why": "No Discord account is paired yet: say “pair Discord”."}
        return {"ready": True, "why": ""}

    # -- what the Discord bridge leaves to this -------------------------------------------
    async def claims(self, data: Dict[str, Any]) -> bool:
        """True when this sends its own text for that notification (so the bridge doesn't)."""
        try:
            if not (await self.config())["enabled"]:
                return False
        except Exception:
            return False
        source = str(data.get("source") or "")
        title = str(data.get("title") or "")
        if source in ("project", "deploy", "mail"):
            return True
        if source == "research" and title.startswith("Research finished"):
            return True
        if source == "guardian" and title.startswith(LOCKDOWN_TITLE):
            return True
        if source == "tasks" and (title.startswith("Task failed:") or title.startswith("Task finished:")):
            task_id = ((data.get("action") or {}).get("task_id")) or ""
            engine = self.services.get("tasks")
            if task_id and engine is not None:
                try:
                    return (await engine.get(task_id)).get("type") in WORK_TYPES
                except Exception:
                    return False
        return False

    # -- telling ------------------------------------------------------------------------------
    async def tell(self, text: str, urgent: bool = False, say: str = "", key: str = "",
                   what: str = "") -> Dict[str, Any]:
        """A Discord text now, and a call when it's urgent (or held for the morning).

        `what` is the line kept in the panel and the audit log: no email subjects or
        senders there, only what kind of thing it was."""
        config = await self.config()
        what = what or truncate(text.splitlines()[0] if text else "", 120)
        if not config["enabled"]:
            return {"texted": 0, "call": "", "why": "Reaching you is switched off."}
        if key:
            if time.time() - self._said.get(key, 0) < REPEAT_SECONDS:
                return {"texted": 0, "call": "", "why": "Already sent."}
            self._said[key] = time.time()
        texted = await self._dm(text)
        call = ""
        if urgent:
            call = await self._maybe_call(config, say or text)
        entry = {"at": self._now().isoformat(timespec="seconds"), "what": what, "texted": texted > 0,
                 "urgent": bool(urgent), "call": call}
        self.recent.append(entry)
        del self.recent[:-40]
        await self._audit("reach_out.text" if not call.startswith("called") else "reach_out.call", what,
                          {"texted": texted, "call": call, "urgent": bool(urgent)})
        return {"texted": texted, "call": call}

    def later(self, text: str) -> None:
        """A text that can wait a moment: what finishes together goes out as one."""
        self._batch.append(text)
        if self._flush is None or self._flush.done():
            self._flush = asyncio.ensure_future(self._send_batch())

    async def _send_batch(self) -> None:
        await asyncio.sleep(BATCH_SECONDS)
        items, self._batch = self._batch, []
        if not items:
            return
        if len(items) == 1:
            await self.tell(items[0])
        else:
            await self.tell("\n\n".join(items), what=f"{len(items)} updates in one text")

    async def _maybe_call(self, config: Dict[str, Any], say: str) -> str:
        if not config["calls"]:
            return "not called: calls are switched off"
        guardian = self.services.get("guardian")
        if guardian is not None and getattr(guardian, "locked", False):
            return "not called: JARVIS is locked down"
        if quiet_at(self._now(), config["quiet_from"], config["quiet_to"]):
            held = config["pending_calls"][-9:] + [{"say": truncate(say, 300),
                                                    "at": self._now().isoformat(timespec="seconds")}]
            await self.settings_store.patch(SETTING, {"pending_calls": held}, actor="jarvis")
            return f"held for {_clock(config['quiet_to'])} (quiet hours)"
        if time.time() - self.last_call < CALL_GAP_SECONDS:
            return "not called: there was a call less than 30 minutes ago"
        return await self._call(say)

    async def _call(self, say: str) -> str:
        bridge = self.services.get("discord")
        calls = getattr(bridge, "calls", None)
        if calls is None:
            return "not called: Discord isn't set up"
        try:
            said = await calls.call(say=say)
        except Exception as exc:
            return f"not called: {exc}"
        self.last_call = time.time()
        return f"called ({truncate(str(said or ''), 120)})"

    async def _dm(self, text: str) -> int:
        bridge = self.services.get("discord")
        if bridge is None or not hasattr(bridge, "dm_owners"):
            return 0
        try:
            return int(await bridge.dm_owners(text) or 0)
        except Exception:
            logger.info("couldn't text the owner on Discord", exc_info=True)
            return 0

    async def _audit(self, event: str, subject: str, detail: Dict[str, Any]) -> None:
        if self.audit is not None:
            try:
                await self.audit.record(event, subject=subject, detail=detail)
            except Exception:
                logger.debug("couldn't audit a reach-out", exc_info=True)

    # -- calls held overnight ------------------------------------------------------------
    async def _morning_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(60)
                await self.morning_calls()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("reach-out loop", exc_info=True)

    async def morning_calls(self) -> str:
        """Once quiet hours end, one call for everything held overnight."""
        config = await self.config()
        held = config["pending_calls"]
        if not held or quiet_at(self._now(), config["quiet_from"], config["quiet_to"]):
            return ""
        await self.settings_store.patch(SETTING, {"pending_calls": []}, actor="jarvis")
        fresh = []
        for item in held:
            try:
                at = datetime.fromisoformat(item.get("at", ""))
                if self._now() - at <= timedelta(hours=STALE_CALL_HOURS):
                    fresh.append(item)
            except ValueError:
                continue
        if not fresh or not config["enabled"] or not config["calls"]:
            return ""
        say = ("Good morning. Overnight: " if len(fresh) > 1 else "Good morning. ") + " Also: ".join(
            i.get("say", "") for i in fresh[-3:])
        result = await self._call(say + " I texted you the details then.")
        self.recent.append({"at": self._now().isoformat(timespec="seconds"),
                            "what": f"Morning call for {len(fresh)} thing{'s' if len(fresh) != 1 else ''} held overnight",
                            "texted": False, "urgent": True, "call": result, "call_only": True})
        await self._audit("reach_out.call", "held overnight", {"count": len(fresh), "call": result})
        return result

    # -- events -------------------------------------------------------------------------
    async def _on_task_done(self, event) -> None:
        record = event.data or {}
        if record.get("type") not in WORK_TYPES:
            return
        params = record.get("params") or {}
        if params.get("goal_id") or params.get("milestone_id"):
            return                                          # a goal's step: the goal reports
        name = truncate(record.get("name") or "a job", 80)
        result = record.get("result") if isinstance(record.get("result"), dict) else {}
        if record.get("type") == "project":
            if result.get("engine") == "none":
                await self.tell(f"⚠️ **Project stuck: {name}**\nIt couldn't be done: "
                                f"{truncate(result.get('reason') or 'no reason given', 300)}",
                                key=f"task:{record.get('id')}", what=f"Project stuck: {name}")
                return
            if result.get("engine") == "package" and result.get("ok") is False:
                await self.tell(f"⚠️ **Couldn't package: {name}**\n{truncate(' '.join((result.get('report') or '').split()), 300)}",
                                key=f"task:{record.get('id')}", what=f"Couldn't package: {name}")
                return
            checked = result.get("autofix") or {}
            if checked.get("status") == "not_fixed":
                from .autofix import report as fix_report

                folder = (result.get("folder") or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or name
                await self.tell(f"🧪 **Tests broke: {name}**\n{truncate(fix_report(folder, checked), 700)}",
                                urgent=True, key=f"task:{record.get('id')}", what=f"Tests broke: {name}",
                                say=f"The tests on {folder} broke while I was working on it, and I couldn't fix "
                                    "them in three tries. I've texted you the details.")
                return
            report = truncate(" ".join((result.get("report") or "").split()), 280)
            self.later(f"✅ **Project done: {name}**" + (f"\n{report}" if report else ""))
            return
        self.later(f"✅ **Finished: {name}**")

    async def _on_task_failed(self, event) -> None:
        record = event.data or {}
        kind = record.get("type")
        if kind not in WORK_TYPES:
            return
        name = truncate(record.get("name") or "a job", 80)
        error = truncate(" ".join(str(record.get("error") or "no reason given").split()), 300)
        urgent = kind in URGENT_TYPES
        await self.tell(f"❌ **Failed: {name}**\n{error}", urgent=urgent, key=f"task:{record.get('id')}",
                        what=f"Failed: {name}",
                        say=f"Your project, {name}, broke while I was working on it. {error[:160]} "
                            "I've texted you the details.")

    async def _on_autonomy(self, event) -> None:
        data = event.data or {}
        if data.get("kind") != "phase" or not str(data.get("message") or "").startswith("finished"):
            return
        phase = data.get("phase")
        marker = f"{phase}:{data.get('elapsed_minutes')}:{data.get('jobs_done')}"
        if marker == self._autonomy_said:
            return
        self._autonomy_said = marker
        done, total, held = data.get("jobs_done", 0), data.get("jobs_total", 0), data.get("held_count", 0)
        tail = f"{done} of {total} jobs done" + (f", {held} held for you" if held else "")
        if phase == "done":
            self.later(f"✅ **Unattended work finished**: {tail}. Say “what did you do” for the report.")
        elif phase == "failed":
            await self.tell(f"❌ **Unattended work failed**: {tail}. The report says where it stopped.",
                            urgent=True, what="Unattended work failed",
                            say="The unattended work I was doing for you failed part-way. I've texted you the details.")
        # "stopped" is the owner's own doing (or a lockdown, which texts on its own)

    async def _on_deploy(self, event) -> None:
        data = event.data or {}
        text = str(data.get("text") or "")
        if text:
            await self.tell(text, key=f"deploy:{hash(text)}",
                            what=f"Deploy: {truncate(str(data.get('name') or ''), 60)}"
                                 + ("" if data.get("ok", True) else " (didn't work)"))

    async def _on_asked(self, event) -> None:
        data = event.data or {}
        if (data.get("detail") or {}).get("approve_on") == "discord" or str(data.get("source") or "").startswith("discord"):
            return                                          # already asked there
        task_id = data.get("task_id")
        if not task_id or not data.get("id"):
            return
        engine = self.services.get("tasks")
        try:
            record = await engine.get(task_id) if engine is not None else {}
        except Exception:
            record = {}
        if record.get("type") not in WORK_TYPES:
            return
        self._waiting[data["id"]] = asyncio.ensure_future(self._still_waiting(data, record))

    async def _still_waiting(self, data: Dict[str, Any], record: Dict[str, Any]) -> None:
        try:
            await asyncio.sleep(WAITING_SECONDS)
        except asyncio.CancelledError:
            return
        self._waiting.pop(data.get("id"), None)
        name = truncate(record.get("name") or "A job", 80)
        await self.tell(f"⏸️ **Waiting for you: {name}**\nIt needs your OK to "
                        f"{truncate(data.get('summary') or 'go on', 200)}. Answer on the JARVIS screen.",
                        key=f"wait:{data.get('id')}", what=f"Waiting for your OK: {name}")

    async def _on_answered(self, event) -> None:
        task = self._waiting.pop((event.data or {}).get("id"), None)
        if task is not None:
            task.cancel()

    async def _on_notification(self, event) -> None:
        data = event.data or {}
        if data.get("source") == "guardian" and str(data.get("title") or "").startswith(LOCKDOWN_TITLE):
            # A text only: a lockdown stops calls.
            await self.tell(f"{data.get('title')}\n{data.get('body') or ''}".strip(),
                            key=f"lockdown:{data.get('id') or data.get('body')}", what="JARVIS locked down")
