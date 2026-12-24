"""3.0 (88, the owner's list): "tidy my Downloads every week" -- services/downloads_tidy.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .app_tools import ask_owner
from .registry import Risk, ToolRegistry, fail, ok

_DL = r"(?:my\s+|the\s+)?downloads(?:\s+folder)?"
_TIDY = r"(?:tidy(?:\s+up)?|clean(?:\s+up)?|sort(?:\s+out)?|organi[sz]e)"
_SAID = [
    ("undo", re.compile(rf"(?:undo|put\s+back|reverse)\s+(?:the\s+|my\s+)?(?:last\s+)?downloads?\s+(?:clean(?:\s*-?\s*up)?|tidy|sort)"
                        rf"|put\s+(?:my\s+)?downloads\s+back(?:\s+how\s+(?:they|it)\s+was)?", re.I)),
    ("off", re.compile(rf"(?:stop|don'?t)\s+(?:tidying|cleaning|sorting|organi[sz]ing)\s+{_DL}(?:\s+every\s+week)?"
                       rf"|(?:turn|switch)\s+off\s+(?:the\s+)?(?:weekly\s+)?downloads?\s+(?:clean(?:er|\s*-?\s*up)?|tidy)", re.I)),
    ("on", re.compile(rf"{_TIDY}\s+{_DL}\s+(?:every|each|once\s+a)\s+week(?:ly)?|{_TIDY}\s+{_DL}\s+weekly"
                      rf"|(?:turn|switch)\s+on\s+(?:the\s+)?(?:weekly\s+)?downloads?\s+(?:clean(?:er|\s*-?\s*up)?|tidy)", re.I)),
    ("now", re.compile(rf"{_TIDY}\s+{_DL}(?:\s+(?:now|by\s+type))?", re.I)),
    ("status", re.compile(r"(?:is|are)\s+(?:the\s+)?downloads?\s+(?:clean(?:er|\s*-?\s*up)?|tidy)\s+on|when\s+(?:do|will)\s+you\s+"
                          r"(?:tidy|clean|sort)\s+(?:my\s+)?downloads", re.I)),
]


def tidy_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you)\s+)?", "", said,
                  flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)
    for action, pattern in _SAID:
        if pattern.fullmatch(said):
            return "tidy_downloads", {"action": action}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "tidy_downloads",
        "The Downloads cleaner: sort the Downloads folder's files into folders by type (Images, Video, Audio, "
        "Documents, Spreadsheets, Archives, Installers, 3D models) inside Downloads. Nothing is deleted; files from the last day "
        "and unfinished downloads are left. action: now (asks first), on (every week), off, undo (the last run), "
        "status.",
        {"type": "object", "properties": {"action": {"type": "string",
                                                     "enum": ["now", "on", "off", "undo", "status"]}},
         "required": ["action"]},
        permission="files.write",
        category="downloads folder tidy clean sort organize files weekly",
        timeout=200.0,
    )
    async def tidy_downloads(ctx, action: str = "now"):
        from ...services.downloads_tidy import when_said

        service = ctx.get("downloads_tidy")
        if service is None:
            return fail("The Downloads cleaner isn't available here.")
        action = (action or "now").lower()
        config = await service.config()
        if action == "on":
            await service.set(on=True)
            return ok({"on": True}, f"Done: I'll sort your Downloads by type every week, {when_said(config)}. Nothing "
                                    "gets deleted, and “undo the Downloads clean-up” puts a run back.")
        if action == "off":
            await service.set(on=False)
            return ok({"on": False}, "Okay: no more weekly Downloads clean-ups.")
        if action == "undo":
            back = await service.undo()
            if back["none"]:
                return ok(back, "There's no Downloads clean-up to undo.")
            return ok(back, f"Put {back['back']} file{'s' * (back['back'] != 1)} back where they were."
                      + (f" {back['left']} couldn't go back (moved again, or something else is there now)."
                         if back["left"] else ""))
        if action == "status":
            last = config.get("last") or {}
            said = (f"The weekly Downloads clean-up is on: {when_said(config)}." if config.get("on") else
                    "The weekly Downloads clean-up is off. Say “tidy my Downloads every week” to turn it on.")
            if last.get("at"):
                said += f" Last time it sorted {last.get('moved', 0)} files."
            return ok({"config": config}, said)
        moves = service.plan()
        if not moves:
            return ok({"moved": 0}, "Your Downloads are already tidy: nothing older than a day needs sorting.")
        summary = service.counted(moves)
        if not await ask_owner(ctx, "tidy_downloads", f"Sort {len(moves)} files in Downloads into folders by type "
                                                      f"({summary})? Nothing is deleted.", risk=Risk.MEDIUM):
            return fail("Okay, I left your Downloads as they are.")
        done = await service.tidy()
        return ok(done, f"Done: sorted {done['moved']} files ({done['summary']})."
                  + (f" {done['failed']} couldn't move (open somewhere?)." if done["failed"] else "")
                  + " Say “undo the Downloads clean-up” to put them back.")


__all__ = ["tidy_said", "register"]
