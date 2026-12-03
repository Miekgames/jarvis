"""JARVIS's content filter and clean search queries.

Real case (2026-11-30): "look at best buy pcs, find the best ones, the budget is
2,000. once you are done email the results to <owner's email>" went to the
search engine whole -- email address and all -- and a nudifier site came back,
was read, and was named in the reply.
"""
import asyncio
import sys
import types

import pytest

from backend.services.web import FILTERED, WebService
from backend.services.web_safety import (HOST_PATTERN, blocked_host, blocked_text, blocked_url, clean_query,
                                         safe_results)

INCIDENT = ("look at best buy pcs, find the best ones, the budget is 2,000. once you are done "
            "email the results to sam.example@example.com")


def run(coro):
    # A loop that stays set: Python 3.9's asyncio.Lock() made at import wants one.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(asyncio.new_event_loop())


# -- the filter ---------------------------------------------------------------------------
@pytest.mark.parametrize("host", ["freenudifier.com", "www.freenudifier.com", "undress.app", "clothoff.io",
                                  "deepnude.to", "pornhub.com", "www.xvideos.com", "sex-videos.net",
                                  "hentaihaven.xxx", "nudes.example", "onlyfans.com"])
def test_adult_and_nudify_sites_are_blocked(host):
    assert blocked_host(host)
    assert blocked_url("https://" + host + "/some/page")
    assert HOST_PATTERN.search("https://" + host + "/x")


@pytest.mark.parametrize("host", ["www.sussex.ac.uk", "essex.gov.uk", "middlesex.edu", "bestbuy.com",
                                  "stores.bestbuy.com", "en.wikipedia.org", "expressvpn.com", "pc-sexton.com",
                                  "unsexy.com", "github.com", "news.ycombinator.com"])
def test_ordinary_sites_are_not(host):
    assert not blocked_host(host)
    assert not blocked_url("https://" + host + "/")
    assert not HOST_PATTERN.search("https://" + host + "/")


def test_a_blocked_word_in_the_path_alone_is_not_a_blocked_site():
    assert not blocked_url("https://www.bbc.com/news/porn-age-checks-law")
    assert not HOST_PATTERN.search("https://www.bbc.com/news/porn-age-checks-law")


def test_titles_and_descriptions():
    assert blocked_text("Free Nudifier - Undress AI")
    assert blocked_text("", "Remove clothes from any photo with AI")
    assert blocked_text("Best clothes remover app 2026")
    assert not blocked_text("How to remove clothing stains")
    assert not blocked_text("Undressing the myths of PC building")
    assert not blocked_text("Best gaming PCs under $2,000")


def test_search_results_are_filtered():
    results = [
        {"title": "Gaming PCs - Best Buy", "url": "https://www.bestbuy.com/site/gaming-pcs", "snippet": "Shop desktops"},
        {"title": "Free Nudifier", "url": "https://freenudifier.com/", "snippet": "image processing tool"},
        {"title": "Some blog", "url": "https://example.com/x", "snippet": "the best undress AI app"},
        {"title": "PC buying guide", "url": "https://example.org/guide", "snippet": "What to buy for $2,000"},
    ]
    assert [r["url"] for r in safe_results(results)] == ["https://www.bestbuy.com/site/gaming-pcs",
                                                           "https://example.org/guide"]


# -- what reaches a search engine ------------------------------------------------------------
def test_the_incident_query_loses_the_email_and_the_instruction():
    query = clean_query(INCIDENT)
    assert "@" not in query and "example.com" not in query and "email" not in query
    assert "best buy pcs" in query and "2,000" in query


@pytest.mark.parametrize("said,kept", [
    ("best laptop under 1000 and text it to 412-555-0143", "best laptop under 1000"),
    ("weather in Chicago", "weather in Chicago"),
    ("2,000 dollars in euros", "2,000 dollars in euros"),
    ("who won the 2024 world series", "who won the 2024 world series"),
])
def test_queries(said, kept):
    assert clean_query(said) == kept


def test_live_lookup_query_has_no_email():
    from backend.services.live_lookup import search_query

    query = search_query(INCIDENT)
    assert "example.com" not in query and "sam" not in query and "@" not in query
    assert "best buy" in query.lower()


