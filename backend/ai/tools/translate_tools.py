"""Live translation (3.0, the owner's list 25), by saying it: "translate for me into Spanish", "be my French
interpreter", "stop translating", "how do you say 'where's the station' in Japanese?".
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_START = re.compile(r"(?:(?:start\s+)?(?:live\s+)?translat(?:e|ing|ion)\s+(?:for\s+(?:me|us)\s+)?(?:in)?to|"
                    r"be\s+(?:my|our)\s+(?P<lang1>\w+)\s+(?:interpreter|translator)|"
                    r"(?:live\s+translate|interpret)\s+(?:for\s+(?:me|us)\s+)?(?:in|into|to)?)\s*(?P<lang2>\w+)?"
                    r"(?:\s+(?:for\s+me|for\s+us|please|now))?", re.I)
_STOP = re.compile(r"(?:stop|end|turn\s+off|close)\s+(?:the\s+)?(?:live\s+)?(?:translat(?:ing|ion|or)|interpret(?:ing|er))",
                   re.I)


def translate_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    from ...services.translate import language

    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    if _STOP.fullmatch(said):
        return "live_translate", {"on": False}
    m = _START.fullmatch(said)
    if m:
        named = language(said)
        if named and named != "English":
            return "live_translate", {"language": named, "on": True}
    return None


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus
    from ...services.translate import LANGUAGES, said_translation

    def _translator(ctx):
        return ctx.get("translator")

    @registry.add(
        "live_translate",
        "Open (or close) the two-way translator on the screen: the owner speaks or types English, the other "
        "person sees and hears it in their language, and their answers come back in English. Use for "
        "'translate for me into Spanish', 'be my French interpreter', 'help me talk to this person in Polish', "
        "'stop translating'. The words are written down and translated on the PC.",
        {"type": "object", "properties": {
            "language": {"type": "string", "description": "The other person's language, e.g. Spanish"},
            "on": {"type": "boolean", "description": "false closes the translator"},
        }},
        category="translate translation interpreter language speak foreign",
    )
    async def live_translate(ctx, language: str = "", on: bool = True):
        if not on:
            bus.publish("translate.open", {"open": False}, source="translate")
            return ok({"on": False}, "Translator closed.")
        from ...services.translate import language as named_in

        name = named_in(language) or (language.strip().title() if language.strip().title() in LANGUAGES else "")
        if not name or name == "English":
            return fail("Which language does the other person speak?")
        bus.publish("translate.open", {"open": True, "language": name}, source="translate")
        translator = _translator(ctx)
        hearing = translator.status()["hearing"] if translator is not None else {"cached": False}
        extra = ("" if hearing.get("cached") else f" Typing works now; to hear {name} spoken, press “Get it” on the "
                 "card once (a 145 MB speech model).")
        return ok({"on": True, "language": name},
                  f"Translator open: English ⇄ {name}. Press **Me** and talk, or **Them** for their answer — "
                  f"or type.{extra}")

    @registry.add(
        "translate_text",
        "Translate a word, phrase or message into another language (or into English): 'how do you say where's "
        "the station in Spanish', 'translate thank you very much into Japanese', 'what does merci beaucoup "
        "mean'. Done by the local AI.",
        {"type": "object", "properties": {
            "text": {"type": "string", "description": "What to translate, exactly as given"},
            "to": {"type": "string", "description": "The language to translate into (English if they ask "
                                                    "what something means)"},
        }, "required": ["text"]},
        category="translate translation language say mean",
    )
    async def translate_text(ctx, text: str, to: str = "English"):
        translator = _translator(ctx)
        if translator is None:
            return fail("Translation isn't running.")
        from ...services.translate import language as named_in

        target = named_in(to) or "English"
        try:
            result = await translator.translate(text, target)
        except ValueError as exc:
            return fail(str(exc))
        bus.publish("translate.line", {"who": "me", "text": text, "translated": result["translated"],
                                       "to": target}, source="translate")
        return ok(result, said_translation(result))
