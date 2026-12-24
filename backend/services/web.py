"""
Web search and page reading.

Search uses DuckDuckGo through the `ddgs` package -- no API key, so this works
out of the box. Page text is extracted with a small stdlib HTML parser rather
than pulling in BeautifulSoup, and results are cached briefly so a research
task re-reading the same source doesn't hammer it.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from html import unescape
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger("jarvis.web")

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS/1.0 (personal assistant)"
_CACHE_TTL = 600.0

_BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "metadata.google.internal"}


class _TextExtractor(HTMLParser):
    """Strips markup, keeps readable text, records the title."""

    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.title = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data.strip()
            return
        text = data.strip()
        if text:
            self.parts.append(text + " ")

    def text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t]+", " ", raw)
        raw = re.sub(r"\n\s*\n\s*\n+", "\n\n", raw)
        return raw.strip()


def _filtered(url: str, title: str = "") -> Optional[Dict[str, Any]]:
    """The refusal for a page JARVIS's filter blocks, or None."""
    from .web_safety import OWN_BLOCK, blocked_text, blocked_url

    why = blocked_url(url)
    if why or blocked_text(title):
        logger.info("web filter: refused to read a blocked page")
        if why.startswith(OWN_BLOCK):
            return {"ok": False, "url": url, "blocked": True,
                    "error": f"That's {why}: JARVIS doesn't contact it. Unblocking it asks you first."}
        return {"ok": False, "url": url, "blocked": True, "error": FILTERED}
    return None


FILTERED = "That site is blocked by JARVIS's content filter."
# Strict safe search, always: adult results are never wanted.
SAFESEARCH = "on"


# Words that say nothing about what a search is for: "best" alone brought back Best Buy and Wikipedia's "Best".
_COMMON = frozenset("""a an the and or of to in on at for from with by is are was were be do does did how what when where
which who whose why can could should would will my your our their his her its it this that these those i you we they me us
best top good great new latest vs versus between about under over more most than as into near get make use using find list
guide review reviews beginner beginners year site com www http https 2024 2025 2026 2027""".split())


def _stem(word: str) -> str:
    """"leaky", "leaking", "leaked" and "leaks" are all "leak": enough of the word to tell what it's about."""
    if len(word) <= 3 or not word.isalpha():
        return word
    root = word[:-3] + "y" if word.endswith("ies") and len(word) > 4 else \
        word[:-1] if word.endswith("s") and not word.endswith("ss") else word
    for ending in ("ing", "ed", "er", "y"):
        cut = root[:-len(ending)]
        if root.endswith(ending) and len(cut) >= 3 and re.search(r"[aeiou]", cut):
            root = cut
            break
    if len(root) > 3 and root[-1] == root[-2] and root[-1] not in "aeiouls":
        root = root[:-1]                                # "running" -> "runn" -> "run"
    return root[:-1] if len(root) > 3 and root.endswith("e") else root


def _asked_about(query: str) -> set:
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(w) > 1 and w not in _COMMON}


