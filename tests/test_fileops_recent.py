"""Recently changed files: the walk runs off the event loop and stops at its time limit."""
import asyncio
import os
import time
from types import SimpleNamespace

from backend.services.fileops import FileOpsService


def _service(tmp_path):
    return FileOpsService(db=None, settings=SimpleNamespace(FILE_ROOTS=[str(tmp_path)]))


def _home(tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return home


def _files(tmp_path, n):
    for i in range(n):
        folder = tmp_path / f"d{i % 5}"
        folder.mkdir(exist_ok=True)
        (folder / f"f{i}.txt").write_text("x")


async def test_recent_files_are_listed_newest_first(tmp_path):
    _files(tmp_path, 3)
    old = tmp_path / "d0" / "f0.txt"
    os.utime(old, (time.time() - 10 * 86400,) * 2)              # outside the last day
    newest = tmp_path / "d2" / "f2.txt"
    os.utime(newest, (time.time() + 5,) * 2)
    result = await _service(tmp_path).recent_files(hours=24)
    assert result["partial"] is False and result["total"] == 2
    assert result["files"][0]["path"] == str(newest)


async def test_the_walk_stops_at_its_time_limit(tmp_path, monkeypatch):
    from backend.services import fileops
    _files(tmp_path, 40)
    clock = iter(range(10_000))                                  # one "second" per look at the clock
    monkeypatch.setattr(fileops.time, "monotonic", lambda: next(clock))
    result = await _service(tmp_path).recent_files(hours=24, seconds=5)
    assert result["partial"] is True and 0 < result["total"] < 40


async def test_the_walk_does_not_hold_up_jarvis(tmp_path, monkeypatch):
    _files(tmp_path, 3)
    service = _service(tmp_path)
    real_walk = service._walk

    def slow_walk(root, max_files=0):
        time.sleep(0.5)                                          # a big folder
        yield from real_walk(root, max_files)
    monkeypatch.setattr(service, "_walk", slow_walk)
    ticks = []

    async def heartbeat():
        for _ in range(4):
            ticks.append(time.monotonic())
            await asyncio.sleep(0.05)
    started = time.monotonic()
    await asyncio.gather(service.recent_files(hours=24), heartbeat())
    assert ticks[-1] - started < 0.4                             # the loop kept running meanwhile


def test_the_walk_matches_os_walk(tmp_path):
    """Same files, same order and the same skips as the os.walk it replaced."""
    import os
    from backend.services.fileops import SKIP_DIRS
    for rel in ["a.txt", "b/c.txt", "b/d/e.txt", "b/node_modules/x.js", ".hidden/y.txt", "f/.dot.txt", "z.txt"]:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    expected = []
    for base, dirs, names in os.walk(tmp_path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        expected += [os.path.join(base, n) for n in names]
    found = [str(p) for p, _stat in _service(tmp_path)._walk(tmp_path)]
    assert found == expected and len(found) == 5
    assert [str(p) for p, _ in _service(tmp_path)._walk(tmp_path, max_files=2)] == expected[:2]


async def test_what_files_did_i_change(tmp_path, registry, everything_granted):
    """The spoken question: today's work, newest first, without clutter, and yesterday's apart."""
    from datetime import datetime, timedelta
    from backend.ai.tools import file_tools

    file_tools.register(registry)
    tmp_path = _home(tmp_path)                                   # away from the test's own database
    registry.context._services["fileops"] = _service(tmp_path)
    now = datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    work = tmp_path / "Taxes"
    work.mkdir()
    for name, moment in [("budget.xlsx", now - timedelta(seconds=30)), ("letter.docx", now - timedelta(seconds=60)),
                         ("~$budget.xlsx", now), ("desktop.ini", now), ("old-plan.docx", midnight - timedelta(hours=2)),
                         ("ancient.txt", midnight - timedelta(days=9))]:
        path = work / name
        path.write_text("x")
        os.utime(path, (moment.timestamp(),) * 2)
    if now - midnight < timedelta(minutes=2):
        return                                                   # just past midnight: "today" is too short to test
    today = await registry.dispatch("recently_changed_files", {"when": "today"})
    assert today.ok and today.data["total"] == 2
    assert today.message.startswith("You changed 2 files today, newest first:")
    assert today.message.index("budget.xlsx") < today.message.index("letter.docx")
    assert "~$" not in today.message and "desktop.ini" not in today.message
    yesterday = await registry.dispatch("recently_changed_files", {"when": "yesterday"})
    assert yesterday.data["total"] == 1 and "old-plan.docx" in yesterday.message and "yesterday" in yesterday.message
    week = await registry.dispatch("recently_changed_files", {"hours": 24 * 3})
    assert "in the last 3 days" in week.message and "ancient.txt" not in week.message


async def test_nothing_changed_is_said_plainly(tmp_path, registry, everything_granted):
    from backend.ai.tools import file_tools

    file_tools.register(registry)
    tmp_path = _home(tmp_path)                                   # away from the test's own database
    registry.context._services["fileops"] = _service(tmp_path)
    nothing = await registry.dispatch("recently_changed_files", {"hours": 5})
    assert nothing.ok and nothing.message == ("You haven't changed any files in the last 5 hours in the folders "
                                              "I can look in.")


def test_spans_and_times():
    from datetime import datetime
    from backend.ai.tools.file_tools import _clutter, _span, _when

    now = datetime(2026, 12, 9, 15, 30)                          # a Wednesday
    assert _span("this week", 0, now)[0] == datetime(2026, 12, 7)
    assert _span("yesterday", 0, now)[:2] == (datetime(2026, 12, 8), datetime(2026, 12, 9))
    assert _span("", 48, now)[2] == "in the last 2 days" and _span("", 5, now)[2] == "in the last 5 hours"
    assert _when(datetime(2026, 12, 9, 0, 5), now) == "12:05 am"
    assert _when(datetime(2026, 12, 8, 14, 0), now) == "yesterday 2:00 pm"
    assert _when(datetime(2026, 12, 1, 9, 7), now) == "Tue 1 Dec 9:07 am"
    assert _clutter("C:/x/~$report.docx") and _clutter("C:/x/setup.log") and not _clutter("C:/x/report.docx")
    assert _clutter("C:/x/app.db-wal") and not _clutter("C:/x/app.db")


def _opening(monkeypatch, verdict="fine"):
    """Nothing is really opened in a test: record it instead. The safety check answers `verdict`."""
    from pathlib import Path
    from backend.ai.tools import browser_data_tools
    from backend.services import file_check

    opened = []
    monkeypatch.setattr(browser_data_tools, "_open_file", lambda path, show: opened.append((Path(path).name, show)))
    monkeypatch.setattr(file_check, "check", lambda path, scan=True: {
        "name": Path(path).name, "verdict": verdict,
        "signals": [{"level": verdict, "says": "Windows Defender found Test.Virus"}] if verdict != "fine" else []})
    return opened


def _made(folder, names_and_ages):
    folder.mkdir(exist_ok=True)
    for name, age in names_and_ages:
        path = folder / name
        path.write_text("x")
        os.utime(path, (time.time() - age,) * 2)


async def test_open_the_file_i_was_working_on(tmp_path, registry, everything_granted, monkeypatch):
    from backend.ai.tools import file_tools

    file_tools.register(registry)
    tmp_path = _home(tmp_path)                                   # away from the test's own database
    registry.context._services["fileops"] = _service(tmp_path)
    opened = _opening(monkeypatch)
    _made(tmp_path / "Work", [("notes.txt", 300), ("budget.xlsx", 120), ("~$budget.xlsx", 10),
                              ("old.pptx", 3 * 86400)])
    newest = await registry.dispatch("open_recent_file", {})
    assert newest.ok and newest.message.startswith("Opened **budget.xlsx** (in ")
    named = await registry.dispatch("open_recent_file", {"match": "the notes file"})
    kind = await registry.dispatch("open_recent_file", {"match": "presentation"})
    shown = await registry.dispatch("open_recent_file", {"match": "spreadsheet", "show": True})
    assert named.ok and kind.ok and shown.message.startswith("Showing **budget.xlsx** in its folder")
    assert opened == [("budget.xlsx", False), ("notes.txt", False), ("old.pptx", False), ("budget.xlsx", True)]
    missing = await registry.dispatch("open_recent_file", {"match": "video"})
    assert not missing.ok and missing.message == ("I can't find a file you changed in the last two weeks "
                                                  "that matches “video”.")


async def test_a_program_is_only_shown_and_a_flagged_file_never_opened(tmp_path, registry, everything_granted,
                                                                      monkeypatch):
    from backend.ai.tools import file_tools

    file_tools.register(registry)
    tmp_path = _home(tmp_path)                                   # away from the test's own database
    registry.context._services["fileops"] = _service(tmp_path)
    opened = _opening(monkeypatch)
    _made(tmp_path / "Work", [("setup.ps1", 5), ("report.docx", 60)])
    script = await registry.dispatch("open_recent_file", {})
    assert script.ok and "is a program or script, so I've shown it in its folder" in script.message
    assert opened == [("setup.ps1", True)]                       # shown, not run
    opened = _opening(monkeypatch, verdict="danger")
    flagged = await registry.dispatch("open_recent_file", {"match": "report"})
    assert not flagged.ok and flagged.message.startswith("⛔ Don't open “report.docx”") and opened == []
