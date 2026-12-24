"""3.0 (86, the owner's list): tab control's words -- "close my YouTube tabs", "reopen what I closed".

The closing and reopening are chrome_close_tabs / chrome_reopen_tab (computer_tools.py), through the JARVIS
extension in Chrome and Edge. Closing more than three asks first, as it always has.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a couple of": 2, "a few": 3}
_COUNT = r"(?P<n>\d+|one|two|three|four|five|a\s+couple\s+of|a\s+few)"
_REOPEN = re.compile(
    r"(?:re-?open|bring\s+back|restore|undo\s+clos(?:e|ing))\s+(?:the\s+|my\s+)?(?:(?:last|recently)\s+)?"
    rf"(?:{_COUNT}\s+)?(?:(?:last|recently)\s+)?(?:closed\s+)?(?:tabs?|pages?)(?:\s+(?:i|that\s+i)\s+(?:just\s+)?closed)?"
    r"|re-?open\s+what\s+i\s+(?:just\s+)?closed|bring\s+back\s+what\s+i\s+(?:just\s+)?closed"
    r"|undo\s+(?:that\s+)?close(?:\s+tab)?|open\s+(?:the\s+)?(?:last\s+)?(?:tab|page)\s+i\s+(?:just\s+)?closed", re.I)
_CLOSE = re.compile(r"close\s+(?:all\s+)?(?:of\s+)?(?:my\s+|the\s+)?(?P<what>.+?)\s+tabs?(?:\s+in\s+(?:chrome|edge))?", re.I)
_NOT_A_NAME = re.compile(r"(?:all|every|these|those|this|that|the|my|other|open|current|extra|old|\d+|other\s+\w+)", re.I)


def tab_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you)\s+)?", "", said,
                  flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)
    found = _REOPEN.fullmatch(said)
    if found:
        n = (found.groupdict().get("n") or "").lower()
        count = int(n) if n.isdigit() else _NUMBERS.get(" ".join(n.split()), 1)
        return "chrome_reopen_tab", {"count": max(1, min(count, 10))}
    found = _CLOSE.fullmatch(said)
    if found:
        what = found.group("what").strip(" \"'“”")
        if what and not _NOT_A_NAME.fullmatch(what) and len(what) <= 40:
            return "chrome_close_tabs", {"match": what}
    return None


__all__ = ["tab_said"]
