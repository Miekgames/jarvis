"""Snapshots of a project, kept in git, that never touch the owner's own work.

The owner's choice (2026-12-05): every project is a git repo; ORION takes a
snapshot before and after each change it makes and can put a project back to
any of them by number, name or date. Nothing leaves the PC.

A snapshot must not be a commit on the owner's branch: a folder that is
already a repository has its own history, its own staged files, and maybe a
half-done change of the owner's. So snapshots live apart:

  * files are added to a private index (``.git/orion-snapshot-index``),
    never the owner's own, so what they have staged stays staged;
  * the commit goes on ``refs/orion/snapshots/NNNN``, never a branch, so
    ``git log`` and ``git status`` look exactly as they did;
  * a folder inside a bigger repository only ever snapshots and restores
    its own files.

Putting a project back first snapshots what's there now, so every restore
can itself be undone, and the result is checked against the snapshot rather
than assumed.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("orion.snapshots")

REF_PREFIX = "refs/orion/snapshots/"
OLD_REF_PREFIX = "refs/jarvis/snapshots/"     # where they were kept before the rename (3.0)
INDEX_NAME = "orion-snapshot-index"
# Never kept: rebuilt by the project's own tools, and often huge.
SKIP_DIRS = ("node_modules", ".venv", "venv", "env", "__pycache__", ".pytest_cache", ".mypy_cache",
             ".next", ".cache", ".parcel-cache", ".turbo", ".gradle", "target",
             "release")                         # ORION's own packaged .exe: rebuilt, never worth a snapshot
# A file this big is left out rather than copied into the history on every snapshot.
MAX_FILE_BYTES = 50 * 1024 * 1024
# Snapshot commits name ORION, not the owner.
_IDENTITY = {"GIT_AUTHOR_NAME": "ORION", "GIT_AUTHOR_EMAIL": "orion@localhost",
             "GIT_COMMITTER_NAME": "ORION", "GIT_COMMITTER_EMAIL": "orion@localhost"}
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class SnapshotError(RuntimeError):
    pass


async def _git(args: List[str], cwd: Path, env: Optional[Dict[str, str]] = None, stdin: Optional[bytes] = None,
               timeout: float = 300) -> Tuple[int, str]:
    full_env = dict(os.environ)
    full_env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    full_env.update(env or {})
    try:
        # Byte for byte: no line-ending conversion on the way in or out, whatever git is set to.
        process = await asyncio.create_subprocess_exec(
            "git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", *args, cwd=str(cwd), env=full_env,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, creationflags=_NO_WINDOW)
    except FileNotFoundError:
        raise SnapshotError("git isn't installed on this PC, so projects can't be snapshotted.")
    try:
        out, _ = await asyncio.wait_for(process.communicate(stdin), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        raise SnapshotError("git took too long.")
    return process.returncode, out.decode("utf-8", errors="replace").strip()


async def _ok(args: List[str], cwd: Path, **kw) -> str:
    code, out = await _git(args, cwd, **kw)
    if code != 0:
        raise SnapshotError(f"git {args[0]} failed: {out[:300]}")
    return out


class Repo:
    """Where a project's snapshots are kept: its repository, and its own part of it."""

    def __init__(self, folder: Path, top: Path):
        self.folder, self.top = folder, top
        rel = folder.resolve().relative_to(top.resolve()).as_posix() if folder.resolve() != top.resolve() else ""
        self.rel = rel                                    # "" when the project is the whole repo
        self.git_dir: Optional[Path] = None

    @property
    def pathspec(self) -> List[str]:
        spec = [self.rel or "."]
        for name in SKIP_DIRS:
            spec.append(f":(exclude,glob)**/{name}/**")
        return spec

    @property
    def env(self) -> Dict[str, str]:
        return {"GIT_INDEX_FILE": str(self.git_dir / INDEX_NAME), **_IDENTITY}


async def open_repo(folder: Path, create: bool = True) -> Repo:
    folder = Path(folder)
    if not folder.is_dir():
        raise SnapshotError(f"There's no folder {folder}.")
    code, top = await _git(["rev-parse", "--show-toplevel"], folder)
    if code != 0:
        if not create:
            raise SnapshotError(f"{folder.name} has no snapshots yet.")
        await _ok(["init", "-q"], folder)
        top = str(folder)
    repo = Repo(folder, Path(top))
    repo.git_dir = Path(await _ok(["rev-parse", "--absolute-git-dir"], folder))
    return repo


def _too_big(repo: Repo) -> List[str]:
    """Files too large to keep, as exclusions."""
    out = []
    base = repo.folder
    for path in base.rglob("*"):
        if any(part in SKIP_DIRS or part == ".git" for part in path.relative_to(base).parts):
            continue
        try:
            if path.is_file() and path.stat().st_size > MAX_FILE_BYTES:
                rel = path.resolve().relative_to(repo.top.resolve()).as_posix()
                out.append(f":(exclude,literal){rel}")
        except OSError:
            continue
    return out


