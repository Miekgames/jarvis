"""3.0 (85, the owner's list): "read it to me" -- a page or article read out loud.

The page is the tab the owner has open in Chrome or Edge (through the JARVIS extension), a web address they
give, or what's open in JARVIS's own browser. Menus, buttons and footers are dropped (short lines that aren't
sentences), and what's left is read out in parts on the screen that asked, so it starts at once; "stop" stops it.
Nothing is saved.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .registry import ToolRegistry, fail, ok

MAX_CHARS = 20_000                       # about 20 minutes out loud
PART_CHARS = 700
WORDS_A_MINUTE = 160

_THIS = r"(?:it|this|that|the\s+(?:page|article|story|post|tab)|this\s+(?:page|article|story|post|tab)|that\s+(?:page|article|story|post))"
_SAID = re.compile(rf"read\s+(?:me\s+)?{_THIS}(?:\s+(?:to\s+me|for\s+me|out\s+loud|aloud))+"
                   rf"|read\s+{_THIS}\s+to\s+me|read\s+(?:me\s+)?{_THIS}\s+(?:out\s+loud|aloud)"
                   rf"|read\s+(?:me\s+)?(?:the\s+|this\s+)?(?:article|story|post|page)\s+(?:i'?m\s+on|i\s+have\s+open)"
                   rf"(?:\s+(?:to\s+me|out\s+loud|aloud))?"
                   rf"|read\s+(?:me\s+)?(?P<url>(?:https?://)?[\w-]+(?:\.[\w-]+)+\S*)(?:\s+(?:to\s+me|out\s+loud|aloud))?", re.I)


def read_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you|would\s+you)\s+)?",
                  "", said, flags=re.I)
    said = re.sub(r"\s+(?:please|jarvis)$", "", said, flags=re.I)
    found = _SAID.fullmatch(said)
    if found is None:
        return None
    return "read_aloud", ({"address": found.group("url")} if found.group("url") else {})


def readable(text: str) -> str:
    """The article: lines that are sentences or long enough to be prose; the menus and buttons left out."""
    keep: List[str] = []
    seen = set()
    for line in (text or "").replace("\r", "").split("\n"):
        line = " ".join(line.split())
        if not line or line in seen:
            continue
        words = len(line.split())
        if words >= 12 or (words >= 4 and re.search(r"[.!?:;\"”)]$", line)):
            keep.append(line)
            seen.add(line)
    return "\n".join(keep)


def parts_of(text: str, size: int = PART_CHARS) -> List[str]:
    parts: List[str] = []
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        if current and len(current) + 1 + len(sentence) > size:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus

    @registry.add(
        "read_aloud",
        "Read a page or article OUT LOUD: the tab the owner has open in Chrome/Edge ('read it to me', 'read this "
        "article out loud'), or a web address they give. Not a summary: use chrome_current_tab for 'what's this "
        "page about'.",
        {"type": "object", "properties": {"address": {"type": "string", "description": "A web address, if they "
                                                                                       "gave one"}}},
        permission="browser.extension",
        category="read aloud out loud article page tab story listen to it",
        timeout=60.0,
    )
    async def read_aloud(ctx, address: str = ""):
        from ...services.web_safety import blocked_url
        from .browser_tools import address_of
        from .globe_tools import _screen

        title, url, text = "", "", ""
        if address:
            url = address_of(address) or ""
            if not url:
                return fail(f"“{address}” isn't a web address.")
            if blocked_url(url):
                return fail("That site is blocked by JARVIS's content filter.")
            web = ctx.get("web")
            if web is None:
                return fail("I can't fetch pages here.")
            got = await web.fetch(url, max_chars=MAX_CHARS * 2)
            if not got.get("ok", True) and not got.get("text"):
                return fail(got.get("error") or got.get("message") or f"I couldn't open {url}.")
            title, text = str(got.get("title") or ""), str(got.get("text") or got.get("content") or "")
        else:
            extension = ctx.get("browser_extension")
            tab = None
            if extension is not None:
                try:
                    tab = await extension.ask("page_text")
                except (ConnectionError, RuntimeError):
                    tab = None
            own = ctx.get("own_browser")
            if tab is None and own is not None and getattr(own, "is_open", False):
                try:
                    tab = await own.read()
                except Exception:
                    tab = None
            if tab is None:
                return fail("I can't see your browser's tab: the JARVIS extension isn't connected. Give me the "
                            "page's address (“read example.com/story to me”), or connect the extension in "
                            "Settings → Browser.")
            title, url, text = str(tab.get("title") or ""), str(tab.get("url") or ""), str(tab.get("text") or "")
        article = readable(text)[:MAX_CHARS]
        if len(article.split()) < 25:
            return fail(f"There isn't an article to read on {title or url or 'that page'}: not enough text.")
        parts = parts_of(article)
        minutes = max(1, round(len(article.split()) / WORDS_A_MINUTE))
        bus.publish("read.aloud", {"parts": parts, "title": title[:200], **_screen(ctx)}, source="read_aloud")
        cut = " (the first 20 minutes of it)" if len(readable(text)) > MAX_CHARS else ""
        return ok({"title": title, "url": url, "parts": len(parts), "minutes": minutes},
                  f"📖 Reading “{title or url}” out loud{cut}: about {minutes} minute{'s' * (minutes != 1)}. "
                  "To stop, press stop (or Esc) or say “Jarvis”.")


__all__ = ["read_said", "readable", "parts_of", "register"]
