"""2.0: project work that survives the PC shutting down for the night.

- Claude Code carries on in the session a shutdown interrupted (or a fresh one if it's gone).
- The project job keeps that session in its checkpoint and resumes with it.
- With the cloud set up, a job's files go to a private repository, and what the cloud run
  changed comes home without overwriting the owner's own changes; the branch is deleted.
- A hidden window hears Windows ending the session and saves the work first.
"""
from __future__ import annotations

import asyncio
import base64
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

from backend.autonomy import claude_code as cc
from backend.services import overnight as on
from backend.tasks.handlers import project as project_module
from backend.tasks.handlers import HANDLERS

from .test_claude_code import Spawner, _events, _no_log


# ---------------------------------------------------------------------------
# Claude Code: carrying on an interrupted session
# ---------------------------------------------------------------------------
async def test_resume_carries_on_in_the_same_session(tmp_path):
    spawn = Spawner(_events(result="Finished it.", session="s1"))
    seen: List[str] = []

    async def remember(session):
        seen.append(session)

    result = await cc.run_job("build a snake game", tmp_path, 0, _no_log, lambda: False, exe=Path("claude.exe"),
                              spawn=spawn, resume="s1", on_session=remember)
    command = spawn.commands[0]
    assert "--resume" in command and command[command.index("--resume") + 1] == "s1"
    assert "interrupted" in command[command.index("-p") + 1]
    assert result["report"] == "Finished it." and seen == ["s1"]


async def test_a_lost_session_starts_fresh_from_the_folder(tmp_path):
    gone = [json.dumps({"type": "result", "subtype": "error", "is_error": True,
                        "result": "No conversation found with session ID: s1", "session_id": ""}).encode() + b"\n"]
    spawn = Spawner(gone, _events(result="Picked it up.", session="s2"))
    result = await cc.run_job("build a snake game", tmp_path, 0, _no_log, lambda: False, exe=Path("claude.exe"),
                              spawn=spawn, resume="s1")
    assert "--resume" in spawn.commands[0] and "--resume" not in spawn.commands[1]
    assert "build a snake game" in spawn.commands[1][spawn.commands[1].index("-p") + 1]
    assert result["report"] == "Picked it up."


async def test_out_of_usage_is_not_retried_as_a_fresh_session(tmp_path):
    limit = [json.dumps({"type": "result", "subtype": "success", "is_error": True,
                         "result": "Claude AI usage limit reached", "session_id": "s1"}).encode() + b"\n"]
    spawn = Spawner(limit)
    with pytest.raises(cc.ClaudeUnavailable):
        await cc.run_job("x", tmp_path, 0, _no_log, lambda: False, exe=Path("claude.exe"), spawn=spawn, resume="s1")
    assert len(spawn.commands) == 1


async def test_time_already_worked_counts_against_the_budget(tmp_path):
    now = [0.0]
    spawn = Spawner(_events(session="s1"))
    result = await cc.run_job("x", tmp_path, 60, _no_log, lambda: False, exe=Path("claude.exe"), spawn=spawn,
                              clock=lambda: now[0], used_minutes=55)
    assert len(spawn.commands) == 1          # 55 of 60 minutes used: no more passes
    assert result["minutes"] == 55.0


# ---------------------------------------------------------------------------
# The project job resumes from its checkpoint
# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, params, checkpoint=None, services=None):
        self.task_id = "t1"
        self.params = params
        self.services = services or {}
        self.checkpoint = dict(checkpoint or {})
        self.lines: List[str] = []
        self.cancelled = False
        self.paused = False

    def checkpoint_now(self):
        return None

    async def log(self, line, **_):
        self.lines.append(line)

    async def save_checkpoint(self, data):
        self.checkpoint = dict(data)

    def load_checkpoint(self):
        return dict(self.checkpoint)


