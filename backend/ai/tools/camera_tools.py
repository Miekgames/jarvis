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
# "deactivate" too, and "delete camera mode" (how the wake word heard "deactivate camera mode", 2026-12-23).
_STOP = re.compile(r"(?:(?:please\s+)?(?:stop|end|exit|leave|close|quit|turn\s+off|switch\s+off|shut\s+off|disable|"
                   r"cancel|deactivate|de-activate|delete|kill)\s+(?:the\s+)?camera(?:\s+mode)?(?:\s+please)?|"
                   r"(?:turn|switch|shut)\s+(?:the\s+)?camera(?:\s+mode)?\s+off|camera\s+mode\s+off|camera\s+off)", re.I)
_MORE = re.compile(r"(?:look\s+it\s+up|tell\s+me\s+(?:more\s+)?about\s+(?:it|that)|what\s+is\s+(?:it|that)\s+exactly|"
                   r"find\s+out\s+more|look\s+that\s+up)", re.I)
_IT_IS = re.compile(r"(?:it'?s|it\s+is|that'?s|that\s+is|this\s+is|those\s+are|they'?re)\s+"
                    r"(?:just\s+)?(?:a|an|my|the|our|some)\s+(?P<thing>[\w' .+-]{2,60})", re.I)
# While camera mode is on: "look up X", "show me videos of X", "it's my X".
_LOOKUP = re.compile(r"(?:look\s+up|search\s+for|tell\s+me\s+(?:more\s+)?about|show\s+me\s+(?:videos?\s+(?:of|about)|"
                     r"more\s+about))\s+(?:the\s+|this\s+|that\s+|my\s+|our\s+|a\s+|an\s+)?"
                     r"(?P<thing>(?!(?:it|that|this|them|those)$)[\w' .+-]{2,60})", re.I)
# While camera mode is on: "highlight it", "highlight the keyboard", "point out the mug", "circle that".
_HIGHLIGHT = re.compile(r"(?:can\s+you\s+|could\s+you\s+|please\s+)?(?:highlight|outline|circle|mark|point\s+(?:at|to|out))"
                        r"\s+(?P<thing>[\w' .+-]{1,60}?)(?:\s+(?:for\s+me|please|on\s+the\s+(?:screen|feed|camera)))?",
                        re.I)
_POINTED = re.compile(r"look\s+up\s+what\s+(?:i'?m|i\s+am|i\s+was)\s+pointing\s+at|"
                      r"look\s+up\s+what\s+i\s+(?:pointed\s+at|tapped)", re.I)
_MINE = re.compile(r"(?:it'?s|it\s+is|that'?s|that\s+is|this\s+is)\s+(?:my|our)\s+(?P<thing>[\w' .+-]{2,60})", re.I)
# 3.0, while camera mode is on: a question about what's in front of it, answered from the newest still by the vision
# model ("what kind of laptop am I holding up?", "what am I pointing at?" -- both went to the chat model, 2026-12-23).
_ASK = re.compile(r"(?:(?:can|could)\s+you\s+tell\s+me\s+|do\s+you\s+know\s+|tell\s+me\s+)?(?:"
                  r"what\s+(?:(?:do|can)\s+)?you\s+(?:can\s+)?see(?:\s+(?:now|right\s+now|in\s+front\s+of\s+(?:you|me|the\s+camera)))?|"
                  r"what(?:'s|\s+is)?(?:\s+[\w'-]+){0,4}\s+(?:am\s+i|i'?m|i\s+am)\s+(?:holding(?:\s+up)?|pointing\s+(?:at|to)|"
                  r"showing\s+you|wearing|sitting\s+on)(?:\s+(?:right\s+)?now)?|"
                  r"what(?:'s|\s+is)\s+in\s+my\s+hands?|"
                  r"how\s+many\s+fingers\s+(?:am\s+i|i'?m)\s+holding\s+up|"
                  r"can\s+you\s+see\s+(?:me|this|that|my\s+[\w' -]{2,40}|the\s+[\w' -]{2,40})|"
                  r"what\s+colou?r\s+(?:is|are)\s+(?:this|that|these|those|my\s+[\w' -]{2,40})|"
                  r"what\s+does\s+(?:this|that|it)\s+say|"
                  # 3.0: "what card is this?", "what kind of card am I holding?", "which card is that?"
                  r"(?:what|which)(?:\s+(?:kind|type|sort)\s+of)?(?:\s+[\w'-]+){1,3}\s+is\s+(?:this|that)(?:\s+one)?)",
                  re.I)
