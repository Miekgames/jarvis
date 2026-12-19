"""The diagram of how JARVIS works, asked for (2.5): services/how_it_works.py has the words.

  "show me how you work", "how does JARVIS work?", "show my friends a diagram of how you work"
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from .registry import ToolRegistry, ok

_YOU = r"(?:you|jarvis|yourself)"
_WHO = (r"(?:me|us|them|him|her|everyone|everybody|people|(?:regular|normal|other|these|new)\s+people|"
        r"(?:my|our|the)\s+[\w'-]+(?:\s+(?:and|&)\s+(?:my\s+)?[\w'-]+)?)")
_PICTURE = r"(?:(?:simple|little|quick)\s+)?(?:diagram|picture|drawing|chart|flow\s*chart|map|explanation)"
_SAID = re.compile(
    # "how do you work", "how does JARVIS work", "how do you actually work inside"
    rf"(?:and\s+|so\s+)?how\s+(?:do|does|did)\s+{_YOU}\s+(?:even\s+|actually\s+|really\s+)?work(?:\s+(?:inside|exactly|behind\s+the\s+scenes))?"
    # "show me how you work", "explain to my mum how JARVIS works"
    rf"|(?:show|tell|explain|teach)(?:\s+to)?(?:\s+{_WHO})?\s+how\s+{_YOU}\s+(?:actually\s+|really\s+)?works?"
    # "show me the diagram of how you work", "draw a picture of how JARVIS works"
    rf"|(?:show|give|draw|make|open|bring\s+up|pull\s+up)(?:\s+{_WHO})?\s+(?:a\s+|an\s+|the\s+|your\s+)?{_PICTURE}\s+(?:of|about|showing|for)\s+how\s+{_YOU}\s+works?"
    rf"|(?:show|open)(?:\s+{_WHO})?\s+the\s+how\s+(?:it|you|jarvis)\s+works?\s+(?:diagram|picture|screen|page)"
    rf"|(?:a\s+|the\s+)?{_PICTURE}\s+of\s+how\s+{_YOU}\s+works?"
    rf"|explain\s+yourself(?:\s+to\s+{_WHO})?"
    # "open how JARVIS works", as it's called in the menu
    rf"|(?:open|go\s+to|bring\s+up|pull\s+up)\s+(?:the\s+)?how\s+(?:it|{_YOU})\s+works?"
    # "what happens when I ask you something"
    r"|what\s+(?:really\s+|actually\s+)?happens\s+when\s+(?:i|we|you're|someone|somebody)\s+(?:ask|asks|asked|talk\s+to|talks\s+to)\s*(?:you|jarvis)?(?:\s+(?:something|a\s+question))?",
    re.I)


def how_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:(?:please|can\s+you|could\s+you|would\s+you|i\s+want\s+(?:you\s+)?to)\s+)+|(?:,?\s+please)$", "", said, flags=re.I)
    return ("show_how_it_works", {}) if _SAID.fullmatch(said) else None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "show_how_it_works",
        "Show a simple diagram of how JARVIS itself works, for people who have never used it: from asking to being "
        "answered, what stays on this PC and what goes over the internet. Use for 'show me how you work', 'how does "
        "JARVIS work', 'show my friends a diagram of how you work'.",
        {"type": "object", "properties": {}},
        category="how jarvis works diagram picture explain show people open",
    )
    async def show_how_it_works(ctx):
        from ...security import context as security_context
        from ...services.how_it_works import in_words, now, spoken
        from .ui_tools import _screens

        shown = await now(_services(ctx))
        hub = ctx.get("hub")
        nowhere = hub is not None and _screens(hub) == 0
        if nowhere or security_context.device_key() == "discord":
            return ok({"on_screen": False}, in_words(shown))
        bus.publish("ui.open_panel", {"panel": "howitworks"}, source="ui")
        return ok({"on_screen": True}, spoken())


def _services(ctx) -> Dict[str, Any]:
    """What the facts are read from."""
    return {name: ctx.get(name) for name in ("orchestrator", "settings_store", "hotword", "voice", "confirmations",
                                             "memory", "registry", "permissions", "email")}
