"""v3 idea 15: the home screen widget (a read-only widget key, GET /phone/widget, the Scriptable script)."""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import shortcut_keys as sk

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_the_widget_lines_are_short():
    card = {"lines": [{"icon": "🌤️", "text": "Sunny, 21°"},
                      {"icon": "📋", "text": "On your plate (2):\n- Finish the essay\n- Buy milk"},
                      {"icon": "📅", "text": "x" * 200}] + [{"icon": "•", "text": "more"}] * 5}
    got = sk.widget_summary(card, datetime(2026, 12, 23, 9, 5))
    assert got["title"] == "JARVIS" and got["updated_label"] == "Updated 9:05 AM"
    assert got["lines"][1]["text"] == "On your plate (2): Finish the essay; Buy milk"
    assert len(got["lines"][2]["text"]) == 90 and len(got["lines"]) == sk.WIDGET_LINES
    assert sk.widget_summary({"lines": []}, datetime(2026, 12, 23))["lines"][0]["text"] == "Nothing coming up."


def test_the_script():
    script = sk.widget_script("https://pc.example.ts.net/", "KEY-123")
    assert 'const ADDRESS = "https://pc.example.ts.net";' in script and 'const KEY = "KEY-123";' in script
    assert '"/api/phone/widget"' in script and '"X-Jarvis-Device": KEY' in script
    assert "new ListWidget()" in script and "Script.setWidget(widget)" in script and "Script.complete()" in script
    assert "YOUR-JARVIS-ADDRESS" in sk.widget_script("", "k")
    assert any("YOUR-JARVIS-ADDRESS" in step for step in sk.widget_steps(""))
    assert not any("YOUR-JARVIS-ADDRESS" in step for step in sk.widget_steps("https://pc.example.ts.net"))


class _Devices:
    def __init__(self):
        self.made = []

    async def set_remote(self, device_id, changes, at_pc):
        raise AssertionError("not used")

    async def lookup(self, token):
        return {"widget": {"id": "dev_w", "kind": "widget"}, "siri": {"id": "dev_s", "kind": "shortcut"}}.get(token)

    async def make_key(self, name, kind="shortcut"):
        self.made.append((name, kind))
        return {"id": "dev_new", "name": name, "kind": kind}, "new-key"


class _Brain:
    def __init__(self):
        self.asked = 0

    async def morning(self):
        self.asked += 1
        return "☀️ **Good morning. Wednesday 23 December**\n\n🌤️ Sunny, 21°\n\n⏰ Today: Dentist at 3 PM"


def test_reading_the_widget(monkeypatch):
    from fastapi import HTTPException

    from backend.api import device_routes
    from backend.container import container

    brain = _Brain()
    monkeypatch.setitem(container.services, "devices", _Devices())
    monkeypatch.setitem(container.services, "brain", brain)
    monkeypatch.setattr(device_routes, "_widget_kept", {"at": 0.0, "summary": None})
    got = _run(device_routes.phone_widget(x_jarvis_device="widget"))
    assert [line["text"] for line in got["lines"]] == ["Sunny, 21°", "Today: Dentist at 3 PM"]
    _run(device_routes.phone_widget(x_jarvis_device="siri"))                  # any key that's on
    assert brain.asked == 1                                                    # kept for 5 minutes
    with pytest.raises(HTTPException) as refused:
        _run(device_routes.phone_widget(x_jarvis_device="gone"))
    assert refused.value.status_code == 401


def test_a_widget_key_cant_ask(monkeypatch):
    from fastapi import HTTPException

    from backend.api import device_routes
    from backend.container import container

    monkeypatch.setitem(container.services, "devices", _Devices())
    monkeypatch.setitem(container.services, "orchestrator", SimpleNamespace(chat=None))
    with pytest.raises(HTTPException) as refused:
        _run(device_routes.phone_ask(device_routes.PhoneAskBody(text="delete my files"), x_jarvis_device="widget"))
    assert refused.value.status_code == 403


def test_the_widget_key_is_made_at_the_pc_only(monkeypatch):
    from fastapi import HTTPException

    from backend.api import device_routes
    from backend.container import container
    from backend.remote import phone_https

    devices = _Devices()
    monkeypatch.setitem(container.services, "devices", devices)

    async def status(fresh=False):
        return {"url": ""}

    monkeypatch.setattr(phone_https, "status", status)
    monkeypatch.setattr(device_routes, "at_the_pc", lambda request: False)
    with pytest.raises(HTTPException):
        _run(device_routes.widget_key(device_routes.ShortcutKeyBody(name="Widget"), SimpleNamespace(), user={}))
    assert devices.made == []
    monkeypatch.setattr(device_routes, "at_the_pc", lambda request: True)
    got = _run(device_routes.widget_key(device_routes.ShortcutKeyBody(name="Widget"), SimpleNamespace(), user={}))
    assert devices.made == [("Widget", "widget")] and 'const KEY = "new-key";' in got["script"]
    panel = (ROOT / "frontend" / "src" / "components" / "panels" / "DevicesPanel.tsx").read_text(encoding="utf-8")
    assert "'/phone/widget-key'" in panel and "Home screen widget" in panel and "Copy the script" in panel