async def _adopt_old_refs(repo: Repo) -> None:
    """Snapshots taken while it was JARVIS (refs/jarvis/snapshots/NNNN): moved to ORION's refs, once, same numbers."""
    try:
        old = await _ok(["for-each-ref", "--format=%(refname)%09%(objectname)", OLD_REF_PREFIX], repo.top)
    except Exception:
        return
    for line in old.splitlines():
        ref, _, commit = line.partition("\t")
        if not commit:
            continue
        try:
            await _ok(["update-ref", REF_PREFIX + ref[len(OLD_REF_PREFIX):], commit], repo.top)
            await _ok(["update-ref", "-d", ref], repo.top)
        except Exception:
            return


async def _snapshot_refs(repo: Repo) -> List[Dict[str, Any]]:
    await _adopt_old_refs(repo)
    out = await _ok(["for-each-ref", "--sort=-refname",
                     "--format=%(refname)%09%(objectname)%09%(creatordate:iso-strict)%09%(contents:subject)",
                     REF_PREFIX], repo.top)
    items = []
    for line in out.splitlines():
        parts = line.split("\t", 3)
        if len(parts) < 4:
            continue
        ref, sha, when, subject = parts
        number = int(ref.rsplit("/", 1)[-1]) if ref.rsplit("/", 1)[-1].isdigit() else 0
        scope, _, label = subject.partition(": ") if subject.startswith("[") else ("", "", subject)
        items.append({"number": number, "ref": ref, "commit": sha, "when": when,
                      "label": label or subject, "scope": scope.strip("[]")})
    # Only this project's, when the repository holds more than one.
    return [i for i in items if i["scope"] == (repo.rel or ".")]


