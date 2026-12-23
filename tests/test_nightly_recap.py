"""The nightly recap (3.0, the owner's list 29): the evening wrap-up also says the focus time, voice notes,
tomorrow's calendar and the drafts waiting. Built from real rows; nothing is sent anywhere."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.services.brain import Brain
from backend.services.calendar import CalendarService
from backend.services.notes import NotesService


class PretendDrafts:
    def __init__(self, count=0):
        self.count = count

    async def waiting(self):
        return [{"id": f"d{n}"} for n in range(self.count)]


@pytest.fixture()
async def recap(db, settings_store, activity):
    calendar = CalendarService(db, activity)
    drafts = PretendDrafts(2)
    brain = Brain(db, NotesService(db), settings_store, None, None, None,
                  services={"calendar": calendar, "drafts": drafts})
    return brain, calendar, drafts


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


async def test_the_wrap_up_says_the_new_things(db, recap):
    brain, calendar, drafts = recap
    now = datetime.now().astimezone()
    if now.hour < 2:
        pytest.skip("too close to midnight for two sessions earlier today")
    today = now.replace(hour=0, minute=1, second=0, microsecond=0)
    for n, (goal, minutes, drifts) in enumerate((("my essay", 45, 2), ("maths", 25, 1))):
        began = today + timedelta(minutes=n * 60)
        await db.execute("INSERT INTO pomodoro_sessions (id, goal, planned_min, started_at, ended_at, status, "
                         "interruptions) VALUES (?, ?, ?, ?, ?, 'completed', ?)",
                         (f"focus_{n}", goal, minutes, _utc(began), _utc(began + timedelta(minutes=minutes)), drifts))
    await brain.notes.create("Buy birthday candles", "Buy birthday candles and call the bakery", tags=["voice"],
                             kind="voice")
    tomorrow = (today + timedelta(days=1)).replace(hour=9, minute=0)
    await calendar.create("Dentist", _utc(tomorrow), _utc(tomorrow + timedelta(hours=1)))
    evening = await brain.evening(keep=False)
    assert "🎯 Focused 1 hr 10 min in 2 sessions (your essay, maths); drifted 3 times." in evening
    assert "🧠 Noted today: 🎙️ Buy birthday candles" in evening
    assert "📅 Tomorrow's calendar: 9" in evening and "Dentist" in evening
    assert "✉️ 2 drafts are waiting for your OK" in evening


async def test_a_quiet_day_has_none_of_them(recap):
    brain, calendar, drafts = recap
    drafts.count = 0
    evening = await brain.evening(keep=False)
    assert "🎯" not in evening and "📅" not in evening and "✉️" not in evening and "Your day" in evening


def test_asked_for_by_name():
    from backend.ai.tools.brain_tools import _BRIEF

    evening = dict(_BRIEF)["evening"]
    for said in ("nightly recap", "give me my nightly recap", "tonight's night recap", "recap my day",
                 "my evening wrap-up"):
        assert evening.fullmatch(said), said
    assert not evening.fullmatch("recap the movie")
