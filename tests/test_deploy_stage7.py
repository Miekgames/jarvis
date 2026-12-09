"""Stage 7: publishing to GitHub Pages, the GitHub token, and finding the project the owner means.

The owner's choices (2026-12-05): GitHub Pages only; public repositories are fine for sites; every
deploy asks first; nothing is published if a secret is found; JARVIS never signs in to GitHub -- the
owner adds a token at the PC and it's kept sealed. No test here talks to the real GitHub.
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend.services import pages as pages_mod
from backend.services.pages import Pages, PagesError

FAKE_TOKEN = "ghp_" + "A1b2C3d4E5" * 4


# -- what gets published ------------------------------------------------------------------------------------
def _site(root: Path) -> Path:
    site = root / "tip-calculator-20261205-1400"
    site.mkdir()
    (site / "index.html").write_text("<h1>Tips</h1><script src='app.js'></script>")
    (site / "app.js").write_text("const tip = (b, p) => b * p / 100;")
    (site / ".env").write_text("API_KEY=never-published")
    (site / "PROJECT_LOG.md").write_text("what the owner asked for")
    (site / "node_modules").mkdir()
    (site / "node_modules" / "x.js").write_text("module")
    return site


def test_only_the_site_itself_is_published_and_secrets_are_found(tmp_path):
    site = _site(tmp_path)
    assert pages_mod.repo_name(site) == "tip-calculator", "the date JARVIS adds to folders is dropped"
    files = [p.relative_to(site).as_posix() for p in pages_mod.collect(site)]
    assert files == ["app.js", "index.html"], ".env, the project log and node_modules stay home"
    assert pages_mod.scan(site, pages_mod.collect(site)) == []

    (site / "app.js").write_text(f"fetch(url, {{headers: {{Authorization: 'token {FAKE_TOKEN}'}}}})")
    (site / "config.js").write_text('const config = { apiKey: "sk_test_abcdefghijklmnop1234" };')
    found = pages_mod.scan(site, pages_mod.collect(site))
    assert found == ["app.js: github_token", "config.js: a secret-looking value"]
    assert all(FAKE_TOKEN not in f for f in found), "says where and what kind, never the value"


def test_a_built_app_publishes_its_build_and_root_links_are_noticed(tmp_path):
    app = tmp_path / "game"
    (app / "dist").mkdir(parents=True)
    (app / "index.html").write_text("<script type=module src='/src/main.ts'></script>")
    (app / "dist" / "index.html").write_text("<script src='/assets/index.js'></script>")
    assert pages_mod.site_root(app) == app / "dist"
    assert pages_mod.root_paths(app / "dist" / "index.html")
    (app / "dist" / "index.html").write_text("<script src='./assets/index.js'></script><a href='//cdn.x/y'>")
    assert not pages_mod.root_paths(app / "dist" / "index.html")
    assert pages_mod.site_root(tmp_path) is None


# -- a fake GitHub ------------------------------------------------------------------------------------------
class FakeGitHub:
    """Answers the calls a deploy makes, and remembers them."""

    def __init__(self, login="owner-test", repos=None):
        self.login, self.repos, self.calls, self.blobs = login, dict(repos or {}), [], {}
        self.refs = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        self.calls.append((method, path, body))
        assert request.headers["authorization"] == f"Bearer {FAKE_TOKEN}"
        if path == "/user":
            return httpx.Response(200, json={"login": self.login})
        if method == "POST" and path == "/user/repos":
            name = f"{self.login}/{body['name']}"
            self.repos[name] = {"full_name": name, "private": body["private"], "default_branch": "main"}
            self.refs[name] = "init000"
            return httpx.Response(201, json=self.repos[name])
        parts = path.split("/")
        repo = "/".join(parts[2:4]) if len(parts) > 3 else ""
        rest = "/".join(parts[4:])
        if method == "GET" and rest == "":
            return httpx.Response(200, json=self.repos[repo]) if repo in self.repos else \
                httpx.Response(404, json={"message": "Not Found"})
        if method == "GET" and rest == "git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": self.refs[repo]}})
        if method == "POST" and rest == "git/blobs":
            sha = f"blob{len(self.blobs)}"
            self.blobs[sha] = base64.b64decode(body["content"])
            return httpx.Response(201, json={"sha": sha})
        if method == "POST" and rest == "git/trees":
            return httpx.Response(201, json={"sha": "tree1"})
        if method == "POST" and rest == "git/commits":
            return httpx.Response(201, json={"sha": "commit1"})
        if method == "PATCH" and rest == "git/refs/heads/main":
            self.refs[repo] = body["sha"]
            return httpx.Response(200, json={"object": {"sha": body["sha"]}})
        if method == "POST" and rest == "pages":
            return httpx.Response(201, json={"html_url": f"https://{self.login}.github.io/{parts[3]}/"})
        if method == "GET" and rest == "actions/runs":
            return httpx.Response(200, json={"workflow_runs": [self.run]} if getattr(self, "run", None) else
                                  {"workflow_runs": []})
        if method == "GET" and rest.startswith("actions/runs/") and rest.endswith("/jobs"):
            return httpx.Response(200, json={"jobs": [{"steps": [{"name": "Make the Xcode project", "conclusion": "success"},
                                                                {"name": "Build it", "conclusion": "failure"}]}]})
        if method == "GET" and rest == "releases/latest":
            return httpx.Response(200, json=getattr(self, "release", {}))
        return httpx.Response(500, json={"message": f"unexpected {method} {path}"})


def _integrations(fake: FakeGitHub, token: str = FAKE_TOKEN):
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    github = SimpleNamespace(token=lambda: token, http=lambda: client,
                             _headers=lambda t="": {"Authorization": f"Bearer {t or token}"})
    return SimpleNamespace(get=lambda key: github if key == "github" else None)


class Audit:
    def __init__(self):
        self.events = []

    async def record(self, event, subject="", detail=None, **kw):
        self.events.append((event, subject, detail))


@pytest.mark.asyncio
async def test_publishing_a_site_end_to_end(tmp_path):
    site = _site(tmp_path)
    fake, audit = FakeGitHub(), Audit()
    service = Pages(_integrations(fake), audit)

    plan = await service.plan(site)
    assert plan["repo"] == "owner-test/tip-calculator" and not plan["update"] and plan["files"] == 2
    assert plan["url"] == "https://owner-test.github.io/tip-calculator/" and plan["secrets"] == []
    assert not any(c[0] != "GET" for c in fake.calls), "working out the plan changes nothing on GitHub"

    done = await service.deploy(site, plan)
    created = next(c for c in fake.calls if c[1] == "/user/repos")
    assert created[2]["private"] is False and created[2]["name"] == "tip-calculator"
    commit = next(c for c in fake.calls if c[1].endswith("/git/commits"))
    assert commit[2]["parents"] == ["init000"]
    tree = next(c for c in fake.calls if c[1].endswith("/git/trees"))[2]["tree"]
    assert sorted(t["path"] for t in tree) == [".nojekyll", "app.js", "index.html"]
    assert b"never-published" not in b"".join(fake.blobs.values())
    assert fake.refs["owner-test/tip-calculator"] == "commit1"
    assert done["url"] == "https://owner-test.github.io/tip-calculator/"
    assert json.loads((site / ".jarvis-deploy.json").read_text())["repo"] == "owner-test/tip-calculator"
    assert audit.events[0][0] == "project.deploy"

    again = await service.plan(site)
    assert again["update"] and again["repo"] == "owner-test/tip-calculator", "the same repo next time"


@pytest.mark.asyncio
async def test_secrets_stop_it_before_anything_is_sent(tmp_path):
    site = _site(tmp_path)
    (site / "app.js").write_text(f"const token = '{FAKE_TOKEN}';")
    fake = FakeGitHub()
    plan = await Pages(_integrations(fake)).plan(site)
    assert plan["secrets"] and fake.calls == [], "not even GitHub's 'who am I' was asked"
    with pytest.raises(PagesError, match="secrets were found"):
        await Pages(_integrations(fake)).deploy(site, plan)


@pytest.mark.asyncio
async def test_someone_elses_repository_is_never_overwritten(tmp_path):
    site = _site(tmp_path)
    fake = FakeGitHub(repos={"owner-test/tip-calculator": {"full_name": "owner-test/tip-calculator",
                                                           "private": False, "default_branch": "main"}})
    with pytest.raises(PagesError, match="won't overwrite"):
        await Pages(_integrations(fake)).plan(site)
    plan = await Pages(_integrations(fake)).plan(site, "tips-two")
    assert plan["repo"] == "owner-test/tips-two" and not plan["update"]


@pytest.mark.asyncio
async def test_without_a_token_it_says_how_to_add_one(tmp_path):
    with pytest.raises(PagesError, match="add a token"):
        await Pages(_integrations(FakeGitHub(), token="")).plan(_site(tmp_path))


# -- the token itself --------------------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "win32", reason="sealed with Windows DPAPI")
async def test_the_token_is_checked_then_kept_sealed_and_can_be_taken_away(tmp_path, monkeypatch):
    from backend.integrations.connectors import GitHubIntegration

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    github = GitHubIntegration(SimpleNamespace(DATA_DIR=tmp_path, GITHUB_TOKEN=""))
    answers = {"status": 401}

    def handler(request):
        assert request.url.path == "/user"
        return httpx.Response(answers["status"], json={"login": "owner-test"},
                              headers={"x-oauth-scopes": "public_repo"})

    github._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert github.missing_env() == ["GITHUB_TOKEN"] and github.token_source() == ""
    with pytest.raises(ValueError, match="doesn't look like"):
        await github.save_token("hunter2")
    with pytest.raises(ValueError, match="isn't valid"):
        await github.save_token(FAKE_TOKEN)
    assert not (tmp_path / "vault" / "github.token").exists(), "a rejected token isn't kept"

    answers["status"] = 200
    saved = await github.save_token(FAKE_TOKEN)
    assert saved == {"login": "owner-test", "scopes": ["public_repo"], "fine_grained": False}
    stored = (tmp_path / "vault" / "github.token").read_text()
    assert stored.startswith("dpapi:") and FAKE_TOKEN not in stored, "never in plain text"
    assert github.token() == FAKE_TOKEN and github.token_source() == "vault" and github.missing_env() == []
    assert await github.forget() and github.token() == "" and github.token_source() == ""


# -- which project ------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_the_project_is_found_by_name_or_folder_and_never_outside_the_allowed_folders(tmp_path):
    import os
    import time

    from backend.ai.tools.dev_tools import find_project

    projects = tmp_path / "projects"
    old = projects / "snake-game-20261201-0900"
    new = projects / "tip-calculator-20261205-1400"
    old.mkdir(parents=True)
    new.mkdir()
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    allowed = SimpleNamespace(is_allowed=lambda p: str(p).startswith(str(tmp_path)))
    ctx_values = {"settings": SimpleNamespace(DATA_DIR=tmp_path), "files": allowed}
    ctx = SimpleNamespace(get=lambda k, d=None: ctx_values.get(k, d))

    assert (await find_project(ctx, ""))[0] == new.resolve(), "nothing said: the newest"
    assert (await find_project(ctx, "the snake game"))[0] == old.resolve()
    assert (await find_project(ctx, str(old)))[0] == old.resolve()
    folder, why = await find_project(ctx, "C:/Windows/System32")
    assert folder is None and "outside the folders" in why
    folder, why = await find_project(ctx, "my purple spreadsheet")
    assert folder is None and "snake-game" in why, "says which it does know"


# -- iPhone apps --------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_an_iphone_app_is_pushed_built_and_its_ipa_found(tmp_path):
    from backend.services.ios_build import IosBuilder

    site = _site(tmp_path)
    fake, audit = FakeGitHub(), Audit()
    builder = IosBuilder(Pages(_integrations(fake)), audit)
    plan = await builder.plan(site)
    assert plan["repo"] == "owner-test/tip-calculator-ios" and plan["name"] == "Tip Calculator" and plan["build"] == 1
    assert not any(c[0] != "GET" for c in fake.calls), "nothing changes before the owner says yes"

    started = await builder.start(plan)
    created = next(c for c in fake.calls if c[1] == "/user/repos")
    assert created[2]["private"] is False and created[2]["name"] == "tip-calculator-ios"
    pushed = [base64.b64decode(c[2]["content"]) for c in fake.calls if c[1].endswith("/git/blobs")]
    tree = [t["path"] for t in next(c for c in fake.calls if c[1].endswith("/git/trees"))[2]["tree"]]
    assert {"project.yml", ".github/workflows/build.yml", "App/App.swift", "www/index.html", "www/app.js"} <= set(tree)
    assert not any(p.startswith("www/.env") or p == "www/PROJECT_LOG.md" for p in tree)
    assert b"never-published" not in b"".join(pushed)
    workflow = next(b for b in pushed if b.startswith(b"name: Build the iPhone app"))
    assert b"runs-on: macos-latest" in workflow and b"CODE_SIGNING_ALLOWED=NO" in workflow
    assert b"tip-calculator.ipa" in workflow and b"uses: actions/checkout@v4" in workflow
    assert b"secrets." not in workflow, "only GitHub's own per-run token is used"
    assert json.loads((site / ".jarvis-ios.json").read_text())["repo"] == "owner-test/tip-calculator-ios"
    assert audit.events[0][0] == "project.ios_build"

    fake.run = {"id": 7, "status": "in_progress", "html_url": "https://github.com/run/7"}
    waiting = await builder.wait(started["repo"], started["commit"], wait_s=0.05, every=0.01)
    assert not waiting["done"] and "still in_progress" in waiting["why"]

    fake.run = {"id": 7, "status": "completed", "conclusion": "success", "html_url": "https://github.com/run/7"}
    fake.release = {"html_url": "https://github.com/rel/1",
                    "assets": [{"name": "tip-calculator.ipa", "size": 3 * 1048576, "browser_download_url": "https://x/ipa"}]}
    done = await builder.wait(started["repo"], started["commit"], every=0.01)
    assert done["done"] and done["ipa"] == "tip-calculator.ipa" and done["size_mb"] == 3.0

    again = await builder.plan(site)
    assert again["update"] and again["build"] == 2, "the same repository next time, a higher build number"


@pytest.mark.asyncio
async def test_a_failed_iphone_build_says_where_it_failed(tmp_path):
    from backend.services.ios_build import IosBuilder

    fake = FakeGitHub()
    fake.run = {"id": 9, "status": "completed", "conclusion": "failure", "html_url": "https://github.com/run/9"}
    seen = await IosBuilder(Pages(_integrations(fake))).wait("owner-test/x-ios", "abc", every=0.01)
    assert not seen["done"] and seen["why"] == "GitHub's build failure at “Build it”" and seen["run_url"]

    fake.run["conclusion"] = "success"
    fake.release = {"assets": []}
    seen = await IosBuilder(Pages(_integrations(fake))).wait("owner-test/x-ios", "abc", every=0.01)
    assert not seen["done"] and "no .ipa" in seen["why"], "a green build with no .ipa isn't called done"


def test_the_iphone_wrapper_carries_names_and_addresses_safely():
    from backend.services import ios_build

    files = dict(ios_build.app_files('Bob\'s "Game"', start='https://example.invalid/a"b'))
    swift = files["App/App.swift"].decode()
    assert 'let startAddress = "https://example.invalid/a\\"b"' in swift
    assert "INFOPLIST_KEY_NSMicrophoneUsageDescription" in files["project.yml"].decode()
    assert 'CFBundleDisplayName: "Bob\'s Game"' in files["project.yml"].decode()
    assert ios_build.bundle_id("Tip Calculator!") == "com.jarvis.tipcalculator"
    with pytest.raises(ValueError):
        ios_build.app_files("x")
