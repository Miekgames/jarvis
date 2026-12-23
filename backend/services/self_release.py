"""JARVIS knows itself, and publishes its own updates (2026-12-09).

The owner's ask: "make it self aware, i want it to be able to publish a new update to its own
github, and other things too".

What it knows (`facts()`): its version and edition, how big its code is, how long it has been
running, recent errors in its own log, its tools, its database version, how many changes are
waiting to go out, and -- from GitHub's public API (`github()`) -- its latest releases and their
downloads, its stars, and the issues people have opened.

Publishing an update goes step by step. `prepare()` does everything that stays on this PC, and
`publish()` the part that's public and permanent:

  1. port      (the owner's own copy only) what changed here since the last update is carried to
               the public copy, file by file. A file the public copy never changed is copied; one it
               did change is patched hunk by hunk; a hunk that won't apply cleanly is left for a
               person, untouched, and listed. New files are only carried from the code folders. A
               snapshot of the public copy is taken first, so the port can be put back.
  2. version   the next version (2.0.1 -> 2.0.2 unless told) in backend/__init__.py and
               frontend/package.json (and its lock), in both copies.
  3. notes     docs/releases/vX.Y.Z.md: kept if it's written, otherwise drafted by the model from the
               changes, for the owner to read and change before anything is published.
  4. scan      every file that would go public is searched for secrets (token shapes, the values of
               this PC's API keys and tokens) and personal details (the owner's name, this PC's name
               and addresses, its Tailscale names, email addresses, and the words the owner lists).
               One hit stops it, and the reply says where -- never the value itself.
  5. tests     the public copy's whole test suite must pass, on exactly the files that will go out.
  6. publish   only on the owner's yes (always asked; from a phone only if it may change JARVIS's
               code): commit, push main, tag vX.Y.Z, push the tag. Never a force-push and never
               rewritten history; it stops if GitHub has commits this copy doesn't.
  7. watch     GitHub's release workflow builds the download; JARVIS says when it's really up, with
               the link, or that it failed and where to look.

JARVIS never signs in to GitHub. The push uses the sign-in git already has on this PC, or the
GitHub token the owner added at the PC (Integrations). With neither, it says so and the update
waits, committed, until it can go.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import logging
import os
import platform
import re
import shutil
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from .. import __version__
from ..core import versions
from ..core.events import bus
from ..core.proc import no_window
from ..core.util import now_iso

logger = logging.getLogger("jarvis.self_release")

# Where JARVIS's own code lives on GitHub. Public already: it's where the release workflow runs.
HOME_REPO = "Miekgames/jarvis"
API = "https://api.github.com"
SETTING = "self_release"                  # {"repo", "source", "branch", "never_publish": [...]}
STATE = "self_release_state"              # where an update stands; survives a restart
GITHUB_CACHE_S = 600
TEST_TIMEOUT_S = 60 * 60
WATCH_EVERY_S = 20
WATCH_FOR_S = 40 * 60

# What the port looks at. Changes reach files the public copy already has; NEW files only come
# from the code folders -- a new private note in docs/ is not something to publish unasked.
PORT_DIRS = ("backend", "frontend", "tests", "docs", "scripts")
NEW_FILE_DIRS = ("backend/", "frontend/src/", "frontend/public/", "tests/")
SKIP_PARTS = {"node_modules", "dist", "__pycache__", ".pytest_cache", ".vite", "data", "backups"}
TEXT_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".cjs", ".mjs", ".css", ".html", ".json", ".md", ".txt",
                 ".ps1", ".bat", ".svg", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".webmanifest"}
BINARY_SUFFIXES = {".png", ".ico", ".jpg", ".jpeg", ".webp", ".woff", ".woff2"}
# Never carried to the public copy: the version is set by the release itself, and these exist
# only in the owner's copy (spoken self-edit is theirs alone).
PRIVATE_ONLY = {"backend/__init__.py", "tests/test_selfedit_multi.py", "tests/test_selfedit_say.py",
                "backend/services/release_terms_private.py"}

# Shapes of real secrets. Fake ones in tests are built from pieces, so these don't match them.
SECRET_SHAPES = [
    ("a GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("an AI provider key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}")),
    ("a Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("an AWS key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("a Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("a Discord bot token", re.compile(r"\b[MN][A-Za-z\d]{23,25}\.[\w-]{6}\.[\w-]{27,}")),
    ("a Groq / xAI / Hugging Face key", re.compile(r"\b(?:gsk_[A-Za-z0-9]{40,}|xai-[A-Za-z0-9]{40,}|"
                                                    r"hf_[A-Za-z0-9]{30,})")),
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]
_SECRET_ENV = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CLIENT_ID|WEBHOOK|PRIVATE|COOKIE", re.I)

# 3.0: a test build has a stage after it: 3.0.0-alpha1, -beta2, -rc1 (core/versions.py).
_VERSION_PY = re.compile(r'^(__version__\s*=\s*")(\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?)(")', re.M)
_VERSION_JSON = re.compile(r'("version"\s*:\s*")(\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?)(")')
_SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-(?:alpha|beta|rc)\.?\d+)?$", re.I)

NOTES_SYSTEM = (
    "You write the release notes for JARVIS, an open-source personal AI assistant for Windows. Plain, "
    "friendly English for people who use it, not programmers. Markdown only, in this shape:\n"
    "# JARVIS vX.Y.Z\n\n<one or two sentences: what this update is about>\n\n## <a feature or area>\n\n"
    "- **<what changed>**: <what it means for the user>\n\n... and a last section '## Fixes' if any bugs "
    "were fixed. Only describe changes that are really in the material you're given; never invent "
    "features. No file names unless a user needs them. No names of people, no computer names, no "
    "addresses, no email addresses, no keys."
)


class ReleaseError(RuntimeError):
    """Something the owner should hear in plain words."""


def bump(version: str) -> str:
    """The next release: 2.0.1 -> 2.0.2; after a test build, the release it was for (3.0.0-alpha1 -> 3.0.0)."""
    found = versions.parse(version)
    if not found:
        return "0.0.1"
    major, minor, patch, stage, _ = found
    return f"{major}.{minor}.{patch}" if stage != versions.RELEASED else f"{major}.{minor}.{patch + 1}"


def newer(a: str, b: str) -> bool:
    """Is version a newer than b? (A test build comes before its release.)"""
    return versions.newer(a, b)


def merge(base: str, new: str, theirs: str) -> Optional[str]:
    """`base -> new` applied to `theirs`, hunk by hunk; None when any hunk won't apply cleanly.

    Each hunk's old lines (with up to three lines either side) must be found exactly in `theirs`,
    nearest where they're expected and after the hunk before. If that fails, once more with one
    line of context -- and then the match has to be the only one. Nothing is guessed."""
    old_lines = base.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    out = theirs.splitlines(keepends=True)
    shift, floor = 0, 0
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for group in matcher.get_grouped_opcodes(3):
        i1, i2, j1, j2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        placed = _place(out, old_lines[i1:i2], i1 + shift, floor)
        if placed is None:
            # Trim the context to one line each side and look again; must be unique.
            first, last = group[0], group[-1]
            cut_front = (first[2] - first[1] - 1) if first[0] == "equal" else 0
            cut_back = (last[2] - last[1] - 1) if last[0] == "equal" else 0
            cut_front, cut_back = max(cut_front, 0), max(cut_back, 0)
            ti1, ti2 = i1 + cut_front, i2 - cut_back
            tj1, tj2 = j1 + cut_front, j2 - cut_back
            placed = _place(out, old_lines[ti1:ti2], ti1 + shift, floor, unique=True)
            if placed is None:
                return None
            i1, i2, j1, j2 = ti1, ti2, tj1, tj2
        replacement = new_lines[j1:j2]
        out[placed:placed + (i2 - i1)] = replacement
        shift = placed - i1 + (len(replacement) - (i2 - i1))
        floor = placed + len(replacement)
    return "".join(out)


def _place(lines: List[str], block: List[str], expected: int, floor: int, unique: bool = False) -> Optional[int]:
    if not block:
        return min(max(expected, floor), len(lines))
    size = len(block)
    hits = [i for i in range(floor, len(lines) - size + 1) if lines[i:i + size] == block]
    if not hits or (unique and len(hits) > 1):
        return None
    return min(hits, key=lambda i: abs(i - expected))


def _read(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None


def _text(raw: Optional[bytes]) -> Optional[str]:
    if raw is None:
        return None
    return raw.decode("utf-8", errors="surrogateescape").replace("\r\n", "\n")


def _write_like(path: Path, text: str, like: Optional[bytes]) -> None:
    """Write `text` (\\n endings) with the line endings the file had (CRLF if it had any)."""
    crlf = like is not None and b"\r\n" in like
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (text.replace("\n", "\r\n") if crlf else text).encode("utf-8", errors="surrogateescape")
    path.write_bytes(data)


def in_scope(rel: str) -> bool:
    parts = rel.split("/")
    if parts[0] not in PORT_DIRS or SKIP_PARTS.intersection(parts):
        return False
    suffix = Path(rel).suffix.lower()
    return suffix in TEXT_SUFFIXES or suffix in BINARY_SUFFIXES


def _tree(root: Path) -> Dict[str, Path]:
    found: Dict[str, Path] = {}
    for top in PORT_DIRS:
        base = root / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_PARTS and not d.startswith(".")]
            for name in filenames:
                full = Path(dirpath) / name
                rel = full.relative_to(root).as_posix()
                if in_scope(rel):
                    found[rel] = full
    return found


class SelfRelease:
    def __init__(self, settings, settings_store, db=None, activity=None, audit=None, snapshots=None,
                 notifications=None, orchestrator=None, integrations=None, registry=None):
        self.settings = settings
        self.store = settings_store
        self.db = db
        self.activity = activity
        self.audit = audit
        self.snapshots = snapshots
        self.notifications = notifications
        self.orchestrator = orchestrator
        self.integrations = integrations
        self.registry = registry
        self.root = Path(getattr(settings, "ROOT", Path(__file__).resolve().parents[2]))
        self.home = Path(getattr(settings, "DATA_DIR", self.root / "data")) / "self-release"
        self.started = time.time()
        self._job: Optional[asyncio.Task] = None
        self._watch: Optional[asyncio.Task] = None
        self._procs: set = set()
        self._check: Optional[asyncio.Task] = None
        self._github_cache: Tuple[float, Dict[str, Any]] = (0.0, {})
        self._code_cache: Tuple[float, Dict[str, Any]] = (0.0, {})
        self._lock = asyncio.Lock()
        self._conversation: Optional[str] = None

    # ==================================================================
    # where things are
    # ==================================================================
    def _config(self) -> Dict[str, Any]:
        return dict(self.store.get_cached(SETTING, {}) or {}) if self.store is not None else {}

    def repo(self) -> Optional[Path]:
        """The git clone updates are published from: set by the owner, else the '-public' copy
        beside this one, else this copy itself when it's a clone of a GitHub repository."""
        chosen = self._config().get("repo")
        candidates = [Path(chosen)] if chosen else [self.root.parent / f"{self.root.name}-public", self.root]
        for folder in candidates:
            if (folder / ".git").exists() and self._origin(folder):
                return folder
        return None

    def source(self) -> Optional[Path]:
        """Where changes are carried from: this copy, when updates are published from another."""
        repo = self.repo()
        if repo is None:
            return None
        configured = self._config().get("source")
        source = Path(configured) if configured else self.root
        try:
            if source.resolve() == repo.resolve():
                return None
        except OSError:
            return None
        return source if source.is_dir() else None

    def _origin(self, folder: Path) -> str:
        try:
            text = (folder / ".git" / "config").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        block = re.search(r'\[remote "origin"\][^\[]*?url\s*=\s*(\S+)', text)
        return block.group(1) if block and "github.com" in block.group(1) else ""

    def slug(self) -> str:
        """owner/name of the GitHub repository: the release folder's origin, else JARVIS's home."""
        repo = self.repo()
        url = self._origin(repo) if repo else ""
        m = re.search(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
        return f"{m.group(1)}/{m.group(2)}" if m else HOME_REPO

    def branch(self) -> str:
        return str(self._config().get("branch") or "main")

    def edition(self) -> str:
        from ..core import permissions

        return "own" if getattr(permissions, "ALL_GRANTED", False) else "public"

    # ==================================================================
    # what it knows about itself
    # ==================================================================
    async def facts(self) -> Dict[str, Any]:
        code = await asyncio.to_thread(self._code_size)
        state = await self.state()
        repo = self.repo()
        facts: Dict[str, Any] = {
            "name": "JARVIS",
            "version": __version__,
            "edition": self.edition(),
            "folder": str(self.root),
            "python": platform.python_version(),
            "started": datetime.fromtimestamp(self.started, timezone.utc).isoformat(),
            "uptime_s": int(time.time() - self.started),
            "code": code,
            "tools": len(self.registry.names()) if self.registry is not None else None,
            "schema": await self.db.schema_version() if self.db is not None else None,
            "errors": await asyncio.to_thread(self._recent_errors),
            "home": f"https://github.com/{self.slug()}",
            "release_folder": str(repo) if repo else None,
            "update": {k: state.get(k) for k in ("stage", "version", "published", "url")},
        }
        try:
            facts["waiting"] = await self.waiting()
        except Exception as exc:                       # never let "about you" fail on git
            facts["waiting"] = {"error": str(exc)[:200]}
        return facts

    def _code_size(self) -> Dict[str, Any]:
        stamp, cached = self._code_cache
        if cached and time.time() - stamp < 600:
            return cached
        counts = {"python_files": 0, "python_lines": 0, "screen_files": 0, "screen_lines": 0, "test_files": 0}
        for rel, path in _tree(self.root).items():
            if rel.endswith(".py") and rel.startswith("backend/"):
                counts["python_files"] += 1
                counts["python_lines"] += _count_lines(path)
            elif rel.startswith("frontend/src/") and rel.endswith((".ts", ".tsx", ".css")):
                counts["screen_files"] += 1
                counts["screen_lines"] += _count_lines(path)
            elif rel.startswith("tests/test_") and rel.endswith(".py"):
                counts["test_files"] += 1
        self._code_cache = (time.time(), counts)
        return counts

    def _recent_errors(self, hours: int = 24) -> Dict[str, Any]:
        """Errors in its own log over the last day: how many, and the latest few, in its words."""
        log = Path(getattr(self.settings, "DATA_DIR", self.root / "data")) / "logs" / "jarvis.log"
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        count, latest = 0, []
        try:
            with open(log, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if '"level": "error"' not in line and '"level": "critical"' not in line:
                        continue
                    try:
                        row = json.loads(line)
                        when = datetime.fromisoformat(str(row.get("ts", "")).replace("Z", "+00:00"))
                    except (ValueError, TypeError):
                        continue
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                    if when < since:
                        continue
                    count += 1
                    latest.append({"at": row.get("ts"), "where": row.get("logger", ""),
                                   "message": str(row.get("message", ""))[:200]})
        except OSError:
            return {"count": None, "latest": []}
        return {"count": count, "latest": latest[-5:]}

    async def github(self, fresh: bool = False) -> Dict[str, Any]:
        """Its repository on GitHub: releases and downloads, stars, open issues. Public data only."""
        stamp, cached = self._github_cache
        if cached and not fresh and time.time() - stamp < GITHUB_CACHE_S:
            return cached
        slug = self.slug()
        import httpx

        async with httpx.AsyncClient(timeout=20, headers=self._api_headers()) as client:
            repo = await client.get(f"{API}/repos/{slug}")
            if repo.status_code == 404:
                raise ReleaseError(f"GitHub has no public repository {slug}.")
            repo.raise_for_status()
            releases = await client.get(f"{API}/repos/{slug}/releases", params={"per_page": 6})
            issues = await client.get(f"{API}/repos/{slug}/issues", params={"state": "open", "per_page": 15})
        info = repo.json()
        rel_rows = []
        for r in (releases.json() if releases.status_code == 200 else [])[:6]:
            assets = r.get("assets") or []
            rel_rows.append({"tag": r.get("tag_name"), "name": r.get("name") or r.get("tag_name"),
                             "published": r.get("published_at"), "url": r.get("html_url"),
                             "downloads": sum(int(a.get("download_count") or 0) for a in assets),
                             "files": [{"name": a.get("name"), "size": a.get("size"),
                                        "downloads": a.get("download_count")} for a in assets]})
        issue_rows = [{"number": i.get("number"), "title": i.get("title"), "url": i.get("html_url"),
                       "opened": i.get("created_at"), "comments": i.get("comments", 0)}
                      for i in (issues.json() if issues.status_code == 200 else []) if "pull_request" not in i]
        latest = rel_rows[0]["tag"] if rel_rows else None
        out = {
            "repo": slug, "url": info.get("html_url"), "stars": info.get("stargazers_count", 0),
            "forks": info.get("forks_count", 0), "watchers": info.get("subscribers_count", 0),
            "open_issues": len(issue_rows), "issues": issue_rows, "releases": rel_rows,
            "downloads": sum(r["downloads"] for r in rel_rows), "latest": latest,
            "newer_out": bool(latest and newer(latest.lstrip("v"), __version__)),
            "checked": now_iso(),
        }
        self._github_cache = (time.time(), out)
        return out

    def _token(self) -> str:
        github = None
        if self.integrations is not None:
            try:
                github = self.integrations.get("github")
            except Exception:
                github = None
        try:
            return github.token() if github is not None else ""
        except Exception:
            return ""

    def _api_headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "JARVIS-self-release"}
        token = self._token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    # ==================================================================
    # what's waiting to go out
    # ==================================================================
    async def waiting(self) -> Dict[str, Any]:
        """Changes not yet published: in the release folder, and (owner's copy) not yet carried."""
        repo = self.repo()
        if repo is None:
            return {"repo": None, "changed": [], "to_port": 0}
        status = await self._git(repo, "status", "--porcelain", "-uall")
        changed = [line[3:].strip().strip('"') for line in status.splitlines() if line.strip()]
        last = await self.last_tag()
        ahead = 0
        if last:
            try:
                ahead = int((await self._git(repo, "rev-list", "--count", f"{last}..HEAD")).strip() or 0)
            except ReleaseError:
                ahead = 0
        to_port = 0
        if self.source() is not None and (self.home / "baseline").is_dir():
            to_port = len(await asyncio.to_thread(self._pending_port))
        return {"repo": str(repo), "changed": changed[:400], "changed_count": len(changed),
                "commits_since_release": ahead, "last_release": last, "to_port": to_port}

    async def last_tag(self) -> str:
        repo = self.repo()
        if repo is None:
            return ""
        tags = await self._git(repo, "tag", "--list", "v*", "--sort=-v:refname")
        # The newest by version, test builds included ("v3-alpha1" is 3.0.0-alpha1, before 3.0.0).
        found = [t.strip() for t in tags.splitlines() if versions.parse(t.strip())]
        return max(found, key=versions.parse, default="")

    # ==================================================================
    # the port: the owner's copy -> the public copy
    # ==================================================================
    def _baseline(self) -> Path:
        return self.home / "baseline"

    async def ensure_baseline(self) -> bool:
        """The starting point for carrying changes over: how this copy was when the two last agreed.
        Made once, the first time this runs; True when it was just made."""
        if self.source() is None or self._baseline().is_dir():
            return False
        await asyncio.to_thread(self._take_baseline)
        if self.activity is not None:
            await self.activity.record("Self-release: took today's code as the starting point for carrying "
                                       "changes to the public copy.", source="self_release")
        return True

    def _take_baseline(self) -> None:
        source = self.source()
        if source is None:
            return
        target = self._baseline()
        partial = target.with_name("baseline.partial")
        shutil.rmtree(partial, ignore_errors=True)
        for rel, path in _tree(source).items():
            dest = partial / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
        partial.rename(target)

    def _pending_port(self) -> List[str]:
        source, base = self.source(), self._baseline()
        if source is None:
            return []
        now = _tree(source)
        before = {rel for rel in _tree_rel(base)}
        pending = []
        for rel in sorted(set(now) | before):
            if rel in PRIVATE_ONLY:
                continue
            current = _read(now[rel]) if rel in now else None
            old = _read(base / rel)
            if _same(current, old):
                continue
            pending.append(rel)
        return pending

    async def port(self) -> Dict[str, Any]:
        """Carry what changed in this copy since the baseline to the release folder."""
        source, repo = self.source(), self.repo()
        if source is None or repo is None:
            return {"skipped": True, "why": "Updates are published from this copy itself; nothing to carry."}
        if not self._baseline().is_dir():
            await self.ensure_baseline()
            return {"skipped": True, "why": "There was no starting point yet, so I took one from today's code. "
                                            "Anything changed before now must already be in the public copy."}
        if self.snapshots is not None:
            try:
                await self.snapshots.take(repo, "before carrying changes over for an update")
            except Exception as exc:
                raise ReleaseError(f"I couldn't snapshot the public copy first, so nothing was carried: {exc}")
        return await asyncio.to_thread(self._port_files, source, repo)

    def _port_files(self, source: Path, repo: Path) -> Dict[str, Any]:
        base = self._baseline()
        result: Dict[str, List[str]] = {"copied": [], "merged": [], "added": [], "removed": [],
                                        "in_sync": [], "private": [], "by_hand": [], "not_new": []}
        for rel in self._pending_port_with_private(source, base):
            mine, old, theirs = _read(source / rel), _read(base / rel), _read(repo / rel)
            kind = self._port_one(rel, mine, old, theirs, repo)
            result[kind].append(rel)
            if kind in ("copied", "merged", "added", "removed", "in_sync", "private"):
                dest = base / rel
                if mine is None:
                    try:
                        dest.unlink()
                    except FileNotFoundError:
                        pass
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(mine)
        result["carried"] = len(result["copied"]) + len(result["merged"]) + len(result["added"]) + len(result["removed"])
        return result

    def _pending_port_with_private(self, source: Path, base: Path) -> List[str]:
        now = _tree(source)
        before = set(_tree_rel(base))
        out = []
        for rel in sorted(set(now) | before):
            if not _same(_read(now[rel]) if rel in now else None, _read(base / rel)):
                out.append(rel)
        return out

    def _port_one(self, rel: str, mine: Optional[bytes], old: Optional[bytes], theirs: Optional[bytes],
                  repo: Path) -> str:
        if rel in PRIVATE_ONLY or rel in set(self._config().get("private_only") or []):
            return "private"
        if _same(mine, theirs):
            return "in_sync"
        binary = Path(rel).suffix.lower() in BINARY_SUFFIXES
        if old is None:                                       # new here
            if theirs is not None:
                return "by_hand"                              # both have it, and they differ
            if not rel.startswith(NEW_FILE_DIRS):
                return "not_new"
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_bytes(mine or b"")
            return "added"
        if mine is None:                                      # deleted here
            if theirs is None:
                return "in_sync"
            if _same(theirs, old):
                (repo / rel).unlink()
                return "removed"
            return "by_hand"
        if theirs is None:
            return "private"                                  # the public copy never had it
        if _same(theirs, old):
            if binary:
                (repo / rel).write_bytes(mine)
            else:
                _write_like(repo / rel, _text(mine) or "", theirs)
            return "copied"
        if binary:
            return "by_hand"
        merged = merge(_text(old) or "", _text(mine) or "", _text(theirs) or "")
        if merged is None:
            return "by_hand"
        if rel.endswith(".py"):
            try:
                compile(merged, rel, "exec")
            except SyntaxError:
                return "by_hand"
        _write_like(repo / rel, merged, theirs)
        return "merged"

    # ==================================================================
    # version and notes
    # ==================================================================
    def current_version(self, folder: Optional[Path] = None) -> str:
        folder = folder or self.repo() or self.root
        try:
            m = _VERSION_PY.search((folder / "backend" / "__init__.py").read_text(encoding="utf-8"))
        except OSError:
            return ""
        return m.group(2) if m else ""

    async def next_version(self, wanted: str = "") -> str:
        last = (await self.last_tag()).lstrip("v")
        if wanted:
            wanted = wanted.strip().lstrip("vV")
            if not _SEMVER.match(wanted):
                raise ReleaseError(f"“{wanted}” isn't a version like 2.1.0.")
            if last and not newer(wanted, last):
                raise ReleaseError(f"Version {wanted} isn't newer than the last release, v{last}.")
            return wanted
        current = self.current_version()
        if current and (not last or newer(current, last)):
            return current                                     # already set, not yet released
        return bump(last or current or "0.0.0")

    def set_version(self, version: str) -> List[str]:
        """In backend/__init__.py and frontend/package.json (+ lock), in both copies."""
        changed = []
        folders = [self.repo()] + ([self.source()] if self.source() else [])
        for folder in [f for f in folders if f is not None]:
            for rel, pattern, limit in (("backend/__init__.py", _VERSION_PY, 1),
                                        ("frontend/package.json", _VERSION_JSON, 1),
                                        ("frontend/package-lock.json", _VERSION_JSON, 2)):
                path = folder / rel
                raw = _read(path)
                if raw is None:
                    continue
                text = _text(raw) or ""
                updated, n = pattern.subn(lambda m: m.group(1) + version + m.group(3), text, count=limit)
                if n and updated != text:
                    _write_like(path, updated, raw)
                    changed.append(f"{folder.name}/{rel}")
        return changed

    def notes_path(self, version: str) -> Path:
        repo = self.repo() or self.root
        return repo / "docs" / "releases" / f"v{version}.md"

    async def draft_notes(self, version: str) -> str:
        repo = self.repo()
        if repo is None:
            raise ReleaseError("There's no release folder.")
        if self.orchestrator is None:
            raise ReleaseError("No AI model is available to draft the notes. Write them in "
                               f"docs/releases/v{version}.md and ask again.")
        last = await self.last_tag()
        stat = await self._git(repo, "diff", "--stat", "HEAD") if last else ""
        untracked = await self._git(repo, "ls-files", "--others", "--exclude-standard")
        diff = await self._git(repo, "diff", "HEAD", "--", "backend", "frontend/src", "docs")
        material = (f"Files changed:\n{stat[-4000:]}\nNew files:\n{untracked[:2000]}\n\n"
                    f"The changes (cut short):\n{diff[:14000]}")
        prompt = (f"Write the release notes for JARVIS v{version} from these changes since {last or 'the start'}."
                  f"\n\n{material}")
        try:
            text = await self.orchestrator.ask(prompt, system=NOTES_SYSTEM, purpose="conversation",
                                               temperature=0.3, max_tokens=1600)
        except Exception as exc:
            raise ReleaseError(f"No AI model could draft the notes just now ({str(exc)[:160]}). Write them "
                               f"in docs/releases/v{version}.md, or try again once one is running.") from exc
        text = (text or "").strip()
        text = re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", text).strip()
        if not text.startswith("#"):
            text = f"# JARVIS v{version}\n\n{text}"
        return text + "\n"

    # ==================================================================
    # the scan: nothing secret or personal goes public
    # ==================================================================
    async def terms(self) -> List[Tuple[str, str, bool]]:
        """(what it is, text, whole word?) -- never shown back with the text itself."""
        found: List[Tuple[str, str, bool]] = []

        def add(label: str, value: str, word: bool = False, minimum: int = 3) -> None:
            value = (value or "").strip()
            if len(value) >= minimum and not any(value.lower() == t[1].lower() for t in found):
                found.append((label, value, word))

        add("your name", getattr(self.settings, "OWNER_NAME", ""), word=True)
        try:
            import getpass

            add("your Windows user name", getpass.getuser(), word=True)
        except Exception:
            pass
        home = str(Path.home())
        add("your user folder", home, minimum=6)
        add("your user folder", home.replace("\\", "/"), minimum=6)
        add("this PC's name", socket.gethostname(), word=True)
        for address in await asyncio.to_thread(_local_addresses):
            add("an address of this PC", address, word=True, minimum=7)
        for label, value in await _tailscale_names():
            add(label, value, word=True, minimum=4)
        for key, value in os.environ.items():
            if _SECRET_ENV.search(key) and len(value) >= 12 and not value.lower().startswith(("http", "c:\\", "/")):
                add(f"the value of {key}", value, minimum=12)
        try:
            email = await self._git(self.repo(), "config", "user.email") if self.repo() else ""
        except ReleaseError:
            email = ""
        if email.strip() and "noreply" not in email:
            add("your git email address", email.strip(), minimum=6)
        for label, value, word in _private_terms():
            add(label, value, word=word)
        for value in (self._config().get("never_publish") or []):
            add("a word you listed", str(value), word=True, minimum=2)
        return found

    async def scan(self, files: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        repo = self.repo()
        if repo is None:
            return []
        if files is None:
            status = await self._git(repo, "status", "--porcelain", "-uall")
            files = [line[3:].strip().strip('"') for line in status.splitlines()
                     if line.strip() and not line.startswith(" D") and not line.startswith("D ")]
            files = [f.split(" -> ")[-1] for f in files]
        terms = await self.terms()
        hits = await asyncio.to_thread(_scan_files, repo, files, terms)
        if self.source() is not None:
            hits.extend(self._public_rules(repo))
        return hits

    def _public_rules(self, repo: Path) -> List[Dict[str, Any]]:
        """The public edition's own rules, when it's published from the owner's copy."""
        problems = []
        permissions = _text(_read(repo / "backend" / "core" / "permissions.py")) or ""
        if not re.search(r"^ALL_GRANTED\s*=\s*False", permissions, re.M):
            problems.append({"file": "backend/core/permissions.py", "line": 0,
                             "what": "the public edition must keep ALL_GRANTED = False"})
        for rel in ("tests/test_selfedit_multi.py", "tests/test_selfedit_say.py"):
            if (repo / rel).exists():
                problems.append({"file": rel, "line": 0, "what": "spoken self-edit is only in your own copy"})
        orchestrator = _text(_read(repo / "backend" / "ai" / "orchestrator.py")) or ""
        if "selfedit_said" in orchestrator:
            problems.append({"file": "backend/ai/orchestrator.py", "line": 0,
                             "what": "spoken self-edit is only in your own copy"})
        return problems

    # ==================================================================
    # the tests, on exactly what will go out
    # ==================================================================
    async def fingerprint(self) -> str:
        repo = self.repo()
        if repo is None:
            return ""
        status = await self._git(repo, "status", "--porcelain", "-uall")
        # The release notes don't change what the tests test: editing them after doesn't mean
        # running the tests again (the scan still reads them before anything is published).
        lines = sorted(line for line in status.splitlines()
                       if line.strip() and not line[3:].strip().strip('"').startswith("docs/releases/"))
        tree = (await self._git(repo, "rev-parse", "HEAD^{tree}")).strip()
        digest = hashlib.sha256((tree + "\n" + "\n".join(lines)).encode("utf-8", errors="replace"))
        for line in lines:
            path = repo / line[3:].strip().strip('"').split(" -> ")[-1]
            if path.is_file():
                digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
        return digest.hexdigest()

    async def run_tests(self, folder: Optional[Path] = None) -> Dict[str, Any]:
        repo = folder or self.repo()
        if repo is None:
            raise ReleaseError("There's no release folder.")
        tmp = self.home / ("check-tmp" if folder is not None else "test-tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "TMP": str(tmp), "TEMP": str(tmp), "PYTHONIOENCODING": "utf-8",
               "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("JARVIS_DATA_DIR", None)
        before = await self.fingerprint() if folder is None else ""
        started = time.time()
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={tmp / 'pytest'}",
            "tests", cwd=str(repo), env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            **no_window())
        self._procs.add(proc)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=TEST_TIMEOUT_S)
        except asyncio.TimeoutError:
            proc.kill()
            raise ReleaseError(f"The tests didn't finish within {TEST_TIMEOUT_S // 60} minutes.")
        except asyncio.CancelledError:
            proc.kill()
            raise
        finally:
            code = proc.returncode
            self._procs.discard(proc)
        text = (out or b"").decode("utf-8", errors="replace")
        failed = [line[7:].strip() for line in text.splitlines() if line.startswith("FAILED ")][:20]
        summary = next((line.strip(" =") for line in reversed(text.splitlines())
                        if re.search(r"\d+ (passed|failed|error)", line)), "")
        shutil.rmtree(tmp, ignore_errors=True)
        return {"passed": code == 0, "summary": summary or ("all passed" if code == 0 else f"exit code {code}"),
                "failed": failed, "minutes": round((time.time() - started) / 60, 1),
                "fingerprint": before, "at": now_iso()}

    # ==================================================================
    # where an update stands
    # ==================================================================
    async def state(self) -> Dict[str, Any]:
        if self.store is None:
            return {}
        return dict(await self.store.get(STATE, {}) or {})

    async def _save(self, **changes: Any) -> Dict[str, Any]:
        state = await self.state()
        state.update(changes)
        state["updated"] = now_iso()
        if self.store is not None:
            await self.store.set(STATE, state, actor="jarvis")
        bus.publish("self_release.changed", {"stage": state.get("stage"), "version": state.get("version")},
                    source="self_release")
        return state

    async def _log(self, line: str) -> None:
        state = await self.state()
        lines = (state.get("log") or [])[-40:] + [f"{datetime.now().strftime('%H:%M')} {line}"]
        await self._save(log=lines)
        bus.publish("self_release.progress", {"line": line}, source="self_release")

    def busy(self) -> bool:
        return (self._job is not None and not self._job.done())

    # ==================================================================
    # prepare: everything that stays on this PC
    # ==================================================================
    async def start_prepare(self, version: str = "", notes: str = "", then_publish: bool = False,
                            conversation_id: Optional[str] = None) -> Dict[str, Any]:
        """Get an update ready in the background. With then_publish, ask the owner to publish it once
        it passes -- through the tool runner, so the same yes, device switch and Guardian apply."""
        if self.repo() is None:
            raise ReleaseError(self.no_repo_reason())
        if self.busy():
            raise ReleaseError("An update is already being got ready. Say “how's the update going?”")
        target = await self.next_version(version)
        await self._save(stage="preparing", version=target, log=[], scan=None, tests=None, port=None,
                         error=None, published=None, url=None, started=now_iso(),
                         conversation_id=conversation_id, then_publish=then_publish)
        self._conversation = conversation_id
        self._job = asyncio.ensure_future(self._prepare(target, notes, then_publish))
        return await self.state()

    async def _prepare(self, version: str, notes: str, then_publish: bool = False) -> None:
        await self._prepare_steps(version, notes)
        if not then_publish or (await self.state()).get("stage") != "ready" or self.registry is None:
            return
        try:
            result = await self.registry.dispatch("publish_update", {"version": version},
                                                  conversation_id=self._conversation)
        except Exception as exc:
            logger.exception("asking to publish failed")
            await self._say(f"I couldn't ask you about publishing v{version}: {exc}")
            return
        if result.ok:
            await self._say(result.message)
        else:
            await self._say(f"v{version} wasn't published: {result.message} It's still ready -- say "
                            "“publish the update” when you want it out.")

    async def _say(self, text: str) -> None:
        """In the conversation the update was asked for in, when there is one."""
        if self._conversation and self.orchestrator is not None and hasattr(self.orchestrator, "say_later"):
            try:
                await self.orchestrator.say_later(self._conversation, text, source="self_release")
            except Exception:
                logger.debug("couldn't say it in the conversation", exc_info=True)

    async def _prepare_steps(self, version: str, notes: str) -> None:
        try:
            if self.source() is not None:
                await self._log("Carrying this copy's changes over to the public copy…")
                ported = await self.port()
                await self._save(port=ported)
                if ported.get("skipped"):
                    await self._log(ported["why"])
                else:
                    await self._log(f"Carried {ported['carried']} file(s): {len(ported['copied'])} copied, "
                                    f"{len(ported['merged'])} merged, {len(ported['added'])} new, "
                                    f"{len(ported['removed'])} removed.")
                if ported.get("by_hand"):
                    await self._fail(f"{len(ported['by_hand'])} file(s) changed in both copies in ways I can't "
                                     "combine safely, so they need a person: " + ", ".join(ported["by_hand"][:12])
                                     + ". Once they match, ask again.", stage="needs_hand")
                    return
            waiting = await self.waiting()
            if not waiting["changed_count"] and not waiting["commits_since_release"]:
                await self._fail("There's nothing new to publish since the last release.", stage="nothing")
                return
            changed = await asyncio.to_thread(self.set_version, version)
            await self._log(f"Version {version}" + (f" set in {len(changed)} file(s)." if changed else " already set."))
            path = self.notes_path(version)
            if notes.strip():
                _write_like(path, notes.strip() + "\n", _read(path))
                await self._log(f"Used your notes for v{version}.")
            elif not path.exists():
                await self._log("Drafting the release notes…")
                _write_like(path, await self.draft_notes(version), None)
                await self._log(f"Drafted docs/releases/v{version}.md -- read it before publishing.")
            else:
                await self._log(f"Kept the notes already written for v{version}.")
            waiting = await self.waiting()
            await self._log(f"Checking {waiting['changed_count']} file(s) for secrets and personal details…")
            hits = await self.scan()
            await self._save(scan=hits)
            if hits:
                await self._fail(f"I won't publish: {len(hits)} thing(s) that must stay private were found, "
                                 "listed in the update panel. Take them out and ask again.", stage="blocked")
                return
            await self._log("Nothing private found. Running the public copy's tests (this takes a while)…")
            tests = await self.run_tests()
            await self._save(tests=tests)
            if not tests["passed"]:
                await self._fail(f"The tests failed ({tests['summary']}), so it isn't ready: "
                                 + "; ".join(tests["failed"][:5]), stage="tests_failed")
                return
            await self._log(f"Tests passed ({tests['summary']}, {tests['minutes']} min).")
            await self._save(stage="ready")
            if not (await self.state()).get("then_publish"):
                await self._tell(f"JARVIS v{version} is ready to publish",
                                 "Tests passed and nothing private was found. Read the notes in the update panel, "
                                 "then say “publish the update” -- I'll ask you once more first.")
        except asyncio.CancelledError:
            await self._save(stage="stopped", error="Stopped.")
            await self._log("Stopped.")
            raise
        except ReleaseError as exc:
            await self._fail(str(exc))
        except Exception as exc:
            logger.exception("getting an update ready failed")
            await self._fail(f"Getting the update ready stopped: {type(exc).__name__}: {str(exc)[:200]}")

    async def _fail(self, why: str, stage: str = "failed") -> None:
        await self._save(stage=stage, error=why)
        await self._log(why)
        await self._tell("The update isn't ready", why)
        await self._say(why)

    async def _tell(self, title: str, body: str) -> None:
        if self.notifications is not None:
            try:
                await self.notifications.create(title=title, body=body, priority="normal", source="self_release")
            except Exception:
                logger.debug("couldn't notify", exc_info=True)

    async def stop(self) -> bool:
        """Stop getting an update ready (and a check of itself). Publishing can't be stopped half-way."""
        stopped = False
        for job in (self._job, self._check):
            if job is not None and not job.done():
                job.cancel()
                stopped = True
        for proc in list(self._procs):
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        return stopped

    # ==================================================================
    # checking itself: its own tests, and its own log
    # ==================================================================
    def checking(self) -> bool:
        return self._check is not None and not self._check.done()

    async def start_check(self, report: Optional[Callable[[str], Awaitable[None]]] = None) -> None:
        if self.checking():
            raise ReleaseError("I'm already checking myself; I'll say when it's done.")
        self._check = asyncio.ensure_future(self._run_check(report))

    async def _run_check(self, report: Optional[Callable[[str], Awaitable[None]]]) -> None:
        if self.store is not None:
            await self.store.set("self_check", {"running": True, "started": now_iso()}, actor="jarvis")
        try:
            result = await self.run_tests(self.root)
        except asyncio.CancelledError:
            if self.store is not None:
                await self.store.set("self_check", {"running": False, "stopped": now_iso()}, actor="jarvis")
            raise
        except Exception as exc:
            result = {"passed": False, "summary": str(exc)[:200], "failed": [], "minutes": 0, "at": now_iso()}
        errors = await asyncio.to_thread(self._recent_errors)
        result["errors"] = errors
        if self.store is not None:
            await self.store.set("self_check", {**result, "running": False}, actor="jarvis")
        text = describe_check(result)
        if self.activity is not None:
            await self.activity.record(f"Checked itself: {result['summary']}", source="self_release",
                                       level="info" if result["passed"] else "warn")
        await self._tell("JARVIS checked itself", text)
        if report is not None:
            try:
                await report(text)
            except Exception:
                logger.debug("couldn't report the check", exc_info=True)

    async def readiness(self) -> Dict[str, Any]:
        """What the owner is asked about before publishing -- or why it can't be published yet."""
        state = await self.state()
        repo = self.repo()
        if repo is None:
            raise ReleaseError(self.no_repo_reason())
        if self.busy():
            raise ReleaseError("The update is still being got ready.")
        if state.get("stage") != "ready":
            raise ReleaseError("There's no update ready to publish. Say “get an update ready” first."
                               if state.get("stage") in (None, "published", "nothing", "stopped")
                               else f"The update isn't ready: {state.get('error') or state.get('stage')}.")
        version = state["version"]
        if (state.get("tests") or {}).get("fingerprint") != await self.fingerprint():
            await self._save(stage="changed")
            raise ReleaseError("Files changed after the tests ran, so they have to run again: say “get an "
                               "update ready”.")
        hits = await self.scan()
        if hits:
            await self._save(stage="blocked", scan=hits)
            raise ReleaseError(f"{len(hits)} private thing(s) are in the files now; it won't be published.")
        notes = _text(_read(self.notes_path(version))) or ""
        title = next((line.lstrip("# ").strip() for line in notes.splitlines() if line.startswith("# ")),
                     f"JARVIS v{version}")
        intro = next((line.strip() for line in notes.splitlines()[1:] if line.strip() and not line.startswith("#")), "")
        waiting = await self.waiting()
        return {"version": version, "repo": self.slug(), "branch": self.branch(), "title": title,
                "intro": intro[:400], "files": waiting["changed_count"], "tests": state["tests"]["summary"],
                "folder": str(repo)}

    # ==================================================================
    # publish: public and permanent -- only after the owner's yes
    # ==================================================================
    async def publish(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        async with self._lock:
            repo = self.repo()
            if repo is None:
                raise ReleaseError(self.no_repo_reason())
            version, branch, tag = plan["version"], plan["branch"], f"v{plan['version']}"
            if await self.fingerprint() != ((await self.state()).get("tests") or {}).get("fingerprint"):
                raise ReleaseError("Files changed since the tests ran, so nothing was published. Get it ready again.")
            if self._conversation is None:
                self._conversation = (await self.state()).get("conversation_id")
            await self._log(f"Publishing v{version}…")
            current = (await self._git(repo, "rev-parse", "--abbrev-ref", "HEAD")).strip()
            if current != branch:
                raise ReleaseError(f"The public copy is on branch {current}, not {branch}; nothing was published.")
            await self._save(stage="publishing")
            try:
                await self._git(repo, "fetch", "origin", branch, network=True)
            except ReleaseError as exc:
                await self._save(stage="ready")
                raise ReleaseError(f"I couldn't reach GitHub to check it first, so nothing was published: {exc}")
            counts = (await self._git(repo, "rev-list", "--left-right", "--count", f"HEAD...origin/{branch}")).split()
            behind = int(counts[1]) if len(counts) == 2 else 0
            if behind:
                await self._save(stage="ready")
                raise ReleaseError(f"GitHub has {behind} commit(s) the public copy doesn't. I never overwrite "
                                   "them; bring them in first (git pull), then get the update ready again.")
            remote_tags = await self._git(repo, "ls-remote", "--tags", "origin", tag, network=True)
            if remote_tags.strip():
                await self._save(stage="ready")
                raise ReleaseError(f"{tag} is already on GitHub. Pick a newer version.")
            if (await self._git(repo, "status", "--porcelain", "-uall")).strip():
                await self._git(repo, "add", "-A")
                await self._git(repo, "commit", "-q", "-m", f"{tag}: {plan.get('title') or 'update'}".strip())
                await self._log("Committed.")
                # The same files, now committed: still what the tests passed on.
                tests = dict((await self.state()).get("tests") or {})
                await self._save(tests={**tests, "fingerprint": await self.fingerprint()})
            commit = (await self._git(repo, "rev-parse", "HEAD")).strip()
            try:
                await self._push(repo, f"HEAD:refs/heads/{branch}")
                await self._log(f"Pushed {branch}.")
                if not (await self._git(repo, "tag", "--list", tag)).strip():
                    await self._git(repo, "tag", "-a", tag, "-m", f"JARVIS {tag}")
                await self._push(repo, f"refs/tags/{tag}")
            except ReleaseError as exc:
                await self._save(stage="ready", error=str(exc))
                await self._log(str(exc))
                raise
            await self._log(f"Pushed the tag {tag}: GitHub is building the release.")
            if self.audit is not None:
                await self.audit.record("self_release.published", subject=tag,
                                        detail={"repo": self.slug(), "commit": commit, "files": plan.get("files")})
            if self.activity is not None:
                await self.activity.record(f"Published JARVIS {tag} to github.com/{self.slug()}",
                                           level="warn", source="self_release")
            url = f"https://github.com/{self.slug()}/releases/tag/{tag}"
            await self._save(stage="watching", published=now_iso(), commit=commit, url=url)
            self._watch = asyncio.ensure_future(self._follow(tag))
            # The next update starts from here.
            if self.source() is not None:
                await asyncio.to_thread(self._refresh_baseline)
            return {"version": version, "tag": tag, "commit": commit[:7], "url": url, "repo": self.slug()}

    def _refresh_baseline(self) -> None:
        """After a release, files the two copies agree on move the starting point forward."""
        source, repo, base = self.source(), self.repo(), self._baseline()
        if source is None or repo is None:
            return
        for rel, path in _tree(source).items():
            mine = _read(path)
            if _same(mine, _read(repo / rel)):
                dest = base / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(mine or b"")

    async def _push(self, repo: Path, refspec: str) -> None:
        try:
            await self._git(repo, "push", "origin", refspec, network=True)
            return
        except ReleaseError as exc:
            token = self._token()
            if not token or not re.search(r"auth|403|401|credential|denied|terminal prompts", str(exc), re.I):
                raise ReleaseError(_push_failed(str(exc))) from exc
        import base64

        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        try:
            await self._git(repo, "push", "origin", refspec, network=True, extra_config={
                "http.https://github.com/.extraheader": f"AUTHORIZATION: basic {basic}"})
        except ReleaseError as exc:
            raise ReleaseError(_push_failed(str(exc).replace(basic, "***"))) from None

    async def _follow(self, tag: str) -> None:
        """Watch GitHub build the release, then say how it went."""
        import httpx

        slug, deadline = self.slug(), time.time() + WATCH_FOR_S
        run_url = ""
        try:
            async with httpx.AsyncClient(timeout=20, headers=self._api_headers()) as client:
                while time.time() < deadline:
                    await asyncio.sleep(WATCH_EVERY_S)
                    try:
                        runs = await client.get(f"{API}/repos/{slug}/actions/runs",
                                                params={"branch": tag, "event": "push", "per_page": 5})
                        rows = runs.json().get("workflow_runs", []) if runs.status_code == 200 else []
                    except Exception:
                        continue
                    if not rows:
                        continue
                    run = rows[0]
                    run_url = run.get("html_url", "")
                    if run.get("status") != "completed":
                        continue
                    if run.get("conclusion") != "success":
                        await self._save(stage="build_failed", error=f"GitHub's build of {tag} {run.get('conclusion')}.")
                        await self._tell(f"{tag} was pushed, but GitHub's build {run.get('conclusion')}",
                                         f"The code is on GitHub; the download wasn't made. See {run_url}")
                        await self._say(f"{tag} is on GitHub, but its build {run.get('conclusion')}, so there's no "
                                        f"download yet: {run_url}")
                        return
                    release = await client.get(f"{API}/repos/{slug}/releases/tags/{tag}")
                    if release.status_code != 200:
                        continue
                    data = release.json()
                    files = ", ".join(f"{a.get('name')} ({round((a.get('size') or 0) / 1e6, 1)} MB)"
                                      for a in data.get("assets") or [])
                    await self._save(stage="published", url=data.get("html_url"), files=files, error=None)
                    await self._log(f"{tag} is out: {data.get('html_url')}")
                    await self._tell(f"JARVIS {tag} is published",
                                     f"It's on GitHub: {data.get('html_url')}" + (f" -- {files}" if files else ""))
                    await self._say(f"🎉 JARVIS {tag} is out: {data.get('html_url')}" + (f" ({files})" if files else ""))
                    self._github_cache = (0.0, {})
                    return
            await self._save(stage="published", error=None)
            await self._tell(f"{tag} was pushed", "I couldn't see GitHub finish building it within 40 minutes"
                             + (f"; check {run_url}" if run_url else "") + ".")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("watching the release failed")

    def no_repo_reason(self) -> str:
        return ("This copy of JARVIS isn't a git clone of a GitHub repository, and no release folder is set, so "
                "there's nowhere for me to publish to. (Updates for this copy come from "
                f"github.com/{HOME_REPO}/releases.)")

    # ==================================================================
    # git
    # ==================================================================
    async def _git(self, folder: Optional[Path], *args: str, network: bool = False,
                   extra_config: Optional[Dict[str, str]] = None) -> str:
        if folder is None:
            return ""
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "",
               "SSH_ASKPASS": "", "LC_ALL": "C"}
        # After any config the environment already hands git (CI does), not over it (2.1.1).
        given = str(env.get("GIT_CONFIG_COUNT") or "")
        for i, (key, value) in enumerate((extra_config or {}).items(), start=int(given) if given.isdigit() else 0):
            env["GIT_CONFIG_COUNT"] = str(i + 1)
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
        proc = await asyncio.create_subprocess_exec(
            "git", "-c", "core.quotepath=off", *args, cwd=str(folder), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **no_window())
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=300 if network else 60)
        except asyncio.TimeoutError:
            proc.kill()
            raise ReleaseError(f"git {args[0]} took too long.")
        if proc.returncode != 0:
            raise ReleaseError(f"git {args[0]} failed: {(err or out).decode('utf-8', 'replace').strip()[:400]}")
        return out.decode("utf-8", errors="replace")


