"""Stage 7, autonomous development.

The owner's choices (2026-12-05): local git snapshots before and after each change, restorable by
number, name or date, nothing leaving the PC; a failing build or test is fixed and retested up to
three times, keeping only what passes, then reported; deploys to GitHub Pages only, each asked
first; phone web apps, native iPhone apps, Windows desktop apps and games.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from backend.services import snapshots as snaps


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=str(cwd), capture_output=True,
                          text=True, check=True).stdout.strip()


def _repo(folder: Path) -> None:
    _git(folder, "init", "-q")
    _git(folder, "config", "user.name", "Owner")
    _git(folder, "config", "user.email", "owner@example.invalid")


# -- snapshots --------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_snapshot_and_going_back_to_it(tmp_path):
    app = tmp_path / "tip-calculator"
    app.mkdir()
    (app / "index.html").write_bytes(b"<h1>v1</h1>\n")
    (app / "node_modules").mkdir()
    (app / "node_modules" / "big.js").write_text("never kept")
    service = snaps.Snapshots()

    first = await service.take(app, "before: add a tip slider")
    assert first["changed"] and first["number"] == 1 and first["files"] == 1, "node_modules is left out"
    again = await service.take(app, "nothing new")
    assert not again["changed"] and again["number"] == 1

    (app / "index.html").write_bytes(b"<h1>v2</h1>\n")
    (app / "extra.css").write_text("h1 { color: red }")
    second = await service.take(app, "after: add a tip slider")
    assert second["number"] == 2

    done = await service.restore(app, "before the tip slider")
    assert done["restored"]["number"] == 1 and done["verified"]
    assert (app / "index.html").read_bytes() == b"<h1>v1</h1>\n", "byte for byte"
    assert not (app / "extra.css").exists(), "a file made after the snapshot goes"
    assert (app / "node_modules" / "big.js").exists(), "what snapshots leave out is left alone"
    assert done["saved_first"]["number"] == 2, "nothing new since #2: no duplicate is made"

    undone = await service.restore(app, "2")
    assert undone["verified"] and (app / "extra.css").exists() and (app / "index.html").read_bytes() == b"<h1>v2</h1>\n"
    assert undone["saved_first"]["number"] == 3 and undone["saved_first"]["label"] == "before going back to #2"
    listed = await service.list(app)
    assert [s["number"] for s in listed] == [3, 2, 1] and listed[-1]["label"] == "before: add a tip slider"


@pytest.mark.asyncio
async def test_the_owners_own_repository_is_left_exactly_as_it_was(tmp_path):
    project = tmp_path / "game"
    project.mkdir()
    _repo(project)
    (project / "main.py").write_text("print('hi')\n")
    _git(project, "add", "main.py")
    _git(project, "commit", "-q", "-m", "owner's commit")
    (project / "main.py").write_text("print('hi there')\n")
    _git(project, "add", "main.py")                                   # the owner has this staged
    (project / "notes.txt").write_text("half-done idea")             # and this untracked
    head, status, log = _git(project, "rev-parse", "HEAD"), _git(project, "status", "--porcelain"), \
        _git(project, "log", "--oneline")
    service = snaps.Snapshots()

    await service.take(project, "before: refactor")
    (project / "main.py").write_text("print('broken')\n")
    await service.restore(project, "last")

    assert (project / "main.py").read_text() == "print('hi there')\n"
    assert _git(project, "rev-parse", "HEAD") == head and _git(project, "log", "--oneline") == log
    assert _git(project, "status", "--porcelain") == status, "the owner's staged and untracked files as they were"
    assert "refs/orion/snapshots/" in _git(project, "for-each-ref", "--format=%(refname)")
    assert _git(project, "branch", "--list").strip().lstrip("* ") in ("master", "main"), "no new branch"


@pytest.mark.asyncio
async def test_a_project_inside_a_bigger_repository_only_touches_its_own_files(tmp_path):
    _repo(tmp_path)
    (tmp_path / "other.txt").write_text("other project\n")
    app = tmp_path / "apps" / "clock"
    app.mkdir(parents=True)
    (app / "clock.html").write_text("tick\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "start")
    service = snaps.Snapshots()

    await service.take(app, "before: alarms")
    (app / "clock.html").write_text("tick tock\n")
    (tmp_path / "other.txt").write_text("the owner changed this meanwhile\n")
    await service.restore(app, "before alarms")

    assert (app / "clock.html").read_text() == "tick\n"
    assert (tmp_path / "other.txt").read_text() == "the owner changed this meanwhile\n"
    assert [s["scope"] for s in await service.list(app)] == ["apps/clock", "apps/clock"]


def test_snapshots_are_found_the_way_they_are_asked_for(monkeypatch):
    from datetime import datetime, timedelta

    # Midday, always: just after midnight "2 hours ago" really is yesterday.
    class Midday(datetime):
        @classmethod
        def now(cls, tz=None):
            noon = cls(2026, 12, 9, 12, 0)
            return noon if tz is None else noon.astimezone(tz)

    monkeypatch.setattr(snaps, "datetime", Midday)
    now = Midday.now().astimezone()
    listing = [
        {"number": 3, "label": "after: fix the login bug", "when": now.isoformat()},
        {"number": 2, "label": "before: fix the login bug", "when": (now - timedelta(hours=2)).isoformat()},
        {"number": 1, "label": "before: first version", "when": (now - timedelta(days=2)).isoformat()},
    ]
    assert snaps.pick(listing, "")["number"] == 3
    assert snaps.pick(listing, "#2")["number"] == 2
    assert snaps.pick(listing, "the previous one")["number"] == 2
    assert snaps.pick(listing, "before the fix")["number"] == 2
    assert snaps.pick(listing, "the original")["number"] == 1
    assert snaps.pick(listing, "an hour ago")["number"] == 2
    assert snaps.pick(listing, "yesterday")["number"] == 1
    assert snaps.pick(listing, "7") is None and snaps.pick(listing, "the purple one") is None


@pytest.mark.asyncio
async def test_no_snapshots_is_said_not_made_up(tmp_path):
    service = snaps.Snapshots()
    assert await service.list(tmp_path) == []
    with pytest.raises(snaps.SnapshotError):
        await service.restore(tmp_path, "last")


# -- fix and retest -----------------------------------------------------------------------------------------
BROKEN = "def tip(bill, percent):\n    return bill * percent\n"
FIXED = "def tip(bill, percent):\n    return round(bill * percent / 100, 2)\n"
TESTS = ("from calc import tip\n\n\ndef test_tip():\n    assert tip(50, 20) == 10\n\n\n"
         "def test_zero():\n    assert tip(0, 15) == 0\n")


def _python_project(root: Path) -> Path:
    app = root / "tip-calc"
    app.mkdir()
    (app / "pytest.ini").write_text("[pytest]\naddopts = -p no:cacheprovider\n")
    (app / "calc.py").write_text(BROKEN)
    (app / "test_calc.py").write_text(TESTS)
    return app


@pytest.mark.asyncio
async def test_a_failing_test_is_fixed_retested_and_kept(tmp_path):
    from backend.services.autofix import AutoFix, report

    app = _python_project(tmp_path)
    prompts = []

    async def fixer(folder, prompt, attempt):
        prompts.append(prompt)
        (Path(folder) / "calc.py").write_text(FIXED)
        return "tip() multiplied by the percent instead of dividing by 100; it divides now."

    result = await AutoFix(snaps.Snapshots()).run(app, fixer)
    assert result["status"] == "fixed" and len(result["attempts"]) == 1
    assert result["check"]["passed"] == 2 and result["check"]["failed"] == 0, "measured by running the tests"
    assert "assert" in prompts[0] and "Don't delete, skip or loosen" in prompts[0]
    assert (app / "calc.py").read_text() == FIXED
    said = report("tip-calc", result)
    assert said.startswith("🔧 Fixed tip-calc") and "was 1 failing" in said and "⚠️" not in said
    labels = [s["label"] for s in await snaps.Snapshots().list(app)]
    assert "before auto-fix: tests failing" in labels and "auto-fix attempt 1" in labels


@pytest.mark.asyncio
async def test_deleting_the_failing_test_doesnt_count_and_everything_goes_back(tmp_path):
    from backend.services.autofix import AutoFix, report

    app = _python_project(tmp_path)

    async def cheat(folder, prompt, attempt):
        (Path(folder) / "test_calc.py").write_text("def test_zero():\n    assert True\n")
        return "All tests pass now."

    result = await AutoFix(snaps.Snapshots()).run(app, cheat)
    assert result["status"] == "not_fixed" and len(result["attempts"]) == 3
    assert all("fewer test" in t["why_not"] for t in result["attempts"]), "green, but it runs fewer tests"
    assert (app / "test_calc.py").read_text() == TESTS and (app / "calc.py").read_text() == BROKEN, \
        "only a version that passes is kept"
    said = report("tip-calc", result)
    assert said.startswith("❌ I couldn't fix tip-calc in 3 tries") and "back as it was" in said


@pytest.mark.asyncio
async def test_a_fix_that_edits_the_tests_is_kept_only_with_a_warning(tmp_path):
    from backend.services.autofix import AutoFix, report

    app = _python_project(tmp_path)

    async def edits_tests(folder, prompt, attempt):
        (Path(folder) / "test_calc.py").write_text(TESTS.replace("== 10", "== 1000"))
        (Path(folder) / "calc.py").write_text("def tip(bill, percent):\n    return 1000 if bill else 0\n")
        return "Fixed."

    result = await AutoFix(snaps.Snapshots()).run(app, edits_tests)
    assert result["status"] == "fixed" and result["attempts"][0]["tests_changed"] == ["test_calc.py"]
    assert "⚠️ It also changed test files (test_calc.py)" in report("tip-calc", result)


@pytest.mark.asyncio
async def test_stopping_mid_fix_puts_the_project_back(tmp_path):
    from backend.services.autofix import AutoFix

    class JobStopped(Exception):
        pass

    app = _python_project(tmp_path)

    async def stopped_halfway(folder, prompt, attempt):
        (Path(folder) / "calc.py").write_text("half a fi")
        raise JobStopped()

    with pytest.raises(JobStopped):
        await AutoFix(snaps.Snapshots()).run(app, stopped_halfway)
    assert (app / "calc.py").read_text() == BROKEN, "the half-made change is undone (and kept as a snapshot)"


@pytest.mark.asyncio
async def test_nothing_to_check_and_already_passing_are_said_as_they_are(tmp_path):
    from backend.services.autofix import AutoFix, report

    async def never(folder, prompt, attempt):
        raise AssertionError("no fix should be tried")

    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "ideas.txt").write_text("a game about frogs")
    nothing = await AutoFix(snaps.Snapshots()).run(notes, never)
    assert nothing["status"] == "uncheckable" and "no tests, no build" in report("notes", nothing)

    # Inside a folder whose pytest.ini adds -q (ORION's own does), pytest finds no tests and says
    # nothing at all: still "no tests", never a blank failure handed to a fixer.
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -q\n")
    quiet = tmp_path / "projects" / "sim"
    (quiet / "tests").mkdir(parents=True)
    (quiet / "requirements.txt").write_text("")
    (quiet / "tests" / "check_page.py").write_text("print('not a pytest test')\n")
    (quiet / "notes.txt").write_text("a simulation")
    silent = await AutoFix(snaps.Snapshots()).run(quiet, never)
    assert silent["status"] == "uncheckable", silent

    app = _python_project(tmp_path)
    (app / "calc.py").write_text(FIXED)
    passing = await AutoFix(snaps.Snapshots()).run(app, never)
    assert passing["status"] == "passing" and report("tip-calc", passing).startswith("✅ tip-calc")
    assert await snaps.Snapshots().list(app) == [], "nothing changed, so nothing was snapshotted"
