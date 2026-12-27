"""Project work that carries on while the PC is off (2.0).

The owner shuts the PC down every night, which used to end any project job
part-way. Two things now:

1. Always, with no setup: a project job keeps its Claude Code session in its
   checkpoint, so after the PC comes back on it carries on where it stopped
   (tasks/handlers/project.py).

2. Optional, once the owner adds two tokens at the PC (a GitHub token and a
   Claude Code token from `claude setup-token`): when Windows shuts down
   (systemmon/shutdown_watch.py) -- or when asked ("keep working on it
   overnight") -- an unfinished project job is handed to the cloud. Its files
   go, as one commit, to a branch of the owner's PRIVATE `orion-overnight`
   repository on GitHub; a GitHub Actions run carries the job on with Claude
   Code on the owner's own subscription, for a set time (60 minutes by
   default: private repositories get 2,000 free Actions minutes a month), and
   commits what it did. When the PC is on again, ORION brings the changed
   files home -- a local snapshot first, and a file the owner changed since is
   never overwritten (the cloud's copy is put beside it as `.overnight`) -- and
   deletes the branch: the copy on GitHub was only ever temporary.

Files that look like secrets (.env, keys) are never sent, and a job whose
files contain a credential isn't handed over at all (it resumes here instead).
The tokens are sealed on this PC with Windows' own encryption; the Claude
token is also stored, encrypted, as a secret of that private repository,
because that's how the cloud run signs in.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ..core.util import truncate

logger = logging.getLogger("orion.overnight")

API = "https://api.github.com"
SETTING = "overnight"
REPO_NAME = "orion-overnight"
WORKFLOW = "overnight.yml"
SECRET = "CLAUDE_CODE_OAUTH_TOKEN"
DEFAULT_MINUTES = 60
MAX_MINUTES = 300
MAX_FILES = 2000
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_TOTAL_BYTES = 200 * 1024 * 1024
CHECK_SECONDS = 5 * 60
FIRST_CHECK_SECONDS = 60
NEVER_STARTED_SECONDS = 45 * 60
TOKEN_SHAPE = re.compile(r"^sk-ant-oat01-[A-Za-z0-9_\-]{20,}$")

WORKFLOW_TEXT = """\
# Made by ORION. Carries on a project job from the owner's PC while it's switched off.
# Started by ORION (workflow_dispatch) with the job's branch; Claude Code signs in with the
# owner's own subscription token (a repository secret) and commits what it did to that branch.
name: ORION overnight
run-name: overnight ${{ inputs.branch }}
on:
  workflow_dispatch:
    inputs:
      branch:
        description: The job's branch
        required: true
      minutes:
        description: How long it may work
        required: true
        default: "60"
permissions:
  contents: write
jobs:
  work:
    runs-on: ubuntu-latest
    timeout-minutes: 320
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ inputs.branch }}
      - uses: actions/setup-node@v4
        with:
          node-version: 20
      - name: Install Claude Code
        run: npm install -g @anthropic-ai/claude-code
      - name: Work on the job
        env:
          CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
          MINUTES: ${{ inputs.minutes }}
        run: |
          mkdir -p .orion
          timeout "$(( MINUTES * 60 ))" claude -p "$(cat .orion/job.md)" \\
            --permission-mode acceptEdits \\
            --allowedTools "Read,Write,Edit,MultiEdit,Glob,Grep,LS,Bash,TodoWrite" \\
            --output-format json > .orion/claude.json || echo '{"stopped": true}' > .orion/stopped.json
      - name: Save the work
        if: always()
        env:
          BRANCH: ${{ inputs.branch }}
        run: |
          git config user.name "ORION overnight"
          git config user.email "orion-overnight@users.noreply.github.com"
          git add -A
          git commit -m "Overnight work" || echo "Nothing changed."
          git push origin "HEAD:refs/heads/$BRANCH"
"""

JOB_TEXT = """\
You are carrying on a coding job that was started on the owner's PC and interrupted because the
PC was switched off for the night. You are in a copy of the project's folder.

The job was: {task}

Look at what is already here, then finish the job. Test it the way the project is meant to be
tested. Don't add secrets or credentials to any file. When you stop, write a short report to
.orion/report.md: what you did, what you tested and how, and anything left undone. You have
about {minutes} minutes.
"""


class OvernightError(Exception):
    """Why work can't be handed to the cloud, in words for the owner."""


