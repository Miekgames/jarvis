"""Stage 7 phrases go straight to their tool, before "build me X" can take them for a new project.

"make my snake game an exe" (the sidebar's own example) used to reach the project route and start a
whole new Claude Code build of a snake game. These pin where each phrase goes.
"""
import inspect
from types import SimpleNamespace

import pytest

from backend.ai.orchestrator import Orchestrator
from backend.ai.tools.dev_tools import dev_said
from backend.ai.tools.project_tools import project_said
from backend.ai.tools.registry import ToolResult


@pytest.mark.parametrize("said, tool, project", [
    ("make my snake game an exe", "package_desktop_app", "my snake game"),
    ("Jarvis, can you make my snake game an exe?", "package_desktop_app", "my snake game"),
    ("package the project tip-calculator as a Windows exe", "package_desktop_app", "tip-calculator"),
    ("snapshot the project tip-calculator", "snapshot_project", "tip-calculator"),
    ("what snapshots does the project tip-calculator have?", "project_snapshots", "tip-calculator"),
    ("check the project dice-roller and fix it if its tests fail", "fix_project", "dice-roller"),
    ("the tests are failing in my snake game, fix them", "fix_project", "my snake game"),
    ("make the project tip-calculator installable on my phone", "make_installable", "tip-calculator"),
    ("make my snake game an iPhone app", "build_iphone_app", "my snake game"),
    ("publish the project tip-calculator to GitHub Pages", "deploy_site", "tip-calculator"),
    ("put my tip calculator online", "deploy_site", "my tip calculator"),
])
def test_each_stage7_phrase_names_its_tool_and_project(said, tool, project):
    found = dev_said(said)
    assert found is not None and found[0] == tool
    assert found[1]["project"] == project


def test_going_back_and_what_changed_keep_which_and_since():
    assert dev_said("go back to before the last change") == (
        "restore_project", {"project": "", "which": "before the last change"})
    assert dev_said("restore snapshot 3 of the tip calculator") == (
        "restore_project", {"project": "the tip calculator", "which": "3"})
    assert dev_said("what's changed in my game since this morning?") == (
        "project_changes", {"project": "my game", "since": "this morning"})


@pytest.mark.parametrize("said", [
    "build me a snake game", "go back to the main menu", "what's the weather", "make me a website"])
def test_other_requests_are_left_alone(said):
    assert dev_said(said) is None


def test_the_project_route_would_have_taken_it_so_the_dev_route_runs_first():
    assert project_said("make my snake game an exe") is not None   # why the order matters
    chain = inspect.getsource(Orchestrator._plain_chain)
    assert chain.index("self._plain_dev(") < chain.index("self._plain_project(")


class _Registry:
    def __init__(self, projects=()):
        self.calls = []
        self.context = SimpleNamespace(get=lambda name: None)
        self._projects = projects

    def get(self, name):
        return object()

    async def dispatch(self, tool, arguments, conversation_id=None):
        self.calls.append((tool, arguments))
        return ToolResult(True, message=f"ran {tool}")


@pytest.mark.asyncio
async def test_the_dev_route_dispatches_the_tool_it_named():
    owner = SimpleNamespace(registry=_Registry(), _plain_photos=None, _plain_links=None)
    said = await Orchestrator._plain_dev(owner, "make my snake game an exe", "c1")
    assert said == "ran package_desktop_app"
    assert owner.registry.calls == [("package_desktop_app", {"project": "my snake game"})]


@pytest.mark.asyncio
async def test_backing_up_something_that_isnt_a_project_is_left_to_other_routes(monkeypatch):
    from backend.ai.tools import dev_tools

    async def nothing(ctx, name):
        return None, "couldn't find it"
    monkeypatch.setattr(dev_tools, "find_project", nothing)
    owner = SimpleNamespace(registry=_Registry(), _plain_photos=None, _plain_links=None)
    assert await Orchestrator._plain_dev(owner, "make a backup of my files", "c1") is None
    assert owner.registry.calls == []
