"""Suspicious file detection (2.0 security): the file checker, the download watch and the commands."""
from __future__ import annotations

import sys
import zipfile
from types import SimpleNamespace

import pytest

from backend.services import download_watch as watch_module
from backend.services import file_check

WINDOWS = sys.platform == "win32"


@pytest.fixture(autouse=True)
def no_real_scans(monkeypatch):
    """Defender and the signature check are stood in for: the tests decide what they say."""
    monkeypatch.setattr(file_check, "defender_scan", lambda path: {"ran": True, "threats": []})
    monkeypatch.setattr(file_check, "_signature", lambda path: {"status": "NotSigned", "signer": ""})


def _from(path, url="", zone=3):
    """Mark a file as downloaded, the way Windows does (an NTFS stream)."""
    text = f"[ZoneTransfer]\nZoneId={zone}\n" + (f"ReferrerUrl={url}\nHostUrl={url}\n" if url else "")
    with open(str(path) + ":Zone.Identifier", "w", encoding="utf-8") as handle:
        handle.write(text)


# ----------------------------------------------------------------------
# names
# ----------------------------------------------------------------------
@pytest.mark.parametrize("name, bad", [
    ("invoice.pdf.exe", True),
    ("photo.jpg      .scr", True),
    ("holiday" + file_check.RTLO + "gpj.exe", True),
    ("report      .exe", True),
    ("setup.exe", False),
    ("tool-1.2.3.exe", False),
    ("notes.txt", False),
])
def test_name_tricks(name, bad):
    assert bool(file_check.name_tricks(name)) is bad
    if bad:
        assert file_check.name_tricks(name)[0]["level"] == "danger"


def test_kinds():
    from pathlib import Path

    assert file_check.kind_of(Path("a.EXE")) == "program"
    assert file_check.kind_of(Path("a.lnk")) == "shortcut"
    assert file_check.kind_of(Path("a.iso")) == "disk image"
    assert file_check.kind_of(Path("a.xlsm")) == "office"
    assert file_check.kind_of(Path("a.zip")) == "archive"
    assert file_check.kind_of(Path("a.txt")) == "file"
    assert file_check.worth_checking(Path("a.msi")) and not file_check.worth_checking(Path("a.mp3"))


def test_signer_name():
    assert file_check.signer_name('CN="Contoso, Ltd", O=Contoso, C=US') == "Contoso, Ltd"
    assert file_check.signer_name("CN=Microsoft Windows, O=Microsoft Corporation") == "Microsoft Windows"
    assert file_check.signer_name("") == ""