def blob_sha(content: bytes) -> str:
    """Git's id for a file's content -- what GitHub reports for each file -- worked out here."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def project_files(folder: Path) -> List[Path]:
    """What goes to the cloud: the project, without dependencies, build output, git or secret files."""
    from .pages import _SKIP_FOLDERS, _SKIP_NAMES

    files: List[Path] = []
    total = 0
    for path in sorted(Path(folder).rglob("*")):
        relative = path.relative_to(folder)
        if any(part in _SKIP_FOLDERS for part in relative.parts[:-1]) or not path.is_file():
            continue
        if _SKIP_NAMES.match(path.name) or relative.parts[0] in (".orion", ".jarvis"):
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            continue                                   # a big asset stays home; it isn't changed overnight
        total += size
        files.append(path)
    if len(files) > MAX_FILES:
        raise OvernightError(f"it has {len(files)} files (up to {MAX_FILES} go to the cloud)")
    if total > MAX_TOTAL_BYTES:
        raise OvernightError(f"it's {total // (1024 * 1024)} MB (up to {MAX_TOTAL_BYTES // (1024 * 1024)} MB go)")
    return files


class Overnight:
    def __init__(self, services: Dict[str, Any], settings_store, data_dir: Path, audit=None,
                 now: Optional[Callable[[], float]] = None) -> None:
        self.services = services
        self.settings_store = settings_store
        self.data_dir = Path(data_dir)
        self.audit = audit
        self._now = now or time.time
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self._task: Optional[asyncio.Task] = None
        self._lock: Optional[asyncio.Lock] = None
        self._back: Dict[str, Dict[str, Any]] = {}

    # -- lifecycle ------------------------------------------------------------------------
    async def start(self) -> None:
        state = await self.settings_store.get(SETTING, {}) or {}
        self.jobs = {j["task_id"]: j for j in state.get("jobs") or [] if j.get("task_id")}
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="overnight")

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_CHECK_SECONDS)
        while True:
            try:
                if self.jobs:
                    await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("overnight check failed", exc_info=True)
            await asyncio.sleep(CHECK_SECONDS)

    async def _save_jobs(self) -> None:
        await self.settings_store.patch(SETTING, {"jobs": list(self.jobs.values())}, actor="orion")

    # -- settings and tokens -----------------------------------------------------------------
    async def config(self) -> Dict[str, Any]:
        state = await self.settings_store.get(SETTING, {}) or {}
        return {"enabled": bool(state.get("enabled", True)),
                "minutes": max(10, min(int(state.get("minutes") or DEFAULT_MINUTES), MAX_MINUTES)),
                "secret_for": state.get("secret_for", ""), "repo": state.get("repo", "")}

    async def change(self, enabled: Optional[bool] = None, minutes: Optional[int] = None) -> Dict[str, Any]:
        updates: Dict[str, Any] = {}
        if enabled is not None:
            updates["enabled"] = bool(enabled)
        if minutes is not None:
            updates["minutes"] = max(10, min(int(minutes), MAX_MINUTES))
        if updates:
            await self.settings_store.patch(SETTING, updates, actor="user")
            await self._audit("overnight.settings", "changed", updates)
        return await self.status()

    def _vault(self) -> Path:
        return self.data_dir / "vault" / "claude-code.token"

    def has_claude_token(self) -> bool:
        return self._vault().is_file()

    def _claude_token(self) -> str:
        from ..core import secrets

        try:
            return secrets.unseal(self._vault().read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return ""

    async def save_claude_token(self, token: str) -> Dict[str, Any]:
        """Kept sealed on this PC; put in the private repository as a secret when GitHub is ready."""
        from ..core import secrets

        token = (token or "").strip()
        if not TOKEN_SHAPE.match(token):
            raise ValueError("That doesn't look like a Claude Code token. In a terminal, run “claude setup-token”, "
                             "sign in when it asks, and paste the token it prints (it starts sk-ant-oat01-).")
        path = self._vault()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.seal(token), encoding="utf-8")
        await self._audit("overnight.claude_token_saved", "", {})
        uploaded, why = False, ""
        try:
            await self.prepare(force_secret=True)
            uploaded = True
        except OvernightError as exc:
            why = str(exc)
        return {"saved": True, "uploaded": uploaded, "why": why}

    async def forget_claude_token(self) -> Dict[str, Any]:
        """Taking it away works at once: here, and the repository's copy too when GitHub answers."""
        removed = False
        try:
            self._vault().unlink()
            removed = True
        except FileNotFoundError:
            pass
        remote = False
        config = await self.config()
        if config["repo"]:
            try:
                await self._call("DELETE", f"/repos/{config['repo']}/actions/secrets/{SECRET}", ok=(204, 404))
                remote = True
            except OvernightError:
                pass
        await self.settings_store.patch(SETTING, {"secret_for": ""}, actor="user")
        await self._audit("overnight.claude_token_removed", "", {"here": removed, "github": remote})
        return {"removed": removed, "removed_from_github": remote}

    # -- GitHub ---------------------------------------------------------------------------
    def _github(self):
        integrations = self.services.get("integrations")
        github = integrations.get("github") if integrations is not None else None
        if github is None or not github.token():
            raise OvernightError("GitHub isn't connected. At the PC, add a GitHub token under Integrations → "
                                 "GitHub (classic, with the repo and workflow scopes).")
        return github

    async def _call(self, method: str, path: str, ok=(200, 201), **kwargs) -> Any:
        github = self._github()
        try:
            response = await github.http().request(method, f"{API}{path}", headers=github._headers(), **kwargs)
        except Exception as exc:
            raise OvernightError(f"couldn't reach GitHub ({type(exc).__name__})")
        if response.status_code not in ok:
            message = ""
            try:
                message = response.json().get("message", "")
            except ValueError:
                pass
            if response.status_code == 401:
                raise OvernightError("GitHub rejected the token (it may have expired). Add a new one at the PC.")
            if response.status_code in (403, 404) and ("scope" in message.lower() or "not accessible" in message.lower()):
                raise OvernightError("the GitHub token can't do this: it needs the repo and workflow scopes "
                                     "(classic token) to keep a private repository and start its runs.")
            raise OvernightError(f"GitHub said {response.status_code}: {truncate(message or response.text, 160)}")
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    async def ready(self) -> Tuple[bool, str]:
        config = await self.config()
        if not config["enabled"]:
            return False, "Handing work to the cloud is switched off."
        if not self.has_claude_token():
            return False, ("No Claude Code token yet. At the PC, run “claude setup-token” in a terminal and paste "
                           "the token under Overnight work.")
        try:
            self._github()
        except OvernightError as exc:
            return False, str(exc)
        return True, ""

    async def prepare(self, force_secret: bool = False) -> str:
        """The private repository, its workflow, and the Claude token as its secret. Returns owner/name."""
        login = (await self._call("GET", "/user")).get("login", "")
        if not login:
            raise OvernightError("GitHub didn't say whose token this is.")
        repo = f"{login}/{REPO_NAME}"
        info = await self._call("GET", f"/repos/{repo}", ok=(200, 404))
        if not info.get("full_name"):
            await self._call("POST", "/user/repos", json={
                "name": REPO_NAME, "private": True, "auto_init": True, "has_wiki": False, "has_projects": False,
                "description": "ORION: project work carried on while the PC is off. Temporary: each job's branch "
                               "is deleted once its work is back on the PC."})
            info = await self._ready_repo(repo)
        elif not info.get("private"):
            raise OvernightError(f"{repo} exists and is public. Project files only go to a private repository; "
                                 "make it private on GitHub or rename it.")
        branch = info.get("default_branch") or "main"
        path = f".github/workflows/{WORKFLOW}"
        existing = await self._call("GET", f"/repos/{repo}/contents/{path}?ref={branch}", ok=(200, 404))
        wanted = WORKFLOW_TEXT.encode("utf-8")
        if base64.b64decode(existing.get("content", "") or "") != wanted:
            body = {"message": "ORION: the overnight workflow", "branch": branch,
                    "content": base64.b64encode(wanted).decode("ascii")}
            if existing.get("sha"):
                body["sha"] = existing["sha"]
            await self._call("PUT", f"/repos/{repo}/contents/{path}", json=body)
        token = self._claude_token()
        fingerprint = hashlib.sha256(token.encode()).hexdigest()[:16] if token else ""
        config = await self.config()
        if token and (force_secret or config["secret_for"] != fingerprint):
            await self._set_secret(repo, token)
        await self.settings_store.patch(SETTING, {"repo": repo, "default_branch": branch,
                                                  "secret_for": fingerprint if token else ""}, actor="orion")
        return repo

    async def _ready_repo(self, repo: str) -> Dict[str, Any]:
        for _ in range(10):
            info = await self._call("GET", f"/repos/{repo}", ok=(200, 404))
            if info.get("full_name"):
                ref = await self._call("GET", f"/repos/{repo}/git/ref/heads/{info.get('default_branch') or 'main'}",
                                       ok=(200, 404, 409))
                if ref.get("object"):
                    return info
            await asyncio.sleep(2)
        raise OvernightError(f"GitHub made {repo} but it wasn't ready after 20 seconds.")

    async def _set_secret(self, repo: str, token: str) -> None:
        from nacl import encoding, public

        key = await self._call("GET", f"/repos/{repo}/actions/secrets/public-key")
        sealed = public.SealedBox(public.PublicKey(key["key"].encode("utf-8"), encoding.Base64Encoder()))
        value = base64.b64encode(sealed.encrypt(token.encode("utf-8"))).decode("ascii")
        await self._call("PUT", f"/repos/{repo}/actions/secrets/{SECRET}", ok=(201, 204),
                         json={"encrypted_value": value, "key_id": key["key_id"]})
        await self._audit("overnight.secret_set", repo, {})

    # -- handing over -------------------------------------------------------------------------
    def job_for(self, task_id: str) -> Optional[Dict[str, Any]]:
        return self.jobs.get(task_id)

    async def hand_off(self, record: Dict[str, Any], why: str = "the PC is shutting down") -> Dict[str, Any]:
        """One project job's files to a branch of the private repository, and its run started."""
        ok, reason = await self.ready()
        if not ok:
            raise OvernightError(reason)
        task_id = record["id"]
        if task_id in self.jobs:
            return self.jobs[task_id]
        params = record.get("params") or {}
        task = (params.get("task") or record.get("name") or "").strip()
        folder = Path(params.get("folder") or "")
        if not task or not str(folder) or not folder.is_dir():
            raise OvernightError("it has no project folder")
        if params.get("mode") in ("fix", "package"):
            raise OvernightError("fixing and packaging run on this PC only")
        files = project_files(folder)
        from .pages import scan

        found = scan(folder, files)
        if found:
            raise OvernightError("its files contain what look like credentials (" + "; ".join(found[:3])
                                 + "), and those never leave the PC")
        config = await self.config()
        repo = await self.prepare()
        minutes = config["minutes"]
        branch = f"job-{re.sub(r'[^A-Za-z0-9_-]', '', task_id)[:40]}"
        head = (await self._call("GET", f"/repos/{repo}/git/ref/heads/"
                                        f"{(await self.settings_store.get(SETTING, {}) or {}).get('default_branch') or 'main'}"))["object"]["sha"]
        manifest: Dict[str, str] = {}
        gate = asyncio.Semaphore(8)

        async def upload(path: Path) -> Dict[str, str]:
            content = path.read_bytes()
            relative = path.relative_to(folder).as_posix()
            manifest[relative] = blob_sha(content)
            async with gate:
                blob = await self._call("POST", f"/repos/{repo}/git/blobs", json={
                    "content": base64.b64encode(content).decode("ascii"), "encoding": "base64"})
            return {"path": relative, "mode": "100644", "type": "blob", "sha": blob["sha"]}

        tree = list(await asyncio.gather(*(upload(p) for p in files)))
        job_text = JOB_TEXT.format(task=task, minutes=minutes).encode("utf-8")
        tree.append({"path": ".orion/job.md", "mode": "100644", "type": "blob",
                     "sha": (await self._call("POST", f"/repos/{repo}/git/blobs", json={
                         "content": base64.b64encode(job_text).decode("ascii"), "encoding": "base64"}))["sha"]})
        made = await self._call("POST", f"/repos/{repo}/git/trees", json={"tree": tree})
        commit = await self._call("POST", f"/repos/{repo}/git/commits", json={
            "message": f"Job from the PC: {truncate(task, 120)}", "tree": made["sha"], "parents": [head]})
        await self._call("POST", f"/repos/{repo}/git/refs", ok=(201, 422),
                         json={"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
        await self._call("PATCH", f"/repos/{repo}/git/refs/heads/{branch}", json={"sha": commit["sha"], "force": True})
        await self._call("POST", f"/repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", ok=(204,),
                         json={"ref": (await self.settings_store.get(SETTING, {}) or {}).get("default_branch") or "main",
                               "inputs": {"branch": branch, "minutes": str(minutes)}})
        self._manifest_path(task_id).parent.mkdir(parents=True, exist_ok=True)
        self._manifest_path(task_id).write_text(json.dumps(manifest), encoding="utf-8")
        job = {"task_id": task_id, "name": truncate(record.get("name") or task, 80), "folder": str(folder),
               "repo": repo, "branch": branch, "base": commit["sha"], "handed_at": self._now(), "minutes": minutes,
               "status": "working", "run_id": 0, "why": why, "files": len(files)}
        self.jobs[task_id] = job
        await self._save_jobs()
        await self._audit("overnight.handed", job["name"], {"repo": repo, "branch": branch, "files": len(files),
                                                            "minutes": minutes, "why": why})
        return job

    async def on_shutdown(self) -> Dict[str, Any]:
        """Windows is shutting down: hand over what's running, if the cloud is set up; say so either way."""
        engine = self.services.get("tasks")
        running = []
        if engine is not None:
            try:
                running = [t for t in await engine.list(status="running", limit=20) if t.get("type") == "project"]
            except Exception:
                logger.debug("couldn't list running tasks at shutdown", exc_info=True)
        handed, here = [], []
        ok, why = await self.ready()
        problem = ""
        for record in running:
            if ok and record["id"] not in self.jobs:
                try:
                    await self.hand_off(record)
                    handed.append(record.get("name") or "a project")
                    try:
                        await engine.pause(record["id"])   # the local run stops; the cloud has it now
                    except Exception:
                        pass
                    continue
                except OvernightError as exc:
                    problem = str(exc)
                except Exception as exc:
                    problem = f"{type(exc).__name__}: {exc}"
            here.append(record.get("name") or "a project")
        if running:
            lines = ["💤 **The PC is shutting down.**"]
            if handed:
                lines.append("Carrying on in the cloud: " + "; ".join(truncate(n, 60) for n in handed)
                             + ". I'll bring it home when the PC is back on.")
            if here:
                lines.append("Paused until the PC is back on, then it picks up where it stopped: "
                             + "; ".join(truncate(n, 60) for n in here)
                             + (f" (it couldn't go to the cloud: {problem})" if problem else ""))
            reach = self.services.get("reach_out")
            if reach is not None:
                try:
                    await asyncio.wait_for(reach.tell("\n".join(lines), what="PC shutting down"), timeout=8)
                except Exception:
                    pass
        return {"handed": handed, "paused": here, "why": (problem or (why if not ok else "")) if here else ""}

    async def hand_off_now(self) -> Dict[str, Any]:
        """"Keep working on it overnight": the running project job stops here and carries on in the cloud."""
        engine = self.services.get("tasks")
        if engine is None:
            raise OvernightError("background tasks aren't running")
        running = [t for t in await engine.list(status="running", limit=20) if t.get("type") == "project"]
        if not running:
            raise OvernightError("no project job is running")
        record = running[0]
        job = await self.hand_off(record, why="asked")
        await engine.pause(record["id"])            # the local Claude Code stops; the cloud has it now
        return job

    def _manifest_path(self, task_id: str) -> Path:
        return self.data_dir / "overnight" / f"{re.sub(r'[^A-Za-z0-9_-]', '', task_id)}.json"

    # -- bringing it home ---------------------------------------------------------------------
    async def check(self, only: str = "") -> List[Dict[str, Any]]:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            changed = []
            for task_id, job in list(self.jobs.items()):
                if only and task_id != only:
                    continue
                if job["status"] not in ("working",):
                    continue
                try:
                    if await self._check_one(job):
                        changed.append(job)
                except OvernightError as exc:
                    job["last_problem"] = str(exc)
            if changed:
                await self._save_jobs()
            return changed

    async def _check_one(self, job: Dict[str, Any]) -> bool:
        run = await self._find_run(job)
        if run is None:
            if self._now() - float(job["handed_at"]) > NEVER_STARTED_SECONDS:
                job.update(status="failed", why_failed="GitHub never started the cloud run")
                await self._finish(job)
                return True
            return False
        job["run_id"], job["run_url"] = run.get("id"), run.get("html_url", "")
        if run.get("status") != "completed":
            return False
        job["conclusion"] = run.get("conclusion") or ""
        try:
            started = datetime.fromisoformat(str(run.get("run_started_at") or run.get("created_at")).replace("Z", "+00:00"))
            ended = datetime.fromisoformat(str(run.get("updated_at")).replace("Z", "+00:00"))
            job["cloud_minutes"] = round((ended - started).total_seconds() / 60, 1)
        except (TypeError, ValueError):
            job["cloud_minutes"] = 0
        await self._bring_home(job)
        return True

    async def _find_run(self, job: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if job.get("run_id"):
            return await self._call("GET", f"/repos/{job['repo']}/actions/runs/{job['run_id']}")
        found = await self._call("GET", f"/repos/{job['repo']}/actions/runs?event=workflow_dispatch&per_page=50")
        for run in found.get("workflow_runs") or []:
            if run.get("name") == f"overnight {job['branch']}" or run.get("display_title") == f"overnight {job['branch']}":
                return run
        return None

    async def _bring_home(self, job: Dict[str, Any]) -> None:
        repo, folder = job["repo"], Path(job["folder"])
        compare = await self._call("GET", f"/repos/{repo}/compare/{job['base']}...{job['branch']}")
        changes = [f for f in compare.get("files") or [] if not f.get("filename", "").startswith((".orion/", ".jarvis/"))]
        try:
            manifest = json.loads(self._manifest_path(job["task_id"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        report = await self._report(job)
        if not changes:
            job.update(status="failed" if job.get("conclusion") != "success" else "back",
                       why_failed=f"the cloud run ended ({job.get('conclusion') or 'unknown'}) without changing anything",
                       written=[], conflicts=[], report=report)
            if job["status"] == "back":
                job["result"] = self._result(job, [], [], report)
            await self._finish(job)
            return
        snapshots = self.services.get("snapshots")
        if snapshots is not None and folder.is_dir():
            try:
                snap = await snapshots.take(folder, "before the overnight work came back")
                job["snapshot_before"] = snap.get("number")
            except Exception:
                logger.info("no snapshot before bringing overnight work home", exc_info=True)
        written, conflicts, removed = [], [], []
        for change in changes:
            name, status = change["filename"], change.get("status")
            target = folder / name
            if not str(target.resolve()).startswith(str(folder.resolve())):
                continue                                            # never outside the project
            here = _local_sha(target)
            untouched = here is None or here == manifest.get(name)
            if status == "removed":
                if here is not None and here == manifest.get(name):
                    target.unlink()
                    removed.append(name)
                continue
            blob = await self._call("GET", f"/repos/{repo}/git/blobs/{change['sha']}")
            content = base64.b64decode(blob.get("content") or "")
            if not untouched and here != change["sha"]:
                target = target.with_name(target.name + ".overnight")
                conflicts.append(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            written.append(name)
            if status == "renamed" and change.get("previous_filename"):
                old = folder / change["previous_filename"]
                if _local_sha(old) is not None and _local_sha(old) == manifest.get(change["previous_filename"]):
                    old.unlink()
                    removed.append(change["previous_filename"])
        job.update(status="back", written=written, conflicts=conflicts, removed=removed, report=report)
        job["result"] = self._result(job, written, conflicts, report)
        await self._finish(job)

    async def _report(self, job: Dict[str, Any]) -> str:
        # .jarvis/: a night run sent off before the rename (3.0) writes where it was told to then
        for path in (".orion/report.md", ".orion/claude.json", ".jarvis/report.md", ".jarvis/claude.json"):
            got = await self._call("GET", f"/repos/{job['repo']}/contents/{path}?ref={job['branch']}", ok=(200, 404))
            if not got.get("content"):
                continue
            text = base64.b64decode(got["content"]).decode("utf-8", "replace")
            if path.endswith(".json"):
                try:
                    text = str(json.loads(text).get("result") or "")
                except ValueError:
                    text = ""
            if text.strip():
                return truncate(text.strip(), 4000)
        return ""

    def _result(self, job: Dict[str, Any], written: List[str], conflicts: List[str], report: str) -> Dict[str, Any]:
        note = ""
        if conflicts:
            note = ("\n\n⚠️ You changed " + ", ".join(conflicts[:5]) + " on the PC since; the cloud's versions are "
                    "beside them as .overnight files.")
        if job.get("conclusion") and job["conclusion"] != "success":
            note += f"\n\n(The cloud run ended as “{job['conclusion']}”: it may have run out of its time.)"
        return {"engine": "claude-code (cloud)", "report": (report or "It finished without writing a report.") + note,
                "folder": job["folder"], "files": [str(Path(job["folder"]) / w) for w in written],
                "passes": 1, "minutes": job.get("cloud_minutes", 0), "cloud_run": job.get("run_url", ""),
                "snapshot_before": job.get("snapshot_before")}

    async def _finish(self, job: Dict[str, Any]) -> None:
        """The branch was only ever temporary: gone once the work is home (or the run failed)."""
        try:
            await self._call("DELETE", f"/repos/{job['repo']}/git/refs/heads/{job['branch']}", ok=(204, 404, 422))
            job["branch_deleted"] = True
        except OvernightError:
            job["branch_deleted"] = False
        try:
            self._manifest_path(job["task_id"]).unlink()
        except OSError:
            pass
        await self._audit("overnight.back" if job["status"] == "back" else "overnight.failed", job["name"],
                          {"written": len(job.get("written") or []), "conflicts": job.get("conflicts") or [],
                           "conclusion": job.get("conclusion", ""), "why": job.get("why_failed", "")})
        engine = self.services.get("tasks")
        if engine is not None:
            try:
                record = await engine.get(job["task_id"])
                if record.get("status") == "paused":
                    await engine.resume(job["task_id"])         # it collects the result (handler: wait)
            except Exception:
                logger.debug("couldn't resume the task after the overnight work", exc_info=True)

    async def wait(self, task_id: str, log: Callable[[str], Awaitable[None]]) -> Dict[str, Any]:
        """For the project job: until its cloud work is home. {'done': True, 'result'} or {'done': False, 'why'}."""
        said = 0.0
        while True:
            job = self.jobs.get(task_id)
            if job is None:
                return {"done": False, "why": "it isn't in the cloud"}
            if job["status"] == "working":
                await self.check(only=task_id)
                job = self.jobs.get(task_id) or job
            if job["status"] == "back":
                self.jobs.pop(task_id, None)
                await self._save_jobs()
                return {"done": True, "result": job.get("result") or {}}
            if job["status"] == "failed":
                self.jobs.pop(task_id, None)
                await self._save_jobs()
                return {"done": False, "why": job.get("why_failed") or "the cloud run failed"}
            if time.monotonic() - said > 30 * 60:
                said = time.monotonic()
                await log("Still working in the cloud" + (f": {job['run_url']}" if job.get("run_url") else "."))
            await asyncio.sleep(CHECK_SECONDS)

    # -- for the panel -----------------------------------------------------------------------
    async def status(self) -> Dict[str, Any]:
        config = await self.config()
        ok, why = await self.ready()
        github = False
        try:
            self._github()
            github = True
        except OvernightError:
            pass
        return {"enabled": config["enabled"], "minutes": config["minutes"], "cloud_ready": ok, "why": why,
                "github": github, "claude_token": self.has_claude_token(), "repo": config["repo"],
                "jobs": [{k: v for k, v in j.items() if k not in ("result", "base")} for j in self.jobs.values()]}

    async def _audit(self, event: str, subject: str, detail: Dict[str, Any]) -> None:
        if self.audit is not None:
            try:
                await self.audit.record(event, subject=subject, detail=detail)
            except Exception:
                logger.debug("couldn't audit %s", event, exc_info=True)


def _local_sha(path: Path) -> Optional[str]:
    try:
        return blob_sha(path.read_bytes())
    except OSError:
        return None
