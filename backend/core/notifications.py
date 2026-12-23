"""
Unified notification centre.

One place for meetings, task completions, errors, system warnings, reminders
and automation events. Notification rules are honoured here rather than in the
UI, so "don't interrupt me during Focus mode unless it's critical" actually
suppresses delivery instead of merely hiding a badge.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any, Dict, List, Optional

from ..db.database import dumps, loads
from .events import Events, bus
from .util import ahead, new_id, now_iso, utcnow

logger = logging.getLogger("jarvis.notifications")

PRIORITIES = ["low", "normal", "high", "critical"]
_RANK = {name: index for index, name in enumerate(PRIORITIES)}


# Time-sensitive whatever the owner is doing: a reminder is useless an hour late.
_URGENT_SOURCES = {"reminder", "reminders", "timer", "security", "calendar"}

# -- learning what matters (2.0) ----------------------------------------------------------
LEARN_DAYS = 45          # how far back it looks
LEARN_LAST = 10          # the most recent this many of a kind decide
LEARN_MIN = 6            # fewer than this and nothing is learned
LEARN_SETTLED_HOURS = 12  # a notification younger than this hasn't had its chance yet


def kind_of(source: str, title: str) -> str:
    """What sort of notification this is: its source and the shape of its title, without
    the particulars -- "Task finished: build the site" and "Task finished: tidy Downloads"
    are the same kind."""
    shape = re.split(r":|\s[—–-]\s", (title or "").lower(), maxsplit=1)[0]
    shape = re.sub(r"[\d\"'“”‘’()\[\]#%$£€]+", " ", shape)
    words = shape.split()[:5]
    return f"{(source or 'jarvis').lower()}:{' '.join(words) or 'untitled'}"


def _said_kind(kind: str) -> str:
    return kind.split(":", 1)[-1]


def _without_marks(text: str) -> str:
    """No **bold** or `code` marks: the bell, the phone and Windows all show a notification as it is."""
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", text or "", flags=re.S)
    return re.sub(r"`([^`\n]+)`", r"\1", text)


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
        say: str = "",
    ) -> Dict[str, Any]:
        """`say` is how to put it out loud, for JARVIS speaking up by itself (services/announcer.py). It goes out
        with the notification and isn't stored."""
        priority = priority if priority in _RANK else "normal"
        title, body = _without_marks(title), _without_marks(body)
        notification_id = new_id("ntf")
        kind, asked = kind_of(source, title), ""
        learned = await self._learned_change(kind, source, title, priority)
        if learned and learned != priority:
            asked, priority = priority, learned
        await self.db.execute(
            "INSERT INTO notifications (id, ts, priority, title, body, source, action, kind, asked_priority)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (notification_id, now_iso(), priority, title, body, source, dumps(action or {}), kind, asked),
        )
        record = await self.get(notification_id)
        if say:
            record["say"] = say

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
        try:
            state = await self.attention()
        except Exception:
            return ""
        busy = state.get("busy") or ""
        if state.get("holds") == "all":               # show mode: somebody else is looking at the screen
            return busy
        if (record.get("source") or "").lower() in _URGENT_SOURCES or record.get("title") == "Reminder":
            return ""
        if state.get("holds") == "most":              # study mode: asked for, so the setting below doesn't matter
            return busy
        rules = await self.settings_store.get("notifications", {}) or {}
        if not rules.get("contextual", True):
            return ""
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
                            "priority": "normal", "digest": True, "source": "notifications"})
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
    # Read, dismissed or snoozed on one device: every other open screen updates too (2.0 stage 8).
    @staticmethod
    def _changed(what: str, notification_id: str = "") -> None:
        bus.publish("notifications.changed", {"what": what, "id": notification_id}, source="notifications")

    async def mark_read(self, notification_id: str) -> Dict[str, Any]:
        await self.db.execute("UPDATE notifications SET read = 1, answered = CASE WHEN answered = '' THEN 'read'"
                              " ELSE answered END WHERE id = ?", (notification_id,))
        self._changed("read", notification_id)
        return await self.get(notification_id)

    async def mark_all_read(self) -> int:
        count = await self.db.execute("UPDATE notifications SET read = 1 WHERE read = 0")
        self._changed("all_read")
        return count

    async def dismiss(self, notification_id: str) -> Dict[str, Any]:
        # Dismissed without being read first: the one signal that says "not this kind".
        await self.db.execute(
            "UPDATE notifications SET answered = CASE WHEN answered = '' AND read = 0 THEN 'dismissed'"
            " ELSE answered END, dismissed = 1, read = 1 WHERE id = ?", (notification_id,)
        )
        self._changed("dismissed", notification_id)
        return await self.get(notification_id)

    async def snooze(self, notification_id: str, minutes: int = 15) -> Dict[str, Any]:
        await self.db.execute(
            "UPDATE notifications SET snoozed_until = ?, answered = CASE WHEN answered = '' THEN 'snoozed'"
            " ELSE answered END WHERE id = ?",
            (ahead(minutes * 60), notification_id),
        )
        self._changed("snoozed", notification_id)
        return await self.get(notification_id)

    async def clear(self, before_iso: Optional[str] = None) -> int:
        if before_iso:
            count = await self.db.execute("DELETE FROM notifications WHERE ts < ?", (before_iso,))
        else:
            count = await self.db.execute("DELETE FROM notifications")
        self._changed("cleared")
        return count

    # ------------------------------------------------------------------
    # Learning what matters (2.0). Only from what the owner did one by one; never for
    # critical ones or the time-sensitive sources; never above normal; always shown and
    # undoable (forget_learned), and switched off with notifications.learn.
    async def learned(self, kind: str) -> Dict[str, Any]:
        """What the last few of this kind say about it: {"change": "lower"|"raise"|None, "why"}."""
        rules = await self.settings_store.get("notifications", {}) or {}
        since = (utcnow() - timedelta(days=LEARN_DAYS)).isoformat()
        forgot = (rules.get("learn_reset") or {}).get(kind)
        if forgot and forgot > since:
            since = forgot
        settled = (utcnow() - timedelta(hours=LEARN_SETTLED_HOURS)).isoformat()
        rows = await self.db.fetch_all(
            "SELECT read, dismissed, answered FROM notifications WHERE kind = ? AND ts > ? AND ts < ?"
            " ORDER BY ts DESC LIMIT ?", (kind, since, settled, LEARN_LAST))
        engaged = sum(1 for r in rows if r["answered"] in ("read", "snoozed"))
        brushed = sum(1 for r in rows if r["answered"] == "dismissed"
                      or (not r["answered"] and not r["read"] and not r["dismissed"]))
        seen = len(rows)
        out = {"kind": kind, "what": _said_kind(kind), "seen": seen, "engaged": engaged, "brushed": brushed,
               "change": None, "why": ""}
        if seen < LEARN_MIN:
            return out
        if engaged == 0 and brushed >= 0.8 * seen:
            out.update(change="lower", why=f"you dismissed or ignored {brushed} of the last {seen} "
                                           f"“{out['what']}” notifications without reading them")
        elif engaged >= 0.8 * seen:
            out.update(change="raise", why=f"you read {engaged} of the last {seen} “{out['what']}” notifications")
        return out

    async def _learned_change(self, kind: str, source: str, title: str, priority: str) -> Optional[str]:
        """The priority this one should come in at, if what was learned changes it."""
        if priority == "critical" or (source or "").lower() in _URGENT_SOURCES or title == "Reminder":
            return None
        rules = await self.settings_store.get("notifications", {}) or {}
        if not rules.get("learn", True):
            return None
        try:
            verdict = await self.learned(kind)
        except Exception:
            logger.debug("couldn't read what was learned about %s", kind, exc_info=True)
            return None
        if verdict["change"] == "lower" and _RANK[priority] > 0:
            return PRIORITIES[_RANK[priority] - 1]
        if verdict["change"] == "raise" and priority == "low":
            return "normal"
        return None

    async def learned_all(self) -> List[Dict[str, Any]]:
        """Every kind whose priority is being changed, and why -- for the screen."""
        since = (utcnow() - timedelta(days=LEARN_DAYS)).isoformat()
        kinds = await self.db.fetch_all(
            "SELECT kind, MAX(source) AS source, MAX(title) AS title FROM notifications WHERE kind != '' AND ts > ?"
            " GROUP BY kind", (since,))
        out = []
        for row in kinds:
            if (row["source"] or "").lower() in _URGENT_SOURCES:
                continue
            verdict = await self.learned(row["kind"])
            if verdict["change"]:
                out.append(verdict)
        return out

    async def forget_learned(self, kind: str) -> Dict[str, Any]:
        """Start this kind afresh: what was learned about it no longer counts."""
        await self.settings_store.patch("notifications", {
            "learn_reset": {**((await self.settings_store.get("notifications", {}) or {}).get("learn_reset") or {}),
                            kind: utcnow().isoformat()}}, actor="owner")
        self._changed("learned", "")
        return {"kind": kind, "what": _said_kind(kind), "forgotten": True}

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
