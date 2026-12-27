"""Publishing a site to GitHub Pages -- the one place ORION deploys to.

The owner's choices (2026-12-05): GitHub Pages only; a public repository is
fine for a site; every deploy asks first; nothing goes out if a secret is
found in it; ORION never signs in to GitHub -- the owner adds a token at
the PC, and it's kept sealed.

How it goes:
  1. the site's folder is found (a built dist/ or build/ if there is one, so
     a Vite app is built first, with relative paths so it works under
     /repo-name/), and the files that would be published are listed;
  2. every text file is scanned for credentials; any found stops the deploy,
     and the owner is told which file and what kind -- never the value;
  3. after the owner's yes: a public repository is made (or the one this
     project was published to before is updated -- never someone else's),
     the files are pushed through GitHub's API (the token never appears on a
     command line), and Pages is switched on;
  4. the live address is fetched until it serves this site's own index.html,
     byte for byte; only then is it called live.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.screening import screener
from .snapshots import SKIP_DIRS

logger = logging.getLogger("orion.pages")

API = "https://api.github.com"
RECORD = ".orion-deploy.json"
MAX_FILES = 400
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
SCAN_BYTES = 2 * 1024 * 1024
LIVE_WAIT_S = 360
_SKIP_NAMES = re.compile(r"^(\.env.*|.*\.(pem|key|pfx|p12|keystore|jks|sqlite|db)|id_(rsa|ed25519|ecdsa).*|"
                         r"PROJECT_LOG\.md|\.orion-[a-z]+\.json|\.DS_Store|Thumbs\.db|\.npmrc|\.pypirc)$", re.I)
_SKIP_FOLDERS = set(SKIP_DIRS) | {".git", ".github", ".vscode", ".idea", "__pycache__"}
_TEXT = {".html", ".htm", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css", ".json", ".txt", ".md", ".xml",
         ".svg", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".env", ".py", ".map", ".webmanifest", ".csv"}
# Beyond the screener's formats: a long quoted value given to something named like a secret.
_ASSIGNED = re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|"
                       r"client[_-]?secret|private[_-]?key)\b[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_\-./+=]{16,}[\"']")


class PagesError(Exception):
    """Why a deploy can't go ahead, in words for the owner."""


def repo_name(folder: Path, wanted: str = "") -> str:
    name = wanted or Path(folder).name
    name = re.sub(r"-\d{8}-\d{4}$", "", name)                 # ORION's project folders end in a date
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.").lower()[:90]
    return name or "site"


def site_root(folder: Path) -> Optional[Path]:
    folder = Path(folder)
    for sub in ("dist", "build", "out", "docs"):
        if (folder / sub / "index.html").is_file():
            return folder / sub
    return folder if (folder / "index.html").is_file() else None


