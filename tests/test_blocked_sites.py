"""Sites JARVIS may not contact (2.0 security: network access permissions).

The owner blocks a site ("block example.com"): it's refused everywhere JARVIS touches the web --
pages read, search results, its own browser -- and the Security Guardian refuses any tool handed
its address, an automation's web request included. Unblocking asks first.
"""
from __future__ import annotations

import pytest

from backend.security import rules
from backend.services import web_safety


@pytest.fixture(autouse=True)
def no_sites():
    web_safety.set_own_sites([])
    yield
    web_safety.set_own_sites([])


class Asker:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


# ----------------------------------------------------------------------
# the list
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said, site", [
    ("example.com", "example.com"),
    ("https://www.Example.com/some/page?x=1", "example.com"),
    ("“news.example.org”.", "news.example.org"),
    ("http://sub.domain.co.uk:8080/", "sub.domain.co.uk"),
    ("example", ""),
    ("not a site", ""),
    ("", ""),
    ("123 Main St.", ""),
])
def test_a_site_s_name(said, site):
    assert web_safety.site_of(said) == site


def test_a_blocked_site_and_its_subdomains_are_refused():
    assert web_safety.set_own_sites(["Example.com", "www.tracker.io", "nonsense"]) == ["example.com", "tracker.io"]
    assert web_safety.blocked_by_owner("example.com") == "example.com"
    assert web_safety.blocked_by_owner("www.example.com") == "example.com"
    assert web_safety.blocked_by_owner("cdn.tracker.io") == "tracker.io"
    assert web_safety.blocked_by_owner("notexample.com") == ""
    assert web_safety.blocked_url("https://shop.example.com/cart").startswith(web_safety.OWN_BLOCK)
    assert web_safety.blocked_url("https://example.net/") == ""


def test_search_results_leave_out_blocked_sites():
    web_safety.set_own_sites(["example.com"])
    kept = web_safety.safe_results([{"title": "a", "url": "https://example.com/a", "snippet": ""},
                                    {"title": "b", "url": "https://example.org/b", "snippet": ""}])
    assert [r["url"] for r in kept] == ["https://example.org/b"]


async def test_a_blocked_page_is_never_fetched(monkeypatch):
    from backend.services.web import WebService

    web = WebService()

    def no_network():
        raise AssertionError("a blocked site must not be contacted")

    monkeypatch.setattr(web, "_http", no_network)
    web_safety.set_own_sites(["example.com"])
    result = await web.fetch("https://news.example.com/story")
    assert result["ok"] is False and result["blocked"] and "a site you blocked (example.com)" in result["error"]
    raw = await web.fetch_raw("https://example.com/readme.md")
    assert raw["ok"] is False and raw["blocked"]


# ----------------------------------------------------------------------
# the Guardian
# ----------------------------------------------------------------------
@pytest.mark.parametrize("arguments, blocked", [
    ({"url": "https://example.com/x"}, True),
    ({"url": "example.com"}, True),
    ({"urls": ["https://ok.example.org", "https://www.example.com/y"]}, True),
    ({"request": {"endpoint": "https://api.example.com/v1"}}, True),
    ({"target": "https://example.com/page"}, True),                # a value that is a link
    ({"text": "https://example.com/page"}, False),                 # a link written in a message
    ({"target": "https://example.com is a site"}, False),          # words that mention one
    ({"text": "I read about example.com today"}, False),
    ({"url": "https://example.org/x"}, False),
    ({"page": "2", "site": "github"}, False),
])
def test_the_guardian_refuses_tools_handed_a_blocked_site(arguments, blocked):
    web_safety.set_own_sites(["example.com"])
    verdict = rules.check("read_webpage", arguments, "web.fetch", "low")
    assert (verdict.action == rules.BLOCK) is blocked
    if blocked:
        assert verdict.rule == "sites" and "unblock example.com" in verdict.why


async def test_an_automation_cant_send_to_a_blocked_site(db, settings_store, notifications, audit, monkeypatch):
    import httpx

    from backend.automations.actions import ActionRunner
    from backend.security.guardian import Guardian

    sent = []

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def request(self, method, url, json=None, headers=None):
            sent.append(url)
            return httpx.Response(200, text="ok")

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    guardian = Guardian(db, settings_store, notifications, audit, None)
    await guardian.boot()
    web_safety.set_own_sites(["example.com"])
    runner = ActionRunner({"guardian": guardian, "audit": audit})
    out = await runner.run({"kind": "webhook", "url": "https://hooks.example.com/in", "body": {}})
    assert out["status"] == "error" and "blocked JARVIS from contacting example.com" in out["message"] and sent == []
    out = await runner.run({"kind": "webhook", "url": "https://hooks.example.org/in", "body": {}})
    assert out["status"] == "ok" and sent == ["https://hooks.example.org/in"]


