"""Focus mode (3.0, the owner's list 26): "focus for 45 minutes on my essay", "stop focusing", "how long left?".

The session itself is services/focus_guard.py: focus mode on, the time on the screen, a nudge when they drift.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please\s+|can\s+you\s+|could\s+you\s+|let'?s\s+|i\s+want\s+to\s+|"
                   r"i\s+need\s+to\s+|help\s+me\s+)", re.I)
_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20,
          "twenty five": 25, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90,
          "half a": 0.5, "half an": 0.5}
_TIME = re.compile(r"\b(?:for\s+)?(?P<n>\d{1,3}|half\s+an?|an?|one|two|three|five|ten|fifteen|twenty[- ]five|twenty|"
                   r"thirty|forty[- ]five|forty|fifty|sixty|ninety)[\s-]*(?P<unit>minutes?|mins?|m|hours?|hrs?|h)\b", re.I)
_START = re.compile(r"(?:(?P<lead>start\s+(?:a\s+|my\s+)?focus(?:\s+(?:session|mode|time|timer))?|"
                    r"(?:turn\s+on\s+)?focus\s+(?:mode|time)(?:\s+on)?|(?:start\s+a\s+)?pomodoro|"
                    r"time\s+to\s+(?:focus|lock\s+in))|(?P<bare>focus|lock\s+in))(?P<rest>(?:\s.*)?)", re.I)
_REST = re.compile(r"(?:for|on|while|so\s+i\s+can|to\s+(?:work|study|write|finish|do))\b|\d|"
                   r"(?:half|an?|one|two|three|five|ten|fifteen|twenty|thirty|forty|fifty|sixty|ninety)\b", re.I)
_STOP = re.compile(r"(?:stop|end|finish|quit|cancel)\s+(?:the\s+|my\s+)?focus(?:ing|\s+session|\s+mode|\s+time)?|"
                   r"i'?m\s+done\s+focusing|turn\s+off\s+focus\s+mode|focus\s+mode\s+off", re.I)
_LEFT = re.compile(r"how\s+(?:long|much\s+time|many\s+minutes)\s+(?:is\s+|do\s+i\s+have\s+)?left(?:\s+(?:of|on|in)\s+"
                   r"(?:my\s+|the\s+)?focus(?:\s+session)?)?|how'?s\s+my\s+focus(?:\s+session)?(?:\s+going)?|"
                   r"(?:am\s+i|are\s+we)\s+(?:still\s+)?focusing", re.I)


def _minutes_in(text: str) -> Optional[int]:
    m = _TIME.search(text or "")
    if not m:
        return None
    raw = re.sub(r"[\s-]+", " ", m.group("n").lower())
    n = float(raw) if raw.isdigit() else _WORDS.get(raw)
    if not n:
        return None
    if m.group("unit").lower().startswith("h"):
        n *= 60
    return int(round(n)) or None


def _goal_in(rest: str) -> str:
    rest = _TIME.sub(" ", rest or "")
    m = re.search(r"\b(?:on|for|while\s+i(?:'m)?\s+(?:work\s+on|do|finish|write|study))\s+(?P<goal>.+)$", rest, re.I)
    if not m:
        return ""
    goal = re.sub(r"\s+", " ", m.group("goal")).strip(" ,.")
    return "" if re.fullmatch(r"(?:a\s+(?:bit|while)|now|me)", goal, re.I) else goal


def focus_said(message: str, guard=None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The focus phrases. A bare "how long left?" is only about focus while a session is running."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    for _ in range(2):
        said = _LEAD.sub("", said)
    if _STOP.fullmatch(said):
        return "end_focus", {}
    if _LEFT.fullmatch(said) and ("focus" in said.lower() or getattr(guard, "session", None) is not None):
        return "focus_left", {}
    m = _START.fullmatch(said)
    if m:
        rest = (m.group("rest") or "").strip()
        if rest and not _REST.match(rest):
            return None                                    # "lock in the order" is something else
        # Bare "focus" ("focus on the road", "focus the camera") needs a time or "on my ...".
        if m.group("bare") and not (_TIME.search(rest) or re.match(r"on\s+my\s+\w+", rest, re.I)):
            return None
        if re.search(r"\b(?:camera|lens|picture|photo|window|road)\b", rest, re.I):
            return None
        args: Dict[str, Any] = {}
        minutes = _minutes_in(rest)
        if minutes:
            args["minutes"] = minutes
        goal = _goal_in(rest)
        if goal:
            args["intent"] = goal
        return "start_focus_session", args
    return None


def register(registry: ToolRegistry) -> None:
    from ...services.focus_guard import yours

    @registry.add(
        "end_focus",
        "End the focus session that is running and say how it went (how long, what they drifted to, what "
        "notifications waited). Use for 'stop focusing', 'I'm done focusing', 'end focus mode'.",
        {"type": "object", "properties": {}},
        category="planning",
    )
    async def end_focus(ctx):
        guard = ctx.get("focus_guard")
        if guard is None:
            return fail("Focus mode isn't available in this build.")
        if guard.session is None:
            return ok({"on": False}, "No focus session is running.")
        result = await guard.end("ended")
        return ok(result, result["said"])

    @registry.add(
        "focus_left",
        "How much time is left in the focus session that is running, and what it is for. Use for 'how long "
        "left?', 'how's my focus session going?', 'am I still focusing?'.",
        {"type": "object", "properties": {}},
        category="planning",
    )
    async def focus_left(ctx):
        guard = ctx.get("focus_guard")
        state = guard.state() if guard is not None else {"on": False}
        if not state.get("on"):
            return ok(state, "No focus session is running. Say “focus for 25 minutes” to start one.")
        minutes = max(1, round(state["left_s"] / 60)) if state["left_s"] >= 60 else 0
        left = f"{minutes} minute{'s' if minutes != 1 else ''}" if minutes else "under a minute"
        what = f" on {yours(state['goal'])}" if state.get("goal") else ""
        drifts = (f" You've drifted {state['drifts']} time{'s' if state['drifts'] != 1 else ''} so far."
                  if state.get("drifts") else "")
        return ok(state, f"{left} left of your focus session{what}.{drifts}")
