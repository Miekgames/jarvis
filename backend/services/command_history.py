"""Command history (3.0, the owner's list 38). Every request is already kept in the `commands` table (encrypted
like the conversations; ai/orchestrator.py _record_command). This is the owner's side of it: what they asked --
not what an AI app, an automation or someone texting asked -- for "show my command history", "what did I ask you
yesterday?", the history card, and "do that again"."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from ..core.util import iso, parse_iso

# Sources that aren't the owner asking (an AI app, an automation, people texting or in Discord, JARVIS itself).
NOT_OWNER = ("connector", "automation", "loop", "offline_queue", "discord", "discord-call", "texts", "sms",
             "background", "system", "agent", "task")
AGAIN_WITHIN_S = 30 * 60
_AGAIN = re.compile(r"(?:(?:ok(?:ay)?|now|please|jarvis)[,\s]+)?(?:(?:do|run|try)\s+(?:that|it|the\s+last\s+(?:one|command|thing))\s+again"
                    r"|same\s+again|(?:run|repeat)\s+(?:my\s+|the\s+)?last\s+command(?:\s+again)?|repeat\s+that\s+command)"
                    r"(?:[,\s]+please)?", re.I)


def again_said(message: str) -> bool:
    return bool(_AGAIN.fullmatch(" ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())))


def _owner_sql() -> str:
    return "source NOT IN (" + ",".join("?" * len(NOT_OWNER)) + ")"


async def recent(db, search: str = "", day: Optional[date] = None, limit: int = 60) -> List[Dict[str, Any]]:
    """The owner's requests, newest first; `search` matches words in them, `day` one day."""
    sql = f"SELECT id, ts, text, source, conversation_id, favorite, pinned, result_summary FROM commands WHERE {_owner_sql()}"
    params: List[Any] = list(NOT_OWNER)
    if day is not None:
        start = datetime.combine(day, datetime.min.time()).astimezone()
        sql += " AND ts >= ? AND ts < ?"
        params += [iso(start), iso(start + timedelta(days=1))]
    if search:
        sql += " AND reveal(text) LIKE ?"
        params.append(f"%{search.strip()}%")
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    rows = await db.fetch_all(sql, params)
    return [dict(row) for row in rows if not again_said(row.get("text") or "")]


async def last_command(db, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The owner's last request (not a "do that again" itself) within half an hour, for "do that again"."""
    now = now or datetime.now().astimezone()
    for row in await recent(db, limit=6):
        when = parse_iso(row.get("ts") or "")
        if when is None or (now - when).total_seconds() > AGAIN_WITHIN_S:
            return None
        return row
    return None


def day_from(words: str, today: Optional[date] = None) -> Optional[date]:
    today = today or date.today()
    words = (words or "").lower()
    if "yesterday" in words:
        return today - timedelta(days=1)
    if any(w in words for w in ("today", "this morning", "this afternoon", "tonight", "earlier")):
        return today
    return None


def time_words(ts: str) -> str:
    when = parse_iso(ts or "")
    if when is None:
        return ""
    when = when.astimezone()
    hour = when.strftime("%I:%M %p").lstrip("0")
    today = date.today()
    if when.date() == today:
        return hour
    if when.date() == today - timedelta(days=1):
        return f"yesterday {hour}"
    return f"{when.strftime('%a')} {when.day} {when.strftime('%b')} {hour}"
