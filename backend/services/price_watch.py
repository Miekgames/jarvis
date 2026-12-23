"""Price tracker (3.0, the owner's list 42): "watch the price of <link>", "tell me when <link> is under $250".

A product page is read for the price it publishes for machines -- the product data shops put on their pages for
search engines (schema.org JSON-LD, or product:price meta tags) -- twice a day. Nothing is bought, and no account,
key or paid service is used. A shop whose robots.txt asks automated readers to stay off its product pages isn't
checked (said so, with its link). A notification comes when the price reaches the owner's target, or, with no
target, when it drops by 5% or more.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from html import unescape
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

logger = logging.getLogger("jarvis.price_watch")

SETTING = "price_watches"
CHECK_EVERY_S = 12 * 3600
LOOP_S = 30 * 60
MOST = 20
HISTORY = 30
DROP_SHARE = 0.05
ROBOTS_FOR_S = 24 * 3600
AGENT = "JARVIS"
_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "¥": "JPY", "C$": "CAD", "A$": "AUD"}

Fetch = Callable[[str, int], Awaitable[Dict[str, Any]]]


# -- reading a price off a page ---------------------------------------------------------------------------
def to_number(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    text = re.sub(r"[^\d.,]", "", str(value or ""))
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(",", "") if text.rfind(".") > text.rfind(",") else text.replace(".", "").replace(",", ".")
    elif "," in text:
        whole, _, part = text.rpartition(",")
        text = f"{whole.replace(',', '')}.{part}" if len(part) == 2 else text.replace(",", "")
    try:
        number = float(text)
    except ValueError:
        return None
    return number if number > 0 else None


def _products(data: Any) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    stack = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            kind = item.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if any(str(k).lower() in ("product", "productgroup") for k in kinds):
                found.append(item)
            for key in ("@graph", "mainEntity", "itemListElement", "hasVariant"):
                if key in item:
                    stack.append(item[key])
    return found


def _offer_price(offers: Any) -> Tuple[Optional[float], str]:
    for offer in offers if isinstance(offers, list) else [offers]:
        if not isinstance(offer, dict):
            continue
        spec = offer.get("priceSpecification")
        spec = spec[0] if isinstance(spec, list) and spec else spec
        for value in (offer.get("price"), offer.get("lowPrice"), (spec or {}).get("price") if isinstance(spec, dict) else None):
            price = to_number(value)
            if price is not None:
                currency = offer.get("priceCurrency") or (spec.get("priceCurrency") if isinstance(spec, dict) else "")
                return price, str(currency or "")
    return None, ""


def price_from_html(html: str) -> Optional[Dict[str, Any]]:
    """{"price", "currency", "name"} from a product page's own product data, or None."""
    html = html or ""
    for block in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", html, re.I | re.S):
        try:
            data = json.loads(block.strip().rstrip(";"))
        except ValueError:
            continue
        for product in _products(data):
            price, currency = _offer_price(product.get("offers"))
            if price is not None:
                return {"price": price, "currency": currency.upper()[:3],
                        "name": unescape(str(product.get("name") or ""))[:120]}

    def meta(name: str) -> str:
        found = re.search(r'<meta[^>]+(?:property|name|itemprop)=["\']' + re.escape(name) + r'["\'][^>]*>', html, re.I)
        if not found:
            return ""
        content = re.search(r'content=["\']([^"\']*)["\']', found.group(0), re.I)
        return unescape(content.group(1)) if content else ""

    price = to_number(meta("product:price:amount") or meta("og:price:amount") or meta("price"))
    if price is None:
        tagged = re.search(r'itemprop=["\']price["\'][^>]*content=["\']([^"\']+)["\']', html, re.I)
        price = to_number(tagged.group(1)) if tagged else None
    if price is None:
        return None
    title = meta("og:title") or unescape((re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S) or [None, ""])[1]).strip()
    currency = meta("product:price:currency") or meta("og:price:currency") or meta("priceCurrency")
    return {"price": price, "currency": currency.upper()[:3], "name": title[:120]}


