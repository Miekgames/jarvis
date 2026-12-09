"""Destructive actions ask first; files in JARVIS's own projects don't.

The owner: "make the destructive things ask for approval, like deleting files
(but make project files deletable without permission)".
"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.ai.tools import build_registry
from backend.services.files import FileService


class _Asked:
    """Stands in for the approval cards: records each question, answers as told."""

    def __init__(self, answer: bool):
        self.answer, self.asked = answer, []

    async def request(self, tool, summary, detail=None, risk="medium", conversation_id=None, task_id=None,
                      timeout=0, always=False, source=""):
        # The real service only asks for tiers its policy covers: high and critical.
        if not always and risk not in ("high", "critical"):
            return True
        self.asked.append({"tool": tool, "risk": risk, "summary": summary})
        return self.answer


@pytest.fixture
def setup(tmp_path, settings):
    home = tmp_path / "home"
    home.mkdir()
    settings.FILE_ROOTS = [str(home)]
    settings.DATA_DIR = tmp_path / "data"
    (settings.DATA_DIR / "projects" / "habit-tracker").mkdir(parents=True)
    files = FileService(settings)
    return files, home, settings.DATA_DIR / "projects" / "habit-tracker"


def _registry(files, asked):
    return build_registry({"files": files, "confirmations": asked})


@pytest.mark.asyncio
async def test_deleting_a_project_file_doesnt_ask(setup):
    files, home, project = setup
    target = project / "old.js"
    target.write_text("x")
    asked = _Asked(answer=False)
    result = await _registry(files, asked).dispatch("delete_file", {"path": str(target)})
    assert result.ok and not target.exists() and asked.asked == []


@pytest.mark.asyncio
async def test_deleting_anything_else_asks_and_no_means_no(setup):
    files, home, _ = setup
    target = home / "taxes.pdf"
    target.write_text("x")
    asked = _Asked(answer=False)
    result = await _registry(files, asked).dispatch("delete_file", {"path": str(target)})
    assert not result.ok and target.exists()
    assert asked.asked and asked.asked[0]["risk"] == "high" and "taxes.pdf" in asked.asked[0]["summary"]


@pytest.mark.asyncio
async def test_a_yes_deletes_it_into_the_trash(setup):
    files, home, _ = setup
    target = home / "old-installer.exe"
    target.write_text("x")
    asked = _Asked(answer=True)
    result = await _registry(files, asked).dispatch("delete_file", {"path": str(target)})
    assert result.ok and not target.exists() and len(asked.asked) == 1
    assert any(files.trash.iterdir())                                  # recoverable


@pytest.mark.asyncio
async def test_the_whole_projects_folder_still_asks(setup):
    files, _, project = setup
    asked = _Asked(answer=False)
    await _registry(files, asked).dispatch("delete_file", {"path": str(project.parent)})
    assert asked.asked and project.exists()


def test_a_path_that_climbs_out_of_a_project_isnt_a_project_file(setup):
    files, _, project = setup
    assert files.in_project(str(project / "src" / "app.js"))
    assert not files.in_project(str(project / ".." / ".." / "jarvis.db"))
    assert not files.in_project(str(project.parent))


@pytest.mark.parametrize("tool,arguments,asks", [
    ("close_app", {"name": "spotify"}, True),
    ("delete_checklist", {"checklist": "packing"}, True),
    ("forget", {"memory_id": "m1"}, True),
    ("memory_cleanup", {}, False),                      # only reports
    ("memory_cleanup", {"apply": True}, True),
    ("delete_schedule", {"schedule_id": "s1"}, True),
    ("control_automation", {"automation_id": "a", "action": "run"}, False),
    ("control_automation", {"automation_id": "a", "action": "delete"}, True),
    ("calendar_modify", {"event_id": "e", "action": "update"}, False),
    ("calendar_modify", {"event_id": "e", "action": "cancel"}, True),
    ("goal_control", {"goal_id": "g", "action": "report"}, False),
    ("goal_control", {"goal_id": "g", "action": "cancel"}, True),
    ("discord_unpair", {}, True),
    ("remove_from_checklist", {"checklist": "groceries", "item": "milk"}, False),   # one item, said plainly
])
def test_which_actions_ask(tool, arguments, asks, setup):
    files, _, _ = setup
    registry = _registry(files, _Asked(True))
    found = registry.get(tool)
    risk = (found.risk_for(registry.context, arguments) if found.risk_for else None) or found.risk
    assert (risk in ("high", "critical")) is asks
