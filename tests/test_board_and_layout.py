"""3.0, ideas 61-64: the layout choice, the voice and brain pickers in Settings, the task board, the helper team chart."""
import asyncio
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend" / "src"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Store:
    def __init__(self):
        self.kept = {}

    async def set(self, name, value, actor=""):
        self.kept[name] = value


def _registry(**services):
    from backend.ai.tools import layout_tools, task_board_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(**services))
    layout_tools.register(registry)
    task_board_tools.register(registry)
    return registry


# -- 61: the layout ---------------------------------------------------------------------------------------------------

def test_layout_said_and_kept():
    from backend.ai.tools.layout_tools import layout_said

    assert layout_said("move the core to the left") == ("screen_layout", {"layout": "left"})
    assert layout_said("Orion, put yourself on the right side please") == ("screen_layout", {"layout": "right"})
    assert layout_said("centre the core") == ("screen_layout", {"layout": "middle"})
    assert layout_said("put yourself back on the right side") == ("screen_layout", {"layout": "right"})
    assert layout_said("core on the right") == ("screen_layout", {"layout": "right"})
    assert layout_said("move the meeting to the left") is None
    assert layout_said("what's on the left") is None

    store = Store()
    registry = _registry(settings_store=store)
    done = _run(registry.get("screen_layout").handler(registry.context, layout="left"))
    assert done.ok and store.kept == {"screen_layout": "left"} and "beside it" in done.message
    bad = _run(registry.get("screen_layout").handler(registry.context, layout="upside down"))
    assert not bad.ok and store.kept == {"screen_layout": "left"}


def test_layout_on_the_screen():
    app = (SRC / "App.tsx").read_text(encoding="utf-8")
    assert "document.documentElement.dataset.layout" in app and "settings.screen_layout" in app
    css = (SRC / "styles/global.css").read_text(encoding="utf-8")
    assert 'html[data-layout="left"] .core.core--center' in css and 'html[data-layout="right"] .core.core--center' in css
    panels = (SRC / "components/Panels.tsx").read_text(encoding="utf-8")
    for words in ("Core left", "Core right", "update('screen_layout'"):
        assert words in panels, words


# -- 62: the voice and brain pickers ----------------------------------------------------------------------------------

def test_voice_and_brain_pickers_in_settings():
    picker = (SRC / "components/panels/VoiceBrainPicker.tsx").read_text(encoding="utf-8")
    assert "en-US-ChristopherNeural" in picker and "en-GB-RyanNeural" in picker and "speechSynthesis.getVoices()" in picker and "Hear it" in picker
    assert "<SwitchModels />" in picker and "once Ollama is running" in picker, "no pretend list without Ollama"
    assert "export function SwitchModels" in (SRC / "components/panels/ModelsPanel.tsx").read_text(encoding="utf-8")
    panels = (SRC / "components/Panels.tsx").read_text(encoding="utf-8")
    assert "<VoicePicker" in panels and "patch('voice', { voice: name })" in panels and "<BrainPicker" in panels


# -- 63: the task board -----------------------------------------------------------------------------------------------

class Checklists:
    async def all(self):
        return [{"id": "c1", "title": "Packing", "total": 130, "done": 52},
                {"id": "c2", "title": "Empty", "total": 0, "done": 0},
                {"id": "c3", "title": "Groceries", "total": 4, "done": 4}]


class Goals:
    async def all(self, status):
        assert status == "active"
        return [{"id": "g1", "title": "Save for a bike", "start_value": 0, "target_value": 500, "current_value": 125,
                 "unit": "$"},
                {"id": "g2", "title": "Read books", "start_value": 0, "target_value": 20, "current_value": 0,
                 "unit": "books"},
                {"id": "g3", "title": "Be kinder", "target_value": None}]


class Planner:
    async def list(self, active_only=False):
        assert active_only
        return [{"id": "p1", "objective": "Tidy the photos"}]

    async def progress(self, goal_id):
        return {"objective": "Tidy the photos", "total_milestones": 5, "completed_milestones": 2}


class Broken:
    async def all(self, *args):
        raise RuntimeError("no database")


