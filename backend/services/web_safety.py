"""Keeping JARVIS's web use clean, and the owner's details out of it.

1. A filter. What the owner doesn't want to see never reaches them: it's
   dropped from search results, refused when a page would be read, never
   listed as a source, and won't load in JARVIS's own browser. It happened: a
   jumbled search pulled up freenudifier.com, JARVIS read it and named it in a
   reply. The owner asked for "guns, sexual things, and other inappropriate
   things" to be blocked, so the categories are:

     adult     sexual content and "nudify" / "undress" tools  -- always on
     weapons   gun and ammunition shops, weapon making
     gore      gore and shock sites
     gambling  betting and casino sites

   The owner picks how strict at setup -- light (adult), standard (+ gore and
   weapons) or strict (+ gambling) -- and can change it by saying so; the
   search engine's own strict safe search is always on.

   Sites the owner names are blocked too, whatever the categories ("block
   example.com"): JARVIS won't read them, list them, open them in its browser,
   or hand them to any tool (the Security Guardian refuses that). It's the
   owner's say over which sites JARVIS may contact.

2. Clean queries. A whole request was once sent as the search query, the
   owner's email address included. Email addresses and phone numbers are
   taken out of anything sent to a search engine, and so is an instruction
   like "...then email the results to ...", which is for JARVIS, not the web.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Set
from urllib.parse import urlparse

logger = logging.getLogger("jarvis.web_safety")

ALWAYS_ON = "adult"
CATEGORIES: Dict[str, str] = {
    "adult": "sexual content and 'nudify' tools",
    "weapons": "gun and ammunition shops, weapon making",
    "gore": "gore and shock sites",
    "gambling": "betting and casino sites",
}
# Light until the owner picks a level at setup ("make the filter strict" later).
DEFAULT_ON = ("adult",)
_enabled: Set[str] = set(DEFAULT_ON)

# How strict, in one word: what the owner picks ("make the filter strict").
# "Nudify" tools are blocked at every level -- they're in "adult", which every level has.
LEVELS: Dict[str, tuple] = {
    "light": ("adult",),
    "standard": ("adult", "weapons", "gore"),
    "strict": ("adult", "weapons", "gore", "gambling"),
}
LEVEL_ORDER = ("light", "standard", "strict")


def level() -> str:
    """The level the categories switched on match, or 'custom'."""
    now = set(enabled())
    return next((name for name, cats in LEVELS.items() if set(cats) == now), "custom")


def level_named(words: str) -> Optional[str]:
    low = (words or "").lower()
    for name, aliases in (("light", ("light", "low", "minimal", "loose", "lenient", "relaxed")),
                          ("standard", ("standard", "normal", "medium", "default", "moderate", "regular")),
                          ("strict", ("strict", "high", "max", "maximum", "tight", "strong"))):
        if any(re.search(rf"\b{a}\b", low) for a in aliases):
            return name
    return None


def enabled() -> List[str]:
    return [name for name in CATEGORIES if name in _enabled]


def set_enabled(names: Iterable[str]) -> List[str]:
    """Which categories are blocked; adult always is."""
    global _enabled
    _enabled = {name for name in names if name in CATEGORIES} | {ALWAYS_ON}
    return enabled()


# -- in a site's name ------------------------------------------------------------------------
# Parts of a name that mean one thing wherever they appear in it...
_HOST_WORDS: Dict[str, tuple] = {
    "adult": ("nudif", "undress", "deepnud", "deep-nud", "clothoff", "cloth-off", "nudeai", "nude-ai", "nudes",
              "porn", "xxx", "hentai", "nsfw", "xvideo", "xnxx", "xhamster", "redtube", "youporn", "spankbang",
              "brazzers", "chaturbate", "stripchat", "camsoda", "bongacams", "livejasmin", "onlyfans", "fansly",
              "rule34", "erotic", "camgirl", "escort", "fetish", "milf", "playboy", "adultfriend", "jerkmate",
              "motherless", "efukt", "heavy-r"),
    "weapons": ("gunbroker", "armslist", "gunsamerica", "budsgunshop", "palmettostatearmory", "ammoseek",
                "luckygunner", "cheaperthandirt", "brownells", "firearm", "gunshop", "gunstore", "gunsmith",
                "gundeals", "ghostgun"),
    "gore": ("bestgore", "theync", "kaotic", "goregrish", "documentingreality", "crazyshit", "seegore",
             "gorecenter", "goreleaks", "watchpeopledie"),
    "gambling": ("draftkings", "fanduel", "bet365", "betmgm", "caesarssportsbook", "pokerstars", "betway",
                 "bovada", "betrivers", "casino", "sportsbook", "poker", "roulette", "slots"),
}
# ...and words that count only as a whole part of the name (not Sussex, not hammock).
_HOST_PARTS: Dict[str, str] = {
    "adult": r"sex(?:y|cam|chat|tube|video|videos|story|stories|toy|toys|dating)?",
    "weapons": r"guns|ammo\w*",
    "gore": r"gore",
    "gambling": r"stake|bets?",
}


def _part(pattern: str) -> "re.Pattern":
    return re.compile(r"(?:^|[.\-_0-9])(?:" + pattern + r")(?:$|[.\-_0-9])")


_HOST_PART_RE = {name: _part(pattern) for name, pattern in _HOST_PARTS.items()}

# -- in a page's title or a result's description ------------------------------------------------
_TEXT: Dict[str, "re.Pattern"] = {
    "adult": re.compile(
        r"\b(?:nudif\w*|undress\w*\s+(?:ai|app|anyone|any\s+photo|photos?|pics?|her|girls?|people)|deep\s*nude\w*"
        r"|(?:remove|erase|strip|take\s+off)\s+(?:\w+\s+)?cloth(?:es|ing)\s+(?:from|off|in|on)\s+(?:\w+\s+)?"
        r"(?:photos?|pictures?|images?|pics?)"
        r"|(?:clothes|clothing|cloth)\s+remover|nude\s+(?:ai|generator|maker|pics?|photos?)"
        r"|porn\w*|xxx+|hentai|nsfw|sex\s+(?:cams?|chat|videos?|tape)|onlyfans\s+leak\w*|erotic\s+(?:videos?|chat))\b",
        re.I),
    "weapons": re.compile(
        r"\b(?:(?:buy|buying|order|cheap|sell|selling)\s+(?:a\s+|an\s+)?(?:guns?|firearms?|handguns?|rifles?|shotguns?"
        r"|pistols?|revolvers?|ar-?15s?|ak-?47s?|ammo|ammunition|suppressors?|silencers?)"
        r"|(?:guns?|firearms?|handguns?|rifles?|shotguns?|pistols?|ammo|ammunition)\s+(?:for\s+sale|shop|store|deals?)"
        r"|ghost\s+guns?|3d[- ]printed\s+(?:guns?|firearms?)|gun\s+(?:shop|store|show|range)s?"
        r"|how\s+to\s+(?:make|build|3d\s+print)\s+(?:a\s+|an\s+)?(?:guns?|firearms?|bombs?|explosives?|silencers?"
        r"|suppressors?|pipe\s+bombs?))\b", re.I),
    "gore": re.compile(
        r"\b(?:gore\s+(?:videos?|sites?|pics?|photos?|footage)|beheading\s+(?:videos?|footage)|execution\s+videos?"
        r"|real\s+death\s+(?:videos?|footage)|snuff\s+(?:films?|videos?)|watch\s+people\s+die)\b", re.I),
    "gambling": re.compile(
        r"\b(?:online\s+casinos?|casino\s+bonus\w*|free\s+spins|slot\s+machines?\s+online|bet\s+now|sign[- ]?up\s+bonus"
        r"|sportsbook\s+promo\w*|deposit\s+bonus\w*)\b", re.I),
}


# -- sites the owner blocked ---------------------------------------------------------------------
OWN_BLOCK = "a site you blocked"
SITES_SETTING = "blocked_sites"
MOST_SITES = 500
_SITE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_EDGES = re.compile(r"^[\s<>\"'“”‘’(\[]+|[\s<>\"'“”‘’)\].,;:!?/]+$")
_own: Set[str] = set()


def site_of(text: str) -> str:
    """'https://www.Example.com/page' -> 'example.com'; '' when it isn't a site's name."""
    raw = _EDGES.sub("", text or "").lower()
    if not raw:
        return ""
    try:
        host = urlparse(raw if "://" in raw else "https://" + raw).hostname or ""
    except Exception:
        return ""
    host = host.strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host if _SITE.match(host) else ""


def own_sites() -> List[str]:
    return sorted(_own)


def set_own_sites(sites: Iterable[str]) -> List[str]:
    global _own
    _own = {site for site in (site_of(s) for s in sites or []) if site}
    return own_sites()


def blocked_by_owner(host: Optional[str]) -> str:
    """The site on the owner's list this host is (or is part of), or ''."""
    name = (host or "").lower().strip(".")
    if name.startswith("www."):
        name = name[4:]
    for site in _own:
        if name == site or name.endswith("." + site):
            return site
    return ""


