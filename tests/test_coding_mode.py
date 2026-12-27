"""3.0: a stronger coding mode -- the same brief for Claude Code and the local coder, the owner's files within
reach, the local models usable, and deletion still asking for an OK.

The owner: "it needs to have access to what is on my computer, even local models, deletion still asks for ok".
Nothing here starts Claude Code, calls a model or opens a card for real: stand-ins answer.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.autonomy import brief as briefing
from backend.autonomy import builder as builder_module
from backend.autonomy import claude_code as cc
from backend.autonomy.builder import outside_addresses
from backend.services.files import FileService

PARKING = "make a simulation where an ai has to learn to parallel park"


# ===========================================================================
# the brief
# ===========================================================================
def test_a_learning_job_gets_a_definition_of_done_and_proof():
    brief = briefing.brief_for(PARKING)
    assert brief.kind == "learning"
    text = brief.for_claude()
    for needed in ("really learns", "Nothing is scripted", "parked inside the space", "chart",
                   "localStorage", "watch the best", "50 generations", "in this folder as lab.js"):
        assert needed in text, needed
    assert "say so plainly" in text


@pytest.mark.parametrize("task, kind", [
    ("make a simulation of the solar system with gravity", "simulation"),
    ("build me a snake game", "game"),
    ("make a habit tracker app", "app"),
    ("refactor my discord bot's commands", "general"),
])
def test_each_kind_of_job_gets_its_own_brief(task, kind):
    brief = briefing.brief_for(task)
    assert brief.kind == kind
    assert (brief.for_claude() == "") == (kind == "general")


# ===========================================================================
# what Claude Code may reach
# ===========================================================================
def test_claude_code_may_read_the_owners_folders(tmp_path):
    home, pics = tmp_path / "home", tmp_path / "pics"
    home.mkdir(), pics.mkdir()
    args = cc.command(Path("claude.exe"), "build it", reach=[home, pics])
    dirs = [args[i + 1] for i, a in enumerate(args) if a == "--add-dir"]
    assert dirs == [str(home), str(pics)]
    # The prompt is still the first thing after -p, and a resume still comes last.
    assert args[:3] == ["claude.exe", "-p", "build it"]
    assert cc.command(Path("claude.exe"), "more", resume="s1", reach=[home])[-2:] == ["--resume", "s1"]


def test_local_models_yes_deleting_and_secrets_no():
    args = cc.command(Path("claude.exe"), "build it")
    allowed = args[args.index("--allowedTools") + 1].split(",")
    denied = args[args.index("--disallowedTools") + 1].split(",")
    assert "Bash(curl http://127.0.0.1:*)" in allowed and "Bash(curl http://localhost:*)" in allowed
    # A broad curl deny would beat the loopback allow: it's gone, and the outside world is still refused.
    assert "Bash(curl:*)" not in denied and "Bash(curl https:*)" in denied
    for rule in ("Bash(rm:*)", "Bash(del:*)", "Bash(Remove-Item:*)", "Bash(git clean:*)", "Bash(git push:*)",
                 "Read(**/.env)", "Read(~/.ssh/**)", "Read(~/AppData/**)"):
        assert rule in denied, rule
    assert any(rule.endswith("/.env)") and rule.startswith("Read(//") for rule in cc.OWN_SECRETS)
    assert all(rule in denied for rule in cc.OWN_SECRETS)


def test_the_windows_paths_in_rules():
    assert cc._rule(Path("M:/Some Folder/app")) == "//m/Some Folder/app"


def test_claude_code_is_told_the_rules(tmp_path):
    said = cc.system_prompt([tmp_path])
    assert str(tmp_path) in said
    assert "Never delete anything yourself" in said and "To delete (needs the owner's OK):" in said
    assert "http://127.0.0.1:11434" in said
    assert "Never read passwords, keys, tokens, .env files, browser data" in said
    assert "Work only inside the current folder" not in said


async def test_every_pass_gets_the_same_reach(tmp_path):
    from tests.test_claude_code import Spawner, _events

    times = iter([0, 0, 0, 30 * 60, 60 * 60, 60 * 60])
    spawn = Spawner(_events(), _events(session="s1"))
    async def log(_line):
        return None
    await cc.run_job("build it", tmp_path / "p", 60, log, lambda: False, exe=Path("claude.exe"), spawn=spawn,
                     clock=lambda: next(times, 60 * 60), reach=[tmp_path])
    assert len(spawn.commands) >= 2
    assert all(str(tmp_path) in cmd[cmd.index("--add-dir") + 1] for cmd in spawn.commands)


def test_the_folders_it_may_read(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    project = a / "proj"
    project.mkdir()
    assert briefing.reach_for([a, a, b, tmp_path / "missing", project], project) == [a.resolve(), b.resolve()]


# ===========================================================================
# the "To delete" list
# ===========================================================================
REPORT = """Built the parking simulation. Open index.html.