# ======================================================================
# helpers
# ======================================================================
def _same(a: Optional[bytes], b: Optional[bytes]) -> bool:
    if a is None or b is None:
        return a is b
    return a == b or a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


def _tree_rel(base: Path) -> Iterable[str]:
    if not base.is_dir():
        return []
    return [p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()]


def _count_lines(path: Path) -> int:
    try:
        with open(path, "rb") as handle:
            return sum(1 for _ in handle)
    except OSError:
        return 0


def _local_addresses() -> List[str]:
    try:
        import psutil
    except ImportError:
        return []
    out = []
    for addrs in psutil.net_if_addrs().values():
        for addr in addrs:
            if getattr(addr, "family", None) == socket.AF_INET and not addr.address.startswith(("127.", "169.254.")):
                out.append(addr.address)
    return out


async def _tailscale_names() -> List[Tuple[str, str]]:
    """This PC's and its peers' Tailscale names and addresses, from the local tailscale command."""
    exe = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    if not Path(exe).exists() and not shutil.which("tailscale"):
        return []
    try:
        proc = await asyncio.create_subprocess_exec(exe, "status", "--json", stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL, **no_window())
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        data = json.loads(out or b"{}")
    except Exception:
        return []
    names: List[Tuple[str, str]] = []
    for node in [data.get("Self") or {}] + list((data.get("Peer") or {}).values()):
        names.append(("a Tailscale device name", str(node.get("HostName") or "")))
        dns = str(node.get("DNSName") or "").rstrip(".")
        if dns:
            names.append(("a Tailscale device name", dns.split(".")[0]))
            parts = dns.split(".")
            if len(parts) >= 3:
                names.append(("your tailnet's name", parts[1]))
        for ip in node.get("TailscaleIPs") or []:
            if ":" not in ip:
                names.append(("a Tailscale address", ip))
    return [(label, value) for label, value in names if value and value.lower() not in ("localhost",)]


