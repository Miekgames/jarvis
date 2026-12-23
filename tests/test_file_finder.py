"""The file finder (3.0, the owner's list 23): a file found from how it's described. Pretend files in a temp folder;
the real Windows search index, the real folders and real files are never touched (the index is stubbed)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from backend.services import file_finder
from backend.services.file_finder import FileFinder, index_query, parse, said_about

NOW = datetime.now()


def _file(folder: Path, name: str, days_ago: float = 0.0, size: int = 1200) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"x" * size)
    moment = (NOW - timedelta(days=days_ago)).timestamp()
    os.utime(path, (moment, moment))
    return path


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    _file(home / "Documents" / "School", "Math_HW_week3.docx", days_ago=2)
    _file(home / "Documents" / "School", "Math_HW_week1.docx", days_ago=16)
    _file(home / "Documents" / "School", "english essay draft.docx", days_ago=1)
    _file(home / "Documents", "mathsNotes.txt", days_ago=3)
    _file(home / "Downloads", "bank statement.pdf", days_ago=NOW.weekday() + 3)      # last week
    _file(home / "Downloads", "flight-ticket.pdf", days_ago=0.01)                  # today
    _file(home / "Downloads", "IMG_2041.jpg", days_ago=1)                          # yesterday
    _file(home / "Documents", "Budget2026.xlsx", days_ago=5)
    _file(home / "Documents", "~$Budget2026.xlsx", days_ago=0.01)                  # Office's lock file: clutter
    _file(home / "node_modules" / "pkg", "math.js", days_ago=0.01)                 # skipped folder
    return home


def _finder(home: Path, index=lambda asked, roots: None) -> FileFinder:
    return FileFinder(SimpleNamespace(user_roots=[home], roots=[home], allowed=[]), index=index)


async def test_maths_homework_finds_math_hw_newest_first(tmp_path):
    finder = _finder(_home(tmp_path))
    result = await finder.find("find my maths homework")
    names = [i["name"] for i in result["items"]]
    assert names == ["Math_HW_week3.docx", "Math_HW_week1.docx"]
    assert result["how"] == "walk" and not result["close"]
    assert result["items"][0]["folder"].replace("\\", "/").endswith("Documents/School")
    text = said_about(result)
    assert text.startswith("Found 2 files") and "1. **Math_HW_week3.docx**" in text and "open the first one" in text


async def test_kind_time_and_folder(tmp_path):
    finder = _finder(_home(tmp_path))
    pdf = await finder.find("the PDF I downloaded last week")
    assert [i["name"] for i in pdf["items"]] == ["bank statement.pdf"]
    assert said_about(pdf).startswith("Found it (last week):")
    photo = await finder.find("photos from yesterday in Downloads")
    assert [i["name"] for i in photo["items"]] == ["IMG_2041.jpg"]
    sheet = await finder.find("where's the budget spreadsheet")
    assert [i["name"] for i in sheet["items"]] == ["Budget2026.xlsx"]              # not Office's ~$ lock file


async def test_close_matches_are_said_to_be_close_and_nothing_is_said_plainly(tmp_path):
    finder = _finder(_home(tmp_path))
    close = await finder.find("english homework essay")
    assert close["items"] and close["items"][0]["name"] == "english essay draft.docx"
    assert close["close"] and said_about(close).startswith("Nothing matched every word; the closest are:")
    assert close["items"][1]["name"] == "Math_HW_week3.docx"           # "homework" (HW), not "english"; newest
    none = await finder.find("tax return from 1999")
    assert none["items"] == [] and said_about(none).startswith("I couldn't find a file matching")


async def test_the_index_answers_first_and_its_query_stays_inside_the_allowed_folders(tmp_path):
    home = _home(tmp_path)
    asked_roots = []

    def index(asked, roots):
        asked_roots.extend(roots)
        path = home / "Documents" / "School" / "Math_HW_week3.docx"
        stat = path.stat()
        return [{"path": str(path), "name": path.name, "modified": stat.st_mtime, "size": stat.st_size,
                 "fit": 1.0, "missing": 0}]

    result = await _finder(home, index).find("maths homework")
    assert result["how"] == "index" and [i["name"] for i in result["items"]] == ["Math_HW_week3.docx"]
    assert asked_roots == [home]
    sql = index_query(parse("the PDF I downloaded last week"), [Path("C:/Users/Sam")])
    assert "SCOPE='file:C:/Users/Sam'" in sql and "(System.FileExtension = '.pdf')" in sql and " IN (" not in sql
    assert "System.DateModified >= '" in sql and "System.DateModified < '" in sql
    sql = index_query(parse("maths homework"), [Path("C:/Users/Sam")])
    assert "System.FileName LIKE '%math%'" in sql and "System.FileName LIKE '%hw%'" in sql
    assert "LIKE '%o''brien%'" in index_query(parse("o'brien's notes"), [Path("C:/x")])   # quotes doubled


async def test_an_empty_index_answer_still_walks_another_drive(tmp_path):
    home = _home(tmp_path)
    result = await _finder(home, index=lambda asked, roots: []).find("maths homework")
    assert result["how"] == "walk" and result["items"]


async def test_a_folder_it_cant_look_in_is_said(tmp_path):
    home = tmp_path / "empty-home"
    home.mkdir()
    result = await _finder(home).find("photos in my OneDrive")
    assert result["items"] == [] and "isn't one JARVIS can look in" in said_about(result)


async def test_the_tools_show_the_card_and_open_by_number(tmp_path, monkeypatch):
    from backend.ai.tools import browser_data_tools, file_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core.events import bus
    from backend.services import file_check

    home = _home(tmp_path)
    finder = _finder(home)
    published, opened, audited = [], [], []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, source="": published.append((name, data)))
    monkeypatch.setattr(browser_data_tools, "_open_file", lambda path, show: opened.append((Path(path).name, show)))
    monkeypatch.setattr(file_check, "check", lambda path, scan=True: {"verdict": "safe"})

    async def record(action, subject="", detail=None):
        audited.append((action, subject, detail))

    registry = ToolRegistry(ToolContext(file_finder=finder, files=SimpleNamespace(), audit=SimpleNamespace(record=record)))
    file_tools.register(registry)
    found = await registry.get("find_files").handler(registry.context, pattern="maths homework")
    assert found.ok and found.data["count"] == 2
    card = [d for n, d in published if n == "files.found"][-1]
    assert [i["name"] for i in card["items"]] == ["Math_HW_week3.docx", "Math_HW_week1.docx"]
    assert all("path" not in i for i in card["items"])                       # the screen gets no paths to send back
    done = await registry.get("open_found_file").handler(registry.context, number=2)
    assert done.ok and opened[-1] == ("Math_HW_week1.docx", False) and "Opened" in done.message
    shown = await registry.get("open_found_file").handler(registry.context, number=1, show=True)
    assert shown.ok and opened[-1] == ("Math_HW_week3.docx", True)
    assert audited and audited[-1][0] == "file.open" and audited[-1][2]["found"] is True
    missing = await registry.get("open_found_file").handler(registry.context, number=9)
    assert not missing.ok and "Ask me to find it first" in missing.message


async def test_a_program_is_only_shown_and_a_dangerous_file_isnt_opened(tmp_path, monkeypatch):
    from backend.ai.tools import browser_data_tools, file_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.services import file_check

    home = tmp_path / "home"
    _file(home / "Downloads", "setup-game.exe")
    _file(home / "Downloads", "invoice-final.pdf")
    finder = _finder(home)
    opened = []
    monkeypatch.setattr(browser_data_tools, "_open_file", lambda path, show: opened.append((Path(path).name, show)))
    monkeypatch.setattr(file_check, "check", lambda path, scan=True: {"verdict": "danger"})
    monkeypatch.setattr(file_check, "said", lambda checked: "That file looks dangerous.")
    registry = ToolRegistry(ToolContext(file_finder=finder, files=SimpleNamespace()))
    file_tools.register(registry)
    await finder.find("setup game")
    run = await registry.get("open_found_file").handler(registry.context, number=1)
    assert run.ok and opened[-1] == ("setup-game.exe", True) and "instead of running it" in run.message
    await finder.find("invoice")
    refused = await registry.get("open_found_file").handler(registry.context, number=1)
    assert not refused.ok and "haven't opened it" in refused.message and len(opened) == 1


def test_the_screen_card_and_route():
    root = Path(__file__).resolve().parents[1]
    card = (root / "frontend/src/components/FilesCard.tsx").read_text(encoding="utf-8")
    assert "/files/found/open" in card and "jarvis:files" in card and "{ number, show }" in card
    assert "<FilesCard />" in (root / "frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "case 'files.found':" in (root / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    from backend.api import work_routes
    assert any(getattr(r, "path", "") == "/files/found/open" for r in work_routes.router.routes)
    assert file_finder.WALK_SECONDS <= 15
