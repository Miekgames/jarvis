"""JARVIS about itself, and publishing its own updates (2026-12-09).

The release folder here is a real git clone whose GitHub address is pointed (insteadOf) at a
bare repository in the test folder, so commits, pushes and tags really happen -- nowhere public.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from backend.services import self_release as sr
from backend.services.self_release import ReleaseError, SelfRelease, merge


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=str(folder), capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


GUIDE = "# Guide\n\nHow to use it.\n\nOne.\nTwo.\nThree.\nFour.\nFive.\n\nThe end.\n"


@pytest.fixture
def copies(tmp_path, settings):
    """own/ (the owner's copy), own-public/ (the clone updates go out from), remote.git (its GitHub)."""
    own, public, remote = tmp_path / "own", tmp_path / "own-public", tmp_path / "remote.git"
    for folder in (own, public):
        write(folder / "backend" / "__init__.py", '__version__ = "2.0.1"\n')
        write(folder / "backend" / "core" / "permissions.py", "ALL_GRANTED = False\n")
        write(folder / "backend" / "greet.py", "def greet(name):\n    return 'hi ' + name\n\n\nLIMIT = 3\n")
        write(folder / "frontend" / "package.json", '{\n  "name": "jarvis-frontend",\n  "version": "2.0.1"\n}\n')
        write(folder / "docs" / "guide.md", GUIDE)
        write(folder / "tests" / "test_greet.py", "def test_ok():\n    assert True\n")
    write(own / "backend" / "core" / "permissions.py", "ALL_GRANTED = True\n")   # the owner's own copy
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(remote)], check=True)
    git(public, "init", "-q", "-b", "main")
    git(public, "config", "user.name", "Test Owner")
    git(public, "config", "user.email", "owner@example.invalid")
    git(public, "config", "core.autocrlf", "false")
    git(public, "remote", "add", "origin", "https://github.com/test-owner/jarvis.git")
    git(public, "config", f"url.{remote.as_posix()}.insteadOf", "https://github.com/test-owner/jarvis.git")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "v2.0.1")
    git(public, "tag", "-a", "v2.0.1", "-m", "v2.0.1")
    git(public, "push", "-q", "origin", "main", "v2.0.1")
    settings.ROOT = own
    settings.DATA_DIR = tmp_path / "data"
    return own, public, remote


@pytest.fixture
async def service(copies, settings, settings_store, db, activity, audit, monkeypatch):
    made = SelfRelease(settings, settings_store, db, activity, audit)

    async def no_names():
        return []
    monkeypatch.setattr(sr, "_tailscale_names", no_names)
    monkeypatch.setattr(sr, "_local_addresses", lambda: ["100.64.0.10"])
    monkeypatch.setattr(sr, "_private_terms", lambda: [("a word kept private", "Quillmoor", True)])
    monkeypatch.setattr(sr.socket, "gethostname", lambda: "pc-test-01")
    monkeypatch.setattr("getpass.getuser", lambda: "sam")
    monkeypatch.setattr(sr.Path, "home", classmethod(lambda cls: Path("C:/Users/sam")))
    for key in [k for k in list(sr.os.environ) if sr._SECRET_ENV.search(k)]:
        monkeypatch.delenv(key, raising=False)
    # git reads GIT_CONFIG_COUNT with GIT_CONFIG_KEY_n / GIT_CONFIG_VALUE_n (CI sets them): the KEYs went with the
    # secrets above, and a count with no keys stops every git command. All of them go (2.1.1).
    for key in [k for k in list(sr.os.environ) if re.match(r"GIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)$", k)]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JARVIS_TEST_API_KEY", "zq" + "8f3k2m9x7v4b1n6c")

    async def tests_pass(folder=None):
        return {"passed": True, "summary": "5 passed", "failed": [], "minutes": 0.1,
                "fingerprint": await made.fingerprint(), "at": "now"}
    monkeypatch.setattr(made, "run_tests", tests_pass)

    async def no_watch(tag):
        return None
    monkeypatch.setattr(made, "_follow", no_watch)
    return made


async def finished(service) -> dict:
    if service._job is not None:
        await service._job
    return await service.state()


