"""JARVIS speaking up by itself: an important email, a meeting about to start (services/announcer.py)."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Dict, List

import pytest

from backend.core.events import Events, bus
from backend.services.announcer import EVENT, Announcer, in_quiet_hours, line_for
from backend.services.mail_watch import MailWatch

AFTERNOON = datetime(2026, 12, 10, 14, 0)
NIGHT = datetime(2026, 12, 10, 23, 15)
EARLY = datetime(2026, 12, 10, 6, 0)

MAIL = {"id": "ntf_1", "source": "mail", "title": "📬 Important email",
        "say": "You've got an important email from Sam: the lease."}


class Speaker:
    def __init__(self, enabled: bool = True, works: bool = True):
        self.enabled = enabled
        self.works = works
        self.said: List[str] = []

    async def say(self, text: str) -> bool:
        self.said.append(text)
        return self.works


class Heard:
    """What went to the JARVIS pages (the phone)."""

    def __init__(self):
        self.events: List[Dict[str, Any]] = []
        self._off = bus.subscribe(EVENT, self._on)

    async def _on(self, event):
        self.events.append(event.data)

    def close(self):
        self._off()


async def settle():
    for _ in range(6):
        await asyncio.sleep(0.01)


@pytest.fixture
async def heard():
    h = Heard()
    yield h
    h.close()


def make(settings_store, state=None, speaker=None):
    state = state if state is not None else {"busy": "", "away": False}

    async def attention():
        return state

    services: Dict[str, Any] = {"pc_speaker": speaker if speaker is not None else Speaker()}
    return Announcer(services, settings_store, attention), services


# -- what's said ----------------------------------------------------------------------------
def test_what_is_said():
    on = {"on": True, "mail": True, "calendar": True, "details": True}
    assert line_for(MAIL, on) == "You've got an important email from Sam: the lease."
    assert line_for(MAIL, {**on, "details": False}) == "You've got an important email.", "who it's from stays private"
    assert line_for(MAIL, {**on, "mail": False}) == ""
    assert line_for({**MAIL, "source": "jarvis"}, on) == "", "only the kinds that are meant to speak"
    assert line_for({**MAIL, "say": ""}, on) == "", "a notification with no line to say stays a notification"


def test_quiet_hours_run_over_midnight():
    settings = {"quiet_from": "22:30", "quiet_to": "07:30"}
    assert in_quiet_hours(settings, NIGHT) and in_quiet_hours(settings, EARLY)
    assert not in_quiet_hours(settings, AFTERNOON)
    assert not in_quiet_hours({"quiet_from": "09:00", "quiet_to": "09:00"}, AFTERNOON), "the same time twice is none"
    assert in_quiet_hours({"quiet_from": "13:00", "quiet_to": "15:00"}, AFTERNOON)


def test_how_new_mail_is_put():
    one = [{"from": "Sam Lee <sam@example.com>", "subject": "The lease", "urgent": False}]
    assert MailWatch.spoken(one) == "You've got an important email from Sam Lee: The lease."
    two = [{"from": "Power Co", "subject": "Your bill", "urgent": False},
           {"from": "Sam", "subject": "Need this today", "urgent": True}]
    assert MailWatch.spoken(two) == ("You've got 2 important emails, one from Sam about Need this today, "
                                     "and it needs an answer today."), "the urgent one leads"
    assert MailWatch.spoken([]) == ""


# -- where it's said --------------------------------------------------------------------------
async def test_at_the_pc_the_pcs_speakers_say_it(settings_store, heard):
    announcer, services = make(settings_store)
    assert await announcer.announce(MAIL, now=AFTERNOON) == "pc"
    assert services["pc_speaker"].said == [MAIL["say"]]
    await settle()
    assert heard.events == [], "not said twice: the pages stay quiet"


async def test_away_the_phone_says_it(settings_store, heard):
    announcer, services = make(settings_store, {"busy": "", "away": True})
    assert await announcer.announce(MAIL, now=AFTERNOON) == "app"
    await settle()
    assert services["pc_speaker"].said == [], "nobody's at the desk"
    assert heard.events == [{"text": MAIL["say"], "where": "app", "pc_too": False, "id": "ntf_1"}], \
        "a JARVIS page left open on the PC stays quiet"


async def test_no_speakers_on_the_pc_and_the_page_there_says_it(settings_store, heard):
    announcer, _ = make(settings_store, speaker=Speaker(works=False))
    assert await announcer.announce(MAIL, now=AFTERNOON) == "app"
    await settle()
    assert heard.events[0]["pc_too"] is True


@pytest.mark.parametrize("state", [{"busy": "on a call", "away": False}, {"busy": "playing Rocket League", "away": False},
                                   {"busy": "in a focus session", "away": False}])
async def test_quiet_when_busy(settings_store, heard, state):
    announcer, services = make(settings_store, state)
    assert await announcer.announce(MAIL, now=AFTERNOON) == ""
    await settle()
    assert services["pc_speaker"].said == [] and heard.events == []


async def test_quiet_at_night_and_with_voice_off(settings_store, heard):
    announcer, services = make(settings_store)
    assert await announcer.announce(MAIL, now=NIGHT) == ""
    await settings_store.set("voice", {"enabled": False}, actor="test")
    assert await announcer.announce(MAIL, now=AFTERNOON) == ""
    await settle()
    assert services["pc_speaker"].said == [] and heard.events == []


async def test_switches(settings_store):
    announcer, services = make(settings_store)
    await announcer.change(mail=False)
    assert await announcer.announce(MAIL, now=AFTERNOON) == ""
    await announcer.change(mail=True, details=False)
    await announcer.announce(MAIL, now=AFTERNOON)
    assert services["pc_speaker"].said == ["You've got an important email."]
    await announcer.change(on=False)
    assert await announcer.announce(MAIL, now=AFTERNOON) == ""
    await announcer.change(quiet_from="1:05", quiet_to="06:00")
    assert (await announcer.settings())["quiet_from"] == "01:05"
    with pytest.raises(ValueError):
        await announcer.change(quiet_from="late")


# -- end to end: a notification with a line to say ---------------------------------------------
async def test_a_notification_with_a_line_is_said_as_it_arrives(settings_store, notifications, monkeypatch):
    from backend.services import announcer as module

    monkeypatch.setattr(module, "in_quiet_hours", lambda settings, now=None: False)
    announcer, services = make(settings_store)
    announcer.start()
    try:
        await notifications.create(title="📬 Important email", body="• Sam: “the lease”", source="mail",
                                   say=MAIL["say"])
        await notifications.create(title="Backup finished", source="jarvis")
        await settle()
        assert services["pc_speaker"].said == [MAIL["say"]], "only the one with a line to say"
        listed = await notifications.list()
        assert all("say" not in row for row in listed), "the spoken line isn't stored"
    finally:
        announcer.stop()


async def test_a_catch_up_after_a_call_is_not_read_out(settings_store):
    announcer, services = make(settings_store)
    await announcer._on_notification(type("E", (), {"data": {**MAIL, "was_held": "on a call", "quiet": True}})())
    assert services["pc_speaker"].said == []


# -- the inbox, checked often and cheaply --------------------------------------------------------
class Inbox:
    connected = True

    def __init__(self):
        self.status = "INBOX (UIDNEXT 10 UIDVALIDITY 1 MESSAGES 9)"

    async def newest(self):
        return self.status


async def test_new_mail_is_noticed_between_full_looks(settings_store):
    inbox = Inbox()
    watch = MailWatch({"email": inbox}, settings_store)
    assert await watch._arrived() is False, "the first look only learns where the inbox is"
    assert await watch._arrived() is False
    inbox.status = "INBOX (UIDNEXT 11 UIDVALIDITY 1 MESSAGES 10)"
    assert await watch._arrived() is True
    assert await watch._arrived() is False
    await watch.set_enabled(False)
    inbox.status = "INBOX (UIDNEXT 12 UIDVALIDITY 1 MESSAGES 11)"
    assert await watch._arrived() is False, "watching switched off: no looking"


# -- words ------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, args", [
    ("stop announcing emails", {"what": "mail", "on": False}),
    ("don't read out my emails", {"what": "mail", "on": False}),
    ("stop saying when an email comes in", {"what": "mail", "on": False}),
    ("announce important emails", {"what": "mail", "on": True}),
    ("tell me when an important email comes in", {"what": "mail", "on": True}),
    ("stop announcing meetings", {"what": "calendar", "on": False}),
    ("stop speaking up", {"what": "all", "on": False}),
    ("don't talk unless I ask", {"what": "all", "on": False}),
    ("you can speak up again", {"what": "all", "on": True}),
    ("don't say who emails are from", {"details": False}),
    ("keep announcements private", {"details": False}),
    ("you can say who emails are from again", {"details": True}),
    ("announcement quiet hours from 11pm to 7am", {"quiet_from": "23:00", "quiet_to": "07:00"}),
    ("don't announce after 10pm", {"quiet_from": "22:00", "quiet_to": "07:30"}),
    ("what do you announce?", {}),
])
def test_words(said, args):
    from backend.ai.tools.personal_assistant_tools import personal_said

    assert personal_said(said) == ("announcements", args)


@pytest.mark.parametrize("said", ["what are my quiet hours", "stop watching my email", "any important emails",
                                  "stop talking", "announce it on discord"])
def test_not_these(said):
    from backend.ai.tools.personal_assistant_tools import personal_said

    found = personal_said(said)
    assert found is None or found[0] != "announcements"


async def test_the_tool(registry, settings_store):
    from backend.ai.tools import personal_assistant_tools

    personal_assistant_tools.register(registry)
    announcer, _ = make(settings_store)
    registry.context._services["announcer"] = announcer
    told = await registry.dispatch("announcements", {})
    assert told.ok and "an important email comes in and a meeting is 15 minutes away" in told.message
    off = await registry.dispatch("announcements", {"what": "mail", "on": False})
    assert off.ok and off.message.startswith("I'll stop saying important emails out loud.")
    assert (await announcer.settings())["mail"] is False and (await announcer.settings())["on"] is True
    private = await registry.dispatch("announcements", {"details": False})
    assert "not who it's from" in private.message
    none = await registry.dispatch("announcements", {"what": "all", "on": False})
    assert "I won't speak up by myself" in none.message and "you can speak up again" in none.message
    back = await registry.dispatch("announcements", {"what": "all", "on": True})
    state = await announcer.settings()
    assert back.ok and state["on"] and state["mail"] and state["calendar"]
    bad = await registry.dispatch("announcements", {"quiet_from": "late", "quiet_to": "07:00"})
    assert not bad.ok and "22:30" in bad.message