# 3.0: anything plainly about what's in view goes to the camera, never to a guess. "What is the card in view, the
# playing card?" and "identify the card on my table" went to the chat model, which made a card up -- twice.
_ABOUT_VIEW = re.compile(r"(?:.*\b(?:in\s+view|on\s+(?:the\s+)?camera|in\s+front\s+of\s+(?:you|me|the\s+camera)|"
                         r"(?:can|do)\s+you\s+see|you\s+seeing|i'?m\s+holding|i\s+am\s+holding|in\s+my\s+hands?|"
                         r"on\s+(?:my|the)\s+(?:table|desk))\b.*|"
                         r"(?:please\s+)?(?:identify|recogni[sz]e|read|describe)\s+(?:the|this|that|my|what)\b.*|"
                         r"(?:what|which)\s+(?:card|playing\s+card|number|suit)\b.*)", re.I)
# 3.0: "tell me when the fidget spinner stops" -- only movement here (it can't be anything else in camera mode);
# other "tell me when ..." go to the model, which has camera_watch for them too.
_WATCH = re.compile(r"(?:(?:can|could)\s+you\s+|please\s+)?(?:tell|let)\s+me\s+(?:know\s+)?(?:when|once|as\s+soon\s+as)\s+"
                    r"(?P<thing>[\w' -]{1,50}?)\s+(?P<until>(?:stops?|finishes|is\s+done|comes\s+to\s+(?:a\s+)?(?:stop|rest)|"
                    r"starts?\s+(?:to\s+)?(?:moving|move|spinning|spin|turning|turn|rolling|roll)|moves)(?:\s+[\w' ]{0,30})?)",
                    re.I)
_UNWATCH = re.compile(r"(?:you\s+can\s+)?stop\s+watching(?:\s+(?:it|that|the\s+[\w' -]{2,40}))?(?:\s+now)?|"
                      r"never\s*mind\s+watching(?:\s+it)?", re.I)


# 3.0: the answer to "Is that a mug in the middle? If so, I can look it up."
_YES_WORD = (r"(?:yes|yeah|yep|yup|ya|it\s+is|sure|correct|right|exactly|that'?s\s+(?:right|it|correct|the\s+one)|"
             r"uh[\s-]?huh|please(?:\s+do)?|go\s+ahead|do\s+it|look\s+it\s+up|look\s+that\s+up|ok(?:ay)?)")
_YES = re.compile(_YES_WORD + r"(?:[\s,.!]+(?:" + _YES_WORD + r"|orion))*", re.I)
_NO = re.compile(r"(?:no|nope|nah|not\s+quite|wrong|no\s+it'?s\s+not|no\s+it\s+isn'?t|it'?s\s+not|it\s+isn'?t|"
                 r"no\s+that'?s\s+not\s+it)(?:[\s,.!]+orion)?", re.I)
_NO_THANKS = re.compile(r"(?:(?:no|nope|nah)[\s,.!]+)?(?:thanks|thank\s+you|no\s+thanks|no\s+need|don'?t(?:\s+(?:look\s+it\s+up|bother))?|"
                        r"that'?s\s+(?:ok|okay|fine|all)|never\s*mind|leave\s+it|not\s+now)", re.I)
_CORRECTED = re.compile(r"(?:no|nope|nah|not\s+quite|actually)[\s,.!]+(?:(?:it'?s|it\s+is|that'?s|that\s+is|this\s+is|those\s+are)\s+)?"
                        r"(?:just\s+)?(?:(?:a|an|my|the|our|some)\s+)?(?P<thing>[\w' .+-]{2,60})", re.I)
_JUST_THING = re.compile(r"(?:(?:it'?s|it\s+is|that'?s|that\s+is|this\s+is|those\s+are)\s+)?(?:just\s+)?"
                         r"(?:(?:a|an|my|the|our|some)\s+)?(?P<thing>[\w' .+-]{2,60})", re.I)


