"""Calls and texts by chat (3.0, idea 18): "text Sam that I'm running late", "call the dentist and ask if they're open
Saturday", "hang up", "how did the call go?". services/phone_line.py does the work and keeps the rules.

Every text and call asks first, always (registry.ALWAYS_ASK): the card shows who, the last digits of the number and
the exact words. `prepare` settles the number and the wording before the owner is asked, so the card is the truth.
"""
from __future__ import annotations

from typing import Any, Dict

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

CATEGORY = "communication phone call calls text texts sms message ring dial hang up"


def _line(ctx):
    return ctx.get("phone_line")


def register(registry: ToolRegistry) -> None:
    from ...services.phone_line import PhoneLineError, first_sentence, shown_number, signed

    async def _prepare_text(ctx, arguments: Dict[str, Any]):
        line = _line(ctx)
        if line is None:
            return fail("Calls and texts aren't available.")
        try:
            line._provider()
            name, number = await line.who(str(arguments.get("to") or ""))
        except PhoneLineError as exc:
            return fail(f"{exc} Nothing was sent.")
        body = str(arguments.get("message") or "").strip()
        if not body:
            return fail("The text has no words. Ask the owner what it should say. Nothing was sent.")
        to_owner = number == line._state()["owner_number"]
        shown = body if to_owner else signed(body, await line._owner())
        return {**arguments, "to": name or number, "_shown": shown, "_who": name or shown_number(number),
                "_last4": shown_number(number)}

    def _confirm_text(arguments: Dict[str, Any]) -> str:
        return (f"Text {arguments.get('_who')} ({arguments.get('_last4')}) from JARVIS's number?\n\n"
                f"“{arguments.get('_shown')}”")

    @registry.add(
        "text_someone",
        "Send a text message (SMS) through the owner's own phone provider. The owner sees the exact text and must "
        "approve it first. Texts to other people are signed as coming from JARVIS, the owner's AI assistant. Use "
        "the owner's words; never say it was sent unless this tool reports that it was. `to` is a contact's name "
        "or a phone number.",
        {"type": "object", "properties": {
            "to": {"type": "string", "description": "A contact's name or a phone number"},
            "message": {"type": "string", "description": "The text. When the owner dictates it, their exact words."},
        }, "required": ["to", "message"]},
        permission="phone.send",
        risk=Risk.HIGH,
        confirm_summary=_confirm_text,
        prepare=_prepare_text,
        category=CATEGORY,
    )
    async def text_someone(ctx, to: str, message: str, **_settled: Any):
        try:
            sent = await _line(ctx).send_text(to, message)
        except PhoneLineError as exc:
            return fail(f"The text was NOT sent: {exc}")
        return ok(sent, f"Texted {sent['to']} ({sent['number']}).")

    async def _prepare_call(ctx, arguments: Dict[str, Any]):
        line = _line(ctx)
        if line is None:
            return fail("Calls and texts aren't available.")
        try:
            line._provider()
            name, number = await line.who(str(arguments.get("to") or ""))
        except PhoneLineError as exc:
            return fail(f"{exc} No call was made.")
        if not str(arguments.get("purpose") or "").strip():
            return fail("What should JARVIS say on the call? Ask the owner. No call was made.")
        return {**arguments, "to": name or number, "_who": name or shown_number(number), "_last4": shown_number(number),
                "_opening": first_sentence(await line._owner())}

    def _confirm_call(arguments: Dict[str, Any]) -> str:
        from ...services.phone_line import MAX_CALL_MINUTES

        return (f"Call {arguments.get('_who')} ({arguments.get('_last4')})? JARVIS's voice opens with "
                f"“{arguments.get('_opening')}” and then: {arguments.get('purpose')}\n\n"
                f"It hangs up after {MAX_CALL_MINUTES} minutes, and you can end it sooner.")

    @registry.add(
        "call_someone",
        "Phone someone through the owner's own phone provider: JARVIS's AI voice makes the call, says it's an AI "
        "assistant calling for the owner, and does the `purpose` (ask a question, book or check something, pass "
        "on a message). The owner must approve each call first. Calls only go out. Afterwards, call_status tells "
        "how it went.",
        {"type": "object", "properties": {
            "to": {"type": "string", "description": "A contact's name or a phone number"},
            "purpose": {"type": "string", "description": "What the call is for and what to say or ask"},
        }, "required": ["to", "purpose"]},
        permission="phone.send",
        risk=Risk.HIGH,
        confirm_summary=_confirm_call,
        prepare=_prepare_call,
        category=CATEGORY,
    )
    async def call_someone(ctx, to: str, purpose: str, **_settled: Any):
        try:
            placed = await _line(ctx).place_call(to, purpose)
        except PhoneLineError as exc:
            return fail(f"No call was made: {exc}")
        return ok(placed, f"Calling {placed['to']} ({placed['number']}) now. Ask me how it went in a few minutes.")

    @registry.add(
        "call_status",
        "How a call JARVIS made is going or went: its status, and a summary once it's over.",
        {"type": "object", "properties": {"call_id": {"type": "string", "description": "Leave empty for the last one"}}},
        permission="",
        category=CATEGORY,
    )
    async def call_status(ctx, call_id: str = ""):
        line = _line(ctx)
        if line is None:
            return fail("Calls and texts aren't available.")
        try:
            found = await line.call_status(call_id)
        except PhoneLineError as exc:
            return fail(str(exc))
        if not found["done"]:
            return ok(found, f"The call is still going ({found['status']}).")
        return ok(found, f"The call is over ({found['status']}). " + (found["summary"] or "There's no summary."))

    @registry.add(
        "hang_up_calls",
        "End every phone call JARVIS is making now.",
        {"type": "object", "properties": {}},
        permission="",
        category=CATEGORY,
    )
    async def hang_up_calls(ctx):
        line = _line(ctx)
        ended = await line.end_calls("chat") if line is not None else 0
        return ok({"ended": ended}, f"Ended {ended} call(s)." if ended else "JARVIS isn't on a call.")


__all__ = ["register"]
