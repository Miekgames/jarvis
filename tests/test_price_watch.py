"""Price tracker (3.0, the owner's list 42). Pretend pages only: no shop is ever fetched."""
from __future__ import annotations

import json

import pytest

from backend.ai.tools.price_watch_tools import price_said
from backend.services.price_watch import PriceWatch, money, price_from_html, target_from, to_number

PAGE = "https://shop.example/p/headphones"


def _ld(product):
    return f'<html><head><script type="application/ld+json">{json.dumps(product)}</script></head></html>'


HEADPHONES = _ld({"@context": "https://schema.org", "@type": "Product", "name": "Quiet Headphones 5",
                  "offers": {"@type": "Offer", "price": "329.99", "priceCurrency": "USD"}})


class Shop:
    def __init__(self, pages, robots=""):
        self.pages, self.robots, self.asked = dict(pages), robots, []

    async def __call__(self, url, size):
        self.asked.append(url)
        if url.endswith("/robots.txt"):
            return {"ok": bool(self.robots), "text": self.robots, "error": "404"}
        page = self.pages.get(url)
        return {"ok": True, "text": page} if page is not None else {"ok": False, "error": "HTTPError: 404"}


def test_reading_prices():
    assert price_from_html(HEADPHONES) == {"price": 329.99, "currency": "USD", "name": "Quiet Headphones 5"}
    graph = _ld({"@graph": [{"@type": "WebPage"}, {"@type": ["Product"], "name": "Lamp",
                                                  "offers": [{"@type": "AggregateOffer", "lowPrice": 19, "priceCurrency": "gbp"}]}]})
    assert price_from_html(graph) == {"price": 19.0, "currency": "GBP", "name": "Lamp"}
    tags = ('<meta property="og:title" content="Desk Fan"><meta property="product:price:amount" content="1.299,00">'
            '<meta property="product:price:currency" content="EUR">')
    assert price_from_html(tags) == {"price": 1299.0, "currency": "EUR", "name": "Desk Fan"}
    assert price_from_html('<title>Mug</title><span itemprop="price" content="12.50">$12.50</span>')["price"] == 12.5
    assert price_from_html("<html><p>Call us for a price</p></html>") is None
    assert to_number("$1,299.99") == 1299.99 and to_number("12,50") == 12.5 and to_number("free") is None
    assert target_from(" under $250") == 250 and target_from("drops below £39.99") == 39.99 and target_from("soon") is None
    assert money(1299.5, "USD") == "$1,299.50" and money(40, "SEK") == "40.00 SEK"


def test_said_instantly():
    assert price_said(f"watch the price of {PAGE}") == ("watch_price", {"url": PAGE})
    assert price_said(f"tell me when {PAGE} is under $250.") == ("watch_price", {"url": PAGE, "below": 250})
    assert price_said("what prices am I watching?") == ("price_watches", {"check": False})
    assert price_said("check my prices now") == ("price_watches", {"check": True})
    assert price_said("stop watching the price of the headphones") == ("price_watches", {"stop": "the headphones"})
    assert price_said("watch the price") is None and price_said("what's the price of gold") is None


async def test_watching_and_a_drop_to_the_target(settings_store):
    told = []

    class Notes:
        async def create(self, title, body="", **kw):
            told.append(title)

    shop = Shop({PAGE: HEADPHONES})
    clock = [1_000_000.0]
    watch = PriceWatch({"settings_store": settings_store, "notifications": Notes()}, fetch=shop, clock=lambda: clock[0])
    row = await watch.add(PAGE, below=250)
    assert row["price"] == 329.99 and row["name"] == "Quiet Headphones 5"
    assert await watch.check_due() == [], "not due yet: twice a day"
    clock[0] += 13 * 3600
    shop.pages[PAGE] = HEADPHONES.replace("329.99", "249.00")
    news = await watch.check_due()
    assert news == ["Quiet Headphones 5 is $249.00 now, at or under your $250.00."]
    assert told == ["💲 Quiet Headphones 5 is $249.00 now, at or under your $250.00."]
    clock[0] += 13 * 3600
    assert await watch.check_due() == [], "said once, not twice a day while it stays there"
    kept = (await watch.watches())[0]
    assert kept["lowest"] == 249.0 and len(kept["history"]) == 3


async def test_no_target_means_a_five_percent_drop(settings_store):
    shop = Shop({PAGE: HEADPHONES})
    watch = PriceWatch({"settings_store": settings_store}, fetch=shop)
    await watch.add(PAGE)
    shop.pages[PAGE] = HEADPHONES.replace("329.99", "320.00")
    assert await watch.check_due(everything=True) == []
    shop.pages[PAGE] = HEADPHONES.replace("329.99", "299.00")
    assert await watch.check_due(everything=True) == ["Quiet Headphones 5 dropped to $299.00 (it was $320.00)."]


async def test_a_shop_that_says_no_and_a_page_without_a_price(settings_store):
    shop = Shop({PAGE: HEADPHONES, "https://shop.example/plain": "<p>no data</p>"},
                robots="User-agent: *\nDisallow: /p/\n")
    watch = PriceWatch({"settings_store": settings_store}, fetch=shop)
    with pytest.raises(ValueError, match="asks automated readers"):
        await watch.add(PAGE)
    assert PAGE not in shop.asked, "its page isn't read at all"
    with pytest.raises(ValueError, match="doesn't publish its price"):
        await watch.add("https://shop.example/plain")
    with pytest.raises(ValueError, match="link"):
        await watch.add("the headphones")


async def test_the_tools(settings_store):
    from backend.ai.tools import price_watch_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    watch = PriceWatch({"settings_store": settings_store}, fetch=Shop({PAGE: HEADPHONES}))
    registry = ToolRegistry(ToolContext(price_watch=watch))
    price_watch_tools.register(registry)
    added = await registry.get("watch_price").handler(registry.context, url=PAGE, below=250)
    assert added.ok and added.message == ("Watching Quiet Headphones 5: $329.99 now. I'll tell you when it's $250.00 "
                                          "or less. I look twice a day.")
    listed = await registry.get("price_watches").handler(registry.context)
    assert "- Quiet Headphones 5: $329.99, telling you at $250.00" in listed.message
    assert listed.meta["links"] == [{"label": "Quiet Headphones 5", "url": PAGE}]
    stopped = await registry.get("price_watches").handler(registry.context, stop="the headphones")
    assert stopped.ok and await watch.watches() == []
