"""Live TV (3.0, idea 51): "put on the news", "turn on NASA TV", "show my channels", "open YouTube TV", "turn on
Spider-Man 1".

* **Channels**: JARVIS's own list of official free live streams -- each one the broadcaster's own YouTube channel's
  live page (checked 23 Dec 2026: ten of these were live) -- plus Pluto TV's and Tubi's free live TV, the owner's
  YouTube TV guide, and any channel the owner adds (an https address). Each opens in the owner's own browser on
  the PC. A YouTube channel that isn't live right then shows its channel page instead: JARVIS says so.
* **Films and shows**: the owner says which services they have (Netflix, Disney+...). With the owner's own TMDB key
  (free; JARVIS never signs up for one) JARVIS looks up which of those services has the title in the owner's
  country (TMDB's watch providers, from JustWatch) and opens that service's search for it in the owner's
  signed-in browser; the owner picks it and presses play -- JARVIS can't press play on another site, and says so.
  Without a key it can't tell which service has it, and says that: the TV card shows a search button per service.
  Disney+ and HBO Max have no search address that opens without signing in, so for those it opens the home page.
* Nothing here signs in, pays, or reads anything from the owner's accounts.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, quote_plus

from ..security.vault import protect, reveal

logger = logging.getLogger("jarvis.live_tv")

MINE = "tv_channels_mine"            # channels the owner added
SERVICES_SETTING = "tv_services"     # the streaming services the owner has
KEY_SETTING = "tv_lookup_key"        # the owner's own TMDB key, sealed
REGION_SETTING = "tv_region"
MOST_MINE = 40
TMDB = "https://api.themoviedb.org/3"


def _yt(handle: str) -> str:
    return f"https://www.youtube.com/@{handle}/live"


# id: (name, address, kind, other words for it)
CHANNELS: Dict[str, Tuple[str, str, str, Tuple[str, ...]]] = {
    "nasa": ("NASA TV", _yt("NASA"), "news", ("nasa", "space station", "iss", "space")),
    "abc": ("ABC News Live", _yt("ABCNews"), "news", ("abc", "abc news", "the news", "news")),
    "nbc": ("NBC News NOW", _yt("NBCNews"), "news", ("nbc", "nbc news")),
    "cbs": ("CBS News", _yt("CBSNews"), "news", ("cbs", "cbs news")),
    "livenow": ("LiveNOW from FOX", _yt("LiveNOWFOX"), "news", ("livenow", "live now", "fox", "fox live now")),
    "sky": ("Sky News", _yt("SkyNews"), "news", ("sky", "sky news")),
    "bloomberg": ("Bloomberg", _yt("markets"), "news", ("bloomberg", "business news", "markets")),
    "aljazeera": ("Al Jazeera English", _yt("aljazeeraenglish"), "news", ("al jazeera", "aljazeera")),
    "dw": ("DW News", _yt("dwnews"), "news", ("dw", "dw news", "deutsche welle")),
    "france24": ("France 24 English", _yt("France24_en"), "news", ("france 24", "france24")),
    "lofi": ("Lofi Girl", _yt("LofiGirl"), "music", ("lofi", "lofi girl", "lo-fi", "chill music")),
    "pluto": ("Pluto TV", "https://pluto.tv/live-tv", "free tv", ("pluto", "pluto tv", "free tv")),
    "tubi": ("Tubi Live", "https://tubitv.com/live", "free tv", ("tubi", "tubi live", "tubi tv")),
    "youtubetv": ("YouTube TV", "https://tv.youtube.com/live", "your service", ("youtube tv", "the guide", "tv guide")),
}

# key: (name, search address with {q} or "", home, words, TMDB provider names)
SERVICES: Dict[str, Tuple[str, str, str, Tuple[str, ...], Tuple[str, ...]]] = {
    "netflix": ("Netflix", "https://www.netflix.com/search?q={q}", "https://www.netflix.com/", ("netflix",),
                ("netflix", "netflix basic with ads", "netflix standard with ads")),
    "disney": ("Disney+", "", "https://www.disneyplus.com/", ("disney", "disney+", "disney plus"), ("disney plus",)),
    "prime": ("Prime Video", "https://www.primevideo.com/search?phrase={q}", "https://www.primevideo.com/",
              ("prime", "prime video", "amazon prime", "amazon"), ("amazon prime video", "amazon prime video with ads")),
    "max": ("HBO Max", "", "https://play.hbomax.com/", ("max", "hbo", "hbo max"), ("max", "hbo max", "max amazon channel")),
    "hulu": ("Hulu", "https://www.hulu.com/search?q={q}", "https://www.hulu.com/", ("hulu",), ("hulu",)),
    "peacock": ("Peacock", "https://www.peacocktv.com/watch/search?q={q}", "https://www.peacocktv.com/",
                ("peacock",), ("peacock", "peacock premium", "peacock premium plus")),
    "paramount": ("Paramount+", "https://www.paramountplus.com/search/?q={q}", "https://www.paramountplus.com/",
                  ("paramount", "paramount+", "paramount plus"), ("paramount plus", "paramount+ with showtime",
                                                                   "paramount plus essential", "paramount plus premium")),
    "apple": ("Apple TV+", "https://tv.apple.com/search?term={q}", "https://tv.apple.com/",
              ("apple tv", "apple tv+", "apple tv plus"), ("apple tv plus", "apple tv+", "apple tv")),
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query={q}", "https://www.youtube.com/",
                ("youtube",), ("youtube", "youtube premium")),
    "tubi": ("Tubi", "https://tubitv.com/search/{path}", "https://tubitv.com/", ("tubi",), ("tubi tv", "tubi")),
    "pluto": ("Pluto TV", "", "https://pluto.tv/", ("pluto", "pluto tv"), ("pluto tv",)),
}

Open = Callable[[str], Dict[str, Any]]
Fetch = Callable[[str, Dict[str, str]], Awaitable[Any]]


class LiveTvError(ValueError):
    pass


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+ ]", " ", (text or "").lower().replace("’", "'").replace("'", "")).split())


def title_words(said: str) -> Tuple[str, bool]:
    """"spiderman 1" -> ("spiderman", True): the first one. "spider-man 2" stays as it is."""
    title = " ".join((said or "").strip().strip("“”\"'.!?").split())
    first = bool(re.search(r"\s(?:part\s+)?(?:1|one|i)$", title, re.I))
    if first:
        title = re.sub(r"\s(?:part\s+)?(?:1|one|i)$", "", title, flags=re.I).strip()
    return title, first


def channel_for(said: str) -> str:
    """One of JARVIS's own channels by what people call it ("the news", "NASA TV"), or "". No settings needed."""
    words = re.sub(r"^(?:the\s+)?(.*?)(?:\s+(?:channel|live|live stream|stream|on youtube))?$", r"\1", _norm(said))
    for key, (name, _url, _kind, other) in CHANNELS.items():
        if words and words in (_norm(name), key, *(_norm(w) for w in other)):
            return key
    return ""


