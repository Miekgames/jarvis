"""v3 idea 11: the morning card on the phone (services/morning_card.py, GET /phone/morning,
components/MorningCard.tsx, a tap on "Good morning" opens it)."""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from backend.services import morning_card as mc
from backend.services import phone_push as pp

ROOT = Path(__file__).resolve().parent.parent

BRIEF = ("☀️ **Good morning. Wednesday 23 December**\n\n"
         "🌤️ 4°C and cloudy, rain after 3 PM\n\n"
         "📅 Dentist at 10:30; Call with Sam at 2 PM\n\n"
         "📋 On your plate (3):\n- Finish the essay (due tomorrow)\n- Buy printer filament\n- Reply to Sam\n\n"
         "Say “note: …” any time to add to your brain.")


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_the_brief_becomes_a_card():
    card = mc.card_from(BRIEF)
    assert card["title"] == "Good morning. Wednesday 23 December"
    assert [line["icon"] for line in card["lines"]] == ["🌤️", "📅", "📋"]
    assert card["lines"][0]["text"] == "4°C and cloudy, rain after 3 PM"
    assert card["lines"][2]["text"].startswith("On your plate (3):\n- Finish the essay")
    assert not any("note:" in line["text"] for line in card["lines"])        # the tip isn't part of the day


def test_read_out_as_sentences():
    said = mc.spoken(mc.card_from(BRIEF))
    assert said.startswith("Good morning. Wednesday 23 December.")
    assert "Dentist at 10:30; Call with Sam at 2 PM." in said
    assert "On your plate (3): Finish the essay (due tomorrow); Buy printer filament; Reply to Sam." in said
    assert "**" not in said


def test_an_empty_or_odd_brief_still_makes_a_card():
    assert mc.card_from("") == {"title": "Good morning", "lines": []}
    assert mc.card_from("Something plain")["lines"] == [{"icon": "", "text": "Something plain"}]


def test_mornings_only():
    assert mc.is_morning(datetime(2026, 12, 23, 7, 0)) and mc.is_morning(datetime(2026, 12, 23, 11, 59))
    assert not mc.is_morning(datetime(2026, 12, 23, 12, 0)) and not mc.is_morning(datetime(2026, 12, 23, 3, 59))


def test_a_tap_on_good_morning_opens_the_card():
    assert pp.opens({"source": "brain", "title": "Good morning"}) == "/?open=morning"
    assert pp.opens({"source": "brain", "title": "Your day"}) == "/?open=brain"
    assert pp.group_of({"source": "brain", "title": "Good morning"}) == "reminders"
    opener = (ROOT / "frontend" / "src" / "lib" / "notificationOpen.ts").read_text(encoding="utf-8")
    assert "name === 'morning'" in opener and "'jarvis:morning-card'" in opener


def test_the_route(monkeypatch):
    from backend.api import assist_routes
    from backend.container import container

    class Brain:
        async def morning(self):
            return BRIEF
    monkeypatch.setitem(container.services, "brain", Brain())
    shown = _run(assist_routes.phone_morning(user={}))
    assert shown["title"].startswith("Good morning") and len(shown["lines"]) == 3
    assert isinstance(shown["morning"], bool) and shown["said"].startswith("Good morning")


def test_the_card_on_the_phone():
    card = (ROOT / "frontend" / "src" / "components" / "MorningCard.tsx").read_text(encoding="utf-8")
    assert "onPhone()" in card and "'/phone/morning'" in card and "'jarvis:speak'" in card
    assert "Got it" in card and "Read it to me" in card and "Don’t show it in the mornings" in card
    assert "localStorage.setItem(PUT_AWAY, today())" in card
    app = (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "<MorningCard />" in app
    phone = (ROOT / "frontend" / "src" / "lib" / "phone.ts").read_text(encoding="utf-8")
    assert "JarvisNative" in phone and "max-width: 760px" in phone
    panel = (ROOT / "frontend" / "src" / "components" / "panels" / "PhoneNotifications.tsx").read_text(encoding="utf-8")
    assert "The morning card on this phone" in panel
