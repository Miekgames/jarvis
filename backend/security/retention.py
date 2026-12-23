"""How long JARVIS keeps its own records (2.0 security: configurable data retention).

The owner's own things -- chats, memory, notes, reminders, research -- are kept until the owner
says otherwise. JARVIS's bookkeeping (the activity log, finished tasks, read notifications, reply
timings, answered approvals, agent and automation runs, remote-control sessions, Guardian events
and the audit log) builds up for ever unless something tidies it.

Tidying is OFF until the owner turns it on, because turning it on deletes whatever is already
older than the limits. The Security Center shows exactly how much would go before it is switched
on, and switching it on (or shortening a limit while it is on) asks first. Once on, it runs once a
day from the reliability check, and only after that day's checked backup exists -- so whatever it
removes is still in the backups for another 14 days.

The audit log and Guardian events can never be kept for less than 90 days. Every run writes what it
removed to the audit log. Conversations are kept for ever unless the owner sets a limit.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from ..core.util import now_iso, parse_iso

logger = logging.getLogger("jarvis.retention")

SETTING = "retention"
RUN_EVERY_HOURS = 20
VACUUM_AFTER = 500              # rows removed in one run before the file is compacted
FOREVER = 0


class Kind(NamedTuple):
    key: str
    label: str
    about: str
    table: str
    column: str                 # the SQL expression its age is read from
    finished: str               # only rows matching this are ever removed ("" = every row)
    default: int                # days; 0 = for ever
    floor: int                  # the shortest limit allowed
    owner_data: bool = False    # the owner's own things, not JARVIS's bookkeeping


KINDS: List[Kind] = [
    Kind("activity", "Activity log", "Everything JARVIS did, step by step (what the Activity screen shows).",
         "activity_log", "ts", "", 90, 7),
    Kind("tasks", "Finished background tasks", "Tasks that completed, failed or were cancelled, with their logs.",
         "tasks", "COALESCE(finished_at, created_at)", "status IN ('completed','failed','cancelled')", 30, 7),
    Kind("notifications", "Read notifications", "Notifications you read or dismissed. Unread ones are kept.",
         "notifications", "ts", "(read = 1 OR dismissed = 1)", 90, 7),
    Kind("approvals", "Answered approval requests", "Questions JARVIS asked before acting, once answered.",
         "confirmations", "ts", "status != 'pending'", 180, 30),
    Kind("agents", "Agent runs", "Finished agent and team runs.",
         "agent_runs", "COALESCE(finished_at, created_at)",
         "status IN ('completed','failed','cancelled','timed_out','stopped')", 180, 30),
    Kind("automation_runs", "Automation run history", "Each run of an automation and its steps.",
         "automation_runs", "ts", "status != 'running'", 90, 7),
    Kind("remote", "Remote-control sessions", "Finished remote-control jobs on your PC.",
         "remote_sessions", "started_at", "ended_at IS NOT NULL", 180, 30),
    Kind("usage", "AI usage records", "Which model answered and how many tokens it used.",
         "usage", "ts", "", 365, 30),
    Kind("timings", "Reply timings", "How long each reply took (for the speed graphs).",
         "reply_telemetry", "ts", "", 90, 7),
    Kind("guardian", "Security Guardian events", "What the Guardian blocked or asked about. Kept 90 days at least.",
         "security_events", "ts", "", 365, 90),
    Kind("audit", "Audit log", "Sign-ins, permission changes, approvals and deletions. Kept 90 days at least.",
         "audit_log", "ts", "", 365, 90),
    Kind("chats", "Conversations", "Your chats with JARVIS. Kept for ever unless you set a limit.",
         "conversations", "COALESCE(updated_at, created_at)", "", FOREVER, 30, owner_data=True),
]
BY_KEY: Dict[str, Kind] = {k.key: k for k in KINDS}

# Kept for a fixed time by the parts that make them; shown so the picture is complete.
FIXED = [
    ("System graphs (CPU, memory, disk)", "2 days"),
    ("Screen-watching notes", "2 hours, and deleted when you stop it"),
    ("Sign-in sessions", "until they expire"),
]

_WORDS = {
    "activity": ("activity", "activity log", "log", "logs", "history of what you did"),
    "tasks": ("task", "tasks", "background tasks", "finished tasks", "jobs"),
    "notifications": ("notification", "notifications", "alerts"),
    "approvals": ("approval", "approvals", "approval requests", "confirmations"),
    "agents": ("agent", "agents", "agent runs", "team runs"),
    "automation_runs": ("automation runs", "automation history", "automation run history", "runs"),
    "remote": ("remote", "remote control", "remote sessions", "remote-control sessions"),
    "usage": ("usage", "ai usage", "token usage", "usage records"),
    "timings": ("timings", "reply timings", "speed records"),
    "guardian": ("guardian", "guardian events", "security events"),
    "audit": ("audit", "audit log", "audit trail"),
    "chats": ("chat", "chats", "conversation", "conversations", "messages", "chat history"),
}


def kind_called(text: str) -> Optional[Kind]:
    """Which kind of record a few words name ("my chats", "the audit log"), or None."""
    words = " ".join((text or "").lower().replace("-", " ").split())
    for prefix in ("the ", "my ", "your ", "all "):
        if words.startswith(prefix):
            words = words[len(prefix):]
    if words in BY_KEY:
        return BY_KEY[words]
    for key, names in _WORDS.items():
        if words in names:
            return BY_KEY[key]
    return None


def describe_days(days: int) -> str:
    if not days:
        return "for ever"
    if days % 365 == 0:
        years = days // 365
        return "1 year" if years == 1 else f"{years} years"
    if days % 30 == 0 and days >= 60:
        return f"{days // 30} months"
    if days % 7 == 0 and days >= 14:
        return f"{days // 7} weeks"
    return "1 day" if days == 1 else f"{days} days"


def _cutoff(days: int, now: Optional[datetime] = None) -> str:
    moment = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    return moment.astimezone(timezone.utc).isoformat()


class Retention:
    def __init__(self, db, settings_store, audit=None, activity=None):
        self.db = db
        self.settings_store = settings_store
        self.audit = audit
        self.activity = activity

    # ------------------------------------------------------------------
    async def _stored(self) -> Dict[str, Any]:
        stored = await self.settings_store.get(SETTING, {}) if self.settings_store is not None else {}
        return dict(stored or {})

    async def _save(self, stored: Dict[str, Any]) -> None:
        await self.settings_store.set(SETTING, stored)

    async def is_on(self) -> bool:
        return bool((await self._stored()).get("on"))

    async def limits(self) -> Dict[str, int]:
        chosen = (await self._stored()).get("days") or {}
        out = {}
        for kind in KINDS:
            value = chosen.get(kind.key, kind.default)
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = kind.default
            out[kind.key] = value if value == FOREVER else max(value, kind.floor)
        return out

    # ------------------------------------------------------------------
    def _where(self, kind: Kind, days: int, now: Optional[datetime] = None) -> Tuple[str, Tuple[Any, ...]]:
        clause = f"{kind.column} < ?"
        if kind.finished:
            clause = f"({kind.finished}) AND {clause}"
        return clause, (_cutoff(days, now),)

    async def _count(self, kind: Kind, days: int, now: Optional[datetime] = None) -> int:
        if days == FOREVER:
            return 0
        clause, params = self._where(kind, days, now)
        try:
            return int(await self.db.fetch_value(f"SELECT COUNT(*) FROM {kind.table} WHERE {clause}", params,
                                                 default=0) or 0)
        except Exception:
            logger.debug("couldn't count %s", kind.key, exc_info=True)
            return 0

    async def view(self) -> Dict[str, Any]:
        """Every kind of record: its limit, how many there are, the oldest, and how many are past it."""
        stored = await self._stored()
        limits = await self.limits()
        kinds = []
        for kind in KINDS:
            try:
                rows = int(await self.db.fetch_value(f"SELECT COUNT(*) FROM {kind.table}", default=0) or 0)
                oldest = await self.db.fetch_value(f"SELECT MIN({kind.column}) FROM {kind.table}", default=None)
            except Exception:
                rows, oldest = 0, None
            days = limits[kind.key]
            kinds.append({"key": kind.key, "label": kind.label, "about": kind.about, "days": days,
                          "said": describe_days(days), "default": kind.default, "floor": kind.floor,
                          "owner_data": kind.owner_data, "rows": rows, "oldest": oldest or "",
                          "past_limit": await self._count(kind, days)})
        return {"on": bool(stored.get("on")), "last_run": stored.get("last_run", ""),
                "last_removed": stored.get("last_removed") or {}, "kinds": kinds,
                "fixed": [{"label": a, "said": b} for a, b in FIXED],
                "would_remove": sum(k["past_limit"] for k in kinds)}

    async def preview(self, changes: Optional[Dict[str, int]] = None) -> Dict[str, int]:
        """How many rows of each kind would go with these limits (the current ones when None)."""
        limits = await self.limits()
        for key, days in (changes or {}).items():
            if key in BY_KEY:
                limits[key] = int(days)
        out = {}
        for kind in KINDS:
            count = await self._count(kind, limits[kind.key])
            if count:
                out[kind.key] = count
        return out

    # ------------------------------------------------------------------
    def check_limit(self, key: str, days: int) -> Tuple[Kind, int]:
        """The kind and the limit to store; ValueError with a plain reason when it can't be."""
        kind = BY_KEY.get(key)
        if kind is None:
            raise ValueError(f"There's no kind of record called {key}.")
        try:
            days = int(days)
        except (TypeError, ValueError):
            raise ValueError("How many days?")
        if days < 0:
            raise ValueError("How many days?")
        if days != FOREVER and days < kind.floor:
            raise ValueError(f"The {kind.label.lower()} is kept for at least {describe_days(kind.floor)}"
                             + (": that's what lets you see what happened, so it can't be shorter."
                                if kind.key in ("audit", "guardian") else "."))
        return kind, days

    async def set_limit(self, key: str, days: int, actor: str = "owner") -> Dict[str, Any]:
        kind, days = self.check_limit(key, days)
        stored = await self._stored()
        chosen = dict(stored.get("days") or {})
        before = (await self.limits())[kind.key]
        if days == kind.default:
            chosen.pop(kind.key, None)
        else:
            chosen[kind.key] = days
        stored["days"] = chosen
        await self._save(stored)
        await self._audit("retention.limit", kind.key, {"from": before, "to": days, "actor": actor})
        return {"key": kind.key, "label": kind.label, "days": days, "said": describe_days(days),
                "before": before, "past_limit": await self._count(kind, days), "on": bool(stored.get("on"))}

    async def switch(self, on: bool, actor: str = "owner") -> Dict[str, Any]:
        stored = await self._stored()
        was = bool(stored.get("on"))
        stored["on"] = bool(on)
        await self._save(stored)
        if was != bool(on):
            await self._audit("retention.switched", "on" if on else "off", {"actor": actor})
        return {"on": bool(on), "was": was}

    # ------------------------------------------------------------------
    async def run(self, now: Optional[datetime] = None, only: Optional[str] = None) -> Dict[str, int]:
        """Remove what is past its limit. Returns rows removed per kind (kinds with none left out)."""
        limits = await self.limits()
        removed: Dict[str, int] = {}
        for kind in KINDS:
            if only and kind.key != only:
                continue
            days = limits[kind.key]
            if days == FOREVER:
                continue
            try:
                count = await self._remove(kind, days, now)
            except Exception:
                logger.exception("couldn't tidy %s", kind.key)
                continue
            if count:
                removed[kind.key] = count
        stored = await self._stored()
        stored["last_run"] = now_iso()
        stored["last_removed"] = removed
        await self._save(stored)
        total = sum(removed.values())
        if total:
            await self._audit("data.deleted", "retention", {"rows": removed, "total": total})
            if self.activity is not None:
                try:
                    await self.activity.record("Tidied old records: " + removal_line(removed),
                                               source="retention")
                except Exception:
                    logger.debug("activity note failed", exc_info=True)
            if total >= VACUUM_AFTER:
                try:
                    await self.db.vacuum()
                except Exception:
                    logger.debug("vacuum after tidying failed", exc_info=True)
        return removed

    async def _remove(self, kind: Kind, days: int, now: Optional[datetime]) -> int:
        clause, params = self._where(kind, days, now)
        if kind.key == "chats":
            ids = [r["id"] for r in await self.db.fetch_all(f"SELECT id FROM conversations WHERE {clause}", params)]
            if not ids:
                return 0
            for start in range(0, len(ids), 400):
                chunk = ids[start:start + 400]
                marks = ",".join("?" * len(chunk))
                await self.db.execute(f"DELETE FROM messages WHERE conversation_id IN ({marks})", chunk)
                await self.db.execute(f"DELETE FROM conversation_summaries WHERE conversation_id IN ({marks})", chunk)
                await self.db.execute(f"DELETE FROM conversations WHERE id IN ({marks})", chunk)
            # What those days had in them goes with them (3.0).
            try:
                await self.db.execute("DELETE FROM days WHERE day < ?", (str(params[0])[:10],))
            except Exception:
                pass
            return len(ids)
        count = await self.db.execute(f"DELETE FROM {kind.table} WHERE {clause}", params)
        if kind.key == "tasks":
            await self.db.execute("DELETE FROM task_logs WHERE task_id NOT IN (SELECT id FROM tasks)")
            try:
                await self.db.execute("DELETE FROM task_deps WHERE task_id NOT IN (SELECT id FROM tasks)")
            except Exception:
                pass                                    # older databases have no task_deps
        return int(count or 0)

    async def run_if_due(self, now: Optional[datetime] = None) -> str:
        stored = await self._stored()
        if not stored.get("on"):
            return "off"
        last = parse_iso(stored.get("last_run") or "")
        current = now or datetime.now(timezone.utc)
        if last is not None and current - last.astimezone(current.tzinfo or timezone.utc) < timedelta(
                hours=RUN_EVERY_HOURS):
            return "not due"
        removed = await self.run(now)
        return f"removed {sum(removed.values())}"

    async def _audit(self, event: str, subject: str, detail: Dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            await self.audit.record(event, subject=subject, detail=detail)
        except Exception:
            logger.debug("audit write failed", exc_info=True)


def removal_line(counts: Dict[str, int]) -> str:
    """'812 activity log entries, 14 finished background tasks' -- for questions and reports."""
    parts = [f"{n} × {BY_KEY[k].label.lower()}" for k, n in counts.items() if n and k in BY_KEY]
    return ", ".join(parts)
