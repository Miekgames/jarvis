"""JARVIS's own browser, back in view: "open your browser" on its own, its section on the
Assist screen (open, go, back, close) and a window the owner closed themselves."""
from __future__ import annotations

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools.assist_phrases import assist_said
from backend.ai.tools.browser_tools import browser_said
from backend.integrations.own_browser import START_PAGE, OwnBrowser


class _Browser:
    """Stands in for the Chromium window: records what it was asked to do."""

    def __init__(self):
        self.is_open, self.url, self.opened, self.closed = False, "", [], 0

    def available(self):
        return {"ok": True}

    async def open(self, url):
        self.is_open, self.url = True, url
        self.opened.append(url)
        return {"url": url, "title": "A page", "text": "Hello", "fields": [], "buttons": [], "links": []}

    async def back(self):
        return {"url": self.url, "title": "Before", "text": "", "fields": [], "buttons": [], "links": []}

    async def close(self):
        self.is_open = False
        self.closed += 1

    async def status(self):
        return {"open": True, "url": self.url, "title": "A page"} if self.is_open else {"open": False}


# ----------------------------------------------------------------------
# saying it
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said", [
    "open your browser", "Open your browser.", "open up your browser", "start your browser", "launch your own browser",
    "open jarvis's browser", "open the jarvis browser", "can you open your browser", "fire up your web browser",
    "pull up your browser window", "Jarvis, open your browser please",
])
def test_open_your_browser_on_its_own(said):
    said = said.replace(" please", "")
    assert browser_said(said) == ("browser_open", {})


async def test_nothing_earlier_takes_it():
    assert await assist_said("open your browser", None) == ("browser_open", {})


@pytest.mark.parametrize("said, wanted", [
    ("open bbc.co.uk in your browser", ("browser_open", {"address": "bbc.co.uk"})),
    ("close your browser", ("browser_close", {})),
    ("open a browser", None),                      # could mean the owner's own: left to the rest
    ("open my browser", None),
    ("open youtube.com in chrome", ("chrome_open", None)),
])
def test_other_wordings_unchanged(said, wanted):
    got = browser_said(said)
    if wanted is None or wanted[1] is None:
        assert (got is None) if wanted is None else got[0] == wanted[0]
    else:
        assert got == wanted


async def test_show_me_your_browser_is_still_the_picture():
    found = await assist_said("show me your browser", None)
    assert found is not None and found[0] == "show_browser_page"


# ----------------------------------------------------------------------
# the tool
# ----------------------------------------------------------------------
async def test_no_address_opens_the_start_page():
    browser = _Browser()
    result = await build_registry({"own_browser": browser}).dispatch("browser_open", {})
    assert result.ok and browser.opened == [START_PAGE]
    assert "My browser is open" in result.message and "not your Chrome" in result.message
    assert START_PAGE.startswith("https://duckduckgo.com/") and "kp=1" in START_PAGE    # strict safe search


async def test_an_address_still_opens_it():
    browser = _Browser()
    result = await build_registry({"own_browser": browser}).dispatch("browser_open", {"address": "example.com"})
    assert result.ok and browser.opened == ["https://example.com"] and "A page" in result.message


async def test_not_an_address_still_says_so():
    browser = _Browser()
    result = await build_registry({"own_browser": browser}).dispatch("browser_open", {"address": "the moon"})
    assert not result.ok and browser.opened == [] and "isn't a web address" in result.message


async def test_a_filtered_site_isnt_opened():
    from backend.services.web_safety import blocked_url

    if not blocked_url("https://pornhub.com"):
        pytest.skip("this filter list doesn't hold it")
    browser = _Browser()
    result = await build_registry({"own_browser": browser}).dispatch("browser_open", {"address": "pornhub.com"})
    assert not result.ok and browser.opened == []


# ----------------------------------------------------------------------
# its state: a window the owner closed counts as closed
# ----------------------------------------------------------------------
class _Page:
    def __init__(self, url="https://example.com/", title="Example", closed=False):
        self.url, self._title, self._closed = url, title, closed

    def is_closed(self):
        return self._closed

    def title(self):
        return self._title