# ===========================================================================
# merging one copy's change into the other
# ===========================================================================
def test_a_change_merges_into_a_copy_that_differs_elsewhere():
    base = "".join(f"line {i}\n" for i in range(20))
    mine = base.replace("line 3\n", "line three\n")
    theirs = "public only\n" + base.replace("line 15\n", "line fifteen (public)\n")
    merged = merge(base, mine, theirs)
    assert merged == theirs.replace("line 3\n", "line three\n")


def test_a_change_to_lines_the_other_copy_also_changed_isnt_guessed():
    base = "".join(f"line {i}\n" for i in range(10))
    mine = base.replace("line 5\n", "line five\n")
    theirs = base.replace("line 5\n", "line 5 (public)\n")
    assert merge(base, mine, theirs) is None


def test_versions():
    assert sr.bump("2.0.1") == "2.0.2"
    assert sr.newer("2.1.0", "2.0.9") and not sr.newer("2.0.1", "2.0.1")


# ===========================================================================
# where things are
# ===========================================================================
async def test_the_release_folder_and_its_github_are_found(service, copies):
    own, public, _ = copies
    assert service.repo() == public and service.source() == own
    assert service.slug() == "test-owner/jarvis"
    assert await service.last_tag() == "v2.0.1"
    assert await service.next_version() == "2.0.2"
    with pytest.raises(ReleaseError):
        await service.next_version("2.0.0")                  # not newer than the last release
    assert await service.next_version("2.1.0") == "2.1.0"


