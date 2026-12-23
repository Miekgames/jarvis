"""Dictate anywhere by voice (3.0, the owner's list 71): "type this: see you at six", "type what I say", "start
dictating" / "stop dictating". The rules are in services/dictation.py."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from ...core.permissions import Risk
from ...services.dictation import owner_speaking
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_NOW = re.compile(r"(?:type|dictate)\s+this(?:\s+(?:in|into)\s+(?:here|there|it))?\s*[:,.;—–-]?\s+(?P<words>\S.*)",
                  re.I | re.S)
_NEXT = re.compile(r"(?:type|dictate)\s+(?:this|what\s+i\s+say(?:\s+next)?|what\s+i'?m\s+(?:about\s+to\s+say|saying)|"
                   r"the\s+next\s+thing\s+i\s+say)(?:\s+(?:in|into)\s+(?:here|there|it))?(?:\s+(?:please|for\s+me))?",
                   re.I)
_ON = re.compile(r"(?:start|begin|turn\s+on)\s+(?:dictating|dictation(?:\s+mode)?|typing\s+what\s+i\s+say)|"
                 r"dictation\s+mode(?:\s+on)?|(?:keep\s+typing|type\s+everything|type\s+all\s+of)\s+what\s+i\s+say|"
                 r"type\s+everything\s+i\s+say", re.I)
_OFF = re.compile(r"(?:stop|end|finish|quit|turn\s+off)\s+(?:dictating|dictation(?:\s+mode)?|typing)|"
                  r"(?:i'?m\s+)?done\s+(?:dictating|typing)|dictation\s+(?:mode\s+)?off|"
                  r"(?:that'?s|that\s+is)\s+(?:all|it|everything)(?:\s+for\s+now)?|stop|never\s*mind|cancel|forget\s+it|"
                  r"don'?t\s+type\s+(?:it|that|anything)", re.I)


def _said(message: str) -> str:
    text = " ".join((message or "").replace("’", "'").split()).strip()
    return _LEAD.sub("", text, count=1).strip()


def dictation_said(message: str, dictation: Any = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _said(message)
    if not said:
        return None
    bare = said.rstrip("?!.").strip(" ,")
    if dictation is not None and dictation.waiting() and owner_speaking():
        if _OFF.fullmatch(bare):
            return "stop_dictating", {}
        return "dictate", {"text": said}          # what was said, as said: it's typed
    if _ON.fullmatch(bare):
        return "dictate", {"mode": "on"}
    found = _NOW.fullmatch(said)
    if found and found.group("words").strip(" .,"):
        return "dictate", {"text": found.group("words").strip()}
    if _NEXT.fullmatch(bare):
        return "dictate", {"mode": "next"}
    return None


def _service(ctx):
    return ctx.get("dictation")


def _publish(dictation) -> None:
    bus.publish("dictation.state", dictation.view(), source="dictation")


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "dictate",
        "Type what the owner says into the app or box open on the PC, where the cursor is: 'type this: see you at "
        "six'. With mode 'next' the next thing said is typed; with mode 'on' everything said is typed until 'stop "
        "dictating'. Never presses Enter, never types passwords.",
        {"type": "object", "properties": {
            "text": {"type": "string", "description": "The words to type"},
            "mode": {"type": "string", "enum": ["", "next", "on"]},
        }},
        permission="apps.control",
        category="type dictate dictation write words into app box field typing voice typing",
    )
    async def dictate(ctx, text: str = "", mode: str = ""):
        from .app_tools import _record, ask_owner

        dictation = _service(ctx)
        if dictation is None:
            return fail("Dictation isn't available here.")
        if not owner_speaking():
            return fail("Only you can dictate into your PC, at it or from a device allowed to control it.")
        if mode in ("next", "on") and not text:
            window, why = await dictation.target()
            if window is None:
                return fail(why)
            dictation.arm(mode)
            dictation.window_title = window.title
            _publish(dictation)
            if mode == "next":
                return ok(dictation.view(), f"Go ahead: I'll type the next thing you say into {window.title}.")
            return ok(dictation.view(), f"Dictating into {window.title}. Everything you say gets typed there; say "
                                        "“stop dictating” when you're done.")
        if not text.strip():
            return fail("What should I type?")
        window, why = await dictation.target()
        if window is None:
            dictation.stop()
            _publish(dictation)
            return fail(why)
        if dictation.is_terminal(window) and dictation.asked_terminal != window.handle:
            if not await ask_owner(ctx, "dictate", f"Type into the terminal {window.title}: “{text[:200]}” "
                                   "(Enter isn't pressed)", risk=Risk.CRITICAL):
                return fail("You didn't approve it, so I didn't type it.")
            dictation.asked_terminal = window.handle
        continuing = dictation.mode == "on"
        try:
            done = await dictation.type(text)
        except (LookupError, PermissionError) as exc:
            dictation.stop()
            _publish(dictation)
            return fail(str(exc))
        await _record(ctx, "app.dictate", window.title, {"app": window.process, "characters": len(text)})
        _publish(dictation)
        if continuing:
            return ok(done, "✓ typed", quiet=True)          # shown, not said: talking over the dictation helps no one
        return ok(done, f"Typed it into {done.get('into') or 'the box'} in {window.title}.")

    @registry.add(
        "stop_dictating",
        "Stop typing what the owner says (dictation).",
        {"type": "object", "properties": {}},
        category="stop dictating dictation typing",
    )
    async def stop_dictating(ctx):
        dictation = _service(ctx)
        if dictation is None or not dictation.waiting():
            return ok({}, "I wasn't typing anything.")
        was = dictation.stop()
        _publish(dictation)
        if was["typed"]:
            return ok(was, f"Stopped. I typed {was['typed']} characters into {was['window']}.")
        return ok(was, "Okay, I won't type anything.")