# ----------------------------------------------------------------------
# whole checks
# ----------------------------------------------------------------------
def test_a_plain_file_is_fine(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    result = file_check.check(path)
    assert result["verdict"] == "fine" and "looks fine" in file_check.said(result)


def test_a_program_dressed_as_a_document(tmp_path):
    path = tmp_path / "invoice.pdf.exe"
    path.write_bytes(b"MZ")
    result = file_check.check(path)
    assert result["verdict"] == "danger"
    assert "pretending to be a .pdf" in file_check.said(result)


def test_defender_finding_something_is_danger(tmp_path, monkeypatch):
    monkeypatch.setattr(file_check, "defender_scan", lambda path: {"ran": True, "threats": ["Trojan:Win32/Fake"]})
    path = tmp_path / "song.mp3"
    path.write_bytes(b"ID3")
    result = file_check.check(path)
    assert result["verdict"] == "danger" and "Trojan:Win32/Fake" in file_check.said(result)


def test_a_scan_that_couldnt_run_never_counts_as_a_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(file_check, "defender_scan", lambda path: {"ran": False, "why": "Windows Defender's scanner isn't on this PC"})
    path = tmp_path / "notes.txt"
    path.write_text("x", encoding="utf-8")
    said = file_check.said(file_check.check(path))
    assert "isn't on this PC" in said and "found nothing" not in said


def test_signatures(tmp_path, monkeypatch):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")
    monkeypatch.setattr(file_check, "_signature", lambda p: {"status": "Valid", "signer": "CN=Contoso Ltd"})
    result = file_check.check(path)
    assert result["verdict"] == "fine" and "signed by Contoso Ltd" in file_check.said(result)
    monkeypatch.setattr(file_check, "_signature", lambda p: {"status": "HashMismatch", "signer": "CN=Contoso Ltd"})
    assert file_check.check(path)["verdict"] == "danger"


@pytest.mark.skipif(not WINDOWS, reason="download marks are NTFS streams")
def test_unsigned_from_the_internet_needs_care(tmp_path):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")
    assert file_check.check(path)["verdict"] == "fine"          # made on this PC: just noted
    _from(path, "https://example.org/setup.exe")
    result = file_check.check(path)
    assert result["internet"] and result["verdict"] == "caution"
    assert "nobody signed it" in file_check.said(result) and "example.org" in file_check.said(result)


@pytest.mark.skipif(not WINDOWS, reason="download marks are NTFS streams")
def test_a_fake_source_site(tmp_path):
    path = tmp_path / "statement.pdf"
    path.write_bytes(b"%PDF")
    _from(path, "https://paypa1-secure-login.com/statement.pdf")
    assert file_check.origin(path)["zone"] == 3
    result = file_check.check(path)
    assert result["verdict"] == "danger" and "looks fake" in file_check.said(result)


@pytest.mark.skipif(not WINDOWS, reason="download marks are NTFS streams")
def test_macros(tmp_path):
    macro = tmp_path / "budget.xlsm"
    macro.write_bytes(b"PK")
    _from(macro, "https://example.org/budget.xlsm")
    assert "macros" in file_check.said(file_check.check(macro))
    hidden = tmp_path / "letter.docx"
    with zipfile.ZipFile(hidden, "w") as box:
        box.writestr("[Content_Types].xml", "<x/>")
        box.writestr("word/vbaProject.bin", b"\x00")
    _from(hidden, "https://example.org/letter.docx")
    result = file_check.check(hidden)
    assert result["verdict"] == "caution" and "macros even though" in file_check.said(result)


def test_zips(tmp_path):
    box_path = tmp_path / "tool.zip"
    with zipfile.ZipFile(box_path, "w") as box:
        box.writestr("readme.txt", "hi")
        box.writestr("setup.exe", "x")
    result = file_check.check(box_path)
    assert result["verdict"] == "fine" and "programs inside (setup.exe)" in file_check.said(result)
    with zipfile.ZipFile(box_path, "w") as box:
        box.writestr("cv.pdf.exe", "x")
    assert file_check.check(box_path)["verdict"] == "danger"
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    assert file_check.check(broken)["verdict"] == "caution"


def test_password_zips_cant_be_scanned(tmp_path):
    box_path = tmp_path / "locked.zip"
    with zipfile.ZipFile(box_path, "w") as box:
        box.writestr("inside.txt", "x")
    data = bytearray(box_path.read_bytes())
    # set the "encrypted" flag on the local header and the central directory entry
    data[6] |= 0x1
    central = data.find(b"PK\x01\x02")
    data[central + 8] |= 0x1
    box_path.write_bytes(bytes(data))
    result = file_check.check(box_path)
    assert result["verdict"] == "caution" and "password-protected" in file_check.said(result)


def test_a_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        file_check.check(tmp_path / "nope.exe")


def test_defender_output_is_read(monkeypatch, tmp_path):
    from backend.core import proc

    monkeypatch.undo()                                   # the real defender_scan, a stand-in MpCmdRun
    monkeypatch.setattr(file_check, "DEFENDER", tmp_path / "MpCmdRun.exe")
    (tmp_path / "MpCmdRun.exe").write_bytes(b"")
    found = ("Scan starting...\nScan finished.\nScanning x found 1 threats.\n"
             "----- Threat information -----\nThreat                  : Virus:DOS/EICAR_Test_File\n")
    monkeypatch.setattr(proc, "run", lambda *a, **k: SimpleNamespace(returncode=2, stdout=found, stderr=""))
    assert file_check.defender_scan(tmp_path / "x") == {"ran": True, "threats": ["Virus:DOS/EICAR_Test_File"]}
    monkeypatch.setattr(proc, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="found no threats", stderr=""))
    assert file_check.defender_scan(tmp_path / "x") == {"ran": True, "threats": []}
    monkeypatch.setattr(proc, "run", lambda *a, **k: SimpleNamespace(returncode=-2147024893, stdout="", stderr=""))
    assert file_check.defender_scan(tmp_path / "x")["ran"] is False
    monkeypatch.setattr(file_check, "DEFENDER", tmp_path / "missing.exe")
    assert file_check.defender_scan(tmp_path / "x")["ran"] is False