def search_address(service: str, title: str) -> str:
    name, search, home, _words, _tmdb = SERVICES[service]
    if not search or not title:
        return home
    return search.replace("{q}", quote_plus(title)).replace("{path}", quote(title))


def _default_open(url: str) -> Dict[str, Any]:
    from ..systemmon.apps import shared_launcher

    return shared_launcher().open_site(url)


class LiveTv:
    def __init__(self, settings_store: Any, opener: Optional[Open] = None, fetch: Optional[Fetch] = None,
                 audit: Any = None) -> None:
        self.store = settings_store
        self.opener = opener or _default_open
        self.fetch = fetch
        self.audit = audit

    # -- channels ---------------------------------------------------------------------------------------------
    async def mine(self) -> List[Dict[str, Any]]:
        rows = await self.store.get(MINE, []) or []
        return [r for r in rows if isinstance(r, dict) and r.get("id") and r.get("url")] if isinstance(rows, list) else []

    async def channels(self) -> List[Dict[str, Any]]:
        listed = [{"id": key, "name": name, "url": url, "kind": kind, "mine": False}
                  for key, (name, url, kind, _words) in CHANNELS.items()]
        return listed + [{**row, "kind": "yours", "mine": True} for row in await self.mine()]

    async def find_channel(self, said: str) -> Optional[Dict[str, Any]]:
        words = _norm(said)
        words = re.sub(r"^(?:the\s+)?(.*?)(?:\s+(?:channel|live|live stream|stream|on youtube))?$", r"\1", words)
        if not words:
            return None
        listed = await self.channels()
        for row in listed:                                   # theirs first: "the news" may be the one they added
            if row["mine"] and _norm(row["name"]) == words:
                return row
        for row in listed:
            if row["mine"]:
                continue
            name, _url, _kind, other = CHANNELS[row["id"]]
            if words in (_norm(name), row["id"], *(_norm(w) for w in other)):
                return row
        return None

    async def add_channel(self, name: str, url: str) -> Dict[str, Any]:
        from .web_safety import blocked_url

        name = " ".join((name or "").split())[:60]
        url = (url or "").strip()
        if not name:
            raise LiveTvError("What should the channel be called?")
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:[/?#][^\s\"'<>\\]*)?", url):
            raise LiveTvError("A channel needs a web address starting with https://.")
        if blocked_url(url):
            raise LiveTvError("That site is blocked by JARVIS's content filter.")
        rows = await self.mine()
        if any(_norm(r["name"]) == _norm(name) for r in rows):
            raise LiveTvError(f"There's already a channel called {name}.")
        if len(rows) >= MOST_MINE:
            raise LiveTvError(f"There are {MOST_MINE} of your channels already; remove one first.")
        key = "mine-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "channel")
        row = {"id": key, "name": name, "url": url}
        await self.store.set(MINE, rows + [row], actor="owner")
        return row

    async def remove_channel(self, which: str) -> Dict[str, Any]:
        rows = await self.mine()
        said = _norm(which)
        gone = next((r for r in rows if r["id"] == which or _norm(r["name"]) == said), None)
        if gone is None:
            if await self.find_channel(which):
                raise LiveTvError("That one is on JARVIS's own list, so it stays; only channels you added come off.")
            raise LiveTvError(f"You haven't added a channel called {which}.")
        await self.store.set(MINE, [r for r in rows if r is not gone], actor="owner")
        return gone

    async def _open(self, url: str) -> Dict[str, Any]:
        from .web_safety import blocked_url

        if blocked_url(url):
            raise LiveTvError("That site is blocked by JARVIS's content filter.")
        result = await asyncio.get_event_loop().run_in_executor(None, self.opener, url)
        if not result.get("ok"):
            raise LiveTvError(result.get("message") or "The browser didn't open.")
        return result

    async def watch_channel(self, said: str) -> str:
        row = await self.find_channel(said)
        if row is None:
            raise LiveTvError(f"I don't have a channel called {said}. Say “show my channels” to see them.")
        await self._open(row["url"])
        await self._audit("tv.channel", row["name"])
        if row["id"] == "youtubetv":
            return "Opened YouTube TV's live guide in your browser (it needs your YouTube TV sign-in)."
        if "youtube.com/@" in row["url"]:
            return (f"Opened {row['name']}'s live stream in your browser. If they aren't live right now, YouTube shows "
                    "their channel instead.")
        return f"Opened {row['name']} in your browser."

    # -- services, films and shows ----------------------------------------------------------------------------
    async def services(self) -> List[str]:
        kept = await self.store.get(SERVICES_SETTING, []) or []
        return [k for k in kept if k in SERVICES] if isinstance(kept, list) else []

    @staticmethod
    def service_in(said: str) -> str:
        words = _norm(said)
        for key, (name, _s, _h, other, _t) in SERVICES.items():
            if words in (_norm(name), key, *(_norm(w) for w in other)):
                return key
        return ""

    async def set_services(self, names: List[str]) -> List[str]:
        keys, unknown = [], []
        for name in names:
            key = self.service_in(name)
            if not key:
                unknown.append(name)
            elif key not in keys:
                keys.append(key)
        if unknown:
            raise LiveTvError(f"I don't know {', '.join(unknown)}. I know " +
                              ", ".join(v[0] for v in SERVICES.values()) + ".")
        await self.store.set(SERVICES_SETTING, keys, actor="owner")
        return keys

    async def has_key(self) -> bool:
        return bool(reveal(await self.store.get(KEY_SETTING, "") or ""))

    async def set_key(self, key: str) -> None:
        key = (key or "").strip()
        if key and not re.fullmatch(r"[A-Za-z0-9._-]{20,400}", key):
            raise LiveTvError("That doesn't look like a TMDB key.")
        await self.store.set(KEY_SETTING, protect(key) if key else "", actor="owner")

    async def _tmdb(self, path: str, params: Dict[str, str]) -> Any:
        key = reveal(await self.store.get(KEY_SETTING, "") or "")
        if self.fetch is None or not key:
            raise LiveTvError("Looking up where a title is streaming needs your TMDB key.")
        headers = {"Authorization": f"Bearer {key}"} if key.startswith("ey") else {}
        query = dict(params) if headers else {**params, "api_key": key}
        return await self.fetch(TMDB + path, {"params": query, "headers": headers})

    async def look_up(self, said: str) -> Dict[str, Any]:
        """The title TMDB means, and which services stream it in the owner's country."""
        title, first = title_words(said)
        found = await self._tmdb("/search/multi", {"query": title, "include_adult": "false"})
        results = [r for r in (found or {}).get("results", []) if r.get("media_type") in ("movie", "tv")]
        if not results:
            raise LiveTvError(f"TMDB doesn't know a film or show called {title}.")
        best = results[0]
        if first:                                            # "Spider-Man 1": the earliest one with that name
            same = [r for r in results if _norm(r.get("title") or r.get("name") or "").replace(" ", "")
                    == _norm(title).replace(" ", "")]
            dated = [r for r in same if (r.get("release_date") or r.get("first_air_date"))]
            if dated:
                best = min(dated, key=lambda r: r.get("release_date") or r.get("first_air_date"))
        kind = best["media_type"]
        name = best.get("title") or best.get("name") or title
        year = (best.get("release_date") or best.get("first_air_date") or "")[:4]
        region = (await self.store.get(REGION_SETTING, "") or "US").upper()
        providers = await self._tmdb(f"/{kind}/{best['id']}/watch/providers", {})
        here = ((providers or {}).get("results") or {}).get(region) or {}
        streaming = []
        for group in ("flatrate", "free", "ads"):
            for p in here.get(group) or []:
                key = next((k for k, v in SERVICES.items() if _norm(p.get("provider_name", "")) in
                            tuple(_norm(t) for t in v[4])), "")
                label = SERVICES[key][0] if key else p.get("provider_name", "")
                if label and label not in [s["name"] for s in streaming]:
                    streaming.append({"key": key, "name": label})
        rent = [p.get("provider_name", "") for p in (here.get("rent") or []) + (here.get("buy") or [])]
        return {"title": name, "year": year, "streaming": streaming, "rent": list(dict.fromkeys(r for r in rent if r)),
                "region": region}

    async def watch_title(self, said: str) -> Dict[str, Any]:
        """Open the title on the owner's service that has it -- or say plainly why not."""
        title, _first = title_words(said)
        if not title:
            raise LiveTvError("Which film or show?")
        theirs = await self.services()
        if not theirs:
            raise LiveTvError("Which streaming services do you have? Say “my services are Netflix and Disney+” and "
                              "I'll look there.")
        if not await self.has_key() or self.fetch is None:
            return {"opened": "", "title": title, "search": theirs,
                    "message": (f"I can't tell which of your services has {title}: that needs a TMDB key (free, added "
                                "in the TV card). The TV card has a search button for each of your services.")}
        found = await self.look_up(said)
        shown = f"{found['title']} ({found['year']})" if found["year"] else found["title"]
        on_mine = [s for s in found["streaming"] if s["key"] in theirs]
        if not on_mine:
            elsewhere = ", ".join(s["name"] for s in found["streaming"]) or "no streaming service"
            rent = f" You can rent or buy it on {', '.join(found['rent'][:3])}." if found["rent"] else ""
            return {"opened": "", "title": found["title"], "search": [],
                    "message": f"{shown} isn't on your services. In {found['region']} it streams on {elsewhere}.{rent}"}
        service = on_mine[0]["key"]
        url = search_address(service, found["title"])
        await self._open(url)
        await self._audit("tv.title", f"{found['title']} on {SERVICES[service][0]}")
        name = SERVICES[service][0]
        how = (f"Opened {name}'s search for it in your browser: pick it and press play — I can't press play on {name} "
               "myself." if SERVICES[service][1] else
               f"Opened {name} in your browser: search for {found['title']} there and press play — {name} has no "
               "search address I can open directly.")
        return {"opened": service, "title": found["title"], "search": [], "message": f"{shown} is on {name}. {how}"}

    async def search_on(self, service: str, title: str) -> str:
        if service not in SERVICES:
            raise LiveTvError("I don't know that service.")
        await self._open(search_address(service, title))
        await self._audit("tv.search", f"{title} on {SERVICES[service][0]}")
        name = SERVICES[service][0]
        return (f"Opened {name}'s search for {title}." if SERVICES[service][1] and title
                else f"Opened {name}: search for {title} there." if title else f"Opened {name}.")

    async def status(self) -> Dict[str, Any]:
        return {"channels": await self.channels(), "services": await self.services(), "has_key": await self.has_key(),
                "known_services": [{"key": k, "name": v[0], "search": bool(v[1])} for k, v in SERVICES.items()]}

    async def _audit(self, what: str, subject: str) -> None:
        if self.audit is None:
            return
        try:
            await self.audit.record(what, subject=subject, detail={}, result="ok")
        except Exception:
            logger.exception("auditing live TV failed")


async def tmdb_fetch(url: str, options: Dict[str, Any]) -> Any:
    """TMDB's own API, read-only, with the owner's key; nothing about the owner is sent."""
    import httpx

    async with httpx.AsyncClient(timeout=12.0) as client:
        reply = await client.get(url, params=options.get("params") or {}, headers=options.get("headers") or {})
    if reply.status_code == 401:
        raise LiveTvError("TMDB didn't accept the key. Check it in the TV card.")
    reply.raise_for_status()
    return reply.json()
