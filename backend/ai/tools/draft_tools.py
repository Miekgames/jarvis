"""Drafts you approve (3.0, the owner's list 24), by saying it: "pencil in dinner with Sam on Friday at 7",
"show my drafts", "send it", "add it", "discard the email to Sam". Emails are drafted with draft_message; this
adds calendar drafts and the way to look at, send, add or drop them. Sending always asks first, showing the exact
text; the card on the screen (components/DraftsCard.tsx) does the same by its Send and Add buttons.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_SHOW = re.compile(r"(?:show|list|open|see)\s+(?:me\s+)?(?:my\s+|the\s+|all\s+(?:my\s+)?)?drafts|"
                   r"what\s+drafts\s+(?:do\s+i\s+have|are\s+there)|(?:my|the)\s+drafts", re.I)


def drafts_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    if _SHOW.fullmatch(said):
        return "drafts_waiting", {}
    return None


def register(registry: ToolRegistry) -> None:
    from ...services.drafts import DraftError, said_list

    def _drafts(ctx):
        return ctx.get("drafts")

    @registry.add(
        "draft_event",
        "Write a calendar event as a DRAFT for the owner to check, without adding it: 'pencil in dinner with Sam "
        "on Friday at 7', 'draft the meeting from Sam's email for me to look at', 'put it in as a draft'. `words` "
        "is the event as said ('dinner with Sam on Friday at 7pm'). It waits on the screen with Add and Discard. "
        "To add an event straight away, use calendar_create.",
        {"type": "object", "properties": {
            "words": {"type": "string", "description": "The event in words: name, day, time"},
            "note": {"type": "string", "description": "Where it came from, e.g. 'from Sam's email'"},
        }, "required": ["words"]},
        permission="calendar.read",
        category="calendar draft pencil event check later",
    )
    async def draft_event(ctx, words: str, note: str = ""):
        drafts = _drafts(ctx)
        if drafts is None:
            return fail("Drafts aren't running.")
        try:
            item = await drafts.save_event(words, note)
        except DraftError as exc:
            return fail(str(exc))
        return ok({"draft": item}, f"Drafted, not added: **{item['when']}**. It's on the screen with Add and "
                                   "Discard; say “add it” when it's right.")

    @registry.add(
        "drafts_waiting",
        "The emails and calendar events drafted and waiting for the owner's OK: 'show my drafts', 'what drafts "
        "do I have'. Puts them on the screen with Send / Add and Discard.",
        {"type": "object", "properties": {}},
        permission="contacts.read",
        category="drafts waiting email calendar approve",
    )
    async def drafts_waiting(ctx):
        drafts = _drafts(ctx)
        if drafts is None:
            return fail("Drafts aren't running.")
        items = await drafts.waiting()
        mailbox = 0
        mail = ctx.get("assistant_mail")
        if mail is not None and getattr(getattr(mail, "account", None), "connected", False):
            try:
                mailbox = len(await mail.drafts())
            except Exception:
                mailbox = 0
        if items:
            from ...core.events import bus

            bus.publish("drafts.changed", {"show": True}, source="drafts")
        return ok({"drafts": items}, said_list(items, mailbox))

    def _prepare(kind: str):
        async def prepare(ctx, arguments: Dict[str, Any]):
            drafts = _drafts(ctx)
            if drafts is None:
                return fail("Drafts aren't running.")
            item = await drafts.find(str(arguments.get("which") or ""), kind)
            if item is None:
                return fail("There's no draft like that waiting. Say “show my drafts” to see them.")
            # What the owner is asked about is the stored draft, word for word -- never the model's retelling.
            if kind == "email":
                return {"which": arguments.get("which", ""), "draft_id": item["id"],
                        "to": item["to_address"] or item["to"], "subject": item["subject"], "body": item["body"]}
            return {"which": arguments.get("which", ""), "draft_id": item["id"], "when": item["when"],
                    "words": item["body"]}
        return prepare

    def _send_summary(arguments: Dict[str, Any]) -> str:
        body = str(arguments.get("body") or "")
        return (f"Send this email to {arguments.get('to') or '(no address)'}: “{arguments.get('subject') or '(no subject)'}”?"
                f"\n\n{body[:600]}{'…' if len(body) > 600 else ''}")

    @registry.add(
        "send_draft",
        "Send one of the owner's waiting email drafts: 'send it', 'send the draft to Sam', 'send the second one'. "
        "`which` is its number or words from who it's to or what it's about; empty = the newest. The owner is "
        "shown the exact text and must say yes; never say it was sent unless this reports it.",
        {"type": "object", "properties": {"which": {"type": "string"}}},
        permission="email.send",
        risk=Risk.HIGH,
        confirm_summary=_send_summary,
        prepare=_prepare("email"),
        category="email draft send approve",
    )
    async def send_draft(ctx, which: str = "", draft_id: str = "", to: str = "", subject: str = "",
                         body: str = ""):
        drafts = _drafts(ctx)
        try:
            done = await drafts.send(draft_id, to=to, subject=subject, body=body)
        except DraftError as exc:
            return fail(str(exc))
        return ok({"sent": done["sent"]}, done["said"])

    @registry.add(
        "add_draft_event",
        "Add one of the owner's waiting calendar drafts to the calendar: 'add it', 'add the dinner', 'yes put it "
        "in'. `which` is its number or words from it; empty = the newest.",
        {"type": "object", "properties": {"which": {"type": "string"}}},
        permission="calendar.write",
        risk=Risk.MEDIUM,
        confirm_summary=lambda arguments: f"Add to the calendar: {arguments.get('when') or arguments.get('words')}?",
        prepare=_prepare("calendar"),
        category="calendar draft add approve event",
    )
    async def add_draft_event(ctx, which: str = "", draft_id: str = "", when: str = "", words: str = ""):
        drafts = _drafts(ctx)
        try:
            done = await drafts.add(draft_id)
        except DraftError as exc:
            return fail(str(exc))
        return ok({"event": done["event"]}, done["said"])

    @registry.add(
        "discard_draft",
        "Drop one of the owner's waiting drafts (email or calendar) without sending or adding it: 'discard the "
        "draft', 'bin the email to Sam', 'forget the dinner one'.",
        {"type": "object", "properties": {"which": {"type": "string"}}},
        permission="contacts.read",
        category="draft discard drop delete email calendar",
    )
    async def discard_draft(ctx, which: str = ""):
        drafts = _drafts(ctx)
        if drafts is None:
            return fail("Drafts aren't running.")
        item = await drafts.find(which)
        if item is None:
            return fail("There's no draft like that waiting.")
        try:
            done = await drafts.discard(item["id"])
        except DraftError as exc:
            return fail(str(exc))
        return ok({"discarded": item["id"]}, done["said"])