# -- the web service itself ----------------------------------------------------------------
class _FakeEngine:
    calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def text(self, query, **kwargs):
        self.calls.append(("text", query, kwargs))
        return [{"title": "Free Nudifier", "href": "https://freenudifier.com/", "body": "Free Nudifier"},
                {"title": "Gaming PCs", "href": "https://www.bestbuy.com/site/gaming-pcs", "body": "Desktops"}]

    def news(self, query, **kwargs):
        self.calls.append(("news", query, kwargs))
        return [{"title": "Nudify apps sued", "url": "https://undress.app/news", "body": "x"},
                {"title": "PC prices fall", "url": "https://www.theverge.com/pc", "body": "y"}]


@pytest.fixture
def fake_engine(monkeypatch):
    _FakeEngine.calls = []
    module = types.ModuleType("ddgs")
    module.DDGS = _FakeEngine
    monkeypatch.setitem(sys.modules, "ddgs", module)
    return _FakeEngine


def test_search_asks_for_strict_safe_search_and_filters(fake_engine):
    results = run(WebService().search(INCIDENT))
    kind, query, kwargs = fake_engine.calls[0]
    assert kind == "text" and kwargs["safesearch"] == "on"
    assert "example.com" not in query and "@" not in query
    assert [r["url"] for r in results] == ["https://www.bestbuy.com/site/gaming-pcs"]


def test_news_too(fake_engine):
    results = run(WebService().news("pc prices, then email it to sam.example@example.com"))
    kind, query, kwargs = fake_engine.calls[0]
    assert kind == "news" and kwargs["safesearch"] == "on" and "example.com" not in query
    assert [r["url"] for r in results] == ["https://www.theverge.com/pc"]


class _Response:
    def __init__(self, url, html):
        self.url = url
        self.text = html
        self.content = html.encode()
        self.headers = {"content-type": "text/html"}

    def raise_for_status(self):
        pass


class _Http:
    def __init__(self, response):
        self.response = response
        self.asked = []

    async def get(self, url):
        self.asked.append(url)
        return self.response


def test_a_blocked_page_is_never_fetched():
    service = WebService()
    service._client = _Http(_Response("https://freenudifier.com/", "<title>x</title>"))
    result = run(service.fetch("https://freenudifier.com/"))
    assert result["ok"] is False and result["error"] == FILTERED and result.get("blocked")
    assert service._client.asked == []
    assert run(service.fetch_raw("https://freenudifier.com/a.txt"))["error"] == FILTERED


def test_a_redirect_to_a_blocked_site_is_refused():
    service = WebService()
    service._client = _Http(_Response("https://clothoff.io/", "<title>Hi</title><p>text</p>"))
    result = run(service.fetch("https://short.example/abc"))
    assert result["ok"] is False and result["error"] == FILTERED


def test_a_page_whose_title_gives_it_away_is_refused():
    service = WebService()
    service._client = _Http(_Response("https://example.net/tool", "<title>Free Nudifier - Undress AI</title><p>x</p>"))
    assert run(service.fetch("https://example.net/tool"))["error"] == FILTERED


def test_an_ordinary_page_still_reads():
    service = WebService()
    service._client = _Http(_Response("https://example.org/guide", "<title>PC guide</title><p>Buy a good PSU.</p>"))
    result = run(service.fetch("https://example.org/guide"))
    assert result["ok"] and "PSU" in result["text"]


# -- JARVIS's own browser ------------------------------------------------------------------
def test_own_browser_search_is_safe_search():
    from backend.integrations.own_browser import search_url

    assert "kp=1" in search_url("gaming pc")


class _Route:
    def __init__(self, url):
        self.request = types.SimpleNamespace(url=url)
        self.done = None

    def abort(self, reason=""):
        self.done = "abort"

    def continue_(self):
        self.done = "continue"


def test_own_browser_refuses_blocked_sites():
    from backend.integrations.own_browser import _refuse_blocked

    blocked, fine = _Route("https://freenudifier.com/"), _Route("https://www.bestbuy.com/")
    _refuse_blocked(blocked)
    _refuse_blocked(fine)
    assert blocked.done == "abort" and fine.done == "continue"


def test_browser_open_refuses_a_blocked_address():
    from backend.ai.tools import build_registry

    class _Browser:
        is_open = False

        def available(self):
            return {"ok": True}

        async def open(self, url):
            raise AssertionError("must not open")

    registry = build_registry({"own_browser": _Browser()})
    result = run(registry.get("browser_open").handler(registry.context, address="freenudifier.com"))
    assert not result.ok and FILTERED in result.message
    result = run(registry.get("browser_open").handler(registry.context, address="https://www.pornhub.com/"))
    assert not result.ok and FILTERED in result.message


