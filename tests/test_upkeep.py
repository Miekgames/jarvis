"""3.0, the owner's list 76 (GitHub watcher), 77 (nightly backups), 78 (holiday themes) and 80 (the weekly report).
GitHub is pretend; backups only touch the test's own temp folder; the report uses the test database."""
import asyncio
import json
import shutil
import subprocess
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from backend.ai.tools import upkeep_tools
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.security import context as security_context
from backend.services import weekly_report
from backend.services.folder_backups import BackupError, FolderBackups
from backend.services.github_watch import GitHubError, GitHubWatch, repo_name
from backend.services.holidays import Holidays, birthday_from, easter_sunday, holiday_on, thanksgiving

@pytest.fixture(autouse=True)
def _fresh_security_context():
    """These tests set who is asking (backend/security/context.py) outside any task; put it back afterwards, so a
    later file doesn't inherit a phone's or Discord's request."""
    request = security_context._REQUEST.set(None)
    origin = security_context._ORIGIN.set({})
    yield
    security_context._REQUEST.reset(request)
    security_context._ORIGIN.reset(origin)

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
TZ = timezone(timedelta(hours=-5))


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value, actor=""):
        self.values[key] = json.loads(json.dumps(value))
        return value


class Notes:
    def __init__(self):
        self.sent = []

    async def create(self, title, body="", **kw):
        self.sent.append((title, body, kw))
        return {}


# -- 76: GitHub -------------------------------------------------------------------------------------------------
class FakeGitHub:
    """Pretend api.github.com: one repo whose stars, issues and runs can change."""

    def __init__(self):
        self.stars, self.issues, self.runs, self.seen = 3, [], [], []
        self.limited = False

    def __call__(self, request):
        self.seen.append(request)
        path = request.url.path
        if self.limited:
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999999999"})
        if path == "/repos/octo/site":
            return httpx.Response(200, json={"full_name": "octo/site", "stargazers_count": self.stars,
                                             "html_url": "https://github.com/octo/site"})
        if path == "/repos/octo/site/issues":
            return httpx.Response(200, json=self.issues)
        if path == "/repos/octo/site/actions/runs":
            return httpx.Response(200, json={"workflow_runs": self.runs})
        return httpx.Response(404, json={})


def _watch(tmp_path, fake=None):
    fake = fake or FakeGitHub()
    notes = Notes()
    watch = GitHubWatch(Store(), notes, token_file=tmp_path / "vault" / "github-watch.token",
                        transport=httpx.MockTransport(fake), clock=lambda: 1000.0)
    return watch, fake, notes


def test_repo_names():
    assert repo_name("octo/site") == "octo/site"
    assert repo_name("https://github.com/octo/site.git") == "octo/site"
    with pytest.raises(GitHubError):
        repo_name("not a repo")


def test_the_first_look_is_quiet_then_new_stars_issues_and_failed_builds_are_told(tmp_path):
    async def go():
        watch, fake, notes = _watch(tmp_path)
        fake.issues = [{"id": 1, "number": 1, "title": "Old issue", "user": {"login": "a"}}]
        added = await watch.add("octo/site")
        quiet = await watch.check_all()
        fake.stars = 5
        fake.issues = [{"id": 2, "number": 2, "title": "It crashes on start", "user": {"login": "b"},
                        "html_url": "https://github.com/octo/site/issues/2"},
                       {"id": 3, "number": 3, "title": "A pull request", "pull_request": {}, "user": {"login": "c"}},
                       {"id": 1, "number": 1, "title": "Old issue", "user": {"login": "a"}}]
        fake.runs = [{"id": 9, "name": "tests", "head_branch": "main", "conclusion": "failure", "html_url": "u"},
                     {"id": 8, "name": "tests", "head_branch": "main", "conclusion": "success"}]
        news = await watch.check_all()
        again = await watch.check_all()
        return added, quiet, news, again, notes, fake
    added, quiet, news, again, notes, fake = _run(go())
    assert added == {"repo": "octo/site", "added": True, "stars": 3}
    assert quiet == [] and again == []
    assert [c["kind"] for c in news] == ["stars", "issue", "build"]
    assert "2 new stars" in news[0]["text"] and "It crashes on start" in news[1]["text"]
    assert [n[0] for n in notes.sent] == ["New GitHub stars", "New GitHub issue", "A GitHub build failed"]
    assert all("authorization" not in r.headers for r in fake.seen), "no token: nothing sent but the request"


