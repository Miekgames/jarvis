"""What you worked on (3.0, item 1): read from the window titles, kept with each day, pulled up again and acted on."""
from __future__ import annotations

import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools import worked_on_tools as tools
from backend.ai.tools.assist_phrases import assist_said
from backend.ai.tools.days_tools import days_said
from backend.ai.tools.worked_on_tools import follow_up_said, work_said
from backend.core.util import iso
from backend.services import work_log
from backend.services.days import Days
from backend.services.work_log import lnk_target, thing_of, work_of

TODAY = datetime.now().astimezone().date()
YESTERDAY = TODAY - timedelta(days=1)


def _at(day, hour, minute=0):
    moment = datetime.combine(day, datetime.min.time()).astimezone().replace(hour=hour, minute=minute)
    return iso(moment.astimezone(timezone.utc))


async def _window(db, day, hour, app, title, seconds, category="productivity", idle=0, minute=0):
    await db.execute("INSERT INTO focus_sessions (id, app, title, category, started_at, ended_at, seconds, idle)"
                     " VALUES (?,?,?,?,?,?,?,?)", (f"f{day}{hour}{minute}{app}{title}", app, title, category,
                                                   _at(day, hour, minute), _at(day, hour, minute), seconds, idle))


# -- reading a window title ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("app, title, category, kind, name", [
    ("winword", "essay.docx - Word", "productivity", "file", "essay.docx"),
    ("winword", "History essay [Compatibility Mode] - Word", "productivity", "file", "History essay"),
    ("excel", "budget.xlsx - Saved to this PC - Excel", "productivity", "file", "budget.xlsx"),
    ("code", "● main.py - snake-game - Visual Studio Code", "development", "project", "snake-game"),
    ("code", "snake-game - Visual Studio Code", "development", "project", "snake-game"),
    ("pycharm64", "snake-game – main.py", "development", "project", "snake-game"),
    ("photoshop", "logo.psd @ 66.7% (Layer 1, RGB/8)", "creative", "file", "logo.psd"),
    ("chrome", "History essay - Google Docs - Google Chrome", "browser", "page", "History essay"),
    ("msedge", "Budget - Google Sheets and 2 more pages - Personal - Microsoft\u200b Edge", "browser", "page", "Budget"),
    ("chrome", "GitHub - Sam/robot-arm: Arm code - Google Chrome", "browser", "page", "Sam/robot-arm"),
    ("chrome", "My poster - Instagram Post - Canva - Google Chrome", "browser", "page", "My poster"),
])
def test_what_a_title_names(app, title, category, kind, name):
    found = thing_of(app, title, category)
    assert found and found["kind"] == kind and found["name"] == name


@pytest.mark.parametrize("app, title, category", [
    ("winword", "Document1 - Word", "productivity"), ("code", "Welcome - Visual Studio Code", "development"),
    ("code", "Untitled-1 - Visual Studio Code", "development"), ("chrome", "YouTube - Google Chrome", "browser"),
    ("chrome", "AC/DC: Back in Black - YouTube - Google Chrome", "browser"), ("chrome", "JARVIS - Google Chrome", "browser"),
    ("discord", "general - Discord", "communication"), ("steam", "Steam", "gaming"), ("spotify", "Spotify Premium", "media"),
])
def test_what_isnt_work(app, title, category):
    assert thing_of(app, title, category) is None


def test_a_full_path_in_the_title_is_kept():
    found = thing_of("blender", "Blender [C:\\Models\\rocket.blend]", "creative")
    assert found["name"] == "rocket.blend" and found["path"] == "C:\\Models\\rocket.blend"


