"""Your pages (2.0 section 17: AI-generated application interfaces).

The model designs a page from words, but only from five fixed kinds of part, and the design
is checked before anything is kept -- it never writes code. Pages are encrypted at rest, can
be changed from their panel or by saying so, and deleting one asks first.
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from backend.ai.tools import custom_page_tools as cpt
from backend.ai.tools.assist_phrases import assist_said
from backend.security import vault as vault_module
from backend.security.vault import PREFIX, Vault, protected_positions
from backend.services import custom_pages
from backend.services.custom_pages import CustomPages, PageError, change, clean_spec, parse_design, view

WATER = {"title": "Water and sleep", "description": "Daily water, sleep hours",
         "parts": [{"kind": "counter", "label": "Water", "unit": "glasses", "goal": 8, "daily": True},
                   {"kind": "log", "label": "Sleep", "fields": [{"name": "Hours", "type": "number"},
                                                                {"name": "Notes", "type": "text"}]}]}


class Asker:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


def _model(*replies):
    """A stand-in for the orchestrator: gives back these replies in turn, and keeps the prompts."""
    said = list(replies)
    asked = []

    async def ask(prompt, system="", purpose="", temperature=None, **_):
        asked.append({"prompt": prompt, "system": system, "purpose": purpose})
        return said.pop(0)
    return SimpleNamespace(ask=ask, asked=asked)


@pytest.fixture
def vaulted():
    vault_module.activate(Vault(os.urandom(32)))
    yield
    vault_module.activate(None)


@pytest.fixture
async def pages(db):
    return CustomPages(db)


@pytest.fixture
def tools(registry, pages, audit, everything_granted):
    registry.context._services.update({"custom_pages": pages, "audit": audit})
    cpt.register(registry)
    return registry


# ----------------------------------------------------------------------
# the design is checked before it's kept
# ----------------------------------------------------------------------
def test_a_design_is_tidied():
    spec = clean_spec({"title": "  Water\nand   sleep ", "widgets": [
        {"type": "counter", "name": "Water", "step": "2", "goal": 8, "per_day": True},
        {"kind": "log", "label": "Sleep", "fields": ["Hours", {"name": "hours", "type": "int"}, {"name": "Mood"}]},
        {"kind": "number", "label": "Weight", "unit": "kg"},
        {"kind": "checklist", "label": "Vitamins", "items": ["D", "", "B12"]},
        {"kind": "note", "label": "Notes"}]})
    assert spec["title"] == "Water and sleep"
    assert [p["kind"] for p in spec["parts"]] == ["counter", "log", "number", "checklist", "note"]
    water = spec["parts"][0]
    assert (water["step"], water["goal"], water["daily"]) == (2, 8, True)
    assert spec["parts"][1]["fields"] == [{"name": "Hours", "type": "text"}, {"name": "Mood", "type": "text"}]
    assert spec["parts"][3]["items"] == ["D", "B12"]
    assert len({p["id"] for p in spec["parts"]}) == 5


def test_only_the_five_kinds_and_eight_parts():
    spec = clean_spec({"title": "T", "parts": [{"kind": "html", "label": "<script>alert(1)</script>"},
                                               {"kind": "code", "label": "x", "source": "import os"},
                                               {"kind": "iframe", "label": "y"}]
                       + [{"kind": "note", "label": f"N{i}"} for i in range(12)]})
    assert [p["kind"] for p in spec["parts"]] == ["note"] * 5     # the first 8 parts only; 3 weren't kinds
    with pytest.raises(PageError, match="kind JARVIS can show"):
        clean_spec({"title": "T", "parts": [{"kind": "html", "label": "x"}]})
    with pytest.raises(PageError, match="name is missing"):
        clean_spec({"parts": [{"kind": "note", "label": "x"}]})
    with pytest.raises(PageError, match="at least one part"):
        clean_spec({"title": "T", "parts": []})
    with pytest.raises(PageError):
        clean_spec(["not", "an", "object"])


def test_two_parts_with_one_name_keep_the_first():
    spec = clean_spec({"title": "T", "parts": [{"kind": "note", "label": "Notes"},
                                               {"kind": "counter", "label": "notes"}]})
    assert [p["kind"] for p in spec["parts"]] == ["note"]


def test_the_reply_can_be_fenced_or_chatty():
    fenced = 'Sure! Here it is:\n```json\n' + json.dumps(WATER) + '\n```\nEnjoy.'
    assert parse_design(fenced)["title"] == "Water and sleep"
    with pytest.raises(PageError, match="without a page"):
        parse_design("I can't do that.")
    with pytest.raises(PageError, match="garbled"):
        parse_design("{title: Water,}")


async def test_a_second_try_when_the_first_reply_is_unusable():
    model = _model("no idea", json.dumps(WATER))
    spec = await custom_pages.design(model.ask, "track my water and sleep")
    assert spec["title"] == "Water and sleep"
    assert model.asked[0]["purpose"] == "fast" and "No code" in model.asked[0]["system"]
    assert "couldn't be used" in model.asked[1]["prompt"]

    with pytest.raises(PageError, match="couldn't design that page"):
        await custom_pages.design(_model("nope", "still nope").ask, "something")


async def test_no_model_answering_is_said_plainly_and_not_retried():
    tries = []

    async def ask(prompt, **_):
        tries.append(prompt)
        raise RuntimeError("No AI provider could handle the request")

    with pytest.raises(PageError, match="No AI model could design the page just now"):
        await custom_pages.design(ask, "track my water")
    assert len(tries) == 1


# ----------------------------------------------------------------------
# changing what's on a page
# ----------------------------------------------------------------------
def test_a_daily_counter_starts_again_each_day(monkeypatch):
    spec, data = clean_spec(WATER), {}
    monkeypatch.setattr(custom_pages, "_today", lambda: "2026-12-09")
    assert change(spec, data, "p1", "add") == "Water: 1 glasses of 8 today"
    assert change(spec, data, "p1", "add", 2) == "Water: 3 glasses of 8 today"
    assert view(spec, data)[0]["value"] == 3
    monkeypatch.setattr(custom_pages, "_today", lambda: "2026-12-10")
    assert view(spec, data)[0]["value"] == 0
    assert change(spec, data, "p1", "add") == "Water: 1 glasses of 8 today"
    assert change(spec, data, "p1", "subtract", 5) == "Water: 0 glasses of 8 today"     # never below none
    with pytest.raises(PageError, match="isn't a number"):
        change(spec, data, "p1", "add", "lots")
    with pytest.raises(PageError, match="not “tick”"):
        change(spec, data, "p1", "tick")


def test_a_log_keeps_rows_and_totals():
    spec, data = clean_spec(WATER), {}
    said = change(spec, data, "p2", "add_row", {"Hours": "7.5", "Notes": "woke once", "Other": "dropped"})
    assert said == "Added to Sleep: Hours 7.5, Notes woke once"
    change(spec, data, "p2", "add_row", {"Hours": 6.5})
    sleep = view(spec, data)[1]
    assert [r["Hours"] for r in sleep["rows"]] == [7.5, 6.5] and "Other" not in sleep["rows"][0]
    assert sleep["totals"] == {"Hours": {"total": 14, "average": 7}}
    with pytest.raises(PageError, match="at least one field"):
        change(spec, data, "p2", "add_row", {})
    with pytest.raises(PageError, match="isn't a number"):
        change(spec, data, "p2", "add_row", {"Hours": "seven"})
    change(spec, data, "p2", "remove_row", 0)
    assert [r["Hours"] for r in view(spec, data)[1]["rows"]] == [6.5]
    with pytest.raises(PageError, match="no such row"):
        change(spec, data, "p2", "remove_row", 5)


def test_checklists_numbers_and_notes():
    spec = clean_spec({"title": "T", "parts": [{"kind": "checklist", "label": "Vitamins", "items": ["D"]},
                                               {"kind": "number", "label": "Savings", "unit": "$"},
                                               {"kind": "note", "label": "Notes"}]})
    data = {}
    change(spec, data, "p1", "add_item", "Iron")
    change(spec, data, "p1", "check", "iron")
    assert view(spec, data)[0]["items"] == [{"text": "D", "done": False}, {"text": "Iron", "done": True}]
    with pytest.raises(PageError, match="already on"):
        change(spec, data, "p1", "add_item", "d")
    change(spec, data, "p1", "remove_item", "Iron")
    assert view(spec, data)[0]["items"] == [{"text": "D", "done": False}]
    assert change(spec, data, "p2", "set", "1,200") == "Savings: 1200 $"
    assert change(spec, data, "p2", "add", 50) == "Savings: 1250 $"
    assert change(spec, data, "p3", "set", "remember the dentist") == "Saved Notes"
    assert view(spec, data)[2]["text"] == "remember the dentist"
    with pytest.raises(PageError, match="no such part"):
        change(spec, data, "p9", "set", 1)


# ----------------------------------------------------------------------
# kept encrypted, found by name
# ----------------------------------------------------------------------
@pytest.mark.parametrize("sql,positions", [
    ("INSERT INTO custom_pages (id, title, spec, data, created_at, updated_at) VALUES (?,?,?,?,?,?)", [1, 2, 3]),
    ("UPDATE custom_pages SET data = ?, updated_at = ? WHERE id = ?", [0]),
])
def test_which_parameters_are_encrypted(sql, positions):
    assert protected_positions(sql) == positions


async def test_kept_encrypted_and_read_back(db, pages, vaulted):
    page = await pages.make(WATER)
    await pages.act(page["id"], "p2", "add_row", {"Hours": 8, "Notes": "slept well"})
    raw = (await db.fetch_all_raw("SELECT title, spec, data FROM custom_pages"))[0]
    assert all(raw[k].startswith(PREFIX) for k in ("title", "spec", "data"))
    assert "slept" not in json.dumps(raw)
    again = await pages.get(page["id"])
    assert again["title"] == "Water and sleep" and again["parts"][1]["rows"][0]["Notes"] == "slept well"


async def test_finding_pages_and_parts(pages):
    water = await pages.make(WATER)
    await pages.make({"title": "Reading tracker", "parts": [{"kind": "counter", "label": "Pages read", "step": 10}]})
    assert (await pages.find("water"))["id"] == water["id"]
    assert (await pages.find("my reading tracker"))["title"] == "Reading tracker"
    assert await pages.find("home") is None
    hit = await pages.find_part("water", kinds=("counter", "number"))
    assert (hit["page"]["id"], hit["part"]["label"]) == (water["id"], "Water")
    assert await pages.find_part("sleep", kinds=("counter", "number")) is None   # a log, not a counter
    assert await pages.find_part("timer") is None


async def test_a_limit_on_how_many(pages, monkeypatch):
    monkeypatch.setattr(custom_pages, "MOST_PAGES", 1)
    await pages.make(WATER)
    with pytest.raises(PageError, match="delete one first"):
        await pages.make(WATER)


# ----------------------------------------------------------------------
# the tools
# ----------------------------------------------------------------------
async def test_making_a_page_by_asking(tools, pages):
    tools.context._services["orchestrator"] = _model(json.dumps(WATER))
    made = await tools.dispatch("make_page", {"description": "make me a page to track my water and sleep"})
    assert made.ok and "Made “Water and sleep”" in made.message and "Your pages" in made.message
    assert [p["title"] for p in await pages.all()] == ["Water and sleep"]

    tools.context._services["orchestrator"] = _model("no", "no")
    failed = await tools.dispatch("make_page", {"description": "something odd"})
    assert not failed.ok and "couldn't design" in failed.message
    assert len(await pages.all()) == 1


async def test_seeing_and_changing_a_page(tools, pages):
    await pages.make(WATER)
    listed = await tools.dispatch("my_pages", {})
    assert listed.ok and "Water and sleep" in listed.message
    changed = await tools.dispatch("change_page", {"page": "water", "part": "sleep", "op": "add_row",
                                                   "value": {"Hours": 7}})
    assert changed.ok and changed.message == "Added to Sleep: Hours 7."
    shown = await tools.dispatch("my_pages", {"page": "water and sleep"})
    assert shown.ok and "Sleep: 1 entry (last: Hours 7)" in shown.message and "Water: 0 glasses of 8 today" in shown.message
    wrong = await tools.dispatch("change_page", {"page": "water", "part": "steps", "op": "add"})
    assert not wrong.ok and "Its parts: Water, Sleep" in wrong.message
    missing = await tools.dispatch("my_pages", {"page": "budget"})
    assert not missing.ok


async def test_deleting_a_page_asks_first(tools, pages, db):
    assert tools.get("delete_page").risk == "high"
    await pages.make(WATER)
    no = Asker(False)
    tools.context._services["confirmations"] = no
    refused = await tools.dispatch("delete_page", {"page": "water"})
    assert not refused.ok and "everything entered on it" in no.asked[0]["summary"]
    assert len(await pages.all()) == 1
    tools.context._services["confirmations"] = Asker(True)
    done = await tools.dispatch("delete_page", {"page": "water"})
    assert done.ok and await pages.all() == []
    events = [r["event"] for r in await db.fetch_all("SELECT event FROM audit_log WHERE event LIKE 'custom_page.%'")]
    assert events == ["custom_page.deleted"]


# ----------------------------------------------------------------------
# saying it
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said, expected", [
    ("make me a page to track my water and sleep", "make_page"),
    ("Jarvis, build me a reading tracker", "make_page"),
    ("make a page for tracking workouts", "make_page"),
    ("list my pages", "my_pages"),
    ("what pages do I have?", "my_pages"),
])
def test_saying_it(said, expected):
    assert cpt.page_said(said)[0] == expected


@pytest.mark.parametrize("said", ["build me a landing page", "create a page for my bakery website",
                                  "make me a tracker for my app", "make me a sandwich", "show me the home page",
                                  "make a web page to track my orders online"])
def test_not_these_pages(said):
    assert cpt.page_said(said) is None


async def test_names_and_counters_only_when_a_page_has_them(registry, pages):
    registry.context._services["custom_pages"] = pages
    context = registry.context
    assert await assist_said("add 2 to water", context) is None or \
        (await assist_said("add 2 to water", context))[0] != "change_page"
    found = await assist_said("show me the home page", context)
    assert found is None or found[0] != "my_pages"

    await pages.make(WATER)
    assert await assist_said("add 2 to water", context) == (
        "change_page", {"page": "Water and sleep", "part": "Water", "op": "add", "value": 2.0})
    assert await assist_said("what’s on my water page?", context) == ("my_pages", {"page": "Water and sleep"})
    assert await assist_said("delete my water page", context) == ("delete_page", {"page": "Water and sleep"})
    found = await assist_said("add 2 to sleep", context)        # a log: not added to
    assert found is None or found[0] != "change_page"


def test_the_panel_can_be_opened_by_name():
    from backend.ai.tools.ui_tools import which_panel

    assert which_panel("my pages") == "mypages"
    assert which_panel("my apps") == "apps"


# ----------------------------------------------------------------------
# the panel's API
# ----------------------------------------------------------------------
async def test_the_panel_api(pages, audit, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.api import custom_page_routes
    from backend.api.deps import current_user

    services = {"custom_pages": pages, "orchestrator": _model(json.dumps(WATER), "no", "no"), "audit": audit}
    monkeypatch.setattr(custom_page_routes.container, "get", lambda name: services.get(name))
    app = FastAPI()
    app.include_router(custom_page_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        made = (await client.post("/api/my-pages", json={"description": "track water and sleep"})).json()
        assert made["title"] == "Water and sleep"
        bad = await client.post("/api/my-pages", json={"description": "odd"})
        assert bad.status_code == 400 and "couldn't design" in bad.json()["detail"]
        added = (await client.post(f"/api/my-pages/{made['id']}/change", json={"part": "p1", "op": "add"})).json()
        assert added["parts"][0]["value"] == 1 and added["said"].startswith("Water: 1")
        wrong = await client.post(f"/api/my-pages/{made['id']}/change", json={"part": "p1", "op": "explode"})
        assert wrong.status_code == 400
        listed = (await client.get("/api/my-pages")).json()["pages"]
        assert [(p["title"], p["parts"]) for p in listed] == [("Water and sleep", 2)]
        assert (await client.get("/api/my-pages/nope")).status_code == 404
        assert (await client.delete(f"/api/my-pages/{made['id']}")).status_code == 200
        assert (await client.get("/api/my-pages")).json()["pages"] == []
