"""Scheduled messages by chat (3.0, idea 55): "text Sam happy birthday tomorrow at 9", "email the landlord at 8
tomorrow morning saying the rent's in", "what messages are scheduled?", "cancel the text to Sam".

Each one asks first, always (registry.ALWAYS_ASK): the card shows how it goes, who, the exact words -- a text
signed as from JARVIS, as every text to someone else is -- and when. `prepare` settles all of that before the owner
is asked, so the card is the truth. Sending is services/scheduled_messages.py's, at the time; no tool sends one.
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

CATEGORY = "communication schedule scheduled later send message text email mail timed"


def _when(said: str, now: Optional[datetime] = None):
    """The one time these words mean, or why not."""
    from ...scheduler import phrases

    when = phrases.parse(str(said or ""), now)
    if when is not None and when.kind != "once":
        return None, "A scheduled message goes once. Say one time, like “Friday at 8”. Nothing was scheduled."
    if when is None or when.run_at is None:
        return None, "When should it go? Say a time, like “tomorrow at 9” or “at 6:30 tonight”. Nothing was scheduled."
    if when.run_at <= datetime.now():
        return None, "That time has already gone. Nothing was scheduled."
    return when, ""


_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me))+$", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    return _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")


_LIST = re.compile(r"(?:what|which)\s+(?:messages|texts|emails)\s+(?:are|have\s+i)\s+(?:got\s+)?scheduled|"
                   r"(?:show|list|read)\s+(?:me\s+)?(?:my\s+|the\s+)?scheduled\s+(?:messages|texts|emails)|"
                   r"(?:my\s+)?scheduled\s+(?:messages|texts|emails)", re.I)
_CANCEL = re.compile(r"(?:cancel|stop|don'?t\s+send)\s+(?:the\s+|my\s+)?scheduled\s+(?P<which>(?:text|email|message)\s+to\s+.+|"
                     r"(?:text|email|message)\s+(?:number\s+)?\d+|number\s+\d+)", re.I)


def scheduled_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"what messages are scheduled?", "cancel the scheduled text to Sam"."""
    said = _said(message)
    if _LIST.fullmatch(said):
        return "scheduled_messages", {"action": "list"}
    cancel = _CANCEL.fullmatch(said)
    if cancel:
        which = re.sub(r"^(?:text|email|message)\s+(?:number\s+)?(?=\d)", "", cancel.group("which"), flags=re.I)
        return "scheduled_messages", {"action": "cancel", "which": which}
    return None


