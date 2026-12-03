"""Looking back at what went wrong, so it can be fixed.

"What went wrong lately?" reads the owner's real conversations and finds:

  * requests that failed outright ("Sorry, that didn't work: ...")
  * tools that errored, which ones, how often, and the latest reason
  * replies that claimed something happened when nothing ran (caught and replaced)
  * steps of a longer request that never ran ("Not done: ...")
  * times the owner corrected JARVIS ("no, ...", "that's not what I meant")
  * self-edits the code model declined

Each kind comes with the requests it happened on, so a pattern can be seen
("the wake word keeps mishearing", "email isn't connected"), and with what
would fix it. Nothing is changed by looking: fixing JARVIS's own code still
goes through a self-edit the owner reviews and applies.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import truncate, utcnow

CORRECTION = re.compile(
    r"^\s*(?:no+[,!. ]|nope\b|not\s+that\b|that'?s\s+not\s+(?:what|it|right)|wrong\b|that'?s\s+wrong|i\s+said\b|"
    r"i\s+meant\b|you\s+(?:didn'?t|misunderstood|got\s+it\s+wrong)|actually,?\s+i\s+(?:said|meant|wanted)|"
    r"stop[,!. ]+(?:that|no)\b|why\s+did\s+you\b)", re.I)
FAILED = "Sorry, that didn't work"
FAKED = "I didn't actually do that"
NOT_DONE = "Not done:"
DECLINED = "The code model declined"

# What usually fixes a tool's recurring error, by what the error says.
_FIXES: List[Tuple["re.Pattern", str]] = [(re.compile(p, re.I), fix) for p, fix in (
    (r"isn'?t connected|not connected|needs credentials|not set up|no .* configured",
     "connect it in Settings -> Integrations"),
    (r"timed out", "it's too slow for the time it's given -- the model may be busy, or the job too big for one step"),
    (r"didn'?t approve|did not approve|not approved|declined by", "it waited for your approval; nothing is wrong unless you meant yes"),
    (r"permission|not allowed|isn'?t allowed", "it isn't permitted: turn it on in Settings -> Permissions if you want it"),
    (r"no .* window|isn'?t open|not running", "the app wasn't open when it was asked"),
    (r"doesn'?t ask for", "I reached for a command your words didn't ask for -- a misunderstanding to fix"),
)]


def _fix_for(error: str) -> str:
    for pattern, fix in _FIXES:
        if pattern.search(error or ""):
            return fix
    return ""


async def review(db, days: int = 7) -> Dict[str, Any]:
    """Everything that went wrong in the last `days` days, grouped."""
    since = (utcnow() - timedelta(days=max(1, int(days or 7)))).isoformat()
    rows = await db.fetch_all(
        "SELECT conversation_id, role, text, blocks, created_at FROM messages WHERE created_at >= ? "
        "ORDER BY created_at, rowid", (since,))
    calls: Dict[str, str] = {}
    last_user: Dict[str, str] = {}
    answered: Dict[str, bool] = defaultdict(bool)
    errors: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    found: Dict[str, List[Dict[str, str]]] = {"failed": [], "faked": [], "not_done": [], "corrections": [],
                                              "declined": []}
    requests = 0
    for row in rows:
        conversation, role, text = row["conversation_id"], row["role"], (row["text"] or "").strip()
        try:
            blocks = json.loads(row["blocks"] or "[]") if isinstance(row["blocks"], str) else (row["blocks"] or [])
        except ValueError:
            blocks = []
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                calls[str(block.get("id"))] = str(block.get("name"))
            elif block.get("type") == "tool_result" and block.get("is_error"):
                name = calls.get(str(block.get("tool_use_id")), "a tool")
                content = block.get("content")
                errors[name].append((last_user.get(conversation, ""), truncate(str(content or ""), 200)))
        if role == "user" and text:
            requests += 1
            if CORRECTION.match(text) and answered[conversation]:
                found["corrections"].append({"asked": last_user.get(conversation, ""), "said": text})
            # "1" answering "which file?" isn't the request; what it answered is.
            if len(text.split()) >= 3 or not last_user.get(conversation):
                last_user[conversation] = text
            answered[conversation] = False
        elif role == "assistant" and text:
            answered[conversation] = True
            asked = last_user.get(conversation, "")
            if text.startswith(FAILED):
                found["failed"].append({"asked": asked, "reply": truncate(text, 200)})
            if FAKED in text:
                found["faked"].append({"asked": asked, "reply": truncate(text, 160)})
            if NOT_DONE in text:
                for line in text.splitlines():
                    if NOT_DONE in line:
                        found["not_done"].append({"asked": asked, "reply": truncate(line.strip(), 200)})
            if DECLINED in text:
                found["declined"].append({"asked": asked, "reply": truncate(text[text.index(DECLINED):], 200)})
    tools = [{"tool": name, "times": len(seen), "latest": seen[-1][1], "asked": seen[-1][0],
              "fix": _fix_for(seen[-1][1])}
             for name, seen in sorted(errors.items(), key=lambda item: -len(item[1]))]
    return {"days": days, "requests": requests, "tools": tools, **found}


def report(found: Dict[str, Any]) -> str:
    """The review, as something to read."""
    lines = [f"**What went wrong in the last {found['days']} day(s)** ({found['requests']} request(s) checked)"]

    def examples(items: List[Dict[str, str]], limit: int = 3) -> str:
        return "; ".join(f"“{truncate(item['asked'], 70)}”" for item in items[-limit:] if item.get("asked"))

    if found["tools"]:
        lines.append("\n**Tools that failed**")
        for tool in found["tools"][:6]:
            lines.append(f"- {tool['tool']}: {tool['times']} time(s). Latest: {truncate(tool['latest'], 140)}"
                         + (f" → {tool['fix']}" if tool["fix"] else ""))
    if found["failed"]:
        lines.append(f"\n**Requests that failed outright**: {len(found['failed'])} — e.g. {examples(found['failed'])}")
    if found["faked"]:
        lines.append(f"\n**Replies that claimed something happened when nothing ran** (caught and replaced): "
                     f"{len(found['faked'])} — e.g. {examples(found['faked'])}. These are misunderstandings: "
                     "the request wasn't matched to a command.")
    if found["not_done"]:
        lines.append(f"\n**Steps of a longer request that never ran**: {len(found['not_done'])}")
        lines += [f"- {item['reply']}" for item in found["not_done"][-3:]]
    if found["corrections"]:
        lines.append(f"\n**Times you corrected me**: {len(found['corrections'])}")
        lines += [f"- “{truncate(item['asked'], 70)}” → you said “{truncate(item['said'], 70)}”"
                  for item in found["corrections"][-4:]]
    if found["declined"]:
        lines.append(f"\n**Self-edits the code model declined**: {len(found['declined'])} — e.g. "
                     f"{examples(found['declined'])}. A request that names exactly what to change, and where, "
                     "gets further.")
    if len(lines) == 1:
        return lines[0] + "\n\nNothing went wrong that I can see. 🎉"
    lines.append("\nTo fix one: tell me what I should have done (I'll remember it), or say “edit yourself so …” "
                 "— a self-edit is shown to you before anything is written.")
    return "\n".join(lines)
