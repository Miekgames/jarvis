"""v3 idea 12: quick buttons on the phone (services/quick_buttons.py, /phone/buttons, components/QuickButtons.tsx)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.services import quick_buttons as qb

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_the_starting_row():
    rows = qb.buttons_of(None)
    assert [r["label"] for r in rows] == ["My plate", "Today", "Weather", "Remind me…"]
    assert [r["fill"] for r in rows] == [False, False, False, True]


def test_an_emptied_row_stays_empty():
    assert qb.buttons_of([]) == []


def test_finishing_in_the_bar():
    assert qb.finishes_in_bar("Remind me to …") and qb.finishes_in_bar("Text Sam that...")
    assert not qb.finishes_in_bar("What's the weather?")


def test_what_the_screen_sends_is_checked():
    assert qb.validate([{"label": " Lights ", "say": " Turn on the desk lamp "}]) == [
        {"label": "Lights", "say": "Turn on the desk lamp"}]
    for bad in ([{"label": "", "say": "x"}], [{"label": "x", "say": "  "}], [{"label": "x" * 25, "say": "y"}],
                [{"label": "x", "say": "y" * 201}], [{"label": "a", "say": "b"}] * 9, "not a list"):
        with pytest.raises(ValueError):
            qb.validate(bad)


class _Settings:
    def __init__(self):
        self.saved = {}

    async def get(self, key, default=None):
        return self.saved.get(key, default)

    async def set(self, key, value, actor="user"):
        self.saved[key] = value


def test_the_routes(monkeypatch):
    from fastapi import HTTPException

    from backend.api import assist_routes
    from backend.container import container

    settings = _Settings()
    monkeypatch.setitem(container.services, "settings_store", settings)
    assert len(_run(assist_routes.phone_buttons(user={}))["buttons"]) == 4
    body = assist_routes.QuickButtonsBody(buttons=[{"label": "Study", "say": "Start study mode"},
                                                   {"label": "Text Sam", "say": "Text Sam that …"}])
    saved = _run(assist_routes.phone_buttons_set(body, user={}))["buttons"]
    assert [b["fill"] for b in saved] == [False, True] and settings.saved[qb.SETTING][0]["say"] == "Start study mode"
    assert _run(assist_routes.phone_buttons(user={}))["buttons"][1]["label"] == "Text Sam"
    _run(assist_routes.phone_buttons_set(assist_routes.QuickButtonsBody(buttons=[]), user={}))
    assert _run(assist_routes.phone_buttons(user={}))["buttons"] == []
    with pytest.raises(HTTPException):
        _run(assist_routes.phone_buttons_set(assist_routes.QuickButtonsBody(buttons=[{"label": "", "say": ""}]),
                                             user={}))


def test_the_row_on_the_phone():
    row = (ROOT / "frontend" / "src" / "components" / "QuickButtons.tsx").read_text(encoding="utf-8")
    assert "onPhone" in row and "'/phone/buttons'" in row and "'jarvis:compose'" in row and "send(button.say)" in row
    assert 'aria-label="Edit the quick buttons"' in row and "Add one" in row
    bar = (ROOT / "frontend" / "src" / "components" / "CommandBar.tsx").read_text(encoding="utf-8")
    assert "'jarvis:compose'" in bar                             # what fills the message bar
    assert "<QuickButtons />" in (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