@pytest.fixture
def quiet_project(monkeypatch):
    async def nothing(*args, **kwargs):
        return {}

    monkeypatch.setattr(project_module, "_check_and_fix", nothing)
    monkeypatch.setattr(project_module, "_snapshot", nothing)
    monkeypatch.setattr(project_module, "_deliver", nothing)
    monkeypatch.setattr(project_module, "log_project", lambda *a, **k: None)


def test_project_jobs_survive_a_restart():
    assert HANDLERS["project"]["resumable"] is True


async def test_project_job_keeps_and_reuses_its_session(tmp_path, monkeypatch, quiet_project):
    calls: List[Dict[str, Any]] = []

    async def run_job(task, folder, minutes, log, cancelled, **kwargs):
        calls.append(kwargs)
        await kwargs["on_session"]("sess-9")
        return {"engine": "claude-code", "report": "done", "folder": str(folder), "files": [], "passes": 1,
                "minutes": 1}

    monkeypatch.setattr(cc, "run_job", run_job)
    ctx = Ctx({"task": "build a habit tracker", "folder": str(tmp_path)})
    await project_module.project_handler(ctx)
    assert calls[0]["resume"] == "" and ctx.checkpoint["session"] == "sess-9"

    # The PC shut down; at the next start the same task runs again, from its checkpoint.
    again = Ctx({"task": "build a habit tracker", "folder": str(tmp_path)},
                checkpoint={**ctx.checkpoint, "used_minutes": 12})
    await project_module.project_handler(again)
    assert calls[1]["resume"] == "sess-9" and calls[1]["used_minutes"] == 12
    assert any(line.startswith("Resuming project") for line in again.lines)


async def test_project_job_collects_its_cloud_work(tmp_path, monkeypatch, quiet_project):
    class Cloud:
        def job_for(self, task_id):
            return {"task_id": task_id}

        async def wait(self, task_id, log):
            return {"done": True, "result": {"engine": "claude-code (cloud)", "report": "Did it overnight.",
                                             "folder": str(tmp_path), "files": [], "passes": 1, "minutes": 40}}

    async def run_job(*args, **kwargs):
        raise AssertionError("the work came back from the cloud; nothing should run here")

    monkeypatch.setattr(cc, "run_job", run_job)
    ctx = Ctx({"task": "x", "folder": str(tmp_path)}, services={"overnight": Cloud()})
    result = await project_module.project_handler(ctx)
    assert result["report"] == "Did it overnight."


