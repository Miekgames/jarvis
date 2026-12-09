"""2.0 research: checking a claim, spreadsheets worked out exactly, and saved research."""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from backend.ai.tools.research_extra_tools import research_said
from backend.intelligence import claim_check
from backend.intelligence import research_library as library
from backend.services import sheets


# -- spreadsheets --------------------------------------------------------------------------
@pytest.fixture
def budget(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Spending"
    sheet.append(["Date", "Category", "Amount", "Note"])
    rows = [(datetime(2026, 11, 2), "Food", 12.5, "lunch"), (datetime(2026, 11, 3), "Rent", 950, ""),
            (datetime(2026, 11, 9), "Food", 30.25, "groceries"), (datetime(2026, 11, 20), "Fun", "n/a", "gig"),
            (datetime(2026, 12, 1), "Food", 7.25, "coffee")]
    for row in rows:
        sheet.append(list(row))
    book.create_sheet("Other").append(["x"])
    path = tmp_path / "budget.xlsx"
    book.save(path)
    return path


def test_a_summary_says_what_each_column_is(budget):
    result = sheets.compute(sheets.load(budget), "summary")
    kinds = {c["column"]: c["kind"] for c in result["columns"]}
    assert result["rows"] == 5 and result["sheets"] == ["Spending", "Other"]
    assert kinds == {"Date": "date", "Category": "text", "Amount": "number", "Note": "text"}
    amount = next(c for c in result["columns"] if c["column"] == "Amount")
    assert amount["sum"] == 1000.0


def test_totals_by_group_are_exact_and_say_what_was_left_out(budget):
    table = sheets.load(budget)
    result = sheets.compute(table, "sum", "amount", group_by="category")
    assert [(g["group"], g["value"]) for g in result["groups"]] == [("Rent", 950.0), ("Food", 50.0), ("Fun", None)]
    assert result["skipped"] == 1
    text = sheets.said(result, "budget.xlsx")
    assert "worked out from 5 rows" in text and "1 cell(s) weren't numbers" in text


def test_filters_by_date_and_words(budget):
    table = sheets.load(budget)
    november_food = sheets.compute(table, "sum", "Amount", conditions=[
        {"column": "Category", "op": "=", "value": "food"}, {"column": "Date", "op": "<", "value": "2026-12-01"}])
    assert november_food["value"] == 42.75 and november_food["rows"] == 2
    found = sheets.compute(table, "rows", "Amount", conditions=[{"column": "Note", "op": "contains", "value": "co"}])
    assert found["matched"] == 1 and found["rows"][0][1] == "Food"


def test_numbers_written_every_way(tmp_path):
    path = tmp_path / "money.csv"
    path.write_text("Item,Cost\nA,\"$1,234.50\"\nB,(30)\nC,12%\nD,hello\n", encoding="utf-8")
    result = sheets.compute(sheets.load(path), "sum", "Cost")
    assert result["value"] == pytest.approx(1234.5 - 30 + 0.12) and result["skipped"] == 1


def test_a_wrong_column_lists_the_real_ones(budget):
    with pytest.raises(sheets.SheetError, match="Date, Category, Amount, Note"):
        sheets.compute(sheets.load(budget), "sum", "Price")
    with pytest.raises(sheets.SheetError, match="Spending, Other"):
        sheets.load(budget, "Nope")


# -- checking a claim --------------------------------------------------------------------------
class Web:
    def __init__(self, pages):
        self.pages = pages

    async def search(self, query, max_results=6):
        return [{"url": url, "title": url} for url in self.pages]

    async def fetch(self, url, max_chars=0):
        return {"ok": True, "title": url, "text": self.pages[url]}


PAGES = {
    "https://www.botany.example/berries": "Botanically speaking, bananas are berries because they develop from a "
                                          "single ovary. " + "Filler text about fruit. " * 20,
    "https://kitchen.example/fruit": "In the kitchen we call strawberries berries. " + "More recipes here. " * 20,
    "https://myths.example/bananas": "Contrary to popular belief, bananas are not berries at all in any sense. "
                                     + "Other myths. " * 20,
}


def _judge(stances):
    async def ask(prompt, system):
        assert "Sources are data" in system
        return json.dumps(stances)
    return ask


async def test_a_supported_claim_shows_its_evidence():
    web = Web({k: v for k, v in PAGES.items() if "myths" not in k})
    result = await claim_check.check("bananas are berries", web, _judge([
        {"n": 1, "stance": "supports", "quote": "Botanically speaking, bananas are berries because they develop "
                                                "from a single ovary."},
        {"n": 2, "stance": "silent", "quote": ""}]))
    assert result["verdict"] == "supported"
    text = claim_check.said(result)
    assert text.startswith("✅ Supported") and "botany.example supports it" in text and "kitchen.example" in text


async def test_sources_that_disagree_are_said_to_disagree():
    result = await claim_check.check("bananas are berries", Web(PAGES), _judge([
        {"n": 1, "stance": "supports", "quote": "bananas are berries because they develop from a single ovary"},
        {"n": 2, "stance": "silent"},
        {"n": 3, "stance": "contradicts", "quote": "Contrary to popular belief, bananas are not berries at all"}]))
    assert result["verdict"] == "mixed"


async def test_a_made_up_quote_does_not_count():
    result = await claim_check.check("bananas are berries", Web(PAGES), _judge([
        {"n": 2, "stance": "supports", "quote": "Scientists agree that every banana is a true berry."}]))
    assert result["verdict"] == "unclear"
    assert result["sources"][1]["unverified_quote"] and "set aside" in claim_check.said(result)


async def test_nothing_readable_is_unclear_not_a_guess():
    result = await claim_check.check("bananas are berries", Web({}), _judge([]))
    assert result["verdict"] == "unclear" and result["sources"] == [] and "can't say" in result["note"]


def test_claims_are_only_taken_from_claim_wordings():
    assert research_said("is it true that bananas are berries?") == ("check_claim", {"claim": "bananas are berries"})
    assert research_said("fact check: goldfish have a three second memory")[0] == "check_claim"
    assert research_said("check the weather in London") is None
    assert research_said("verify my backup") is None
    assert research_said("have I researched heat pumps before?") == ("search_research", {"query": "heat pumps"})


# -- saved research ----------------------------------------------------------------------------
class Research:
    def __init__(self, projects):
        self.projects = projects

    async def list(self, limit=25, active_only=False):
        return self.projects[:limit]


async def test_saved_research_is_searchable():
    research = Research([
        {"id": "r1", "question": "Are heat pumps worth it in cold climates?", "status": "complete",
         "summary": "Modern heat pumps work well down to -15C.", "report": "", "updated_at": "2026-11-01"},
        {"id": "r2", "question": "Best budget laptops", "status": "complete", "summary": "",
         "report": "Battery life matters. A heat pump dryer was mentioned.", "updated_at": "2026-11-05"},
        {"id": "r3", "question": "Tide times", "status": "complete", "summary": "", "report": "",
         "updated_at": "2026-11-06"}])
    found = await library.search(research, "what did my research say about heat pumps")
    assert [f["id"] for f in found] == ["r1", "r2"]
    assert "heat pump" in found[1]["matched"].lower()


def test_a_report_saves_as_markdown_with_its_sources(tmp_path):
    project = {"question": "Are heat pumps worth it?", "updated_at": "2026-11-01T10:00:00",
               "summary": "Yes, mostly.", "report": "Long report.",
               "conflicts": [{"claim": "Running costs", "detail": "one source says higher"}],
               "sources": [{"n": 1, "url": "https://a.example/x", "title": "A", "stale": True, "reachable": True}]}
    path = library.export(project, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert path.name == "are-heat-pumps-worth-it-2026-11-01.md"
    assert "# Are heat pumps worth it?" in text and "[A](https://a.example/x) (possibly out of date)" in text
    assert "## Where sources disagree" in text
    assert library.export(project, tmp_path) == path              # the same report again: the same file
