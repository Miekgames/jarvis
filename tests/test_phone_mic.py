"""The microphone on a phone: its own is used (not the one on the desk), and talking straight away is heard."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api import ai_routes
from backend.core import security

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
PHONE = "100.64.0.10"


def request(host="127.0.0.1", **headers):
    return SimpleNamespace(client=SimpleNamespace(host=host),
                           headers={k.replace("_", "-"): v for k, v in headers.items()})


class Hotword:
    def __init__(self):
        self.asked = 0

    def status(self):
        return {"running": True, "local_commands": True}

    async def listen_now(self):
        self.asked += 1
        return {"ok": True}


@pytest.fixture
def hotword(monkeypatch):
    mic = Hotword()
    monkeypatch.setattr(ai_routes, "container", SimpleNamespace(get=lambda name: mic if name == "hotword" else None))
    monkeypatch.setattr(security, "own_addresses", lambda: frozenset({"100.64.0.5", "192.168.1.20"}))
    return mic


def test_which_screens_are_on_the_pc(hotword):
    assert security.on_this_pc("127.0.0.1")
    assert security.on_this_pc("127.0.0.1", "100.64.0.5")          # its own https address, through Tailscale
    assert security.on_this_pc("192.168.1.20")
    assert not security.on_this_pc("127.0.0.1", PHONE)
    assert not security.on_this_pc(PHONE)
    assert not security.on_this_pc("")


def test_this_pcs_addresses_are_found():
    assert "127.0.0.1" in security.own_addresses()


async def test_a_phone_is_told_the_pcs_microphone_isnt_here(hotword):
    assert (await ai_routes.hotword_status(request(), user={}))["here"] is True
    assert (await ai_routes.hotword_status(request(x_forwarded_for=PHONE), user={}))["here"] is False
    assert (await ai_routes.hotword_status(request(PHONE), user={}))["here"] is False


async def test_a_phones_button_never_opens_the_microphone_on_the_desk(hotword):
    for asked in (request(PHONE), request(x_forwarded_for=PHONE)):
        with pytest.raises(HTTPException) as refused:
            await ai_routes.voice_listen(asked, user={})
        assert refused.value.status_code == 409
    assert hotword.asked == 0
    assert (await ai_routes.voice_listen(request(), user={}))["ok"]
    assert hotword.asked == 1


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend (npm install --prefix frontend)")
def test_hearing_someone_start_and_stop(tmp_path):
    built = subprocess.run(
        ["npx", "esbuild", "src/lib/talk.ts", "--bundle", "--format=cjs", "--platform=node",
         f"--outfile={tmp_path / 'talk.cjs'}"],
        cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    ran = subprocess.run(["node", str(FRONTEND / "src" / "lib" / "talk.test.cjs"), str(tmp_path / "talk.cjs")],
                         capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "passed" in ran.stdout


def test_the_iphone_app_hears_by_the_same_rule():
    """The app's recorder can't be run here, so its numbers are held to the page's."""
    swift = (ROOT / "ios" / "JARVIS" / "NativeBridge.swift").read_text(encoding="utf-8")
    page = (FRONTEND / "src" / "lib" / "talk.ts").read_text(encoding="utf-8")
    assert "max(0.005, room * 2.5, loud * 0.15)" in swift and "Math.max(0.005, room * 2.5, loud * 0.15)" in page
    assert "sorted[recent.count / 10]" in swift and "sorted[Math.floor(sorted.length * 0.1)]" in page
    assert "sorted[recent.count * 9 / 10]" in swift and "sorted[Math.floor(sorted.length * 0.9)]" in page
    assert "recent.count > 50" in swift and "this.recent.length > 50" in page
    assert 'case "finishListening"' in swift
    assert "finishListening" in (ROOT / "ios" / "JARVIS" / "bridge.js").read_text(encoding="utf-8")
