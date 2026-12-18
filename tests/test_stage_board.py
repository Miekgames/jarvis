"""The results board and the working card's live counts.

From the owner's UI prompt: while JARVIS works, a task card counts blocks and sources up live; when results
come in, the screen fills with panels (text, a bar chart, a big number, a video, the sources). Every panel here
is made from the real result -- nothing is invented to fill the grid.
"""
from __future__ import annotations

import asyncio

import pytest

from backend.core.events import bus
from backend.services import stage_board

from .test_operating_system import research_service, web_stub  # noqa: F401 (fixtures)

REPORT = ("Yes: standalone headsets lead VR in 2026 (roadtovr.com).\n\n"
          "Details: the Quest line sells most; Apple's headset is niche (uploadvr.com).\n\n"
          "Caveats: sales figures are estimates (roadtovr.com).\n\n"
          "What's next: watch for the next Quest and cheaper headsets.")
SOURCES = [{"title": "VR in 2026", "url": "https://www.roadtovr.com/a", "site": "roadtovr.com"},
           {"title": "Quest sales", "url": "https://roadtovr.com/b", "site": "roadtovr.com"},
           {"title": "Apple headset", "url": "https://uploadvr.com/c", "site": "uploadvr.com"}]
RESULT = {"question": "the state of VR", "report": REPORT, "sources": SOURCES, "minutes": 17.4,
          "searches": 42, "pages_read": 31, "findings": 12}


@pytest.fixture
def published(monkeypatch):
    events = []
    monkeypatch.setattr(bus, "publish", lambda kind, data=None, source="": events.append((kind, data)))
    monkeypatch.setattr(stage_board, "_last", None)
    return events


def test_the_title_is_what_it_was_about():
    assert stage_board.title_of("research the state of VR") == "state of VR"
    assert stage_board.title_of("Look into the best budget headsets?") == "best budget headsets"
    assert stage_board.title_of("") == "Research"


def test_a_long_research_board_is_made_of_the_report_and_its_real_counts():
    board = stage_board.research_board(RESULT, video={"id": "abc123XYZ_9", "title": "VR in 2026, reviewed"},
                                       task_id="tsk_1")
    kinds = [p["kind"] for p in board["panels"]]
    assert kinds == ["text", "stat", "text", "bars", "text", "video", "text", "sources"]
    text = [p for p in board["panels"] if p["kind"] == "text"]
    assert [p["title"] for p in text] == ["The answer", "The details", "Caveats", "What's next"]
    assert text[-1]["body"] == "watch for the next Quest and cheaper headsets.", "the label isn't repeated"
    assert text[0]["header"] == "RESEARCH // THE ANSWER"
    stat = next(p for p in board["panels"] if p["kind"] == "stat")
    assert stat["value"] == "≈17m" and stat["caption"] == "researched: 42 searches, 31 pages read"
    bars = next(p for p in board["panels"] if p["kind"] == "bars")
    assert bars["bars"] == [{"label": "roadtovr.com", "value": 2}, {"label": "uploadvr.com", "value": 1}]
    listed = board["panels"][-1]
    assert listed["header"] == "SOURCES // 3" and [i["site"] for i in listed["items"]][:2] == ["roadtovr.com"] * 2
    video = next(p for p in board["panels"] if p["kind"] == "video")
    assert video["video_id"] == "abc123XYZ_9" and video["url"].endswith("abc123XYZ_9")
    assert board["title"] == "state of VR" and board["task_id"] == "tsk_1"
    assert len({p["id"] for p in board["panels"]}) == len(board["panels"]), "each panel has its own id"


def test_nothing_is_made_up_when_there_is_less():
    one_site = {**RESULT, "sources": SOURCES[:2], "minutes": None}
    board = stage_board.research_board(one_site)
    kinds = [p["kind"] for p in board["panels"]]
    assert "bars" not in kinds, "one site isn't a chart"
    assert "stat" not in kinds, "no time, no number"
    assert "video" not in kinds, "no video was found, so there's no video panel"
    empty = stage_board.research_board({"question": "x", "report": "", "sources": []})
    assert empty["panels"] == []


def test_a_quick_research_board(published):
    result = {"project_id": "res_1", "question": "is VR growing", "summary": "It is, slowly [1].",
              "report": "## What the evidence shows\nSales rose [1].\n\n## What remains unanswered\nProfit [2].",
              "citations": [{"n": 1, "title": "A", "url": "https://a.example.com/x"},
                            {"n": 2, "title": "B", "url": "https://b.example.com/y"}],
              "source_count": 2, "conflicts": []}
    board = stage_board.quick_board(result)
    titles = [p.get("title") for p in board["panels"]]
    assert titles[:2] == ["In short", "What the evidence shows"]
    assert "What remains unanswered" in titles
    stat = next(p for p in board["panels"] if p["kind"] == "stat")
    assert stat["value"] == "2" and stat["caption"] == "sources read"