def test_a_day_adds_up_by_thing():
    rows = [
        {"app": "winword", "title": "essay.docx - Word", "category": "productivity", "started_at": "2026-12-21T10:00", "seconds": 1800},
        {"app": "winword", "title": "*essay.docx - Word", "category": "productivity", "started_at": "2026-12-21T14:00", "seconds": 1200},
        {"app": "code", "title": "main.py - snake-game - Visual Studio Code", "category": "development",
         "started_at": "2026-12-21T11:00", "seconds": 900},
        {"app": "code", "title": "board.py - snake-game - Visual Studio Code", "category": "development",
         "started_at": "2026-12-21T12:00", "seconds": 600},
        {"app": "excel", "title": "budget.xlsx - Excel", "category": "productivity", "started_at": "2026-12-21T13:00", "seconds": 60},
        {"app": "winword", "title": "notes.docx - Word", "category": "productivity", "started_at": "2026-12-21T15:00",
         "seconds": 4000, "idle": 1},
        {"app": "discord", "title": "general - Discord", "category": "communication", "started_at": "2026-12-21T16:00", "seconds": 9000},
    ]
    found = work_of(rows)
    assert [f["name"] for f in found] == ["essay.docx", "snake-game"], "a minute isn't working on it; idle and chat don't count"
    assert found[0]["seconds"] == 3000 and found[0]["first"] == "2026-12-21T10:00" and found[0]["last"] == "2026-12-21T14:00"
    assert found[1]["file"] == "board.py", "a project remembers the last file open in it"
    assert work_log.said_item(found[0]) == "**essay.docx** in Word (50 min)"
    assert work_log.said_item(found[1]) == "**snake-game** in VS Code (board.py, 25 min)"


def test_how_well_words_fit():
    essay = {"name": "History essay.docx", "app": "Word", "kind": "file"}
    game = {"name": "snake-game", "app": "VS Code", "kind": "project"}
    assert work_log.matches(essay, "essay") > 0 and work_log.matches(essay, "the history essay") > work_log.matches(essay, "essay")
    assert work_log.matches(game, "snake game") > 0 and work_log.matches(game, "essay") == 0
    assert work_log.matches({"name": "budget.xlsx", "app": "Excel"}, "spreadsheet") > 0


# -- where it is on disk -----------------------------------------------------------------------------------------------------
def _shortcut(target: str, unicode: bool = True) -> bytes:
    """A minimal Windows shortcut (MS-SHLLINK) whose LinkInfo points at `target`."""
    header = bytearray(0x4C)
    header[0:4] = b"\x4c\x00\x00\x00"
    struct.pack_into("<I", header, 0x14, 0x2)                       # HasLinkInfo only
    ansi = target.encode("latin-1", "replace") + b"\x00"
    wide = target.encode("utf-16-le") + b"\x00\x00"
    head = 0x24 if unicode else 0x1C
    volume = b"\x10\x00\x00\x00" + b"\x00" * 12
    local = head + len(volume)
    suffix = local + len(ansi)
    local_unicode = suffix + 1
    body = volume + ansi + b"\x00" + (wide if unicode else b"")
    size = head + len(body)
    info = struct.pack("<7I", size, head, 0x1, head, local, 0, suffix)
    if unicode:
        info += struct.pack("<2I", local_unicode, 0)
    return bytes(header) + info + body


def test_a_shortcut_says_where_its_file_is(tmp_path):
    for unicode in (True, False):
        link = tmp_path / f"essay{unicode}.docx.lnk"
        link.write_bytes(_shortcut("C:\\Docs\\essay.docx", unicode))
        assert lnk_target(link) == "C:\\Docs\\essay.docx"
    junk = tmp_path / "junk.lnk"
    junk.write_bytes(b"not a shortcut")
    assert lnk_target(junk) is None


def test_found_through_windows_recent_list(tmp_path):
    real = tmp_path / "Docs" / "History essay.docx"
    real.parent.mkdir()
    real.write_text("x")
    recent = tmp_path / "Recent"
    recent.mkdir()
    (recent / "History essay.docx.lnk").write_bytes(_shortcut(str(real)))
    (recent / "other.docx.lnk").write_bytes(_shortcut(str(tmp_path / "gone.docx")))
    assert work_log.find_path({"name": "History essay", "kind": "file"}, None, recent) == str(real), "Word hides .docx"
    assert work_log.find_path({"name": "other.docx", "kind": "file"}, None, recent) is None, "it must still be there"
    assert work_log.find_path({"name": "x", "kind": "page", "url": "https://x"}, None, recent) is None


def test_found_by_name_in_the_folders_it_may_look_in(tmp_path):
    from backend.services.fileops import FileOpsService

    (tmp_path / "School").mkdir()
    (tmp_path / "School" / "essay.docx").write_text("x")
    (tmp_path / "code" / "snake-game" / "src").mkdir(parents=True)
    (tmp_path / "code" / "snake-game" / "src" / "main.py").write_text("x")
    ops = FileOpsService.__new__(FileOpsService)
    ops._roots = lambda: [tmp_path]
    assert ops.find_named("essay") == str(tmp_path / "School" / "essay.docx")
    assert ops.find_named("snake-game", folder=True) == str(tmp_path / "code" / "snake-game")
    assert ops.find_named("nothing-like-it") is None


