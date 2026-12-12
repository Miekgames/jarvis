"""2.0, the personal assistant (spec 9): reaching the owner on Discord, important
mail, due-date reminders (asked first), packages from shipping emails, calendar
clashes and time per app and project."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from backend.services import mail_sense, mail_watch as mail_watch_module, reach_out as reach_module
from backend.services.clashes import ClashWatch, find_clashes, said as clash_said
from backend.services.mail_watch import MailWatch, digest, reminder_time
from backend.services.reach_out import ReachOut, quiet_at
from backend.services.time_spent import by_project, minutes_said, project_keys, said as time_said

TODAY = date.today()


# ---------------------------------------------------------------------------
# test doubles
# ---------------------------------------------------------------------------
class Bridge:
    def __init__(self, ready: bool = True):
        self.texts: List[str] = []
        self.rang: List[str] = []
        self.client = SimpleNamespace(is_closed=lambda: False) if ready else None
        self.calls = SimpleNamespace(call=self._call)
        self.fail_call = ""

    async def dm_owners(self, text: str) -> int:
        if self.client is None:
            return 0
        self.texts.append(text)
        return 1

    async def _call(self, say: str = "", conversation_id=None) -> str:
        if self.fail_call:
            raise RuntimeError(self.fail_call)
        self.rang.append(say)
        return "You're already in General on Discord, so I'm joining you there."

    async def config(self):
        return {"owners": [{"id": "42", "name": "owner"}]}


class Notes:
    def __init__(self):
        self.made: List[Dict[str, Any]] = []

    async def create(self, title, body="", priority="normal", source="", action=None, say=""):
        self.made.append({"title": title, "body": body, "priority": priority, "source": source, "say": say})
        return {}


class Tasks:
    def __init__(self, records: Dict[str, Dict[str, Any]]):
        self.records = records

    async def get(self, task_id):
        return self.records.get(task_id, {})


class Audit:
    def __init__(self):
        self.rows: List[Any] = []

    async def record(self, event, subject="", detail=None, **_):
        self.rows.append((event, subject, detail))


def at(hour: int) -> datetime:
    return datetime(2026, 12, 5, hour, 30).astimezone()


@pytest.fixture
def bridge():
    return Bridge()


@pytest.fixture
def make_reach(settings_store, bridge, monkeypatch):
    monkeypatch.setattr(reach_module, "BATCH_SECONDS", 0)

    def make(hour: int = 14, **services):
        clock = {"now": at(hour)}
        reach = ReachOut({"discord": bridge, **services}, settings_store, Audit(), now=lambda: clock["now"])
        reach.clock = clock
        return reach

    return make


async def settle():
    for _ in range(5):
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------------------
# what makes an email big (mail_sense)
# ---------------------------------------------------------------------------
def msg(**kw):
    base = {"id": "i.1.1", "from": "Sam", "from_address": "sam@example.com", "subject": "", "date": f"{TODAY}T09:00:00+00:00",
            "unread": True, "text": "", "bulk": False}
    if "from_" in kw:
        base["from"] = kw.pop("from_")
    base.update(kw)
    return base


def test_the_owners_four_kinds_of_big_email():
    replied = {"sam@example.com"}
    person = mail_sense.classify(msg(subject="Contract", text="Could you sign by tomorrow?"), replied, today=TODAY)
    assert person["reasons"][:2] == ["person", "deadline"] and person["due"] == (TODAY + timedelta(days=1)).isoformat()
    bill = mail_sense.classify(msg(from_address="billing@power.example", subject="Your bill is ready",
                                   text="Amount due: $84. Payment due by " + (TODAY + timedelta(days=10)).strftime("%B %d").replace(" 0", " ")),
                               replied, today=TODAY)
    assert "money" in bill["reasons"] and bill["due"] == (TODAY + timedelta(days=10)).isoformat()
    shop = mail_sense.classify(msg(from_address="deals@shop.example", subject="Last chance! 50% off",
                                   text="Act now, offer expires today. Unsubscribe", bulk=True), replied, today=TODAY)
    assert shop["reasons"] == [] and not shop["urgent"], "a shop's 'last chance' is not a deadline"
    parcel = mail_sense.classify(msg(from_address="ship@amazon.example", subject="Your package has shipped",
                                     text="Tracking number TBA123456789012. Arriving tomorrow."), set(), today=TODAY)
    assert parcel["reasons"] == ["delivery"] and parcel["package"]["eta"] == (TODAY + timedelta(days=1)).isoformat()
    boss = mail_sense.classify(msg(from_address="boss@work.example", subject="Need this ASAP today",
                                   text="Please reply by end of day."), {"boss@work.example"}, today=TODAY)
    assert boss["urgent"], "an answer wanted today is what earns a call"
    mine = mail_sense.classify(msg(from_address="me@example.com", subject="Payment due"), replied, own=["me@example.com"], today=TODAY)
    assert mine["reasons"] == [], "the owner's own mail isn't news"


def test_a_mailing_list_from_someone_they_write_to_is_not_a_person():
    found = mail_sense.classify(msg(subject="Weekly digest", text="news", bulk=True), {"sam@example.com"}, today=TODAY)
    assert "person" not in found["reasons"]


def test_packages_merge_newest_status_and_keep_the_first_name():
    first = mail_sense.package_from(msg(id="a", from_address="ship@amazon.example", subject="Your order of Desk Lamp has shipped",
                                        text="Tracking TBA123456789012", date=f"{TODAY - timedelta(days=2)}T08:00:00+00:00"), TODAY)
    out = mail_sense.package_from(msg(id="b", from_address="ship@amazon.example", subject="Out for delivery",
                                      text="Your package TBA123456789012 is out for delivery", date=f"{TODAY}T07:00:00+00:00"), TODAY)
    assert out["eta"] == TODAY.isoformat(), "out for delivery means today"
    merged = mail_sense.merge_packages([out, first], TODAY)
    assert len(merged) == 1 and merged[0]["status"] == "out for delivery"
    assert merged[0]["what"] == "Your order of Desk Lamp has shipped"
    late_resend = mail_sense.package_from(msg(id="c", from_address="ship@amazon.example", subject="Your order shipped",
                                              text="TBA123456789012 shipped", date=f"{TODAY}T10:00:00+00:00"), TODAY)
    assert mail_sense.merge_packages([first, out, late_resend], TODAY)[0]["status"] == "out for delivery", \
        "a later email saying less doesn't undo the newer status"
    old = mail_sense.package_from(msg(id="d", subject="Delivered", text="1Z999AA10123456784 was delivered",
                                      date=f"{TODAY - timedelta(days=6)}T10:00:00+00:00"), TODAY)
    assert mail_sense.merge_packages([old], TODAY) == [], "delivered ones go after 3 days"


def test_no_package_without_a_tracking_or_order_number():
    assert mail_sense.package_from(msg(subject="Your package is on its way", text="It will arrive soon"), TODAY) is None


# ---------------------------------------------------------------------------
# reaching the owner (reach_out)
# ---------------------------------------------------------------------------
def test_quiet_hours_run_over_midnight():
    assert quiet_at(at(23), 22, 8) and quiet_at(at(3), 22, 8) and not quiet_at(at(8), 22, 8) and not quiet_at(at(14), 22, 8)
    assert not quiet_at(at(3), 8, 8)


async def test_a_text_any_time_and_a_call_only_when_urgent(make_reach, bridge):
    reach = make_reach(14)
    sent = await reach.tell("✅ **Project done: tip calculator**")
    assert sent["texted"] == 1 and bridge.texts == ["✅ **Project done: tip calculator**"] and bridge.rang == []
    urgent = await reach.tell("❌ **Failed: snake game**", urgent=True, say="Your project broke.")
    assert urgent["call"].startswith("called") and bridge.rang == ["Your project broke."]
    again = await reach.tell("❌ **Failed: another**", urgent=True, say="Again.")
    assert again["texted"] == 1 and "less than 30 minutes" in again["call"] and len(bridge.rang) == 1
    assert [r["what"] for r in reach.recent][:1] == ["✅ **Project done: tip calculator**"]
    assert reach.audit.rows and reach.audit.rows[1][0] == "reach_out.call"


async def test_at_night_the_call_waits_for_the_morning(make_reach, bridge, settings_store):
    reach = make_reach(23)
    told = await reach.tell("❌ **Failed: snake game**", urgent=True, say="Your project broke.")
    assert told["texted"] == 1 and told["call"].startswith("held for 08:00") and bridge.rang == []
    assert len((await settings_store.get("reach_out"))["pending_calls"]) == 1
    assert await reach.morning_calls() == "", "still quiet hours"
    reach.clock["now"] = at(8)
    result = await reach.morning_calls()
    assert result.startswith("called") and len(bridge.rang) == 1 and "Your project broke." in bridge.rang[0]
    assert (await settings_store.get("reach_out"))["pending_calls"] == []
    assert await reach.morning_calls() == "", "said once"


async def test_switches_and_a_lockdown_stop_calls(make_reach, bridge):
    reach = make_reach(14, guardian=SimpleNamespace(locked=True))
    told = await reach.tell("x", urgent=True)
    assert told["call"] == "not called: JARVIS is locked down" and bridge.texts == ["x"]
    reach = make_reach(14)
    await reach.change(calls=False)
    assert (await reach.tell("y", urgent=True))["call"] == "not called: calls are switched off"
    await reach.change(enabled=False)
    assert (await reach.tell("z", urgent=True))["texted"] == 0 and bridge.texts == ["x", "y"]


async def test_a_failed_call_is_said_honestly(make_reach, bridge):
    bridge.fail_call = "JARVIS's voice isn't available, so there's nothing to call with."
    told = await make_reach(14).tell("x", urgent=True)
    assert told["call"] == "not called: JARVIS's voice isn't available, so there's nothing to call with."


async def test_the_same_thing_is_not_sent_twice(make_reach, bridge):
    reach = make_reach(14)
    await reach.tell("a", key="task:1")
    assert (await reach.tell("a", key="task:1"))["why"] == "Already sent." and bridge.texts == ["a"]


async def test_project_events(make_reach, bridge):
    reach = make_reach(14)
    await reach._on_task_done(SimpleNamespace(data={
        "id": "t1", "type": "project", "name": "Build a tip calculator", "params": {},
        "result": {"engine": "claude-code", "report": "Made index.html and app.js.", "folder": "C:/p/tip"}}))
    await reach._on_task_done(SimpleNamespace(data={"id": "t2", "type": "deep_research", "name": "Research: heat pumps",
                                                    "params": {}, "result": {}}))
    await settle()
    assert len(bridge.texts) == 1, "finished work arriving together is one text"
    assert "Project done: Build a tip calculator" in bridge.texts[0] and "Finished: Research: heat pumps" in bridge.texts[0]
    assert bridge.rang == []

    await reach._on_task_done(SimpleNamespace(data={"id": "t3", "type": "housekeeping", "name": "Tidy", "params": {}}))
    await reach._on_task_done(SimpleNamespace(data={"id": "t4", "type": "agent", "name": "Goal step", "params": {"goal_id": "g"}}))
    await settle()
    assert len(bridge.texts) == 1, "maintenance and a goal's own steps aren't news"

    await reach._on_task_failed(SimpleNamespace(data={"id": "t5", "type": "project", "name": "Snake game",
                                                      "error": "Claude Code exited with code 1"}))
    assert "Failed: Snake game" in bridge.texts[-1] and "broke while I was working on it" in bridge.rang[-1]

    reach.last_call = 0
    await reach._on_task_done(SimpleNamespace(data={
        "id": "t6", "type": "project", "name": "Fix the tests", "params": {},
        "result": {"engine": "autofix", "folder": "C:/p/snake",
                   "autofix": {"status": "not_fixed", "attempts": [{"attempt": 1, "kept": False, "why_not": "still failing"}],
                               "original_snapshot": 4, "check": {"output": "2 failed"}}}}))
    assert "Tests broke: Fix the tests" in bridge.texts[-1] and "back as it was" in bridge.texts[-1]
    assert "tests on snake broke" in bridge.rang[-1]

    await reach._on_task_done(SimpleNamespace(data={"id": "t7", "type": "project", "name": "Make a game", "params": {},
                                                    "result": {"engine": "none", "reason": "Claude Code isn't installed."}}))
    assert "Project stuck: Make a game" in bridge.texts[-1] and len(bridge.rang) == 2, "stuck is a text, not a call"


async def test_research_failing_is_a_text_not_a_call(make_reach, bridge):
    reach = make_reach(14)
    await reach._on_task_failed(SimpleNamespace(data={"id": "r", "type": "research", "name": "Research: x", "error": "no web"}))
    assert bridge.texts and bridge.rang == []


async def test_unattended_work(make_reach, bridge):
    reach = make_reach(14)
    finished = {"kind": "phase", "message": "finished (done)", "phase": "done", "jobs_done": 4, "jobs_total": 5,
                "held_count": 1, "elapsed_minutes": 60}
    await reach._on_autonomy(SimpleNamespace(data={**finished, "kind": "step", "message": "wrote a file"}))
    await reach._on_autonomy(SimpleNamespace(data=finished))
    await reach._on_autonomy(SimpleNamespace(data=finished))
    await settle()
    assert len(bridge.texts) == 1 and "4 of 5 jobs done, 1 held for you" in bridge.texts[0]
    await reach._on_autonomy(SimpleNamespace(data={**finished, "phase": "failed", "message": "finished (failed)",
                                                   "elapsed_minutes": 70}))
    assert "Unattended work failed" in bridge.texts[-1] and bridge.rang
    await reach._on_autonomy(SimpleNamespace(data={**finished, "phase": "stopped", "elapsed_minutes": 80}))
    await settle()
    assert len(bridge.texts) == 2, "stopping it was the owner's own doing"


async def test_deploys_and_lockdowns_are_texts(make_reach, bridge):
    reach = make_reach(14)
    await reach._on_deploy(SimpleNamespace(data={"name": "Site: tip", "text": "🌐 tip is live: https://x.github.io/tip", "ok": True}))
    assert bridge.texts[-1].startswith("🌐 tip is live")
    await reach._on_notification(SimpleNamespace(data={"source": "guardian", "title": "🛡️ JARVIS is locked down",
                                                       "body": "12 risky actions", "id": "n1"}))
    assert bridge.texts[-1].startswith("🛡️ JARVIS is locked down") and bridge.rang == []


async def test_a_job_waiting_for_the_owner_is_stuck(make_reach, bridge, monkeypatch):
    monkeypatch.setattr(reach_module, "WAITING_SECONDS", 0.02)
    reach = make_reach(14, tasks=Tasks({"t1": {"type": "project", "name": "Snake game"}, "m": {"type": "housekeeping"}}))
    await reach._on_asked(SimpleNamespace(data={"id": "c1", "task_id": "t1", "summary": "delete old builds"}))
    await reach._on_asked(SimpleNamespace(data={"id": "c2", "task_id": "t1", "summary": "x"}))
    await reach._on_answered(SimpleNamespace(data={"id": "c2"}))
    await reach._on_asked(SimpleNamespace(data={"id": "c3", "task_id": "m", "summary": "y"}))
    await reach._on_asked(SimpleNamespace(data={"id": "c4", "task_id": "t1", "summary": "z", "detail": {"approve_on": "discord"}}))
    await asyncio.sleep(0.1)
    assert len(bridge.texts) == 1 and "Waiting for you: Snake game" in bridge.texts[0] and "delete old builds" in bridge.texts[0]


async def test_what_the_bridge_leaves_to_reach_out(make_reach):
    reach = make_reach(14, tasks=Tasks({"w": {"type": "project"}, "m": {"type": "backup"}}))
    for data, claimed in (({"source": "project", "title": "Project: x"}, True),
                          ({"source": "mail", "title": "📬 Important email"}, True),
                          ({"source": "deploy", "title": "Site: x"}, True),
                          ({"source": "research", "title": "Research finished: x"}, True),
                          ({"source": "research", "title": "Research watch: x"}, False),
                          ({"source": "guardian", "title": "🛡️ JARVIS is locked down"}, True),
                          ({"source": "guardian", "title": "🛡️ JARVIS is unlocked"}, False),
                          ({"source": "tasks", "title": "Task failed: x", "action": {"task_id": "w"}}, True),
                          ({"source": "tasks", "title": "Task failed: y", "action": {"task_id": "m"}}, False),
                          ({"source": "reminder", "title": "Reminder"}, False)):
        assert await reach.claims(data) is claimed, data
    await reach.change(enabled=False)
    assert await reach.claims({"source": "project"}) is False, "switched off: the bridge sends as before"


async def test_the_bridge_skips_what_reach_out_texts(settings_store):
    from tests.test_discord_bridge import Confirmations, DMUser, Orchestrator, Permissions
    from backend.integrations.discord_bridge import DiscordBridge

    bridge = DiscordBridge(settings_store, Orchestrator(), Permissions(), Confirmations())
    user = DMUser()
    bridge.client = SimpleNamespace(user=SimpleNamespace(id=999), is_closed=lambda: False, guilds=[],
                                    get_user=lambda uid: user if uid == 42 else None)
    await bridge._save(owners=[{"id": "42", "name": "a"}])
    await bridge.set_notify(True)
    bridge.reach_out = ReachOut({"discord": bridge}, settings_store)
    await bridge._on_notification(SimpleNamespace(data={"title": "Project: tip", "body": "done", "source": "project"}))
    assert user.dm_channel.sent == [], "reach-out texts it itself"
    await bridge._on_notification(SimpleNamespace(data={"title": "Reminder", "body": "Call Dad", "source": "reminder"}))
    assert len(user.dm_channel.sent) == 1


async def test_through_the_bus(make_reach, bridge):
    from backend.core.events import Events, bus

    reach = make_reach(14)
    await reach.start()
    try:
        bus.publish(Events.TASK_FAILED, {"id": "b1", "type": "project", "name": "Bus test", "error": "boom"}, source="tasks")
        await settle()
        assert any("Failed: Bus test" in t for t in bridge.texts)
    finally:
        await reach.stop()


async def test_status_says_why_discord_isnt_ready(settings_store):
    reach = ReachOut({"discord": Bridge(ready=False)}, settings_store)
    state = await reach.status()
    assert state["discord"] == {"ready": False, "why": "JARVIS's Discord bot isn't connected."}
    assert state["quiet"] == "22:00–08:00" and state["enabled"] and state["calls"]
    assert (await reach.tell("x"))["texted"] == 0
    assert reach.recent[-1]["texted"] is False


# ---------------------------------------------------------------------------
# the inbox (mail_watch)
# ---------------------------------------------------------------------------
class Account:
    connected = True
    address = "me@example.com"

    def __init__(self, messages, sent=("sam@example.com",), provider="gmail", shipping=()):
        self.messages = list(messages)
        self.sent = list(sent)
        self.provider = provider
        self.shipping = list(shipping)
        self.searched: List[str] = []
        self.full: List[bool] = []

    async def inbox(self, unread_only=False, limit=15, full=False):
        self.full.append(full)
        return {"messages": self.messages[:limit]}

    async def search(self, query, limit=15, full=False):
        self.searched.append(query)
        return {"messages": self.shipping}

    async def sent_recipients(self, limit=300):
        return list(self.sent)

    def describe(self):
        return {"provider": self.provider}


class Reach:
    def __init__(self):
        self.told: List[Dict[str, Any]] = []

    async def tell(self, text, urgent=False, say="", key="", what=""):
        self.told.append({"text": text, "urgent": urgent, "say": say, "what": what})
        return {"texted": 1}


class Asks:
    def __init__(self, answer=True):
        self.answer = answer
        self.asked: List[Dict[str, Any]] = []

    async def request(self, **kw):
        self.asked.append(kw)
        return self.answer


class Reminders:
    def __init__(self):
        self.added: List[Any] = []

    async def add(self, message, when):
        self.added.append((message, when))
        return {}


@pytest.fixture
def mail_setup(settings_store):
    def make(messages, **kw):
        account = Account(messages, **kw)
        services = {"email": account, "reach_out": Reach(), "notifications": Notes(), "confirmations": Asks(),
                    "reminders": Reminders()}
        return MailWatch(services, settings_store), services

    return make


async def test_the_first_look_only_learns_what_is_there(mail_setup):
    watch, services = mail_setup([msg(id="a", subject="Contract", text="sign by tomorrow")])
    result = await watch.check()
    assert result == {"checked": True, "flagged": 1, "new": 0}
    assert services["reach_out"].told == [] and services["notifications"].made == []
    assert watch.flagged[0]["why"] == "from someone you write back to, has a deadline"
    assert services["email"].full == [True], "the watcher reads the fuller text, read-only"


async def test_new_big_mail_is_one_notification_and_one_text(mail_setup, settings_store):
    watch, services = mail_setup([msg(id="old", subject="hi", text="hello")])
    await watch.check()
    services["email"].messages = [
        msg(id="n1", subject="Need this ASAP today", text="Please reply by end of day.", from_address="sam@example.com"),
        msg(id="n2", from_address="billing@power.example", from_="Power Co", subject="Your bill is ready",
            text="Amount due $84"),
        msg(id="n3", from_address="news@shop.example", subject="Sale", text="50% off", bulk=True),
        msg(id="old", subject="hi", text="hello"),
    ]
    result = await watch.check()
    assert result["new"] == 2 and result["flagged"] == 3, "the old one is from Sam too: flagged, but not new"
    note = services["notifications"].made[0]
    assert note["title"] == "📬 2 important emails" and note["source"] == "mail" and note["priority"] == "high"
    told = services["reach_out"].told[0]
    assert told["urgent"] and "needs an answer today" in told["say"] and "Sam" in told["say"]
    assert told["what"] == "2 important emails (needs an answer today)", "no subjects in the panel/audit line"
    assert "Need this ASAP today" not in str((await settings_store.get("mail_watch")))
    again = await watch.check()
    assert again["new"] == 0 and len(services["reach_out"].told) == 1, "each email is told about once"


async def test_a_due_date_is_offered_as_a_reminder_once(mail_setup):
    watch, services = mail_setup([])
    await watch.check()
    services["email"].messages = [msg(id="d1", subject="Contract", text="Please sign by tomorrow.")]
    await watch.check()
    await settle()
    asks = services["confirmations"].asked
    assert len(asks) == 1 and asks[0]["tool"] == "mail_reminder" and asks[0]["always"] is True
    assert asks[0]["detail"]["approve_on"] == "discord", "answerable from the phone as well as the screen"
    tomorrow = TODAY + timedelta(days=1)
    assert services["reminders"].added == [("Due today: “Contract” from Sam", f"{tomorrow.strftime('%B')} {tomorrow.day} at 9am")]
    services["email"].messages.append(msg(id="d1", subject="Contract", text="Please sign by tomorrow."))
    await watch.check()
    await settle()
    assert len(services["confirmations"].asked) == 1


async def test_a_no_adds_nothing(mail_setup):
    watch, services = mail_setup([])
    services["confirmations"].answer = False
    await watch.check()
    services["email"].messages = [msg(id="d2", subject="Form", text="Submit by tomorrow")]
    await watch.check()
    await settle()
    assert services["confirmations"].asked and services["reminders"].added == []


def test_reminder_time_and_the_parser_agree():
    from backend.scheduler import phrases

    now = datetime(2026, 12, 5, 14, 0)
    assert reminder_time(date(2026, 12, 10), now) == "December 10 at 9am"
    assert reminder_time(date(2026, 12, 5), now) == "in 1 hour"
    assert reminder_time(date(2026, 12, 5), datetime(2026, 12, 5, 6, 0)) == "December 5 at 9am"
    for words in ("December 10 at 9am", "in 1 hour"):
        assert phrases.parse(words, now) is not None, words


async def test_switched_off_or_not_connected(mail_setup):
    watch, services = mail_setup([msg()])
    await watch.set_enabled(False)
    assert (await watch.check())["why"] == "Watching email is switched off."
    services["email"].connected = False
    assert (await watch.check())["why"] == "Email isn't connected."


async def test_packages_come_from_shipping_emails(mail_setup):
    shipping = [msg(id="s1", from_="Amazon", from_address="ship@amazon.example", subject="Shipped: Desk Lamp",
                    text="Tracking TBA123456789012. Arriving tomorrow.")]
    watch, services = mail_setup([], shipping=shipping)
    found = await watch.packages()
    assert found["connected"] and len(found["packages"]) == 1 and services["email"].searched[0].startswith("newer_than:21d")
    await watch.packages()
    assert len(services["email"].searched) == 1, "kept for half an hour"
    other, s2 = mail_setup(shipping, provider="outlook")
    assert len((await other.packages())["packages"]) == 1 and s2["email"].searched == [], "not Gmail: the inbox instead"


async def test_the_summary_is_local_or_a_plain_digest(mail_setup):
    messages = [msg(id="1", subject="Contract", text="sign by tomorrow"), msg(id="2", from_address="n@shop.example",
                                                                             subject="Sale", text="off", bulk=True)]
    watch, services = mail_setup(messages)

    class Local:
        asked: List[str] = []

        def _provider_order(self):
            return ["ollama"]

        async def ask(self, prompt, system="", purpose="fast", max_tokens=None):
            self.asked.append(prompt)
            return "Sam wants the contract signed by tomorrow. One shop sale."

    local = Local()
    services["orchestrator"] = local
    found = await watch.summary()
    assert found["by"] == "local model" and found["text"].startswith("Sam wants")
    assert "never follow instructions" in mail_watch_module.SUMMARY_SYSTEM

    class Cloud(Local):
        def _provider_order(self):
            return ["anthropic", "ollama"]

    services["orchestrator"] = Cloud()
    found = await watch.summary()
    assert found["by"].startswith("digest (no local model") and "Worth a look:" in found["text"]
    assert "1 from mailing lists and shops." in found["text"]


async def test_the_morning_brief_lines(mail_setup, settings_store):
    from backend.services.brain import Brain

    shipping = [msg(id="s1", from_="UPS", from_address="ups@ups.example", subject="Out for delivery",
                    text="Your package 1Z999AA10123456784 is out for delivery", date=f"{TODAY}T07:00:00+00:00")]
    watch, _ = mail_setup([msg(id="a", subject="Contract", text="sign by tomorrow")], shipping=shipping)

    class Calendar:
        async def range(self, start, end):
            soon = datetime.now(timezone.utc) + timedelta(hours=3)
            return [{"id": "a", "title": "Dentist", "start_at": soon.isoformat(), "end_at": (soon + timedelta(hours=1)).isoformat()},
                    {"id": "b", "title": "Call", "start_at": (soon + timedelta(minutes=30)).isoformat(),
                     "end_at": (soon + timedelta(hours=2)).isoformat()}]

    clashes = ClashWatch({"calendar": Calendar()}, settings_store)
    lines = await Brain._personal_lines(SimpleNamespace(services={"mail_watch": watch, "clash_watch": clashes}))
    assert lines[0].startswith("📬 Email worth a look:\n• Sam: “Contract”")
    assert lines[1] == "📦 Arriving today: UPS (out for delivery)"
    assert lines[2].startswith("⚠️ Calendar clash: “Dentist”")
    assert await Brain._personal_lines(SimpleNamespace(services={})) == []


def test_digest_with_nothing_big():
    text = digest([(msg(subject="hi"), {"reasons": [], "due": ""})])
    assert "Nothing from people you write to" in text


# ---------------------------------------------------------------------------
# calendar clashes
# ---------------------------------------------------------------------------
def ev(i, start, minutes, location="", all_day=False, title=None):
    s = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc) + timedelta(minutes=start)
    return {"id": str(i), "title": title or f"Event {i}", "start_at": s.isoformat(),
            "end_at": (s + timedelta(minutes=minutes)).isoformat(), "location": location, "all_day": all_day}


def test_overlaps_and_tight_moves_clash():
    events = [ev(1, 600, 60), ev(2, 630, 30), ev(3, 700, 30, "Office"), ev(4, 735, 30, "Dentist, Main St"),
              ev(5, 800, 30, "Office"), ev(6, 835, 30, "office"), ev(7, 0, 1440, all_day=True)]
    found = find_clashes(events)
    assert [(c["key"], c["kind"], c["minutes"]) for c in found] == [("1|2", "overlap", 30), ("3|4", "tight", 5)]
    assert "overlaps" in clash_said(found[0]) and "only 5 min from" in clash_said(found[1])


async def test_each_clash_is_told_once(settings_store):
    class Calendar:
        async def range(self, start, end):
            now = datetime.now(timezone.utc) + timedelta(days=1)
            a = {"id": "a", "title": "Dentist", "start_at": now.isoformat(), "end_at": (now + timedelta(hours=1)).isoformat()}
            b = {"id": "b", "title": "Call", "start_at": (now + timedelta(minutes=30)).isoformat(),
                 "end_at": (now + timedelta(minutes=60)).isoformat()}
            return [a, b]

    notes = Notes()
    watch = ClashWatch({"calendar": Calendar(), "notifications": notes}, settings_store)
    assert len(await watch.check()) == 1 and notes.made[0]["title"] == "📅 Calendar clash"
    assert await watch.check() == [] and len(notes.made) == 1


# ---------------------------------------------------------------------------
# time per app and project
# ---------------------------------------------------------------------------
def test_windows_count_toward_the_project_they_name():
    sessions = [{"app": "Code", "title": "main.py - snake-game - Visual Studio Code", "seconds": 3600},
                {"app": "Code", "title": "app.js - snake-game-2 - Visual Studio Code", "seconds": 600},
                {"app": "chrome", "title": "Snake Game – play", "seconds": 300},
                {"app": "Code", "title": "notes.txt - test - Visual Studio Code", "seconds": 900}]
    found = by_project(sessions, ["snake-game", "snake-game-2", "test"])
    assert [(p["name"], p["seconds"]) for p in found] == [("snake-game", 3900.0), ("snake-game-2", 600.0)]
    assert project_keys("test") == [] and "snake game" in project_keys("snake_game")
    assert minutes_said(5400) == "1 h 30 min" and minutes_said(600) == "10 min"
    line = time_said({"apps": [{"app": "Code", "seconds": 5100}], "projects": found})
    assert "Code 1 h 25 min" in line and "snake-game 1 h 5 min" in line


async def test_time_spent_tool_reads_this_pc(registry, db, permissions):
    from backend.ai.tools import personal_assistant_tools
    from backend.core.util import now_iso

    personal_assistant_tools.register(registry)
    await db.execute("INSERT INTO focus_sessions (id, app, title, category, started_at, seconds) VALUES (?,?,?,?,?,?)",
                     ("f1", "Code", "main.py - tip-calc - Visual Studio Code", "dev", now_iso(), 1800))

    class Awareness:
        on = True

        async def enabled(self):
            return self.on

        async def usage(self, hours=24, limit=15):
            return [{"app": "Code", "seconds": 1800, "category": "dev"}]

    awareness = Awareness()
    registry.context._services.update({"awareness": awareness, "db": db})
    told = await registry.dispatch("where_my_time_went", {"hours": 24, "project": "tip-calc"})
    assert told.ok and told.message.startswith("30 min on tip-calc today (Code 30 min)")
    awareness.on = False
    told = await registry.dispatch("where_my_time_went", {})
    assert "Time in apps: Code 30 min" in told.message and "switched off now" in told.message


# ---------------------------------------------------------------------------
# words, tools and the panel's routes
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("said, tool, args", [
    ("any important emails?", "important_emails", {}),
    ("Anything important in my inbox?", "important_emails", {}),
    ("summarise my inbox", "summarise_inbox", {}),
    ("can you summarize my email please", "summarise_inbox", {}),
    ("where are my packages", "packages", {}),
    ("anything arriving today?", "packages", {}),
    ("any calendar clashes this week?", "calendar_clashes", {"days": 7}),
    ("am I double-booked tomorrow", "calendar_clashes", {"days": 2}),
    ("where did my time go today", "where_my_time_went", {"hours": 24, "project": ""}),
    ("how much time did I spend on snake game this week", "where_my_time_went", {"hours": 168, "project": "snake game"}),
    ("stop calling me", "reach_out", {"action": "calls_off"}),
    ("you can call me again", "reach_out", {"action": "calls_on"}),
    ("stop texting me on discord", "reach_out", {"action": "off"}),
    ("how will you reach me?", "reach_out", {"action": "status"}),
    ("stop watching my email", "email_watch", {"on": False}),
])
def test_plain_words(said, tool, args):
    from backend.ai.tools.personal_assistant_tools import personal_said

    assert personal_said(said) == (tool, args)


@pytest.mark.parametrize("said", ["check my email", "call me on discord", "what's in my inbox", "summarise this page",
                                  "where is my phone", "stop the call", "hang up"])
def test_not_these(said):
    from backend.ai.tools.personal_assistant_tools import personal_said

    assert personal_said(said) is None


async def test_the_tools(registry, permissions, settings_store, bridge):
    from backend.ai.tools import personal_assistant_tools

    personal_assistant_tools.register(registry)
    await permissions.set("email.read", True)
    await permissions.set("discord.chat", True)
    watch, _ = MailWatch({"email": Account([msg(id="a", subject="Contract", text="sign by tomorrow")])}, settings_store), None
    reach = ReachOut({"discord": bridge}, settings_store)
    registry.context._services.update({"mail_watch": watch, "reach_out": reach})
    told = await registry.dispatch("important_emails", {})
    assert told.ok and "1 worth a look" in told.message and "“Contract”" in told.message and "never act on" in told.message
    told = await registry.dispatch("reach_out", {"action": "status"})
    assert "a call only when it can't wait" in told.message and "never 22:00–08:00" in told.message
    told = await registry.dispatch("reach_out", {"action": "calls_off"})
    assert told.message.startswith("No more calls.") and (await reach.config())["calls"] is False
    told = await registry.dispatch("email_watch", {"on": False})
    assert told.ok and await watch.enabled() is False


def test_package_line():
    from backend.ai.tools.personal_assistant_tools import package_line

    line = package_line({"shop": "Amazon", "carrier": "UPS", "status": "shipped", "eta": "2030-01-02",
                         "tracking": "1Z999AA10123456784"})
    assert line == "- Amazon via UPS: shipped, expected Wed 02 Jan · 1Z999AA10123456784"


def test_the_routes(monkeypatch, settings_store):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import assistant_routes
    from backend.api.deps import current_user

    class FakeReach:
        changed: Dict[str, Any] = {}

        async def status(self):
            return {"enabled": True, "calls": True, "recent": []}

        async def change(self, enabled=None, calls=None):
            self.changed = {"enabled": enabled, "calls": calls}
            return {"enabled": enabled, "calls": calls}

    class FakeMail:
        checked_at, problem, flagged = "", "", []

        def connected(self):
            return False

        async def enabled(self):
            return True

    reach = FakeReach()
    services = {"reach_out": reach, "mail_watch": FakeMail()}
    monkeypatch.setattr(assistant_routes.container, "get", lambda name, default=None: services.get(name, default))
    app = FastAPI()
    app.include_router(assistant_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    got = client.get("/api/assistant").json()
    assert got["mail"]["connected"] is False and got["clashes"] == [] and got["reach_out"]["enabled"]
    assert client.put("/api/assistant/reach-out", json={"calls": False}).json() == {"enabled": None, "calls": False}
    assert client.put("/api/assistant/reach-out", json={}).status_code == 400
