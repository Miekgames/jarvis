"""The nightly restart (services/night_restart.py), by voice or typed.

"restart my pc every night at 1 am", "set the nightly restart to 12:30 am",
"turn off the nightly restart", "when does my pc restart?".
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_PC = r"(?:(?:my|the|this|your)\s+)?(?:pc|computer|machine|desktop|laptop|system)"
_NIGHTLY = r"(?:(?:every|each)\s+night|nightly|every\s+day|daily|once\s+a\s+(?:night|day))"
_RESTART = r"(?:restarts?|reboots?)"
_NIGHT_RESTART = rf"(?:the\s+|my\s+|a\s+)?(?:nightly|night(?:time)?|overnight)\s+{_RESTART}"

_STATUS = re.compile(
    rf"(?:when|what\s+time)\s+(?:does|will|do\s+you)\s+(?:{_PC}\s+)?(?:restart|reboot)(?:\s+{_PC})?"
    rf"(?:\s+(?:tonight|at\s+night|{_NIGHTLY}))?"
    rf"|is\s+{_NIGHT_RESTART}\s+on|(?:what'?s|tell\s+me\s+about)\s+{_NIGHT_RESTART}(?:\s+set\s+to)?"
    rf"|(?:do\s+you|are\s+you\s+going\s+to)\s+(?:restart|reboot)\s+{_PC}\s+(?:tonight|{_NIGHTLY})", re.I)
_OFF = re.compile(
    rf"(?:turn|switch)\s+off\s+{_NIGHT_RESTART}|(?:cancel|disable|remove|stop)\s+{_NIGHT_RESTART}"
    rf"|(?:stop|quit)\s+(?:restarting|rebooting)\s+{_PC}(?:\s+(?:{_NIGHTLY}|at\s+night))?"
    rf"|(?:don'?t|do\s+not|no\s+more)\s+(?:restart|reboot)(?:ing)?\s+{_PC}\s+(?:{_NIGHTLY}|at\s+night)(?:\s+any\s*more)?", re.I)
# "skip tonight's restart", "don't restart my pc tonight", "cancel the restart tonight" (the owner, 2026-12-23: "cancel
# the reset tonight"): only the next one. "Restart tonight after all" undoes it.
_TONIGHT = r"(?:tonight|this\s+(?:night|evening)|for\s+tonight|just\s+(?:for\s+)?tonight|(?:just\s+)?this\s+once)"
_SKIP = re.compile(
    rf"(?:skip|cancel|stop|don'?t\s+do|hold\s+off\s+on|no)\s+(?:tonight'?s|the|my|this)\s+(?:nightly\s+|night\s+)?(?:restart|reset|reboot)"
    rf"(?:\s+(?:on\s+)?{_PC})?(?:\s+{_TONIGHT})?"
    rf"|(?:skip|cancel)\s+(?:the\s+)?(?:restart|reset|reboot)\s+{_TONIGHT}"
    rf"|(?:don'?t|do\s+not)\s+(?:restart|reset|reboot)\s+(?:{_PC}\s+)?{_TONIGHT}", re.I)
_UNSKIP = re.compile(
    rf"(?:restart|reboot)\s+(?:{_PC}\s+)?tonight\s+after\s+all|(?:don'?t|do\s+not)\s+skip\s+(?:tonight'?s|the)\s+"
    rf"(?:nightly\s+)?(?:restart|reset|reboot)(?:\s+tonight)?|(?:undo|cancel)\s+(?:the\s+)?skip", re.I)
_ON = re.compile(
    rf"(?:(?:restart|reboot)\s+{_PC}(?P<rest>.*)"
    rf"|(?:set|schedule|turn\s+on|switch\s+on|change|move|make|put)\s+{_NIGHT_RESTART}(?P<rest2>.*))", re.I)


def night_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|i\s+want\s+you\s+to\s+)", "", said, flags=re.I)
    if _UNSKIP.fullmatch(said):
        return "night_restart", {"action": "unskip"}
    if _SKIP.fullmatch(said) and (re.search(r"\btonight|\bthis\s+(?:once|night|evening)\b", said, re.I)
                                   or said.lower().startswith("skip")):  # "cancel the nightly restart" stays "off"
        return "night_restart", {"action": "skip"}
    if not re.search(r"\b(?:restart|reboot)", said, re.I):
        return None
    if _STATUS.fullmatch(said):
        return "night_restart", {"action": "status"}
    if _OFF.fullmatch(said):
        return "night_restart", {"action": "off"}
    m = _ON.fullmatch(said)
    if m is None:
        return None
    rest = m.group("rest") if m.group("rest") is not None else m.group("rest2") or ""
    if m.group("rest") is not None and not re.search(rf"\b{_NIGHTLY}\b", rest, re.I):
        return None                                     # "restart my pc": now, not every night (power_control)
    from ...services.night_restart import parse_time

    when = re.sub(rf"\b{_NIGHTLY}\b", " ", rest, flags=re.I)
    return "night_restart", {"action": "on", "at": parse_time(when) or ""}


def _summary(arguments: Dict[str, Any]) -> str:
    from ...services.night_restart import parse_time, say_time

    at = parse_time(str(arguments.get("at") or "")) or ""
    when = say_time(at) if at else "the time set (12 AM unless you've changed it)"
    return (f"Restart this PC every night at {when}? It waits until nobody's used the PC for 10 minutes and "
            f"JARVIS has no job running, warns 2 minutes ahead, and anything unsaved in open programs is lost.")


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "night_restart",
        "Restart the PC once every night at a set time (12 AM unless asked), when nobody's using it, so it gets "
        "a fresh start; sleep mode comes back on afterwards. 'restart my pc every night at 1 am', "
        "'turn off the nightly restart', 'when does my pc restart?', 'skip tonight's restart' (only tonight).",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["on", "off", "status", "skip", "unskip"],
                       "description": "skip: only the next one (tonight's), later nights as set; unskip undoes it"},
            "at": {"type": "string", "description": "the time, e.g. '12 am', '1:30 am'; empty keeps the one set"},
        }, "required": ["action"]},
        permission="system.power",
        risk=Risk.LOW,
        risk_for=lambda ctx, a: Risk.HIGH if a.get("action") == "on" else None,
        confirm_summary=_summary,
        category="system restart reboot night nightly power",
    )
    async def night_restart(ctx, action: str, at: str = ""):
        service = ctx.get("night_restart")
        if service is None:
            return fail("The nightly restart isn't running.")
        if action == "status":
            return ok(await service.status(), await service.describe())
        if action == "off":
            await service.change(on=False)
            return ok(await service.status(), "The nightly restart is off.")
        if action in ("skip", "unskip"):
            if not (await service.settings())["on"]:
                return ok(await service.status(), "The nightly restart is off, so there's nothing to skip.")
            from datetime import datetime, timedelta

            from ...core.util import clock as say_clock

            night = await service.skip_next(skip=action == "skip")
            day = "tonight" if night - datetime.now() <= timedelta(hours=24) else night.strftime("%A")
            when = f"{day} at {say_clock(night)}"
            if action == "skip":
                return ok(await service.status(), f"OK, I'll skip the restart {when}. The nights after are as usual.")
            return ok(await service.status(), f"OK, the restart {when} is back on.")
        try:
            await service.change(on=True, at=at or None)
        except ValueError as exc:
            return fail(str(exc))
        return ok(await service.status(), await service.describe())