# -- kept with the day ---------------------------------------------------------------------------------------------------------
@pytest.fixture
async def days(db, settings_store):
    kept = Days(db, settings_store, None, None)
    kept.fileops = None
    return kept


async def test_kept_with_the_day_and_said_back(db, days):
    await _window(db, YESTERDAY, 10, "winword", "essay.docx - Word", 3600)
    await _window(db, YESTERDAY, 13, "code", "main.py - snake-game - Visual Studio Code", 1500, "development")
    await _window(db, YESTERDAY, 15, "chrome", "YouTube - Google Chrome", 5000, "browser")
    made = await days.make(YESTERDAY.isoformat(), use_model=False)
    assert made is not None, "a day of work with no chat is still written up"
    assert [w["name"] for w in made["work"]] == ["essay.docx", "snake-game"]
    assert "Worked on yesterday: essay.docx (Word, 1 h)" in await days.context_block()
    assert [w["name"] for w in await days.worked_on(YESTERDAY.isoformat(), TODAY.isoformat())] == ["essay.docx", "snake-game"]
    await days.forget(YESTERDAY.isoformat(), YESTERDAY.isoformat())
    assert await days.worked_on(YESTERDAY.isoformat(), YESTERDAY.isoformat()) == [], "forgetting the day forgets its work"


async def test_today_so_far_and_memory_off(db, days):
    await _window(db, TODAY, 0, "excel", "budget.xlsx - Excel", 900, minute=1)
    assert [w["name"] for w in (await days.today())["work"]] == ["budget.xlsx"]

    class Off:
        async def enabled(self):
            return False

    days.memory = Off()
    assert await days.worked_on(TODAY.isoformat(), TODAY.isoformat()) == []


async def test_catching_up_writes_up_a_day_with_only_work(db, days):
    await _window(db, YESTERDAY, 9, "winword", "report.docx - Word", 1800)
    assert await days.catch_up() == 1
    assert (await days.get(YESTERDAY.isoformat(), make=False))["work"][0]["name"] == "report.docx"


# -- what's said ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, tool, arguments", [
    ("pick up where I left off", "open_worked_on", {}),
    ("Jarvis, let's pick up where we left off", "open_worked_on", {}),
    ("open what I was working on yesterday", "open_worked_on", {"when": "yesterday"}),
    ("open the last thing I worked on", "open_worked_on", {}),
    ("pull up the essay I worked on on Tuesday", "open_worked_on", {"what": "essay", "when": "on Tuesday"}),
    ("pull up my budget spreadsheet that I worked on yesterday", "open_worked_on", {"what": "budget spreadsheet", "when": "yesterday"}),
    ("open everything I worked on yesterday", "open_worked_on", {"all": True, "when": "yesterday"}),
    ("set me up like yesterday", "open_worked_on", {"all": True, "when": "yesterday"}),
    ("what have I been working on?", "worked_on", {}),
    ("where did I leave off?", "worked_on", {}),
    ("what was I working on yesterday?", "worked_on", {"when": "yesterday"}),
    ("what did I work on last week?", "worked_on", {"when": "last week"}),
])
async def test_phrases(said, tool, arguments):
    assert await assist_said(said, {}) == (tool, arguments)


@pytest.mark.parametrize("said", ["I was working on my essay", "open spotify", "open the second one", "summarize it",
                                  "what did we talk about yesterday?", "open the essay"])
def test_not_work_phrases(said):
    assert work_said(said) is None


def test_the_rest_of_the_day_is_still_the_days():
    assert days_said("what did we talk about yesterday?") == ("earlier_days", {"when": "yesterday"})
    assert days_said("what did I do on Monday?") == ("earlier_days", {"when": "on Monday"})


@pytest.mark.parametrize("said, arguments", [
    ("open the second one", {"action": "open", "number": 2}), ("open number 3", {"action": "open", "number": 3}),
    ("open the last one", {"action": "open", "number": -1}), ("open it", {"action": "open"}),
    ("summarize it", {"action": "summarize"}), ("what's in it?", {"action": "summarize"}),
    ("send it to my phone", {"action": "send", "device": "phone"}), ("show it in its folder", {"action": "show"}),
    ("remind me to finish it tomorrow at 5", {"action": "remind", "doing": "finish", "when": "tomorrow at 5"}),
    ("how long did I spend on it?", {"action": "time"}),
])
def test_follow_ups(said, arguments):
    assert follow_up_said(said) == ("work_follow_up", arguments)