def register(registry: ToolRegistry) -> None:
    from ...services.scheduled_messages import CHANNELS, ScheduledMessageError, when_words

    def _service(ctx):
        return ctx.get("scheduled_messages")

    async def _prepare_email(ctx, arguments: Dict[str, Any]):
        from ...integrations.email_account import clean_addresses

        if _service(ctx) is None:
            return fail("Scheduled messages aren't available.")
        account = ctx.get("email")
        if account is None or not account.connected:
            return fail("Email isn't connected yet, so an email can't be scheduled. Nothing was scheduled.")
        try:
            to = ", ".join(clean_addresses(str(arguments.get("to") or "")))
        except Exception as exc:
            return fail(f"{exc} Nothing was scheduled.")
        if not to:
            return fail("Who is the email to? Ask the owner for the address. Nothing was scheduled.")
        if not str(arguments.get("message") or "").strip():
            return fail("The email has no words. Ask the owner what it should say. Nothing was scheduled.")
        when, why = _when(arguments.get("when"))
        if when is None:
            return fail(why)
        return {**arguments, "to": to, "_at": when.run_at.isoformat(timespec="seconds"), "_from": account.address,
                "_when": when_words(when.run_at, datetime.now())}

    def _confirm_email(arguments: Dict[str, Any]) -> str:
        subject = arguments.get("subject") or "(no subject)"
        return (f"Schedule an email from {arguments.get('_from')} to {arguments.get('to')} for {arguments.get('_when')}: "
                f"“{subject}”? It goes then without asking again.\n\n“{str(arguments.get('message') or '').strip()}”")

    @registry.add(
        "schedule_email",
        "Schedule an email to go later from the owner's account: 'email the landlord at 8 tomorrow saying the rent's "
        "in'. `when` is the owner's words for the time. The owner sees the exact email and the time and must approve "
        "it; then it goes at that time without asking again. Use the owner's words. Not for sending now (send_email).",
        {"type": "object", "properties": {
            "to": {"type": "string", "description": "Recipient email address(es)"},
            "subject": {"type": "string"},
            "message": {"type": "string", "description": "The email's words; the owner's exact words when dictated"},
            "when": {"type": "string", "description": "When it should go, in the owner's words: 'tomorrow at 9'"},
        }, "required": ["to", "message", "when"]},
        permission="email.send",
        risk=Risk.HIGH,
        confirm_summary=_confirm_email,
        prepare=_prepare_email,
        category=CATEGORY,
    )
    async def schedule_email(ctx, to: str, message: str, when: str, subject: str = "", **settled: Any):
        try:
            row = await _service(ctx).add("email", to, message, datetime.fromisoformat(settled["_at"]),
                                          shown_to=to, subject=subject)
        except ScheduledMessageError as exc:
            return fail(f"{exc} Nothing was scheduled.")
        return ok({"id": row["id"], "at": row["at"]},
                  f"Scheduled: an email to {row['shown_to']} {settled['_when']}. Say “cancel the email to "
                  f"{row['shown_to']}” to stop it.")

    async def _prepare_text(ctx, arguments: Dict[str, Any]):
        from ...services.phone_line import PhoneLineError, shown_number, signed

        line = ctx.get("phone_line")
        if _service(ctx) is None or line is None:
            return fail("Scheduled texts aren't available.")
        try:
            line._provider()
            name, number = await line.who(str(arguments.get("to") or ""))
        except PhoneLineError as exc:
            return fail(f"{exc} Nothing was scheduled.")
        body = str(arguments.get("message") or "").strip()
        if not body:
            return fail("The text has no words. Ask the owner what it should say. Nothing was scheduled.")
        when, why = _when(arguments.get("when"))
        if when is None:
            return fail(why)
        to_owner = number == line._state()["owner_number"]
        return {**arguments, "to": name or number, "_who": name or shown_number(number), "_last4": shown_number(number),
                "_shown": body if to_owner else signed(body, await line._owner()),
                "_at": when.run_at.isoformat(timespec="seconds"), "_when": when_words(when.run_at, datetime.now())}

    def _confirm_text(arguments: Dict[str, Any]) -> str:
        return (f"Schedule a text to {arguments.get('_who')} ({arguments.get('_last4')}) from JARVIS's number for "
                f"{arguments.get('_when')}? It goes then without asking again.\n\n“{arguments.get('_shown')}”")

    @registry.add(
        "schedule_text",
        "Schedule a text (SMS) to go later through the owner's own phone provider: 'text Sam happy birthday "
        "tomorrow at 9'. `when` is the owner's words for the time. The owner sees the exact text and the time and must "
        "approve it; then it goes at that time without asking again. Not for texting now (text_someone).",
        {"type": "object", "properties": {
            "to": {"type": "string", "description": "A contact's name or a phone number"},
            "message": {"type": "string", "description": "The text; the owner's exact words when dictated"},
            "when": {"type": "string", "description": "When it should go, in the owner's words: 'tomorrow at 9'"},
        }, "required": ["to", "message", "when"]},
        permission="phone.send",
        risk=Risk.HIGH,
        confirm_summary=_confirm_text,
        prepare=_prepare_text,
        category=CATEGORY,
    )
    async def schedule_text(ctx, to: str, message: str, when: str, **settled: Any):
        try:
            row = await _service(ctx).add("text", to, message, datetime.fromisoformat(settled["_at"]),
                                          shown_to=settled.get("_who") or to)
        except ScheduledMessageError as exc:
            return fail(f"{exc} Nothing was scheduled.")
        return ok({"id": row["id"], "at": row["at"]},
                  f"Scheduled: a text to {row['shown_to']} {settled['_when']}. Say “cancel the text to "
                  f"{row['shown_to']}” to stop it.")

    @registry.add(
        "scheduled_messages",
        "The emails and texts the owner scheduled to go later: 'what messages are scheduled?' lists them; "
        "action cancel with `which` (its number, or who it's to: 'the text to Sam') stops one before it goes.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "cancel"]},
            "which": {"type": "string", "description": "For cancel: its number in the list, or who it's to"},
        }},
        category=CATEGORY,
    )
    async def scheduled_messages(ctx, action: str = "list", which: str = ""):
        service = _service(ctx)
        if service is None:
            return fail("Scheduled messages aren't available.")
        if action == "cancel":
            try:
                row = await service.cancel(which)
            except ScheduledMessageError as exc:
                return fail(str(exc))
            return ok({"id": row["id"]}, f"Cancelled {CHANNELS[row['channel']]} to {row['shown_to']}: it won't be sent.")
        waiting = await service.all()
        if not waiting:
            return ok({"messages": []}, "No messages are scheduled.")
        lines = [f"{n}. {service.say(row)}" for n, row in enumerate(waiting, 1)]
        return ok({"messages": [{k: r[k] for k in ("id", "channel", "shown_to", "at")} for r in waiting]},
                  "Scheduled to go:\n" + "\n".join(lines) + "\n\nSay “cancel number 1” to stop one.")


__all__ = ["register"]