class _Context:
    def __init__(self, pages):
        self.pages, self.closed = pages, False

    def close(self):
        self.closed = True


def test_status_closed_when_never_opened(tmp_path):
    assert OwnBrowser(tmp_path)._status() == {"open": False}


def test_status_shows_the_page(tmp_path):
    browser = OwnBrowser(tmp_path)
    browser._context = _Context([_Page()])
    assert browser._status() == {"open": True, "url": "https://example.com/", "title": "Example"}
    assert browser.is_open


def test_a_window_closed_by_hand_counts_as_closed(tmp_path):
    browser = OwnBrowser(tmp_path)
    context = _Context([_Page(closed=True)])
    browser._context = context
    assert browser._status() == {"open": False}
    assert not browser.is_open and context.closed, "it lets go of the closed window, so the next open starts fresh"


async def test_status_without_a_window_doesnt_start_one(tmp_path):
    browser = OwnBrowser(tmp_path)
    assert await browser.status() == {"open": False}
    assert browser._pool is None and not browser.is_open


# ----------------------------------------------------------------------
# the routes the Assist screen uses
# ----------------------------------------------------------------------
class _Orchestrator:
    def __init__(self, registry):
        self.registry = registry


class _Permissions:
    def __init__(self, allowed):
        self.allowed_now = allowed

    def allowed(self, key):
        return self.allowed_now if key == "browser.own" else True

    def require(self, key):
        from backend.core.permissions import PermissionDenied

        if not self.allowed(key):
            raise PermissionDenied(key)


@pytest.fixture()
def client_for(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import assist_routes
    from backend.api.deps import current_user

    def make(services):
        monkeypatch.setattr(assist_routes.container, "get", lambda name, default=None: services.get(name, default))
        app = FastAPI()
        app.include_router(assist_routes.router, prefix="/api")
        app.dependency_overrides[current_user] = lambda: {"id": "owner"}
        return TestClient(app)

    return make


def test_routes_open_go_back_close(client_for):
    browser = _Browser()
    services = {"own_browser": browser, "permissions": _Permissions(True)}
    services["orchestrator"] = _Orchestrator(build_registry(services))
    client = client_for(services)

    state = client.get("/api/own-browser").json()
    assert state == {"available": True, "reason": "", "allowed": True, "open": False}

    opened = client.post("/api/own-browser/open", json={"go": ""}).json()
    assert opened["open"] and browser.opened == [START_PAGE] and "My browser is open" in opened["said"]

    went = client.post("/api/own-browser/open", json={"go": "  example.com "}).json()
    assert browser.opened[-1] == "https://example.com" and went["url"] == "https://example.com"

    client.post("/api/own-browser/open", json={"go": "flights to Denver"})
    assert browser.opened[-1].startswith("https://duckduckgo.com/?kp=1&q=flights+to+Denver")

    assert client.post("/api/own-browser/back").status_code == 200
    closed = client.post("/api/own-browser/close").json()
    assert closed["open"] is False and browser.closed == 1


def test_routes_say_when_its_switched_off(client_for):
    browser = _Browser()
    services = {"own_browser": browser, "permissions": _Permissions(False)}
    services["orchestrator"] = _Orchestrator(build_registry(services))
    client = client_for(services)
    assert client.get("/api/own-browser").json()["allowed"] is False
    refused = client.post("/api/own-browser/open", json={"go": "example.com"})
    assert refused.status_code == 400 and browser.opened == []


def test_routes_when_playwright_is_missing(client_for):
    class _Missing(_Browser):
        def available(self):
            return {"ok": False, "reason": "Playwright isn't installed."}

    client = client_for({"own_browser": _Missing()})
    assert client.get("/api/own-browser").json() == {"available": False, "reason": "Playwright isn't installed.",
                                                     "allowed": True, "open": False}


def test_routes_without_the_browser(client_for):
    assert client_for({}).get("/api/own-browser").status_code == 503
