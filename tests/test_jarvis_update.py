"""2.1 item 25: a downloaded JARVIS updates itself from inside the app, without touching the owner's data."""
from __future__ import annotations

import asyncio
import hashlib
import json
import zipfile
from pathlib import Path, PurePosixPath

import pytest

from backend.ai.tools.jarvis_update_tools import update_said
from backend.services import jarvis_update as ju

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    """Run one coroutine on a loop of its own (asyncio.run would leave no current loop for later tests)."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _apply_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("apply_update_t", str(ROOT / "scripts" / "apply_update.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value):
        self.values[key] = value


class _Notes:
    def __init__(self):
        self.sent = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        self.sent.append({"title": title, "body": body, "priority": priority, "source": source})
        return {}


def _release(version="2.0.6", digest="", size=0):
    tag = f"v{version}"
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "## New\n- Spotify by name\n- Recovery code",
            "html_url": f"https://github.com/{ju.REPO}/releases/tag/{tag}", "published_at": "2026-12-20T10:00:00Z",
            "assets": [{"name": f"JARVIS-{tag}-windows.zip", "size": size, "digest": digest,
                        "browser_download_url": f"{ju.DOWNLOADS}{tag}/JARVIS-{tag}-windows.zip"}]}


def _make_zip(path: Path, version="2.0.6", top=None, extra=None):
    top = top or f"JARVIS-v{version}-windows"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{top}/backend/__init__.py", f'"""x"""\n__version__ = "{version}"\n')
        archive.writestr(f"{top}/start.bat", "@echo off\r\n")
        archive.writestr(f"{top}/start.py", "print('new')\n")
        archive.writestr(f"{top}/requirements.txt", "fastapi\n")
        archive.writestr(f"{top}/scripts/apply_update.py", "# new helper\n")
        archive.writestr(f"{top}/data/.gitkeep", "")
        archive.writestr(f"{top}/release.json", json.dumps({"version": version}))
        for name, text in (extra or {}).items():
            archive.writestr(f"{top}/{name}", text)
    return path


def _install(tmp_path: Path, version="2.0.5", downloaded=True) -> Path:
    root = tmp_path / "JARVIS"
    (root / "backend").mkdir(parents=True)
    (root / "backend" / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (root / "start.py").write_text("print('old')\n", encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "jarvis.db").write_bytes(b"MY CONVERSATIONS")
    (root / ".env").write_text("ANTHROPIC_API_KEY=mine\n", encoding="utf-8")
    (root / "backups").mkdir()
    (root / "backups" / "jarvis-1.db").write_bytes(b"old copy")
    (root / ".venv").mkdir()
    (root / ".venv" / "python.exe").write_bytes(b"venv")
    (root / "my-notes.txt").write_text("the owner's own file", encoding="utf-8")
    if downloaded:
        (root / "release.json").write_text(json.dumps({"version": version, "repo": ju.REPO}), encoding="utf-8")
    return root


# -- what's said -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, tool", [
    ("update JARVIS", "update_jarvis"),
    ("Jarvis, update yourself please", "update_jarvis"),
    ("install the new version of jarvis", "update_jarvis"),
    ("update yourself to the latest version", "update_jarvis"),
    ("is there a new version of JARVIS?", "check_jarvis_update"),
    ("is there a newer version of you out", "check_jarvis_update"),
    ("are you up to date?", "check_jarvis_update"),
    ("check for jarvis updates", "check_jarvis_update"),
    ("stop telling me about new versions", "jarvis_update_alerts"),
    ("tell me when a new version of jarvis is out", "jarvis_update_alerts"),
])
def test_what_is_said_reaches_the_update_tools(said, tool):
    found = update_said(said)
    assert found is not None and found[0] == tool, said


@pytest.mark.parametrize("said", ["update chrome", "publish an update", "check for updates", "any updates?",
                                  "update my calendar", "how's the update going", "update everything"])
def test_other_updates_are_left_alone(said):
    assert update_said(said) is None, said


def test_the_alerts_switch_both_ways():
    assert update_said("stop telling me about new versions") == ("jarvis_update_alerts", {"on": False})
    assert update_said("turn on jarvis update alerts") == ("jarvis_update_alerts", {"on": True})


# -- reading GitHub's release ---------------------------------------------------------------------------
def test_versions_compare_as_numbers():
    assert ju.is_newer("2.0.10", "2.0.9") and ju.is_newer("v2.1.0", "2.0.5")
    assert not ju.is_newer("2.0.5", "2.0.5") and not ju.is_newer("2.0.4", "2.0.5") and not ju.is_newer("junk", "2.0.5")


def test_the_release_is_read_and_only_jarvis_own_download_is_trusted():
    summary = ju.summarise(_release(digest="sha256:" + "ab" * 32, size=1234))
    assert summary["version"] == "2.0.6" and summary["sha256"] == "ab" * 32 and summary["size"] == 1234
    elsewhere = _release()
    elsewhere["assets"][0]["browser_download_url"] = "https://example.com/JARVIS-v2.0.6-windows.zip"
    assert ju.summarise(elsewhere) is None
    assert ju.summarise({**_release(), "prerelease": True}) is None
    assert ju.summarise({**_release(), "assets": []}) is None


def test_only_a_downloaded_copy_says_it_can_update_itself(tmp_path):
    assert ju.from_download(_install(tmp_path / "a")) is not None
    git_copy = _install(tmp_path / "b", downloaded=False)
    assert ju.from_download(git_copy) is None
    service = ju.JarvisUpdate(git_copy, _Store(), current="2.0.5")
    assert "wasn't installed from the download" in service.can_install()


# -- unpacking safely --------------------------------------------------------------------------------------
def test_a_good_download_unpacks(tmp_path):
    folder = ju.safe_unpack(_make_zip(tmp_path / "ok.zip"), tmp_path / "out")
    assert ju.version_in(folder) == "2.0.6"


def test_a_download_with_a_path_outside_the_folder_is_refused(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("JARVIS/backend/__init__.py", '__version__ = "2.0.6"\n')
        archive.writestr("JARVIS/../../evil.py", "x")
    with pytest.raises(ju.UpdateError, match="outside"):
        ju.safe_unpack(bad, tmp_path / "out")
    assert not (tmp_path / "evil.py").exists()


def test_a_download_that_isnt_jarvis_is_refused(tmp_path):
    other = tmp_path / "other.zip"
    with zipfile.ZipFile(other, "w") as archive:
        archive.writestr("Something/readme.txt", "hi")
    with pytest.raises(ju.UpdateError, match="missing"):
        ju.safe_unpack(other, tmp_path / "out")
    two = tmp_path / "two.zip"
    with zipfile.ZipFile(two, "w") as archive:
        archive.writestr("A/x.txt", "1")
        archive.writestr("B/y.txt", "2")
    with pytest.raises(ju.UpdateError, match="laid out"):
        ju.safe_unpack(two, tmp_path / "out2")


# -- putting it in place ------------------------------------------------------------------------------------
def test_putting_it_in_place_never_touches_the_owners_things(tmp_path):
    apply_update = _apply_module()
    root = _install(tmp_path)
    stage = ju.safe_unpack(_make_zip(tmp_path / "u.zip", extra={".env": "STOLEN=1", "data/jarvis.db": "EMPTY",
                                                                 "backups/x.db": "x", ".venv/python.exe": "x"}),
                           root / ".update" / "stage-2.0.6")
    (root / ".update" / "pending.json").write_text(json.dumps(
        {"version": "2.0.6", "from": "2.0.5", "stage": stage.relative_to(root / ".update").as_posix()}))
    result = apply_update.apply_pending(root, log=lambda line: None)
    assert result["ok"] and result["version"] == "2.0.6"
    assert ju.version_in(root) == "2.0.6" and (root / "start.py").read_text() == "print('new')\n"
    assert (root / "data" / "jarvis.db").read_bytes() == b"MY CONVERSATIONS"
    assert (root / ".env").read_text() == "ANTHROPIC_API_KEY=mine\n"
    assert (root / "backups" / "jarvis-1.db").read_bytes() == b"old copy" and not (root / "backups" / "x.db").exists()
    assert (root / ".venv" / "python.exe").read_bytes() == b"venv"
    assert (root / "my-notes.txt").read_text() == "the owner's own file"
    previous = root / ".update" / "previous-2.0.5"
    assert (previous / "start.py").read_text() == "print('old')\n"
    assert json.loads((root / ".update" / "result.json").read_text())["ok"] is True
    assert not (root / ".update" / "pending.json").exists() and not stage.exists()


def test_a_copy_that_fails_part_way_is_put_back(tmp_path):
    apply_update = _apply_module()
    root = _install(tmp_path)
    stage = tmp_path / "stage"
    (stage / "backend").mkdir(parents=True)
    (stage / "backend" / "__init__.py").write_text('__version__ = "2.0.6"\n')
    (stage / "start.py").write_text("print('new')\n")
    (stage / "zz" / "inner").mkdir(parents=True)
    (stage / "zz" / "inner" / "file.py").write_text("x")
    (root / "zz").write_text("a file where the update wants a folder")       # makes the copy fail at the end
    result = apply_update.apply(root, stage, root / ".update" / "previous-2.0.5")
    assert result["ok"] is False and result["undone"] >= 2
    assert ju.version_in(root) == "2.0.5" and (root / "start.py").read_text() == "print('old')\n"


# -- 2.1.1: files the new version dropped are moved aside, not left behind -------------------------------------
def _pending(root, stage):
    (root / ".update" / "pending.json").write_text(json.dumps(
        {"version": "2.0.6", "from": "2.0.5", "stage": stage.relative_to(root / ".update").as_posix()}))


def test_files_the_new_version_dropped_are_moved_aside(tmp_path):
    apply_update = _apply_module()
    root = _install(tmp_path)
    (root / "backend" / "old_module.py").write_text("old code")
    (root / "scripts" / "gone").mkdir(parents=True)
    (root / "scripts" / "gone" / "helper.py").write_text("old helper")
    (root / "release-files.txt").write_text("\n".join([
        "backend/__init__.py", "start.py", "START.PY", "backend/old_module.py", "scripts/gone/helper.py",
        "data/jarvis.db", ".env", "backups/jarvis-1.db", "../outside.txt", "release.json"]) + "\n")
    (tmp_path / "outside.txt").write_text("not JARVIS's")
    stage = ju.safe_unpack(_make_zip(tmp_path / "u.zip", extra={"release-files.txt": "backend/__init__.py\nstart.py\n"}),
                           root / ".update" / "stage-2.0.6")
    _pending(root, stage)
    result = apply_update.apply_pending(root, log=lambda line: None)
    assert result["ok"] and result["removed"] == 2
    previous = root / ".update" / "previous-2.0.5"
    assert (previous / "backend" / "old_module.py").read_text() == "old code"
    assert (previous / "scripts" / "gone" / "helper.py").read_text() == "old helper"
    assert not (root / "backend" / "old_module.py").exists() and not (root / "scripts" / "gone").exists()
    assert (root / "start.py").read_text() == "print('new')\n", "a file the new version has stays, in any spelling"
    assert (root / "data" / "jarvis.db").read_bytes() == b"MY CONVERSATIONS" and (root / ".env").exists()
    assert (root / "backups" / "jarvis-1.db").exists() and (tmp_path / "outside.txt").exists()
    assert (root / "my-notes.txt").read_text() == "the owner's own file", "not on the list: the owner's"
    assert "start.py" in json.loads((root / ".update" / "files.json").read_text())


def test_with_no_list_of_the_old_versions_files_nothing_is_removed(tmp_path):
    apply_update = _apply_module()
    root = _install(tmp_path)
    (root / "backend" / "old_module.py").write_text("old code")
    stage = ju.safe_unpack(_make_zip(tmp_path / "u.zip"), root / ".update" / "stage-2.0.6")
    _pending(root, stage)
    result = apply_update.apply_pending(root, log=lambda line: None)
    assert result["ok"] and result["removed"] == 0 and (root / "backend" / "old_module.py").exists()
    # the next update knows: the list the last one wrote
    assert apply_update.release_files(root) is not None
    assert PurePosixPath("start.py") in apply_update.release_files(root)


def test_a_move_that_fails_puts_everything_back(tmp_path):
    apply_update = _apply_module()
    root = _install(tmp_path)
    (root / "backend" / "old_module.py").write_text("old code")
    (root / "zzz").mkdir()
    (root / "zzz" / "late.py").write_text("late")
    (root / "release-files.txt").write_text("backend/old_module.py\nzzz/late.py\n")
    stage = ju.safe_unpack(_make_zip(tmp_path / "u.zip"), root / ".update" / "stage-2.0.6")
    previous = root / ".update" / "previous-2.0.5"
    previous.mkdir(parents=True)
    (previous / "zzz").write_text("a file where a folder is needed")        # the second move fails
    result = apply_update.apply(root, stage, previous)
    assert result["ok"] is False
    assert (root / "backend" / "old_module.py").read_text() == "old code" and (root / "zzz" / "late.py").exists()
    assert ju.version_in(root) == "2.0.5" and (root / "start.py").read_text() == "print('old')\n"


def test_the_next_start_says_what_was_moved_aside(tmp_path):
    root = _install(tmp_path)
    (root / ".update").mkdir()
    notes = _Notes()
    service = ju.JarvisUpdate(root, _Store(), notifications=notes, current="2.0.6")
    (root / ".update" / "result.json").write_text(json.dumps(
        {"ok": True, "version": "2.0.6", "from": "2.0.5", "removed": 3, "previous": "previous-2.0.5"}))
    _run(service.after_start())
    assert "3 files the old version had and this one doesn't were moved to .update/previous-2.0.5" in notes.sent[0]["body"]


def test_each_release_lists_its_own_files():
    workflow = ROOT / ".github" / "workflows" / "release.yml"
    if not workflow.exists():
        pytest.skip("this copy has no release workflow")
    before_zip = workflow.read_text(encoding="utf-8").split("zip -qr9", 1)[0]
    assert "release-files.txt" in before_zip and before_zip.index("release.json") < before_zip.index("release-files.txt")


# -- 2.1.1: undoing the last update ---------------------------------------------------------------------------
def test_the_last_update_can_be_undone(tmp_path):
    apply_update = _apply_module()
    root = _install(tmp_path)
    (root / "backend" / "old_module.py").write_text("old code")
    (root / "release-files.txt").write_text("backend/__init__.py\nstart.py\nbackend/old_module.py\nrelease.json\n")
    stage = ju.safe_unpack(_make_zip(tmp_path / "u.zip", extra={"backend/new_module.py": "new code"}),
                           root / ".update" / "stage-2.0.6")
    _pending(root, stage)
    assert apply_update.apply_pending(root, log=lambda line: None)["ok"]
    assert ju.version_in(root) == "2.0.6" and not (root / "backend" / "old_module.py").exists()

    stopped = []
    service = ju.JarvisUpdate(root, _Store(), current="2.0.6", stop=lambda: stopped.append(True),
                              supervised=lambda: True)
    assert service.can_undo() == "" and service.last_update()["from"] == "2.0.5"
    undone = _run(service.undo())
    assert undone["version"] == "2.0.5" and stopped == [True]
    assert ju.version_in(root) == "2.0.6", "nothing changes while JARVIS is running"

    result = apply_update.apply_pending(root, log=lambda line: None)        # the next start
    assert result["ok"] and result["undo"] and result["version"] == "2.0.5"
    assert ju.version_in(root) == "2.0.5" and (root / "start.py").read_text() == "print('old')\n"
    assert (root / "backend" / "old_module.py").read_text() == "old code", "the file the update dropped is back"
    assert not (root / "backend" / "new_module.py").exists(), "the file the update added is moved aside"
    assert (root / ".update" / "undone-2.0.6" / "backend" / "new_module.py").read_text() == "new code"
    assert (root / "data" / "jarvis.db").read_bytes() == b"MY CONVERSATIONS"
    assert (root / ".env").read_text() == "ANTHROPIC_API_KEY=mine\n"
    assert (root / "my-notes.txt").read_text() == "the owner's own file"

    notes = _Notes()
    back = ju.JarvisUpdate(root, _Store(), notifications=notes, current="2.0.5")
    _run(back.after_start())
    assert notes.sent[0]["title"] == "Back to JARVIS 2.0.5" and "2.0.6 update was undone" in notes.sent[0]["body"]
    assert back.last_update() is None and "no update to undo" in back.can_undo(), "undone once, not twice"


def test_nothing_to_undo_says_so(tmp_path):
    service = ju.JarvisUpdate(_install(tmp_path), _Store(), current="2.0.5")
    assert "no update to undo" in service.can_undo()
    with pytest.raises(ju.UpdateError, match="no update to undo"):
        _run(service.undo())
    git_copy = ju.JarvisUpdate(_install(tmp_path / "git", downloaded=False), _Store(), current="2.0.5")
    assert "git" in git_copy.can_undo()


def test_an_update_put_in_by_an_older_helper_can_be_undone_too(tmp_path):
    root = _install(tmp_path, version="2.0.6")
    previous = root / ".update" / "previous-2.0.5"
    (previous / "backend").mkdir(parents=True)
    (previous / "backend" / "__init__.py").write_text('__version__ = "2.0.5"\n')
    (root / ".update" / "result.json").write_text(json.dumps(
        {"ok": True, "version": "2.0.6", "from": "2.0.5", "previous": "previous-2.0.5"}))
    service = ju.JarvisUpdate(root, _Store(), current="2.0.6")
    _run(service.after_start())
    assert service.last_update()["from"] == "2.0.5" and service.can_undo() == ""


def test_undoing_always_asks_first_and_says_what_is_kept():
    from backend.ai.tools import registry as reg
    from backend.ai.tools import jarvis_update_tools
    from backend.core.permissions import Risk

    assert "undo_jarvis_update" in reg.ALWAYS_ASK
    registry = reg.ToolRegistry(reg.ToolContext())
    jarvis_update_tools.register(registry)
    tool = registry.get("undo_jarvis_update")
    assert tool.risk == Risk.HIGH and tool.prepare is not None
    summary = tool.confirm_summary({"current": "2.0.6", "version": "2.0.5", "files": 12,
                                    "kept": ".update/previous-2.0.5"})
    assert "2.0.6 back to 2.0.5" in summary and "12 files" in summary and "aren't touched" in summary


def test_the_panel_offers_undo_only_when_there_is_one():
    panel = (ROOT / "frontend" / "src" / "components" / "panels" / "SelfPanel.tsx").read_text(encoding="utf-8")
    assert "{state.undo && (" in panel and "/self/jarvis-update/undo" in panel


def test_the_launchers_put_a_waiting_update_in_before_jarvis_starts():
    start = (ROOT / "start.py").read_text(encoding="utf-8")
    assert "apply_waiting_update()" in start.split("def main()", 1)[1].split("start_backend()", 1)[0]
    autostart = (ROOT / "scripts" / "autostart.py").read_text(encoding="utf-8")
    loop = autostart.split("    while True:\n", 1)[1]
    assert loop.index("apply_update.apply_and_install") < loop.index("spawn_backend")


# -- the running JARVIS ---------------------------------------------------------------------------------------
def test_told_once_when_a_new_version_is_out(tmp_path):
    notes, store = _Notes(), _Store()

    async def fetch(url):
        assert url == ju.LATEST
        return _release()

    service = ju.JarvisUpdate(_install(tmp_path), store, notifications=notes, current="2.0.5", fetch=fetch)
    assert _run(service.tell_if_new())["version"] == "2.0.6"
    assert _run(service.tell_if_new()) is None                        # once per version
    assert len(notes.sent) == 1 and "update JARVIS" in notes.sent[0]["body"]
    assert "stay as they are" in notes.sent[0]["body"]


def test_not_told_when_switched_off_or_not_a_download(tmp_path):
    async def fetch(url):
        return _release()

    notes = _Notes()
    off = ju.JarvisUpdate(_install(tmp_path / "a"), _Store(), notifications=notes, current="2.0.5", fetch=fetch)
    _run(off.set_tell_me(False))
    assert _run(off.tell_if_new()) is None
    git_copy = ju.JarvisUpdate(_install(tmp_path / "b", downloaded=False), _Store(), notifications=notes,
                               current="2.0.5", fetch=fetch)
    assert _run(git_copy.tell_if_new()) is None and notes.sent == []


def _service_with(tmp_path, zip_path, digest=None, stopped=None, launched=None, supervised=True):
    data = zip_path.read_bytes()
    if digest is None:                                  # GitHub's checksum for it, as GitHub gives it
        digest = "sha256:" + hashlib.sha256(data).hexdigest()

    async def fetch(url):
        return _release(digest=digest, size=len(data))

    async def download(url, target, limit):
        assert url.startswith(ju.DOWNLOADS) and limit >= len(data)
        target.write_bytes(data)

    root = _install(tmp_path)
    return root, ju.JarvisUpdate(root, _Store(), current="2.0.5", fetch=fetch, download=download,
                                 stop=lambda: stopped.append(True) if stopped is not None else None,
                                 supervised=lambda: supervised,
                                 launch=lambda command, cwd: launched.append((command, cwd)) if launched is not None else None)


def test_update_jarvis_gets_it_ready_then_restarts(tmp_path):
    zip_path = _make_zip(tmp_path / "rel.zip")
    digest = "sha256:" + hashlib.sha256(zip_path.read_bytes()).hexdigest()
    stopped = []
    root, service = _service_with(tmp_path, zip_path, digest=digest, stopped=stopped)
    result = _run(service.install())
    assert result["version"] == "2.0.6" and result["checked"] and stopped == [True]
    pending = json.loads((root / ".update" / "pending.json").read_text())
    assert pending["version"] == "2.0.6" and pending["from"] == "2.0.5"
    assert ju.version_in(root) == "2.0.5", "nothing is replaced while JARVIS is running"


def test_without_the_supervisor_a_helper_waits_for_jarvis_then_restarts_it(tmp_path):
    zip_path = _make_zip(tmp_path / "rel.zip")
    launched, stopped = [], []
    root, service = _service_with(tmp_path, zip_path, stopped=stopped, launched=launched, supervised=False)
    _run(service.install())
    command, cwd = launched[0]
    assert command[1].endswith("apply_update.py") and "--relaunch" in command and "--wait" in command
    assert cwd == str(root) and stopped == [True]


def test_a_download_that_fails_its_checksum_changes_nothing(tmp_path):
    zip_path = _make_zip(tmp_path / "rel.zip")
    stopped = []
    root, service = _service_with(tmp_path, zip_path, digest="sha256:" + "00" * 32, stopped=stopped)
    with pytest.raises(ju.UpdateError, match="checksum"):
        _run(service.install())
    assert stopped == [] and not (root / ".update" / "pending.json").exists()


def test_a_release_with_no_checksum_is_refused_before_downloading(tmp_path):
    zip_path = _make_zip(tmp_path / "rel.zip")
    stopped, fetched = [], []
    root, service = _service_with(tmp_path, zip_path, digest="", stopped=stopped)
    service._download = lambda url, target, limit: fetched.append(url)
    with pytest.raises(ju.UpdateError, match="no checksum") as caught:
        _run(service.install())
    assert "won't be installed" in str(caught.value) and "download it by hand" in str(caught.value)
    assert fetched == [] and stopped == [] and not (root / ".update" / "pending.json").exists()
    assert ju.version_in(root) == "2.0.5"


def test_with_no_checksum_jarvis_says_so_and_never_asks_to_install(tmp_path, monkeypatch):
    from backend.ai.tools import registry as reg
    from backend.ai.tools import jarvis_update_tools

    zip_path = _make_zip(tmp_path / "rel.zip")
    _root, service = _service_with(tmp_path, zip_path, digest="")
    registry = reg.ToolRegistry(reg.ToolContext())
    jarvis_update_tools.register(registry)
    monkeypatch.setattr(jarvis_update_tools, "_service", lambda ctx: service)
    ready = _run(registry.get("update_jarvis").prepare(None, {}))
    told = _run(registry.dispatch("check_jarvis_update", {}))
    assert not ready.ok and "no checksum" in ready.message, "no card to say yes to"
    assert "no checksum" in told.message and "update JARVIS" not in told.message
    summary = registry.get("update_jarvis").confirm_summary({"current": "2.0.5", "version": "2.0.6", "checked": False})
    assert "GitHub gave no checksum" not in summary and "stops if there isn't one" in summary


def test_a_download_claiming_another_version_is_refused(tmp_path):
    zip_path = _make_zip(tmp_path / "rel.zip", version="2.0.7", top="JARVIS-v2.0.6-windows")
    stopped = []
    _root, service = _service_with(tmp_path, zip_path, stopped=stopped)
    with pytest.raises(ju.UpdateError, match="2.0.7"):
        _run(service.install())
    assert stopped == []


def test_nothing_to_do_when_already_newest(tmp_path):
    async def fetch(url):
        return _release(version="2.0.5")

    service = ju.JarvisUpdate(_install(tmp_path), _Store(), current="2.0.5", fetch=fetch)
    with pytest.raises(ju.UpdateError, match="newest"):
        _run(service.install())


def test_the_next_start_says_what_the_update_did(tmp_path):
    root = _install(tmp_path)
    (root / ".update").mkdir()
    notes = _Notes()
    service = ju.JarvisUpdate(root, _Store(), notifications=notes, current="2.0.6")
    (root / ".update" / "result.json").write_text(json.dumps({"ok": True, "version": "2.0.6", "from": "2.0.5"}))
    _run(service.after_start())
    (root / ".update" / "result.json").write_text(json.dumps({"ok": False, "error": "disk full", "version": "2.0.7"}))
    _run(service.after_start())
    assert notes.sent[0]["title"] == "Updated to JARVIS 2.0.6"
    assert "didn't go in" in notes.sent[1]["title"] and "disk full" in notes.sent[1]["body"]
    assert not (root / ".update" / "result.json").exists()


def test_updating_always_asks_first_and_says_what_is_kept():
    from backend.ai.tools import registry as reg
    from backend.ai.tools import jarvis_update_tools
    from backend.core.permissions import Risk

    assert "update_jarvis" in reg.ALWAYS_ASK
    registry = reg.ToolRegistry(reg.ToolContext())
    jarvis_update_tools.register(registry)
    tool = registry.get("update_jarvis")
    assert tool.risk == Risk.HIGH and tool.prepare is not None
    summary = tool.confirm_summary({"current": "2.0.5", "version": "2.0.6", "size": 50 * 1024 * 1024, "checked": True})
    assert "2.0.5" in summary and "2.0.6" in summary and "50 MB" in summary
    assert "aren't touched" in summary and "checksum" in summary


def test_the_release_download_is_marked_as_one():
    workflow = ROOT / ".github" / "workflows" / "release.yml"
    if not workflow.exists():
        pytest.skip("this copy has no release workflow")
    text = workflow.read_text(encoding="utf-8")
    assert "release.json" in text.split("zip -qr9", 1)[0]


def test_kept_paths():
    apply_update = _apply_module()
    for path in ("data/jarvis.db", ".env", ".env.backup", "backups/a.db", ".venv/x", "frontend/node_modules/x/y.js",
                 ".update/stage/x", "backend/__pycache__/a.pyc"):
        assert apply_update.kept(PurePosixPath(path)), path
    for path in ("backend/app.py", "frontend/dist/index.html", "scripts/install.py", "start.bat", "release.json"):
        assert not apply_update.kept(PurePosixPath(path)), path


def test_the_panel_shows_whats_out_and_updating_asks_first(tmp_path, monkeypatch):
    """2.0.5 (second list): JARVIS itself -> Updating JARVIS. Looking is public GitHub data; "Update" only starts
    the same update_jarvis tool that asks the owner first."""
    from fastapi import HTTPException

    from backend.api import self_routes
    from backend.container import container

    async def fetch(url):
        return _release("2.0.6", size=5 * 1024 * 1024)

    service = ju.JarvisUpdate(tmp_path, _Store(), current="2.0.5", fetch=fetch)
    monkeypatch.setitem(container.services, "jarvis_update", service)
    quiet = _run(self_routes.jarvis_update(fresh=False, user={}))
    assert quiet["current"] == "2.0.5" and quiet["latest"] == "" and quiet["tell_me"] is True
    looked = _run(self_routes.jarvis_update(fresh=True, user={}))
    assert looked["newer"] and looked["release"]["version"] == "2.0.6" and "releases/tag/v2.0.6" in looked["release"]["page"]
    assert "git pull" in looked["can_install"]                        # not installed from the download

    with pytest.raises(HTTPException) as refused:                       # a git copy: nothing is started
        _run(self_routes.jarvis_update_install(user={}))
    assert refused.value.status_code == 409

    dispatched = []

    class _Registry:
        async def dispatch(self, name, arguments, **_):
            dispatched.append(name)
            return type("R", (), {"ok": False, "message": "Not updated -- you said no."})()

    monkeypatch.setitem(container.services, "orchestrator", type("O", (), {"registry": _Registry()})())
    (tmp_path / "release.json").write_text(json.dumps({"version": "2.0.5"}), encoding="utf-8")

    async def started():
        answer = await self_routes.jarvis_update_install(user={})
        await asyncio.gather(*list(self_routes._running))
        return answer

    answer = _run(started())
    assert answer["started"] and "confirm" in answer["said"]
    assert dispatched == ["update_jarvis"]                               # the tool that asks, never the service


def test_the_panel_has_the_update_section():
    panel = (ROOT / "frontend" / "src" / "components" / "panels" / "SelfPanel.tsx").read_text(encoding="utf-8")
    assert "<UpdatingJarvis />" in panel and "/self/jarvis-update/install" in panel
    assert "/self/jarvis-update/alerts" in panel and "Updating asks you first" in panel
