"""The phone drop (3.0, the owner's list 34 and 35): "send a screenshot to my phone", "send number 2 to my phone"
(after "find ..."), "send budget.xlsx to my phone", "show the phone drop". From the phone, the drop card's
"Send a file to the PC" saves it in Downloads\\From your phone. The service is services/phone_drop.py."""
from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_PHONE = r"(?:to|on(?:to)?)\s+(?:my\s+|the\s+)?(?:phone|iphone|mobile|cell)"
_SHOT = re.compile(r"(?:(?:take|grab|snap)\s+a\s+screen\s*shot\s+(?:and\s+)?(?:send|put)\s+it\s+" + _PHONE
                   + r"|(?:send|put|text|push)\s+(?:me\s+)?(?:a\s+|the\s+)?(?:screen\s*shot|(?:picture|photo|pic)\s+of\s+(?:my\s+|the\s+)?screen|my\s+screen)\s+"
                   + _PHONE + r"|screen\s*shot\s+" + _PHONE + r")", re.I)
_WORDS = {"one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3, "four": 4, "fourth": 4, "five": 5,
          "fifth": 5, "six": 6, "sixth": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_NUMBERED = re.compile(r"send\s+(?:the\s+)?(?:number\s+|#\s*)?(?P<n>\d{1,2}|" + "|".join(_WORDS) + r")(?:\s+one)?\s+"
                       + _PHONE, re.I)
_THAT = re.compile(r"send\s+(?:that|it|this|that\s+one|this\s+one|that\s+file|this\s+file)\s+" + _PHONE, re.I)
_NAMED = re.compile(r"send\s+(?:me\s+)?(?:the\s+|my\s+|a\s+)?(?P<what>.+?)\s+" + _PHONE, re.I)
_FILEISH = re.compile(r"\.[a-z0-9]{2,5}\b|\b(?:file|document|doc|pdf|spreadsheet|sheet|photo|picture|video|"
                      r"presentation|slides|zip|essay|resume|report)s?\b", re.I)
_SHELF = re.compile(r"(?:(?:show|open)\s+(?:me\s+)?)?(?:the\s+|my\s+)?(?:phone\s+drop|drop\s+shelf"
                    r"|what\s+i\s+sent\s+to\s+my\s+phone|files?\s+(?:from|for)\s+my\s+phone|what\s+came\s+from\s+my\s+phone)"
                    r"|(?:show|open)\s+(?:me\s+)?the\s+drop"
                    r"|send\s+(?:a\s+)?(?:file|photo|picture)\s+to\s+(?:my\s+|the\s+)?(?:pc|computer)", re.I)


def drop_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)
    said = re.sub(r",?\s+(?:please|jarvis|for\s+me)$", "", said, flags=re.I)
    if not said:
        return None
    if _SHOT.fullmatch(said):
        return "screenshot_to_phone", {}
    if _SHELF.fullmatch(said):
        return "phone_drop", {}
    found = _NUMBERED.fullmatch(said)
    if found:
        raw = found.group("n").lower()
        return "file_to_phone", {"number": int(raw) if raw.isdigit() else _WORDS[raw]}
    if _THAT.fullmatch(said):
        return None                 # "that" may be a file just found, or a recipe just written: the model knows
    found = _NAMED.fullmatch(said)
    if found and _FILEISH.search(found.group("what")) and not re.search(r"\b(?:message|text|link|reminder)\b",
                                                                         found.group("what"), re.I):
        return "file_to_phone", {"name": found.group("what").strip(" '\"")}
    return None


def _how_to_see(item: Dict[str, Any], what: str) -> str:
    if item.get("pushed"):
        return f"Sent {what} to your phone: tap the notification to see it."
    return (f"{what[0].upper() + what[1:]} is waiting for your phone: open JARVIS there and it's under “From your "
            "PC” (or say “show the phone drop”). Turn on notifications on the phone to be told next time.")