def test_follow_ups_only_right_after_work():
    """"Summarize it" goes to work only when the last command in that conversation listed or pulled up work."""
    from backend.ai.orchestrator import Orchestrator

    called = []

    class Registry:
        def get(self, name):
            return True

        async def dispatch(self, tool, arguments, conversation_id=None):
            called.append((tool, arguments, conversation_id))
            return SimpleNamespace(ok=True, message="Here's what it says.", meta={}, data=None)

    owner = SimpleNamespace(registry=Registry(), _last_tool={"c1": "open_worked_on", "c2": "summarise_inbox"})
    import asyncio
    assert asyncio.run(Orchestrator._plain_work(owner, "summarize it", "c2")) is None, "not after something else"
    assert asyncio.run(Orchestrator._plain_work(owner, "summarize it", "c1")) == "Here's what it says."
    assert called == [("work_follow_up", {"action": "summarize"}, "c1")]
    assert owner._last_tool["c1"] == "work_follow_up", "and the next follow-up still counts"
    assert asyncio.run(Orchestrator._plain_work(owner, "send it to my phone", "c1")) is not None


# -- the commands ---------------------------------------------------------------------------------------------------------------
@pytest.fixture
def opened(monkeypatch):
    seen = []
    monkeypatch.setattr(tools, "_start_file", lambda path, show: seen.append(("file", path, show)))
    monkeypatch.setattr(tools, "_start_folder", lambda path, app, show=False: seen.append(("folder", path, app)) or "VS Code")
    monkeypatch.setattr(work_log, "recent_folder", lambda: None)

    from backend.systemmon import apps

    class Launcher:
        def open_site(self, url):
            seen.append(("site", url))
            return {"ok": True, "message": "Opened (pretend).", "url": url}

    monkeypatch.setattr(apps, "shared_launcher", lambda: Launcher())
    return seen


@pytest.fixture
async def world(db, settings_store, days, tmp_path, opened):
    essay = tmp_path / "essay.docx"
    essay.write_text("The French Revolution began in 1789.")
    two_days = TODAY - timedelta(days=2)
    await _window(db, two_days, 10, "chrome", "History essay - Google Docs - Google Chrome", 1200, "browser")
    await _window(db, YESTERDAY, 9, "blender", f"Blender [{tmp_path}\\rocket.blend]", 900, "creative")
    await _window(db, YESTERDAY, 10, "winword", f"{essay}", 3000)                   # a title with the whole path
    await _window(db, YESTERDAY, 14, "code", "main.py - snake-game - Visual Studio Code", 1500, "development")
    await days.make(two_days.isoformat(), use_model=False)
    await days.make(YESTERDAY.isoformat(), use_model=False)
    (tmp_path / "snake-game").mkdir()
    registry = build_registry({"db": db, "settings_store": settings_store, "days": days})
    return {"registry": registry, "essay": essay, "seen": opened, "tmp": tmp_path}


async def test_listing_then_opening_one(world, monkeypatch):
    registry = world["registry"]
    listed = await registry.dispatch("worked_on", {}, conversation_id="c1")
    assert listed.ok and "1. **essay.docx** in Word (50 min)" in listed.message and "Yesterday:" in listed.message
    assert "**History essay** in Google Docs (20 min)" in listed.message
    picked = await registry.dispatch("work_follow_up", {"action": "open", "number": 1}, conversation_id="c1")
    assert picked.ok and "Opened **essay.docx**" in picked.message
    assert world["seen"] == [("file", str(world["essay"]), False)]
    long = await registry.dispatch("work_follow_up", {"action": "time"}, conversation_id="c1")
    assert "50 min on **essay.docx** yesterday" in long.message
    other = await registry.dispatch("work_follow_up", {"action": "open", "number": 7}, conversation_id="c1")
    assert not other.ok and "only" in other.message
    fresh = await registry.dispatch("work_follow_up", {"action": "summarize"}, conversation_id="someone-else")
    assert not fresh.ok and "Which one" in fresh.message, "another conversation has nothing pulled up"


async def test_pick_up_where_i_left_off_opens_the_last_thing(world, monkeypatch):
    monkeypatch.setattr(work_log, "find_path", lambda item, *a, **k: str(world["tmp"] / "snake-game")
                        if item["kind"] == "project" else (item.get("path") if Path(item.get("path") or "-").is_file() else None))
    result = await world["registry"].dispatch("open_worked_on", {}, conversation_id="c2")
    assert result.ok and "Opened **snake-game** in VS Code" in result.message and "last in main.py" in result.message
    assert world["seen"][-1] == ("folder", str(world["tmp"] / "snake-game"), "VS Code")


