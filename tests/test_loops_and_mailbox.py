"""Loops (any task, again and again) and JARVIS's own mailbox (drafts the owner approves)."""
from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend.ai.tools.loop_tools import loop_said
from backend.services.loops import Loops, describe, hours_said, until_said, within


# -- loops ---------------------------------------------------------------------------

def test_any_recurring_task_is_a_loop():
    assert loop_said("remind me to drink water every hour") == (
        "start_loop", {"what": "drink water", "kind": "notify", "when": "every hour"})
    assert loop_said("every morning at 8, summarise my unread emails") == (
        "start_loop", {"what": "summarise my unread emails", "kind": "command", "when": "every morning at 8"})
    assert loop_said("check if my website is up every 2 hours until 5pm") == (
        "start_loop", {"what": "check if my website is up", "kind": "command", "when": "every 2 hours",
                       "until": "until 5pm"})
    assert loop_said("every 45 minutes tell me to stand up, between 9 and 5")[1]["between"] == "09:00-17:00"
    assert loop_said("pause the water loop") == ("pause_loop", {"what": "water", "paused": True})
    assert loop_said("stop reminding me to drink water") == ("stop_loop", {"what": "drink water"})
    # Not loops: questions, things the owner does, fixed-time reminders, research watches.
    for said in ("what happens every day at 8?", "I go to the gym every Monday",
                 "every weekday at 7:30 tell me to stretch", "remind me at 7 to call Dad",
                 "research AI news every Monday at 9 and tell me what changed"):
        assert loop_said(said) is None, said


def test_hours_and_endings():
    assert hours_said("between 9 and 5") == ("09:00", "17:00")
    assert hours_said("from 10pm to 6am") == ("22:00", "06:00")
    assert hours_said("all day") == ("", "")
    now = datetime(2026, 11, 28, 14, 0)
    assert until_said("until 5pm", now) == ("2026-11-28T17:00", -1)
    assert until_said("for the next 3 hours", now) == ("2026-11-28T17:00", -1)
    assert until_said("10 times", now) == ("", 10)
    assert within(datetime(2026, 11, 28, 23, 30), "22:00", "06:00")
    assert not within(datetime(2026, 11, 28, 3, 0), "08:00", "22:00")


async def test_a_loop_runs_in_its_hours_and_ends_by_itself(db, scheduler, settings_store):
    loops = Loops(db, scheduler, settings_store)
    water = await loops.create("drink water", every_s=3600, kind="notify")
    schedule = await scheduler.get(water["schedule_id"])
    assert schedule["kind"] == "interval" and schedule["action"] == {"kind": "loop", "loop_id": water["id"]}
    assert "8am to 10pm" in describe(water)
    assert await loops.due(water["id"], datetime(2026, 11, 28, 3, 0)) is None        # asleep at 3am
    assert (await loops.due(water["id"], datetime(2026, 11, 28, 10, 0)))["runs"] == 1
    assert (await loops.get(water["id"]))["skipped"] == 1

    twice = await loops.create("take a screenshot", every_s=600, times=2)
    assert await loops.due(twice["id"], datetime(2026, 11, 28, 10, 0))
    last = await loops.due(twice["id"], datetime(2026, 11, 28, 10, 10))
    assert last["last_round"] and await loops.get(twice["id"]) == {}, "it stopped after the last time"

    morning = await loops.create("summarise my unread emails", cron="0 8 * * *", says="every day at 08:00")
    assert (await scheduler.get(morning["schedule_id"]))["kind"] == "cron"
    with pytest.raises(ValueError):
        await loops.create("check the stock price", every_s=60)                       # too often for a job
    assert (await loops.find("water"))["id"] == water["id"]
    paused = await loops.set_paused(water["id"], True)
    assert paused["paused"] and not (await scheduler.get(water["schedule_id"]))["enabled"]
    assert await loops.due(water["id"], datetime(2026, 11, 28, 10, 0)) is None


async def test_a_job_loop_only_speaks_up_when_there_is_something(db, scheduler, settings_store, notifications):
    from backend.automations.actions import ActionRunner

    answers = iter(["NOTHING TO REPORT", "Your website is down (503)."])

    class Orchestrator:
        async def ensure_conversation(self, conversation_id=None):
            return "conv_loops"

        async def chat(self, text, conversation_id=None, source="text"):
            assert "repeating check" in text
            yield {"type": "final", "text": next(answers)}

    loops = Loops(db, scheduler, settings_store)
    loop = await loops.create("check if my website is up", every_s=3600, hours=("", ""))
    runner = ActionRunner({"loops": loops, "orchestrator": Orchestrator(), "notifications": notifications})
    quiet = await runner.run({"kind": "loop", "loop_id": loop["id"]})
    told = await runner.run({"kind": "loop", "loop_id": loop["id"]})
    assert quiet["told"] is False and told["told"] is True
    titles = [n["title"] for n in await notifications.list()]
    assert titles == ["🔁 check if my website is up"]


# -- JARVIS's own mailbox --------------------------------------------------------------

