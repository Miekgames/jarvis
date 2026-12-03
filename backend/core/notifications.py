"""
Unified notification centre.

One place for meetings, task completions, errors, system warnings, reminders
and automation events. Notification rules are honoured here rather than in the
UI, so "don't interrupt me during Focus mode unless it's critical" actually
suppresses delivery instead of merely hiding a badge.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..db.database import dumps, loads
from .events import Events, bus
from .util import ahead, new_id, now_iso, parse_iso, utcnow

logger = logging.getLogger("jarvis.notifications")

PRIORITIES = ["low", "normal", "high", "critical"]
_RANK = {name: index for index, name in enumerate(PRIORITIES)}


# Time-sensitive whatever the owner is doing: a reminder is useless an hour late.
_URGENT_SOURCES = {"reminder", "reminders", "timer", "security", "calendar"}


class NotificationService:
    def __init__(self, db, settings_store):
        self.db = db
        self.settings_store = settings_store
        # Set by the container: async () -> {"busy": why, "away": bool}. While
        # the owner is busy, routine notifications wait here, then come together.
        self.attention = None
        self.held: List[Dict[str, Any]] = []
        self._held_because = ""
        # Set by the container: async (record) -> None, sending it to the phone
        # (web push). Called exactly when a notification is delivered here.
        self.push = None
        self._pushing: set = set()

    def _to_phone(self, record: Dict[str, Any]) -> None:
        if self.push is None:
            return
        import asyncio

        async def send():
            try:
                await self.push(record)
            except Exception:
                logger.debug("couldn't send the notification to the phone", exc_info=True)

        task = asyncio.ensure_future(send())
        self._pushing.add(task)
        task.add_done_callback(self._pushing.discard)

    # ------------------------------------------------------------------
    async def create(
        self,
        title: str,
        body: str = "",
        priority: str = "normal",
        source: str = "jarvis",
        action: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        priority = priority if priority in _RANK else "normal"
        notification_id = new_id("ntf")
        await self.db.execute(
            "INSERT INTO notifications (id, ts, priority, title, body, source, action)"
            " VALUES (?,?,?,?,?,?,?)",
            (notification_id, now_iso(), priority, title, body, source, dumps(action or {})),
        )
        record = await self.get(notification_id)

        if await self._should_deliver(priority):
            busy = await self._busy_for(record)
            if busy:
                self.held.append(record)
                self._held_because = busy
                logger.info("notification '%s' waits: the owner is %s", title, busy)
                return {**record, "held": busy}
            bus.publish(Events.NOTIFICATION, record, source="notifications")
            self._to_phone(record)
        else:
            logger.info("notification '%s' held back by the current mode's rules", title)
        return record

    async def _busy_for(self, record: Dict[str, Any]) -> str:
        """Why this one should wait, or '' to deliver it now."""
        if self.attention is None or record["priority"] == "critical":
            return ""
        if (record.get("source") or "").lower() in _URGENT_SOURCES or record.get("title") == "Reminder":
            return ""
        rules = await self.settings_store.get("notifications", {}) or {}
        if not rules.get("contextual", True):
            return ""
        try:
            state = await self.attention()
        except Exception:
            return ""
        busy = state.get("busy") or ""
        # Important ones only wait for a game or something full screen.
        if record["priority"] == "high" and not (busy.startswith("playing") or busy.startswith("full screen")):
            return ""
        return busy

    async def release_held(self) -> Optional[Dict[str, Any]]:
        """When the owner is free again: what waited, as one catch-up."""
        if not self.held or self.attention is None:
            return None
        try:
            state = await self.attention()
        except Exception:
            return None
        if state.get("busy"):
            return None
        waiting, self.held = self.held, []
        because = self._held_because or "busy"
        for record in waiting:
            bus.publish(Events.NOTIFICATION, {**record, "was_held": because, "quiet": True},
                        source="notifications")
        titles = "; ".join(r["title"] for r in waiting[:6]) + ("…" if len(waiting) > 6 else "")
        digest = {"count": len(waiting), "because": because, "titles": titles}
        if waiting:
            # One push for the catch-up, not one per notification.
            self._to_phone({"title": f"{len(waiting)} notification(s) while you were {because}", "body": titles,
                            "priority": "normal"})
        bus.publish("notifications.caught_up", digest, source="notifications")
        logger.info("released %d held notification(s) after %s", len(waiting), because)
        return digest

    async def _should_deliver(self, priority: str) -> bool:
        rules = await self.settings_store.get("notifications", {})
        if not rules.get("enabled", True):
            return False
        if _RANK[priority] < _RANK.get(rules.get("min_priority", "low"), 0):
            return False

        mode = await self.settings_store.get("active_mode", "normal")
        sleeping = await self.settings_store.get("sleeping", False)
        quiet_modes = set(rules.get("quiet_modes", []))
        allowed_in_quiet = set(rules.get("quiet_allows", ["critical"]))

        if (mode in quiet_modes or sleeping) and priority not in allowed_in_quiet:
            return False
        return True

    # ------------------------------------------------------------------
    async def get(self, notification_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM notifications WHERE id = ?", (notification_id,))
        return _decode(row) if row else {}

    async def list(
        self,
        include_dismissed: bool = False,
        limit: int = 100,
        priority: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM notifications WHERE 1=1"
        params: List[Any] = []
        if not include_dismissed:
            sql += " AND dismissed = 0"
            sql += " AND (snoozed_until IS NULL OR snoozed_until <= ?)"
            params.append(now_iso())
        if priority:
            sql += " AND priority = ?"
            params.append(priority)
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        return [_decode(r) for r in await self.db.fetch_all(sql, params)]

    async def unread_count(self) -> int:
        return int(
            await self.db.fetch_value(
                "SELECT COUNT(*) FROM notifications WHERE read = 0 AND dismissed = 0", default=0
            )
        )

    # ------------------------------------------------------------------
    async def mark_read(self, notification_id: str) -> Dict[str, Any]:
        await self.db.execute("UPDATE notifications SET read = 1 WHERE id = ?", (notification_id,))
        return await self.get(notification_id)

    async def mark_all_read(self) -> int:
        return await self.db.execute("UPDATE notifications SET read = 1 WHERE read = 0")

    async def dismiss(self, notification_id: str) -> Dict[str, Any]:
        await self.db.execute(
            "UPDATE notifications SET dismissed = 1, read = 1 WHERE id = ?", (notification_id,)
        )
        return await self.get(notification_id)

    async def snooze(self, notification_id: str, minutes: int = 15) -> Dict[str, Any]:
        await self.db.execute(
            "UPDATE notifications SET snoozed_until = ? WHERE id = ?",
            (ahead(minutes * 60), notification_id),
        )
        return await self.get(notification_id)

    async def clear(self, before_iso: Optional[str] = None) -> int:
        if before_iso:
            return await self.db.execute("DELETE FROM notifications WHERE ts < ?", (before_iso,))
        return await self.db.execute("DELETE FROM notifications")

    # ------------------------------------------------------------------
    async def summarise(self, orchestrator=None) -> Dict[str, Any]:
        """'You have 12 notifications. 2 are important, 7 routine, 3 promotional.'"""
        items = await self.list(limit=50)
        if not items:
            return {"count": 0, "summary": "No pending notifications."}

        buckets: Dict[str, int] = {}
        for item in items:
            buckets[item["priority"]] = buckets.get(item["priority"], 0) + 1

        parts = [f"{count} {priority}" for priority, count in
                 sorted(buckets.items(), key=lambda kv: -_RANK[kv[0]])]
        summary = f"You have {len(items)} notification{'s' if len(items) != 1 else ''}: " + ", ".join(parts) + "."

        if orchestrator and len(items) >= 5:
            listing = "\n".join(f"- [{i['priority']}] {i['title']}: {i['body'][:120]}" for i in items[:20])
            try:
                summary = await orchestrator.ask(
                    f"Summarise these notifications for a spoken briefing in two or three sentences. "
                    f"Lead with anything urgent.\n\n{listing}",
                    purpose="fast",
                )
            except Exception:
                logger.debug("AI notification summary unavailable, using the counted summary")

        return {"count": len(items), "summary": summary, "by_priority": buckets, "items": items[:20]}


def _decode(row: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(row)
    item["action"] = loads(item.get("action"), {})
    item["read"] = bool(item.get("read"))
    item["dismissed"] = bool(item.get("dismissed"))
    return item