# ----------------------------------------------------------------------
# the tools and phrases
# ----------------------------------------------------------------------
@pytest.fixture
def tools(registry, settings_store, audit):
    from backend.ai.tools import site_tools

    registry.context._services.update({"settings_store": settings_store, "audit": audit})
    site_tools.register(registry)
    return registry


async def test_blocking_and_unblocking(tools, settings_store, db):
    done = await tools.dispatch("block_site", {"site": "https://www.Example.com/page"})
    assert done.ok and "Blocked example.com" in done.message
    assert (await settings_store.get(web_safety.SITES_SETTING)) == {"sites": ["example.com"]}
    assert web_safety.blocked_by_owner("a.example.com") == "example.com"
    again = await tools.dispatch("block_site", {"site": "example.com"})
    assert again.ok and "already blocked" in again.message
    assert not (await tools.dispatch("block_site", {"site": "nonsense"})).ok
    listed = await tools.dispatch("blocked_sites", {})
    assert listed.ok and "example.com" in listed.message

    no = Asker(False)
    tools.context._services["confirmations"] = no
    refused = await tools.dispatch("unblock_site", {"site": "example.com"})
    assert not refused.ok and no.asked and "contact example.com again" in no.asked[0]["summary"]
    assert web_safety.own_sites() == ["example.com"]
    tools.context._services["confirmations"] = Asker(True)
    done = await tools.dispatch("unblock_site", {"site": "example.com"})
    assert done.ok and web_safety.own_sites() == []
    assert (await settings_store.get(web_safety.SITES_SETTING)) == {"sites": []}
    missing = await tools.dispatch("unblock_site", {"site": "example.com"})
    assert not missing.ok and "isn't on your blocked list" in missing.message
    events = [r["event"] for r in await db.fetch_all("SELECT event FROM audit_log WHERE event LIKE 'network.%' "
                                                     "ORDER BY ts")]
    assert events == ["network.site_blocked", "network.site_unblocked"]


async def test_unblocking_says_when_the_filter_still_blocks_it(tools):
    web_safety.set_own_sites(["casino-example.com"])
    web_safety.set_enabled(["adult", "gambling"])
    try:
        tools.context._services["confirmations"] = Asker(True)
        done = await tools.dispatch("unblock_site", {"site": "casino-example.com"})
        assert done.ok and "content filter still blocks it" in done.message
    finally:
        web_safety.set_enabled(web_safety.DEFAULT_ON)


@pytest.mark.parametrize("said, expected", [
    ("block example.com", ("block_site", {"site": "example.com"})),
    ("never let JARVIS visit example.com again", ("block_site", {"site": "example.com"})),
    ("stop jarvis contacting tracker.io", ("block_site", {"site": "tracker.io"})),
    ("unblock example.com", ("unblock_site", {"site": "example.com"})),
    ("allow example.com again", ("unblock_site", {"site": "example.com"})),
    ("which sites have I blocked?", ("blocked_sites", {})),
    ("what sites can’t you visit", ("blocked_sites", {})),
    ("block setup.exe", None),
    ("block my calendar for an hour", None),
    ("open example.com", None),
])
def test_the_phrases(said, expected):
    from backend.ai.tools.site_tools import site_said

    assert site_said(said) == expected


def test_agents_never_change_the_list():
    from backend.intelligence.agents import NEVER_TOOLS

    assert {"block_site", "unblock_site"} <= NEVER_TOOLS


# ----------------------------------------------------------------------
# the routes and the report
# ----------------------------------------------------------------------
def test_the_routes(monkeypatch, settings_store, audit):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import security_routes
    from backend.api.deps import current_user

    services = {"settings_store": settings_store, "audit": audit}
    monkeypatch.setattr(security_routes.container, "get", lambda name, default=None: services.get(name, default))
    app = FastAPI()
    app.include_router(security_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)

    assert client.get("/api/security/sites").json() == {"sites": []}
    assert client.post("/api/security/sites", json={"site": "not a site"}).status_code == 400
    done = client.post("/api/security/sites", json={"site": "https://www.example.com/x"}).json()
    assert done == {"site": "example.com", "sites": ["example.com"]}
    assert client.post("/api/security/sites/unblock", json={"site": "example.org"}).status_code == 404
    gone = client.post("/api/security/sites/unblock", json={"site": "example.com"}).json()
    assert gone["sites"] == [] and gone["still_filtered"] == ""


async def test_the_report_and_its_history(db, audit, settings_store):
    from backend.security.permission_report import PermissionReport, describe_change, text

    web_safety.set_own_sites(["example.com"])
    report = await PermissionReport({"settings_store": settings_store, "audit": audit, "db": db}).build()
    assert "Sites JARVIS may not contact (you blocked them): example.com." in text(report)
    assert describe_change("network.site_blocked", "example.com", {}) == "example.com blocked: JARVIS may not contact it"