# -- categories: the owner asked for guns and "other inappropriate things" too -----------
@pytest.fixture
def categories():
    from backend.services import web_safety

    before = web_safety.enabled()
    web_safety.set_enabled(web_safety.LEVELS["standard"])
    yield web_safety
    web_safety.set_enabled(before)


def test_weapons_and_gore_are_blocked_at_standard(categories):
    assert categories.enabled() == ["adult", "weapons", "gore"]
    for url in ("https://www.gunbroker.com/x", "https://guns.com/", "https://www.ammoseek.com/", "https://bestgore.fun/"):
        assert blocked_url(url), url
    assert blocked_text("Cheap handguns for sale - free shipping")
    assert blocked_text("How to make a pipe bomb")
    assert blocked_text("Real death videos uncensored")


def test_ordinary_things_with_weapon_words_are_not(categories):
    for url in ("https://www.hammockuniverse.com/", "https://gun.io/", "https://www.topgunmaverick.com/",
                "https://en.wikipedia.org/wiki/Gun_law"):
        assert not blocked_url(url), url
    for text in ("Best glue gun for crafts", "Best guns in Warzone season 3", "Senate debates new gun law",
                 "Top Gun: Maverick review", "Al Gore speaks on climate"):
        assert not blocked_text(text), text


def test_gambling_is_off_until_turned_on(categories):
    # Sports questions read odds pages.
    assert not blocked_url("https://sportsbook.draftkings.com/")
    categories.set_enabled(categories.enabled() + ["gambling"])
    assert blocked_url("https://sportsbook.draftkings.com/")
    assert HOST_PATTERN.search("https://sportsbook.draftkings.com/")


def test_adult_always_stays_on(categories):
    assert categories.set_enabled([]) == ["adult"]
    assert blocked_url("https://freenudifier.com/")
    assert not blocked_url("https://www.gunbroker.com/")


def test_saying_so_changes_the_filter(categories):
    from backend.ai.tools import build_registry

    saved = {}

    class _Store:
        async def set(self, key, value):
            saved[key] = value

    registry = build_registry({"settings_store": _Store()})
    shown = run(registry.get("content_filter").handler(registry.context))
    assert shown.ok and "weapons" in shown.message and "Not blocked: gambling" in shown.message
    on = run(registry.get("content_filter").handler(registry.context, turn_on="gambling sites"))
    assert on.ok and saved["web_filter"]["on"] == ["adult", "weapons", "gore", "gambling"]
    off = run(registry.get("content_filter_off").handler(registry.context, category="guns"))
    assert off.ok and saved["web_filter"]["on"] == ["adult", "gore", "gambling"]
    refused = run(registry.get("content_filter_off").handler(registry.context, category="porn"))
    assert not refused.ok and "always stays on" in refused.message
    assert categories.enabled() == ["adult", "gore", "gambling"]


def test_turning_a_category_off_asks_first():
    from backend.ai.tools import build_registry

    tool = build_registry({}).get("content_filter_off")
    assert tool.risk == "high" and "Stop filtering weapons" in tool.confirm_summary({"category": "weapons"})


# -- intensity: light / standard / strict --------------------------------------------------------
def test_levels(categories):
    assert categories.level() == "standard"                      # the owner's own setting
    categories.set_enabled(categories.LEVELS["light"])
    assert categories.level() == "light" and blocked_url("https://freenudifier.com/")
    assert not blocked_url("https://www.gunbroker.com/")
    categories.set_enabled(categories.LEVELS["strict"])
    assert blocked_url("https://sportsbook.draftkings.com/")
    assert categories.level_named("make the filter strict") == "strict"
    assert categories.level_named("turn it down to light") == "light"


def test_stricter_is_free_and_looser_asks(categories):
    from backend.ai.tools import build_registry

    saved = {}

    class _Store:
        async def set(self, key, value):
            saved[key] = value

    registry = build_registry({"settings_store": _Store()})
    tool = registry.get("content_filter")
    assert tool.risk_for(registry.context, {"level": "strict"}) == "low"
    assert tool.risk_for(registry.context, {"level": "light"}) == "high"
    done = run(tool.handler(registry.context, level="strict"))
    assert done.ok and saved["web_filter"]["level"] == "strict" and "Strict" in done.message
    assert tool.risk_for(registry.context, {"level": "standard"}) == "high"


def test_the_public_edition_starts_light_until_the_owner_picks():
    from backend.services import web_safety

    assert set(web_safety.DEFAULT_ON) == set(web_safety.LEVELS["light"])
