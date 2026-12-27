"""3.0: adding to a build while it's being built.

The owner (2026-12-26): "make it so i can like add things while it is working like how i do with you". Said while a
project runs ("add rain to the game", "tell Claude to also add a night mode"), it reaches the coder doing the job:
Claude Code between two steps of the same session, the local coder as its very next job. No real Claude Code runs
here: a stand-in process plays its events.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools.project_tools import project_said
from backend.autonomy import additions
from backend.autonomy import claude_code as cc


@pytest.fixture(autouse=True)
def _clean():
    for key in ("t-1", "t-2"):
        additions.forget(key)
    yield
    for key in ("t-1", "t-2"):
        additions.forget(key)


class _Proc:
    """A stand-in `claude -p` process: these lines, then the end. `killed` once ORION stops it."""

    def __init__(self, lines):
        self._lines = [(json.dumps(x) if isinstance(x, dict) else x).encode() + b"\n" for x in lines]
        self.returncode = None
        self.stdout = self
        self.killed = False

    async def readline(self):
        if self._lines and not self.killed:
            return self._lines.pop(0)
        self.returncode = self.returncode if self.returncode is not None else 0
        return b""

    async def wait(self):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self):
        self.killed, self.returncode = True, -9


def _spawner(*runs):
    calls, procs = [], []

    async def spawn(*args, **kwargs):
        calls.append(list(args))
        procs.append(_Proc(runs[len(calls) - 1]))
        return procs[-1]

    return spawn, calls, procs


async def _noop(_text):
    pass


_INIT = {"type": "system", "subtype": "init", "session_id": "s-1"}
_WRITE = {"type": "assistant", "message": {"content": [
    {"type": "tool_use", "name": "Write", "input": {"file_path": "index.html"}}]}}
_RESULT_BACK = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "written"}]}}
_EDIT = {"type": "assistant", "message": {"content": [
    {"type": "tool_use", "name": "Edit", "input": {"file_path": "game.js"}}]}}
_DONE = {"type": "result", "subtype": "success", "result": "Built it, with rain.", "session_id": "s-1"}


def _feed(*batches):
    """incoming(): each call hands over the next batch (then nothing)."""
    queue = [list(b) for b in batches]
    return lambda: queue.pop(0) if queue else []


# -- the waiting list ------------------------------------------------------------------------------------------------
def test_an_addition_waits_until_taken_and_is_remembered_for_the_report():
    assert additions.add("t-1", "add rain to the game") == 1
    assert additions.add("t-1", "Add  rain to the game") == 1, "the same thing twice is one addition"
    assert additions.waiting("t-1") == ["add rain to the game"]
    assert additions.take("t-1") == ["add rain to the game"] and additions.take("t-1") == []
    assert additions.taken("t-1") == ["add rain to the game"] and additions.waiting("t-2") == []


# -- Claude Code: between two steps, in the same session -------------------------------------------------------------
async def test_claude_code_is_stopped_between_steps_not_in_the_middle_of_one(tmp_path):
    lines = []

    async def log(text):
        lines.append(text)

    # The addition arrives while it's writing a file: it waits for that step's result, then the run stops.
    spawn, _, procs = _spawner([_INIT, _WRITE, _RESULT_BACK, _EDIT, _DONE])
    calls = iter([[], [], ["add rain"]] + [[]] * 20)
    with pytest.raises(cc.Redirected) as caught:
        await cc.run_pass(Path("claude.exe"), "job", tmp_path, log, lambda: False, spawn=spawn,
                          incoming=lambda: next(calls))
    assert caught.value.session == "s-1" and caught.value.added == ["add rain"]
    assert caught.value.files == ["index.html"], "the edit after the step never started"
    assert procs[0].killed
    assert any(line.startswith("You added: add rain") for line in lines)


async def test_the_same_session_carries_on_with_the_addition(tmp_path):
    spawn, calls, _ = _spawner([_INIT, _WRITE, _RESULT_BACK, _EDIT, _DONE], [_INIT, _EDIT, _DONE])
    result = await cc.run_job("make a racing game", tmp_path, 0, _noop, lambda: False, exe=Path("claude.exe"),
                              spawn=spawn, incoming=_feed([], [], ["add rain to the game"]))
    assert len(calls) == 2
    second = calls[1]
    assert second[second.index("--resume") + 1] == "s-1"
    prompt = second[second.index("-p") + 1]
    assert "add rain to the game" in prompt and "While you were working" in prompt and "make a racing game" in prompt
    assert result["added"] == ["add rain to the game"] and result["report"] == "Built it, with rain."
    assert result["files"] == ["index.html", "game.js"], "the files from before the stop are kept"


async def test_something_added_as_it_finishes_gets_one_more_run(tmp_path):
    spawn, calls, _ = _spawner([_INIT, _WRITE, _DONE], [_INIT, _EDIT, _DONE])
    # Nothing during the run; "add a night mode" arrives just as it ends.
    feed = iter([[], [], [], ["add a night mode"]] + [[]] * 20)
    result = await cc.run_job("make a racing game", tmp_path, 0, _noop, lambda: False, exe=Path("claude.exe"),
                              spawn=spawn, incoming=lambda: next(feed))
    assert len(calls) == 2 and "add a night mode" in calls[1][calls[1].index("-p") + 1]
    assert result["added"] == ["add a night mode"] and result["passes"] == 2


async def test_with_nothing_added_nothing_changes(tmp_path):
    spawn, calls, _ = _spawner([_INIT, _WRITE, _RESULT_BACK, _DONE])
    result = await cc.run_job("make a racing game", tmp_path, 0, _noop, lambda: False, exe=Path("claude.exe"),
                              spawn=spawn, incoming=lambda: [])
    assert len(calls) == 1 and result["added"] == [] and result["passes"] == 1


# -- the local coder: its next job ----------------------------------------------------------------------------------
def test_the_local_coder_does_an_addition_next():
    from backend.autonomy.session import Job

    session = SimpleNamespace(jobs=[Job(title="first version", source="prompt"), Job(title="add a minimap"),
                                    Job(title="add sounds")], noted=[])
    session.jobs[0].state = "done"
    session.note = lambda *a, **k: session.noted.append(a)
    from backend.autonomy.session import AutonomySession

    assert AutonomySession.add_owner_jobs(session, ["add rain to the game"]) == 1
    pending = [job.title for job in session.jobs if job.state == "pending"]
    assert pending[0] == "add rain to the game" and session.jobs[1].source == "owner"
    assert pending[1:] == ["add a minimap", "add sounds"]


# -- saying it -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, what", [
    ("add rain to the game", "add rain to the game"),
    ("add rocks to the racing simulator", "add rocks to the racing simulator"),
    ("tell Claude to also add a night mode", "add a night mode"),
    ("have the coder make the car blue", "make the car blue"),
    ("for the game you're building, make it night time", "make it night time"),
    ("add to the project: lap times", "lap times"),
])
def test_adding_is_heard(said, what):
    assert project_said(said) == ("add_to_project", {"what": what})


@pytest.mark.parametrize("said", ["add milk to my shopping list", "add 5 minutes to the timer",
                                  "add a meeting to my calendar"])
def test_everyday_adding_is_not_a_build(said):
    found = project_said(said)
    assert found is None or found[0] != "add_to_project"


def test_asking_claude_for_a_new_app_still_starts_one():
    assert project_said("tell claude to make a racing game")[0] == "start_project"


# -- the tool --------------------------------------------------------------------------------------------------------
class _Tasks:
    def __init__(self, tasks):
        self.tasks = tasks

    async def list(self, limit=40):
        return self.tasks


async def _dispatch(services, what):
    from backend.ai.tools import build_registry

    registry = build_registry(services)
    return await registry.dispatch("add_to_project", {"what": what})


async def test_the_tool_puts_it_in_for_the_running_project():
    tasks = _Tasks([{"id": "t-1", "type": "project", "status": "running",
                     "params": {"task": "make a realistic racing simulator"}}])
    result = await _dispatch({"tasks": tasks}, "add rain to the game")
    assert result.ok and "Claude Code gets it" in result.message and "racing simulator" in result.message
    assert additions.waiting("t-1") == ["add rain to the game"]


async def test_with_nothing_being_built_it_says_so():
    result = await _dispatch({"tasks": _Tasks([{"id": "t-2", "type": "project", "status": "completed",
                                                "params": {"task": "old"}}])}, "add rain")
    assert not result.ok and "Nothing is being built" in result.message
    assert additions.waiting("t-2") == []