def camera_answer(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """3.0: right after camera mode asked about something the owner pointed at -- "Is that a mug in the middle? If so,
    I can look it up." -- "yes" looks it up, "no, it's a stapler" looks that up, "no" asks what it is (and the next
    few words are taken as the answer), "no thanks" closes it. ("camera_answer", {"say": ..., "then": ...}) is a
    reply with no command."""
    from ...services import camera_mode

    camera = None if camera_mode.ASIDE.get() else camera_mode.CURRENT
    if camera is None or not callable(getattr(camera, "question_waiting", None)) or not camera.question_waiting():
        return None
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?orion[,:]?\s+", "", said, flags=re.I)
    pending = camera.pending or {}
    if pending.get("what_at"):                          # "No." -- "What is it?" -- "A stapler."
        if _NO_THANKS.fullmatch(said):
            return "camera_answer", {"say": "Okay.", "then": "close"}
        if camera_said(message) is not None or len(said.split()) > 6:
            return None
        found = _JUST_THING.fullmatch(said)
        return ("camera_learn_more", {"thing": found.group("thing").strip()}) if found else None
    if _YES.fullmatch(said):
        return "camera_learn_more", {"thing": pending.get("name", "")}
    if _NO_THANKS.fullmatch(said):
        return "camera_answer", {"say": "Okay.", "then": "close"}
    if _NO.fullmatch(said):
        return "camera_answer", {"say": "Okay. What is it?", "then": "what"}
    found = _CORRECTED.fullmatch(said)
    if found:
        return "camera_learn_more", {"thing": found.group("thing").strip()}
    return None


def camera_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Plainly worded camera commands. While something was just tapped or pointed out, "it's a Keychron K2" and
    "look it up" go to learning more about it."""
    from ...services import camera_mode

    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?orion[,:]?\s+", "", said, flags=re.I)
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
        if _MORE.fullmatch(said):
            return "camera_learn_more", {"thing": pending["name"]}
        found = _IT_IS.fullmatch(said)
        if found:
            return "camera_learn_more", {"thing": found.group("thing").strip()}
    if camera is not None and camera.on:
        if _MORE.fullmatch(said) and getattr(camera, "talked_about", ""):      # "highlight the mug", then "look it up"
            return "camera_learn_more", {"thing": camera.talked_about}
        if _POINTED.fullmatch(said):       # a thumbs up (3.0): what was last pointed at, else ORION says how
            fresh = pending and time.time() - pending.get("at", 0) < 300
            return "camera_learn_more", {"thing": pending["name"] if fresh else getattr(camera, "talked_about", "")}
        found = _LOOKUP.fullmatch(said) or _MINE.fullmatch(said)
        if found:
            return "camera_learn_more", {"thing": found.group("thing").strip()}
        if _UNWATCH.fullmatch(said):
            return "camera_watch", {"stop": True}
        found = _WATCH.fullmatch(said)
        if found:
            thing = re.sub(r"^(?:the|my|this|that)\s+", "", found.group("thing").strip(), flags=re.I)
            return "camera_watch", {"thing": thing, "until": found.group("until").strip()}
        if _ASK.fullmatch(said) or _ABOUT_VIEW.fullmatch(said):
            return "camera_ask", {"question": said}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "camera_mode",
        "Turn camera mode on or off. On: the live camera feed fills the screen and ORION looks every few seconds, "
        "so it can say what something is when asked. Use for 'activate camera mode', 'stop camera mode'.",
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
                return fail("Camera mode needs an ORION screen open -- the camera is the screen's.")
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

    @registry.add(
        "camera_watch",
        "In camera mode: watch something and say out loud when it happens -- 'tell me when the fidget spinner "
        "stops', 'let me know when it starts moving', 'tell me when I'm holding up three fingers'. thing: what to "
        "watch; until: what to wait for, in the owner's words ('stops spinning'). stop: true to stop watching. Only "
        "when they ask.",
        {"type": "object", "properties": {
            "thing": {"type": "string", "description": "What to watch, like 'fidget spinner' (empty for what was just talked about)"},
            "until": {"type": "string", "description": "What to wait for, in their words, like 'stops spinning'"},
            "stop": {"type": "boolean", "description": "Stop watching"}}},
        permission="camera.view",
        category="camera",
    )
    async def camera_watch(ctx, thing: str = "", until: str = "", stop: bool = False):
        camera = ctx.get("camera")
        if camera is None:
            return fail("Camera mode isn't available in this copy.")
        result = await (camera.unwatch() if stop else camera.watch(thing, until))
        return ok({"kind": result.get("kind", "")}, result["message"]) if result.get("ok") else fail(result["message"])

    @registry.add(
        "camera_ask",
        "In camera mode: answer the owner's question about what's in front of the camera right now, from the newest "
        "picture. Use for 'what am I holding?', 'what kind of laptop am I holding up?', 'what am I pointing at?', "
        "'what do you see?', 'how many fingers am I holding up?'. Only when they ask; never to remark on what's there.",
        {"type": "object", "properties": {"question": {"type": "string", "description": "Their question, as asked"}},
         "required": ["question"]},
        permission="camera.view",
        category="camera",
    )
    async def camera_ask(ctx, question: str = ""):
        camera = ctx.get("camera")
        if camera is None:
            return fail("Camera mode isn't available in this copy.")
        result = await camera.ask(question)
        return ok({}, result["message"]) if result.get("ok") else fail(result["message"])