# ----------------------------------------------------------------------
# the download watch
# ----------------------------------------------------------------------
class Notes:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        self.made.append({"title": title, "body": body, "priority": priority, "source": source})
        return {}


@pytest.fixture
def downloads(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    return folder


async def test_new_downloads_are_checked_once_they_settle(settings_store, audit, downloads):
    (downloads / "old.exe").write_bytes(b"MZ")                 # there before: left alone
    notes = Notes()
    watch = watch_module.DownloadWatch(settings_store, notes, audit, folder=downloads)
    assert await watch.poll() == []                            # the first look is the baseline
    (downloads / "invoice.pdf.exe").write_bytes(b"MZ")
    (downloads / "song.mp3").write_bytes(b"ID3")               # can't run anything: not checked
    (downloads / "big.iso.crdownload").write_bytes(b"x")       # still downloading: ignored
    assert await watch.poll() == []                            # seen once: wait until its size settles
    checked = await watch.poll()
    assert [r["name"] for r in checked] == ["invoice.pdf.exe"]
    assert notes.made and notes.made[0]["title"] == "Don't open invoice.pdf.exe"
    assert notes.made[0]["priority"] == "high" and notes.made[0]["source"] == "security"
    assert await watch.poll() == []                            # not again
    assert watch.status()["recent"][0]["verdict"] == "danger"
    assert (downloads / "invoice.pdf.exe").exists()            # nothing is moved or deleted


async def test_a_fine_download_is_only_remembered(settings_store, audit, downloads):
    notes = Notes()
    watch = watch_module.DownloadWatch(settings_store, notes, audit, folder=downloads)
    await watch.poll()
    (downloads / "tool.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    await watch.poll()
    checked = await watch.poll()
    assert checked and checked[0]["verdict"] == "fine" and notes.made == []
    assert watch.status()["recent"][0]["name"] == "tool.zip"


async def test_switched_off_it_looks_at_nothing(settings_store, audit, downloads):
    notes = Notes()
    watch = watch_module.DownloadWatch(settings_store, notes, audit, folder=downloads)
    assert await watch.is_on()
    await watch.poll()
    await watch.switch(False)
    (downloads / "invoice.pdf.exe").write_bytes(b"MZ")
    assert await watch.poll() == [] and await watch.poll() == []
    await watch.switch(True)
    assert await watch.poll() == []                            # what's there now is the new baseline
    assert await watch.poll() == [] and notes.made == []


# ----------------------------------------------------------------------
# phrases and tools
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said, tool, args", [
    ("is my last download safe?", "check_file", {"latest": True}),
    ("Is the file I just downloaded safe", "check_file", {"latest": True}),
    ("scan my latest download for viruses", "check_file", {"latest": True}),
    ("check setup.exe", "check_file", {"path": "setup.exe"}),
    ("is invoice.pdf.exe safe", "check_file", {"path": "invoice.pdf.exe"}),
    ("is “Report Q3.docm” safe", "check_file", {"path": "Report Q3.docm"}),
    ("stop checking my downloads", "download_checks", {"on": False}),
    ("check my downloads again", "download_checks", {"on": True}),
    ("turn off download checks", "download_checks", {"on": False}),
    ("what downloads did you check", "checked_downloads", {}),
])
def test_said_plainly(said, tool, args):
    from backend.ai.tools.file_check_tools import file_check_said

    assert file_check_said(said) == (tool, args)


@pytest.mark.parametrize("said", ["is paypa1.com legit", "is google.com safe", "check my email",
                                  "is this site safe", "scan the document", "check the weather"])
def test_not_mistaken_for_it(said):
    from backend.ai.tools.file_check_tools import file_check_said

    assert file_check_said(said) is None


async def test_the_plain_chain_routes_files_before_sites():
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said("is invoice.pdf.exe safe", None) == ("check_file", {"path": "invoice.pdf.exe"})
    assert await assist_said("is paypa1.com legit", None) == ("check_site", {"address": "paypa1.com"})


class Asker:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


@pytest.fixture
def tools(registry, settings_store, audit, downloads, monkeypatch):
    from backend.ai.tools import file_check_tools

    monkeypatch.setattr(file_check_tools, "downloads_folder", lambda: downloads)
    watch = watch_module.DownloadWatch(settings_store, Notes(), audit, folder=downloads)
    registry.context._services.update({"download_watch": watch, "settings_store": settings_store, "audit": audit})
    file_check_tools.register(registry)
    return registry