def _private_terms() -> List[Tuple[str, str, bool]]:
    """Extra words the owner's own copy keeps out of public releases (never published itself)."""
    try:
        from . import release_terms_private
    except ImportError:
        return []
    return [(t[0], t[1], bool(t[2]) if len(t) > 2 else True) for t in getattr(release_terms_private, "TERMS", [])]


def _scan_files(repo: Path, files: List[str], terms: List[Tuple[str, str, bool]]) -> List[Dict[str, Any]]:
    compiled = []
    for label, value, word in terms:
        escaped = re.escape(value)
        pattern = rf"(?<![\w.-]){escaped}(?![\w-])" if word else escaped
        compiled.append((label, re.compile(pattern, re.I)))
    hits: List[Dict[str, Any]] = []
    for rel in files:
        path = repo / rel
        if not path.is_file() or path.stat().st_size > 3_000_000:
            continue
        if Path(rel).suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for label, pattern in SECRET_SHAPES:
                if pattern.search(line):
                    hits.append({"file": rel, "line": number, "what": label})
            for label, pattern in compiled:
                if pattern.search(line):
                    hits.append({"file": rel, "line": number, "what": label})
            if len(hits) >= 200:
                return hits
    return hits


def describe_check(result: Dict[str, Any]) -> str:
    """A check of itself, in words."""
    if result.get("passed"):
        line = f"✅ All my tests pass ({result.get('summary')}, {result.get('minutes')} min)."
    else:
        failed = result.get("failed") or []
        line = (f"⚠️ Some of my tests fail ({result.get('summary')}): " + "; ".join(failed[:6])
                + (" and more" if len(failed) > 6 else "") if failed else
                f"⚠️ My tests didn't pass: {result.get('summary')}.")
    errors = result.get("errors") or {}
    if errors.get("count"):
        latest = (errors.get("latest") or [])[-1:]
        line += (f" My log has {errors['count']} error(s) in the last day"
                 + (f", the latest: {latest[0]['message']}" if latest else "") + ".")
    elif errors.get("count") == 0:
        line += " No errors in my log in the last day."
    return line


def _push_failed(detail: str) -> str:
    if re.search(r"auth|403|401|credential|denied|terminal prompts|could not read", detail, re.I):
        return ("GitHub didn't accept the push: git on this PC isn't signed in to GitHub for this repository, and "
                "I don't sign in myself. Push once yourself (or add a GitHub token at the PC, in Integrations), "
                "then say “publish the update” again. It's committed and waiting.")
    if re.search(r"non-fast-forward|rejected|fetch first", detail, re.I):
        return ("GitHub has commits the public copy doesn't, so the push was refused. I never force it: bring "
                "them in (git pull), then get the update ready again.")
    return f"The push didn't go through: {detail[:300]}"
