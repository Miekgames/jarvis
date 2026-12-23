"""v3 idea 10: which notifications reach the phone, quiet hours there, only while away, and a tap opens what it's
about (services/phone_push.py, the container's to_phone, /push/rules, sw.js, lib/notificationOpen.ts)."""
import asyncio
from datetime import datetime
from pathlib import Path

import pytest

from backend.services import phone_push as pp

ROOT = Path(__file__).resolve().parents[1]
NIGHT, NOON = datetime(2026, 12, 23, 23, 30), datetime(2026, 12, 23, 12, 0)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_kinds_by_where_they_come_from():
    assert pp.group_of({"source": "scheduler", "title": "Reminder"}) == "reminders"
    assert pp.group_of({"source": "x", "title": "Reminder"}) == "reminders"
    assert pp.group_of({"source": "calendar", "title": "Dentist in 15 minutes"}) == "reminders"
    assert pp.group_of({"source": "email", "title": "New email"}) == "messages"
    assert pp.group_of({"source": "research", "title": "Research done"}) == "answers"
    assert pp.group_of({"source": "security", "title": "Guardian"}) == "security"
    assert pp.group_of({"source": "jarvis_update", "title": "JARVIS 3.0 is out"}) == "system"
    assert pp.group_of({}) == "system"


def test_everything_comes_through_until_the_owner_chooses():
    for source in ("scheduler", "email", "research", "security", "jarvis_update"):
        assert pp.decide({"source": source, "title": "x", "priority": "normal"}, None, NIGHT) == (True, "")


def test_a_kind_turned_off_stays_off_the_phone_but_critical_ones_come():
    rules = {"groups": {"answers": False}}
    assert pp.decide({"source": "research", "title": "Done", "priority": "normal"}, rules, NOON)[0] is False
    assert pp.decide({"source": "research", "title": "Done", "priority": "critical"}, rules, NOON) == (True, "")
    assert pp.decide({"source": "email", "title": "New email", "priority": "normal"}, rules, NOON)[0] is True


def test_quiet_hours_run_past_midnight():
    quiet = {"on": True, "from": "22:00", "to": "07:00"}
    assert pp.in_quiet_hours(quiet, NIGHT)
    assert pp.in_quiet_hours(quiet, datetime(2026, 12, 24, 6, 59))
    assert not pp.in_quiet_hours(quiet, datetime(2026, 12, 24, 7, 0))
    assert not pp.in_quiet_hours(quiet, NOON)
    assert pp.in_quiet_hours({"on": True, "from": "13:00", "to": "15:00"}, datetime(2026, 12, 23, 14, 0))
    assert not pp.in_quiet_hours({"on": False, "from": "22:00", "to": "07:00"}, NIGHT)
    assert not pp.in_quiet_hours({"on": True, "from": "nonsense", "to": "07:00"}, NIGHT)
    rules = {"quiet": quiet}
    send, why = pp.decide({"source": "email", "title": "New email", "priority": "high"}, rules, NIGHT)
    assert not send and "quiet" in why
    assert pp.decide({"source": "security", "title": "Someone", "priority": "critical"}, rules, NIGHT)[0]


def test_only_while_away():
    rules = {"away_only": True}
    record = {"source": "email", "title": "New email", "priority": "normal"}
    assert pp.decide(record, rules, NOON, away=False)[0] is False
    assert pp.decide(record, rules, NOON, away=True)[0] is True
    assert pp.decide(record, rules, NOON, away=None)[0] is True     # not known: better on the phone than lost


def test_the_catch_up_goes_if_any_kind_is_on():
    digest = {"title": "3 notification(s) while you were playing", "priority": "normal", "digest": True,
              "source": "notifications"}
    assert pp.decide(digest, {"groups": {"system": False}}, NOON)[0] is True
    assert pp.decide(digest, {"groups": {g: False for g in pp.GROUPS}}, NOON)[0] is False


def test_a_tap_opens_what_its_about():
    assert pp.opens({"source": "scheduler", "title": "Reminder"}) == "/?open=reminders"
    assert pp.opens({"source": "email", "title": "New email"}) == "/?open=email"
    assert pp.opens({"source": "security", "title": "x"}) == "/?open=security"
    assert pp.opens({"source": "research", "title": "Done"}) == "/"
    assert pp.opens({"source": "jarvis_update", "title": "x"}) == "/?open=notifications"


def test_what_the_screen_sends_is_checked():
    rules = pp.validate({"groups": {"answers": False, "made_up": False}, "quiet": {"on": True, "from": "7:5",
                                                                                   "to": "22:00"}})
    assert set(rules["groups"]) == set(pp.GROUPS) and rules["groups"]["answers"] is False
    assert rules["quiet"] == {"on": True, "from": "07:05", "to": "22:00"}
    with pytest.raises(ValueError):
        pp.validate({"quiet": {"on": True, "from": "soon", "to": "07:00"}})


class _Settings:
    def __init__(self):
        self.saved = {}

    async def get(self, key, default=None):
        return self.saved.get(key, default)

    async def set(self, key, value, actor="user"):
        self.saved[key] = value
        return value


def test_the_rules_routes(monkeypatch):
    from backend.api import assist_routes
    from backend.container import container

    settings = _Settings()
    monkeypatch.setitem(container.services, "settings_store", settings)
    shown = _run(assist_routes.push_rules(user={}))
    assert [g["key"] for g in shown["groups"]] == list(pp.GROUPS)
    assert all(shown["rules"]["groups"].values()) and shown["rules"]["quiet"]["on"] is False
    body = assist_routes.PhoneRules(groups={"messages": False}, quiet={"on": True, "from": "21:30", "to": "06:45"},
                                    away_only=True)
    saved = _run(assist_routes.push_rules_set(body, user={}))
    assert saved["rules"]["groups"]["messages"] is False and saved["rules"]["away_only"] is True
    assert settings.saved[pp.SETTING]["quiet"] == {"on": True, "from": "21:30", "to": "06:45"}
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        _run(assist_routes.push_rules_set(assist_routes.PhoneRules(quiet={"on": True, "from": "x", "to": "y"}),
                                          user={}))


def test_the_container_asks_before_sending_and_the_tap_carries_the_address():
    source = (ROOT / "backend" / "container.py").read_text(encoding="utf-8")
    assert "phone_push.decide(" in source and "url=phone_push.opens(record)" in source
    notes = (ROOT / "backend" / "core" / "notifications.py").read_text(encoding="utf-8")
    assert '"digest": True' in notes
    sw = (ROOT / "frontend" / "public" / "sw.js").read_text(encoding="utf-8")
    assert "data.url.startsWith('/')" in sw and "type: 'jarvis:open'" in sw
    opener = (ROOT / "frontend" / "src" / "lib" / "notificationOpen.ts").read_text(encoding="utf-8")
    assert "'jarvis:open'" in opener and "'reminders'" in opener and "searchParams.delete('open')" in opener
    assert "openFromNotifications()" in (ROOT / "frontend" / "src" / "main.tsx").read_text(encoding="utf-8")
    panel = (ROOT / "frontend" / "src" / "components" / "panels" / "PhoneNotifications.tsx").read_text(encoding="utf-8")
    assert "/push/rules" in panel and "Quiet hours" in panel and "Only while I’m away from the PC" in panel
