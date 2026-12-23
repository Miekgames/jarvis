"""Proactive mode (3.0): JARVIS speaks up by itself about what needs the owner and that nothing else says.

  * an OK it's waiting for: something it asked to do (send an email, delete a file) still waiting after a minute
    and a half -- the card is on the screen, but they may not be looking at it;
  * homework due tomorrow, from the school mail (services/school_due.py), once, in the afternoon or evening;
  * the PC running out of space: the system drive under 5 GB or 5% free, once a day.

Each is said once (what was said is kept, so a restart doesn't say it again), by the same rules as the rest of
speaking up (services/announcer.py): its own switch, the main switch, quiet hours, not in a call, a game,
something full screen or a focus session, from the PC when they're at it, otherwise the app on their phone.
It never acts on any of it: an OK is still theirs to give on the card.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..core.util import parse_iso, truncate

logger = logging.getLogger("jarvis.needs_you")

LOOK_EVERY_S = 120
WAITING_AFTER_S = 90
WAITING_UP_TO_S = 2 * 3600
DUE_FROM, DUE_TO = 15, 21              # the hours homework due tomorrow is said in
DISK_LOW_GB, DISK_LOW_SHARE = 5.0, 0.05
SAID = "needs_you_said"                # {key: when it was said}
KEEP_DAYS = 3


def system_drive() -> str:
    return (os.environ.get("SystemDrive", "C:") + "\\") if os.name == "nt" else "/"


class NeedsYou:
    def __init__(self, services: Dict[str, Any], settings_store, announcer,
                 disk: Callable[[str], Tuple[int, int, int]] = shutil.disk_usage) -> None:
        self.services, self.settings_store, self.announcer, self.disk = services, settings_store, announcer, disk
        self._watching: Optional[asyncio.Task] = None

    # -- what needs them ----------------------------------------------------------------------------------------
    async def waiting(self, now: datetime) -> List[Tuple[str, str, str]]:
        db = self.services.get("db")
        if db is None:
            return []
        rows = await db.fetch_all("SELECT id, ts, summary FROM confirmations WHERE status = 'pending' ORDER BY ts ASC LIMIT 20")
        out = []
        for row in rows:
            asked = parse_iso(row["ts"])
            if asked is None:
                continue
            waited = (now - asked).total_seconds()
            if WAITING_AFTER_S <= waited <= WAITING_UP_TO_S:
                out.append(("waiting", f"waiting:{row['id']}",
                            f"I'm waiting for your OK: {truncate(' '.join(str(row['summary'] or '').split()), 120)}"))
        return out[:1]

    async def due(self, now: datetime) -> List[Tuple[str, str, str]]:
        local = now.astimezone()
        if not DUE_FROM <= local.hour < DUE_TO:
            return []
        mail = self.services.get("mail_watch")
        if mail is None or not getattr(mail, "connected", lambda: False)():
            return []
        try:
            found = await mail.due_soon(days=2)
        except Exception:
            logger.debug("couldn't read what's due", exc_info=True)
            return []
        tomorrow = (local.date() + timedelta(days=1)).isoformat()
        out = []
        for item in found.get("due") or []:
            if item.get("due") != tomorrow:
                continue
            what = truncate(item.get("title") or "", 70)
            course = f" for {truncate(item['course'], 40)}" if item.get("course") else ""
            at = f" at {item['time']}" if item.get("time") else ""
            out.append(("due", f"due:{tomorrow}:{what.lower()}", f"{what}{course} is due tomorrow{at}."))
        return out[:3]

    async def space(self, now: datetime) -> List[Tuple[str, str, str]]:
        drive = system_drive()
        try:
            total, _used, free = self.disk(drive)
        except Exception:
            return []
        if not total or (free / 1e9 >= DISK_LOW_GB and free / total >= DISK_LOW_SHARE):
            return []
        left = f"{free / 1e9:.1f} GB" if free < 10e9 else f"{free / 1e9:.0f} GB"
        return [("pc", f"disk:{now.astimezone().date().isoformat()}",
                 f"Your {drive.rstrip(chr(92)).rstrip('/') or 'main'} drive is almost full: {left} left. "
                 "It's under System, Reliability.")]

    # -- saying it, once ----------------------------------------------------------------------------------------
    async def look(self, now: Optional[datetime] = None) -> List[str]:
        """Say what needs them that hasn't been said. Returns what was said."""
        now = now or datetime.now().astimezone()
        settings = await self.announcer.settings()
        if not settings.get("on", True):
            return []
        said: Dict[str, str] = dict(await self.settings_store.get(SAID, {}) or {})
        cutoff = (now - timedelta(days=KEEP_DAYS)).isoformat()
        said = {k: v for k, v in said.items() if v >= cutoff}
        out: List[str] = []
        for finder, kind in ((self.waiting, "waiting"), (self.due, "due"), (self.space, "pc")):
            if not settings.get(kind, True):
                continue
            try:
                found = await finder(now)
            except Exception:
                logger.debug("couldn't look for %s", kind, exc_info=True)
                continue
            for kind_found, key, text in found:
                if key in said:
                    continue
                where = await self.announcer.speak(kind_found, text, now)
                if not where:
                    break                       # they can't hear it now (busy, quiet hours): said when they can
                said[key] = now.isoformat()
                out.append(text)
                await self._note(kind_found, text)
        await self.settings_store.set(SAID, said, actor="jarvis")
        return out

    async def _note(self, kind: str, text: str) -> None:
        """Homework and disk space go on the notifications list too; an OK is already on its card."""
        notifications = self.services.get("notifications")
        if notifications is None or kind == "waiting":
            return
        try:
            await notifications.create("Due tomorrow" if kind == "due" else "Running out of space", text,
                                       "normal", source="due" if kind == "due" else "disk",
                                       action={"panel": "notifications"})
        except Exception:
            logger.debug("couldn't add the notification", exc_info=True)

    def watch(self) -> None:
        if self._watching is None or self._watching.done():
            self._watching = asyncio.ensure_future(self._watch())

    async def _watch(self) -> None:
        await asyncio.sleep(60)
        while True:
            try:
                await self.look()
            except Exception:
                logger.debug("proactive mode couldn't look", exc_info=True)
            await asyncio.sleep(LOOK_EVERY_S)

    async def close(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            try:
                await self._watching
            except (asyncio.CancelledError, Exception):
                pass
            self._watching = None