def test_github_asking_to_slow_down_is_respected(tmp_path):
    async def go():
        watch, fake, _ = _watch(tmp_path)
        await watch.add("octo/site")
        fake.limited = True
        await watch.check_all()
        calls = len(fake.seen)
        await watch.check_all()                                      # waits: no new request
        return watch, calls, len(fake.seen)
    watch, before, after = _run(go())
    assert "slow down" in watch.last_problem and before == after


def test_a_missing_repo_is_said_plainly(tmp_path):
    async def go():
        watch, _, _ = _watch(tmp_path)
        with pytest.raises(GitHubError) as caught:
            await watch.add("octo/nothing")
        return str(caught.value)
    assert "no public repository" in _run(go())


@pytest.mark.windows
def test_the_token_is_sealed_never_in_settings(tmp_path):
    async def go():
        watch, fake, _ = _watch(tmp_path)
        with pytest.raises(GitHubError):
            await watch.set_token("password123")
        await watch.set_token("github_pat_" + "A" * 40)
        await watch.add("octo/site")
        stored = (tmp_path / "vault" / "github-watch.token").read_text(encoding="utf-8")
        sent = fake.seen[-1].headers.get("authorization")
        await watch.set_token("")
        return watch, stored, sent
    watch, stored, sent = _run(go())
    assert stored.startswith("dpapi:") and "github_pat_" not in stored
    assert sent == "Bearer github_pat_" + "A" * 40
    assert "github_watch_token" not in watch.store.values
    assert not (tmp_path / "vault" / "github-watch.token").exists()


# -- 77: backups -------------------------------------------------------------------------------------------------
def _project(tmp_path):
    src = tmp_path / "project"
    (src / "backend").mkdir(parents=True)
    (src / "backend" / "app.py").write_text("print('hi')", encoding="utf-8")
    (src / "node_modules" / "big").mkdir(parents=True)
    (src / "node_modules" / "big" / "index.js").write_text("x", encoding="utf-8")
    (src / "__pycache__").mkdir()
    (src / "__pycache__" / "a.pyc").write_bytes(b"x")
    (src / ".env").write_text("SECRET=1", encoding="utf-8")
    (src / "README.md").write_text("# readme", encoding="utf-8")
    return src


def test_a_backup_zips_the_folder_without_caches_or_keys(tmp_path):
    async def go():
        src = _project(tmp_path)
        backups = FolderBackups(Store(), clock=lambda: datetime(2026, 12, 24, 1, 30, tzinfo=TZ))
        await backups.set_destination(str(tmp_path / "backups"))
        await backups.add(str(src))
        return await backups.run_now()
    last = _run(go())
    assert last["ok"], last
    archive = Path(last["results"][0]["zip"])
    assert archive.name == "project-2026-12-24.zip"
    names = set(zipfile.ZipFile(archive).namelist())
    assert {"backend/app.py", "README.md"} <= {n.replace("\\", "/") for n in names}
    assert not any("node_modules" in n or "__pycache__" in n or n.endswith(".env") for n in names)
    assert "Backed up 1 folder (2 files)" in FolderBackups.say(last)


def test_only_the_last_seven_are_kept(tmp_path):
    async def go():
        src = _project(tmp_path)
        day = [datetime(2026, 12, 1, 1, 30, tzinfo=TZ)]
        backups = FolderBackups(Store(), clock=lambda: day[0])
        await backups.set_destination(str(tmp_path / "backups"))
        await backups.add(str(src))
        for n in range(10):
            day[0] = datetime(2026, 12, 1 + n, 1, 30, tzinfo=TZ)
            await backups.run_now()
        return sorted(p.name for p in (tmp_path / "backups" / "project").iterdir())
    kept = _run(go())
    assert len(kept) == 7 and kept[0] == "project-2026-12-04.zip" and kept[-1] == "project-2026-12-10.zip"


def test_a_failed_folder_is_told_and_the_others_still_kept(tmp_path):
    async def go():
        good = _project(tmp_path)
        gone = tmp_path / "gone"
        gone.mkdir()
        notes = Notes()
        backups = FolderBackups(Store(), notes, clock=lambda: datetime(2026, 12, 24, 1, 30, tzinfo=TZ))
        await backups.set_destination(str(tmp_path / "backups"))
        await backups.add(str(good))
        await backups.add(str(gone))
        gone.rmdir()
        return await backups.run_now(why="nightly"), notes
    last, notes = _run(go())
    assert not last["ok"] and last["results"][0]["ok"] and not last["results"][1]["ok"]
    assert notes.sent and notes.sent[0][0] == "A backup failed" and "gone" in notes.sent[0][1]


