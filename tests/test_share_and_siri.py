"""v3 ideas 13-14: share to JARVIS and Siri (services/shortcut_keys.py, /phone/ask, /phone/shortcut-key, the share
target in the manifest and service worker, components/ShareCard.tsx)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.remote.devices import Devices
from backend.services import shortcut_keys as sk

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend" / "src"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# -- what JARVIS is asked ---------------------------------------------------------------------------------------
def test_what_was_asked_and_what_was_shared():
    assert sk.compose("What's the weather?") == "What's the weather?"
    assert sk.compose("Summarize it", "https://example.com/a") == (
        "Summarize it\n\nShared from my phone:\nhttps://example.com/a")
    assert sk.compose("", "some text").startswith("What is this? Tell me briefly.\n\nShared from my phone:\nsome text")
    android = sk.shared_text({"title": "A page", "url": "https://example.com/a", "text": "https://example.com/a"})
    assert android == "A page\nhttps://example.com/a"                         # the link once, not twice
    assert len(sk.compose("x", "y" * 9000)) < 4100
    assert sk.compose("", None) == ""


def test_said_reads_like_speech():
    assert sk.speakable("**Sunny**, 21°. [Forecast](https://example.com/f)\n- dry all day") == (
        "Sunny, 21°. Forecast dry all day")


def test_the_steps_never_hold_the_key():
    steps = sk.steps("https://pc.example.ts.net")
    assert steps["url"] == "https://pc.example.ts.net/api/phone/ask"
    text = json.dumps(steps)
    assert "Get Contents of URL" in text and "X-Jarvis-Device" in text and "Show in Share Sheet" in text
    assert "Speak Text" in text and "Dictate Text" in text
    assert sk.steps("")["url"] == "" and "/api/phone/ask" in sk.steps("")["siri"][2]


# -- the key ----------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_key_is_a_device_without_remote_control(db):
    devices = Devices(db)
    device, key = await devices.make_key("Siri")
    assert device["kind"] == "shortcut" and not device["can_control"] and not device["can_approve"]
    row = await db.fetch_one("SELECT token_hash FROM remote_devices WHERE id = ?", (device["id"],))
    assert row["token_hash"] and key not in row["token_hash"]                 # only the hash is kept
    assert (await devices.lookup(key))["id"] == device["id"]
    await devices.revoke(device["id"])
    assert await devices.lookup(key) is None                                  # off at once


class _Devices:
    def __init__(self):
        self.made = []

    async def set_remote(self, device_id, changes, at_pc):                  # what makes it the registry
        raise AssertionError("not used")

    async def lookup(self, token):
        return {"id": "dev_1", "name": "Siri", "kind": "shortcut"} if token == "good" else None

    async def make_key(self, name, kind="shortcut"):
        self.made.append((name, kind))
        return {"id": "dev_2", "name": name, "kind": kind}, "the-key"


class _Orchestrator:
    def __init__(self, events):
        self.events, self.asked = events, []

    async def chat(self, message, **kw):
        self.asked.append((message, kw))
        for event in self.events:
            yield event


def test_asking_with_a_key(monkeypatch):
    from fastapi import HTTPException

    from backend.api import device_routes
    from backend.container import container

    brain = _Orchestrator([{"type": "final", "text": "**Sunny** today.", "conversation_id": "c1"}])
    monkeypatch.setitem(container.services, "devices", _Devices())
    monkeypatch.setitem(container.services, "orchestrator", brain)
    body = device_routes.PhoneAskBody(text="Summarize it", shared="https://example.com/a")
    got = _run(device_routes.phone_ask(body, x_jarvis_device="good"))
    assert got["said"] == "Sunny today." and got["conversation_id"] == "c1"
    message, kw = brain.asked[0]
    assert message.endswith("Shared from my phone:\nhttps://example.com/a") and kw["source"] == "shortcut"
    for key in (None, "", "revoked"):
        with pytest.raises(HTTPException) as refused:
            _run(device_routes.phone_ask(device_routes.PhoneAskBody(text="hi"), x_jarvis_device=key))
        assert refused.value.status_code == 401
    assert len(brain.asked) == 1                                              # nothing asked without a key
    with pytest.raises(HTTPException) as empty:
        _run(device_routes.phone_ask(device_routes.PhoneAskBody(text="  "), x_jarvis_device="good"))
    assert empty.value.status_code == 400


def test_a_failed_answer_is_not_a_success(monkeypatch):
    from fastapi import HTTPException

    from backend.api import device_routes
    from backend.container import container

    monkeypatch.setitem(container.services, "devices", _Devices())
    monkeypatch.setitem(container.services, "orchestrator", _Orchestrator([{"type": "error", "error": "Ollama is down"}]))
    with pytest.raises(HTTPException) as failed:
        _run(device_routes.phone_ask(device_routes.PhoneAskBody(text="hi"), x_jarvis_device="good"))
    assert failed.value.status_code == 502 and "Ollama" in failed.value.detail


def test_the_key_is_made_at_the_pc_only(monkeypatch):
    from fastapi import HTTPException

    from backend.api import device_routes
    from backend.container import container
    from backend.remote import phone_https

    devices = _Devices()
    monkeypatch.setitem(container.services, "devices", devices)

    async def status(fresh=False):
        return {"url": "https://pc.example.ts.net"}

    monkeypatch.setattr(phone_https, "status", status)
    monkeypatch.setattr(device_routes, "at_the_pc", lambda request: False)
    with pytest.raises(HTTPException) as away:
        _run(device_routes.shortcut_key(device_routes.ShortcutKeyBody(), SimpleNamespace(), user={}))
    assert away.value.status_code == 403 and devices.made == []
    monkeypatch.setattr(device_routes, "at_the_pc", lambda request: True)
    got = _run(device_routes.shortcut_key(device_routes.ShortcutKeyBody(name="Siri"), SimpleNamespace(), user={}))
    assert got["key"] == "the-key" and devices.made == [("Siri", "shortcut")]
    assert got["steps"]["url"] == "https://pc.example.ts.net/api/phone/ask"


# -- Android's share menu ---------------------------------------------------------------------------------------
def test_the_share_menu_target(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.frontend_files import mount_interface

    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    app = FastAPI()
    mount_interface(app, tmp_path)
    answer = TestClient(app).post("/share-target", data={"text": "hello"}, follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"] == "/?open=share&missed=1"

    manifest = json.loads((ROOT / "frontend" / "public" / "manifest.webmanifest").read_text(encoding="utf-8"))
    target = manifest["share_target"]
    assert target["action"] == "/share-target" and target["method"] == "POST"
    assert target["enctype"] == "multipart/form-data" and target["params"]["files"][0]["name"] == "photo"
    worker = (ROOT / "frontend" / "public" / "sw.js").read_text(encoding="utf-8")
    assert "url.pathname !== '/share-target'" in worker and "Response.redirect('/?open=share', 303)" in worker
    assert "'/shared/item'" in worker and "'/shared/photo'" in worker


def test_the_share_card_and_the_key_on_the_screen():
    card = (SRC / "components" / "ShareCard.tsx").read_text(encoding="utf-8")
    assert "'jarvis:share'" in card and "caches.open(CACHE)" in card and "sendPhoto(photo" in card
    assert "Put it away" in card and "Summarize it" in card and "Save it as a note" in card
    opener = (SRC / "lib" / "notificationOpen.ts").read_text(encoding="utf-8")
    assert "name === 'share'" in opener and "searchParams.delete('missed')" in opener
    assert "<ShareCard />" in (SRC / "App.tsx").read_text(encoding="utf-8")
    panel = (SRC / "components" / "panels" / "DevicesPanel.tsx").read_text(encoding="utf-8")
    assert "'/phone/shortcut-key'" in panel and "Siri and the share sheet" in panel and "shown once" in panel