def collect(root: Path) -> List[Path]:
    files: List[Path] = []
    total = 0
    for path in sorted(Path(root).rglob("*")):
        relative = path.relative_to(root)
        if any(part in _SKIP_FOLDERS for part in relative.parts[:-1]) or not path.is_file():
            continue
        if _SKIP_NAMES.match(path.name):
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise PagesError(f"{relative} is {size // (1024 * 1024)} MB; GitHub Pages files have to be smaller "
                             f"than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
        total += size
        files.append(path)
    if len(files) > MAX_FILES:
        raise PagesError(f"That's {len(files)} files; I publish sites of up to {MAX_FILES}.")
    if total > MAX_TOTAL_BYTES:
        raise PagesError(f"That's {total // (1024 * 1024)} MB; I publish sites of up to "
                         f"{MAX_TOTAL_BYTES // (1024 * 1024)} MB.")
    return files


def scan(root: Path, files: List[Path]) -> List[str]:
    """Credentials in what would be published: "file: kind", never the value."""
    found: List[str] = []
    for path in files:
        if path.suffix.lower() not in _TEXT and path.suffix:
            continue
        try:
            text = path.read_bytes()[:SCAN_BYTES].decode("utf-8", errors="ignore")
        except OSError:
            continue
        kinds = set(screener.strip_credentials(text)[1])
        if _ASSIGNED.search(text):
            kinds.add("a secret-looking value")
        if kinds:
            found.append(f"{path.relative_to(root).as_posix()}: {', '.join(sorted(kinds))}")
    return found


def root_paths(index: Path) -> bool:
    """Links like src="/app.js" point at the top of github.io, not the site's own folder."""
    try:
        html = index.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return bool(re.search(r"""(?:src|href)\s*=\s*["']/(?!/)""", html))


class Pages:
    def __init__(self, integrations=None, audit=None):
        self.integrations = integrations
        self.audit = audit

    # -- GitHub -------------------------------------------------------------------------------------------
    def _github(self):
        github = self.integrations.get("github") if self.integrations is not None else None
        if github is None or not github.token():
            raise PagesError("GitHub isn't connected yet. At the PC, open Integrations → GitHub and add a "
                             "token (instructions are there); I never sign in to GitHub myself.")
        return github

    async def _call(self, method: str, path: str, ok=(200, 201), **kwargs) -> Any:
        github = self._github()
        response = await github.http().request(method, f"{API}{path}", headers=github._headers(), **kwargs)
        if response.status_code not in ok:
            message = ""
            try:
                message = response.json().get("message", "")
            except ValueError:
                pass
            if response.status_code == 401:
                raise PagesError("GitHub rejected the token (it may have expired). Add a new one at the PC.")
            if "workflow" in message.lower() and "scope" in message.lower():
                raise PagesError("The GitHub token needs the workflow scope to set up the iPhone build. Make a "
                                 "new one at the PC with public_repo and workflow ticked.")
            if response.status_code == 403 and "not accessible" in message.lower():
                raise PagesError("The GitHub token isn't allowed to do this. It needs to create repositories "
                                 "and write their contents and Pages (classic token: the public_repo scope).")
            raise PagesError(f"GitHub said {response.status_code}: {message or response.text[:200]}")
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    async def login(self) -> str:
        return (await self._call("GET", "/user")).get("login", "")

    # -- what would happen ----------------------------------------------------------------------------------
    async def plan(self, folder: Path, wanted: str = "") -> Dict[str, Any]:
        """Everything the owner is asked about, worked out before anything is sent."""
        folder = Path(folder)
        built = await self._build(folder)
        root = site_root(folder)
        if root is None:
            raise PagesError(f"{folder.name} has no index.html to publish, so it isn't a site yet.")
        files = collect(root)
        found = scan(root, files)
        if found:                       # nothing is sent anywhere, not even to ask GitHub who the owner is
            return {"folder": str(folder), "root": str(root), "files": len(files), "secrets": found, "repo": "",
                    "update": False, "url": "", "built": built, "root_paths": False}
        record = self.record(folder)
        login = await self.login()
        name = (record.get("repo", "").split("/", 1)[-1] if record and not wanted else repo_name(folder, wanted))
        repo = f"{login}/{name}"
        exists = await self._call("GET", f"/repos/{repo}", ok=(200, 404))
        if exists and exists.get("full_name") and record.get("repo") != repo:
            raise PagesError(f"You already have a repository called {name} that I didn't publish this project "
                             "to, so I won't overwrite it. Give the site another name.")
        if exists and exists.get("private"):
            raise PagesError(f"{repo} is private; GitHub Pages from a private repository needs a paid plan.")
        return {"folder": str(folder), "root": str(root), "files": len(files), "secrets": found, "repo": repo,
                "update": bool(exists and exists.get("full_name")), "url": self.url(login, name),
                "built": built, "root_paths": root_paths(root / "index.html")}

    @staticmethod
    def url(login: str, name: str) -> str:
        if name.lower() == f"{login.lower()}.github.io":
            return f"https://{login.lower()}.github.io/"
        return f"https://{login.lower()}.github.io/{name}/"

    @staticmethod
    def record(folder: Path) -> Dict[str, Any]:
        try:
            from ..core.rebrand import adopt

            return json.loads(adopt(Path(folder) / RECORD, ".jarvis-deploy.json").read_text(encoding="utf-8"))   # kept as JARVIS: renamed
        except (OSError, ValueError):
            return {}

    async def _build(self, folder: Path) -> str:
        """A Node app is built first, with relative paths so it works under /repo-name/."""
        from .autofix import _run

        package = folder / "package.json"
        if not package.is_file():
            return ""
        try:
            script = (json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}).get("build", "")
        except ValueError:
            return ""
        if not script:
            return ""
        if not (folder / "node_modules").is_dir():
            installed = await _run(["npm", "install", "--no-audit", "--no-fund"], folder)
            if not installed["ok"]:
                raise PagesError("npm install failed, so it couldn't be built:\n" + installed["output"][-800:])
        command = ["npm", "run", "build"] + (["--", "--base=./"] if "vite" in script else [])
        ran = await _run(command, folder)
        if not ran["ok"]:
            raise PagesError("The build fails, so there's nothing to publish yet. Say “fix the project” and "
                             "I'll fix and retest it first. The output:\n" + ran["output"][-800:])
        return " ".join(command)

    # -- doing it -----------------------------------------------------------------------------------------------
    async def deploy(self, folder: Path, plan: Dict[str, Any]) -> Dict[str, Any]:
        if plan.get("secrets"):
            raise PagesError("Not published: secrets were found in " + "; ".join(plan["secrets"]))
        folder, root = Path(plan["folder"]), Path(plan["root"])
        files = collect(root)
        if scan(root, files):                                  # changed since the owner said yes
            raise PagesError("Not published: the files changed and now contain something secret-looking.")
        repo = plan["repo"]
        content = [(f.relative_to(root).as_posix(), f.read_bytes()) for f in files]
        if not any(path == ".nojekyll" for path, _ in content):
            content.append((".nojekyll", b"\n"))                  # folders starting _ are served too
        pushed = await self.push(repo, content, f"Publish {folder.name} ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
                                 create=not plan.get("update"), description="A site published from ORION.")
        branch, commit = pushed["branch"], {"sha": pushed["commit"]}
        pages = await self._call("POST", f"/repos/{repo}/pages", ok=(201, 409), json={
            "build_type": "legacy", "source": {"branch": branch, "path": "/"}})
        url = (pages or {}).get("html_url") or plan["url"]
        (folder / RECORD).write_text(json.dumps({"repo": repo, "url": url, "commit": commit["sha"],
                                                 "when": datetime.now().astimezone().isoformat(timespec="seconds")},
                                                indent=2), encoding="utf-8")
        if self.audit is not None:
            try:
                await self.audit.record("project.deploy", subject=repo,
                                        detail={"folder": str(folder), "files": len(files), "url": url,
                                                "commit": commit["sha"]})
            except Exception:
                logger.debug("audit failed", exc_info=True)
        return {"repo": repo, "url": url, "commit": commit["sha"], "files": len(files),
                "index_sha": hashlib.sha256((root / "index.html").read_bytes()).hexdigest(),
                "repo_url": f"https://github.com/{repo}"}

    async def push(self, repo: str, files: List[Tuple[str, bytes]], message: str, create: bool = False,
                   description: str = "") -> Dict[str, str]:
        """The files as one commit on the repository's default branch, through GitHub's API: the token is
        only ever in a request header, never on a command line. `create` makes it public first."""
        if create:
            await self._call("POST", "/user/repos", json={
                "name": repo.split("/", 1)[1], "private": False, "auto_init": True, "has_wiki": False,
                "has_projects": False, "description": description})
        info = await self._repo_ready(repo)
        branch = info.get("default_branch") or "main"
        head = (await self._call("GET", f"/repos/{repo}/git/ref/heads/{branch}"))["object"]["sha"]
        tree = []
        for path, content in files:
            blob = await self._call("POST", f"/repos/{repo}/git/blobs",
                                    json={"content": base64.b64encode(content).decode("ascii"), "encoding": "base64"})
            tree.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        made = await self._call("POST", f"/repos/{repo}/git/trees", json={"tree": tree})
        commit = await self._call("POST", f"/repos/{repo}/git/commits", json={
            "message": message, "tree": made["sha"], "parents": [head]})
        await self._call("PATCH", f"/repos/{repo}/git/refs/heads/{branch}", json={"sha": commit["sha"]})
        return {"branch": branch, "commit": commit["sha"]}

    async def _repo_ready(self, repo: str) -> Dict[str, Any]:
        """A new repository's first commit takes a moment to appear."""
        for _ in range(10):
            info = await self._call("GET", f"/repos/{repo}", ok=(200, 404))
            if info.get("full_name"):
                ref = await self._call("GET", f"/repos/{repo}/git/ref/heads/{info.get('default_branch') or 'main'}",
                                       ok=(200, 404, 409))
                if ref.get("object"):
                    return info
            await asyncio.sleep(2)
        raise PagesError(f"GitHub made {repo} but it wasn't ready after 20 seconds. Try again in a minute.")

    async def wait_live(self, url: str, index_sha: str, wait_s: float = LIVE_WAIT_S) -> Dict[str, Any]:
        """Live means the address serves this site's own index.html, not just any 200."""
        import httpx

        started = asyncio.get_running_loop().time()
        last = ""
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            while asyncio.get_running_loop().time() - started < wait_s:
                try:
                    response = await client.get(url, headers={"Cache-Control": "no-cache"})
                    if response.status_code == 200 and hashlib.sha256(response.content).hexdigest() == index_sha:
                        return {"live": True, "seconds": int(asyncio.get_running_loop().time() - started)}
                    last = f"{response.status_code}" + (" (an older version)" if response.status_code == 200 else "")
                except httpx.HTTPError as exc:
                    last = type(exc).__name__
                await asyncio.sleep(15)
        return {"live": False, "last": last, "seconds": int(wait_s)}