def register(registry: ToolRegistry) -> None:
    def _drop(ctx):
        return ctx.get("phone_drop")

    def _links(item: Dict[str, Any]):
        return [{"label": "Open it", "url": f"/api/drop/{item['id']}/file?inline=1"}]

    @registry.add(
        "screenshot_to_phone",
        "Take a screenshot of the PC's screens and send it to the owner's phone (the JARVIS app there): 'send a "
        "screenshot to my phone', 'send my screen to my phone'.",
        {"type": "object", "properties": {}},
        permission="system.screenshot",
        risk=Risk.LOW,
        category="screenshot phone send screen picture drop",
    )
    async def screenshot_to_phone(ctx):
        drop = _drop(ctx)
        if drop is None:
            return fail("The phone drop isn't available yet.")
        try:
            item = await drop.send_screenshot()
        except Exception as exc:
            return fail(f"The screenshot couldn't be taken: {exc}")
        return ok({k: item[k] for k in ("id", "name", "size", "pushed")}, _how_to_see(item, "a screenshot"),
                  links=_links(item))

    @registry.add(
        "file_to_phone",
        "Send a file from the PC to the owner's phone (the JARVIS app there, which downloads it). `number` is its "
        "number in the last find_files list ('send number 2 to my phone'; 0 for 'send that'); `name` a file to look "
        "for ('send budget.xlsx to my phone'); or `path`. Only files in the folders JARVIS may use.",
        {"type": "object", "properties": {
            "number": {"type": "integer"},
            "name": {"type": "string"},
            "path": {"type": "string"},
        }},
        permission="files.read",
        risk=Risk.LOW,
        category="file phone send download drop transfer",
        timeout=120.0,
    )
    async def file_to_phone(ctx, number: Optional[int] = None, name: str = "", path: str = ""):
        drop, finder = _drop(ctx), ctx.get("file_finder")
        if drop is None:
            return fail("The phone drop isn't available yet.")
        if not path and number is not None:
            last = list(getattr(finder, "last", []) or [])
            if number == 0 and time.time() - float(getattr(finder, "last_at", 0) or 0) > 15 * 60:
                last = []                                  # "that" is a file only just after a search
            if number == 0:
                if len(last) != 1:
                    return fail("Which file? Say “find …” first, then “send number 1 to my phone”." if not last else
                                f"Which one? There are {len(last)} in the last search: say “send number 1 to my "
                                "phone”.")
                number = 1
            item = finder.pick(int(number)) if finder is not None else None
            if item is None:
                return fail("There's no file with that number from the last search. Ask me to find it first.")
            path = item["path"]
        if not path and name:
            if finder is None:
                return fail("Finding files isn't available yet.")
            found = await finder.find(f"find {name}", limit=5)
            items = found.get("items") or []
            exact = [i for i in items if i["name"].lower() == name.lower()]
            if len(exact) == 1 or len(items) == 1:
                path = (exact or items)[0]["path"]
            elif not items:
                return fail(f"I couldn't find a file like “{name}” in the folders I can use.")
            else:
                listed = "\n".join(f"{i['number']}. {i['name']} ({i['folder']}, {i['when']})" for i in items)
                return ok({"matches": [i["name"] for i in items]},
                          f"I found {len(items)} like that:\n{listed}\nSay “send number 1 to my phone” (or 2, 3…).")
        if not path:
            return fail("Which file? Say its name, or “find …” first and then “send number 1 to my phone”.")
        try:
            item = await drop.send_file(path)
        except Exception as exc:
            return fail(str(exc))
        return ok({k: item[k] for k in ("id", "name", "size", "pushed")},
                  _how_to_see(item, f"“{item['name']}”"), links=_links(item))

    @registry.add(
        "phone_drop",
        "Open the phone drop card: what was sent to the phone and what came from it, with Download, and Send a file "
        "to the PC (on the phone). 'show the phone drop', 'files from my phone'.",
        {"type": "object", "properties": {}},
        permission="files.read",
        risk=Risk.LOW,
        category="phone drop files sent received transfer",
    )
    async def phone_drop(ctx):
        drop = _drop(ctx)
        if drop is None:
            return fail("The phone drop isn't available yet.")
        shelf = await drop.recent()
        try:
            from ...core.events import bus

            bus.publish("drop.open", {}, source="phone_drop")
        except Exception:
            pass
        to_phone, to_pc = len(shelf["to_phone"]), len(shelf["to_pc"])
        if not (to_phone or to_pc):
            said = ("The phone drop is empty. Say “send a screenshot to my phone”, or on the phone press “Send a file "
                    "to the PC”.")
        else:
            said = (f"The phone drop: {to_phone} sent to your phone, {to_pc} from it (saved in "
                    f"Downloads\\From your phone). Things leave it after a week.")
        return ok({"to_phone": to_phone, "to_pc": to_pc}, said)
