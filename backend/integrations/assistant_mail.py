"""JARVIS's own mailbox: mail forwarded to it gets a drafted reply the owner approves.

Optional, and separate from the owner's own email. The owner makes an email
account for JARVIS (JARVIS can't make accounts), connects it here with an
app password, and forwards mail to it -- one message at a time, or all of it
with their mail provider's forwarding setting. For each message JARVIS:

  1. works out who it's really from (the original sender of a forward),
  2. leaves alone what needs no answer (no-reply senders, newsletters, its
     own mail, delivery reports),
  3. drafts a reply with the AI, written and signed as the owner's AI
     assistant -- never pretending to be the owner,
  4. and waits.

Nothing is ever sent without the owner's approval of that exact text: the
Send button in the Assistant panel, or a yes to the confirmation showing it.
There is no setting that turns this off, no automatic sending, and unattended
work can't send. The owner's own mailbox is never touched.
"""
from __future__ import annotations

import asyncio
import email.utils
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso, parse_iso, truncate

logger = logging.getLogger("jarvis.assistant_mail")

ACCOUNT_FILE = "assistant_email.json"
CHECK_EVERY_S = 60                # codes expire in minutes: look every minute
_FORWARD_MARK = re.compile(r"-{2,}\s*(?:Forwarded message|Original Message)\s*-{2,}|^Begin forwarded message:", re.I | re.M)
_NO_REPLY = re.compile(r"no-?reply|do-?not-?reply|mailer-daemon|postmaster|notifications?@|bounce|newsletter", re.I)
_FORWARD_CONFIRM = re.compile(r"forwarding confirmation|confirm(?:ation)? (?:of )?forwarding|verify.*forward", re.I)
DRAFT = (
    "You are JARVIS, an AI assistant answering email on behalf of {owner}. Write a reply to the "
    "email below, from {owner}'s assistant. Rules: be brief and polite; answer only what you can from "
    "the email and what's known about {owner}; never promise, agree to, pay for or schedule anything "
    "-- say {owner} will confirm; never claim to be {owner}; don't invent facts. End with this "
    "signature on its own lines:\n{signature}\n\nReply with only the email body.\n\n"
    "From: {sender}\nSubject: {subject}\n\n{body}"
)


def original_of(message: Dict[str, Any], owner_address: str) -> Dict[str, str]:
    """Who a message is really from, its subject and its text -- unwrapping a forward."""
    sender, sender_name = message.get("from_address", ""), message.get("from", "")
    subject, body = message.get("subject", ""), message.get("body", "")
    forwarded = bool(_FORWARD_MARK.search(body)) or re.match(r"(?i)^(?:fwd?|fw):", subject or "") is not None
    if forwarded:
        mark = _FORWARD_MARK.search(body)
        inner = body[mark.end():] if mark else body
        found_from = re.search(r"^\s*From:\s*(.+)$", inner, re.I | re.M)
        found_subject = re.search(r"^\s*Subject:\s*(.+)$", inner, re.I | re.M)
        if found_from:
            name, address = email.utils.parseaddr(found_from.group(1).strip())
            if address:
                sender, sender_name = address, name or address
        if found_subject:
            subject = found_subject.group(1).strip()
        else:
            subject = re.sub(r"(?i)^(?:fwd?|fw):\s*", "", subject)
        # The forwarded text starts after the little header block.
        header_end = re.search(r"\n\s*\n", inner)
        body = inner[header_end.end():] if header_end else inner
    return {"address": sender, "name": sender_name or sender, "subject": subject.strip() or "(no subject)",
            "body": body.strip(), "forwarded": "yes" if forwarded else "",
            "by_owner": "yes" if owner_address and message.get("from_address", "").lower() == owner_address.lower() else ""}


_CODE_WORDS = re.compile(r"\b(?:verif(?:y|ication)|activat(?:e|ion)|confirm(?:ation)?|security|one[- ]time|"
                         r"log\s*-?in|sign[- ]?in|2fa|two[- ]factor|passcode|otp|access|authenticat(?:e|ion)|"
                         r"reset\s+(?:your\s+)?password|magic\s+link)\b", re.I)