async def test_checking_the_latest_download(tools, downloads, everything_granted, audit):
    import os
    import time

    (downloads / "older.txt").write_text("x", encoding="utf-8")
    newest = downloads / "invoice.pdf.exe"
    newest.write_bytes(b"MZ")
    os.utime(downloads / "older.txt", (time.time() - 100, time.time() - 100))
    result = await tools.dispatch("check_file", {"latest": True})
    assert result.ok and result.data["verdict"] == "danger" and "Don't open “invoice.pdf.exe”" in result.message
    result = await tools.dispatch("check_file", {"path": "older.txt"})
    assert result.ok and result.data["verdict"] == "fine"
    result = await tools.dispatch("check_file", {"path": "nothing-here.exe"})
    assert not result.ok and "can't find" in result.message


async def test_turning_the_checks_off_asks_and_only_at_the_pc(tools, everything_granted, monkeypatch):
    from backend.security import context as security_context

    watch = tools.context.get("download_watch")
    tools.context._services["confirmations"] = Asker(True)
    result = await tools.dispatch("download_checks", {"on": False})
    assert not result.ok and "at the PC" in result.message and await watch.is_on()
    monkeypatch.setattr(security_context, "is_local", lambda: True)
    asker = Asker(False)
    tools.context._services["confirmations"] = asker
    result = await tools.dispatch("download_checks", {"on": "false"})
    assert not result.ok and asker.asked and await watch.is_on()
    tools.context._services["confirmations"] = Asker(True)
    result = await tools.dispatch("download_checks", {"on": False})
    assert result.ok and not await watch.is_on()
    asker = Asker(True)
    tools.context._services["confirmations"] = asker
    result = await tools.dispatch("download_checks", {"on": True})          # back on: doesn't ask
    assert result.ok and await watch.is_on() and asker.asked == []
    listed = await tools.dispatch("checked_downloads", {})
    assert listed.ok and "Nothing new has been checked" in listed.message


async def test_open_download_refuses_a_dangerous_file(tmp_path, monkeypatch, everything_granted, registry):
    from backend.ai.tools import browser_data_tools

    fake = tmp_path / "invoice.pdf"
    fake.write_bytes(b"%PDF")
    opened = []
    monkeypatch.setattr(browser_data_tools, "_open_file", lambda path, show: opened.append((path, show)))
    monkeypatch.setattr(file_check, "defender_scan", lambda path: {"ran": True, "threats": ["Trojan:PDF/Fake"]})

    class Browsers:
        online = True

        async def ask_all(self, op, **args):
            return [{"browser": "Chrome", "id": "p-c", "data": {"downloads": [
                {"id": 1, "name": "invoice.pdf", "path": str(fake), "url": "https://x.example/i.pdf", "size": 4,
                 "state": "complete", "exists": True, "danger": "safe", "started": "2026-12-05T10:00:00Z"}]}}]

    registry.context._services["browser_extension"] = Browsers()
    browser_data_tools.register(registry)
    result = await registry.dispatch("open_download", {})
    assert not result.ok and "Trojan:PDF/Fake" in result.message and opened == []


# ----------------------------------------------------------------------
# the routes
# ----------------------------------------------------------------------
def test_the_routes(monkeypatch, settings_store, audit, downloads):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import security_routes
    from backend.api.deps import current_user

    watch = watch_module.DownloadWatch(settings_store, Notes(), audit, folder=downloads)
    services = {"download_watch": watch, "audit": audit}
    monkeypatch.setattr(security_routes.container, "get", lambda name, default=None: services.get(name, default))
    app = FastAPI()
    app.include_router(security_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)

    view = client.get("/api/security/downloads").json()
    assert view["on"] is True and view["recent"] == [] and view["folder"] == str(downloads)
    # away from the PC the checks may be turned on, not off
    monkeypatch.setattr(security_routes, "at_the_pc", lambda request: False)
    assert client.post("/api/security/downloads/switch", json={"on": False}).status_code == 403
    assert client.get("/api/security/downloads").json()["on"] is True
    monkeypatch.setattr(security_routes, "at_the_pc", lambda request: True)
    assert client.post("/api/security/downloads/switch", json={"on": False}).json()["on"] is False
    assert client.post("/api/security/downloads/switch", json={"on": True}).json()["on"] is True
