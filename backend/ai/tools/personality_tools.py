"""Personality styles by voice (3.0): "be my coach", "be more playful", "talk less", "what personality styles do
you have?" -- done straight away, without the model (services/personality.py has the styles)."""
from __future__ import annotations

import re
from typing import Optional, Tuple

from ...services import personality as styles
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:orion,?\s+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?(?:from\s+now\s+on,?\s+)?"
                   r"(?:i\s+want\s+you\s+to\s+)?")
_TAIL = re.compile(r",?\s+(?:please|from\s+now\s+on|for\s+me|orion|again|for\s+a\s+while)$")

_STYLES_ASK = re.compile(
    r"^(?:what|which)\s+(?:personality\s+styles|personalities|styles|personality\s+options)\s+"
    r"(?:do\s+you\s+have|can\s+you\s+(?:do|be|talk\s+in|use)|are\s+there)"
    r"|^(?:list|show\s+me)\s+(?:your\s+)?(?:personality\s+styles|personalities)$"
    r"|^what\s+are\s+your\s+(?:personality\s+styles|personalities|styles)$")

_STYLE_SAID = (
    re.compile(r"^(?:be|act\s+(?:as|like)|talk\s+like|sound\s+like|speak\s+like)\s+(?:my|a)\s+(.+)$"),
    re.compile(r"^(?:use|switch\s+to|change\s+to|go\s+to|try|pick)\s+(?:the\s+|your\s+)?(.+?)\s+(?:style|personality)$"),
    re.compile(r"^(?:switch|change|set)\s+(?:your\s+)?(?:personality|style)\s+to\s+(.+)$"),
    re.compile(r"^(?:be|get)\s+(.+)$"),                    # "be straight to the point", "be direct"
)
_USUAL_SAID = re.compile(
    r"^(?:be\s+(?:yourself|your\s+usual\s+self|normal|orion\s+again)|go\s+back\s+to\s+(?:being\s+yourself|your\s+usual"
    r"(?:\s+(?:personality|style|self))?|(?:your\s+)?normal\s+(?:personality|style))"
    # "back to normal" after "be my coach" (the tester); Ultron mode used to answer it, and it's gone (3.0).
    r"|(?:go\s+)?back\s+to\s+(?:normal|orion|your\s+usual\s+self)(?:\s+mode)?|normal\s+mode)$")

# "be ___": the step it means.
_NUDGE_AFTER_BE = (
    (re.compile(r"^(?:a\s+(?:bit|little|lot)\s+)?(?:more\s+(?:playful|fun|funny|jokey|light[- ]?hearted)|funnier"
                r"|sillier|less\s+serious)$"), ("humour", "more")),
    (re.compile(r"^(?:a\s+(?:bit|little|lot)\s+)?(?:more\s+serious|less\s+(?:playful|funny|jokey|silly)|serious)$"),
     ("humour", "less")),
    (re.compile(r"^(?:a\s+(?:bit|little|lot)\s+)?(?:more\s+formal|less\s+casual|formal|more\s+polite)$"),
     ("formality", "more")),
    (re.compile(r"^(?:a\s+(?:bit|little|lot)\s+)?(?:more\s+(?:casual|relaxed|laid[- ]back)|less\s+(?:formal|stiff)"
                r"|casual)$"), ("formality", "less")),
    (re.compile(r"^(?:a\s+(?:bit|little|lot)\s+)?(?:more\s+(?:brief|concise)|briefer|less\s+(?:wordy|chatty))$"),
     ("length", "less")),
    (re.compile(r"^(?:a\s+(?:bit|little|lot)\s+)?(?:more\s+(?:detailed|chatty|thorough)|chattier)$"),
     ("length", "more")),
)
# Whole sentences.
_NUDGE_SAID = (
    (re.compile(r"^(?:tell\s+)?more\s+jokes|^joke\s+(?:around\s+)?more$|^more\s+humou?r$|^lighten\s+up$"),
     ("humour", "more")),
    (re.compile(r"^(?:tell\s+)?(?:fewer|less)\s+jokes$|^joke\s+less$|^less\s+humou?r$|^stop\s+joking(?:\s+around)?$"
                r"|^no\s+more\s+jokes$"), ("humour", "less")),
    (re.compile(r"^talk\s+(?:more\s+)?formally$"), ("formality", "more")),
    (re.compile(r"^talk\s+(?:more\s+)?casually$"), ("formality", "less")),
    (re.compile(r"^(?:talk|say)\s+less$|^less\s+talking$|^keep\s+it\s+short(?:er)?$"), ("length", "less")),
    (re.compile(r"^talk\s+more$"), ("length", "more")),
)