def test_the_backup_folder_cant_be_inside_what_is_backed_up(tmp_path):
    async def go():
        src = _project(tmp_path)
        backups = FolderBackups(Store())
        await backups.add(str(src))
        with pytest.raises(BackupError):
            await backups.set_destination(str(src / "backups"))
        with pytest.raises(BackupError):
            await backups.set_destination("relative\\path")
    _run(go())


def test_the_nightly_run_happens_once_at_its_time(tmp_path):
    async def go():
        src = _project(tmp_path)
        now = [datetime(2026, 12, 24, 1, 0, tzinfo=TZ)]
        backups = FolderBackups(Store(), clock=lambda: now[0])
        await backups.set_destination(str(tmp_path / "backups"))
        await backups.add(str(src))
        early = await backups.tick()
        now[0] = datetime(2026, 12, 24, 1, 31, tzinfo=TZ)
        ran = await backups.tick()
        again = await backups.tick()
        return early, ran, again
    assert _run(go()) == (False, True, False)


# -- 78: holidays ------------------------------------------------------------------------------------------------
def test_holiday_dates():
    assert easter_sunday(2027) == date(2027, 3, 28) and easter_sunday(2026) == date(2026, 4, 5)
    assert thanksgiving(2026) == date(2026, 11, 26)
    assert holiday_on(date(2026, 10, 31)) == "halloween" and holiday_on(date(2026, 10, 24)) == "halloween"
    assert holiday_on(date(2026, 10, 23)) is None
    assert holiday_on(date(2026, 12, 31)) == "newyear" and holiday_on(date(2027, 1, 1)) == "newyear"
    assert holiday_on(date(2027, 2, 14)) == "valentine" and holiday_on(date(2027, 3, 27)) == "easter"
    assert holiday_on(date(2027, 7, 4)) == "july4" and holiday_on(date(2026, 12, 25)) is None, "Christmas is its own"
    assert holiday_on(date(2027, 3, 3), birthday="03-03") == "birthday"
    assert birthday_from("March 3") == "03-03" and birthday_from("3rd of March") == "03-03"
    assert birthday_from("12/25") == "12-25" and birthday_from("February 30") is None


def test_christmas_mode_wins_and_off_means_off():
    async def go():
        store = Store()
        holidays = Holidays(store, clock=lambda: datetime(2026, 10, 31, 12, 0, tzinfo=TZ))
        halloween = await holidays.now()
        store.values["christmas"] = {"on": True}
        during_christmas = await holidays.now()
        store.values["christmas"] = {"on": False}
        await holidays.set_on(False)
        off = await holidays.now()
        await holidays.preview("valentine")
        preview = await holidays.now()
        return halloween, during_christmas, off, preview
    assert _run(go()) == ("halloween", None, None, "valentine")


def test_holiday_phrases_leave_about_me_alone():
    said = upkeep_tools.upkeep_said
    assert said("show me the Halloween theme") == ("holiday_theme", {"action": "preview", "name": "halloween"})
    assert said("turn off holiday themes") == ("holiday_theme", {"action": "off"})
    assert said("set my birthday theme for March 3") == ("holiday_theme", {"action": "birthday", "day": "March 3"})
    assert said("my birthday is March 3") is None, "that's for the owner's You page, not the theme"


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_the_screen_has_the_same_dates_and_no_red(tmp_path):
    out = tmp_path / "holidays.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/holidays.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True,
                           shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    script = r"""
const m = require(process.argv[1]);
const on = (y, mo, d, b) => m.holidayOn(new Date(y, mo - 1, d), b || '');
console.log(JSON.stringify({
  easter: m.easterSunday(2027), thanks: m.thanksgivingDay(2026),
  days: [on(2026,10,31), on(2026,10,23), on(2026,12,31), on(2027,2,14), on(2027,3,27), on(2027,7,4), on(2026,12,25), on(2027,3,3,'03-03')],
  xmas: m.themeNow({christmas: {on: true}}, new Date(2026, 9, 31)),
  off: m.themeNow({holiday_themes: {on: false}}, new Date(2026, 9, 31)),
  preview: m.themeNow({holiday_themes: {on: false, preview: {name: 'easter', until: '2999-01-01T00:00:00Z'}}}, new Date(2026, 5, 1)),
  colours: Object.values(m.LOOKS).flatMap(l => l.colours.concat(l.also ? l.also.colours : [])),
}));
"""
    ran = subprocess.run(["node", "-e", script, str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout)
    assert seen["easter"] == [3, 28] and seen["thanks"] == 26
    assert seen["days"] == ["halloween", None, "newyear", "valentine", "easter", "july4", None, "birthday"]
    assert seen["xmas"] is None and seen["off"] is None and seen["preview"] == "easter"
    for colour in seen["colours"]:
        r, g, b = int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)
        assert not (r > 180 and g < 90 and b < 90), f"{colour} is red: red is only for Ultron mode"


