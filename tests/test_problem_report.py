"""2.1 item 28: "make a problem report" saves a text file to the desktop -- no chats, no keys, no personal details."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools.report_tools import report_said
from backend.services import problem_report as pr

NOW = datetime(2026, 12, 16, 14, 30, tzinfo=timezone.utc)
KEY = "sk-ant-" + "Q" * 40


def _run(coro):
    """Run one coroutine on a loop of its own (asyncio.run would leave no current loop for later tests)."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.mark.parametrize("said", ["make a problem report", "Jarvis, make me a bug report please",
                                  "save a problem report to my desktop", "make a report I can send to my friend",
                                  "create a diagnostics report"])
def test_what_is_said_reaches_the_report(said):
    assert report_said(said) == ("problem_report", {})


@pytest.mark.parametrize("said", ["show me the permission report", "report this email as spam",
                                  "make a research report on solar panels", "what's in the weather report"])
def test_other_reports_are_left_alone(said):
    assert report_said(said) is None


def test_personal_details_are_taken_out(tmp_path):
    scrub = pr.Scrubber(tmp_path / "JARVIS", owner="Robin Example", extra=["Thornbury"])
    mac, long_id = ":".join(["0a"] * 6), "9" * 18                  # stand-ins, built from pieces
    text = (f"{tmp_path / 'JARVIS' / 'backend' / 'app.py'} for Robin Example at robin@example.com, "
            r"C:\Users\robin\AppData\x, call 555-123-4567, 10.0.0.12, " + mac + ", pc.tail9.ts.net, "
            f"https://example.com/cb?code=SECRET, {KEY}, Thornbury, user {long_id}")
    cleaned = scrub(text)
    for gone in ("Robin", "robin@", r"Users\robin", "555-123", "10.0.0.12", mac, "tail9", "SECRET", KEY,
                 "Thornbury", long_id, str(tmp_path)):
        assert gone not in cleaned, gone
    assert "<JARVIS folder>" in cleaned and "<you>" in cleaned and "<email>" in cleaned
    assert scrub("2026-12-16 13:30, version 2.1") == "2026-12-16 13:30, version 2.1"


def _log(path: Path) -> Path:
    def line(minutes_ago, level, logger, message, error=""):
        ts = (NOW - timedelta(minutes=minutes_ago)).isoformat()
        entry = {"ts": ts, "level": level, "logger": logger, "message": message}
        if error:
            entry["error"] = error
        return json.dumps(entry)

    trace = ('Traceback (most recent call last):\n  File "C:\\\\Users\\\\robin\\\\JARVIS\\\\backend\\\\ai\\\\router.py", '
             'line 88, in ask\n    raise X\nRuntimeError: Ollama model not pulled')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([
        line(60 * 24 * 10, "error", "jarvis.ai", "too old to matter"),
        line(30, "info", "jarvis.hotword", "near miss"),
        line(20, "warning", "jarvis.ai", "provider failure", trace),
        line(10, "warning", "jarvis.ai", "provider failure", trace),
        line(5, "error", "jarvis.tools", "tool write_file failed for robin@example.com"),
        "not json at all",
    ]) + "\n", encoding="utf-8")
    return path


def test_the_log_gives_recent_problems_once_each(tmp_path):
    items = pr.recent_log_problems(_log(tmp_path / "jarvis.log"), NOW)
    assert [i["message"] for i in items] == ["tool write_file failed for robin@example.com", "provider failure"]
    failure = items[1]
    assert failure["count"] == 2 and failure["where"] == "backend/ai/router.py:88 in ask"
    assert failure["error"] == "RuntimeError: Ollama model not pulled"


class _NoChats:
    """The database: the report must never read it (conversations, memories, notes live there)."""

    def __getattr__(self, name):
        raise AssertionError(f"the problem report touched the database ({name})")


class _Store:
    async def get(self, key, default=None):
        return {"voice": {"follow_up": True, "wake_word": False, "name": "Robin Example"}}.get(key, default)


def _report(tmp_path):
    root = tmp_path / "JARVIS"
    (root / "data" / "logs").mkdir(parents=True)
    _log(root / "data" / "logs" / "jarvis.log")
    settings = SimpleNamespace(ANTHROPIC_API_KEY=KEY, OPENAI_API_KEY="", AI_PROVIDER="auto", local_only=False,
                               PRIVACY_MODE=False, OLLAMA_HOST="http://127.0.0.1:9", DATA_DIR=root / "data")
    boot = [{"key": "vault", "label": "ENCRYPTION", "status": "online", "detail": "personal text encrypted"},
            {"key": "mail", "label": "EMAIL", "status": "degraded", "detail": f"robin@example.com at {root}"}]
    services = {"db": _NoChats(), "settings_store": _Store(), "boot_log": boot}
    return pr.ProblemReport(root, settings, services.get, owner="Robin Example")