def money(price: Optional[float], currency: str = "") -> str:
    if price is None:
        return "?"
    symbol = {"USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥", "CAD": "C$", "AUD": "A$"}.get(currency or "USD", "")
    shown = f"{price:,.0f}" if currency == "JPY" else f"{price:,.2f}"
    return f"{symbol}{shown}" if symbol else f"{shown} {currency}"


def target_from(text: str) -> Optional[float]:
    """"under $250", "below 99.99", "drops to £40" -> the number."""
    found = re.search(r"(?:under|below|less\s+than|drops?\s+(?:to|below|under)|reaches|hits|at\s+or\s+below|for)\s*"
                      r"(?:[$£€¥]|C\$|A\$)?\s*(\d[\d,]*(?:\.\d{1,2})?)", text or "", re.I)
    return to_number(found.group(1)) if found else None


# -- watching -------------------------------------------------------------------------------------------
class PriceWatch:
    def __init__(self, services: Dict[str, Any], fetch: Optional[Fetch] = None, clock=time.time,
                 sleep=asyncio.sleep) -> None:
        self.services = services
        self._fetch = fetch
        self._clock = clock
        self._sleep = sleep
        self._robots: Dict[str, Tuple[float, Optional[RobotFileParser]]] = {}
        self._task: Optional[asyncio.Task] = None

    @property
    def store(self):
        return self.services["settings_store"]

    async def _get(self, url: str, size: int) -> Dict[str, Any]:
        if self._fetch is not None:
            return await self._fetch(url, size)
        web = self.services.get("web")
        if web is None:
            return {"ok": False, "error": "Reading web pages isn't available."}
        return await web.fetch_raw(url, max_bytes=size)

    async def watches(self) -> List[Dict[str, Any]]:
        return list(await self.store.get(SETTING, []) or [])

    async def _save(self, rows: List[Dict[str, Any]]) -> None:
        await self.store.set(SETTING, rows[:MOST], actor="owner")
        from ..core.events import bus

        bus.publish("price_watch.changed", {"count": len(rows)}, source="price_watch")

    async def allowed(self, url: str) -> bool:
        """Whether the shop's robots.txt lets an automated reader look at this page."""
        parts = urlparse(url)
        host = f"{parts.scheme}://{parts.netloc}"
        cached = self._robots.get(host)
        if cached is None or self._clock() - cached[0] > ROBOTS_FOR_S:
            got = await self._get(host + "/robots.txt", 300_000)
            parser: Optional[RobotFileParser] = None
            if got.get("ok"):
                parser = RobotFileParser()
                parser.parse((got.get("text") or "").splitlines())
            cached = (self._clock(), parser)
            self._robots[host] = cached
        parser = cached[1]
        return True if parser is None else parser.can_fetch(AGENT, url)

    async def read(self, url: str) -> Dict[str, Any]:
        """{"price", "currency", "name"} now, or {"problem"} saying plainly why not."""
        if not await self.allowed(url):
            return {"problem": "That shop asks automated readers not to check its product pages, so I can't watch it."}
        got = await self._get(url, 3_000_000)
        if not got.get("ok"):
            return {"problem": f"The page couldn't be read ({str(got.get('error') or 'no answer')[:120]})."}
        found = price_from_html(got.get("text") or "")
        if found is None:
            return {"problem": "That page doesn't publish its price in a way I can read (no product price data on it)."}
        return found

    async def add(self, url: str, below: Optional[float] = None, name: str = "") -> Dict[str, Any]:
        url = (url or "").strip()
        if not re.match(r"https?://[^\s/]+\.[^\s/]+", url):
            raise ValueError("Give me the product's link (starting with https://).")
        rows = await self.watches()
        if len(rows) >= MOST and not any(r["url"] == url for r in rows):
            raise ValueError(f"I'm already watching {MOST} prices: stop one first.")
        found = await self.read(url)
        if "problem" in found:
            raise ValueError(found["problem"])
        now = self._clock()
        old = next((r for r in rows if r["url"] == url), None)
        row = {"id": (old or {}).get("id") or uuid.uuid4().hex[:8], "url": url,
               "name": (name or found["name"] or urlparse(url).netloc)[:120], "below": below,
               "currency": found["currency"], "price": found["price"],
               "first": (old or {}).get("first", found["price"]),
               "lowest": min(found["price"], (old or {}).get("lowest", found["price"])),
               "history": ((old or {}).get("history", []) + [[now, found["price"]]])[-HISTORY:],
               "checked_at": now, "told": (old or {}).get("told", ""), "problem": ""}
        await self._save([row] + [r for r in rows if r["url"] != url])
        return row

    @staticmethod
    def find(rows: List[Dict[str, Any]], which: str) -> Optional[Dict[str, Any]]:
        said = re.sub(r"^(?:the|my)\s+", "", (which or "").strip().lower())
        for row in rows:
            if said and (said == row["id"] or said == row["url"].lower()):
                return row
        for row in rows:
            name = row["name"].lower()
            if said and (said in name or any(len(w) > 3 and w in name for w in said.split())):
                return row
        return None

    async def remove(self, which: str) -> Optional[Dict[str, Any]]:
        rows = await self.watches()
        found = self.find(rows, which)
        if found is not None:
            await self._save([r for r in rows if r is not found])
        return found

    async def check(self, row: Dict[str, Any]) -> Optional[str]:
        """Looks again; the notification's words when it's news (and the row is updated in place)."""
        found = await self.read(row["url"])
        row["checked_at"] = self._clock()
        if "problem" in found:
            row["problem"] = found["problem"]
            return None
        before, now = row.get("price"), found["price"]
        row.update(price=now, problem="", lowest=min(now, row.get("lowest") or now),
                   history=(row.get("history", []) + [[self._clock(), now]])[-HISTORY:])
        if row.get("below") is not None:
            if now <= float(row["below"]):
                if row.get("told") != "target":
                    row["told"] = "target"
                    return (f"{row['name']} is {money(now, row['currency'])} now, at or under your "
                            f"{money(float(row['below']), row['currency'])}.")
                return None
            if row.get("told") == "target":
                row["told"] = ""                     # it went back up: say it again the next time it's there
            return None
        if before and now <= before * (1 - DROP_SHARE):
            return f"{row['name']} dropped to {money(now, row['currency'])} (it was {money(before, row['currency'])})."
        return None

    async def check_due(self, everything: bool = False) -> List[str]:
        rows = await self.watches()
        said: List[str] = []
        for row in rows:
            if everything or self._clock() - (row.get("checked_at") or 0) >= CHECK_EVERY_S:
                try:
                    news = await self.check(row)
                except Exception:
                    logger.debug("price check failed for %s", row.get("url"), exc_info=True)
                    continue
                if news:
                    said.append(news)
                    await self._tell(news)
        if rows:
            # Merged by id with what's kept now, so a watch added or stopped meanwhile stays that way.
            checked = {r["id"]: r for r in rows}
            now = [checked.get(r["id"], r) for r in await self.watches()]
            await self.store.set(SETTING, now, actor="jarvis")
        return said

    async def _tell(self, news: str) -> None:
        notes = self.services.get("notifications")
        if notes is None:
            return
        try:
            await notes.create("💲 " + news, "Say “what prices am I watching?” for the link.", priority="high",
                               source="price_watch", say=news)
        except Exception:
            logger.debug("couldn't tell about a price", exc_info=True)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await self._sleep(120)
        while True:
            try:
                await self.check_due()
            except Exception:
                logger.debug("price checks failed", exc_info=True)
            await self._sleep(LOOP_S)
