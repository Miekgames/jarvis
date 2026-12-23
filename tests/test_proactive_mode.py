"""Proactive mode (3.0): JARVIS speaks up by itself when something needs the owner (services/needs_you.py and
the new kinds in services/announcer.py)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import pytest

from backend.core.util import iso
from backend.services import needs_you as module
from backend.services.announcer import DEFAULTS, KINDS, Announcer, kind_of, line_for
from backend.services.needs_you import NeedsYou

AFTERNOON = datetime(2026, 12, 10, 16, 0).astimezone()
MORNING = datetime(2026, 12, 10, 9, 0).astimezone()
NIGHT = datetime(2026, 12, 10, 23, 15).astimezone()


class Speaker:
    enabled = True

    def __init__(self):
        self.said: List[str] = []

    async def say(self, text):
        self.said.append(text)
        return True


class Mail:
    def __init__(self, due):
        self.due, self.asked = due, 0

    def connected(self):
        return True

    async def due_soon(self, days=7, refresh=False):
        self.asked += 1
        return {"connected": True, "due": self.due}


def make(db, settings_store, state=None, mail=None, disk=(500e9, 100e9, 400e9)):
    state = state if state is not None else {"busy": "", "away": False}

    async def attention():
        return state

    speaker = Speaker()
    services: Dict[str, Any] = {"pc_speaker": speaker, "db": db}
    if mail is not None:
        services["mail_watch"] = mail
    announcer = Announcer(services, settings_store, attention)
    return NeedsYou(services, settings_store, announcer, disk=lambda drive: disk), speaker, services


async def _ask(db, summary, at):
    await db.execute("INSERT INTO confirmations (id, ts, tool, summary, status) VALUES (?,?,?,?, 'pending')",
                     (f"cf{summary[:4]}{at.minute}", iso(at.astimezone(timezone.utc)), "send_email", summary))


# -- the kinds ------------------------------------------------------------------------------------------------------
def test_every_kind_has_a_switch_and_starts_on():
    assert set(KINDS) == {"mail", "calendar", "work", "waiting", "due", "pc", "security", "weather", "dj"}
    assert all(DEFAULTS[k] is True for k in KINDS) and DEFAULTS["on"] is True


@pytest.mark.parametrize("source, kind", [("tasks", "work"), ("research", "work"), ("project", "work"), ("agents", "work"),
                                          ("remote", "work"), ("security", "security"), ("guardian", "security"),
                                          ("mail", "mail"), ("jarvis", ""), ("automation", "")])
def test_which_kind_a_notification_is(source, kind):
    assert kind_of({"source": source}) == kind


def test_only_a_line_to_say_is_said_and_its_switch_counts():
    on = dict(DEFAULTS)
    done = {"source": "research", "say": "Your research on solar panels is done."}
    assert line_for(done, on) == "Your research on solar panels is done."
    assert line_for(done, {**on, "work": False}) == ""
    assert line_for({**done, "say": ""}, on) == "", "a task JARVIS started for itself has no line"
    assert line_for(done, {**on, "details": False}) == done["say"], "details is about who emails are from"


def test_finished_work_is_said_only_for_what_was_asked_for_in_a_chat():
    """The task engine gives a finished task a line to say only when it was asked for in a conversation."""
    from backend.tasks import engine

    source = open(engine.__file__, encoding="utf-8").read()
    assert 'say=f"Your task {truncate(record[\'name\'], 80)} is done." if record.get("conversation_id") else ""' in source
    assert "didn't work. It's in Tasks." in source


@pytest.mark.parametrize("path, words", [
    ("backend/tasks/handlers/research.py", "is done."),
    ("backend/tasks/handlers/project.py", "The report is in the chat."),
    ("backend/intelligence/agents.py", "Your agents have finished."),
    ("backend/services/download_watch.py", "It looks dangerous."),
    ("backend/security/guardian.py", "I stopped one of the agents."),
])
def test_each_maker_gives_a_line(path, words):
    assert words in open(path, encoding="utf-8").read()


async def test_a_finished_research_is_said_as_it_arrives(db, settings_store, notifications, monkeypatch):
    from backend.services import announcer as announcer_module

    monkeypatch.setattr(announcer_module, "in_quiet_hours", lambda settings, now=None: False)
    needs, speaker, _ = make(db, settings_store)
    needs.announcer.start()
    try:
        await notifications.create(title="Research finished: solar panels", source="research",
                                   say="Your research on solar panels is done.")
        await notifications.create(title="Task finished: tidy the cache", source="tasks", say="")
        for _ in range(6):
            await asyncio.sleep(0.01)
        assert speaker.said == ["Your research on solar panels is done."]
    finally:
        needs.announcer.stop()


# -- an OK it's waiting for ------------------------------------------------------------------------------------------
async def test_an_ok_waiting_a_while_is_said_once(db, settings_store):
    needs, speaker, _ = make(db, settings_store)
    now = datetime.now().astimezone().replace(hour=14)
    await _ask(db, "Send the email to Sam about the lease", now - timedelta(seconds=30))
    assert await needs.look(now) == [], "a moment isn't long: the card was just shown"
    later = now + timedelta(minutes=2)
    said = await needs.look(later)
    assert said == ["I'm waiting for your OK: Send the email to Sam about the lease"]
    assert speaker.said == said
    assert await needs.look(later + timedelta(minutes=2)) == [], "once"
    # A restart doesn't say it again.
    again, speaker2, _ = make(db, settings_store)
    assert await again.look(later + timedelta(minutes=4)) == [] and speaker2.said == []


async def test_it_never_answers_the_ok(db, settings_store):
    needs, _, _ = make(db, settings_store)
    now = datetime.now().astimezone().replace(hour=14)
    await _ask(db, "Delete the old photos", now - timedelta(minutes=5))
    await needs.look(now)
    assert await db.fetch_value("SELECT status FROM confirmations") == "pending"


async def test_an_old_or_answered_ok_isnt_said(db, settings_store):
    needs, speaker, _ = make(db, settings_store)
    now = datetime.now().astimezone().replace(hour=14)
    await _ask(db, "Very old", now - timedelta(hours=5))
    await _ask(db, "Answered", now - timedelta(minutes=5))
    await db.execute("UPDATE confirmations SET status = 'approved' WHERE summary = 'Answered'")
    assert await needs.look(now) == [] and speaker.said == []


async def test_while_busy_it_waits_and_says_it_after(db, settings_store):
    state = {"busy": "on a call", "away": False}
    needs, speaker, _ = make(db, settings_store, state)
    now = datetime.now().astimezone().replace(hour=14)
    await _ask(db, "Send it", now - timedelta(minutes=3))
    assert await needs.look(now) == [] and speaker.said == []
    state["busy"] = ""
    assert await needs.look(now + timedelta(minutes=2)) == ["I'm waiting for your OK: Send it"]


async def test_away_it_goes_to_the_phone(db, settings_store):
    from backend.core.events import bus
    from backend.services.announcer import EVENT

    heard = []

    async def on(event):
        heard.append(event.data)

    off = bus.subscribe(EVENT, on)
    try:
        needs, speaker, _ = make(db, settings_store, {"busy": "", "away": True})
        now = datetime.now().astimezone().replace(hour=14)
        await _ask(db, "Send it", now - timedelta(minutes=3))
        await needs.look(now)
        for _ in range(6):
            await asyncio.sleep(0.01)
        assert speaker.said == [] and heard and heard[0]["text"] == "I'm waiting for your OK: Send it"
    finally:
        off()


# -- homework due tomorrow ---------------------------------------------------------------------------------------------
async def test_homework_due_tomorrow_in_the_afternoon(db, settings_store, notifications):
    tomorrow = (AFTERNOON.date() + timedelta(days=1)).isoformat()
    later = (AFTERNOON.date() + timedelta(days=4)).isoformat()
    mail = Mail([{"title": "Essay on Macbeth", "course": "English", "due": tomorrow, "time": "9:00"},
                 {"title": "Lab report", "course": "", "due": later, "time": ""}])
    needs, speaker, services = make(db, settings_store, mail=mail)
    services["notifications"] = notifications
    assert await needs.look(MORNING) == [], "not in the morning"
    said = await needs.look(AFTERNOON)
    assert said == ["Essay on Macbeth for English is due tomorrow at 9:00."], "only what's due tomorrow"
    assert await needs.look(AFTERNOON + timedelta(hours=1)) == [], "once"
    listed = await notifications.list()
    assert any(n["title"] == "Due tomorrow" and "Macbeth" in n["body"] for n in listed), "it's on the list too"


async def test_no_mail_no_homework(db, settings_store):
    needs, _, _ = make(db, settings_store)
    assert await needs.due(AFTERNOON) == []


# -- running out of space ------------------------------------------------------------------------------------------------
async def test_the_pc_running_out_of_space_once_a_day(db, settings_store):
    needs, speaker, _ = make(db, settings_store, disk=(500e9, 497e9, 3.2e9))
    said = await needs.look(AFTERNOON)
    assert len(said) == 1 and "almost full: 3.2 GB left" in said[0]
    assert await needs.look(AFTERNOON + timedelta(hours=2)) == []
    assert len(await needs.look(AFTERNOON + timedelta(days=1))) == 1, "and the next day, if it still is"


async def test_plenty_of_space_says_nothing(db, settings_store):
    needs, _, _ = make(db, settings_store, disk=(2000e9, 1000e9, 1000e9))
    assert await needs.space(AFTERNOON) == []
    small, _, _ = make(db, settings_store, disk=(60e9, 56e9, 4e9))       # under 5 GB
    assert await small.space(AFTERNOON)


# -- the switches and the rules ------------------------------------------------------------------------------------------
async def test_each_switch_and_the_main_one(db, settings_store):
    needs, speaker, _ = make(db, settings_store, disk=(500e9, 497e9, 3e9))
    now = datetime.now().astimezone().replace(hour=14)
    await _ask(db, "Send it", now - timedelta(minutes=3))
    await needs.announcer.change(pc=False)
    said = await needs.look(now)
    assert said == ["I'm waiting for your OK: Send it"], "the space one is off"
    await needs.announcer.change(on=False)
    await _ask(db, "Another", now - timedelta(minutes=4))
    assert await needs.look(now + timedelta(minutes=5)) == [], "proactive mode off: nothing"


async def test_quiet_hours(db, settings_store):
    needs, speaker, _ = make(db, settings_store, disk=(500e9, 497e9, 3e9))
    assert await needs.look(NIGHT) == [] and speaker.said == []


async def test_what_was_said_is_forgotten_after_a_few_days(db, settings_store):
    needs, _, _ = make(db, settings_store)
    old = (AFTERNOON - timedelta(days=5)).isoformat()
    await settings_store.set(module.SAID, {"waiting:old": old, "disk:x": AFTERNOON.isoformat()}, actor="test")
    await needs.look(AFTERNOON)
    kept = await settings_store.get(module.SAID, {})
    assert "waiting:old" not in kept and "disk:x" in kept


# -- the words and the tool ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, args", [
    ("turn on proactive mode", {"what": "all", "on": True}),
    ("proactive mode off", {"what": "all", "on": False}),
    ("stop being proactive", {"what": "all", "on": False}),
    ("be proactive", {"what": "all", "on": True}),
    ("is proactive mode on?", {}),
    ("stop telling me when my research is done", {"what": "work", "on": False}),
    ("tell me when my tasks finish", {"what": "work", "on": True}),
    ("don't tell me about homework", {"what": "due", "on": False}),
    ("stop telling me when the PC is running out of space", {"what": "pc", "on": False}),
    ("tell me when you're waiting for my OK", {"what": "waiting", "on": True}),
    ("tell me when homework is due tomorrow", {"what": "due", "on": True}),
    ("stop telling me about security warnings", {"what": "security", "on": False}),
])
def test_words(said, args):
    from backend.ai.tools.personal_assistant_tools import personal_said

    assert personal_said(said) == ("announcements", args)


@pytest.mark.parametrize("said, args", [
    ("stop telling me when my PC is full", {"what": "pc", "on": False}),
    ("stop telling me about homework", {"what": "due", "on": False}),
    ("turn off proactive mode", {"what": "all", "on": False}),
])
async def test_the_words_reach_it_before_the_other_commands(said, args):
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said(said, None) == ("announcements", args)


def test_a_loop_is_still_stopped_by_name():
    from backend.ai.tools.loop_tools import loop_said

    assert loop_said("stop reminding me to drink water") == ("stop_loop", {"what": "drink water"})


def test_when_is_it_due_is_a_question():
    from backend.ai.tools.personal_assistant_tools import personal_said

    assert personal_said("tell me when my homework is due") == ("due_soon", {"days": 7})


@pytest.mark.parametrize("said", ["stop telling me about new jarvis stuff", "tell me when the pizza is done",
                                  "stop telling me jokes", "tell me about my homework", "what homework is due"])
def test_not_these(said):
    from backend.ai.tools.personal_assistant_tools import personal_said

    found = personal_said(said)
    assert found is None or found[0] != "announcements"


async def test_the_tool_turns_one_off_and_says_how_it_is(registry, db, settings_store):
    from backend.ai.tools import personal_assistant_tools

    personal_assistant_tools.register(registry)
    needs, _, _ = make(db, settings_store)
    registry.context._services["announcer"] = needs.announcer
    told = await registry.dispatch("announcements", {})
    assert told.message.startswith("Proactive mode is on. I say out loud when")
    assert "I'm waiting for your OK" in told.message and "homework is due tomorrow" in told.message
    off = await registry.dispatch("announcements", {"what": "due", "on": False})
    assert off.ok and off.message.startswith("I'll stop saying homework due tomorrow out loud.")
    assert (await needs.announcer.settings())["due"] is False
    none = await registry.dispatch("announcements", {"what": "all", "on": False})
    assert none.message.startswith("Proactive mode is off")


def test_the_voice_settings_have_the_switches():
    panel = open("frontend/src/components/panels/VoicePanel.tsx", encoding="utf-8").read()
    for field in ("work", "waiting", "due", "pc", "security"):
        assert f"row('{field}'," in panel
    assert "Proactive mode: speaking up by itself" in panel


def test_it_is_on_the_help_list():
    from backend.services.help import SECTIONS

    assert any(line.say == "turn on proactive mode" for section in SECTIONS for line in section.lines)