def test_show_keeps_it_and_tells_every_screen_and_clear_takes_it_away(published):
    board = stage_board.research_board(RESULT)
    stage_board.show(board)
    assert published[-1] == ("stage.board", board) and stage_board.last() is board
    assert stage_board.clear("someone-else") is False, "only the board that's up"
    assert stage_board.clear(board["id"]) is True and stage_board.last() is None
    assert published[-1][0] == "stage.board.cleared"
    stage_board.show({"panels": []})
    assert stage_board.last() is None, "an empty board isn't shown"


def test_a_video_comes_only_from_a_real_search():
    class Web:
        def __init__(self, results, fail=False):
            self.results, self.fail, self.asked = results, fail, []

        async def search(self, query, n=10):
            self.asked.append(query)
            if self.fail:
                raise RuntimeError("offline")
            return self.results

    run = asyncio.new_event_loop().run_until_complete
    web = Web([{"url": "https://example.com/x"}, {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "T"}])
    assert run(stage_board.find_video(web, "state of VR"))["id"] == "dQw4w9WgXcQ"
    assert web.asked == ["state of VR site:youtube.com"]
    assert run(stage_board.find_video(Web([{"url": "https://example.com/x"}]), "VR")) is None
    assert run(stage_board.find_video(Web([], fail=True), "VR")) is None
    assert run(stage_board.find_video(None, "VR")) is None


def test_the_stage_routes(published, monkeypatch):
    from backend.api import stage_routes
    from backend.container import container

    class Store:
        def get_cached(self, key, default=None):
            return {"mode": "night"} if key == "mood" else default

    monkeypatch.setitem(container.services, "settings_store", Store())
    run = asyncio.new_event_loop().run_until_complete
    board = stage_board.show(stage_board.research_board(RESULT))
    now = run(stage_routes.stage(_user={}))
    assert now["board"]["id"] == board["id"] and now["mood"]["mood"] == "night"
    assert run(stage_routes.current_mood(_user={}))["mode"] == "night"
    assert run(stage_routes.clear_board(stage_routes.Clear(id=board["id"]), _user={})) == {"ok": True}
    assert run(stage_routes.stage(_user={}))["board"] is None


# -- live counts while it works -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_long_research_reports_blocks_and_sources_as_it_goes():
    from backend.intelligence import long_research as lr

    from .test_reminders_research_ui import _Clock, _Model, _Web

    seen = []

    async def progress(fraction, step, counts=None):
        seen.append((step, counts))

    result = await lr.LongResearch(_Model(), _Web()).run("switch two emulator for android", minutes=15,
                                                         progress=progress, clock=_Clock())
    counted = [c for _, c in seen if c]
    assert counted and all(set(c) == {"blocks", "sources"} for c in counted)
    assert counted[-1] == {"blocks": result["findings"], "sources": result["pages_read"]}
    assert [c["sources"] for c in counted] == sorted(c["sources"] for c in counted), "they only count up"


@pytest.mark.asyncio
async def test_a_task_progress_event_carries_the_counts(published):
    from backend.tasks.engine import TaskContext

    updates = []

    class Engine:
        async def _update(self, task_id, **fields):
            updates.append(fields)

    ctx = TaskContext.__new__(TaskContext)
    ctx.engine, ctx.task_id = Engine(), "tsk_9"
    ctx._started = __import__("time").monotonic()
    ctx.checkpoint_now = lambda: None
    await ctx.progress(0.4, "Reading roadtovr.com", counts={"blocks": 3, "sources": 7})
    kind, data = published[-1]
    assert kind == "task.progress" and data["counts"] == {"blocks": 3, "sources": 7}
    await ctx.progress(0.5, "Reading more")
    assert "counts" not in published[-1][1], "no counts, no counts field"


@pytest.mark.asyncio
async def test_quick_research_reports_its_progress_and_its_board(published, research_service, web_stub):
    """The in-chat research: research.progress while it reads, then a board when it's written."""
    web_stub.results = [{"url": "https://a.com/1", "title": "A"}, {"url": "https://b.com/2", "title": "B"}]
    web_stub.pages = {
        "https://a.com/1": {"ok": True, "url": "https://a.com/1", "title": "A", "text": "VR sales rose in 2026."},
        "https://b.com/2": {"ok": True, "url": "https://b.com/2", "title": "B", "text": "Headsets got cheaper."},
    }
    project = await research_service.create("is VR growing", depth="quick")
    research_service.orchestrator.replies["_default"] = "one query"
    await research_service.gather(project["id"])
    progress = [d for k, d in published if k == "research.progress"]
    assert progress and progress[0]["step"].startswith("Searching")
    assert any(d["step"].startswith("Reading") for d in progress)
    assert progress[-1]["counts"] == {"blocks": 1, "sources": 2}, "counted before the second page was read"
    research_service.orchestrator.replies["_default"] = "VR is growing [1]."
    await research_service.synthesise(project["id"])
    assert any(k == "research.progress" and d["step"] == "Writing the report" for k, d in published)
    boards = [d for k, d in published if k == "stage.board"]
    assert boards and boards[-1]["title"] == "is VR growing"
    assert any(p["kind"] == "bars" for p in boards[-1]["panels"]), "two sites: a chart of them"
