"""Command history (3.0, the owner's list 38): "show my command history", "what did I ask you yesterday?",
"search my history for flights". "Do that again" is handled where a reply starts (ai/orchestrator.py): it becomes
the last thing asked. The list is services/command_history.py; the card is components/HistoryCard.tsx."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_SHOW = re.compile(r"(?:show|open)\s+(?:me\s+)?(?:my|the)\s+(?:command\s+|request\s+)?history|(?:my\s+)?command\s+history"
                   r"|what\s+(?:did|have)\s+i\s+(?:ask(?:ed)?|said\s+to|told)\s+you\s*(?P<when>today|yesterday|this\s+morning|"
                   r"this\s+afternoon|tonight|earlier|earlier\s+today|so\s+far\s+today)?", re.I)
_SEARCH = re.compile(r"(?:search|look\s+through|check)\s+my\s+(?:command\s+)?history\s+for\s+(?P<q>.+)", re.I)


def history_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    found = _SEARCH.fullmatch(said)
    if found:
        return "command_history", {"search": found.group("q").strip(" '\"“”")}
    found = _SHOW.fullmatch(said)
    if found:
        return "command_history", {"when": (found.groupdict().get("when") or "").lower()}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "command_history",
        "What the owner has asked JARVIS, newest first, and opens the history card (Ask again, Forget). `when`: "
        "'today' or 'yesterday'; `search`: words in what they asked. 'show my command history', 'what did I ask you "
        "yesterday?', 'search my history for flights'.",
        {"type": "object", "properties": {
            "when": {"type": "string"},
            "search": {"type": "string"},
        }},
        permission="system.info",
        risk=Risk.LOW,
        category="history commands asked requests earlier yesterday again",
    )
    async def command_history(ctx, when: str = "", search: str = ""):
        from ...core.events import bus
        from ...services import command_history as history

        db = ctx.get("db")
        if db is None:
            return fail("The history isn't available yet.")
        day = history.day_from(when)
        rows = await history.recent(db, search=search, day=day, limit=8)
        bus.publish("history.open", {"search": search, "when": when}, source="command_history")
        if not rows:
            about = f" about “{search}”" if search else " yesterday" if when == "yesterday" else " today" if day else ""
            return ok({"commands": []}, f"Nothing you asked{about} is in the history.")
        lines = "\n".join(f"- {history.time_words(r['ts'])}: “{r['text'][:120]}”" for r in rows)
        heading = (f"What you asked about “{search}”" if search else "What you asked yesterday" if when == "yesterday"
                   else "What you asked today" if day else "What you asked lately")
        return ok({"commands": [r["text"] for r in rows]},
                  f"{heading} (newest first):\n{lines}\nSay “do that again” to repeat the last one.")