_CODE = re.compile(r"(?:code|pin|passcode|otp)\s*(?:is|:)?\s*[:\-]?\s*\**\s*([A-Z0-9]{3,4}[- ]?[A-Z0-9]{2,5})\b"
                   r"|\b(\d{4,8})\b", re.I)
_LINK = re.compile(r"https?://\S+", re.I)


def code_in(subject: str, body: str) -> Optional[Dict[str, str]]:
    """A verification/activation/sign-in code (or confirm link) in an email, if it is one."""
    text = f"{subject}\n{body[:4000]}"
    if not _CODE_WORDS.search(text):
        return None
    found: Dict[str, str] = {}
    for m in _CODE.finditer(text):
        value = (m.group(1) or m.group(2) or "").strip()
        if not value:
            continue
        # Years, prices and phone-ish runs aren't codes.
        if m.group(2) and (re.fullmatch(r"(?:19|20)\d{2}", value) or len(value) < 4):
            continue
        if m.group(1) and not re.search(r"\d", value):
            continue
        found["code"] = value
        break
    for link in _LINK.findall(body[:6000]):
        if re.search(r"verif|activat|confirm|magic|login|signin|sign-in|auth|reset", link, re.I):
            found["link"] = link.rstrip(").,>\"'")
            break
    return found or None


def needs_no_reply(original: Dict[str, str], own_address: str) -> str:
    """Why not to answer this one, or ''."""
    address = original["address"].lower()
    if not address:
        return "no sender address"
    if own_address and address == own_address.lower():
        return "it's JARVIS's own mail"
    if _NO_REPLY.search(address):
        return "it's from a no-reply address"
    if re.search(r"\bunsubscribe\b", original["body"][-1500:], re.I):
        return "it looks like a newsletter"
    return ""