To delete (needs the owner's OK):
- C:\\Users\\Sam\\old-sim\\index.html — the old version this replaces
- `./draft.js` — an early draft
* /tmp/scratch.txt

Next steps: tune the score."""


def test_the_list_is_read_off_the_report(tmp_path):
    found = briefing.deletions(REPORT, tmp_path)
    assert [str(d.path) for d in found][:2] == ["C:\\Users\\Sam\\old-sim\\index.html", str(tmp_path / "draft.js")]
    assert len(found) == 3 and found[2].path.name == "scratch.txt" and found[2].why == ""
    assert found[0].why == "the old version this replaces"
    assert briefing.deletions("All done. Nothing to delete.") == []
    assert briefing.deletions("To delete (needs the owner's OK):\nnothing") == []


def test_changes_outside_the_folder_are_found(tmp_path):
    inside = tmp_path / "proj" / "a.js"
    away = tmp_path / "elsewhere" / "b.js"
    assert briefing.outside([str(inside), str(away), "relative.js"], tmp_path / "proj") == [str(away)]


# ===========================================================================
# the project job: brief in, reach given, deletions asked about once
# ===========================================================================
class Confirmations:
    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


class Audit:
    def __init__(self):
        self.records = []

    async def record(self, event, subject="", detail=None, result="ok", **_):
        self.records.append((event, result, detail))


def _files(tmp_path) -> FileService:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return FileService(SimpleNamespace(FILE_ROOTS=[str(home)], DATA_DIR=str(tmp_path / "data")))


async def _run_project(monkeypatch, tmp_path, report, answer=True, files_written=("index.html",)):
    from backend.tasks.handlers import project
    from tests.test_claude_code import Ctx, Recorder

    seen_job = {}

    async def job(task, folder, minutes, log, cancelled, **kwargs):
        seen_job.update(task=task, reach=kwargs.get("reach"))
        return {"engine": "claude-code", "report": report, "folder": str(folder),
                "files": [str(Path(folder) / f) if not Path(f).is_absolute() else f for f in files_written],
                "passes": 1, "minutes": 3.0}

    monkeypatch.setattr(cc, "run_job", job)
    files = _files(tmp_path)
    folder = files.project_roots[0] / "parking"
    seen, confirmations, audit = Recorder(), Confirmations(answer), Audit()
    ctx = Ctx({"task": PARKING, "folder": str(folder), "conversation_id": "c1"}, orchestrator=seen,
              notifications=seen, autonomy=seen, files=files, confirmations=confirmations, audit=audit)
    result = await project.project_handler(ctx)
    return SimpleNamespace(result=result, job=seen_job, said=[t for _, t in seen.saved], ctx=ctx,
                           confirmations=confirmations, audit=audit, files=files, folder=folder)


async def test_claude_code_gets_the_brief_and_the_owners_folders(monkeypatch, tmp_path):
    run = await _run_project(monkeypatch, tmp_path, "Built it.")
    assert run.job["task"].startswith(PARKING) and "What ORION needs this to be" in run.job["task"]
    assert (tmp_path / "home").resolve() in run.job["reach"]
    assert any("It may read your files in" in line for line in run.ctx.lines)
    assert run.confirmations.asked == [], "nothing to delete, nothing asked"


async def test_a_learning_job_finds_the_engine_in_its_own_folder(monkeypatch, tmp_path):
    """Claude Code may only work in its folder (and the owner's): the engine is put there for it, not
    pointed at inside ORION's code, where its commands are refused."""
    run = await _run_project(monkeypatch, tmp_path, "Built it.")
    engine = run.folder / "lab.js"
    assert engine.read_text(encoding="utf-8") == briefing.ENGINE.read_text(encoding="utf-8")
    assert any("learning engine in the folder as lab.js" in line for line in run.ctx.lines)
    assert str(briefing.ENGINE) not in run.job["task"], "no path into ORION's own code"


async def test_an_engine_already_in_the_folder_is_left_alone(monkeypatch, tmp_path):
    files = _files(tmp_path)
    folder = files.project_roots[0] / "parking"
    folder.mkdir(parents=True)
    (folder / "lab.js").write_text("// the owner's own changes", encoding="utf-8")
    await _run_project(monkeypatch, tmp_path, "Built it.")
    assert (folder / "lab.js").read_text(encoding="utf-8") == "// the owner's own changes"


# ===========================================================================
# when Claude Code stops part-way: say why, try once more, then the local coder
# ===========================================================================
class _Proc:
    """A stand-in `claude -p` process: these lines, then the end."""

    def __init__(self, lines):
        self._lines = [(json.dumps(x) if isinstance(x, dict) else x).encode() + b"\n" for x in lines]
        self.returncode = None
        self.stdout = self

    async def readline(self):
        if self._lines:
            return self._lines.pop(0)
        self.returncode = 0
        return b""

    async def wait(self):
        self.returncode = 0
        return 0

    def kill(self):
        self.returncode = -9


def _spawner(*runs):
    calls = []

    async def spawn(*args, **kwargs):
        calls.append(list(args))
        return _Proc(runs[len(calls) - 1])

    return spawn, calls


async def _noop_log(text):
    pass


_INIT = {"type": "system", "subtype": "init", "session_id": "s-1"}
_STOPPED = {"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": "s-1",
            "errors": ["Stream idle timeout - partial response received"]}
_BUILT = [{"type": "assistant", "message": {"content": [
              {"type": "tool_use", "name": "Write", "input": {"file_path": "index.html"}}]}},
          {"type": "result", "subtype": "success", "result": "Built it. It learned.", "session_id": "s-1"}]


async def test_an_error_result_says_why_instead_of_nothing(tmp_path):
    spawn, _ = _spawner([_INIT, "a warning line", _STOPPED])
    with pytest.raises(cc.ClaudeStopped) as caught:
        await cc.run_pass(Path("claude.exe"), "job", tmp_path, _noop_log, lambda: False, spawn=spawn)
    assert "Stream idle timeout" in str(caught.value) and caught.value.session == "s-1"


async def test_a_crash_with_no_result_gives_its_last_words(tmp_path):
    spawn, _ = _spawner(["Error: something broke inside"])
    with pytest.raises(cc.ClaudeStopped) as caught:
        await cc.run_pass(Path("claude.exe"), "job", tmp_path, _noop_log, lambda: False, spawn=spawn)
    assert "something broke inside" in str(caught.value)


async def test_a_refused_command_is_shown_in_the_log(tmp_path):
    lines = []

    async def log(text):
        lines.append(text)

    denied = {"type": "system", "subtype": "permission_denied", "tool_name": "Bash",
              "message": "ls in 'M:\\elsewhere' was blocked."}
    spawn, _ = _spawner([_INIT, denied] + _BUILT)
    await cc.run_pass(Path("claude.exe"), "job", tmp_path, log, lambda: False, spawn=spawn)
    assert any(line.startswith("Not allowed: ls in") for line in lines)


async def test_one_stop_is_tried_again_in_the_same_session(tmp_path):
    lines = []

    async def log(text):
        lines.append(text)

    spawn, calls = _spawner([_INIT, _STOPPED], [_INIT] + _BUILT)
    result = await cc.run_job("make the parking sim", tmp_path, 0, log, lambda: False,
                              exe=Path("claude.exe"), spawn=spawn)
    assert result["report"] == "Built it. It learned." and len(calls) == 2
    second = calls[1]
    assert "--resume" in second and second[second.index("--resume") + 1] == "s-1"
    assert "ended part-way" in second[second.index("-p") + 1] and "make the parking sim" in second[second.index("-p") + 1]
    assert any("Trying once more in the same session" in line for line in lines)


async def test_two_stops_go_to_the_local_coder(tmp_path):
    spawn, calls = _spawner([_INIT, _STOPPED], [_INIT, _STOPPED], [_INIT] + _BUILT)
    with pytest.raises(cc.ClaudeUnavailable):
        await cc.run_job("job", tmp_path, 0, _noop_log, lambda: False, exe=Path("claude.exe"), spawn=spawn)
    assert len(calls) == 2, "one more try, not a loop"


async def test_signed_out_or_out_of_usage_is_not_retried(tmp_path):
    limit = {"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your 5-hour limit",
             "session_id": "s-1"}
    spawn, calls = _spawner([_INIT, limit], [_INIT] + _BUILT)
    with pytest.raises(cc.ClaudeUnavailable) as caught:
        await cc.run_job("job", tmp_path, 0, _noop_log, lambda: False, exe=Path("claude.exe"), spawn=spawn)
    assert not isinstance(caught.value, cc.ClaudeStopped) and len(calls) == 1


async def test_deleting_asks_once_and_a_yes_moves_to_the_trash(monkeypatch, tmp_path):
    files = _files(tmp_path)
    old = Path(files.user_roots[0]) / "old-sim"
    old.mkdir()
    (old / "index.html").write_text("old", encoding="utf-8")
    (old / "notes.txt").write_text("old", encoding="utf-8")
    report = (f"Built it.\n\nTo delete (needs the owner's OK):\n- {old / 'index.html'} — replaced\n"
              f"- {old / 'notes.txt'} — not needed\n")
    run = await _run_project(monkeypatch, tmp_path, report, answer=True)

    assert len(run.confirmations.asked) == 1, "one card for the lot"
    card = run.confirmations.asked[0]
    assert card["always"] and card["risk"] == "high" and card["tool"] == "project_delete"
    assert str(old / "index.html") in card["summary"] and "get them back" in card["summary"]
    assert not (old / "index.html").exists() and not (old / "notes.txt").exists()
    trashed = list(Path(run.files.trash).iterdir())
    assert len(trashed) == 2, "moved to ORION's trash, not deleted"
    assert run.audit.records[-1][:2] == ("project.delete", "ok")
    assert "It deleted nothing" in run.said[0] and "Moved 2 to ORION's trash" in run.said[-1]


async def test_a_no_leaves_everything_where_it_is(monkeypatch, tmp_path):
    files = _files(tmp_path)
    keep = Path(files.user_roots[0]) / "keep.txt"
    keep.write_text("mine", encoding="utf-8")
    run = await _run_project(monkeypatch, tmp_path,
                             f"Done.\n\nTo delete (needs the owner's OK):\n- {keep} — unused\n", answer=False)
    assert len(run.confirmations.asked) == 1
    assert keep.exists()
    assert run.audit.records[-1][:2] == ("project.delete", "declined")
    assert "Nothing was deleted" in run.said[-1]


async def test_some_things_are_never_even_asked_about(monkeypatch, tmp_path):
    files = _files(tmp_path)
    home = Path(files.user_roots[0])
    secret = home / ".env"
    secret.write_text("KEY=1", encoding="utf-8")
    elsewhere = tmp_path / "not-allowed.txt"
    elsewhere.write_text("x", encoding="utf-8")
    report = (f"Done.\n\nTo delete (needs the owner's OK):\n- {home} — everything\n- {secret} — old keys\n"
              f"- {elsewhere} — stray\n- {home / 'missing.txt'} — gone already\n")
    run = await _run_project(monkeypatch, tmp_path, report)
    assert run.confirmations.asked == []
    assert home.exists() and secret.exists() and elsewhere.exists()
    refused = " ".join(run.result["delete_refused"])
    for why in ("a whole folder ORION uses", "private", "outside the folders ORION may use", "not there"):
        assert why in refused, why
    assert "didn't ask about deleting" in run.said[-1]


async def test_changes_outside_the_project_are_flagged(monkeypatch, tmp_path):
    away = str(tmp_path / "home" / "somewhere.js")
    run = await _run_project(monkeypatch, tmp_path, "Built it.", files_written=("index.html", away))
    assert run.result["outside"] == [away]
    assert "changed files outside the project folder" in run.said[0] and away in run.said[0]


async def test_the_local_coder_gets_the_same_folders(monkeypatch, tmp_path):
    from backend.tasks.handlers import project
    from tests.test_claude_code import Ctx, Recorder

    async def refused(task, folder, minutes, log, cancelled, **_):
        raise cc.ClaudeUnavailable("You've hit your 5-hour limit · resets 5:40pm")

    class Away(Recorder):
        reach = None

        async def start(self, prompt, away, work, allow_shell=False, reach=None):
            Away.reach = reach
            return await super().start(prompt, away, work, allow_shell)

    monkeypatch.setattr(cc, "run_job", refused)
    seen = Away()
    seen.workspace = tmp_path / "away-run"
    files = _files(tmp_path)
    ctx = Ctx({"task": PARKING, "minutes": 30, "folder": str(tmp_path / "proj"), "conversation_id": "c1"},
              orchestrator=seen, notifications=seen, autonomy=seen, files=files)
    result = await project.project_handler(ctx)
    assert result["engine"] == "local"
    assert Path(files.user_roots[0]) in Away.reach


# ===========================================================================
# the local coder: the owner's files, and the local models
# ===========================================================================
def test_named_files_are_brought_in(tmp_path):
    home = tmp_path / "home"
    (home / "trip").mkdir(parents=True)
    (home / "trip" / "beach.png").write_bytes(b"\x89PNG picture")
    (home / "trip" / "notes.txt").write_text("Day 1: the beach.", encoding="utf-8")
    (home / ".env").write_text("SECRET=1", encoding="utf-8")
    outside = tmp_path / "other.txt"
    outside.write_text("not yours to read", encoding="utf-8")
    work = tmp_path / "work"
    prompt = (f'make a slideshow of the photos in "{home / "trip"}", and use {home / ".env"} '
              f"and {outside}")
    text = briefing.named_files(prompt, [home], work)

    assert (work / "assets" / "beach.png").exists() and (work / ".orion" / "assets" / "beach.png").exists()
    assert '"assets/beach.png"' in text and "Day 1: the beach." in text
    assert "SECRET" not in text and "not yours to read" not in text
    assert "outside the folders I may use" in text and "private" in text
    assert briefing.named_files("make a habit tracker", [home], work) == ""


async def test_the_named_files_reach_the_local_models_first_prompt(tmp_path):
    from tests.test_learning_lab import _session

    session = _session(tmp_path, "make a slideshow")
    builder = builder_module.Builder(SimpleNamespace(settings=SimpleNamespace(OLLAMA_NUM_CTX=16384)), session,
                                     builder_module.Target("index.html", "html"))
    builder.context = "Files the owner named, from their computer:\n- assets/beach.png"
    assert builder.context in builder._first_prompt("")


def test_an_app_may_call_the_local_models_but_nothing_else():
    page = ("<html><body><script>fetch('http://127.0.0.1:11434/api/chat');"
            "fetch('http://localhost:11434/api/tags');</script></body></html>")
    assert outside_addresses(page) == []
    assert outside_addresses(page.replace("127.0.0.1:11434", "api.example.com")) != []


class _Route:
    def __init__(self, url, method="POST"):
        self.request = SimpleNamespace(url=url, method=method)
        self.fulfilled = None

    async def fulfill(self, **kwargs):
        self.fulfilled = kwargs


async def test_the_checks_answer_for_the_local_models_instead_of_calling_them():
    chat = _Route("http://127.0.0.1:11434/api/chat")
    assert await builder_module.stand_in_for_ollama(chat)
    reply = json.loads(chat.fulfilled["body"])
    assert reply["done"] and "stand-in" in reply["message"]["content"]
    assert chat.fulfilled["headers"]["Access-Control-Allow-Origin"] == "*"
    tags = _Route("http://localhost:11434/api/tags", "GET")
    assert await builder_module.stand_in_for_ollama(tags)
    assert json.loads(tags.fulfilled["body"])["models"]
    assert not await builder_module.stand_in_for_ollama(_Route("http://example.com/api/chat"))
    assert not await builder_module.stand_in_for_ollama(_Route("http://127.0.0.1:8000/api/chat"))


def _browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:
        return False


@pytest.mark.skipif(not _browser_available(), reason="Playwright's Chromium is not installed")
async def test_a_page_that_asks_a_local_model_passes_the_offline_check(tmp_path):
    page = tmp_path / "index.html"
    page.write_text(
        "<!DOCTYPE html><html><body><h1>Ask</h1><p id='out'>…</p><script>"
        "fetch('http://127.0.0.1:11434/api/generate', {method: 'POST', body: JSON.stringify({model: 'm', "
        "prompt: 'hi', stream: false})}).then(r => r.json()).then(j => { "
        "document.getElementById('out').textContent = j.response; });"
        "</script></body></html>", encoding="utf-8")
    smoke = await builder_module.smoke_test(page)
    assert smoke.tested and smoke.ok, smoke.errors


async def test_the_local_coder_is_given_the_same_definition_of_done(tmp_path):
    from tests.test_learning_lab import _session

    session = _session(tmp_path, "make a simulation of the solar system with gravity")
    builder = builder_module.Builder(SimpleNamespace(settings=SimpleNamespace(OLLAMA_NUM_CTX=16384)), session,
                                     builder_module.Target("index.html", "html"))
    prompt = builder._first_prompt("")
    for item in briefing.brief_for(session.prompt).done:
        assert item in prompt


# ===========================================================================
# asking for the local coder by name
# ===========================================================================
@pytest.mark.parametrize("said, engine", [
    ("have the local coder make a simulation where an ai has to learn to parallel park, for 20 minutes", "local"),
    ("make a snake game with the local coder", "local"),
    ("make a snake game", None),
    ("get claude to make a snake game", None),
    ("build an app that uses the local model to summarise notes", None),
])
def test_naming_the_local_coder_gives_it_the_job(said, engine):
    from backend.ai.tools.project_tools import project_said

    tool, arguments = project_said(said)
    assert tool == "start_project"
    assert arguments.get("engine") == engine
    assert "local coder" not in arguments["task"]


async def test_the_local_coder_takes_it_without_asking_claude(monkeypatch, tmp_path):
    from backend.tasks.handlers import project
    from tests.test_claude_code import Ctx, Recorder

    async def never(*args, **kwargs):
        raise AssertionError("Claude Code was asked")

    monkeypatch.setattr(cc, "run_job", never)
    seen = Recorder()
    seen.workspace = tmp_path / "away-run"
    ctx = Ctx({"task": "make a snake game", "minutes": 20, "folder": str(tmp_path / "proj"),
               "conversation_id": "c1", "engine": "local"}, orchestrator=seen, notifications=seen, autonomy=seen)
    result = await project.project_handler(ctx)
    assert result["engine"] == "local" and seen.started == [("make a snake game", 20.0, 20.0)]
    assert "as you asked" in seen.saved[0][1] and "Claude Code couldn't" not in seen.saved[0][1]
    assert any("as you asked" in line for line in ctx.lines)
