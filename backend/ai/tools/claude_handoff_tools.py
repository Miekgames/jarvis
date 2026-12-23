"""Send to Claude Code (3.0, the owner's list 48): "send this to Claude Code", "ask Claude Code to fix the login bug
in the my-game project", "open Claude Code in jarvis". services/claude_handoff.py does it."""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_CC = r"claude[\s-]*code"
_WHERE = r"(?:\s+(?:in|on|for)\s+(?:the\s+|my\s+)?(?P<folder>[A-Za-z]:[\\/]\S*|[\w .-]{2,40}?)(?:\s+(?:project|folder|repo))?)?"
_SEND = re.compile(r"(?:send|give|hand|pass)\s+(?P<what>this|that|it|your\s+(?:last\s+)?answer|the\s+answer|what\s+you\s+said)"
                   r"\s+(?:over\s+)?to\s+" + _CC + _WHERE, re.I)
_ASK = re.compile(r"(?:(?:ask|tell|get)\s+" + _CC + r"\s+to|have\s+" + _CC + r"(?:\s+to)?)\s+(?P<ask>.+?)"
                  r"(?:\s+in\s+(?:the\s+|my\s+)?(?P<folder>[\w .-]{2,40}?)\s+(?:project|folder|repo))?", re.I)
_OPEN = re.compile(r"(?:open|start|launch)\s+(?:up\s+)?" + _CC + r"(?:\s+(?:in|on|for)\s+(?:the\s+|my\s+)?"
                   r"(?P<folder>[A-Za-z]:[\\/]\S*|[\w .-]{2,40}?)(?:\s+(?:project|folder|repo))?)?", re.I)
_REFERS = re.compile(r"\b(?:this|that|it|your\s+answer|what\s+you\s+said)\b", re.I)


def handoff_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().replace("’", "'").split()).rstrip("?!.")
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)
    found = _SEND.fullmatch(said)
    if found:
        return "send_to_claude_code", {"ask": "", "folder": (found.group("folder") or "").strip(), "with_answer": True}
    found = _ASK.fullmatch(said)
    if found:
        ask = found.group("ask").strip()
        return "send_to_claude_code", {"ask": ask, "folder": (found.group("folder") or "").strip(),
                                       "with_answer": bool(_REFERS.search(ask))}
    found = _OPEN.fullmatch(said)
    if found:
        return "send_to_claude_code", {"ask": "", "folder": (found.group("folder") or "").strip(), "with_answer": False}
    return None


async def _last_answer(ctx) -> str:
    db, conversation = ctx.get("db"), ctx.get("conversation_id")
    if db is None or not conversation:
        return ""
    try:
        row = await db.fetch_one(
            "SELECT text FROM messages WHERE conversation_id = ? AND role = 'assistant' AND text != ''"
            " ORDER BY created_at DESC, rowid DESC LIMIT 1", (conversation,))
    except Exception:
        return ""
    return (row["text"] or "") if row else ""


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "send_to_claude_code",
        "Open a visible Claude Code window for the owner in a project folder, with a brief to start from: `ask` "
        "(what they want), and with_answer to include JARVIS's last answer ('send this to Claude Code'). `folder`: "
        "a project they named, else the one open in their code editor. Shows them the brief and asks before "
        "anything opens. Not for building something unattended (that's start_project).",
        {"type": "object", "properties": {
            "ask": {"type": "string"},
            "folder": {"type": "string"},
            "with_answer": {"type": "boolean"},
        }},
        permission="code.delegate",
        category="claude code send hand coding editor project fix",
    )
    async def send_to_claude_code(ctx, ask: str = "", folder: str = "", with_answer: bool = False):
        from ...core.util import truncate
        from ...services.claude_handoff import brief_text, editor_in_front

        handoff = ctx.get("claude_handoff")
        if handoff is None:
            return fail("Sending to Claude Code isn't available.")
        loop = asyncio.get_event_loop()
        exe = await loop.run_in_executor(None, handoff.claude)
        if exe is None:
            return fail("Claude Code isn't installed on this PC, so there's nothing to send it to. "
                        "(It comes with the Claude desktop app, or from claude.com/claude-code.)")
        editor = editor_in_front(await loop.run_in_executor(None, handoff.front))
        where = await loop.run_in_executor(None, handoff.folder_for, folder, editor)
        if where is None:
            named = f"a project called “{folder}”" if folder else "which project this is for"
            return fail(f"I don't know {named}. Say “… in the <name> project”, or have it open in VS Code and ask again.")
        answer = await _last_answer(ctx) if with_answer else ""
        brief = brief_text(ask, answer, editor, where) if (ask.strip() or answer.strip()) else ""
        confirmations = ctx.get("confirmations")
        question = (f"Open Claude Code in {where} with this brief?\n\n{truncate(brief, 1200)}" if brief
                    else f"Open Claude Code in {where}?")
        if confirmations is None or not await confirmations.request(
                tool="send_to_claude_code", risk=Risk.HIGH, always=True, summary=question,
                detail={"folder": str(where), "brief": brief}):
            return fail("You didn't OK it, so Claude Code wasn't opened.")
        try:
            started = await loop.run_in_executor(None, handoff.start, exe, where, brief)
        except OSError as exc:
            return fail(f"Claude Code didn't open: {exc}")
        extra = " It's reading the brief (.jarvis/brief.md)." if brief else ""
        return ok(started, f"Claude Code is opening in {where.name}, in {started['terminal']}.{extra} "
                           "It's a normal Claude Code window: you're in charge there.")