def _plain(message: str) -> str:
    said = " ".join((message or "").lower().replace("’", "'").split()).strip(" .!?")
    said = _LEAD.sub("", said)
    for _ in range(2):
        said = _TAIL.sub("", said)
    return said.strip(" ,")


def nudge_named(words: str) -> Optional[Tuple[str, str]]:
    """("humour"|"formality"|"length", "more"|"less") for words like "more playful" or "talk less"."""
    said = _plain(words)
    for pattern, step in _NUDGE_SAID:
        if pattern.search(said):
            return step
    bare = re.sub(r"^be\s+", "", said)
    for pattern, step in _NUDGE_AFTER_BE:
        if pattern.match(bare):
            return step
    return None


def style_said(message: str) -> Optional[Tuple[str, str]]:
    """("styles", "") / ("style", key) / ("adjust", "knob:direction") for plainly said personality words."""
    said = _plain(message)
    if not said:
        return None
    if _STYLES_ASK.search(said):
        return "styles", ""
    if _USUAL_SAID.match(said):
        return "style", "usual"
    for pattern in _STYLE_SAID:
        m = pattern.match(said)
        if m:
            key = styles.style_named(m.group(1))
            if key:
                return "style", key
    if said.startswith(("be ", "talk ", "say ", "tell ", "joke ", "more ", "less ", "fewer ", "stop ", "no ",
                        "keep ", "lighten ")):
        step = nudge_named(said)
        if step and (said.startswith("be ") or any(p.search(said) for p, _s in _NUDGE_SAID)):
            return "adjust", f"{step[0]}:{step[1]}"
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "personality_style",
        "Talk in one of ORION's personality styles from now on: usual (composed, polite), friend (warm, casual), "
        "coach (upbeat, encouraging) or straight (straight to the point). For 'be my coach', 'talk like a friend', "
        "'use the straight to the point style', 'be yourself again'. It changes how ORION talks, never what it may do.",
        {"type": "object", "properties": {
            "style": {"type": "string", "description": "usual, friend, coach or straight"},
        }, "required": ["style"]},
        category="setting personality style manner tone talk sound coach friend usual straight",
    )
    async def personality_style(ctx, style: str = ""):
        store = ctx.get("settings_store")
        if store is None:
            return fail("Settings are not available.")
        done, said = await styles.apply_style(store, style)
        return ok({"style": styles.style_of((await store.get("personality", {})) or {})}, said) if done else fail(said)

    @registry.add(
        "personality_adjust",
        "Move one part of how ORION talks a step: knob humour (more = more jokes), formality (more = more formal, "
        "less = more casual) or length (more = longer answers, less = talk less). For 'be more playful', 'fewer "
        "jokes', 'be more casual', 'talk less'.",
        {"type": "object", "properties": {
            "knob": {"type": "string", "enum": ["humour", "formality", "length"]},
            "direction": {"type": "string", "enum": ["more", "less"]},
        }, "required": ["knob", "direction"]},
        category="setting personality humour jokes playful serious formal casual talk less more length",
    )
    async def personality_adjust(ctx, knob: str = "", direction: str = "more"):
        store = ctx.get("settings_store")
        if store is None:
            return fail("Settings are not available.")
        done, said = await styles.adjust(store, knob, direction)
        return ok({"knob": knob, "direction": direction}, said) if done else fail(said)

    @registry.add(
        "personality_styles",
        "List ORION's personality styles and say which one it's in: 'what personality styles do you have?'.",
        {"type": "object", "properties": {}},
        category="personality styles list which what",
    )
    async def personality_styles(ctx):
        store = ctx.get("settings_store")
        current = ((await store.get("personality", {})) or {}) if store is not None else {}
        now = styles.style_of(current)
        said = "My personality styles: " + " ".join(f"{s['label']}: {s['blurb']}" for s in styles.STYLES.values())
        said += (f" Right now: {styles.STYLES[now]['label']}." if now else f" Right now: {styles.summary(current)}")
        said += " Say “be my coach”, or “be more playful”, “talk less”, “be more casual”."
        return ok({"styles": [k for k in styles.STYLES], "current": now}, said)


__all__ = ["style_said", "nudge_named", "register"]