class FakeAccount:
    connected = True
    address = "jarvis.helper@example.com"

    def __init__(self, messages):
        self.messages = messages
        self.sent = []

    def describe(self):
        return {"connected": True, "address": self.address}

    async def inbox(self, unread_only=False, limit=15):
        return {"messages": [{"id": k, "date": "2026-11-28T12:00:00+00:00", **{x: v[x] for x in ("subject",)}}
                             for k, v in self.messages.items()]}

    async def read(self, message_id):
        return {"id": message_id, **self.messages[message_id]}

    async def send(self, to, subject, body, cc="", reply_to=""):
        self.sent.append({"to": to, "subject": subject, "body": body, "cc": cc})


FORWARD = ("FYI\n\n---------- Forwarded message ---------\nFrom: Sam Lee <sam@example.org>\n"
           "Date: Fri, 27 Nov 2026\nSubject: Saturday plans\nTo: Owner <owner@example.com>\n\n"
           "Hi! Are you free on Saturday afternoon for the board game night?")


async def test_forwarded_mail_gets_a_draft_that_waits(db, settings_store, notifications):
    from backend.integrations.assistant_mail import AssistantMail

    account = FakeAccount({
        "i:1:1": {"from": "Owner", "from_address": "owner@example.com", "subject": "Fwd: Saturday plans", "body": FORWARD},
        "i:1:2": {"from": "Shop", "from_address": "no-reply@shop.example", "subject": "Deals!", "body": "Big sale. Unsubscribe"},
        "i:1:3": {"from": "Discord", "from_address": "noreply@discord.com", "subject": "Your Discord verification code",
                  "body": "Your code is 482913. It expires in 10 minutes."},
    })
    asked = []

    class Model:
        settings = SimpleNamespace(OWNER_NAME="Tester")

        async def ask(self, prompt, purpose="fast"):
            asked.append(prompt)
            return "Hi Sam, thanks! Tester will confirm Saturday soon.\n\nJARVIS\nAI assistant to Tester"

    mail = AssistantMail(".", db, settings_store, Model(), notifications, account=account)
    # Switched on without the background check, so this test does the checking.
    await settings_store.set("assistant_mail", {"on": True, "owner_address": "owner@example.com"})
    made = await mail.check()
    assert len(made) == 1 and made[0]["reply_to"] == "sam@example.org" and made[0]["subject"] == "Saturday plans"
    assert "never claim to be Tester" in asked[0] and "AI assistant" in asked[0]
    assert account.sent == [], "nothing goes out by itself"
    statuses = {r["message_id"]: (r["status"], r["note"]) for r in await db.fetch_all("SELECT * FROM mail_drafts")}
    assert statuses["i:1:2"][0] == "skipped" and statuses["i:1:3"] == ("code", "482913")
    titles = [n["title"] for n in await notifications.list()]
    assert any(t.startswith("🔑 Code 482913") for t in titles), "the code is passed on at once"

    draft = made[0]
    with pytest.raises(ValueError):
        await mail.send_approved(draft["id"], "a different text than the one approved")
    await mail.send_approved(draft["id"], draft["draft"])
    assert account.sent[0]["to"] == "sam@example.org" and account.sent[0]["subject"] == "Re: Saturday plans"
    assert account.sent[0]["cc"] == "owner@example.com"
    with pytest.raises(ValueError):
        await mail.send_approved(draft["id"], draft["draft"])                          # not twice


async def test_sending_mail_always_asks_whatever_the_settings(registry, permissions, settings_store, confirmations):
    from backend.ai.tools import mail_assistant_tools

    # Even with every confirmation switched off, mail still asks.
    await settings_store.set("confirmation_policy", {"low": False, "medium": False, "high": False, "critical": False})

    class Mail:
        sent = []

        async def get(self, draft_id):
            return {}

        async def find(self, who):
            return {"id": "mdr_1", "status": "waiting", "draft": "Hello", "reply_to": "sam@example.org",
                    "subject": "Plans", "reply_name": "Sam"}

        async def send_approved(self, draft_id, text):
            self.sent.append(text)
            return {"reply_name": "Sam", "reply_to": "sam@example.org"}

    mail = Mail()
    mail_assistant_tools.register(registry)
    await permissions.set("email.send", True)
    registry.context._services.update(assistant_mail=mail)
    task = asyncio.create_task(registry.dispatch("send_mail_reply", {"who": "Sam"}, skip_confirmation=True))
    for _ in range(50):
        await asyncio.sleep(0.02)
        pending = await confirmations.pending()
        if pending:
            break
    assert pending and "Hello" in pending[0]["summary"], "the exact text is shown"
    await confirmations.resolve(pending[0]["id"], False)
    result = await task
    assert not result.ok and mail.sent == []


def test_codes_are_recognised():
    from backend.integrations.assistant_mail import code_in

    assert code_in("Your verification code", "Your code is 482913.") == {"code": "482913"}
    assert code_in("Activate your account", "Activation code: AB7K-29QX")["code"] == "AB7K-29QX"
    assert code_in("Verify your email", "Click https://example.com/verify?t=1 to confirm")["link"].endswith("t=1")
    assert code_in("Lunch on Friday?", "Free at 12? Call 5551234") is None
    assert code_in("Invoice 2026", "Your invoice for 2026") is None
