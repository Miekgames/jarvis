"""The owner's timeline of important events.

What's on it is what the owner chose (stage 4):

* **life events they mention** -- "I started a new job", "we got a dog",
  picked up when said (ai/learning.py) or added on request; kept in the
  `timeline` table.
* **each day's journal highlights** -- from the evening wrap-up; also kept.
* **finished goals and projects** (and the big multi-step jobs JARVIS
  finished for them), and **calendar events that happened** -- read from their
  own tables when the timeline is shown, so nothing is stored twice and
  nothing can go stale.

Everything listed is a real row the owner can see; nothing is made up.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from ..ai.memory_care import day_from
from ..core.util import new_id, now_iso, parse_iso, truncate

logger = logging.getLogger("jarvis.timeline")

KINDS = ("life", "journal", "goal", "project", "task", "calendar")
LABELS = {"life": "🌟", "journal": "📓", "goal": "🎯", "project": "🏁", "task": "✅", "calendar": "📅"}
_PROJECT_DONE = ("done", "completed", "complete", "finished", "shipped")


def _local_day(moment: str) -> str:
    parsed = parse_iso(moment or "")
    return parsed.astimezone().date().isoformat() if parsed else ""


def _bounds(start: Optional[str], end: Optional[str]):
    """UTC ISO bounds for local dates [start, end] -- for tables that keep timestamps."""
    tz = datetime.now().astimezone().tzinfo
    low = (datetime.combine(date.fromisoformat(start), datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
           .isoformat() if start else "")
    high = (datetime.combine(date.fromisoformat(end) + timedelta(days=1), datetime.min.time(), tzinfo=tz)
            .astimezone(timezone.utc).isoformat() if end else "9999")
    return low, high


class Timeline:
    def __init__(self, db) -> None:
        self.db = db

    # -- kept here ----------------------------------------------------------------------------------
    async def add(self, title: str, when: str = "", detail: str = "", kind: str = "life", source: str = "said",
                  ref: str = "") -> Dict[str, Any]:
        """An event on the timeline. `when`: "yesterday", "in March", "2026-03-04"... (today by default)."""
        title = " ".join((title or "").split())[:200]
        if not title:
            raise ValueError("What happened?")
        kind = kind if kind in ("life", "journal") else "life"
        happened = day_from(when) if when else datetime.now().astimezone().date().isoformat()
        # The same event said twice (or a day's highlights rewritten) is one entry.
        same = await self.db.fetch_one(
            "SELECT id FROM timeline WHERE kind = ? AND happened_on = ? AND (reveal(title) = ? OR (ref != '' AND ref = ?))",
            (kind, happened, title, ref))
        if same:
            await self.db.execute("UPDATE timeline SET title = ?, detail = ? WHERE id = ?",
                                  (title, detail[:2000], same["id"]))
            return await self.get(same["id"])
        event_id = new_id("tl")
        await self.db.execute(
            "INSERT INTO timeline (id, happened_on, title, detail, kind, source, ref, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (event_id, happened, title, detail[:2000], kind, source, ref, now_iso()))
        logger.info("timeline: %s on %s", truncate(title, 60), happened)
        return await self.get(event_id)

    async def get(self, event_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM timeline WHERE id = ?", (event_id,))
        return self._kept(row) if row else {}

    async def remove(self, event_id: str) -> bool:
        return await self.db.execute("DELETE FROM timeline WHERE id = ?", (event_id,)) > 0

    @staticmethod
    def _kept(row: Dict[str, Any]) -> Dict[str, Any]:
        return {"id": row["id"], "date": row["happened_on"], "title": row["title"], "detail": row["detail"],
                "kind": row["kind"], "source": row["source"], "removable": True}

    # -- the whole timeline -------------------------------------------------------------------------
    async def events(self, start: Optional[str] = None, end: Optional[str] = None,
                     kinds: Optional[Iterable[str]] = None, about: str = "", limit: int = 200
                     ) -> List[Dict[str, Any]]:
        """Newest first, between local dates `start` and `end` (YYYY-MM-DD, inclusive)."""
        wanted = set(kinds or KINDS)
        low, high = _bounds(start, end)
        found: List[Dict[str, Any]] = []

        if wanted & {"life", "journal"}:
            rows = await self.db.fetch_all(
                "SELECT * FROM timeline WHERE happened_on >= ? AND happened_on <= ? ORDER BY happened_on DESC LIMIT ?",
                (start or "", end or "9999", limit))
            found += [self._kept(r) for r in rows if r["kind"] in wanted]
        if "goal" in wanted:
            for row in await self._rows("SELECT id, title, updated_at FROM life_goals WHERE status = 'done'"
                                        " AND updated_at >= ? AND updated_at < ?", (low, high)):
                found.append({"id": f"goal:{row['id']}", "date": _local_day(row["updated_at"]),
                              "title": f"Reached your goal: {row['title']}", "detail": "", "kind": "goal",
                              "source": "goals", "removable": False})
        if "project" in wanted:
            marks = ",".join("?" * len(_PROJECT_DONE))
            for row in await self._rows(f"SELECT id, name, updated_at FROM projects WHERE status IN ({marks})"
                                        " AND updated_at >= ? AND updated_at < ?", (*_PROJECT_DONE, low, high)):
                found.append({"id": f"project:{row['id']}", "date": _local_day(row["updated_at"]),
                              "title": f"Finished the project {row['name']}", "detail": "", "kind": "project",
                              "source": "projects", "removable": False})
        if "task" in wanted:
            for row in await self._rows("SELECT id, objective, finished_at FROM goals WHERE status = 'completed'"
                                        " AND finished_at >= ? AND finished_at < ?", (low, high)):
                found.append({"id": f"task:{row['id']}", "date": _local_day(row["finished_at"]),
                              "title": f"Finished: {truncate(row['objective'], 140)}", "detail": "", "kind": "task",
                              "source": "goals", "removable": False})
        if "calendar" in wanted:
            now = datetime.now(timezone.utc).isoformat()
            for row in await self._rows("SELECT id, title, start_at, location FROM calendar_events"
                                        " WHERE start_at >= ? AND start_at < ? AND start_at <= ?"
                                        " ORDER BY start_at DESC LIMIT ?", (low, high, now, limit)):
                found.append({"id": f"calendar:{row['id']}", "date": _local_day(row["start_at"]) or row["start_at"][:10],
                              "title": row["title"], "detail": row.get("location") or "", "kind": "calendar",
                              "source": "calendar", "removable": False})

        words = [w for w in (about or "").lower().split() if len(w) > 2]
        if words:
            found = [e for e in found if any(w in f"{e['title']} {e['detail']}".lower() for w in words)]
        found.sort(key=lambda e: (e["date"], e["kind"] != "journal"), reverse=True)
        return found[:limit]

    async def _rows(self, sql: str, params) -> List[Dict[str, Any]]:
        try:
            return await self.db.fetch_all(sql, params)
        except Exception:                         # a table this copy doesn't have
            logger.debug("timeline source unavailable: %s", sql[:60], exc_info=True)
            return []

    @staticmethod
    def said(events: List[Dict[str, Any]], heading: str = "") -> str:
        """The timeline in words, for chat."""
        if not events:
            return "Nothing on your timeline for then." if heading else "Your timeline is empty so far."
        lines = [heading] if heading else []
        for event in events[:40]:
            day = date.fromisoformat(event["date"]).strftime("%a %d %b %Y") if event.get("date") else "?"
            detail = f" — {truncate(event['detail'], 140)}" if event.get("detail") and event["kind"] != "journal" else ""
            title = truncate(event["title"], 160)
            if event["kind"] == "journal" and event.get("detail"):
                title = truncate(event["detail"], 200)
            lines.append(f"{LABELS.get(event['kind'], '•')} {day}: {title}{detail}")
        if len(events) > 40:
            lines.append(f"…and {len(events) - 40} more in the Memory panel's Timeline.")
        return "\n".join(lines)