# -- 80: the weekly report ----------------------------------------------------------------------------------------
async def test_the_weekly_report_counts_runs_top_commands_and_failures(db, settings_store):
    from backend.core.util import iso

    today = date(2026, 12, 27)
    for n in range(5):
        await weekly_report.add(db, "weather", True, today - timedelta(days=1))
    await weekly_report.add(db, "play_music", True, today)
    await weekly_report.add(db, "play_music", False, today)
    await weekly_report.add(db, "web_search", True, today - timedelta(days=9))          # last week: not counted
    stamp = iso(datetime(2026, 12, 26, 9, 0, tzinfo=TZ))
    for text, source in (("what's the weather", "text"), ("What's the weather?", "voice"), ("jarvis, what's the weather", "text"),
                         ("play some jazz", "text"), ("hi from discord", "discord")):
        await db.execute("INSERT INTO commands (ts, text, source) VALUES (?, ?, ?)", (stamp, text, source))
    report = await weekly_report.build(db, today)
    assert report["requests"] == 4, "someone in Discord isn't the owner"
    assert [t["tool"] for t in report["top"]] == ["weather", "play_music"] and report["top"][0]["ran"] == 5
    assert report["asks"][0] == {"text": "what's the weather", "times": 3}
    assert report["failed"] == [{"tool": "play_music", "name": "music", "failed": 1, "ran": 2}]
    assert report["busiest"]["name"] == "Saturday"
    said = weekly_report.say(report)
    assert "4 things" in said and "the weather" in said and "music (1 of 2)" in said


async def test_only_the_owners_requests_are_counted(db):
    class Ctx:
        def get(self, name, default=None):
            return db if name == "db" else default

    security_context.set_origin(local=True)
    security_context.begin("x", source="discord")
    weekly_report.count(Ctx(), "weather", True, None)
    security_context.begin("x", source="text")
    weekly_report.count(Ctx(), "weather", True, "task-1")                         # background work
    weekly_report.count(Ctx(), "weather", False, None)
    await asyncio.sleep(0.05)
    rows = await db.fetch_all("SELECT tool, ran, failed FROM tool_tally")
    assert [dict(r) for r in rows] == [{"tool": "weather", "ran": 1, "failed": 1}]


async def test_the_sunday_report_arrives_once(db, settings_store):
    notes = Notes()
    now = [datetime(2026, 12, 27, 17, 0, tzinfo=TZ)]                              # a Sunday, 5 PM
    weekly = weekly_report.WeeklyReport(db, settings_store, notes, clock=lambda: now[0])
    await weekly_report.add(db, "weather", True, date(2026, 12, 27))
    early = await weekly.tick()
    now[0] = datetime(2026, 12, 27, 18, 5, tzinfo=TZ)
    sent = await weekly.tick()
    again = await weekly.tick()
    assert (early, sent, again) == (False, True, False)
    assert notes.sent[0][0] == "Your week with JARVIS"


def test_upkeep_phrases():
    said = upkeep_tools.upkeep_said
    assert said("watch octocat/hello-world on GitHub") == ("github_watch", {"action": "add", "repo": "octocat/hello-world"})
    assert said("what's new on github") == ("github_watch", {"action": "check"})
    assert said(r"back up C:\Projects\site every night") == ("folder_backups", {"action": "add", "path": r"C:\Projects\site"})
    assert said(r"put my backups in D:\Backups") == ("folder_backups", {"action": "destination", "path": r"D:\Backups"})
    assert said("back up my folders now") == ("folder_backups", {"action": "now"})
    assert said("weekly report") == ("weekly_report", {"action": "show"})
    assert said("what did I use you for this week") == ("weekly_report", {"action": "show"})
    for other in ("show me the weather", "back up", "watch a movie", "what's new"):
        assert said(other) is None, other


def test_backup_tools_need_the_owner(tmp_path):
    async def go():
        security_context.set_origin(local=True)
        security_context.begin("x", source="texts")
        registry = ToolRegistry(ToolContext(folder_backups=FolderBackups(Store())))
        upkeep_tools.register(registry)
        return await registry.get("folder_backups").handler(registry.context, action="add", path=str(tmp_path))
    assert not _run(go()).ok