def on_topic(query: str, results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The results with at least one of the words the question is about ("leaky faucet" fits "fix a leaking tap")."""
    wanted = _asked_about(re.sub(r"\bsite:\S+", " ", query or ""))
    if not wanted:
        return list(results)
    kept = []
    for item in results:
        words = {_stem(w) for w in re.findall(r"[a-z0-9]+", " ".join(
            str(item.get(k) or "") for k in ("title", "snippet", "url")).lower())}
        if wanted & words:
            kept.append(item)
    return kept


def _other_engines() -> str:
    """Every text engine the search library has but Bing, whose results are sometimes about one word of the question."""
    try:
        from ddgs.engines import ENGINES

        return ",".join(sorted(name for name in ENGINES["text"] if name not in ("bing", "wikipedia")))
    except Exception:
        return ""


class WebService:
    def __init__(self, settings=None):
        self.settings = settings
        self._client = None
        self._cache: Dict[str, Any] = {}
        self.last_search: Optional[bool] = None     # how the last real search went (None: none yet)

    def _http(self):
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(
                timeout=25.0,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
            )
        return self._client

    # ==================================================================
    async def search(self, query: str, max_results: int = 6,
                     region: str = "") -> List[Dict[str, Any]]:
        from .web_safety import clean_query, safe_results

        query = clean_query(query)
        cache_key = f"search:{query}:{max_results}"
        cached = self._from_cache(cache_key)
        if cached is not None:
            return cached

        # An empty region means "use the configured one", not "worldwide".
        chosen_region = region or getattr(self.settings, "SEARCH_REGION", "us-en")

        def _run(engines: str = "") -> List[Dict[str, Any]]:
            try:
                from ddgs import DDGS
            except ImportError:
                try:
                    from duckduckgo_search import DDGS  # type: ignore
                except ImportError:
                    raise RuntimeError(
                        "Web search needs the 'ddgs' package (pip install ddgs)."
                    )
            with DDGS() as engine:
                raw = list(engine.text(query, region=chosen_region, safesearch=SAFESEARCH,
                                       max_results=max_results, **({"backend": engines} if engines else {})))
            return [
                {
                    "title": item.get("title", ""),
                    "url": item.get("href") or item.get("url", ""),
                    "snippet": item.get("body", ""),
                }
                for item in raw
            ]

        try:
            results = await asyncio.get_event_loop().run_in_executor(None, _run)
        except Exception as exc:
            logger.warning("web search failed: %s", exc)
            self.last_search = False
            raise RuntimeError(f"Web search failed: {exc}")
        self.last_search = True

        # The library picks an engine at random, and now and then one answers a different question ("best budget 3D
        # printers" -> Best Buy, Merriam-Webster). Mostly off the point: the others are asked too, once.
        good = on_topic(query, results)
        if len(good) * 2 < len(results):
            others = _other_engines()
            if others:
                logger.info("most results for %r were off the point; asking the other search engines", query[:80])
                try:
                    again = await asyncio.get_event_loop().run_in_executor(None, _run, others)
                except Exception as exc:
                    logger.info("the other search engines didn't answer: %s", exc)
                    again = []
                better = on_topic(query, again)
                seen = {r["url"] for r in better}
                good = (better + [r for r in good if r["url"] not in seen])[:max_results]
        # Nothing that fits anywhere: what came back is still shown, rather than nothing.
        results = safe_results(good or results)
        self._to_cache(cache_key, results)
        return results

    async def news(self, query: str, max_results: int = 8) -> List[Dict[str, Any]]:
        from .web_safety import clean_query, safe_results

        query = clean_query(query)

        def _run() -> List[Dict[str, Any]]:
            try:
                from ddgs import DDGS
            except ImportError:
                from duckduckgo_search import DDGS  # type: ignore
            with DDGS() as engine:
                raw = list(engine.news(
                    query, region=getattr(self.settings, 'SEARCH_REGION', 'us-en'),
                    safesearch=SAFESEARCH, max_results=max_results))
            return [
                {
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "source": item.get("source", ""),
                    "date": item.get("date", ""),
                    "snippet": item.get("body", ""),
                }
                for item in raw
            ]

        try:
            return safe_results(await asyncio.get_event_loop().run_in_executor(None, _run))
        except Exception as exc:
            raise RuntimeError(f"News search failed: {exc}")

    async def videos(self, query: str, max_results: int = 8) -> List[Dict[str, Any]]:
        """Videos about something (2.2 camera mode): title, link, who posted it."""
        from .web_safety import clean_query, safe_results

        query = clean_query(query)
        cache_key = f"videos:{query}:{max_results}"
        cached = self._from_cache(cache_key)
        if cached is not None:
            return cached

        def _run() -> List[Dict[str, Any]]:
            try:
                from ddgs import DDGS
            except ImportError:
                from duckduckgo_search import DDGS  # type: ignore
            with DDGS() as engine:
                raw = list(engine.videos(
                    query, region=getattr(self.settings, "SEARCH_REGION", "us-en"),
                    safesearch=SAFESEARCH, max_results=max_results))
            return [
                {
                    "title": item.get("title", ""),
                    "url": item.get("content") or item.get("url", ""),
                    "source": item.get("publisher", ""),
                    "snippet": item.get("description", ""),
                }
                for item in raw
            ]

        try:
            results = safe_results(await asyncio.get_event_loop().run_in_executor(None, _run))
        except Exception as exc:
            raise RuntimeError(f"Video search failed: {exc}")
        self._to_cache(cache_key, results)
        return results

    # ==================================================================
    async def fetch(self, url: str, max_chars: int = 8000) -> Dict[str, Any]:
        """Fetch a page and return readable text. Never raises -- returns
        `{"ok": False, "error": ...}` so callers can record failures."""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        parsed = urlparse(url)
        if parsed.hostname in _BLOCKED_HOSTS or (parsed.hostname or "").endswith(".local"):
            return {"ok": False, "url": url, "error": "Refusing to fetch a local/internal address."}
        refused = _filtered(url)
        if refused:
            return refused

        cache_key = f"fetch:{url}:{max_chars}"
        cached = self._from_cache(cache_key)
        if cached is not None:
            return cached

        try:
            response = await self._http().get(url)
            response.raise_for_status()
        except Exception as exc:
            return {"ok": False, "url": url, "error": f"{type(exc).__name__}: {exc}"}

        content_type = response.headers.get("content-type", "")
        if "html" not in content_type and "text" not in content_type:
            return {
                "ok": False,
                "url": url,
                "error": f"Unsupported content type '{content_type}'. I can only read text and HTML pages.",
            }

        parser = _TextExtractor()
        try:
            parser.feed(response.text)
        except Exception:
            pass
        text = parser.text()
        refused = _filtered(str(response.url), unescape(parser.title))
        if refused:                                 # redirected there, or the page is one
            return refused

        result = {
            "ok": True,
            "url": str(response.url),
            "title": unescape(parser.title)[:200],
            "text": text[:max_chars],
            "truncated": len(text) > max_chars,
            "chars": len(text),
        }
        self._to_cache(cache_key, result)
        return result

    async def fetch_raw(self, url: str, max_bytes: int = 200_000) -> Dict[str, Any]:
        """A text file as it is -- markdown, code, YAML -- without the
        HTML-to-text conversion `fetch` applies. Same refusal of local and
        internal addresses. Never raises."""
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "url": url, "error": "Only http and https addresses."}
        parsed = urlparse(url)
        if parsed.hostname in _BLOCKED_HOSTS or (parsed.hostname or "").endswith(".local"):
            return {"ok": False, "url": url, "error": "Refusing to fetch a local/internal address."}
        refused = _filtered(url)
        if refused:
            return refused
        try:
            response = await self._http().get(url)
            response.raise_for_status()
        except Exception as exc:
            return {"ok": False, "url": url, "error": f"{type(exc).__name__}: {exc}"}
        refused = _filtered(str(response.url))
        if refused:
            return refused
        content_type = response.headers.get("content-type", "")
        if content_type and not any(kind in content_type for kind in
                                    ("text", "markdown", "yaml", "json", "octet-stream")):
            return {"ok": False, "url": url, "error": f"Not a text file ({content_type})."}
        body = response.content[:max_bytes]
        return {"ok": True, "url": str(response.url),
                "text": body.decode("utf-8", errors="replace"),
                "truncated": len(response.content) > max_bytes}

    # ==================================================================
    def _from_cache(self, key: str) -> Optional[Any]:
        entry = self._cache.get(key)
        if entry and time.monotonic() - entry[0] < _CACHE_TTL:
            return entry[1]
        return None

    def _to_cache(self, key: str, value: Any) -> None:
        self._cache[key] = (time.monotonic(), value)
        if len(self._cache) > 200:
            oldest = sorted(self._cache.items(), key=lambda kv: kv[1][0])[:50]
            for stale_key, _ in oldest:
                self._cache.pop(stale_key, None)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
