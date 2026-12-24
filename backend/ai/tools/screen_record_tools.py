"""3.0 (84, the owner's list): "record my screen" ... "stop recording" -- services/screen_recorder.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_SCREEN = r"(?:my\s+|the\s+|this\s+)?(?:screen|desktop|pc|computer)"
_START = re.compile(rf"(?:start\s+)?record(?:ing)?\s+{_SCREEN}|(?:start|begin|make|do)\s+(?:a\s+)?screen\s*recording"
                    rf"|screen\s*record(?:\s+{_SCREEN})?|(?:start|begin)\s+recording\s+{_SCREEN}", re.I)
_STOP = re.compile(rf"stop\s+(?:the\s+)?(?:screen\s*)?recording(?:\s+{_SCREEN})?|(?:end|finish)\s+(?:the\s+)?(?:screen\s*)?recording"
                   rf"|stop\s+recording\s+(?:it|that)|that'?s\s+enough\s+recording", re.I)


def record_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you)\s+)?", "", said,
                  flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me|now)$", "", said, flags=re.I)
    if _STOP.fullmatch(said):
        return "screen_record", {"action": "stop"}
    if _START.fullmatch(said):
        return "screen_record", {"action": "start"}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "screen_record",
        "Record the PC's main screen to a video (no sound) until told to stop: 'record my screen', 'stop "
        "recording'. Saved in Videos\\JARVIS recordings. action: start, stop, status.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["start", "stop", "status"]}},
         "required": ["action"]},
        permission="system.screenshot",
        category="record screen recording video capture desktop clip stop recording",
        timeout=60.0,
    )
    async def screen_record(ctx, action: str = "start"):
        recorder = ctx.get("screen_recorder")
        if recorder is None:
            return fail("Screen recording isn't available here.")
        action = (action or "start").lower()
        if action == "status":
            state = recorder.status()
            if not state["recording"]:
                return ok(state, "I'm not recording the screen.")
            return ok(state, f"Recording the screen: {state['seconds'] // 60}:{state['seconds'] % 60:02d} so far.")
        if action == "stop":
            done = await recorder.stop()
            if done.get("none"):
                return ok(done, "I'm not recording the screen.")
            if not done.get("saved"):
                return fail(f"The recording stopped, but it didn't save: {done.get('why')}.")
            minutes, seconds = divmod(int(done["seconds"]), 60)
            return ok(done, f"⏹ Saved the recording ({minutes}:{seconds:02d}) in Videos\\JARVIS recordings.")
        started = await recorder.start()
        if started.get("already"):
            return ok(started, "I'm already recording the screen. Say “stop recording” to finish.")
        if not started.get("started"):
            return fail(started.get("why") or "The recording didn't start.")
        return ok(started, "⏺ Recording your screen (no sound). Say “stop recording” when you're done; it stops by "
                           "itself after an hour.")


__all__ = ["record_said", "register"]
