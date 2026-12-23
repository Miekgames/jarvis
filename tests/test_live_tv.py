"""v3 idea 51: live TV (services/live_tv.py, ai/tools/live_tv_tools.py, api/tv_routes.py, TvCard.tsx). A pretend
browser and a pretend TMDB: nothing here opens a page or looks anything up."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.services import live_tv as lt

ROOT = Path(__file__).resolve().parent.parent
KEY = "test-key-not-real-0123456789abcdef"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Store:
    def __init__(self):
        self.kept = {}

    def get_cached(self, name, default=None):
        return self.kept.get(name, default)

    async def get(self, name, default=None):
        return self.kept.get(name, default)

    async def set(self, name, value, actor=""):
        self.kept[name] = value


SPIDER = {"results": [
    {"media_type": "movie", "id": 557, "title": "Spider-Man", "release_date": "2002-05-01"},
    {"media_type": "movie", "id": 315635, "title": "Spider-Man: Homecoming", "release_date": "2017-07-05"},
    {"media_type": "movie", "id": 9999, "title": "Spider-Man", "release_date": "2030-01-01"},
]}
PROVIDERS = {"results": {"US": {"flatrate": [{"provider_name": "Disney Plus"}, {"provider_name": "Netflix"}],
                                "rent": [{"provider_name": "Apple TV"}], "buy": [{"provider_name": "Apple TV"}]}}}


def _tv(fetched=None, fail_open=False):
    opened, asked = [], []

    def opener(url):
        opened.append(url)
        return {"ok": not fail_open, "message": "no browser" if fail_open else "Opened."}

    async def fetch(url, options):
        asked.append((url, options))
        if url.endswith("/search/multi"):
            return fetched if fetched is not None else SPIDER
        return PROVIDERS

    return lt.LiveTv(_Store(), opener=opener, fetch=fetch), opened, asked


@pytest.mark.parametrize("said, channel", [
    ("the news", "abc"), ("NASA TV", "nasa"), ("nasa", "nasa"), ("sky news", "sky"), ("Bloomberg", "bloomberg"),
    ("youtube tv", "youtubetv"), ("pluto tv", "pluto"), ("the NBC News channel", "nbc"), ("lofi girl", "lofi"),
    ("Al Jazeera live", "aljazeera"),
])
def test_channels_are_found_by_what_people_call_them(said, channel):
    tv, *_ = _tv()
    assert _run(tv.find_channel(said))["id"] == channel


def test_a_channel_opens_its_own_live_page_and_says_what_happens():
    tv, opened, _asked = _tv()
    said = _run(tv.watch_channel("NASA"))
    assert opened == ["https://www.youtube.com/@NASA/live"]
    assert "If they aren't live right now, YouTube shows their channel instead." in said
    assert "sign-in" in _run(tv.watch_channel("youtube tv"))
    assert _run(tv.watch_channel("Pluto TV")) == "Opened Pluto TV in your browser."
    with pytest.raises(lt.LiveTvError, match="show my channels"):
        _run(tv.watch_channel("the shopping channel"))


def test_the_built_in_list_is_official_streams_only():
    for key, (name, url, kind, _words) in lt.CHANNELS.items():
        assert url.startswith("https://")
        host = url.split("/")[2]
        assert host in ("www.youtube.com", "pluto.tv", "tubitv.com", "tv.youtube.com"), key
        if host == "www.youtube.com":
            assert url.endswith("/live") and "/@" in url


def test_a_failed_open_is_said():
    tv, *_ = _tv(fail_open=True)
    with pytest.raises(lt.LiveTvError, match="no browser"):
        _run(tv.watch_channel("NASA"))


def test_the_owner_adds_and_removes_their_own_channels():
    tv, opened, _ = _tv()
    _run(tv.add_channel("Cooking", "https://www.youtube.com/@cooking/live"))
    assert _run(tv.find_channel("cooking"))["mine"] is True
    _run(tv.watch_channel("cooking"))
    assert opened == ["https://www.youtube.com/@cooking/live"]
    for name, url, why in [("", "https://a.example.com", "called"), ("Bad", "http://a.example.com", "https://"),
                           ("Bad", "javascript:alert(1)", "https://"), ("Bad", "https://a b.com", "https://"),
                           ("Cooking", "https://b.example.com", "already")]:
        with pytest.raises(lt.LiveTvError, match=why):
            _run(tv.add_channel(name, url))
    with pytest.raises(lt.LiveTvError, match="JARVIS's own list"):
        _run(tv.remove_channel("NASA"))
    assert _run(tv.remove_channel("Cooking"))["name"] == "Cooking"
    assert _run(tv.mine()) == []


def test_services_are_set_by_name():
    tv, *_ = _tv()
    assert _run(tv.set_services(["Netflix", "disney plus", "HBO", "amazon prime"])) == ["netflix", "disney", "max", "prime"]
    with pytest.raises(lt.LiveTvError, match="I don't know Crunchyroll"):
        _run(tv.set_services(["Crunchyroll"]))


@pytest.mark.parametrize("said, title, first", [
    ("spiderman 1", "spiderman", True), ("Spider-Man part 1", "Spider-Man", True), ("spider-man 2", "spider-man 2", False),
    ("“The Office”", "The Office", False), ("Rocky one", "Rocky", True),
])
def test_title_words(said, title, first):
    assert lt.title_words(said) == (title, first)


def test_without_a_key_it_says_it_cant_tell_and_offers_searches():
    tv, opened, asked = _tv()
    with pytest.raises(lt.LiveTvError, match="Which streaming services"):
        _run(tv.watch_title("spiderman 1"))
    _run(tv.set_services(["Netflix", "Disney+"]))
    done = _run(tv.watch_title("spiderman 1"))
    assert done["opened"] == "" and done["search"] == ["netflix", "disney"] and opened == [] and asked == []
    assert "I can't tell which of your services has spiderman" in done["message"]


def test_with_the_owners_key_it_opens_the_one_that_has_it():
    tv, opened, asked = _tv()
    _run(tv.set_services(["Netflix"]))
    _run(tv.set_key(KEY))
    assert _run(tv.has_key())
    done = _run(tv.watch_title("spiderman 1"))
    assert asked[0][1]["params"]["query"] == "spiderman"
    assert asked[1][0].endswith("/movie/557/watch/providers")                      # the 2002 one, not 2017 or 2030
    assert opened == ["https://www.netflix.com/search?q=Spider-Man"]
    assert done["message"].startswith("Spider-Man (2002) is on Netflix. Opened Netflix's search for it")
    assert "I can't press play on Netflix myself" in done["message"]


def test_a_service_without_a_search_address_opens_its_home_page_and_says_so():
    tv, opened, _ = _tv()
    _run(tv.set_services(["Disney+"]))
    _run(tv.set_key(KEY))
    done = _run(tv.watch_title("spiderman 1"))
    assert opened == ["https://www.disneyplus.com/"] and "search for Spider-Man there" in done["message"]


def test_not_on_theirs_it_says_where_it_is():
    tv, opened, _ = _tv()
    _run(tv.set_services(["Hulu"]))
    _run(tv.set_key(KEY))
    done = _run(tv.watch_title("spiderman 1"))
    assert opened == [] and done["message"] == ("Spider-Man (2002) isn't on your services. In US it streams on "
                                                "Disney+, Netflix. You can rent or buy it on Apple TV.")


def test_the_key_is_kept_sealed(monkeypatch):
    monkeypatch.setattr(lt, "protect", lambda v: "SEALED:" + v[::-1])
    monkeypatch.setattr(lt, "reveal", lambda v: v[7:][::-1] if str(v).startswith("SEALED:") else v)
    tv, *_ = _tv()
    _run(tv.set_key(KEY))
    assert KEY not in str(tv.store.kept) and _run(tv.has_key())
    with pytest.raises(lt.LiveTvError):
        _run(tv.set_key("not a key!"))
    _run(tv.set_key(""))
    assert not _run(tv.has_key())


def test_search_addresses():
    assert lt.search_address("prime", "The Office") == "https://www.primevideo.com/search?phrase=The+Office"
    assert lt.search_address("tubi", "The Office") == "https://tubitv.com/search/The%20Office"
    assert lt.search_address("max", "The Office") == "https://play.hbomax.com/"


def test_the_tools(monkeypatch):
    from backend.ai.tools import live_tv_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core import events

    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    tv, opened, _ = _tv()
    registry = ToolRegistry(ToolContext(live_tv=tv))
    live_tv_tools.register(registry)
    assert registry.get("watch_tv").permission == "apps.launch"
    assert registry.get("watch_title").permission == "apps.launch"
    done = _run(registry.get("watch_tv").handler(registry.context, channel="the news"))
    assert done.ok and opened == ["https://www.youtube.com/@ABCNews/live"]
    shown = _run(registry.get("tv_channels").handler(registry.context))
    assert shown.ok and ("tv.open", {}) in published and "NASA TV" in shown.message
    assert _run(registry.get("tv_services").handler(registry.context, services=["Netflix"])).ok
    film = _run(registry.get("watch_title").handler(registry.context, title="spiderman 1"))
    assert film.ok and ("tv.open", {"search": "spiderman"}) in published


def test_the_card_and_its_routes():
    card = (ROOT / "frontend/src/components/TvCard.tsx").read_text(encoding="utf-8")
    routes = (ROOT / "backend/api/tv_routes.py").read_text(encoding="utf-8")
    assert "'/tv/open'" in card and "'/tv/search'" in card and 'type="password"' in card
    assert routes.count("    _may_open()\n") == 2 and '"apps.launch"' in routes
    assert "tv_routes" in (ROOT / "backend/app.py").read_text(encoding="utf-8")
    assert "case 'tv.open':" in (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
