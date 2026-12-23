"""Scheduled messages (3.0, idea 55): "text Sam happy birthday tomorrow at 9", "email the landlord at 8 tomorrow
morning saying the rent's in", "what messages are scheduled?", "cancel the text to Sam".

* **Asked first, always.** The card shows how it goes (email or text), who, the exact words and when
  (ai/tools/scheduled_message_tools.py, registry.ALWAYS_ASK). That yes is for that one message at that time, so
  at the time it goes without asking again -- the point of scheduling it.
* **Sent here, not by a tool.** Nothing the AI can call sends one: this service does, and only a message the
  owner said yes to, only once, and only when its time has come. More than half an hour late (the PC was off or
  asleep) it isn't sent: the owner is told, and can schedule it again.
* **Kept sealed** (security/vault.py) in the "scheduled_messages" setting, and each one sent, failed, missed or
  cancelled goes in the audit log. Up to 30 wait at once.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.util import new_id
from ..security.vault import protect, reveal

logger = logging.getLogger("jarvis.scheduled_messages")

SETTING = "scheduled_messages"
CHANNELS = {"email": "an email", "text": "a text"}
LATE = timedelta(minutes=30)          # later than this, it isn't sent
EVERY_S = 20
MOST_WAITING = 30
KEEP_DONE = 30                         # sent, failed, missed and cancelled ones kept to look back on
SEALED = ("to", "shown_to", "subject", "words")

Send = Callable[[Dict[str, Any]], Awaitable[str]]


class ScheduledMessageError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now()


def when_words(at: datetime, now: datetime) -> str:
    """"today at 9:00 AM", "tomorrow at 7:30 PM", "Friday 26 Dec at 9:00 AM"."""
    clock = at.strftime("%I:%M %p").lstrip("0")
    days = (at.date() - now.date()).days
    if days == 0:
        return f"today at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    return f"{at.strftime('%A')} {at.day} {at.strftime('%b')} at {clock}"


class ScheduledMessages:
    def __init__(self, settings_store: Any, senders: Optional[Dict[str, Send]] = None, notifications: Any = None,
                 audit: Any = None, clock: Callable[[], datetime] = _now) -> None:
        self.store = settings_store
        self.senders = dict(senders or {})
        self.notifications = notifications
        self.audit = audit
        self.clock = clock
        self._made_lock: Optional[asyncio.Lock] = None    # made on first use (Python 3.9 ties a lock to a loop)

    # -- keeping them ------------------------------------------------------------------------------------------
    def _lock(self) -> asyncio.Lock:
        if self._made_lock is None:
            self._made_lock = asyncio.Lock()
        return self._made_lock

    async def _rows(self) -> List[Dict[str, Any]]:
        rows = await self.store.get(SETTING, []) or []
        out = []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("id"):
                out.append({**row, **{key: reveal(row.get(key, "")) for key in SEALED}})
        return out

    async def _save(self, rows: List[Dict[str, Any]]) -> None:
        waiting = [r for r in rows if r["status"] == "waiting"]
        done = sorted((r for r in rows if r["status"] != "waiting"), key=lambda r: r.get("done_at", ""), reverse=True)
        kept = waiting + done[:KEEP_DONE]
        await self.store.set(SETTING, [{**r, **{key: protect(r.get(key, "")) for key in SEALED}} for r in kept],
                             actor="jarvis")

    async def all(self, waiting_only: bool = True) -> List[Dict[str, Any]]:
        rows = await self._rows()
        rows = [r for r in rows if r["status"] == "waiting"] if waiting_only else rows
        return sorted(rows, key=lambda r: r["at"])

    def say(self, row: Dict[str, Any]) -> str:
        at = datetime.fromisoformat(row["at"])
        about = f" “{row['subject']}”" if row.get("subject") else ""
        return f"{CHANNELS[row['channel']]} to {row['shown_to']}{about} {when_words(at, self.clock())}: “{row['words']}”"

    async def add(self, channel: str, to: str, words: str, at: datetime, shown_to: str = "",
                  subject: str = "") -> Dict[str, Any]:
        """One the owner said yes to (the card was the ask)."""
        if channel not in CHANNELS:
            raise ScheduledMessageError("A message can be scheduled as an email or a text.")
        words = (words or "").strip()
        if not words or not (to or "").strip():
            raise ScheduledMessageError("A scheduled message needs who it's to and what it says.")
        if at <= self.clock():
            raise ScheduledMessageError("That time has already gone. Say when it should go.")
        async with self._lock():
            rows = await self._rows()
            if sum(1 for r in rows if r["status"] == "waiting") >= MOST_WAITING:
                raise ScheduledMessageError(f"There are {MOST_WAITING} messages waiting already; cancel one first.")
            row = {"id": new_id("smsg"), "channel": channel, "to": to.strip(), "shown_to": (shown_to or to).strip(),
                   "subject": (subject or "").strip(), "words": words, "at": at.isoformat(timespec="seconds"),
                   "status": "waiting", "made_at": self.clock().isoformat(timespec="seconds"), "done_at": "", "result": ""}
            rows.append(row)
            await self._save(rows)
        return row

    async def find(self, which: str) -> Optional[Dict[str, Any]]:
        """"1", "the text to Sam", "Sam", "the email to the landlord"."""
        waiting = await self.all()
        said = " ".join((which or "").lower().split())
        if not waiting:
            return None
        if not said or said in ("it", "that", "that one", "the message", "my message"):
            return waiting[0] if len(waiting) == 1 else None
        number = said.lstrip("#").removeprefix("number ").strip()
        if number.isdigit():
            n = int(number)
            return waiting[n - 1] if 1 <= n <= len(waiting) else None
        for row in waiting:
            names = " ".join([row["shown_to"], row["to"], row["subject"], row["words"]]).lower()
            channel = "email" if "email" in said or "mail" in said else "text" if "text" in said else ""
            words = [w for w in said.replace("the ", " ").replace(" to ", " ").split()
                     if w not in ("text", "email", "mail", "message", "scheduled", "one", "my", "for")]
            if (not channel or row["channel"] == channel) and words and all(w in names for w in words):
                return row
        return None

    async def cancel(self, which: str) -> Dict[str, Any]:
        async with self._lock():
            row = await self.find(which)
            if row is None:
                raise ScheduledMessageError("I can't tell which scheduled message you mean. Say “what messages are "
                                            "scheduled?” to see them, then cancel one by its number.")
            rows = await self._rows()
            for r in rows:
                if r["id"] == row["id"]:
                    r.update(status="cancelled", done_at=self.clock().isoformat(timespec="seconds"))
            await self._save(rows)
        await self._audit("cancelled", row)
        return row

    # -- sending -----------------------------------------------------------------------------------------------
    async def send_due(self) -> List[Dict[str, Any]]:
        """Send each waiting message whose time has come (each one once); tell the owner how each went."""
        now = self.clock()
        finished = []
        async with self._lock():
            rows = await self._rows()
            due = [r for r in rows if r["status"] == "waiting" and datetime.fromisoformat(r["at"]) <= now]
            for row in due:                                  # marked first: never sent twice, even if sending hangs
                row.update(status="sending")
            if due:
                await self._save(rows)
        for row in due:
            late = now - datetime.fromisoformat(row["at"])
            if late > LATE:
                status, result = "missed", (f"It wasn't sent: JARVIS wasn't running at {row['at'][11:16]} "
                                            f"({int(late.total_seconds() // 60)} minutes ago).")
            else:
                sender = self.senders.get(row["channel"])
                try:
                    if sender is None:
                        raise ScheduledMessageError(f"Sending {CHANNELS[row['channel']]} isn't available.")
                    status, result = "sent", await sender(row)
                except Exception as exc:                     # the owner hears it wasn't sent, and why
                    status, result = "failed", f"It was NOT sent: {str(exc).rstrip('.')}."
            row.update(status=status, result=result, done_at=self.clock().isoformat(timespec="seconds"))
            finished.append(row)
        if finished:
            async with self._lock():
                rows = await self._rows()
                by_id = {r["id"]: r for r in finished}
                await self._save([by_id.get(r["id"], r) for r in rows])
            for row in finished:
                await self._audit(row["status"], row)
                await self._tell(row)
        return finished

    async def recover(self) -> None:
        """At start: one left "sending" (JARVIS stopped mid-send) may or may not have gone, so it isn't sent again."""
        async with self._lock():
            rows = await self._rows()
            stuck = [r for r in rows if r["status"] == "sending"]
            for row in stuck:
                row.update(status="failed", done_at=self.clock().isoformat(timespec="seconds"),
                           result="JARVIS stopped while sending it, so it may not have gone. It wasn't sent again.")
            if stuck:
                await self._save(rows)
        for row in stuck:
            await self._audit("failed", row)
            await self._tell(row)

    async def loop(self) -> None:
        await self.recover()
        while True:
            try:
                await self.send_due()
            except Exception:
                logger.exception("sending scheduled messages failed")
            await asyncio.sleep(EVERY_S)

    async def _tell(self, row: Dict[str, Any]) -> None:
        if self.notifications is None:
            return
        what = f"{CHANNELS[row['channel']].split(' ', 1)[1]} to {row['shown_to']}"
        title = {"sent": f"Sent your scheduled {what}", "failed": f"Your scheduled {what} wasn't sent",
                 "missed": f"Your scheduled {what} wasn't sent"}[row["status"]]
        body = row["result"] if row["status"] != "sent" else f"“{row['words'][:200]}”. {row['result']}"
        try:
            await self.notifications.create(title=title, body=body, priority="normal" if row["status"] == "sent" else "high",
                                            source="scheduled_messages")
        except Exception:
            logger.exception("telling the owner about a scheduled message failed")

    async def _audit(self, what: str, row: Dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            await self.audit.record(f"scheduled_message.{what}", subject=f"{row['channel']} to {row['shown_to']}",
                                    detail={"id": row["id"], "at": row["at"], "result": row.get("result", "")},
                                    result="ok" if what in ("sent", "cancelled") else "failed")
        except Exception:
            logger.exception("auditing a scheduled message failed")


def senders_for(services: Dict[str, Any]) -> Dict[str, Send]:
    """How each kind goes: the owner's own email account, and the phone line (off until the owner adds a key)."""
    async def email(row: Dict[str, Any]) -> str:
        account = services.get("email")
        if account is None or not account.connected:
            raise ScheduledMessageError("email isn't connected any more")
        sent = await account.send(to=row["to"], subject=row.get("subject") or "", body=row["words"])
        return f"Sent from {sent['from']} to {', '.join(sent['to'])}."

    async def text(row: Dict[str, Any]) -> str:
        line = services.get("phone_line")
        if line is None:
            raise ScheduledMessageError("texts aren't available")
        sent = await line.send_text(row["to"], row["words"], via="scheduled")
        return f"Texted {sent['to']} ({sent['number']})."

    return {"email": email, "text": text}
