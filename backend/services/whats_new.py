"""What's new in this version, for people: the "New in 2.5" list of the guide that ships with this copy
(docs/WHAT-JARVIS-CAN-DO.md), as a list to read and as a tour that shows one thing at a time (2.5).

The guide is written for people and is the same in every copy, so nothing here is made up or kept twice.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

GUIDE = Path("docs") / "WHAT-JARVIS-CAN-DO.md"
_ITEM = re.compile(r"^- \*\*(.+?)\*\*: (.+)$", re.M)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z“\"])")


def _first(text: str) -> str:
    """The first sentence, however the writer ended it."""
    return _SENTENCE.split(text.strip(), maxsplit=1)[0]


def _plain(text: str) -> str:
    """Without the guide's marks: **bold**, `code`."""
    return re.sub(r"\*\*(.+?)\*\*|`([^`]+)`", lambda m: m.group(1) or m.group(2), text)


def read(root: Any, version: str) -> Dict[str, Any]:
    """{"version": "2.5", "items": [{"name", "what", "text"}]}; no items when the guide or the list isn't here."""
    nothing: Dict[str, Any] = {"version": str(version), "items": []}
    try:
        text = (Path(root) / GUIDE).read_text(encoding="utf-8")
    except OSError:
        return nothing
    for short in (str(version), ".".join(str(version).split(".")[:2])):   # "New in 2.0.2", else "New in 2.0"
        found = re.search(r"^## New in " + re.escape(short) + r"\s*$(?P<body>.*?)(?=^## |\Z)", text, re.M | re.S)
        if found:
            return {"version": short, "items": [{"name": name, "what": _first(what), "text": what.strip()}
                                                for name, what in _ITEM.findall(found.group("body"))]}
    return nothing


async def tour(root: Any, version: str, context: Any = None) -> Dict[str, Any]:
    """The same list for the screen: a short sentence each, and something to say to try it. What to say is the first
    phrase in quotes that JARVIS really has a command for, so the tour never offers words that do nothing."""
    from ..ai.tools.assist_phrases import assist_said

    shown = read(root, version)
    items: List[Dict[str, str]] = []
    for item in shown["items"]:
        say: Optional[str] = None
        for phrase in re.findall(r"“([^”]{4,80})”", item["text"]):
            try:
                if await assist_said(phrase, context if context is not None else {}) is not None:
                    say = phrase
                    break
            except Exception:
                continue
        items.append({"name": _plain(item["name"]), "what": _plain(item["what"]), "say": say or ""})
    return {"version": shown["version"], "items": items}
