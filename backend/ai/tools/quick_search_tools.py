"""3.0 (89, the owner's list): quick search -- "search YouTube for lo-fi beats" opens YouTube's results for it in the
owner's own browser on the PC, at once. No page is read and nothing is typed into a site: it's the address the
site's own search box would go to. "... in your browser" is still JARVIS's own browser (browser_tools.py).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote, quote_plus

from .registry import ToolRegistry, fail, ok

CATEGORY = "quick search open results youtube google amazon ebay wikipedia reddit github maps images site browser"

# name: (shown as, results address with {q} for the words, other names it goes by)
SITES: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query={q}", ("you tube", "yt")),
    "google": ("Google", "https://www.google.com/search?q={q}", ()),    # "search the web for X" is web_search
    "google images": ("Google Images", "https://www.google.com/search?tbm=isch&q={q}", ("images", "pictures",
                                                                                         "photos")),
    "google maps": ("Google Maps", "https://www.google.com/maps/search/{p}", ("maps", "the map")),
    "bing": ("Bing", "https://www.bing.com/search?q={q}", ()),
    "duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/?q={q}", ("duck duck go",)),
    "amazon": ("Amazon", "https://www.amazon.com/s?k={q}", ()),
    "ebay": ("eBay", "https://www.ebay.com/sch/i.html?_nkw={q}", ()),
    "etsy": ("Etsy", "https://www.etsy.com/search?q={q}", ()),
    "walmart": ("Walmart", "https://www.walmart.com/search?q={q}", ()),
    "target": ("Target", "https://www.target.com/s?searchTerm={q}", ()),
    "best buy": ("Best Buy", "https://www.bestbuy.com/site/searchpage.jsp?st={q}", ("bestbuy",)),
    "wikipedia": ("Wikipedia", "https://en.wikipedia.org/w/index.php?search={q}", ("wiki",)),
    "reddit": ("Reddit", "https://www.reddit.com/search/?q={q}", ()),
    "github": ("GitHub", "https://github.com/search?q={q}", ()),
    "stack overflow": ("Stack Overflow", "https://stackoverflow.com/search?q={q}", ("stackoverflow",)),
    "twitch": ("Twitch", "https://www.twitch.tv/search?term={q}", ()),
    "spotify": ("Spotify", "https://open.spotify.com/search/{p}", ()),
    "pinterest": ("Pinterest", "https://www.pinterest.com/search/pins/?q={q}", ()),
    "imdb": ("IMDb", "https://www.imdb.com/find/?q={q}", ()),
    "tiktok": ("TikTok", "https://www.tiktok.com/search?q={q}", ("tik tok",)),
}
_NAMES = {name: key for key, (_, _, also) in SITES.items() for name in (key, *also)}
_SITE = "|".join(sorted((re.escape(n).replace(r"\ ", r"\s+") for n in _NAMES), key=len, reverse=True))
_YOURS = re.compile(r"\b(?:in|on|with)\s+(?:your|jarvis'?s?|the\s+jarvis)\s+(?:own\s+)?browser\b", re.I)

_SAID = [
    re.compile(rf"(?:search|look\s+up|look\s+for|find)\s+(?P<site>{_SITE})\s+for\s+(?P<words>.+)", re.I),
    re.compile(rf"(?:search(?:\s+for)?|look\s+up|look\s+for|find|pull\s+up|show\s+me)\s+(?P<words>.+?)\s+on\s+"
               rf"(?P<site>{_SITE})", re.I),
    re.compile(rf"(?:do\s+a\s+)?(?P<site>{_SITE})\s+search\s+(?:for\s+)?(?P<words>.+)", re.I),
    re.compile(r"(?P<site>google|youtube)\s+(?P<words>.+)", re.I),            # "google the weather in Rome"
]


def results_address(site: str, words: str) -> Optional[str]:
    key = _NAMES.get(" ".join((site or "").lower().split()))
    if key is None or not (words or "").strip():
        return None
    template = SITES[key][1]
    words = " ".join(words.split())
    return template.replace("{q}", quote_plus(words)).replace("{p}", quote(words))


def quick_search_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you|would\s+you)\s+)?",
                  "", said, flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)
    if not said or _YOURS.search(said):
        return None                                        # "... in your browser": JARVIS's own browser
    for pattern in _SAID:
        found = pattern.fullmatch(said)
        if found is None:
            continue
        words = found.group("words").strip(" \"'“”")
        site = _NAMES.get(" ".join(found.group("site").lower().split()))
        if not words or site is None:
            continue
        if pattern is _SAID[3] and re.match(r"(?:it|that|this|for|search|something|me)\b", words, re.I):
            return None                                    # "google it", "youtube for me": not words to look for
        return "quick_search", {"site": site, "words": words}
    return None


def _default_open(url: str) -> Dict[str, Any]:
    from ...systemmon.apps import shared_launcher

    return shared_launcher().open_site(url)


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "quick_search",
        "Open a site's search results in the owner's own browser at once: 'search YouTube for lo-fi beats', "
        "'look up air fryers on Amazon', 'google the Rome weather'. Sites: " + ", ".join(v[0] for v in SITES.values())
        + ". Not JARVIS's own browser (browser_open) and not reading results out (web_search).",
        {"type": "object", "properties": {
            "site": {"type": "string", "description": "youtube, google, amazon, wikipedia, reddit, ..."},
            "words": {"type": "string", "description": "What to search for"},
        }, "required": ["site", "words"]},
        permission="apps.launch",
        category=CATEGORY,
    )
    async def quick_search(ctx, site: str, words: str):
        import asyncio

        from ...services.web_safety import blocked_url

        url = results_address(site, words)
        if url is None:
            return fail("I can search " + ", ".join(v[0] for v in SITES.values()) + ". Which one, and for what?")
        if blocked_url(url):
            return fail("That search is blocked by JARVIS's content filter.")
        opener = ctx.get("open_site") or _default_open
        result = await asyncio.get_event_loop().run_in_executor(None, opener, url)
        if not result.get("ok"):
            return fail(result.get("message") or "The browser didn't open.")
        name = SITES[_NAMES[" ".join(site.lower().split())]][0]
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("search.opened", name)       # which site, never the words
            except Exception:
                pass
        return ok({"url": url, "site": name}, f"🔎 {name} results for “{' '.join(words.split())}” are open in your browser.")


__all__ = ["quick_search_said", "results_address", "SITES", "register"]
