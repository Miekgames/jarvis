"""A problem report to send to whoever helps with JARVIS (services/problem_report.py).

"make a problem report" saves one text file to the desktop: versions, how JARVIS started, what's switched
on, recent errors -- no chats, no keys, and personal details taken out. JARVIS sends it nowhere.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_REPORT = re.compile(
    r"(?:make|create|write|save|do|put\s+together|generate|give\s+me)\s+(?:me\s+)?(?:a\s+|an\s+|the\s+)?"
    r"(?:problem|bug|error|fault|crash|diagnostics?|support)\s+report(?:\s+(?:for|to\s+send\s+to)\s+[\w' ]{1,30})?"
    r"(?:\s+(?:on|to)\s+(?:my|the)\s+desktop)?"
    r"|(?:make|write)\s+(?:a\s+)?report\s+(?:i\s+can|to)\s+send(?:\s+(?:to\s+)?[\w' ]{1,30})?"
    r"|something'?s\s+(?:wrong|broken)[,\s]+(?:make|write)\s+(?:a\s+)?(?:problem\s+)?report", re.I)


def report_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|will\s+you\s+)", "", said, flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me|now)$", "", said, flags=re.I)
    if "report" not in said.lower():
        return None
    return ("problem_report", {}) if _REPORT.fullmatch(said) else None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "problem_report",
        "Save a problem report to the desktop: one text file for sending to whoever helps with JARVIS -- its "
        "version, Windows and Python, how it started, what's switched on, the AI set-up, recent problems and the "
        "errors in its log. No conversations, memories, notes or emails, no keys, and personal details (names, "
        "emails, addresses, folder names) taken out. JARVIS sends it nowhere. 'make a problem report'.",
        {"type": "object", "properties": {}},
        permission="files.write",
        category="self problem report bug diagnostics support log errors desktop",
        timeout=60.0,
    )
    async def problem_report(ctx):
        import asyncio

        report = ctx.get("problem_report")
        if report is None:
            return fail("Problem reports aren't available here.")
        try:
            text = await report.build()
            path = await asyncio.get_event_loop().run_in_executor(None, report.save, text)
        except Exception as exc:
            return fail(f"The report couldn't be saved ({type(exc).__name__}).")
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("files.problem_report", "saved a problem report to the desktop",
                                   {"file": path.name, "bytes": len(text.encode("utf-8"))}, result="ok")
            except Exception:
                pass
        return ok({"file": path.name, "lines": text.count("\n")},
                  f"Saved **{path.name}** to your desktop. It has no conversations, memories, notes, emails or keys, "
                  "and names, emails, addresses and folder names are replaced with <...>. It's plain text, so you "
                  "can read all of it before you send it. I haven't sent it anywhere.")
