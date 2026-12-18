"""
Long-term memory.

Deliberately simple and fully inspectable: rows in a table the user can read,
edit and delete from the UI. Nothing is hidden, nothing is implicit -- if
JARVIS remembers something, it is visible in Settings -> Memory.

Retrieval is keyword scoring rather than embeddings so it works offline and
with no extra model. Given the scale of a personal memory store (hundreds to a
few thousand rows), that is both fast enough and easier to reason about.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from datetime import timedelta

from ..core.util import new_id, now_iso, parse_iso, truncate, utcnow

logger = logging.getLogger("jarvis.memory")

CATEGORIES = [
    "preference",
    "project",
    "person",
    "command",
    "fact",
    "routine",
    "general",
]

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "is", "are", "was", "were", "be", "been",
    "to", "of", "in", "on", "at", "for", "with", "my", "me", "i", "you", "it",
    "that", "this", "what", "when", "how", "do", "does", "did", "can", "could",
    "would", "should", "please", "jarvis",
}


def _tokens(text: str) -> List[str]:
    # "My sister's name is Ana" is about a sister: without this, "what do you know about my sister" found nothing.
    words = (re.sub(r"'s?$", "", t) for t in re.findall(r"[a-z0-9']+", (text or "").lower().replace("\u2019", "'")))
    return [t for t in words if t not in _STOPWORDS and len(t) > 2]


# A thread needs real back-and-forth before it counts as "what we are
# working on". Set high on purpose.
#
# The first attempt used six, and the list it produced was "What is my CPU
# usage?", "name two colours" and "hello jarvis this is a test" -- because a
# single question plus a tool call and a reply already makes several rows.
# Noise in a prompt is worse than an empty section: the model treats it as
# context and reasons from it. Better for this to return nothing most of the
# time and be right when it does.
MIN_THREAD_TURNS = 20

# What a memory can be (schema v20). Only current memories are used; the rest
# is history the owner can read and restore.
CURRENT, OUTDATED, EXPIRED, REJECTED = "current", "outdated", "expired", "rejected"
STATUSES = (CURRENT, OUTDATED, EXPIRED, REJECTED)
# Picked up without being asked: an assumption, this sure, until the owner confirms it.
ASSUMED_CONFIDENCE = 70
# Said again later: a little surer each time, never "confirmed" without the owner.
REINFORCED_STEP, REINFORCED_MAX = 10, 95
# A batch put to the owner ("I picked up 3 things today -- right?") can be answered this long.
CONFIRM_WINDOW_H = 20
ASSUMED_NOTE = ("Lines marked (assumed, not confirmed) are things you picked up from conversation that the "
                "user never confirmed. Don't state them as fact: say \"I think…\" or \"if I've got it right…\". "
                "When asked what you know about them, say which things you're sure of and which you're only "
                "assuming.")


class MemoryStore:
    def __init__(self, db, settings_store=None):
        self.db = db
        self.settings_store = settings_store
        self._expiry_checked = 0.0

    # ------------------------------------------------------------------
    async def enabled(self) -> bool:
        if self.settings_store is None:
            return True
        privacy = await self.settings_store.get("privacy", {})
        ai = await self.settings_store.get("ai", {})
        return bool(privacy.get("memory", True)) and bool(ai.get("memory_enabled", True))

    # ------------------------------------------------------------------
    async def remember(
        self,
        value: str,
        category: str = "general",
        key: str = "",
        importance: int = 3,
        source: str = "jarvis",
        pinned: bool = False,
        confirmed: Optional[bool] = None,
        confidence: Optional[int] = None,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Keep a memory. What JARVIS picked up on its own (source "learned") is an
        assumption until the owner confirms it; what they said to keep is confirmed.
        `expires_at`: a temporary fact ("I'm in Paris this week") stops being used then."""
        if not await self.enabled():
            raise PermissionError("Memory is disabled in settings.")
        category = category if category in CATEGORIES else "general"
        importance = max(1, min(5, int(importance)))
        if confirmed is None:
            confirmed = source != "learned"
        if confidence is None:
            confidence = 100 if confirmed else ASSUMED_CONFIDENCE
        confidence = max(0, min(100, int(confidence)))

        # Updating an existing keyed fact beats accumulating near-duplicates.
        if key:
            existing = await self.db.fetch_one(
                "SELECT * FROM memory WHERE category = ? AND key = ? AND status = ?", (category, key, CURRENT)
            )
            if existing and _same(existing["value"], value):
                await self.db.execute(
                    "UPDATE memory SET importance = ?, updated_at = ?, source = ?, confirmed = ?,"
                    " confidence = ?, expires_at = ? WHERE id = ?",
                    (importance, now_iso(), source, 1 if confirmed else 0, confidence, expires_at,
                     existing["id"]),
                )
                return await self.get(existing["id"]) or {}
            if existing:
                # A new value for the same thing: the old one goes to history, not the bin.
                fresh = await self._insert(value, category, key, importance, source, pinned or bool(existing["pinned"]),
                                           confirmed, confidence, expires_at)
                await self.replace(existing["id"], fresh["id"])
                logger.info("memory updated: %s/%s (the old value kept in history)", category, key)
                fresh["replaced"] = await self.get(existing["id"])
                return fresh

        return await self._insert(value, category, key, importance, source, pinned, confirmed, confidence,
                                  expires_at)

    async def _insert(self, value: str, category: str, key: str, importance: int, source: str, pinned: bool,
                      confirmed: bool, confidence: int, expires_at: Optional[str]) -> Dict[str, Any]:
        memory_id = new_id("mem")
        await self.db.execute(
            "INSERT INTO memory (id, category, key, value, importance, source, pinned, created_at, updated_at,"
            " confirmed, confidence, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (memory_id, category, key, value, importance, source, 1 if pinned else 0, now_iso(), now_iso(),
             1 if confirmed else 0, confidence, expires_at),
        )
        logger.info("memory stored: %s %s", category, truncate(value, 60))
        return await self.get(memory_id) or {}

    # ------------------------------------------------------------------
    async def search(self, query: str, limit: int = 8, category: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = await self.list(category=category, limit=2000)
        terms = set(_tokens(query))
        if not terms:
            return sorted(rows, key=lambda r: (-r["pinned"], -r["importance"]))[:limit]

        scored = []
        for row in rows:
            haystack = set(_tokens(f"{row['key']} {row['value']} {row['category']}"))
            overlap = len(terms & haystack)
            if overlap == 0 and not row["pinned"]:
                continue
            score = overlap * 2 + row["importance"] + (5 if row["pinned"] else 0)
            scored.append((score, row))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [row for _, row in scored[:limit]]

    async def core(self, limit: int = 12) -> List[Dict[str, Any]]:
        """The facts that should be in every prompt regardless of the query.

        Who the user is, what they are building, how they like to be dealt
        with. These were competing with search results for the same handful
        of slots, which meant a question about anything specific pushed out
        the things that should never leave.
        """
        rows = await self.list(limit=200)
        return [r for r in rows if r["pinned"] or r["importance"] >= 4][:limit]

    async def recent_threads(self, limit: int = 5, days: int = 14
                             ) -> List[Dict[str, Any]]:
        """What has actually been under discussion lately.

        Read from the conversation table rather than remembered facts,
        because "what are we working on" is not something anybody thinks to
        write down -- and it is the first thing lost when a page reloads or
        a new conversation starts.
        """
        cutoff = (utcnow() - timedelta(days=days)).isoformat()
        try:
            # Count the turns, and keep only threads that actually went
            # somewhere.
            #
            # Titles come from the first message, so most conversations are
            # named things like "hello jarvis this is a test" -- which is
            # exactly what the first attempt put in front of the model as
            # "recently under discussion". A length check does not separate
            # those from real work, but the number of exchanges does: a test
            # is one message and a stray reply, whereas anything genuinely
            # being worked on has a conversation in it.
            rows = await self.db.fetch_all(
                "SELECT c.id, c.title, c.updated_at, COUNT(m.id) AS turns"
                " FROM conversations c"
                " LEFT JOIN messages m ON m.conversation_id = c.id"
                " WHERE c.archived = 0 AND c.updated_at > ?"
                " GROUP BY c.id HAVING turns >= ?"
                " ORDER BY c.updated_at DESC LIMIT ?",
                (cutoff, MIN_THREAD_TURNS, limit * 3),
            )
        except Exception:
            return []

        out: List[Dict[str, Any]] = []
        seen: List[str] = []
        for row in rows:
            title = _clean(row["title"])
            if len(title) < 8:
                continue

            # Collapse by prefix rather than by a fixed-length fingerprint.
            # Titles come from first messages, so the same subject picked up
            # again reads as "working on the earnings counter" and "working
            # on the earnings counter again" -- the same thread to any
            # reader, and two separate entries to a 40-character hash.
            lowered = title.lower()
            if any(lowered.startswith(other) or other.startswith(lowered)
                   for other in seen):
                continue
            seen.append(lowered)

            out.append({"id": row["id"], "title": truncate(title, 90),
                        "updated_at": row["updated_at"]})
            if len(out) >= limit:
                break
        return out

    async def context_block(self, query: str, limit: int = 8) -> str:
        """Everything worth telling the model, in sections.

        Three separate things, because they answer different questions and
        one must not crowd out another:

          * what is permanently true about the user
          * what is relevant to what they just said
          * what has been going on lately

        The last of these is what makes the assistant survive a reload: the
        conversation history is in the database either way, but without this
        nothing tells the model it exists.
        """
        if not await self.enabled():
            return ""

        sections: List[str] = []

        core = await self.core()
        if core:
            sections.append("What you know about the user:\n"
                            + "\n".join(_bullet(hit) for hit in core))

        core_ids = {hit["id"] for hit in core}
        hits = [h for h in await self.search(query, limit=limit + len(core_ids))
                if h["id"] not in core_ids][:limit]
        if hits:
            sections.append("Possibly relevant to what they just said:\n"
                            + "\n".join(_bullet(hit) for hit in hits))
        if any(not hit.get("confirmed", True) for hit in [*core, *hits]):
            # Confirmed and assumed must not read the same in a reply.
            sections.append(ASSUMED_NOTE)

        threads = await self.recent_threads()
        if threads:
            sections.append(
                "Recently under discussion (earlier conversations, still "
                "available if they refer back):\n"
                + "\n".join(f"- {t['title']}" for t in threads))

        return "\n\n".join(sections)

    # ------------------------------------------------------------------
    async def get(self, memory_id: str) -> Optional[Dict[str, Any]]:
        row = await self.db.fetch_one("SELECT * FROM memory WHERE id = ?", (memory_id,))
        return _decode(row) if row else None

    async def list(
        self, category: Optional[str] = None, limit: int = 500, search: Optional[str] = None,
        status: Optional[str] = CURRENT,
    ) -> List[Dict[str, Any]]:
        """Memories, newest-important first. `status`: "current" (the default -- what
        JARVIS uses), "assumed" (current, not yet confirmed), "history" (outdated,
        expired or rejected), one status by name, or None for everything."""
        await self._expire_when_due()
        sql = "SELECT * FROM memory WHERE 1=1"
        params: List[Any] = []
        if status == "assumed":
            sql += " AND status = ? AND confirmed = 0"
            params.append(CURRENT)
        elif status == "history":
            sql += " AND status != ?"
            params.append(CURRENT)
        elif status:
            sql += " AND status = ?"
            params.append(status)
        if category:
            sql += " AND category = ?"
            params.append(category)
        if search:
            sql += " AND (reveal(value) LIKE ? OR key LIKE ?)"
            params.extend([f"%{search}%", f"%{search}%"])
        sql += (" ORDER BY ended_at DESC, updated_at DESC LIMIT ?" if status == "history"
                else " ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT ?")
        params.append(limit)
        return [_decode(r) for r in await self.db.fetch_all(sql, params)]

    async def update(self, memory_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {"value", "category", "key", "importance", "pinned", "confirmed"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return await self.get(memory_id)
        if "pinned" in updates:
            updates["pinned"] = 1 if updates["pinned"] else 0
        if "value" in updates:
            # Edited by the owner: what it says now is what they said.
            updates.setdefault("confirmed", True)
        if "confirmed" in updates:
            updates["confirmed"] = 1 if updates["confirmed"] else 0
            if updates["confirmed"]:
                updates["confidence"] = 100
        assignments = ", ".join(f"{k} = ?" for k in updates)
        await self.db.execute(
            f"UPDATE memory SET {assignments}, updated_at = ? WHERE id = ?",
            (*updates.values(), now_iso(), memory_id),
        )
        return await self.get(memory_id)

    async def forget(self, memory_id: str) -> bool:
        return await self.db.execute("DELETE FROM memory WHERE id = ?", (memory_id,)) > 0

    async def clear(self, category: Optional[str] = None) -> int:
        if category:
            return await self.db.execute("DELETE FROM memory WHERE category = ?", (category,))
        return await self.db.execute("DELETE FROM memory")

    async def stats(self) -> Dict[str, Any]:
        await self._expire_when_due()
        rows = await self.db.fetch_all(
            "SELECT category, COUNT(*) AS n FROM memory WHERE status = ? GROUP BY category", (CURRENT,))
        return {
            "total": int(await self.db.fetch_value(
                "SELECT COUNT(*) FROM memory WHERE status = ?", (CURRENT,), default=0)),
            "assumed": int(await self.db.fetch_value(
                "SELECT COUNT(*) FROM memory WHERE status = ? AND confirmed = 0", (CURRENT,), default=0)),
            "history": int(await self.db.fetch_value(
                "SELECT COUNT(*) FROM memory WHERE status != ?", (CURRENT,), default=0)),
            "by_category": {r["category"]: r["n"] for r in rows},
            "enabled": await self.enabled(),
        }

    # -- what's current, and what isn't any more ---------------------------------------------------
    async def _expire_when_due(self) -> None:
        if time.monotonic() - self._expiry_checked < 60:
            return
        self._expiry_checked = time.monotonic()
        try:
            await self.expire_due()
        except Exception:
            logger.debug("couldn't expire temporary memories", exc_info=True)

    async def expire_due(self) -> int:
        """Temporary facts whose time is up ("I'm in Paris this week") move to history.
        Short-term scratch memories are memory2's, and are cleared there."""
        now = now_iso()
        count = await self.db.execute(
            "UPDATE memory SET status = ?, ended_at = ? WHERE status = ? AND scope != 'short_term'"
            " AND expires_at IS NOT NULL AND expires_at != '' AND expires_at < ?",
            (EXPIRED, now, CURRENT, now))
        if count:
            logger.info("%d temporary memor%s expired", count, "y" if count == 1 else "ies")
        return count

    async def replace(self, old_id: str, new_id_: str) -> Optional[Dict[str, Any]]:
        """`new_id_` makes `old_id` no longer true: the old one becomes history."""
        if old_id == new_id_:
            return None
        await self.db.execute(
            "UPDATE memory SET status = ?, replaced_by = ?, ended_at = ? WHERE id = ? AND status = ?",
            (OUTDATED, new_id_, now_iso(), old_id, CURRENT))
        return await self.get(old_id)

    async def restore(self, memory_id: str) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Put a memory from history back: (restored, the one it replaces now, if any).

        Nothing is deleted either way: whatever had replaced it becomes history in turn."""
        record = await self.get(memory_id)
        if record is None:
            return None, None
        demoted = None
        newer = record.get("replaced_by") or ""
        if newer:
            current = await self.get(newer)
            if current is not None and current.get("status") == CURRENT:
                await self.db.execute(
                    "UPDATE memory SET status = ?, replaced_by = ?, ended_at = ? WHERE id = ?",
                    (OUTDATED, memory_id, now_iso(), newer))
                demoted = await self.get(newer)
        await self.db.execute(
            "UPDATE memory SET status = ?, replaced_by = '', ended_at = '', updated_at = ?,"
            " expires_at = CASE WHEN status = ? THEN NULL ELSE expires_at END WHERE id = ?",
            (CURRENT, now_iso(), EXPIRED, memory_id))
        return await self.get(memory_id), demoted

    async def confirm(self, ids: Iterable[str]) -> int:
        count = 0
        for memory_id in ids:
            count += await self.db.execute(
                "UPDATE memory SET confirmed = 1, confidence = 100, updated_at = ? WHERE id = ? AND status = ?",
                (now_iso(), memory_id, CURRENT))
        return count

    async def reject(self, ids: Iterable[str]) -> int:
        """The owner said these assumptions are wrong. Kept as "rejected", out of use,
        so the same wrong idea isn't picked up again."""
        count = 0
        for memory_id in ids:
            count += await self.db.execute(
                "UPDATE memory SET status = ?, ended_at = ? WHERE id = ? AND status = ?",
                (REJECTED, now_iso(), memory_id, CURRENT))
        return count

    async def reinforce(self, memory_id: str) -> None:
        """An assumption heard again: a little more sure of it."""
        await self.db.execute(
            "UPDATE memory SET confidence = MIN(?, confidence + ?), updated_at = ?"
            " WHERE id = ? AND confirmed = 0", (REINFORCED_MAX, REINFORCED_STEP, now_iso(), memory_id))

    async def to_confirm(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Assumptions not yet put to the owner, oldest first."""
        rows = await self.db.fetch_all(
            "SELECT * FROM memory WHERE status = ? AND confirmed = 0 AND asked_at = ''"
            " ORDER BY created_at LIMIT ?", (CURRENT, limit))
        return [_decode(r) for r in rows]

    async def mark_asked(self, ids: Iterable[str], when: str = "") -> None:
        when = when or now_iso()
        for memory_id in ids:
            await self.db.execute("UPDATE memory SET asked_at = ? WHERE id = ?", (when, memory_id))

    async def awaiting_answer(self) -> List[Dict[str, Any]]:
        """The last batch put to the owner, in the order it was shown, while it can still be
        answered ("those are right", "2 is wrong") -- the ones not answered yet."""
        latest = await self.db.fetch_value(
            "SELECT MAX(asked_at) FROM memory WHERE asked_at != ''", default=None)
        moment = parse_iso(latest or "")
        if moment is None or utcnow() - moment > timedelta(hours=CONFIRM_WINDOW_H):
            return []
        rows = [_decode(r) for r in await self.db.fetch_all(
            "SELECT * FROM memory WHERE asked_at = ? ORDER BY created_at", (latest,))]
        # Numbered as shown, until every one has an answer.
        if not any(r["status"] == CURRENT and not r["confirmed"] for r in rows):
            return []
        return rows

    async def rejected_values(self) -> List[str]:
        rows = await self.db.fetch_all("SELECT value FROM memory WHERE status = ?", (REJECTED,))
        return [r["value"] for r in rows]


def _same(a: str, b: str) -> bool:
    return " ".join((a or "").split()).lower() == " ".join((b or "").split()).lower()


def _decode(row: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(row)
    item["pinned"] = bool(item.get("pinned"))
    item["importance"] = int(item.get("importance") or 3)
    item["status"] = item.get("status") or CURRENT
    item["confirmed"] = bool(item.get("confirmed", 1))
    item["confidence"] = int(item.get("confidence") if item.get("confidence") is not None else 100)
    return item

def _bullet(hit: Dict[str, Any]) -> str:
    label = f"[{hit['category']}]"
    if hit["key"]:
        label += f" {hit['key']}:"
    line = f"- {label} {hit['value']}"
    if not hit.get("confirmed", True):
        # Picked up, never confirmed: the model mustn't state it as certain.
        line += " (assumed, not confirmed)"
    ends = parse_iso(hit.get("expires_at") or "")
    if ends is not None and hit.get("scope", "long_term") != "short_term":
        line += f" (only until {ends.astimezone().strftime('%a %d %b')})"
    return line

def _clean(title: str) -> str:
    """Tidy a conversation title for use in a prompt.

    Titles are lifted from the first message, so they arrive with whatever
    was in it: replacement characters from a bad decode, runs of whitespace,
    trailing punctuation from a truncation.
    """
    text = (title or "").replace("�", "").strip()
    text = re.sub(r"\s+", " ", text)
    return text.rstrip(" .,:;-—")