class AssistantMail:
    def __init__(self, data_dir, db, settings_store, orchestrator=None, notifications=None,
                 activity=None, audit=None, account=None):
        from .email_account import EmailAccount

        self.account = account or EmailAccount(data_dir, activity, audit, account_file=ACCOUNT_FILE)
        self.db = db
        self.settings_store = settings_store
        self.orchestrator = orchestrator
        self.notifications = notifications
        self.audit = audit
        self._task: Optional[asyncio.Task] = None
        self.last_error = ""
        self.last_check = ""

    # -- settings ------------------------------------------------------------
    async def config(self) -> Dict[str, Any]:
        stored = await self.settings_store.get("assistant_mail", {}) or {}
        return {"on": bool(stored.get("on")), "owner_address": stored.get("owner_address", ""),
                "copy_owner": stored.get("copy_owner", True), "signature": stored.get("signature", ""),
                "started_at": stored.get("started_at", "")}

    async def configure(self, **changes: Any) -> Dict[str, Any]:
        config = dict(await self.settings_store.get("assistant_mail", {}) or {})
        for key in ("on", "owner_address", "copy_owner", "signature"):
            if key in changes and changes[key] is not None:
                config[key] = changes[key]
        if changes.get("on") and not config.get("started_at"):
            config["started_at"] = now_iso()          # only mail from now on, not the whole history
        await self.settings_store.set("assistant_mail", config)
        if config.get("on"):
            await self.start()
        else:
            await self.stop()
        return await self.status()

    async def status(self) -> Dict[str, Any]:
        waiting = await self.db.fetch_value("SELECT COUNT(*) FROM mail_drafts WHERE status = 'waiting'", default=0)
        return {**self.account.describe(), **await self.config(), "waiting": int(waiting or 0),
                "running": self._task is not None and not self._task.done(),
                "last_error": self.last_error, "last_check": self.last_check}

    # -- the loop --------------------------------------------------------------
    async def start(self) -> None:
        if (self._task is None or self._task.done()) and self.account.connected:
            self._task = asyncio.create_task(self._loop(), name="assistant-mail")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def boot(self) -> None:
        if (await self.config())["on"]:
            await self.start()

    async def _loop(self) -> None:
        while True:
            try:
                await self.check()
                self.last_error = ""
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = truncate(str(exc), 300)
                logger.warning("assistant mailbox check failed: %s", exc)
            await asyncio.sleep(CHECK_EVERY_S)

    def _signature(self, config: Dict[str, Any], owner: str) -> str:
        return config.get("signature") or f"JARVIS\nAI assistant to {owner} (this reply was approved by {owner})"

    async def check(self, limit: int = 15) -> List[Dict[str, Any]]:
        """New mail in JARVIS's inbox -> drafts waiting for the owner."""
        config = await self.config()
        if not config["on"] or not self.account.connected:
            return []
        self.last_check = now_iso()
        listing = await self.account.inbox(unread_only=False, limit=limit)
        made = []
        for summary in listing.get("messages", []):
            if await self.db.fetch_one("SELECT id FROM mail_drafts WHERE message_id = ?", (summary["id"],)):
                continue
            arrived, began = parse_iso(summary.get("date") or ""), parse_iso(config["started_at"] or "")
            if arrived is not None and began is not None and arrived < began:
                await self._record(summary["id"], {"address": summary.get("from_address", ""), "name": "",
                                                    "subject": summary.get("subject", ""), "body": ""},
                                   "", "skipped", "arrived before JARVIS's mailbox was switched on")
                continue
            made.append(await self.draft_for(summary["id"], config))
        return [m for m in made if m]

    async def draft_for(self, message_id: str, config: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        config = config or await self.config()
        message = await self.account.read(message_id)
        original = original_of(message, config["owner_address"])
        found = code_in(message.get("subject", ""), message.get("body", ""))
        if found and not _FORWARD_CONFIRM.search(message.get("subject", "")):
            # A verification / activation / sign-in code or link: the owner hears at once.
            await self._record(message_id, original, "", "code", found.get("code") or "link")
            if self.notifications is not None:
                what = f"Code {found['code']}" if found.get("code") else "A confirm link"
                await self.notifications.create(
                    title=f"🔑 {what} from {truncate(original['name'] or original['address'], 40)}",
                    body=(f"{truncate(message.get('subject', ''), 120)}"
                          + (f"\nCode: {found['code']}" if found.get("code") else "")
                          + (f"\nLink: {found['link']}" if found.get("link") else "")
                          + "\nJARVIS never uses codes or opens these links itself; they're for you."),
                    priority="high", source="security", action={"panel": "assist"})
            return None
        if _FORWARD_CONFIRM.search(original["subject"]) or _FORWARD_CONFIRM.search(message.get("subject", "")):
            # The provider checking the owner's forwarding: they confirm it themselves.
            code = re.search(r"\b(\d{6,9})\b", message.get("body", ""))
            await self._record(message_id, original, "", "skipped", "forwarding confirmation")
            if self.notifications is not None:
                await self.notifications.create(
                    title="Mail forwarding: confirm it in your own mailbox",
                    body=("Your mail provider sent JARVIS's mailbox a forwarding confirmation"
                          + (f" with the code {code.group(1)}" if code else "") + ". Confirm it in your own "
                          "mail settings; JARVIS doesn't click confirmation links."),
                    priority="high", source="assistant_mail", action={"panel": "assist"})
            return None
        why = needs_no_reply(original, self.account.address)
        if why:
            await self._record(message_id, original, "", "skipped", why)
            return None
        owner = await self._owner_name()
        draft = ""
        if self.orchestrator is not None:
            try:
                draft = (await self.orchestrator.ask(DRAFT.format(
                    owner=owner, signature=self._signature(config, owner),
                    sender=f"{original['name']} <{original['address']}>", subject=original["subject"],
                    body=truncate(original["body"], 6000)), purpose="conversation")).strip()
            except Exception as exc:
                logger.warning("couldn't draft a reply: %s", exc)
        record = await self._record(message_id, original, draft, "waiting",
                                    "" if draft else "the AI couldn't draft it; write the reply yourself")
        if self.notifications is not None:
            await self.notifications.create(
                title=f"Reply waiting for you: {truncate(original['subject'], 60)}",
                body=f"To {original['name']}. Nothing is sent until you approve it in the Assistant panel "
                     "(or say “show me the waiting replies”).",
                priority="normal", source="assistant_mail", action={"panel": "assist"})
        return record

    async def _owner_name(self) -> str:
        settings = getattr(self.orchestrator, "settings", None)
        personality = await self.settings_store.get("personality", {}) or {}
        return personality.get("address_user_as") or getattr(settings, "OWNER_NAME", "") or "the owner"

    async def _record(self, message_id: str, original: Dict[str, str], draft: str, status: str,
                      note: str = "") -> Dict[str, Any]:
        draft_id = new_id("mdr")
        await self.db.execute(
            "INSERT OR IGNORE INTO mail_drafts (id, message_id, reply_to, reply_name, subject, original, draft, "
            "status, note, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (draft_id, message_id, original.get("address", ""), original.get("name", ""),
             original.get("subject", ""), truncate(original.get("body", ""), 8000), draft, status, note, now_iso()))
        return await self.get(draft_id)

    # -- the owner decides -------------------------------------------------------
    async def get(self, draft_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM mail_drafts WHERE id = ?", (draft_id,))
        return dict(row) if row else {}

    async def drafts(self, status: str = "waiting", limit: int = 30) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM mail_drafts WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                                       (status, limit))
        return [dict(r) for r in rows]

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        waiting = await self.drafts()
        if not words.strip():
            return waiting[0] if len(waiting) == 1 else None
        low = words.lower()
        said = [w for w in re.findall(r"[a-z0-9@.]{3,}", low) if w not in ("the", "reply", "for", "and", "from", "email")]
        hits = [d for d in waiting if said and any(w in (d["reply_name"] + " " + d["reply_to"] + " " + d["subject"]).lower()
                                                   for w in said)]
        return hits[0] if len(hits) == 1 else None

    async def edit(self, draft_id: str, text: str) -> Dict[str, Any]:
        await self.db.execute("UPDATE mail_drafts SET draft = ? WHERE id = ? AND status = 'waiting'", (text, draft_id))
        return await self.get(draft_id)

    async def redraft(self, draft_id: str, how: str) -> Dict[str, Any]:
        item = await self.get(draft_id)
        if not item or item["status"] != "waiting":
            raise ValueError("That reply isn't waiting any more.")
        changed = (await self.orchestrator.ask(
            f"Rewrite this email reply: {how}. Keep the signature and the rules: never promise anything "
            f"for the owner, never claim to be them. Reply with only the new email body.\n\n{item['draft']}",
            purpose="conversation")).strip()
        return await self.edit(draft_id, changed)

    async def discard(self, draft_id: str) -> Dict[str, Any]:
        await self.db.execute("UPDATE mail_drafts SET status = 'discarded', decided_at = ? WHERE id = ? "
                              "AND status = 'waiting'", (now_iso(), draft_id))
        return await self.get(draft_id)

    async def send_approved(self, draft_id: str, approved_text: str) -> Dict[str, Any]:
        """Send exactly the text the owner approved. Called only after their approval."""
        item = await self.get(draft_id)
        if not item or item["status"] != "waiting":
            raise ValueError("That reply isn't waiting any more.")
        if (approved_text or "").strip() != (item["draft"] or "").strip():
            raise ValueError("The reply changed after it was approved; approve the new text.")
        if not approved_text.strip():
            raise ValueError("The reply is empty.")
        config = await self.config()
        subject = item["subject"] if re.match(r"(?i)^re:", item["subject"]) else f"Re: {item['subject']}"
        cc = config["owner_address"] if config["copy_owner"] and config["owner_address"] else ""
        # A forward has no thread to join; a message that came straight in does.
        thread = item["message_id"] if not re.search(r"(?i)^(?:fwd?|fw):", item["subject"]) else ""
        await self.account.send(item["reply_to"], subject, approved_text, cc=cc,
                                reply_to=thread if await self._direct(item) else "")
        await self.db.execute("UPDATE mail_drafts SET status = 'sent', decided_at = ? WHERE id = ?",
                              (now_iso(), draft_id))
        if self.audit is not None:
            await self.audit.record("assistant_mail.sent", subject=item["reply_to"],
                                    detail={"subject": subject, "approved": True})
        return await self.get(draft_id)

    async def _direct(self, item: Dict[str, Any]) -> bool:
        """Was it sent straight to JARVIS (not a forward), so the reply can thread with it?"""
        try:
            message = await self.account.read(item["message_id"])
        except Exception:
            return False
        return message.get("from_address", "").lower() == item["reply_to"].lower()
