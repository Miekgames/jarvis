"""Device batteries (3.0, the owner's list 47): "battery levels", "how much battery do my headphones have?",
"is my controller charged?", "turn off battery warnings". services/device_batteries.py reads them."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_ALL = re.compile(r"(?:what(?:'s|\s+are|\s+is)\s+)?(?:my\s+|the\s+)?(?:device\s+)?batter(?:y|ies)(?:\s+levels?)?"
                  r"|check\s+(?:my\s+|the\s+)?(?:device\s+)?batter(?:y|ies)(?:\s+levels?)?|how\s+are\s+my\s+batteries"
                  r"|(?:show|list)\s+(?:me\s+)?(?:my\s+|the\s+|all\s+(?:my\s+)?)?(?:devices?'?\s+)?batter(?:y|ies)(?:\s+levels?)?"
                  r"|how'?s\s+(?:my\s+|the\s+)?batter(?:y|ies)(?:\s+doing)?"   # the tester's list (3.0.0-alpha1)
                  r"|how\s+much\s+battery\s+(?:do\s+i\s+have|is\s+left)(?:\s+left)?", re.I)
_ONE = re.compile(r"how\s+much\s+(?:battery|charge)\s+(?:do|does|is\s+(?:left\s+)?(?:in|on))\s+(?:my|the)\s+(?P<a>.+?)"
                  r"(?:\s+(?:have|got))?(?:\s+left)?"
                  r"|(?:is|are)\s+(?:my|the)\s+(?P<b>.+?)\s+(?:charged|dying|low\s+on\s+(?:battery|charge)"
                  r"|running\s+low(?:\s+on\s+(?:battery|charge))?)"
                  r"|(?:what(?:'s|\s+is)\s+)?(?:my|the)\s+(?P<c>.+?)(?:'s?)?\s+battery(?:\s+(?:level|at|like|life))?"
                  r"|how\s+charged\s+(?:is|are)\s+(?:my|the)\s+(?P<d>.+)", re.I)
_WARN = re.compile(r"turn\s+(?P<how>on|off)\s+(?:the\s+)?(?:low\s+)?battery\s+(?:warnings?|alerts?|heads[\s-]?ups?)"
                   r"|(?P<stop>stop|don't)\s+(?:warn(?:ing)?|tell(?:ing)?)\s+me\s+about\s+(?:low\s+)?batter(?:y|ies)", re.I)


def battery_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().replace("’", "'").split()).rstrip("?!.")
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)
    found = _WARN.fullmatch(said)
    if found:
        return "device_batteries", {"warnings": "off" if found.group("stop") or found.group("how") == "off" else "on"}
    if _ALL.fullmatch(said):
        return "device_batteries", {}
    found = _ONE.fullmatch(said)
    if found:
        name = next(g for g in found.groups() if g)
        if name.lower() in ("phone's", "battery"):
            name = "phone"
        return "device_batteries", {"name": name.strip()}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "device_batteries",
        "Battery levels Windows knows: connected Bluetooth headphones, earbuds, controllers, mice, keyboards and a "
        "phone connected by Bluetooth; Xbox controllers; this PC's own battery. `name` for one ('headphones', "
        "'controller'); `warnings` on/off for the low-battery heads-ups (under 15%, once a day each). Only reads.",
        {"type": "object", "properties": {
            "name": {"type": "string"},
            "warnings": {"type": "string", "enum": ["on", "off"]},
        }},
        permission="system.info",
        category="battery batteries charge headphones controller earbuds mouse keyboard",
    )
    async def device_batteries(ctx, name: str = "", warnings: str = ""):
        from ...services.device_batteries import PHONE_ANSWER, line, _PHONE

        batteries = ctx.get("device_batteries")
        if batteries is None:
            return fail("Reading device batteries isn't available.")
        if warnings in ("on", "off"):
            await batteries.set_warnings(warnings == "on")
            return ok({"warnings": warnings}, "Okay, I'll tell you when a device's battery is low." if warnings == "on"
                      else "Okay, no more low-battery heads-ups. Say “turn on battery warnings” to have them back.")
        devices = await batteries.levels()
        chosen = batteries.pick(devices, name) if name else devices
        connected = [d for d in chosen if d.get("connected") is not False]
        if name and _PHONE.search(name) and not connected:
            return ok({"devices": chosen}, PHONE_ANSWER)
        if name and chosen and not connected:
            return ok({"devices": chosen}, " ".join(f"{d['name']} isn't connected right now, so I can't see its battery."
                                                    for d in chosen[:3]))
        if name and not chosen:
            return fail(f"I don't see a battery for “{name}”. Windows only knows the ones of connected Bluetooth "
                        "devices, Xbox controllers and this PC.")
        if name and len(connected) == 1:
            return ok({"devices": connected}, line(connected[0]) + ".")
        if not chosen:
            return ok({"devices": []}, "No device is telling Windows its battery right now (connected Bluetooth "
                                       "headphones, controllers and the like do).")
        listed = sorted(chosen, key=lambda d: d.get("connected") is False)
        head = "" if connected else "Nothing with a battery is connected right now.\n"
        return ok({"devices": chosen}, head + "\n".join("- " + line(d) for d in listed))
