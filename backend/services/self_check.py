"""The nightly self-check: do the everyday phrases still reach their commands? (2.4)

Once a night (after 3 AM, or when JARVIS next runs) everything in ai/phrasebook.py is put through JARVIS's own
rules. No model is used, no command is run, and it takes about a second. The morning brief mentions it only when
something broke. "Check your phrases" runs it now.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from ..core.util import now_iso, truncate
from ..db.database import dumps

logger = logging.getLogger("jarvis.self_check")

KEY = "self_check"
AFTER_HOUR = 3
LOOK_EVERY_S = 30 * 60


async def run(registry: Any, db: Any) -> Dict[str, Any]:
    """Check now and keep the result: {"at", "day", "checked", "broken"}."""
    from ..ai.phrasebook import check

    found = await check(registry)
    result = {"at": now_iso(), "day": datetime.now().strftime("%Y-%m-%d"), **found}
    if db is not None:
        await db.execute("INSERT OR REPLACE INTO saved_state (key, value, updated_at) VALUES (?,?,?)",
                         (KEY, dumps(result), result["at"]))
    if result["broken"]:
        logger.warning("self-check: %d of %d everyday phrases don't work: %s", len(result["broken"]), result["checked"],
                       "; ".join(f"{b['said']} ({b['tool']}): {b['why']}" for b in result["broken"][:10]))
    else:
        logger.info("self-check: all %d everyday phrases work", result["checked"])
    return result


async def last(db: Any) -> Optional[Dict[str, Any]]:
    kept = await db.fetch_value("SELECT value FROM saved_state WHERE key = ?", (KEY,), default="")
    try:
        result = json.loads(kept) if kept else None
    except ValueError:
        return None
    return result if isinstance(result, dict) else None


async def tick(registry: Any, db: Any, now: Optional[datetime] = None) -> bool:
    """Run tonight's, if it's due and hasn't been. Whether it ran."""
    now = now or datetime.now()
    before = await last(db)
    if now.hour < AFTER_HOUR or (before or {}).get("day") == now.strftime("%Y-%m-%d"):
        return False
    await run(registry, db)
    return True


async def loop(registry: Any, db: Any) -> None:
    await asyncio.sleep(120)                # not while starting up
    while True:
        try:
            await tick(registry, db)
        except Exception:
            logger.exception("the nightly self-check failed")
        await asyncio.sleep(LOOK_EVERY_S)


async def brief_line(db: Any, now: Optional[datetime] = None) -> str:
    """One line for the morning brief, "" when everything works."""
    result = await last(db)
    if not result or not result.get("broken") or result.get("day") != (now or datetime.now()).strftime("%Y-%m-%d"):
        return ""
    broken = result["broken"]
    first = truncate(broken[0]["said"], 60)
    return (f"🔧 Self-check: {len(broken)} of my {result['checked']} everyday phrases stopped working, like “{first}”. "
            "Say “check your phrases” for the list.")


def describe(result: Dict[str, Any]) -> str:
    broken = result.get("broken") or []
    if not broken:
        return f"All {result['checked']} everyday phrases still reach the right command."
    lines = [f"- “{b['said']}”: {b['why']}" for b in broken[:12]]
    more = f"\n…and {len(broken) - 12} more." if len(broken) > 12 else ""
    return (f"{len(broken)} of {result['checked']} everyday phrases don't work right now:\n" + "\n".join(lines) + more)
