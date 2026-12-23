"""Weather alerts (3.0, the owner's list 30): "any weather alerts?", "turn off weather alerts".

The checking itself is services/weather_alerts.py: official US warnings from the National Weather Service,
or a heads-up from the forecast elsewhere, told once each as they come in.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_ALERTS = r"(?:severe\s+)?weather\s+(?:alerts?|warnings?)"
_ASK = re.compile(r"(?:are\s+there\s+)?any\s+" + _ALERTS + r"(?:\s+(?:for\s+)?(?:today|tonight|right\s+now|now|here))?"
                  + r"|(?:check|show|read)\s+(?:me\s+)?(?:the\s+|my\s+)?" + _ALERTS
                  + r"|(?:is\s+there\s+)?(?:a|any)\s+(?:storm|tornado|flood|winter\s+storm|severe\s+weather)\s+(?:warning|watch|alert)"
                  r"(?:\s+(?:for\s+)?(?:today|tonight|right\s+now|now|here))?", re.I)
_SWITCH = re.compile(r"(?P<how>turn\s+on|switch\s+on|enable|start|turn\s+off|switch\s+off|disable|stop|mute)\s+"
                     r"(?:the\s+|my\s+)?" + _ALERTS, re.I)


def weather_alert_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?.!").split())
    said = re.sub(r"^(?:hey\s+)?jarvis,?\s+|,?\s+(?:please|jarvis)$", "", said, flags=re.I)
    if _ASK.fullmatch(said):
        return "weather_alerts", {"action": "check"}
    switch = _SWITCH.fullmatch(said)
    if switch:
        on = switch.group("how").lower().replace("switch", "turn") in ("turn on", "enable", "start")
        return "weather_alerts", {"action": "on" if on else "off"}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "weather_alerts",
        "Weather warnings for the owner's city. action 'check' says what's out now (official National Weather "
        "Service alerts in the US, a heads-up from the forecast elsewhere); 'on' / 'off' turns JARVIS speaking up "
        "by itself when a new one comes in. Use for 'any weather alerts?', 'is there a storm warning?', "
        "'turn off weather alerts'.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["check", "on", "off"]}},
         "required": ["action"]},
        permission="web.fetch",
        risk=Risk.LOW,
        category="information",
        timeout=40.0,
    )
    async def weather_alerts(ctx, action: str = "check"):
        alerts = ctx.get("weather_alerts")
        if alerts is None:
            return fail("Weather alerts aren't available in this build.")
        if action == "on":
            state = await alerts.switch(True)
            return ok(state, "Weather alerts are on. I'll check every 15 minutes and tell you when a warning comes "
                             "in for your city — a warning gets through even in focus or gaming mode.")
        if action == "off":
            state = await alerts.switch(False)
            return ok(state, "Weather alerts are off. You can still ask “any weather alerts?”.")
        said = await alerts.answer()
        return ok({"alerts": alerts.current, "source": alerts.source}, said)
