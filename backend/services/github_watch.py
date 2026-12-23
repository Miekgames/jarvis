"""GitHub watcher (3.0, the owner's list 76): tells the owner about new stars, new issues and failed builds on the
repositories they name ("watch octocat/hello-world on GitHub" -- any owner/name).

Read from GitHub's public REST API every 15 minutes. JARVIS never signs in to GitHub: public repositories need
nothing, and a private one needs a read-only token the owner makes and pastes in themselves, at the PC (sealed with
Windows' own encryption in data/vault/github-watch.token, like the other GitHub token; never in the settings, so it
never reaches the screen). Without a token GitHub allows 60 requests an hour, so up to five repositories are
watched; when GitHub says to slow down, JARVIS waits until it says it may.

The first look at a repository only notes where things stand, so adding one doesn't bring a flood of old issues.
After that each new star count, issue and failed run is a notification (and, for a failed build, said out loud
if proactive mode says so).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx

logger = logging.getLogger("jarvis.github_watch")

SETTING = "github_watch"
STATE = "github_watch_state"
API = os.environ.get("JARVIS_GITHUB_API", "https://api.github.com")
USER_AGENT = "JARVIS-github-watch/3.0 (personal assistant)"
EVERY_S = 15 * 60
MOST_WITHOUT_TOKEN = 5
_REPO = re.compile(r"^(?:https?://github\.com/)?(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<name>[A-Za-z0-9._-]{1,100}?)"
                   r"(?:\.git)?/?$")


class GitHubError(Exception):
    """Words for the owner."""


def repo_name(text: str) -> str:
    found = _REPO.match((text or "").strip())
    if not found:
        raise GitHubError("Say the repository as owner/name, like octocat/hello-world.")
    return f"{found.group('owner')}/{found.group('name')}"


class GitHubWatch:
    def __init__(self, settings_store: Any, notifications: Any = None, token_file: Optional[Path] = None,
                 transport: Optional[httpx.AsyncBaseTransport] = None, clock: Callable[[], float] = time.time):
        self.store = settings_store
        self.token_file = token_file
        self.notifications = notifications
        self.transport = transport
        self.clock = clock
        self.wait_until = 0.0
        self.last_problem = ""
        self._task: Optional[asyncio.Task] = None

    # -- settings -----------------------------------------------------------
    async def repos(self) -> List[str]:
        stored = await self.store.get(SETTING, None) or {}
        return list(stored.get("repos") or [])

    async def _save_repos(self, repos: List[str]) -> None:
        await self.store.set(SETTING, {"repos": repos}, actor="owner")

    def _token(self) -> str:
        from ..core import secrets

        if self.token_file is None or not self.token_file.is_file():
            return ""
        try:
            return secrets.unseal(self.token_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return ""

    async def has_token(self) -> bool:
        return bool(self._token())

    async def set_token(self, token: str) -> None:
        """The owner's own read-only token; "" removes it."""
        from ..core import secrets

        if self.token_file is None:
            raise GitHubError("There's nowhere safe to keep a token here.")
        token = (token or "").strip()
        if not token:
            if self.token_file.is_file():
                self.token_file.unlink()
            return
        if not re.fullmatch(r"(?:github_pat_[A-Za-z0-9_]{20,255}|gh[pousr]_[A-Za-z0-9]{20,255})", token):
            raise GitHubError("That doesn't look like a GitHub token (they start with github_pat_ or ghp_).")
        sealed = secrets.seal(token)
        if not sealed.startswith(secrets.PREFIX):
            raise GitHubError("This PC can't encrypt it, so it wasn't saved.")
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(sealed, encoding="utf-8")

    async def add(self, repo: str) -> Dict[str, Any]:
        name = repo_name(repo)
        repos = await self.repos()
        if name.lower() in (r.lower() for r in repos):
            return {"repo": name, "added": False}
        if len(repos) >= MOST_WITHOUT_TOKEN and not await self.has_token():
            raise GitHubError(f"I can watch {MOST_WITHOUT_TOKEN} repositories without a token (GitHub allows 60 "
                              "looks an hour). Stop watching one first, or add your own read-only token.")
        info = await self._get(f"/repos/{name}")
        if info is None:
            raise GitHubError(f"GitHub has no public repository called {name}. A private one needs your own "
                              "read-only token in System → Upkeep.")
        name = info.get("full_name") or name
        await self._save_repos(repos + [name])
        await self.check(name)                          # where things stand now: no flood of old news
        return {"repo": name, "added": True, "stars": info.get("stargazers_count", 0)}

    async def remove(self, repo: str) -> bool:
        name = repo_name(repo)
        repos = await self.repos()
        kept = [r for r in repos if r.lower() != name.lower()]
        await self._save_repos(kept)
        state = await self.store.get(STATE, None) or {}
        state.pop(name, None)
        await self.store.set(STATE, state, actor="github_watch")
        return len(kept) != len(repos)

    # -- reading GitHub --------------------------------------------------------
    async def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        if self.clock() < self.wait_until:
            raise GitHubError("GitHub asked me to slow down; I'll look again in a while.")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        token = self._token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(transport=self.transport, timeout=15.0, headers=headers) as client:
            response = await client.get(API + path, params=params)
        if response.status_code == 404:
            return None
        if response.status_code in (403, 429) and response.headers.get("x-ratelimit-remaining") == "0":
            reset = response.headers.get("x-ratelimit-reset")
            self.wait_until = float(reset) if reset and reset.isdigit() else self.clock() + 3600
            raise GitHubError("GitHub's hourly limit is used up; I'll look again when it resets.")
        if response.status_code == 401:
            raise GitHubError("GitHub didn't accept the token. Make a new read-only one and paste it in again.")
        response.raise_for_status()
        return response.json()

    async def check(self, repo: str) -> List[Dict[str, Any]]:
        """What's new on one repository since the last look (nothing on the first look)."""
        state = await self.store.get(STATE, None) or {}
        before = state.get(repo)
        info = await self._get(f"/repos/{repo}")
        if info is None:
            return [{"kind": "gone", "repo": repo, "text": f"{repo} isn't on GitHub any more (or it went private)."}]
        issues = await self._get(f"/repos/{repo}/issues", {"state": "open", "sort": "created", "direction": "desc",
                                                            "per_page": 15}) or []
        runs = (await self._get(f"/repos/{repo}/actions/runs", {"per_page": 15}) or {}).get("workflow_runs") or []
        stars = int(info.get("stargazers_count") or 0)
        issue_ids = [i["id"] for i in issues if "pull_request" not in i]
        failed = [r for r in runs if r.get("conclusion") in ("failure", "timed_out", "startup_failure")]
        changes: List[Dict[str, Any]] = []
        if before is not None:
            if stars > before.get("stars", stars):
                gained = stars - before["stars"]
                changes.append({"kind": "stars", "repo": repo, "url": info.get("html_url", ""),
                                "text": f"{repo} got {gained} new star{'s' if gained != 1 else ''} ({stars} now)."})
            seen = set(before.get("issues") or [])
            for issue in issues:
                if "pull_request" in issue or issue["id"] in seen:
                    continue
                who = (issue.get("user") or {}).get("login", "someone")
                changes.append({"kind": "issue", "repo": repo, "url": issue.get("html_url", ""),
                                "text": f"New issue on {repo}: #{issue.get('number')} {issue.get('title', '')[:120]} "
                                        f"(by {who})."})
            seen_runs = set(before.get("runs") or [])
            for run in failed:
                if run["id"] in seen_runs:
                    continue
                changes.append({"kind": "build", "repo": repo, "url": run.get("html_url", ""),
                                "text": f"A build failed on {repo}: {run.get('name', 'a workflow')} on "
                                        f"{run.get('head_branch', 'a branch')}."})
        state[repo] = {"stars": stars, "issues": (issue_ids + list((before or {}).get("issues") or []))[:60],
                       "runs": ([r["id"] for r in failed] + list((before or {}).get("runs") or []))[:60],
                       "checked": self.clock()}
        await self.store.set(STATE, state, actor="github_watch")
        return changes

    async def check_all(self) -> List[Dict[str, Any]]:
        everything: List[Dict[str, Any]] = []
        self.last_problem = ""
        for repo in await self.repos():
            try:
                changes = await self.check(repo)
            except GitHubError as exc:
                self.last_problem = str(exc)
                break
            except Exception as exc:
                logger.info("couldn't check %s: %s", repo, exc)
                self.last_problem = f"Couldn't reach GitHub for {repo}."
                continue
            everything += changes
        for change in everything:
            await self._tell(change)
        return everything

    async def _tell(self, change: Dict[str, Any]) -> None:
        if self.notifications is None:
            return
        title = {"stars": "New GitHub stars", "issue": "New GitHub issue", "build": "A GitHub build failed",
                 "gone": "GitHub repository gone"}.get(change["kind"], "GitHub")
        try:
            await self.notifications.create(title, change["text"], priority="high" if change["kind"] == "build" else "normal",
                                            source="github", action={"link": change["url"]} if change.get("url") else None,
                                            say=change["text"] if change["kind"] == "build" else "")
        except Exception:
            logger.debug("couldn't notify", exc_info=True)

    async def view(self) -> Dict[str, Any]:
        state = await self.store.get(STATE, None) or {}
        return {"repos": [{"repo": r, "stars": (state.get(r) or {}).get("stars"), "checked": (state.get(r) or {}).get("checked")}
                          for r in await self.repos()],
                "token": await self.has_token(), "problem": self.last_problem}

    # -- the loop ------------------------------------------------------------------
    async def run(self) -> None:
        while True:
            await asyncio.sleep(EVERY_S)
            try:
                if await self.repos():
                    await self.check_all()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("the GitHub check failed")

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(), name="github-watch")


__all__ = ["GitHubWatch", "GitHubError", "repo_name", "EVERY_S"]
