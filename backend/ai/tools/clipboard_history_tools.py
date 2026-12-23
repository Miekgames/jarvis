"""Clipboard history (3.0, the owner's list 27): "turn on clipboard history", "what did I copy earlier?",
"copy that link again", "show my clipboard history", "clear my clipboard history".

The history itself is services/clipboard.py: off until the owner turns it on, sealed on the PC, and never
passwords, keys, card numbers or anything a password manager copied.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please\s+|can\s+you\s+|could\s+you\s+)", re.I)
_HISTORY = r"(?:my\s+|the\s+)?clipboard(?:\s+history)?"
_ON = re.compile(r"(?:turn\s+on|switch\s+on|start|enable)\s+" + _HISTORY + r"|(?:start\s+)?keep(?:ing)?\s+(?:a\s+)?"
                 r"(?:history\s+of\s+)?(?:what\s+i\s+copy|my\s+clipboard)|remember\s+what\s+i\s+copy", re.I)
_OFF = re.compile(r"(?:turn\s+off|switch\s+off|stop|disable)\s+" + _HISTORY + r"|stop\s+keeping\s+(?:what\s+i\s+copy|my\s+"
                  r"clipboard)|stop\s+remembering\s+what\s+i\s+copy", re.I)
_SHOW = re.compile(r"(?:show|open|bring\s+up)\s+(?:me\s+)?" + _HISTORY, re.I)
_LIST = re.compile(r"what\s+(?:did|have)\s+i\s+(?:just\s+)?cop(?:y|ied)(?:\s+(?:earlier|today|before|recently|last|"
                   r"this\s+morning|yesterday))?|what'?s\s+(?:in\s+)?my\s+clipboard(?:\s+history)?", re.I)
_CLEAR = re.compile(r"(?:clear|wipe|delete|empty)\s+" + _HISTORY, re.I)
_ORDINALS = {"one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3, "four": 4, "fourth": 4,
             "five": 5, "fifth": 5, "six": 6, "sixth": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_AGAIN = re.compile(r"copy\s+(?:number\s+|#\s*|the\s+)?(?P<n>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|"
                    r"first|second|third|fourth|fifth|sixth)(?:\s+one)?\s+again", re.I)


def clip_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = _LEAD.sub("", _LEAD.sub("", said))
    if _CLEAR.fullmatch(said):
        return "clear_clipboard_history", {}
    again = _AGAIN.fullmatch(said)
    if again:
        raw = again.group("n").lower()
        return "copy_clip_again", {"number": int(raw) if raw.isdigit() else _ORDINALS[raw]}
    for pattern, action in ((_ON, "on"), (_OFF, "off"), (_SHOW, "show"), (_LIST, "list")):
        if pattern.fullmatch(said):
            return "clipboard_history", {"action": action}
    return None


def _when(iso: str) -> str:
    try:
        moment = datetime.fromisoformat(iso).astimezone()
    except Exception:
        return ""
    now = datetime.now().astimezone()
    if moment.date() == now.date():
        return moment.strftime("%I:%M %p").lstrip("0")
    return moment.strftime("%a %I:%M %p").replace(" 0", " ")


def said_clips(clips) -> str:
    lines = []
    for number, clip in enumerate(clips, 1):
        where = f" from {clip['source_app'].replace('.exe', '')}" if clip.get("source_app") else ""
        text = " ".join(str(clip.get("preview") or "").split())[:90]
        lines.append(f"{number}. {text} ({_when(clip.get('created_at', ''))}{where})")
    return "\n".join(lines)


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus

    @registry.add(
        "clipboard_history",
        "The history of what the owner copied on the PC. action 'on' / 'off' turns keeping it on or off; 'list' "
        "says the last few things copied (optionally matching words); 'show' opens it on the screen. Use for "
        "'turn on clipboard history', 'what did I copy earlier?', 'show my clipboard history'. Passwords, keys, "
        "card numbers and password-manager copies are never kept.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["on", "off", "list", "show"]},
            "query": {"type": "string", "description": "Words the copied text has, for 'list'"},
            "limit": {"type": "integer", "description": "How many to say (default 5)"},
        }, "required": ["action"]},
        permission="system.control",
        risk=Risk.LOW,
        category="system",
    )
    async def clipboard_history(ctx, action: str = "list", query: str = "", limit: int = 5):
        clipboard = ctx.get("clipboard")
        if clipboard is None:
            return fail("Clipboard history isn't available in this build.")
        if action == "on":
            state = await clipboard.switch(True)
            if not state["capturing"]:
                return fail("I couldn't start keeping the clipboard on this PC. " + (clipboard.last_error or ""))
            return ok(state, "Clipboard history is on. I'll keep the last 200 things you copy, encrypted on this PC. "
                             "Passwords, keys, card numbers and anything copied from a password manager are never "
                             "kept. Say “turn off clipboard history” to stop.")
        if action == "off":
            state = await clipboard.switch(False)
            return ok(state, "Clipboard history is off. What's already kept stays until you say “clear my "
                             "clipboard history”.")
        if action == "show":
            bus.publish("clipboard.show", {"open": True}, source="clipboard")
            on = "" if clipboard.running else " It's off right now, so nothing new is kept until you turn it on."
            return ok({"shown": True}, "Your clipboard history is on the screen." + on)
        clips = await clipboard.history(query=query, limit=max(1, min(int(limit or 5), 15)))
        if not clips:
            if not clipboard.running:
                return ok({"clips": []}, "Clipboard history is off, so I haven't kept anything. Say “turn on "
                                         "clipboard history” to start.")
            return ok({"clips": []}, f"Nothing you copied has “{query}” in it." if query
                      else "Nothing copied yet since clipboard history was turned on.")
        head = f"What you copied with “{query}”:" if query else "The last things you copied:"
        return ok({"clips": clips}, head + "\n" + said_clips(clips) + "\nSay “copy number 2 again” to put one back.")

    @registry.add(
        "copy_clip_again",
        "Put something from the clipboard history back on the PC's clipboard, by its number in the last list or "
        "by words it has. Use for 'copy number 2 again', 'copy that link I copied earlier again'.",
        {"type": "object", "properties": {
            "number": {"type": "integer", "description": "Its number in the list (1 = newest)"},
            "query": {"type": "string", "description": "Words the copied text has"},
        }},
        permission="system.control",
        risk=Risk.LOW,
        category="system",
    )
    async def copy_clip_again(ctx, number: int = 0, query: str = ""):
        clipboard = ctx.get("clipboard")
        if clipboard is None:
            return fail("Clipboard history isn't available in this build.")
        clips = await clipboard.history(query=query, limit=15)
        if not clips:
            return fail(f"Nothing you copied has “{query}” in it." if query else "There's nothing in the clipboard "
                        "history yet.")
        index = int(number or 1) - 1
        if not 0 <= index < len(clips):
            return fail(f"There are only {len(clips)} in that list.")
        return await put_back(clipboard, clips[index]["id"])

    @registry.add(
        "clear_clipboard_history",
        "Delete everything kept in the clipboard history (pinned ones stay unless 'everything'). Asks first. Use "
        "for 'clear my clipboard history'.",
        {"type": "object", "properties": {
            "everything": {"type": "boolean", "description": "Pinned ones too"},
        }},
        permission="system.control",
        risk=Risk.HIGH,
        confirm_summary=lambda args: ("Delete everything in your clipboard history" +
                                      (", pinned ones too" if args.get("everything") else " (pinned ones stay)") +
                                      "? It can't be undone."),
        category="system",
    )
    async def clear_clipboard_history(ctx, everything: bool = False):
        clipboard = ctx.get("clipboard")
        if clipboard is None:
            return fail("Clipboard history isn't available in this build.")
        done = await clipboard.clear(include_pinned=bool(everything))
        bus.publish("clipboard.changed", {"cleared": True}, source="clipboard")
        removed = done.get("cleared") or 0
        return ok(done, f"Cleared {removed} thing{'s' if removed != 1 else ''} from your clipboard history.")


async def put_back(clipboard, clip_id: str):
    """The clip on the PC's clipboard again (and not kept a second time)."""
    from ...systemmon import control

    clip = await clipboard.get(clip_id)
    clipboard._last_seen = clip["content"]
    result = await asyncio.get_running_loop().run_in_executor(None, control.clipboard_write, clip["content"])
    if not result.get("ok"):
        return fail(result.get("message") or "I couldn't copy it.")
    text = " ".join(str(clip["preview"]).split())[:80]
    return ok({"id": clip_id}, f"Copied again: {text}")
