"""Package tracker (3.0, the owner's list 41): "track 1Z999AA10123456784 as the new keyboard", "stop tracking the
keyboard". Where packages are is the `packages` tool (personal_assistant_tools.py); the list and the carriers' pages
are services/package_tracker.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_ADD = re.compile(r"(?:track|follow|add\s+(?:the\s+)?tracking(?:\s+number)?)\s+(?:my\s+|the\s+|this\s+)?"
                  r"(?:package|parcel|delivery|tracking\s+number|number)?\s*(?:number\s+)?"
                  # every group of a number with spaces has a digit, so "1Z999AA10123456784 as the keyboard" stops at "as"
                  r"(?P<n>[A-Z0-9]*\d[A-Z0-9]*(?:[ -][A-Z0-9]*\d[A-Z0-9]*)*)"
                  r"(?:[,\s]+(?:as|for|called|it'?s|from|on|via|with|by)\s+(?P<rest>.+))?", re.I)
_DROP = re.compile(r"(?:stop\s+tracking|untrack|forget|remove)\s+(?:the\s+|my\s+)?(?P<what>.+?)"
                   r"(?:\s+(?:package|parcel|delivery|tracking(?:\s+number)?))?", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    return re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)


def track_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    from ...services.package_tracker import carrier_named, clean_number

    said = _said(message)
    found = _ADD.fullmatch(said)
    if found:
        number = clean_number(found.group("n"))
        if len(re.findall(r"\d", number)) >= 4 and 8 <= len(number) <= 34:
            rest = (found.group("rest") or "").strip()
            # Only "with FedEx" on its own names the carrier; "as the keyboard from Amazon" is a name (Amazon ships by UPS).
            carrier = carrier_named(rest) if len(rest.split()) <= 2 else ""
            label = "" if carrier else re.sub(r"^(?:the|my)\s+", "", rest, flags=re.I)
            return "track_package", {"number": number, "name": label, "carrier": carrier}
    found = _DROP.fullmatch(said)
    if found and re.search(r"\b(?:package|parcel|delivery)\b|\d{6}", said, re.I) \
            and not re.match(r"forget\s+(?:it|that|what)", said, re.I):
        return "track_package", {"action": "remove", "number": found.group("what").strip()}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "track_package",
        "Keep a tracking number the owner gives (UPS, USPS, FedEx, DHL, Amazon) so the package is in their list with "
        "a link to the carrier's own tracking page, even without email; or stop tracking one. `number`: the tracking "
        "number (or, to remove, the number or the owner's name for it); `name`: what's in it ('the new keyboard'); "
        "`carrier` if they said. 'track 1Z999AA10123456784 as the new keyboard', 'stop tracking the keyboard'.",
        {"type": "object", "properties": {
            "number": {"type": "string"},
            "name": {"type": "string"},
            "carrier": {"type": "string"},
            "action": {"type": "string", "enum": ["add", "remove"]},
        }, "required": ["number"]},
        permission="system.info",
        risk=Risk.LOW,
        category="package parcel tracking number track delivery carrier ups usps fedex dhl",
    )
    async def track_package(ctx, number: str, name: str = "", carrier: str = "", action: str = "add"):
        from ...services.package_tracker import line

        tracker = ctx.get("package_tracker")
        if tracker is None:
            return fail("Package tracking isn't available.")
        if action == "remove":
            gone = await tracker.remove(number)
            if gone is None:
                return fail("I'm not tracking a package by that name or number.")
            what = gone.get("label") or gone["tracking"]
            return ok({"removed": gone}, f"I've stopped tracking {what}.")
        try:
            row = await tracker.add(number, name, carrier)
        except ValueError as exc:
            return fail(str(exc))
        shown = (await tracker.together([]))
        mine = next((p for p in shown if p.get("tracking") == row["tracking"]), None)
        what = row["label"] or "it"
        if mine and mine.get("link"):
            return ok({"package": mine}, f"Tracking {what} ({row['carrier']} {row['tracking']}). It's in “where are my "
                                         f"packages” for 30 days; its status is on {row['carrier']}'s page.",
                      links=[{"label": f"Track on {row['carrier']}", "url": mine["link"]}])
        return ok({"package": row}, f"Tracking {row['tracking']}, but I can't tell its carrier from the number: say "
                                    f"“track {row['tracking']} with FedEx” (or UPS, USPS, DHL, Amazon) to get its "
                                    "tracking page.\n"
                                    + line(mine or row))