class Snapshots:
    def __init__(self, audit=None):
        self.audit = audit
        self._locks: Dict[str, asyncio.Lock] = {}

    def _lock(self, folder: Path) -> asyncio.Lock:
        key = str(Path(folder).resolve()).lower()
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    async def take(self, folder: Path, label: str) -> Dict[str, Any]:
        """Snapshot the project as it is now. Nothing new since the last one: that one is returned."""
        async with self._lock(folder):
            return await self._take(folder, label)

    async def _stage(self, repo: Repo) -> str:
        """The project's current files in the private index; their tree."""
        code, _ = await _git(["rev-parse", "--verify", "-q", "HEAD"], repo.top)
        await _ok(["read-tree", "HEAD"] if code == 0 else ["read-tree", "--empty"], repo.top, env=repo.env)
        await _ok(["add", "-A", "--", *repo.pathspec, *_too_big(repo)], repo.top, env=repo.env)
        return await _ok(["write-tree"], repo.top, env=repo.env)

    async def _take(self, folder: Path, label: str) -> Dict[str, Any]:
        repo = await open_repo(folder)
        tree = await self._stage(repo)
        existing = await _snapshot_refs(repo)
        if existing:
            last_tree = await _ok(["rev-parse", f"{existing[0]['commit']}^{{tree}}"], repo.top)
            if await self._same_part(repo, last_tree, tree):
                return {**existing[0], "changed": False, "folder": str(folder)}
        everything = await _ok(["for-each-ref", "--format=%(refname)", REF_PREFIX], repo.top)
        numbers = [int(r.rsplit("/", 1)[-1]) for r in everything.splitlines() if r.rsplit("/", 1)[-1].isdigit()]
        number = max(numbers, default=0) + 1
        label = " ".join((label or "snapshot").split())[:200]
        args = ["commit-tree", tree, "-m", f"[{repo.rel or '.'}]: {label}"]
        if existing:
            args[2:2] = ["-p", existing[0]["commit"]]
        commit = await _ok(args, repo.top, env=repo.env)
        ref = f"{REF_PREFIX}{number:04d}"
        await _ok(["update-ref", ref, commit], repo.top)
        files = await _ok(["ls-tree", "-r", "--name-only", tree, "--", repo.rel or "."], repo.top)
        item = {"number": number, "ref": ref, "commit": commit, "label": label,
                "when": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                "scope": repo.rel or ".", "changed": True, "files": len(files.splitlines()),
                "folder": str(folder)}
        await self._audit("project.snapshot", folder, {"number": number, "label": label})
        return item

    async def list(self, folder: Path, limit: int = 30) -> List[Dict[str, Any]]:
        try:
            repo = await open_repo(folder, create=False)
        except SnapshotError:
            return []
        return (await _snapshot_refs(repo))[:limit]

    async def restore(self, folder: Path, which: str) -> Dict[str, Any]:
        """Put the project back to a snapshot. What's there now is snapshotted first."""
        async with self._lock(folder):
            repo = await open_repo(folder, create=False)
            snapshots = await _snapshot_refs(repo)
            target = pick(snapshots, which)
            if target is None:
                raise LookupError(f"There's no snapshot matching “{which}”."
                                  + (f" The latest is #{snapshots[0]['number']}." if snapshots else ""))
            before = await self._take(folder, f"before going back to #{target['number']}")
            # The private index now holds what's here; restoring against it also removes files that
            # didn't exist in the snapshot. The owner's own index and branch are never touched.
            await _ok(["restore", f"--source={target['commit']}", "--worktree", "--", *repo.pathspec],
                      repo.top, env=repo.env)
            now = await self._stage(repo)
            wanted = await _ok(["rev-parse", f"{target['commit']}^{{tree}}"], repo.top)
            same = await self._same_part(repo, now, wanted)
            await self._audit("project.restore", folder, {"to": target["number"], "saved_first": before["number"],
                                                          "verified": same})
            return {"restored": target, "saved_first": before, "verified": same, "folder": str(folder)}

    async def _same_part(self, repo: Repo, tree_a: str, tree_b: str) -> bool:
        code, out = await _git(["diff", "--name-only", tree_a, tree_b, "--", *repo.pathspec], repo.top)
        return code == 0 and not out.strip()

    async def changes(self, folder: Path, a: str, b: str = "") -> str:
        """What changed between two snapshots (or a snapshot and now), file by file."""
        repo = await open_repo(folder, create=False)
        snapshots = await _snapshot_refs(repo)
        first = pick(snapshots, a)
        if first is None:
            raise LookupError(f"There's no snapshot matching “{a}”.")
        if b:
            second = pick(snapshots, b)
            if second is None:
                raise LookupError(f"There's no snapshot matching “{b}”.")
            other = second["commit"]
        else:
            other = await self._stage(repo)
        return await _ok(["diff", "--stat", first["commit"], other, "--", *repo.pathspec], repo.top)

    async def _audit(self, action: str, folder: Path, detail: Dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            await self.audit.record(action, subject=str(folder), detail=detail)
        except Exception:
            logger.debug("audit failed", exc_info=True)


_WHEN_WORDS = {"today": 0, "yesterday": 1}


def pick(snapshots: List[Dict[str, Any]], which: str) -> Optional[Dict[str, Any]]:
    """A snapshot by what the owner said: "3", "#3", "the last one", "before the fix", "yesterday",
    "this morning", "2pm". Newest first in ``snapshots``."""
    if not snapshots:
        return None
    said = " ".join((which or "").lower().split()).strip(" .?!")
    if said in ("", "last", "the last one", "latest", "the latest", "newest"):
        return snapshots[0]
    if said in ("previous", "the previous one", "the one before", "before that", "last but one"):
        return snapshots[1] if len(snapshots) > 1 else None
    number = re.fullmatch(r"(?:#|no\.?\s*|number\s+|snapshot\s+)?(\d+)", said)
    if number:
        return next((s for s in snapshots if s["number"] == int(number.group(1))), None)
    if said in ("first", "the first one", "the original", "original", "the start"):
        return snapshots[-1]
    # A time: the last snapshot taken at or before it.
    moment = _moment(said)
    if moment is not None:
        for s in snapshots:
            try:
                taken = datetime.fromisoformat(s["when"])
            except ValueError:
                continue
            if taken.astimezone() <= moment:
                return s
        return None
    # Words of the label: the newest whose label has them all.
    words = [w for w in re.findall(r"[a-z0-9]+", said) if w not in ("the", "a", "an", "one", "snapshot", "version")]
    for s in snapshots:
        label = s["label"].lower()
        if words and all(w in label for w in words):
            return s
    return None


def _moment(said: str) -> Optional[datetime]:
    now = datetime.now().astimezone()
    day = now
    for word, back in _WHEN_WORDS.items():
        if word in said:
            day = now - timedelta(days=back)
            if said.strip() == word:
                end = day.replace(hour=23, minute=59, second=59) if back else now
                return end
    if "this morning" in said:
        return now.replace(hour=12, minute=0, second=0) if now.hour >= 12 else now
    clock = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", said)
    if clock:
        hour = int(clock.group(1)) % 12 + (12 if clock.group(3) == "pm" else 0)
        return day.replace(hour=hour, minute=int(clock.group(2) or 0), second=59)
    ago = re.search(r"\b(\d+|an?|one|two|three)\s+(minute|hour|day)s?\s+ago\b", said)
    if ago:
        n = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3}.get(ago.group(1)) or int(ago.group(1))
        return now - timedelta(**{f"{ago.group(2)}s": n})
    return None
