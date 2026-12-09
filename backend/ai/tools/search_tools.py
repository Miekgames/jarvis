"""Search everything, 2.0: one question across conversations, notes, memory, research,
checklists, reminders, calendar, contacts, tasks, files and the rest (services/search.py)."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

# Only wordings that ask for everything: "search the web for", "find the file", "search my
# research for" and "search my notes for" belong to their own tools.
_SAID = re.compile(
    r"(?:search|look)\s+(?:through\s+)?(?:everything|everywhere|all\s+(?:of\s+)?my\s+(?:stuff|things|data))"
    r"\s+(?:for|about)\s+(?P<a>.{2,120})"
    r"|find\s+(?P<b>.{2,120}?)\s+anywhere(?:\s+in\s+(?:jarvis|my\s+(?:stuff|things|data)))?"
    r"|where\s+(?:have|did)\s+i\s+(?:mention(?:ed)?|write|written|wrote|save[d]?|note[d]?)\s+(?P<c>.{2,120})",
    re.I)


def search_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    m = _SAID.fullmatch(said)
    if m is None:
        return None
    query = (m.group("a") or m.group("b") or m.group("c") or "").strip().strip("\"'“”")
    # "where did I mention the landlord" searches "landlord", which also finds "my landlord".
    query = re.sub(r"^(?:about\s+|of\s+)?(?:the\s+|my\s+|a\s+|an\s+)?", "", query, flags=re.I).strip() or query
    if re.match(r"(?:the\s+)?(?:file|folder|app|program)s?\b", query, re.I):
        return None                    # "find the file X anywhere": that's the file finder
    return ("search_everything", {"query": query}) if query else None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "search_everything",
        "Search everything JARVIS holds at once: past conversations, notes, memory, research, checklists, "
        "reminders, calendar, contacts, tasks, goals, indexed files, reading list, clipboard, snippets, code, "
        "feeds and the activity log. Results come grouped by where they were found; any place that couldn't "
        "be searched is named. Use for 'search everything for X', 'where did I mention X?', 'find X anywhere'. "
        "sources: optionally only some of: conversations notes memory research checklists reminders calendar "
        "contacts tasks goals files bookmarks clips snippets code feeds activity.",
        {"type": "object", "properties": {
            "query": {"type": "string"},
            "sources": {"type": "array", "items": {"type": "string"}},
            "limit": {"type": "integer"},
        }, "required": ["query"]},
        permission="files.read",
        category="search everything find anywhere notes conversations memory history where mentioned",
    )
    async def search_everything(ctx, query: str, sources=None, limit: int = 40):
        from ...services.search import said

        service = ctx.get("search")
        if service is None:
            return fail("Search isn't available.")
        if not (query or "").strip():
            return fail("What should I search for?")
        found = await service.search(query, sources or None, max(1, min(int(limit or 40), 200)))
        return ok(found, said(found))