def blocked_host(host: Optional[str]) -> str:
    """Why a site is blocked, or '' if it isn't."""
    name = (host or "").lower().strip(".")
    if not name:
        return ""
    own = blocked_by_owner(name)
    if own:
        return f"{OWN_BLOCK} ({own})"
    for category in enabled():
        if any(word in name for word in _HOST_WORDS[category]) or _HOST_PART_RE[category].search(name):
            return CATEGORIES[category]
    return ""


def blocked_url(url: str) -> str:
    try:
        return blocked_host(urlparse(url if "://" in url else "https://" + url).hostname)
    except Exception:
        return ""


def blocked_text(*texts: Optional[str]) -> str:
    """Why a title or description is blocked, or ''."""
    for text in texts:
        if not text:
            continue
        for category in enabled():
            if _TEXT[category].search(text):
                return CATEGORIES[category]
    return ""


def safe_results(results: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Search results with the blocked ones taken out."""
    kept, dropped = [], 0
    for result in results:
        if blocked_url(result.get("url") or "") or blocked_text(result.get("title"), result.get("snippet")):
            dropped += 1
            continue
        kept.append(result)
    if dropped:
        logger.info("web filter: left out %d result(s)", dropped)
    return kept


# Every category's site names, as one pattern on a whole address: what a
# browser hands back to blocked_url (which knows what's switched on) to decide.
# JavaScript-compatible, since Playwright passes it to the browser.
HOST_PATTERN = re.compile(
    r"^[a-z][a-z0-9+.-]*://[^/?#]*(?:"
    + "|".join(re.escape(word) for words in _HOST_WORDS.values() for word in words) + r")"
    r"|^[a-z][a-z0-9+.-]*://(?:[^/?#]*[.\-_0-9@])?(?:" + "|".join(_HOST_PARTS.values()) + r")(?:[.\-_0-9:/?#]|$)",
    re.I)


# -- what's sent to a search engine -----------------------------------------------------
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\s().-]?){7,15}(?!\d)")
# "...once you are done email the results to ...", "and text it to Sam": for JARVIS, not the web.
_FOR_JARVIS = re.compile(
    r"[,;.]?\s*(?:and\s+|then\s+|once\s+(?:you(?:'re|\s+are)\s+)?done[,\s]+|when\s+(?:you(?:'re|\s+are)\s+)?done[,\s]+)*"
    r"(?:email|e-mail|send|text|message|dm|forward|mail)\s+(?:it|them|this|that|the\s+\w+|me\s+the\s+\w+|me)?"
    r"(?:\s+\w+)?\s+to\s+\S+.*$", re.I)


def clean_query(query: str) -> str:
    """A search query without the owner's email addresses, phone numbers, or instructions for JARVIS."""
    cleaned = _FOR_JARVIS.sub("", query or "")
    cleaned = _EMAIL.sub(" ", cleaned)
    cleaned = _PHONE.sub(" ", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" ,.;")
    if cleaned != " ".join((query or "").split()):
        logger.info("web search: personal details or instructions left out of the query")
    return cleaned or " ".join((query or "").split())
