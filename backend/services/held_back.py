"""What JARVIS didn't do, and why, so "why didn't you do that?" has a true answer (2.4).

JARVIS's rules stop the model from running a command the owner's words never asked for. Now and then they stop
one the owner did want. Each time, what was said, the command and the reason are kept here (the last 200, sealed
like the rest). The owner can ask why, and "do it anyway" runs it: with the same permissions and the same asking
first as any other time. The next time they say the same words, it isn't held back again.

A command that ran and didn't work is remembered too, until JARVIS restarts, so the answer is whichever happened.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import iso, new_id, now_iso, truncate, utcnow
from ..db.database import dumps

logger = logging.getLogger("jarvis.held_back")

MOST = 200
FRESH_S = 60 * 60              # "why didn't you do that?" is about the last hour
_failed: Dict[str, Tuple[str, str, float]] = {}        # conversation -> (tool, what it said, when)


def reset() -> None:
    _failed.clear()


def _same_words(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s']", " ", (text or "").lower().replace("’", "'")).split())


def note_failed(conversation_id: Optional[str], tool: str, message: str) -> None:
    _failed[conversation_id or ""] = (tool, message or "", time.monotonic())
    while len(_failed) > 40:
        _failed.pop(next(iter(_failed)))


async def keep(db: Any, said: str, tool: str, arguments: Optional[Dict[str, Any]], why: str,
               conversation_id: Optional[str] = None) -> None:
    """Note a command that was held back. Never raises: a log must not stop a reply."""
    if db is None or not (said or "").strip():
        return
    _failed.pop(conversation_id or "", None)
    try:
        await db.execute("INSERT INTO held_back (id, at, said, tool, arguments, why, conversation_id) VALUES (?,?,?,?,?,?,?)",
                         (new_id("hld"), now_iso(), truncate(said, 400), tool, dumps(arguments or {}), why, conversation_id or ""))
        await db.execute("DELETE FROM held_back WHERE id NOT IN (SELECT id FROM held_back ORDER BY at DESC, rowid DESC LIMIT ?)", (MOST,))
    except Exception:
        logger.debug("couldn't note a command held back", exc_info=True)


def _shown(row: Any) -> Dict[str, Any]:
    try:
        arguments = json.loads(row["arguments"] or "{}")
    except ValueError:
        arguments = {}
    return {"id": row["id"], "at": row["at"], "said": row["said"], "tool": row["tool"], "why": row["why"],
            "arguments": arguments if isinstance(arguments, dict) else {}, "ran": bool(row["ran_at"])}


async def recent(db: Any, limit: int = 8, days: int = 7) -> List[Dict[str, Any]]:
    since = iso(utcnow() - timedelta(days=days))
    return [_shown(r) for r in await db.fetch_all(
        "SELECT * FROM held_back WHERE at >= ? ORDER BY at DESC, rowid DESC LIMIT ?", (since, limit))]


async def latest(db: Any, conversation_id: Optional[str] = None, within: int = FRESH_S) -> Optional[Dict[str, Any]]:
    """The last one held back in this conversation, in the last hour, that hasn't been run since."""
    since = iso(utcnow() - timedelta(seconds=within))
    row = await db.fetch_one("SELECT * FROM held_back WHERE at >= ? AND ran_at = '' AND conversation_id = ?"
                             " ORDER BY at DESC, rowid DESC LIMIT 1", (since, conversation_id or ""))
    return _shown(row) if row is not None else None


def last_failed(conversation_id: Optional[str] = None, within: int = FRESH_S) -> Optional[Tuple[str, str]]:
    found = _failed.get(conversation_id or "")
    return (found[0], found[1]) if found is not None and time.monotonic() - found[2] < within else None


async def ran(db: Any, held_id: str) -> None:
    await db.execute("UPDATE held_back SET ran_at = ? WHERE id = ?", (now_iso(), held_id))


async def wanted(db: Any, said: str) -> List[str]:
    """Commands these same words were held back from before, and the owner then had run anyway."""
    if db is None or not said:
        return []
    try:
        words = _same_words(said)
        rows = await db.fetch_all("SELECT said, tool FROM held_back WHERE ran_at != ''")
        return sorted({r["tool"] for r in rows if _same_words(r["said"]) == words})
    except Exception:
        logger.debug("couldn't look up what was wanted before", exc_info=True)
        return []


async def wanted_lately(db: Any, days: int = 7) -> List[Dict[str, Any]]:
    """Held back wrongly: the owner had it run anyway. What the nightly self-check passes on."""
    since = iso(utcnow() - timedelta(days=days))
    return [_shown(r) for r in await db.fetch_all(
        "SELECT * FROM held_back WHERE at >= ? AND ran_at != '' ORDER BY at DESC", (since,))]
