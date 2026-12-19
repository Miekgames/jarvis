"""Camera mode (2.2): "activate camera mode", "stop camera mode", and "tell me more about it".

The looking itself happens on the screen that has the camera (services/camera_mode.py);
these turn the mode on and off by voice and look up what's in front of it.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_START = re.compile(r"(?:(?:please\s+)?(?:activate|start|turn\s+on|switch\s+on|enable|open|go\s+(?:in)?to|enter|"
                    r"put\s+on)\s+)?(?:the\s+)?camera\s+mode(?:\s+on)?(?:\s+please)?|"
                    r"(?:look|see)\s+through\s+(?:my|the)\s+camera", re.I)
_STOP = re.compile(r"(?:stop|end|exit|leave|close|quit|turn\s+off|switch\s+off|disable|cancel)\s+(?:the\s+)?"
                   r"camera(?:\s+mode)?(?:\s+please)?|camera\s+mode\s+off|camera\s+off", re.I)
_MORE = re.compile(r"(?:look\s+it\s+up|tell\s+me\s+(?:more\s+)?about\s+(?:it|that)|what\s+is\s+(?:it|that)\s+exactly|"
                   r"find\s+out\s+more|look\s+that\s+up)", re.I)
_IT_IS = re.compile(r"(?:it'?s|it\s+is|that'?s|that\s+is|this\s+is|those\s+are|they'?re)\s+"
                    r"(?:just\s+)?(?:a|an|my|the|our|some)\s+(?P<thing>[\w' .+-]{2,60})", re.I)
# While camera mode is on, whether or not it has asked: "look up X", "show me videos of X", "it's my X".
_LOOKUP = re.compile(r"(?:look\s+up|search\s+for|tell\s+me\s+(?:more\s+)?about|show\s+me\s+(?:videos?\s+(?:of|about)|"
                     r"more\s+about))\s+(?:the\s+|this\s+|that\s+|my\s+|our\s+|a\s+|an\s+)?"
                     r"(?P<thing>(?!(?:it|that|this|them|those)$)[\w' .+-]{2,60})", re.I)
# While camera mode is on: "highlight it", "highlight the keyboard", "point out the mug", "circle that".
_HIGHLIGHT = re.compile(r"(?:can\s+you\s+|could\s+you\s+|please\s+)?(?:highlight|outline|circle|mark|point\s+(?:at|to|out))"
                        r"\s+(?P<thing>[\w' .+-]{1,60}?)(?:\s+(?:for\s+me|please|on\s+the\s+(?:screen|feed|camera)))?",
                        re.I)
_MINE = re.compile(r"(?:it'?s|it\s+is|that'?s|that\s+is|this\s+is)\s+(?:my|our)\s+(?P<thing>[\w' .+-]{2,60})", re.I)


def camera_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Plainly worded camera commands. While camera mode has just asked about something,
    "it's my Keychron K2" and "look it up" go to learning more about it."""
    from ...services import camera_mode

    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    if _STOP.fullmatch(said):
        return "camera_mode", {"on": False}
    if _START.fullmatch(said):
        return "camera_mode", {"on": True}
    camera = None if camera_mode.ASIDE.get() else camera_mode.CURRENT
    if camera is not None and camera.on:
        found = _HIGHLIGHT.fullmatch(said)
        if found:
            return "camera_highlight", {"thing": found.group("thing").strip()}
    pending = camera.pending if camera is not None and camera.on else None
    if pending and time.time() - pending.get("at", 0) < 300:
        if _MORE.fullmatch(said) or (pending.get("product") and said.lower() in ("yes", "yeah", "yep", "sure",
                                                                                 "yes please", "go on")):
            return "camera_learn_more", {"thing": pending["name"]}
        found = _IT_IS.fullmatch(said)
        if found:
            return "camera_learn_more", {"thing": found.group("thing").strip()}
    if camera is not None and camera.on:
        found = _LOOKUP.fullmatch(said) or _MINE.fullmatch(said)
        if found:
            return "camera_learn_more", {"thing": found.group("thing").strip()}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "camera_mode",
        "Turn camera mode on or off. On: the live camera feed fills the screen, JARVIS looks every few seconds "
        "and asks about things it's curious about. Use for 'activate camera mode', 'stop camera mode'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        permission="camera.view",
        category="camera",
    )
    async def camera_mode_tool(ctx, on: bool = True):
        camera = ctx.get("camera")
        if camera is None:
            return fail("Camera mode isn't available in this copy.")
        if on:
            from .ui_tools import _screens

            hub = ctx.get("hub")
            if hub is not None and _screens(hub) == 0:
                return fail("Camera mode needs a JARVIS screen open -- the camera is the screen's.")
            result = await camera.start(conversation_id=ctx.get("conversation_id"))
        else:
            result = await camera.stop()
        return ok({"on": result.get("on")}, result["message"]) if result.get("ok") else fail(result["message"])

    @registry.add(
        "camera_learn_more",
        "In camera mode: look up the thing in front of the camera (what it is, live info and videos), shown beside "
        "the feed. Use when the owner says what something is ('it's my Keychron K2') or asks to look it up.",
        {"type": "object", "properties": {"thing": {"type": "string", "description": "What it is"}},
         "required": ["thing"]},
        permission="web.search",
        category="camera",
        timeout=60.0,
    )
    async def camera_learn_more(ctx, thing: str = ""):
        camera = ctx.get("camera")
        if camera is None:
            return fail("Camera mode isn't available in this copy.")
        result = await camera.learn_more(thing)
        if not result.get("ok"):
            return fail(result["message"])
        data = {k: result[k] for k in ("thing", "pages", "videos")}
        return ok(data, result["message"])

    @registry.add(
        "camera_highlight",
        "In camera mode: outline something on the live feed. Use for 'highlight the keyboard', 'highlight it', "
        "'point out the mug'. thing is what to outline; leave it empty for what was just talked about.",
        {"type": "object", "properties": {"thing": {"type": "string", "description": "What to outline, or empty"}}},
        permission="camera.view",
        category="camera",
    )
    async def camera_highlight(ctx, thing: str = ""):
        camera = ctx.get("camera")
        if camera is None:
            return fail("Camera mode isn't available in this copy.")
        result = await camera.highlight(thing)
        return ok({"items": result.get("items", [])}, result["message"]) if result.get("ok") else fail(result["message"])
