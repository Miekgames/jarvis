"""Send to Claude Code (3.0, the owner's list 48). Pretend folders, a pretend terminal and a pretend OK card only:
Claude Code, a terminal or the real VS Code settings are never touched in a test."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from backend.ai.tools.claude_handoff_tools import handoff_said
from backend.services.claude_handoff import ClaudeHandoff, editor_in_front, vscode_folders


def test_said_instantly():
    assert handoff_said("send this to Claude Code") == ("send_to_claude_code", {"ask": "", "folder": "", "with_answer": True})
    assert handoff_said("send that to claude code in my-game") == \
        ("send_to_claude_code", {"ask": "", "folder": "my-game", "with_answer": True})
    assert handoff_said("ask Claude Code to fix the login bug in the bird game project") == \
        ("send_to_claude_code", {"ask": "fix the login bug", "folder": "bird game", "with_answer": False})
    assert handoff_said("tell claude code to add dark mode in the settings page") == \
        ("send_to_claude_code", {"ask": "add dark mode in the settings page", "folder": "", "with_answer": False})
    assert handoff_said("have Claude Code do that") == ("send_to_claude_code", {"ask": "do that", "folder": "",
                                                                                 "with_answer": True})
    assert handoff_said("open claude code in jarvis") == ("send_to_claude_code", {"ask": "", "folder": "jarvis",
                                                                                   "with_answer": False})
    assert handoff_said("what is claude code") is None and handoff_said("build me a habit tracker") is None


def test_the_editor_in_front_and_vscodes_folders(tmp_path):
    vs = {"app": "Code.exe", "title": "● main.py - bird-game - Visual Studio Code"}
    assert editor_in_front(vs) == {"editor": "VS Code", "file": "main.py", "folder": "bird-game"}
    assert editor_in_front({"app": "Code.exe", "title": "bird-game - Visual Studio Code"})["folder"] == "bird-game"
    assert editor_in_front({"app": "chrome.exe", "title": "News - Google Chrome"}) is None
    assert editor_in_front({"app": "Code.exe", "title": ".env - bird-game - Visual Studio Code"}) is None, "private"
    game = tmp_path / "bird-game"
    game.mkdir()
    storage = tmp_path / "storage.json"
    storage.write_text(json.dumps({"windowsState": {"lastActiveWindow": {"folder": game.as_uri()}},
                                   "profileAssociations": {"workspaces": {(tmp_path / "gone").as_uri(): "x"}}}),
                       encoding="utf-8")
    assert vscode_folders(storage) == [game], "the gone folder is left out"
    assert vscode_folders(tmp_path / "missing.json") == []


class Asked:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, tool, summary, **kw):
        self.asked.append(summary)
        return self.answer


class Db:
    async def fetch_one(self, sql, args):
        assert "role = 'assistant'" in sql and args == ("c1",)
        return {"text": "The crash is in save_game(): the file is opened twice."}


def _setup(tmp_path, answer=True, window=None, found=Path("C:/pretend/claude.exe")):
    from backend.ai.tools import claude_handoff_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    data = tmp_path / "data"
    (data / "projects" / "habit-tracker").mkdir(parents=True)
    game = tmp_path / "code" / "bird-game"
    game.mkdir(parents=True)
    opened = []
    handoff = ClaudeHandoff({"settings": SimpleNamespace(DATA_DIR=str(data))}, find=lambda: found,
                            front=lambda: window, folders=lambda: [game],
                            terminal=lambda exe, folder, prompt: opened.append((folder, prompt)) or "Windows Terminal")
    asked = Asked(answer)
    registry = ToolRegistry(ToolContext(claude_handoff=handoff, confirmations=asked, db=Db(), conversation_id="c1"))
    claude_handoff_tools.register(registry)
    return registry, asked, opened, game


async def test_sending_this_from_the_editor_in_front(tmp_path):
    window = {"app": "Code.exe", "title": "main.py - bird-game - Visual Studio Code"}
    registry, asked, opened, game = _setup(tmp_path, window=window)
    sent = await registry.get("send_to_claude_code").handler(registry.context, ask="", folder="", with_answer=True)
    assert sent.ok and sent.message.startswith("Claude Code is opening in bird-game, in Windows Terminal.")
    assert asked.asked[0].startswith(f"Open Claude Code in {game} with this brief?")
    assert "The crash is in save_game()" in asked.asked[0] and "`main.py` in VS Code (bird-game)" in asked.asked[0]
    assert opened == [(game, "Read .jarvis/brief.md and help with it.")]
    brief = (game / ".jarvis" / "brief.md").read_text(encoding="utf-8")
    assert "## JARVIS's last answer to them" in brief and (game / ".jarvis" / ".gitignore").read_text() == "*\n"


async def test_a_named_project_and_a_no(tmp_path):
    registry, asked, opened, _ = _setup(tmp_path, answer=False)
    run = registry.get("send_to_claude_code").handler
    said_no = await run(registry.context, ask="add a weekly chart", folder="habit tracker project")
    assert not said_no.ok and "didn't OK it" in said_no.message and opened == []
    assert "add a weekly chart" in asked.asked[0] and "habit-tracker" in asked.asked[0]
    assert not (tmp_path / "data" / "projects" / "habit-tracker" / ".jarvis").exists(), "nothing written before a yes"
    unknown = await run(registry.context, ask="fix it", folder="spaceship")
    assert not unknown.ok and "a project called “spaceship”" in unknown.message
    nowhere = await run(registry.context, ask="fix it")
    assert not nowhere.ok and "which project this is for" in nowhere.message


async def test_without_claude_code(tmp_path):
    registry, asked, opened, _ = _setup(tmp_path, found=None)
    missing = await registry.get("send_to_claude_code").handler(registry.context, ask="fix it", folder="bird-game")
    assert not missing.ok and missing.message.startswith("Claude Code isn't installed on this PC") and asked.asked == []