def test_the_board_counts_what_is_real():
    from backend.services.task_board import board, say

    view = _run(board({"checklists": Checklists(), "life_goals": Goals(), "goal_planner": Planner()}))
    cols = view["columns"]
    assert [r["title"] for r in cols["Going"]] == ["Packing", "Tidy the photos", "Save for a bike"], "most done first"
    packing = next(r for r in cols["Going"] if r["title"] == "Packing")
    assert packing["words"] == "52 of 130 done" and packing["percent"] == 40
    bike = next(r for r in cols["Going"] if r["id"] == "g1")
    assert bike["words"] == "$125 of $500" and bike["percent"] == 25
    assert [r["title"] for r in cols["To do"]] == ["Read books"] and cols["To do"][0]["words"] == "0 of 20 books"
    assert [r["title"] for r in cols["Done"]] == ["Groceries"]
    assert view["count"] == 5 and view["left_out"] == [], "a checklist with nothing in it and a goal with no number are left off"
    assert say(view).startswith("5 on the board: Packing 52 of 130 done; Tidy the photos 2 of 5 steps done")

    empty = _run(board({}))
    assert empty["count"] == 0 and "empty" in say(empty)
    broken = _run(board({"checklists": Broken(), "life_goals": Broken()}))
    assert broken["left_out"] == ["checklists", "goals"], "what couldn't be read is said, not hidden"


def test_board_and_team_said_and_shown(monkeypatch):
    from backend.ai.tools.task_board_tools import board_said
    from backend.core.events import bus

    for words in ("show my task board", "task board", "how far along am I?", "Orion, open the progress board"):
        assert board_said(words) == ("task_board", {}), words
    for words in ("show my helper team", "who's helping you", "helper team chart", "show me your helpers"):
        assert board_said(words) == ("helper_team", {}), words
    assert board_said("how far is the moon") is None and board_said("show my tasks for today") is None

    published = []
    monkeypatch.setattr(bus, "publish", lambda kind, data=None, source="": published.append(kind))

    class Agents:
        def catalogue(self):
            return [{"key": "core"}, {"key": "research"}, {"key": "coder"}, {"key": "guardian"}]

        async def active(self):
            return [{"agent": "research", "current_step": "Reading three pages", "parent_id": None},
                    {"agent": "coder", "current_step": "x", "parent_id": "r1"}]

    registry = _registry(checklists=Checklists(), agent_orchestrator=Agents())
    shown = _run(registry.get("task_board").handler(registry.context))
    assert shown.ok and "52 of 130 done" in shown.message
    team = _run(registry.get("helper_team").handler(registry.context))
    assert team.ok and "research: Reading three pages" in team.message and "coder" not in team.message
    assert published == ["taskboard.open", "team.open"]


def test_board_and_team_on_the_screen():
    store = (SRC / "state/store.ts").read_text(encoding="utf-8")
    assert "case 'taskboard.open'" in store and "case 'team.open'" in store
    app = (SRC / "App.tsx").read_text(encoding="utf-8")
    assert "<TaskBoard />" in app and "<TeamChart />" in app
    board_card = (SRC / "components/TaskBoard.tsx").read_text(encoding="utf-8")
    assert "/taskboard" in board_card and "%" in board_card
    team = (SRC / "components/TeamChart.tsx").read_text(encoding="utf-8")
    assert "api.get<Agents>('/agents')" in team and "no made-up percentage" in team
    assert "taskboard_routes" in (ROOT / "backend/app.py").read_text(encoding="utf-8")


def test_said_through_orion():
    from backend.ai.tools.assist_phrases import assist_said

    assert _run(assist_said("move the core to the left", None)) == ("screen_layout", {"layout": "left"})
    assert _run(assist_said("put the core back in the middle", None)) == ("screen_layout", {"layout": "middle"})
    assert _run(assist_said("show my task board", None)) == ("task_board", {})
    assert _run(assist_said("who's helping you", None)) == ("helper_team", {})
    assert _run(assist_said("put Chrome on the left", None))[0] == "snap_window", "windows still snap"