# ---------------------------------------------------------------------------
# What goes to the cloud
# ---------------------------------------------------------------------------
def test_blob_ids_match_git(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(b"hello\r\nworld\n")
    try:
        git = subprocess.run(["git", "hash-object", "--no-filters", str(path)], capture_output=True, text=True,
                             timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("git isn't available")
    assert on.blob_sha(path.read_bytes()) == git.stdout.strip()


def test_secret_files_dependencies_and_git_stay_home(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print(1)")
    (tmp_path / ".env").write_text("KEY=1")
    (tmp_path / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "node_modules" / "x" / "i.js").write_text("")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref")
    (tmp_path / "id_rsa").write_text("key")
    names = sorted(p.relative_to(tmp_path).as_posix() for p in on.project_files(tmp_path))
    assert names == ["src/main.py"]


# ---------------------------------------------------------------------------
# A fake GitHub, enough for one job's round trip
# ---------------------------------------------------------------------------
class Response:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body
        self.content = b"" if body is None else json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeGitHub:
    """Repository, contents, secrets, git data, workflow runs and compare -- in memory."""

    def __init__(self):
        self.repo_exists = False
        self.private = True
        self.blobs: Dict[str, bytes] = {}
        self.trees: Dict[str, List[Dict[str, str]]] = {}
        self.commits: Dict[str, Dict[str, Any]] = {"c0": {"tree": "", "parents": []}}
        self.refs: Dict[str, str] = {"main": "c0"}
        self.files: Dict[str, bytes] = {}
        self.secret: Dict[str, Any] = {}
        self.dispatched: List[Dict[str, Any]] = []
        self.run: Dict[str, Any] = {}
        self.calls: List[str] = []
        self.counter = 0
        from nacl import public

        self.key = public.PrivateKey.generate()

    def _id(self, prefix):
        self.counter += 1
        return f"{prefix}{self.counter}"

    async def request(self, method, url, headers=None, json=None, **_):
        path = url.replace(on.API, "")
        self.calls.append(f"{method} {path}")
        assert headers and headers["Authorization"] == "Bearer ghp_test"
        repo = "/repos/owner/jarvis-overnight"
        if method == "GET" and path == "/user":
            return Response(200, {"login": "owner"})
        if path == repo and method == "GET":
            if not self.repo_exists:
                return Response(404, {"message": "Not Found"})
            return Response(200, {"full_name": "owner/jarvis-overnight", "private": self.private,
                                  "default_branch": "main"})
        if method == "POST" and path == "/user/repos":
            assert json["private"] is True
            self.repo_exists = True
            return Response(201, {"full_name": "owner/jarvis-overnight"})
        if path.startswith(f"{repo}/git/ref/heads/"):
            name = path.rsplit("/", 1)[1]
            return Response(200, {"object": {"sha": self.refs[name]}}) if name in self.refs else Response(404, {})
        if path.startswith(f"{repo}/contents/"):
            name = path[len(f"{repo}/contents/"):].split("?")[0]
            if method == "GET":
                ref = path.split("ref=")[-1] if "ref=" in path else "main"
                content = self._file_at(ref, name)
                if content is None:
                    return Response(404, {"message": "Not Found"})
                return Response(200, {"content": base64.b64encode(content).decode(), "sha": "x"})
            self.files[name] = base64.b64decode(json["content"])
            return Response(201, {"content": {}})
        if path == f"{repo}/actions/secrets/public-key":
            return Response(200, {"key": base64.b64encode(bytes(self.key.public_key)).decode(), "key_id": "k1"})
        if path.startswith(f"{repo}/actions/secrets/"):
            if method == "DELETE":
                self.secret = {}
                return Response(204)
            from nacl import public

            self.secret = {"value": public.SealedBox(self.key).decrypt(base64.b64decode(json["encrypted_value"])).decode()}
            return Response(201, {})
        if method == "POST" and path == f"{repo}/git/blobs":
            content = base64.b64decode(json["content"])
            sha = on.blob_sha(content)
            self.blobs[sha] = content
            return Response(201, {"sha": sha})
        if method == "GET" and path.startswith(f"{repo}/git/blobs/"):
            sha = path.rsplit("/", 1)[1]
            return Response(200, {"content": base64.b64encode(self.blobs[sha]).decode(), "encoding": "base64"})
        if method == "POST" and path == f"{repo}/git/trees":
            sha = self._id("t")
            self.trees[sha] = json["tree"]
            return Response(201, {"sha": sha})
        if method == "POST" and path == f"{repo}/git/commits":
            sha = self._id("c")
            self.commits[sha] = {"tree": json["tree"], "parents": json["parents"]}
            return Response(201, {"sha": sha})
        if method == "POST" and path == f"{repo}/git/refs":
            self.refs[json["ref"].rsplit("/", 1)[1]] = json["sha"]
            return Response(201, {})
        if method == "PATCH" and path.startswith(f"{repo}/git/refs/heads/"):
            self.refs[path.rsplit("/", 1)[1]] = json["sha"]
            return Response(200, {})
        if method == "DELETE" and path.startswith(f"{repo}/git/refs/heads/"):
            self.refs.pop(path.rsplit("/", 1)[1], None)
            return Response(204)
        if method == "POST" and path.endswith("/dispatches"):
            self.dispatched.append(json)
            return Response(204)
        if method == "GET" and path.startswith(f"{repo}/actions/runs"):
            return Response(200, {"workflow_runs": [self.run] if self.run else []}) if "?" in path \
                else Response(200, self.run)
        if method == "GET" and path.startswith(f"{repo}/compare/"):
            base, head = path.rsplit("/", 1)[1].split("...")
            return Response(200, {"files": self._compare(base, head)})
        raise AssertionError(f"unexpected call {method} {path}")

    def _tree_of(self, commit):
        tree = self.commits[commit]["tree"]
        return {e["path"]: e["sha"] for e in self.trees.get(tree, [])}

    def _file_at(self, ref, name):
        if ref == "main":
            return self.files.get(name)
        sha = self._tree_of(self.refs[ref]).get(name)
        return self.blobs.get(sha) if sha else None

    def _compare(self, base, head):
        old, new = self._tree_of(base), self._tree_of(self.refs[head])
        out = []
        for name in sorted(set(old) | set(new)):
            if name not in new:
                out.append({"filename": name, "status": "removed", "sha": old[name]})
            elif name not in old:
                out.append({"filename": name, "status": "added", "sha": new[name]})
            elif old[name] != new[name]:
                out.append({"filename": name, "status": "modified", "sha": new[name]})
        return out

    def cloud_works(self, branch, changes: Dict[str, Any]):
        """What the Actions run does: a commit on the branch with these files changed (None removes)."""
        files = dict(self._tree_of(self.refs[branch]))
        for name, content in changes.items():
            if content is None:
                files.pop(name, None)
            else:
                sha = on.blob_sha(content)
                self.blobs[sha] = content
                files[name] = sha
        tree = self._id("t")
        self.trees[tree] = [{"path": n, "sha": s, "mode": "100644", "type": "blob"} for n, s in files.items()]
        commit = self._id("c")
        self.commits[commit] = {"tree": tree, "parents": [self.refs[branch]]}
        self.refs[branch] = commit
        self.run = {"id": 77, "name": f"overnight {branch}", "status": "completed", "conclusion": "success",
                    "html_url": "https://github.com/owner/jarvis-overnight/actions/runs/77",
                    "run_started_at": "2026-12-05T02:00:00Z", "updated_at": "2026-12-05T02:41:00Z"}


class GitHubIntegration:
    def __init__(self, fake):
        self.fake = fake

    def token(self):
        return "ghp_test"

    def _headers(self):
        return {"Authorization": "Bearer ghp_test"}

    def http(self):
        return self.fake


class Integrations:
    def __init__(self, github):
        self.github = github

    def get(self, key):
        return self.github if key == "github" else None


class Snapshots:
    def __init__(self):
        self.taken = []

    async def take(self, folder, label):
        self.taken.append(label)
        return {"number": 5}


class Engine:
    def __init__(self, records):
        self.records = {r["id"]: r for r in records}
        self.paused, self.resumed = [], []

    async def list(self, status=None, limit=100, **_):
        return [r for r in self.records.values() if status is None or r["status"] == status][:limit]

    async def get(self, task_id):
        return self.records.get(task_id, {})

    async def pause(self, task_id):
        self.paused.append(task_id)
        self.records[task_id]["status"] = "paused"
        return self.records[task_id]

    async def resume(self, task_id):
        self.resumed.append(task_id)
        self.records[task_id]["status"] = "queued"
        return self.records[task_id]


class Reach:
    def __init__(self):
        self.told = []

    async def tell(self, text, urgent=False, say="", key="", what=""):
        self.told.append(text)
        return {}


@pytest.fixture
def sealing(monkeypatch):
    from backend.core import secrets

    monkeypatch.setattr(secrets, "seal", lambda value: "sealed:" + value)
    monkeypatch.setattr(secrets, "unseal", lambda stored: stored.split("sealed:", 1)[1])


TOKEN = "sk-ant-oat01-" + "a" * 40


def _service(tmp_path, settings_store, fake, records=()):
    engine = Engine(list(records))
    services = {"integrations": Integrations(GitHubIntegration(fake)), "snapshots": Snapshots(),
                "tasks": engine, "reach_out": Reach()}
    service = on.Overnight(services, settings_store, tmp_path / "data")
    return service, services, engine


def _project(tmp_path):
    folder = tmp_path / "habit"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / "app.js").write_text("let a = 1;\n")
    (folder / "src" / "old.js").write_text("old\n")
    (folder / "notes.md").write_text("mine\n")
    (folder / ".env").write_text("SECRET=1\n")
    return folder


async def test_not_ready_until_both_tokens_are_there(tmp_path, settings_store, sealing):
    fake = FakeGitHub()
    service, _, _ = _service(tmp_path, settings_store, fake)
    ok, why = await service.ready()
    assert not ok and "claude setup-token" in why
    with pytest.raises(ValueError):
        await service.save_claude_token("not a token")
    saved = await service.save_claude_token(TOKEN)
    assert saved["saved"] and saved["uploaded"], saved
    assert fake.secret == {"value": TOKEN}                         # the repository's own copy, decrypted by GitHub
    assert fake.files[".github/workflows/overnight.yml"].decode() == on.WORKFLOW_TEXT
    assert (tmp_path / "data" / "vault" / "claude-code.token").read_text().startswith("sealed:")   # sealed, not plain
    assert (await service.ready())[0]
    removed = await service.forget_claude_token()
    assert removed == {"removed": True, "removed_from_github": True} and fake.secret == {}
    assert not (await service.ready())[0]


async def test_a_public_repository_is_refused(tmp_path, settings_store, sealing):
    fake = FakeGitHub()
    fake.repo_exists, fake.private = True, False
    service, _, _ = _service(tmp_path, settings_store, fake)
    with pytest.raises(on.OvernightError, match="public"):
        await service.prepare()


async def test_shutdown_hands_off_and_the_work_comes_home(tmp_path, settings_store, sealing):
    fake = FakeGitHub()
    folder = _project(tmp_path)
    record = {"id": "task-1", "type": "project", "status": "running", "name": "Habit tracker",
              "params": {"task": "build a habit tracker", "folder": str(folder)}}
    service, services, engine = _service(tmp_path, settings_store, fake, [record])
    await service.save_claude_token(TOKEN)

    outcome = await service.on_shutdown()
    assert outcome["handed"] == ["Habit tracker"] and engine.paused == ["task-1"]
    assert "Carrying on in the cloud" in services["reach_out"].told[0]
    job = service.job_for("task-1")
    branch = job["branch"]
    sent = fake._tree_of(fake.refs[branch])
    assert sorted(sent) == [".jarvis/job.md", "notes.md", "src/app.js", "src/old.js"]   # no .env
    assert "build a habit tracker" in fake.blobs[sent[".jarvis/job.md"]].decode()
    assert fake.dispatched == [{"ref": "main", "inputs": {"branch": branch, "minutes": "60"}}]

    # Nothing from the cloud yet: still working.
    assert await service.check() == []
    # The owner edits notes.md on the PC meanwhile; the cloud edits it too, changes app.js,
    # adds a test and removes old.js.
    (folder / "notes.md").write_text("mine, edited on the PC\n")
    fake.cloud_works(branch, {"src/app.js": b"let a = 2;\n", "notes.md": b"cloud notes\n",
                              "src/app.test.js": b"test\n", "src/old.js": None,
                              ".jarvis/report.md": b"Finished the tracker; 3 tests pass."})
    changed = await service.check()
    assert len(changed) == 1
    assert (folder / "src" / "app.js").read_text() == "let a = 2;\n"
    assert (folder / "src" / "app.test.js").read_text() == "test\n"
    assert not (folder / "src" / "old.js").exists()
    assert (folder / "notes.md").read_text() == "mine, edited on the PC\n"          # never overwritten
    assert (folder / "notes.md.overnight").read_text() == "cloud notes\n"
    assert services["snapshots"].taken == ["before the overnight work came back"]
    assert branch not in fake.refs                                                 # the temporary copy is gone
    assert engine.resumed == ["task-1"]                                            # the job collects it

    came_back = await service.wait("task-1", _no_log)
    assert came_back["done"] and "Finished the tracker" in came_back["result"]["report"]
    assert "notes.md" in came_back["result"]["report"]                             # the conflict is said
    assert came_back["result"]["minutes"] == 41.0
    assert service.job_for("task-1") is None


async def test_a_job_with_a_credential_in_its_files_stays_home(tmp_path, settings_store, sealing):
    fake = FakeGitHub()
    folder = _project(tmp_path)
    (folder / "src" / "config.js").write_text('const key = "ghp_' + "A" * 36 + '";\n')
    record = {"id": "task-2", "type": "project", "status": "running", "name": "Leaky",
              "params": {"task": "x", "folder": str(folder)}}
    service, services, engine = _service(tmp_path, settings_store, fake, [record])
    await service.save_claude_token(TOKEN)
    outcome = await service.on_shutdown()
    assert outcome["handed"] == [] and outcome["paused"] == ["Leaky"] and engine.paused == []
    assert "credential" in outcome["why"]
    assert not any(c.startswith("POST /repos/owner/jarvis-overnight/git/blobs") for c in fake.calls)
    assert "picks up where it stopped" in services["reach_out"].told[0]


async def test_without_setup_shutdown_only_says_what_pauses(tmp_path, settings_store, sealing):
    fake = FakeGitHub()
    record = {"id": "task-3", "type": "project", "status": "running", "name": "Game",
              "params": {"task": "x", "folder": str(_project(tmp_path))}}
    service, services, engine = _service(tmp_path, settings_store, fake, [record])
    outcome = await service.on_shutdown()
    assert outcome["handed"] == [] and outcome["paused"] == ["Game"] and fake.calls == []
    assert "picks up where it stopped" in services["reach_out"].told[0]


async def test_a_run_that_never_started_gives_the_job_back(tmp_path, settings_store, sealing):
    fake = FakeGitHub()
    record = {"id": "task-4", "type": "project", "status": "running", "name": "Game",
              "params": {"task": "x", "folder": str(_project(tmp_path))}}
    clock = [1000.0]
    service, _, engine = _service(tmp_path, settings_store, fake, [record])
    service._now = lambda: clock[0]
    await service.save_claude_token(TOKEN)
    await service.hand_off_now()
    clock[0] += on.NEVER_STARTED_SECONDS + 1
    await service.check()
    came_back = await service.wait("task-4", _no_log)
    assert came_back == {"done": False, "why": "GitHub never started the cloud run"}
    assert engine.resumed == ["task-4"]


# ---------------------------------------------------------------------------
# Hearing Windows shut down
# ---------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
async def test_the_hidden_window_saves_the_work_when_the_session_ends():
    import ctypes

    from backend.systemmon.shutdown_watch import WM_ENDSESSION, WM_QUERYENDSESSION, ShutdownWatch

    saved = []

    async def save():
        await asyncio.sleep(0.05)
        saved.append(True)
        return "ok"

    watch = ShutdownWatch(asyncio.get_running_loop(), save, wait_seconds=10)
    assert watch.start()
    send = ctypes.windll.user32.SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    send.restype = ctypes.c_ssize_t
    loop = asyncio.get_running_loop()
    try:
        # Only to this test's own window -- not a real shutdown.
        assert await loop.run_in_executor(None, send, watch.hwnd, WM_QUERYENDSESSION, 0, 0) == 1
        await loop.run_in_executor(None, send, watch.hwnd, WM_ENDSESSION, 0, 0)        # cancelled
        assert saved == []
        await loop.run_in_executor(None, send, watch.hwnd, WM_ENDSESSION, 1, 0)        # really ending
        assert saved == [True]
        assert watch.heard == ["query", "cancelled", "ending", "saved: ok"]
    finally:
        await watch.stop()
    assert not watch.running
