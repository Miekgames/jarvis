"""JARVIS's own mailbox, by saying it.

"Any replies waiting?", "show me the waiting replies", "send the reply to
Sam" (always asks, showing the exact text), "discard the reply to the
landlord", "make the reply to Sam shorter", "check JARVIS's mail".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_WHO = r"(?:the\s+)?(?:reply|answer|draft|email)\s+(?:to|for)\s+(?P<who>.+)"
_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    ("list", re.compile(r"(?:any|are\s+there\s+any)\s+(?:mail\s+|email\s+)?(?:replies|drafts|answers)\s+waiting|"
                        r"(?:show|list)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:waiting|pending)\s+(?:mail\s+|email\s+)?(?:replies|drafts)|"
                        r"what\s+(?:replies|drafts)\s+are\s+waiting", re.I)),
    ("send", re.compile(rf"(?:send|approve)\s+{_WHO}", re.I)),
    ("discard", re.compile(rf"(?:discard|delete|drop|don'?t\s+send|skip)\s+{_WHO}", re.I)),
    ("redraft", re.compile(rf"(?:make|rewrite|change)\s+{_WHO.replace('(?P<who>.+)', '(?P<who>.+?)')}\s+(?P<how>shorter|longer|"
                           r"friendlier|more\s+formal|more\s+casual|warmer|politer|more\s+polite|firmer|simpler)", re.I)),
    ("check", re.compile(r"check\s+(?:jarvis'?s?|your|the\s+assistant'?s?)\s+(?:own\s+)?(?:mail|email|inbox)", re.I)),
]


def mail_assistant_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = {k: (v or "").strip() for k, v in m.groupdict().items()}
        if action == "list":
            return "mail_replies_waiting", {}
        if action == "send":
            return "send_mail_reply", {"who": g["who"]}
        if action == "discard":
            return "discard_mail_reply", {"who": g["who"]}
        if action == "redraft":
            return "redraft_mail_reply", {"who": g["who"], "how": f"make it {g['how']}"}
        if action == "check":
            return "check_assistant_mail", {}
    return None


def _mail(ctx):
    return ctx.get("assistant_mail")


def _show(item: Dict[str, Any]) -> str:
    return (f"**To {item['reply_name']} <{item['reply_to']}>**, re: {item['subject']}\n"
            f"> {item['original'][:300].strip()}\n\nReply:\n{item['draft'] or '(empty)'}")


async def _prepare_send(context, arguments: Dict[str, Any]):
    """Before asking: which reply, and its exact text, so the yes is to that text."""
    mail = context.get("assistant_mail")
    if mail is None:
        return fail("JARVIS's own mailbox isn't set up.")
    item = await mail.get(arguments["draft_id"]) if arguments.get("draft_id") else await mail.find(arguments.get("who", ""))
    if not item or item.get("status") != "waiting":
        waiting = await mail.drafts()
        if not waiting:
            return fail("No replies are waiting.")
        names = "; ".join(f"{d['reply_name']} ({d['subject'][:40]})" for d in waiting[:8])
        return fail(f"Which one? Waiting: {names}.")
    if not (item["draft"] or "").strip():
        return fail("That reply is empty. Write it in the Assistant panel first.")
    return {**arguments, "draft_id": item["id"], "text": item["draft"], "to": item["reply_to"],
            "subject": item["subject"]}


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "mail_replies_waiting",
        "Replies JARVIS drafted to mail forwarded to its own mailbox, waiting for the owner's approval.",
        {"type": "object", "properties": {}},
        category="mail email replies drafts waiting approve assistant mailbox",
    )
    async def mail_replies_waiting(ctx):
        mail = _mail(ctx)
        if mail is None or not mail.account.connected:
            return fail("JARVIS's own mailbox isn't connected. Set it up in the Assistant panel.")
        waiting = await mail.drafts()
        if not waiting:
            return ok({"drafts": []}, "No replies are waiting.")
        parts = [_show(d) for d in waiting[:5]]
        return ok({"drafts": waiting}, f"{len(waiting)} repl{'y' if len(waiting) == 1 else 'ies'} waiting for you "
                                       "(nothing is sent until you approve):\n\n" + "\n\n---\n\n".join(parts)
                  + "\n\nSay “send the reply to …”, “discard the reply to …”, or edit them in the Assistant panel.")

    @registry.add(
        "send_mail_reply",
        "Send a reply JARVIS drafted, from JARVIS's own mailbox. Always shows the owner the exact text and "
        "waits for their yes, whatever the settings: 'send the reply to Sam'.",
        {"type": "object", "properties": {
            "who": {"type": "string", "description": "Who the reply is to, or its subject"},
            "draft_id": {"type": "string"},
        }},
        permission="email.send",
        risk=Risk.CRITICAL,
        prepare=_prepare_send,
        confirm_summary=lambda a: f"Send this from JARVIS's mailbox to {a.get('to')} (re: {a.get('subject')}):\n\n{a.get('text')}",
        category="mail email send reply approve assistant mailbox",
    )
    async def send_mail_reply(ctx, who: str = "", draft_id: str = "", text: str = "", to: str = "", subject: str = ""):
        mail = _mail(ctx)
        try:
            sent = await mail.send_approved(draft_id, text)
        except Exception as exc:
            return fail(f"It wasn't sent: {exc}")
        return ok(sent, f"✉️ Sent to {sent['reply_name']} <{sent['reply_to']}>.")

    @registry.add(
        "discard_mail_reply",
        "Throw away a waiting reply without sending it: 'discard the reply to the landlord'.",
        {"type": "object", "properties": {"who": {"type": "string"}}},
        category="mail email discard drop reply draft",
    )
    async def discard_mail_reply(ctx, who: str = ""):
        mail = _mail(ctx)
        if mail is None:
            return fail("JARVIS's own mailbox isn't set up.")
        item = await mail.find(who)
        if item is None:
            return fail("Which reply? Say “show me the waiting replies”.")
        await mail.discard(item["id"])
        return ok(item, f"Discarded the reply to {item['reply_name']}; nothing was sent.")

    @registry.add(
        "redraft_mail_reply",
        "Rewrite a waiting reply: 'make the reply to Sam shorter', 'make it friendlier'. Still waits for approval.",
        {"type": "object", "properties": {"who": {"type": "string"}, "how": {"type": "string"}},
         "required": ["how"]},
        category="mail email rewrite redraft reply shorter friendlier",
        timeout=180.0,
    )
    async def redraft_mail_reply(ctx, how: str, who: str = ""):
        mail = _mail(ctx)
        if mail is None:
            return fail("JARVIS's own mailbox isn't set up.")
        item = await mail.find(who)
        if item is None:
            return fail("Which reply? Say “show me the waiting replies”.")
        try:
            item = await mail.redraft(item["id"], how)
        except Exception as exc:
            return fail(str(exc))
        return ok(item, "Rewritten (still waiting for your approval):\n\n" + _show(item))

    @registry.add(
        "check_assistant_mail",
        "Check JARVIS's own mailbox now for new forwarded mail and draft replies.",
        {"type": "object", "properties": {}},
        category="mail email check inbox assistant mailbox",
        timeout=300.0,
    )
    async def check_assistant_mail(ctx):
        mail = _mail(ctx)
        if mail is None or not mail.account.connected:
            return fail("JARVIS's own mailbox isn't connected. Set it up in the Assistant panel.")
        if not (await mail.config())["on"]:
            return fail("JARVIS's mailbox is switched off in the Assistant panel.")
        made = await mail.check()
        waiting = await mail.drafts()
        return ok({"new": made, "waiting": waiting},
                  f"{len(made)} new repl{'y' if len(made) == 1 else 'ies'} drafted; {len(waiting)} waiting for your approval.")
