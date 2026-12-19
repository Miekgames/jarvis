"""What's due soon for school, from the mail (2.5): services/school_due.py, the widget and "what's due this week?"."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.ai.tools import build_registry
from backend.ai.tools.personal_assistant_tools import personal_said
from backend.api import widget_routes
from backend.api.deps import current_user
from backend.services import school_due
from backend.services.mail_watch import MailWatch

TODAY = date(2026, 12, 14)                       # a Monday


def mail(subject, text="", sent="2026-12-14T09:00:00", address="no-reply@classroom.google.com", name="Google Classroom", bulk=False, uid="1"):
    return {"id": f"i.1.{uid}", "subject": subject, "text": text, "date": sent, "from": name, "from_address": address, "bulk": bulk}


def due(*messages, **kw):
    return [(i["title"], i["due"], i["time"], i["course"]) for i in school_due.soon(messages, TODAY, **kw)]


# -- reading one email -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("message, wanted", [
    (mail('New assignment: "Chapter 5 worksheet"', "Ms. Lee posted a new assignment in Biology P3\nDue: Dec 17, 11:59 PM\nOpen"),
     ("Chapter 5 worksheet", "2026-12-17", "23:59", "Biology P3")),
    (mail("Due tomorrow: “Essay draft”", "Your work is due tomorrow, Dec 15"), ("Essay draft", "2026-12-15", "", "")),
    (mail("Assignment Created - Essay 2, ENGL 101", "due: Dec 18 at 11:59pm\nClick to view", address="notifications@instructure.com"),
     ("Essay 2", "2026-12-18", "23:59", "ENGL 101")),
    (mail("Reminder: lab report due Friday", "Hi class, the lab report is due Friday at noon. Bring two copies.", address="slee@lincoln.k12.il.us", name="S. Lee"),
     ("lab report", "2026-12-18", "12:00", "")),
    (mail("Math homework", "Students: page 42 is due by 5 pm on Wednesday.", address="sam@example.com", name="Sam"),
     ("Math homework", "2026-12-16", "17:00", "")),
    (mail("History project", "The project for class is due 12/16.", address="sam@example.com"), ("History project", "2026-12-16", "", "")),
])
def test_what_is_due(message, wanted):
    assert due(message) == [wanted]


@pytest.mark.parametrize("message", [
    mail("Your bill is due Friday", "Amount due: $40 by Friday", address="billing@power.example.com"),
    mail("DIY project sale", "Every project kit: class starts now, offer due to end Friday", address="deals@shop.example.com", bulk=True),
    mail("New announcement", "Ms. Lee posted a new announcement in Biology: bring a coat on Friday"),
    mail("Test results", "Students did well. Next class on Friday.", address="slee@lincoln.k12.il.us"),
    mail("Essay 1", "The essay was due Dec 2 and the next class is in January", sent="2026-11-30T09:00:00"),
    mail("New assignment: “Spring project”", "Due: Mar 3", address="no-reply@classroom.google.com"),
])
def test_what_is_not(message):
    assert due(message) == []


def test_a_day_counts_from_when_the_email_was_sent():
    old = mail("Due tomorrow: “Poster”", "due tomorrow", sent="2026-12-10T09:00:00")
    assert due(old) == [], "tomorrow was Friday the 11th"
    assert due(mail("Reading", "The reading for class is due Wednesday", sent="2026-12-13T20:00:00", address="a@school.edu")) == [("Reading", "2026-12-16", "", "")]
    assert due(mail("Paper", "The paper is due Friday, Dec 18", sent="2026-12-03T20:00:00", address="a@school.edu"))[0][1] == "2026-12-18"
    assert due(mail("Paper", "The paper is due next Friday", sent="2026-12-08T20:00:00", address="a@school.edu"))[0][1] == "2026-12-18"


def test_the_newest_email_about_it_counts():
    first = mail("Assignment Created - Essay 2, ENGL 101", "due: Dec 15 at 11:59pm", sent="2026-12-01T09:00:00", address="n@instructure.com")
    moved = mail("Assignment Due Date Changed: Essay 2, ENGL 101", "The due date for the assignment, Essay 2, for the course, ENGL 101, has changed. New due date: Dec 18 at 11:59pm",
                 sent="2026-12-10T09:00:00", address="n@instructure.com")
    assert due(first, moved) == [("Essay 2", "2026-12-18", "23:59", "ENGL 101")] == due(moved, first)
    handed_in = mail("Assignment Graded: Essay 2, ENGL 101", "Your assignment has been graded", sent="2026-12-12T09:00:00", address="n@instructure.com")
    assert due(first, moved, handed_in) == []


def test_the_soonest_first_and_a_round_up_line_by_line():
    weekly = mail("Your work this week", "Hello!\n- Poster: due Thursday\n- Spelling list, due tomorrow\n- Book report due Dec 30\nSee you", address="office@oakwoodschool.org")
    other = mail('New assignment: "Map"', "Due Dec 16", uid="2")
    assert [(t, d) for t, d, _a, _c in due(weekly, other)] == [("Spelling list", "2026-12-15"), ("Map", "2026-12-16"), ("Poster", "2026-12-17")]
    assert "Book report" in [t for t, *_ in due(weekly, days=20)]


def test_my_own_mail_and_broken_mail_are_left_out():
    mine = mail("Homework", "homework for class is due Friday", address="me@example.com")
    assert due(mine, own=["Me@example.com"]) == [] and due(mine)
    assert due({"subject": None, "text": None, "date": "", "from_address": None}) == []


# -- the words ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words", [
    "what's due this week?", "What’s due soon", "what homework do I have", "what homework is due tomorrow", "any homework due this week?",
    "do I have any assignments due", "what school work is due", "what assignments are due this week", "is anything due tomorrow?",
    "do I have homework", "when is my homework due",
])
def test_the_words(words):
    assert personal_said(words)[0] == "due_soon", words


@pytest.mark.parametrize("words", ["what bills are due", "when is the rent due", "help me with my homework", "remind me my essay is due friday"])
def test_other_things_are_left_alone(words):
    said = personal_said(words)
    assert said is None or said[0] != "due_soon"


# -- the widget and the command ----------------------------------------------------------------------------------
class Account:
    connected, address = True, "me@example.com"

    def __init__(self, messages=(), provider="gmail"):
        self.messages, self.provider, self.asked, self.trouble = list(messages), provider, [], None

    def describe(self):
        return {"provider": self.provider}

    async def search(self, query, limit=15, full=False):
        self.asked.append(query)
        if self.trouble:
            raise self.trouble
        return {"messages": self.messages}

    async def inbox(self, unread_only=False, limit=15, full=False):
        self.asked.append("inbox")
        return {"messages": self.messages}


@pytest.fixture
async def page(settings_store, monkeypatch):
    services = {"settings_store": settings_store, "email": Account(), "permissions": SimpleNamespace(allowed=lambda name: name != services.get("off"), require=lambda _n: None)}
    services["mail_watch"] = MailWatch(services, settings_store)
    monkeypatch.setattr(widget_routes.container, "get", lambda name: services.get(name))
    app = FastAPI()
    app.include_router(widget_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(client=client, services=services)


def _soon_mail():
    from datetime import datetime, timedelta

    now = datetime.now()
    day = now + timedelta(days=2)
    return mail('New assignment: "Map"', f"Ms. Lee posted a new assignment in Geography\nDue: {day.strftime('%b')} {day.day}, 3:00 PM", sent=now.isoformat())


async def test_the_widget_reads_the_mail_at_most_every_half_hour(page):
    account = page.services["email"]
    account.messages = [_soon_mail()]
    for _ in range(3):
        got = (await page.client.get("/api/widgets/due")).json()
    assert got["ok"] and [i["title"] for i in got["due"]] == ["Map"] and got["due"][0]["course"] == "Geography" and got["due"][0]["time"] == "15:00"
    assert len(account.asked) == 1 and "classroom.google.com" in account.asked[0] and got["days"] == school_due.DAYS
    account.messages = []
    page.services["mail_watch"]._due_at = 0.0               # new mail came in
    assert (await page.client.get("/api/widgets/due")).json()["due"] == []


async def test_it_says_why_it_cannot(page):
    page.services["email"].trouble = RuntimeError("the line is busy")
    got = (await page.client.get("/api/widgets/due")).json()
    assert not got["ok"] and "the line is busy" in got["message"]
    page.services["email"].connected = False
    got = (await page.client.get("/api/widgets/due")).json()
    assert got == {"ok": False, "connect": True, "message": "Connect your email and school work that's due shows here."}
    page.services["off"] = "email.read"
    assert "Permissions" in (await page.client.get("/api/widgets/due")).json()["message"]


async def test_asked_in_words(page):
    registry, account = build_registry({k: v for k, v in page.services.items() if k != "permissions"}), page.services["email"]
    account.provider, account.messages = "outlook", [_soon_mail()]
    said = await registry.dispatch("due_soon", {})
    assert said.ok and "Map" in said.message and "Geography" in said.message and account.asked == ["inbox"]
    account.messages = []
    assert "only know what your email says" in (await registry.dispatch("due_soon", {})).message