async def test_by_name_and_day(world):
    registry = world["registry"]
    result = await registry.dispatch("open_worked_on", {"what": "essay", "when": "yesterday"}, conversation_id="c3")
    assert result.ok and "essay.docx" in result.message
    page = await registry.dispatch("open_worked_on", {"what": "history essay", "when": "2 days ago"}, conversation_id="c3")
    assert page.ok and "Opened Google Docs: **History essay**" in page.message
    assert world["seen"][-1] == ("site", "https://docs.google.com/document/u/0/")
    missing = await registry.dispatch("open_worked_on", {"what": "tax return"}, conversation_id="c3")
    assert not missing.ok and "can't find “tax return”" in missing.message and "essay.docx" in missing.message


async def test_a_thing_that_was_moved_is_said_not_guessed(world):
    rocket = await world["registry"].dispatch("open_worked_on", {"what": "rocket"}, conversation_id="c4")
    assert not rocket.ok and "can't find it now" in rocket.message, "rocket.blend isn't there any more"
    assert not [s for s in world["seen"] if "rocket" in str(s)]


async def test_everything_from_a_day(world, monkeypatch):
    monkeypatch.setattr(work_log, "find_path", lambda item, *a, **k: str(world["tmp"] / "snake-game")
                        if item["kind"] == "project" else (item.get("path") if Path(item.get("path") or "-").is_file() else None))
    result = await world["registry"].dispatch("open_worked_on", {"all": True, "when": "yesterday"}, conversation_id="c5")
    assert result.data["opened"] == 2 and "From yesterday, 2 of 3 opened" in result.message
    assert "Not opened: You worked on **rocket.blend**" in result.message


async def test_acting_on_it_goes_through_the_right_command(world, monkeypatch):
    registry = world["registry"]
    asked = []
    real = registry.dispatch

    async def watch(tool, arguments, conversation_id=None, **kw):
        if tool in ("summarise_document", "send_file_to_device", "set_reminder"):
            asked.append((tool, arguments))
            return SimpleNamespace(ok=True, message=f"({tool})", data=None, meta={})
        return await real(tool, arguments, conversation_id=conversation_id, **kw)

    monkeypatch.setattr(registry, "dispatch", watch)
    await registry.dispatch("open_worked_on", {"what": "essay"}, conversation_id="c6")
    await registry.dispatch("work_follow_up", {"action": "summarize"}, conversation_id="c6")
    await registry.dispatch("work_follow_up", {"action": "send", "device": "phone"}, conversation_id="c6")
    await registry.dispatch("work_follow_up", {"action": "remind", "doing": "finish", "when": "tomorrow at 5"}, conversation_id="c6")
    essay = str(world["essay"])
    assert asked == [("summarise_document", {"path": essay}), ("send_file_to_device", {"path": essay, "device": "phone"}),
                     ("set_reminder", {"text": "Finish essay.docx", "when": "tomorrow at 5"})]
    await registry.dispatch("open_worked_on", {"what": "history essay"}, conversation_id="c7")
    page = await registry.dispatch("work_follow_up", {"action": "summarize"}, conversation_id="c7")
    assert not page.ok and "not a file on this PC" in page.message


async def test_nothing_remembered_falls_back_to_the_last_changed_file(db, settings_store, days, opened):
    registry = build_registry({"db": db, "settings_store": settings_store, "days": days})
    await settings_store.set("awareness", {"enabled": False})
    listed = await registry.dispatch("worked_on", {})
    assert listed.ok and "noting which window you're in is off" in listed.message
    result = await registry.dispatch("open_worked_on", {})
    assert "went by the file you changed last" in result.message


def test_a_routine_can_use_it():
    """Item 3: a routine's steps run as if said, so they can pull up past work and act on it."""
    from backend.services.chains import split, understood

    phrase, steps = understood("when I say back to school, pick up where I left off, then send it to my phone and "
                               "start study mode for 45 minutes")
    assert phrase == "back to school"
    assert steps[:2] == ["pick up where I left off", "send it to my phone"]
    assert split("open everything I worked on yesterday and then play my study playlist")[0] == \
        "open everything I worked on yesterday"