@pytest.fixture
def git_config_from_outside(monkeypatch):
    """What CI leaves in the environment: config handed to git through variables."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "safe.directory")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "*")


async def test_git_config_in_the_environment_doesnt_stop_git(git_config_from_outside, service):
    assert await service.last_tag() == "v2.0.1"
    assert not [key for key in sr.os.environ if key.startswith("GIT_CONFIG_")]


async def test_its_own_git_config_is_added_after_what_the_environment_gives(service, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "safe.directory")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "*")
    seen = {}

    async def fake_exec(*args, **kwargs):
        seen.update(kwargs["env"])
        raise OSError("not run")

    monkeypatch.setattr(sr.asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(OSError):
        await service._git(Path("."), "status", extra_config={"http.extraHeader": "x"})
    assert seen["GIT_CONFIG_COUNT"] == "2" and seen["GIT_CONFIG_KEY_0"] == "safe.directory"
    assert seen["GIT_CONFIG_KEY_1"] == "http.extraHeader" and seen["GIT_CONFIG_VALUE_1"] == "x"


async def test_without_a_clone_it_says_there_is_nowhere_to_publish(settings, settings_store, tmp_path):
    settings.ROOT = tmp_path / "loose"
    (tmp_path / "loose").mkdir()
    service = SelfRelease(settings, settings_store)
    assert service.repo() is None
    with pytest.raises(ReleaseError, match="nowhere for me to publish"):
        await service.start_prepare()


async def test_it_knows_itself(service):
    facts = await service.facts()
    assert facts["name"] == "JARVIS" and facts["version"]
    assert facts["code"]["python_files"] >= 1 and facts["errors"]["count"] is None
    assert facts["waiting"]["last_release"] == "v2.0.1"
    from backend.ai.tools.self_tools import describe_facts

    said = describe_facts(facts)
    assert facts["version"] in said and "publish my own updates" in said


# ===========================================================================
# carrying changes over
# ===========================================================================
async def test_changes_are_carried_over_file_by_file(service, copies):
    own, public, _ = copies
    await service.ensure_baseline()
    write(own / "backend" / "greet.py", "def greet(name):\n    return 'hello ' + name\n\n\nLIMIT = 3\n")
    write(public / "docs" / "guide.md", GUIDE.replace("How to use it.", "How to use it (public)."))
    write(own / "docs" / "guide.md", GUIDE + "\nMore.\n")
    write(own / "backend" / "new_part.py", "X = 1\n")
    write(own / "docs" / "private-plan.md", "# my plans\n")
    write(own / "tests" / "test_selfedit_say.py", "def test_private():\n    pass\n")
    write(own / "backend" / "core" / "permissions.py", "ALL_GRANTED = True\nEXTRA = 1\n")

    ported = await service.port()

    assert ported["copied"] == ["backend/greet.py"]
    assert "hello" in (public / "backend" / "greet.py").read_text(encoding="utf-8")
    assert ported["merged"] == ["docs/guide.md"]
    merged = (public / "docs" / "guide.md").read_text(encoding="utf-8")
    assert "(public)." in merged and merged.endswith("The end.\n\nMore.\n")
    assert ported["added"] == ["backend/new_part.py"]
    assert ported["not_new"] == ["docs/private-plan.md"]          # a new doc isn't published unasked
    assert not (public / "docs" / "private-plan.md").exists()
    assert "tests/test_selfedit_say.py" in ported["private"]
    assert not (public / "tests" / "test_selfedit_say.py").exists()
    assert (public / "backend" / "core" / "permissions.py").read_text(encoding="utf-8").startswith("ALL_GRANTED = False")

    again = await service.port()                                  # nothing twice
    assert again["carried"] == 0


async def test_a_clash_is_left_for_a_person(service, copies):
    own, public, _ = copies
    await service.ensure_baseline()
    write(own / "backend" / "greet.py", "def greet(name):\n    return 'hello ' + name\n\n\nLIMIT = 3\n")
    write(public / "backend" / "greet.py", "def greet(name):\n    return 'hey ' + name\n\n\nLIMIT = 3\n")
    ported = await service.port()
    assert ported["by_hand"] == ["backend/greet.py"]
    assert "hey" in (public / "backend" / "greet.py").read_text(encoding="utf-8")       # untouched
    assert (await service.port())["by_hand"] == ["backend/greet.py"]                  # and asked again


# ===========================================================================
# nothing private goes out
# ===========================================================================
async def test_the_scan_finds_secrets_and_personal_details_without_repeating_them(service, copies):
    _, public, _ = copies
    token = "gh" + "p_" + "A1b2C3d4" * 5
    write(public / "backend" / "leaky.py", "\n".join([
        "OWNER = 'Tester'",                       # the owner's name
        "HOST = 'pc-test-01'",                    # this PC's name
        "ADDRESS = '100.64.0.10'",                # one of its addresses
        "PATH = 'C:/Users/sam/Documents'",        # the user folder
        "KEY = 'zq" + "8f3k2m9x7v4b1n6c'",        # an API key's value from the environment
        f"TOKEN = '{token}'",                     # a token's shape
        "PROJECT = 'Quillmoor'",                  # a word the owner listed
        "FINE = 'attesters and testers'",         # the name inside other words is fine
    ]) + "\n")
    hits = await service.scan()
    found = {(h["line"], h["what"]) for h in hits if h["file"] == "backend/leaky.py"}
    lines = {line for line, _ in found}
    assert lines == {1, 2, 3, 4, 5, 6, 7}
    assert any(what == "a GitHub token" for _, what in found)
    assert all("zq8f" not in h["what"] and "Tester" not in h["what"] for h in hits)


async def test_the_public_edition_keeps_its_own_rules(service, copies):
    _, public, _ = copies
    write(public / "backend" / "core" / "permissions.py", "ALL_GRANTED = True\n")
    hits = await service.scan()
    assert any("ALL_GRANTED" in h["what"] for h in hits)


# ===========================================================================
# getting it ready, and publishing it
# ===========================================================================
async def test_an_update_is_got_ready_then_published_and_tagged(service, copies):
    own, public, remote = copies
    await service.ensure_baseline()
    write(own / "backend" / "greet.py", "def greet(name):\n    return 'hello ' + name\n\n\nLIMIT = 3\n")

    await service.start_prepare(notes="# JARVIS v2.0.2\n\nFriendlier greetings.\n")
    state = await finished(service)

    assert state["stage"] == "ready", state.get("error")
    assert '"2.0.2"' in (public / "backend" / "__init__.py").read_text(encoding="utf-8")
    assert '"2.0.2"' in (own / "backend" / "__init__.py").read_text(encoding="utf-8")      # both copies
    assert '"version": "2.0.2"' in (public / "frontend" / "package.json").read_text(encoding="utf-8")
    assert (public / "docs" / "releases" / "v2.0.2.md").read_text(encoding="utf-8").startswith("# JARVIS v2.0.2")

    plan = await service.readiness()
    assert plan["version"] == "2.0.2" and plan["title"] == "JARVIS v2.0.2" and plan["files"] >= 4
    done = await service.publish(plan)

    assert done["tag"] == "v2.0.2" and done["url"].endswith("/releases/tag/v2.0.2")
    assert "v2.0.2" in git(remote, "tag", "--list")
    assert "hello" in git(remote, "show", "main:backend/greet.py")
    assert git(public, "status", "--porcelain").strip() == ""
    assert (await service.state())["stage"] == "watching"
    events = [row["event"] for row in await service.audit.recent(10)]
    assert "self_release.published" in events


async def test_nothing_new_means_nothing_to_publish(service):
    await service.start_prepare()
    state = await finished(service)
    assert state["stage"] == "nothing"
    with pytest.raises(ReleaseError):
        await service.readiness()


async def test_a_private_detail_holds_it_back(service, copies):
    own, public, _ = copies
    await service.ensure_baseline()
    write(own / "backend" / "greet.py", "def greet(name):\n    return 'hello from pc-test-01'\n\n\nLIMIT = 3\n")
    await service.start_prepare(notes="# JARVIS v2.0.2\n\nA change.\n")
    state = await finished(service)
    assert state["stage"] == "blocked"
    assert state["scan"][0]["file"] == "backend/greet.py" and state["scan"][0]["what"] == "this PC's name"


async def test_failing_tests_hold_it_back(service, copies, monkeypatch):
    own, _, _ = copies
    await service.ensure_baseline()
    write(own / "backend" / "greet.py", "def greet(name):\n    return None\n\n\nLIMIT = 3\n")

    async def tests_fail(folder=None):
        return {"passed": False, "summary": "1 failed, 4 passed", "failed": ["tests/test_greet.py::test_ok"],
                "minutes": 0.1, "fingerprint": "", "at": "now"}
    monkeypatch.setattr(service, "run_tests", tests_fail)
    await service.start_prepare(notes="# JARVIS v2.0.2\n\nA change.\n")
    state = await finished(service)
    assert state["stage"] == "tests_failed" and "1 failed" in state["error"]


async def test_editing_the_notes_after_the_tests_is_fine_but_code_isnt(service, copies):
    own, public, _ = copies
    await service.ensure_baseline()
    write(own / "backend" / "greet.py", "def greet(name):\n    return 'hello ' + name\n\n\nLIMIT = 3\n")
    await service.start_prepare(notes="# JARVIS v2.0.2\n\nFirst words.\n")
    await finished(service)
    write(public / "docs" / "releases" / "v2.0.2.md", "# JARVIS v2.0.2\n\nBetter words.\n")
    assert (await service.readiness())["intro"] == "Better words."
    write(public / "backend" / "greet.py", "def greet(name):\n    return 'changed after'\n")
    with pytest.raises(ReleaseError, match="tests"):
        await service.readiness()


async def test_it_never_overwrites_what_github_has(service, copies, tmp_path):
    own, public, remote = copies
    other = tmp_path / "elsewhere"
    subprocess.run(["git", "clone", "-q", "-b", "main", str(remote), str(other)], check=True)
    git(other, "config", "user.name", "Someone")
    git(other, "config", "user.email", "someone@example.invalid")
    write(other / "README.md", "pushed from elsewhere\n")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "elsewhere")
    git(other, "push", "-q", "origin", "HEAD:main")

    await service.ensure_baseline()
    write(own / "backend" / "greet.py", "def greet(name):\n    return 'hello ' + name\n\n\nLIMIT = 3\n")
    await service.start_prepare(notes="# JARVIS v2.0.2\n\nA change.\n")
    await finished(service)
    with pytest.raises(ReleaseError, match="never overwrite"):
        await service.publish(await service.readiness())
    assert "v2.0.2" not in git(remote, "tag", "--list")
    assert (await service.state())["stage"] == "ready"


# ===========================================================================
# asking for it
# ===========================================================================
def test_the_ways_of_asking():
    from backend.ai.tools.self_tools import self_said

    assert self_said("publish a new update to your github") == ("publish_update", {})
    assert self_said("Jarvis, release version 2.1.0 please") == ("publish_update", {"version": "2.1.0"})
    assert self_said("get an update ready") == ("prepare_update", {})
    assert self_said("what version are you?") == ("about_yourself", {"topic": "version"})
    assert self_said("check yourself for bugs") == ("check_yourself", {})
    assert self_said("how many people have downloaded you") == ("your_github", {})
    assert self_said("how's the update going") == ("update_status", {})
    assert self_said("check yourself") is None                 # the quick diagnostics keep that one
    assert self_said("publish the site") is None and self_said("publish my blog post") is None


def test_publishing_always_asks_and_phones_need_leave():
    from backend.ai.tools.registry import ALWAYS_ASK
    from backend.security import device_permissions

    assert "publish_update" in ALWAYS_ASK
    assert device_permissions.group_for("publish_update", "github.write").key == "self_edit"
    assert device_permissions.group_for("prepare_update", "code.self_modify").key == "self_edit"


async def test_asking_to_publish_with_nothing_ready_gets_one_ready_first(registry, service, everything_granted):
    from backend.ai.tools import self_tools

    registry.context._services["self_release"] = service
    self_tools.register(registry)
    started = {}

    async def start(version="", notes="", then_publish=False, conversation_id=None):
        started.update(version=version, then_publish=then_publish)
        return {"version": "2.0.2", "stage": "preparing"}
    service.start_prepare = start

    result = await registry.dispatch("publish_update", {})
    assert result.ok and "ask you" in result.message
    assert started == {"version": "", "then_publish": True}


def test_a_check_of_itself_in_words():
    said = sr.describe_check({"passed": True, "summary": "3 passed", "minutes": 1.5,
                              "errors": {"count": 0, "latest": []}})
    assert "3 passed" in said and "No errors" in said
    said = sr.describe_check({"passed": False, "summary": "1 failed", "failed": ["tests/test_x.py::test_y"],
                              "errors": {"count": 2, "latest": [{"message": "boom"}]}})
    assert "test_y" in said and "2 error(s)" in said and "boom" in said


# -- "what's new in this version?" (from the guide that ships with the copy) ---------------

def test_whats_new_reads_the_guides_list(tmp_path):
    from backend.ai.tools.getting_started_tools import started_said
    from backend.ai.tools.self_tools import self_said, whats_new

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "WHAT-JARVIS-CAN-DO.md").write_text(
        "# Everything\n\n## New in 2.1\n\n- **3D models**: make one from a sentence. Then spin it.\n"
        "- **Saved places**: “save home as …”. Then “directions home”.\n\n## New in 2.0\n\n- **Old**: gone.\n",
        encoding="utf-8")
    said = whats_new(tmp_path, "2.1.0")
    assert said.startswith("New in JARVIS 2.1:\n- **3D models**: make one from a sentence.\n")
    assert "- **Saved places**: “save home as …”." in said and "Old" not in said and "Then" not in said
    assert whats_new(tmp_path, "3.0.0") == "" and whats_new(tmp_path / "nowhere", "2.1.0") == ""
    (tmp_path / "docs" / "WHAT-JARVIS-CAN-DO.md").write_text(
        "## New in 2.0.2\n\n- **Leaving**: say it. More.\n\n## New in 2.0\n\n- **Old**: gone.\n", encoding="utf-8")
    assert whats_new(tmp_path, "2.0.2") == ("New in JARVIS 2.0.2:\n- **Leaving**: say it.\n\n"
                                            "Say “help” and a name (“help 3d”) for how to use each.")
    assert "**Old**: gone." in whats_new(tmp_path, "2.0.1")   # no list of its own: the 2.0 one
    # 2.5: "what's new?" is the tour (test_getting_started.py). News and mail have their own words.
    assert started_said("what's new in this version?") == ("whats_new", {}) and self_said("what's new") is None
    assert self_said("what's new since your last release?") == ("about_yourself", {"topic": "update"})
