"""Drafts you approve (3.0, the owner's list 24): emails and calendar events JARVIS has written but not sent or
added. They wait on the screen (components/DraftsCard.tsx) with Send / Add and Discard, and the owner can change
the words first. Nothing is sent and nothing lands in the calendar until the owner presses Send or Add on the exact
text, or says yes to it when asked (send_draft always asks).

Kept in the communications table: status 'draft', channel 'email' or 'calendar'. Sending marks one 'sent', adding
'added', discarding 'discarded' -- not deleted, so what happened can still be looked at. Each is audited.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from ..core.util import new_id, now_iso
from ..db.database import dumps, loads

logger = logging.getLogger("jarvis.drafts")

KINDS = ("email", "calendar")
_ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
            "fifth": 5, "5th": 5, "last": -1, "latest": 1, "newest": 1}
_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")


class DraftError(ValueError):
    """Said to the owner as it is: why a draft wasn't sent or added (it's kept)."""


def _event(words: str):
    """The calendar event in these words, or the reason it can't be read (calendar_create's own reading)."""
    from ..ai.tools.calendar_tools import _built

    made = _built({"words": words})
    if isinstance(made, str):
        raise DraftError(made)
    if made.start < datetime.now().astimezone() - timedelta(minutes=1) and not made.repeat and not made.all_day:
        raise DraftError("That time has already gone. Which day did you mean?")
    return made


def _when(made) -> str:
    from ..ai.tools.calendar_tools import describe_new

    return describe_new(made)


class Drafts:
    def __init__(self, db, services: Dict[str, Any]) -> None:
        self.db = db
        self.services = services

    # -- saving ----------------------------------------------------------------
    async def save_email(self, to: str, body: str, subject: str = "", reply_to: str = "",
                         contact: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not (body or "").strip():
            raise DraftError("The email has no text.")
        address = (contact or {}).get("email") or ""
        if not address and _ADDRESS.fullmatch((to or "").strip()):
            address = to.strip()
        draft_id = new_id("cmm")
        meta = {"to": to, "to_address": address, "reply_to": reply_to, "kind": "email"}
        await self.db.execute(
            "INSERT INTO communications (id, ts, contact_id, channel, direction, subject, body, status, meta)"
            " VALUES (?,?,?,?,'outbound',?,?, 'draft', ?)",
            (draft_id, now_iso(), (contact or {}).get("id"), "email", subject or "", body, dumps(meta)))
        self._changed(show=True)
        return await self.get(draft_id)

    async def save_event(self, words: str, note: str = "") -> Dict[str, Any]:
        made = _event(words)
        draft_id = new_id("cmm")
        meta = {"kind": "calendar", "note": note}
        await self.db.execute(
            "INSERT INTO communications (id, ts, contact_id, channel, direction, subject, body, status, meta)"
            " VALUES (?,?,NULL,'calendar','outbound',?,?, 'draft', ?)",
            (draft_id, now_iso(), made.title, words.strip(), dumps(meta)))
        self._changed(show=True)
        return await self.get(draft_id)

    # -- reading ---------------------------------------------------------------
    @staticmethod
    def _item(row: Dict[str, Any], number: int = 0) -> Dict[str, Any]:
        meta = loads(row.get("meta"), {}) or {}
        item = {"id": row["id"], "number": number, "kind": row["channel"], "ts": row["ts"],
                "subject": row.get("subject") or "", "body": row.get("body") or "", "status": row["status"]}
        if row["channel"] == "email":
            item.update(to=meta.get("to") or meta.get("to_address") or "", to_address=meta.get("to_address") or "",
                        reply_to=meta.get("reply_to") or "")
        else:
            try:
                item["when"] = _when(_event(item["body"]))
            except DraftError as exc:
                item["when"] = ""
                item["problem"] = str(exc)
            item["note"] = meta.get("note") or ""
        return item

    async def waiting(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT * FROM communications WHERE status = 'draft' AND channel IN ('email','calendar') "
            "ORDER BY ts DESC, rowid DESC LIMIT 20")
        return [self._item(row, n) for n, row in enumerate(rows, 1)]

    async def get(self, draft_id: str) -> Optional[Dict[str, Any]]:
        row = await self.db.fetch_one("SELECT * FROM communications WHERE id = ?", (draft_id,))
        if row is None or row["channel"] not in KINDS:
            return None
        return self._item(row)

    async def find(self, which: str = "", kind: str = "") -> Optional[Dict[str, Any]]:
        """A waiting draft by its number ("2", "the second"), by words in who it's to or what it's about ("the
        one to Sam", "the dinner"), or the only one there is ("it", "the draft")."""
        items = [i for i in await self.waiting() if not kind or i["kind"] == kind]
        if not items:
            return None
        said = " ".join((which or "").lower().replace("’", "'").split())
        said = re.sub(r"\b(?:the|my|a|an|draft|drafts|email|event|one|it|this|that|please|number|no\.?)\b", " ", said)
        said = " ".join(said.split())
        if not said:
            return items[0]               # "send it": the newest; the owner still sees its exact text first
        if said.isdigit():
            n = int(said)
            return items[n - 1] if 1 <= n <= len(items) else None
        if said in _ORDINAL:
            n = _ORDINAL[said]
            return items[n] if n == -1 else (items[n - 1] if n <= len(items) else None)
        said = re.sub(r"^(?:to|for|about|with)\s+", "", said)
        words = [w for w in re.findall(r"[a-z0-9@.']+", said) if len(w) > 1 and w not in {"to", "for", "about"}]
        best, best_hits = None, 0
        for item in items:
            text = " ".join([item.get("to", ""), item.get("to_address", ""), item["subject"], item["body"]]).lower()
            hits = sum(1 for w in words if w in text)
            if hits > best_hits:
                best, best_hits = item, hits
        return best

    # -- the owner's OK ----------------------------------------------------------
    async def update(self, draft_id: str, to: Optional[str] = None, subject: Optional[str] = None,
                     body: Optional[str] = None) -> Dict[str, Any]:
        row = await self._draft(draft_id)
        meta = loads(row.get("meta"), {}) or {}
        if to is not None and row["channel"] == "email":
            meta["to"] = to.strip()
            if _ADDRESS.search(to):
                meta["to_address"] = ", ".join(_ADDRESS.findall(to))
        await self.db.execute(
            "UPDATE communications SET subject = ?, body = ?, meta = ? WHERE id = ?",
            (row["subject"] if subject is None else subject.strip(), row["body"] if body is None else body,
             dumps(meta), draft_id))
        return await self.get(draft_id)

    async def send(self, draft_id: str, to: Optional[str] = None, subject: Optional[str] = None,
                   body: Optional[str] = None) -> Dict[str, Any]:
        """The owner pressed Send on this exact text, or said yes to it: that is the approval."""
        row = await self._draft(draft_id)
        if row["channel"] != "email":
            raise DraftError("That one is a calendar event: it's added, not sent.")
        self._allowed("email.send", "Sending email")
        item = await self.update(draft_id, to, subject, body)
        account = self.services.get("email")
        if account is None or not getattr(account, "connected", False):
            raise DraftError("Email isn't connected, so it wasn't sent (Email in JARVIS's menu). The draft is kept.")
        address = item["to_address"] or (", ".join(_ADDRESS.findall(item["to"])) if _ADDRESS.search(item["to"]) else "")
        if not address:
            raise DraftError(f"I don't have an email address for “{item['to']}”, so it wasn't sent. Put the "
                             "address in the To box. The draft is kept.")
        try:
            sent = await account.send(to=address, subject=item["subject"], body=item["body"],
                                      reply_to=item["reply_to"])
        except Exception as exc:
            await self._audit("draft.send", address, {"draft": draft_id}, result="failed")
            raise DraftError(f"It wasn't sent: {exc}. The draft is kept.")
        await self._mark(draft_id, "sent")
        await self._audit("draft.send", address, {"draft": draft_id, "subject": sent.get("subject", "")})
        return {"said": f"Sent to {', '.join(sent.get('to') or [address])}: “{sent.get('subject') or '(no subject)'}”.",
                "sent": sent}

    async def add(self, draft_id: str, words: Optional[str] = None) -> Dict[str, Any]:
        """The owner pressed Add on these words, or said yes to them."""
        row = await self._draft(draft_id)
        if row["channel"] != "calendar":
            raise DraftError("That one is an email: it's sent, not added.")
        self._allowed("calendar.write", "Changing the calendar")
        if words is not None and words.strip():
            await self.update(draft_id, body=words.strip())
            row = await self._draft(draft_id)
        calendar = self.services.get("calendar")
        if calendar is None:
            raise DraftError("The calendar isn't running. The draft is kept.")
        made = _event(row["body"])
        args = made.args()
        record = await calendar.create(title=args["title"], start_at=args["start_at"], end_at=args["end_at"],
                                       all_day=args["all_day"], repeat=args["repeat"], alert=args["alert"],
                                       location=args["location"])
        await self._mark(draft_id, "added", event_id=record.get("id"))
        await self._audit("draft.add", made.title, {"draft": draft_id, "event": record.get("id")})
        return {"said": f"Added: {_when(made)}.", "event": record}

    async def discard(self, draft_id: str) -> Dict[str, Any]:
        row = await self._draft(draft_id)
        await self._mark(draft_id, "discarded")
        await self._audit("draft.discard", row.get("subject") or row["channel"], {"draft": draft_id})
        return {"said": "Discarded the " + ("email." if row["channel"] == "email" else "event.")}

    # -- inside ----------------------------------------------------------------
    async def _draft(self, draft_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM communications WHERE id = ?", (draft_id,))
        if row is None or row["channel"] not in KINDS:
            raise DraftError("There's no draft like that.")
        if row["status"] != "draft":
            raise DraftError(f"That one was already {row['status']}.")
        return row

    def _allowed(self, key: str, what: str) -> None:
        """A press on the card goes through the same switches as saying it: a revoked permission holds at once."""
        permissions = self.services.get("permissions")
        if permissions is not None and not permissions.allowed(key):
            raise DraftError(f"{what} is switched off in Permissions, so nothing was done. The draft is kept.")

    async def _mark(self, draft_id: str, status: str, **extra: Any) -> None:
        row = await self.db.fetch_one("SELECT meta FROM communications WHERE id = ?", (draft_id,))
        meta = loads((row or {}).get("meta"), {}) or {}
        meta.update(extra, done_at=now_iso())
        await self.db.execute("UPDATE communications SET status = ?, meta = ? WHERE id = ?",
                              (status, dumps(meta), draft_id))
        self._changed()

    async def _audit(self, event: str, subject: str, detail: Dict[str, Any], result: str = "ok") -> None:
        audit = self.services.get("audit")
        if audit is None:
            return
        try:
            await audit.record(event, subject=subject, detail=detail, result=result)
        except Exception:
            logger.debug("couldn't audit %s", event, exc_info=True)

    @staticmethod
    def _changed(show: bool = False) -> None:
        from ..core.events import bus

        bus.publish("drafts.changed", {"show": show}, source="drafts")


def said_list(items: List[Dict[str, Any]], mailbox_waiting: int = 0) -> str:
    if not items:
        text = "No drafts are waiting."
    else:
        lines = []
        for item in items[:6]:
            if item["kind"] == "email":
                lines.append(f"{item['number']}. Email to **{item['to'] or '(no one yet)'}**"
                             + (f": “{item['subject']}”" if item["subject"] else "")
                             + f" — {' '.join(item['body'].split())[:80]}")
            else:
                lines.append(f"{item['number']}. Event: **{item['when'] or item['body']}**"
                             + (f" ({item['problem']})" if item.get("problem") else ""))
        text = (f"{len(items)} draft{'s' if len(items) != 1 else ''} waiting for your OK — on the screen with "
                "Send / Add and Discard:\n" + "\n".join(lines))
    if mailbox_waiting:
        text += (f"\nJARVIS's own mailbox also has {mailbox_waiting} repl{'ies' if mailbox_waiting != 1 else 'y'} "
                 "waiting (“show the waiting replies”).")
    return text