def test_the_report_is_useful_and_has_nothing_personal(tmp_path):
    from backend import __version__

    text = _run(_report(tmp_path).build(NOW))
    assert f"JARVIS {__version__}" in text and "ENCRYPTION: online" in text and "EMAIL: degraded" in text
    assert "Anthropic (Claude) yes" in text and "OpenAI no" in text
    assert "provider failure" in text and "backend/ai/router.py:88" in text and "(x2" in text
    assert "Ollama: not answering" in text
    for gone in (KEY, "Robin", "robin@example.com", str(tmp_path)):
        assert gone not in text, gone
    assert "<email>" in text and "<JARVIS folder>" in text


def test_it_is_saved_as_a_new_file_each_time(tmp_path):
    report = _report(tmp_path)
    when = datetime(2026, 12, 16, 14, 30)
    first = report.save("one\n", tmp_path / "Desktop", when)
    second = report.save("two\n", tmp_path / "Desktop", when)
    assert first.name == "JARVIS problem report 2026-12-16 1430.txt"
    assert second.name == "JARVIS problem report 2026-12-16 1430 (2).txt"
    assert first.read_text(encoding="utf-8") == "one\n" and second.read_text(encoding="utf-8") == "two\n"


def test_the_tool_saves_to_the_desktop_and_says_what_is_left_out(tmp_path, monkeypatch):
    from backend.ai.tools import registry as reg
    from backend.ai.tools import report_tools

    desktop = tmp_path / "Desktop"
    monkeypatch.setattr(pr, "desktop_folder", lambda: desktop)        # never the real desktop
    registry = reg.ToolRegistry(reg.ToolContext(problem_report=_report(tmp_path)))
    report_tools.register(registry)
    tool = registry.get("problem_report")
    assert tool.permission == "files.write"
    result = _run(tool.handler(registry.context))
    assert result.ok and "desktop" in result.message and "keys" in result.message and "haven't sent it" in result.message
    saved = list(desktop.glob("JARVIS problem report *.txt"))
    assert len(saved) == 1 and KEY not in saved[0].read_text(encoding="utf-8")
    assert str(tmp_path) not in result.message


def test_log_lines_that_quote_what_was_said_leave_it_out(tmp_path):
    log = tmp_path / "jarvis.log"
    log.write_text("\n".join(json.dumps({"ts": (NOW - timedelta(minutes=m)).isoformat(), "level": "warning",
                                         "logger": "jarvis.ai", "message": text}) for m, text in (
        (3, "reply claimed an action with no tool call -- asking again: I have opened Notepad\n**Workout**\n- Squat"),
        (2, "a step of the request never ran -- saying so: launch notepad to make a workout list"),
        (1, "Researcher couldn't answer -- the main model will: my sister's birthday plans"),
    )) + "\n", encoding="utf-8")
    items = pr.recent_log_problems(log, NOW)
    said = " ".join(i["message"] for i in items).lower()
    assert len(items) == 3 and said.count("<what was said is left out>") == 3
    for gone in ("notepad", "workout", "squat", "sister", "birthday"):
        assert gone not in said, gone


def test_file_names_in_your_own_folders_are_left_out(tmp_path):
    scrub = pr.Scrubber(tmp_path / "JARVIS")
    cleaned = scrub(r"No such file: 'C:\Users\someone\Documents\letter to my doctor.txt'")
    assert "doctor" not in cleaned and "<a file in your folder>" in cleaned


def test_the_panel_shows_the_report_before_anything_is_saved(tmp_path, monkeypatch):
    """2.1 (second list): JARVIS itself -> Problem report. Looking writes nothing; saving is the same tool."""
    from backend.api import self_routes
    from backend.container import container

    desktop = tmp_path / "Desktop"
    monkeypatch.setattr(pr, "desktop_folder", lambda: desktop)        # never the real desktop
    monkeypatch.setitem(container.services, "problem_report", _report(tmp_path))
    looked = _run(self_routes.problem_report_preview(user={}))
    assert "JARVIS" in looked["text"] and KEY not in looked["text"] and looked["lines"] > 5
    assert not desktop.exists()                                       # nothing written by looking

    asked = []

    class _Registry:
        async def dispatch(self, name, arguments, **_):
            asked.append(name)
            return type("R", (), {"ok": True, "message": "Saved it.", "data": {"file": "x.txt"}})()

    monkeypatch.setitem(container.services, "orchestrator", type("O", (), {"registry": _Registry()})())
    assert _run(self_routes.problem_report_save(user={}))["said"] == "Saved it."
    assert asked == ["problem_report"]
    panel = (Path(__file__).resolve().parents[1] / "frontend" / "src" / "components" / "panels" /
             "SelfPanel.tsx").read_text(encoding="utf-8")
    assert "<ProblemReport />" in panel and "See what's in it" in panel and "Save it to my desktop" in panel
