"""v3 idea 55: scheduled messages (services/scheduled_messages.py, ai/tools/scheduled_message_tools.py). A pretend
email account and phone line: nothing here sends a real email or text."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from backend.services import scheduled_messages as sm

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 23, 10, 0)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Store:
    def __init__(self):
        self.kept = {}

    def get_cached(self, name, default=None):
        return self.kept.get(name, default)

    async def get(self, name, default=None):
        return self.kept.get(name, default)

    async def set(self, name, value, actor=""):
        self.kept[name] = value


class _Audit:
    def __init__(self):
        self.events = []

    async def record(self, event, subject="", detail=None, result="ok"):
        self.events.append((event, subject, result))


class _Notes:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        self.made.append((title, body, priority))
        return {}


class _Clock:
    def __init__(self, at=NOW):
        self.at = at

    def __call__(self):
        return self.at


def _service(senders=None):
    clock, notes, audit = _Clock(), _Notes(), _Audit()
    sent = []

    async def email(row):
        sent.append(("email", row["to"], row["words"]))
        return "Sent from me@example.com to sam@example.com."

    service = sm.ScheduledMessages(_Store(), senders if senders is not None else {"email": email}, notes, audit, clock)
    return service, clock, notes, audit, sent


def test_it_goes_once_at_its_time_and_not_before():
    service, clock, notes, audit, sent = _service()
    _run(service.add("email", "sam@example.com", "Happy birthday!", NOW + timedelta(hours=1), subject="Hi"))
    assert _run(service.send_due()) == [] and sent == []
    clock.at = NOW + timedelta(hours=1, seconds=10)
    done = _run(service.send_due())
    assert [r["status"] for r in done] == ["sent"] and sent == [("email", "sam@example.com", "Happy birthday!")]
    clock.at += timedelta(minutes=5)
    assert _run(service.send_due()) == [] and len(sent) == 1               # never twice
    assert notes.made[0][0] == "Sent your scheduled email to sam@example.com"
    assert audit.events == [("scheduled_message.sent", "email to sam@example.com", "ok")]
    assert _run(service.all()) == []


def test_late_it_is_not_sent_and_the_owner_hears_why():
    service, clock, notes, _audit, sent = _service()
    _run(service.add("email", "sam@example.com", "Morning!", NOW + timedelta(minutes=5)))
    clock.at = NOW + timedelta(hours=3)                                   # the PC was asleep
    done = _run(service.send_due())
    assert done[0]["status"] == "missed" and sent == []
    assert notes.made[0][0] == "Your scheduled email to sam@example.com wasn't sent" and "wasn't running" in notes.made[0][1]


def test_a_failure_is_said_and_not_retried():
    async def broken(row):
        raise RuntimeError("the server said no")
    service, clock, notes, audit, _sent = _service({"email": broken})
    _run(service.add("email", "sam@example.com", "Hi", NOW + timedelta(minutes=1)))
    clock.at = NOW + timedelta(minutes=2)
    assert _run(service.send_due())[0]["status"] == "failed"
    assert notes.made[0][1] == "It was NOT sent: the server said no." and notes.made[0][2] == "high"
    assert audit.events[0][2] == "failed"
    assert _run(service.send_due()) == []


def test_stopped_mid_send_it_is_not_sent_again():
    service, clock, notes, _audit, sent = _service()
    _run(service.add("email", "sam@example.com", "Hi", NOW + timedelta(minutes=1)))
    rows = _run(service._rows())
    rows[0]["status"] = "sending"                                          # JARVIS stopped while sending
    _run(service._save(rows))
    _run(service.recover())
    clock.at = NOW + timedelta(minutes=2)
    assert _run(service.send_due()) == [] and sent == []
    assert "may not have gone" in notes.made[0][1]


def test_listed_found_and_cancelled():
    service, clock, _notes, audit, sent = _service()
    _run(service.add("email", "sam@example.com", "Hi Sam", NOW + timedelta(hours=2), shown_to="sam@example.com"))
    _run(service.add("text", "Sam", "Running late", NOW + timedelta(hours=1), shown_to="Sam"))
    waiting = _run(service.all())
    assert [r["channel"] for r in waiting] == ["text", "email"]          # soonest first
    assert service.say(waiting[0]) == "a text to Sam today at 11:00 AM: “Running late”"
    assert _run(service.find("1"))["channel"] == "text"
    assert _run(service.find("the email to sam"))["channel"] == "email"
    assert _run(service.find("the text to Sam"))["channel"] == "text"
    assert _run(service.find("Robin")) is None
    _run(service.cancel("the text to Sam"))
    assert [r["channel"] for r in _run(service.all())] == ["email"]
    assert audit.events == [("scheduled_message.cancelled", "text to Sam", "ok")]
    clock.at = NOW + timedelta(hours=1, minutes=1)
    assert _run(service.send_due()) == [] and sent == []
    with pytest.raises(sm.ScheduledMessageError):
        _run(service.cancel("Robin"))


def test_the_rules():
    service, *_ = _service()
    with pytest.raises(sm.ScheduledMessageError, match="already gone"):
        _run(service.add("email", "sam@example.com", "Hi", NOW - timedelta(minutes=1)))
    with pytest.raises(sm.ScheduledMessageError):
        _run(service.add("fax", "sam", "Hi", NOW + timedelta(hours=1)))
    with pytest.raises(sm.ScheduledMessageError):
        _run(service.add("email", "sam@example.com", "  ", NOW + timedelta(hours=1)))
    for n in range(sm.MOST_WAITING):
        _run(service.add("email", "sam@example.com", f"Hi {n}", NOW + timedelta(hours=1, minutes=n)))
    with pytest.raises(sm.ScheduledMessageError, match="cancel one first"):
        _run(service.add("email", "sam@example.com", "One more", NOW + timedelta(hours=9)))


def test_kept_sealed(monkeypatch):
    monkeypatch.setattr(sm, "protect", lambda v: "SEALED:" + str(v)[::-1] if v else v)
    monkeypatch.setattr(sm, "reveal", lambda v: str(v)[7:][::-1] if str(v).startswith("SEALED:") else v)
    service, *_ = _service()
    _run(service.add("email", "sam@example.com", "A secret party", NOW + timedelta(hours=1), subject="Shh"))
    kept = service.store.kept[sm.SETTING][0]
    assert "A secret party" not in str(kept) and "sam@example.com" not in str(kept) and kept["channel"] == "email"
    assert _run(service.all())[0]["words"] == "A secret party"


def test_when_words():
    assert sm.when_words(datetime(2026, 12, 23, 21, 30), NOW) == "today at 9:30 PM"
    assert sm.when_words(datetime(2026, 12, 24, 9, 0), NOW) == "tomorrow at 9:00 AM"
    assert sm.when_words(datetime(2026, 12, 26, 8, 5), NOW) == "Saturday 26 Dec at 8:05 AM"


# -- the tools ------------------------------------------------------------------------------------------------------
class _Account:
    connected, address = True, "me@example.com"

    def __init__(self):
        self.sent = []

    async def send(self, to, subject="", body="", cc="", reply_to=""):
        self.sent.append((to, subject, body))
        return {"from": self.address, "to": [to], "cc": [], "subject": subject}


class _Line:
    async def who(self, to):
        if "sam" not in to.lower():
            from backend.services.phone_line import PhoneLineError
            raise PhoneLineError("There's no contact called that.")
        return "Sam", "+15551234567"

    def _provider(self):
        return object(), {}

    def _state(self):
        return {"owner_number": "+15550000000"}

    async def _owner(self):
        return "Alex"

    async def send_text(self, to, body, via="chat"):
        from backend.services.phone_line import signed
        return {"to": "Sam", "number": "•••4567", "text": signed(body, "Alex")}


def _registry(service, email=None, line=None):
    from backend.ai.tools import scheduled_message_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(scheduled_messages=service, email=email, phone_line=line))
    scheduled_message_tools.register(registry)
    return registry


def test_both_always_ask_first_and_need_their_permissions():
    from backend.ai.tools.registry import ALWAYS_ASK

    assert {"schedule_email", "schedule_text"} <= ALWAYS_ASK
    registry = _registry(None)
    assert registry.get("schedule_email").permission == "email.send"
    assert registry.get("schedule_text").permission == "phone.send"
    assert registry.get("scheduled_messages").permission == ""


def test_the_email_card_shows_everything_then_it_waits():
    service, *_ = _service()
    account = _Account()
    registry = _registry(service, email=account)
    tool = registry.get("schedule_email")
    settled = _run(tool.prepare(registry.context, {"to": "landlord@example.com", "subject": "Rent",
                                                    "message": "The rent's in.", "when": "tomorrow at 8am"}))
    card = tool.confirm_summary(settled)
    assert card.startswith("Schedule an email from me@example.com to landlord@example.com for tomorrow at 8:00 AM: “Rent”?")
    assert "goes then without asking again" in card and card.endswith("“The rent's in.”")
    done = _run(tool.handler(registry.context, **settled))
    assert done.ok and "tomorrow at 8:00 AM" in done.message
    waiting = _run(service.all())
    assert [(r["to"], r["words"], r["subject"]) for r in waiting] == [("landlord@example.com", "The rent's in.", "Rent")]
    assert account.sent == []                                             # nothing goes now


@pytest.mark.parametrize("arguments, why", [
    ({"to": "landlord@example.com", "message": "Hi", "when": "sometime"}, "When should it go?"),
    ({"to": "landlord@example.com", "message": "Hi", "when": "every day at 9"}, "goes once"),
    ({"to": "landlord@example.com", "message": "  ", "when": "tomorrow at 9"}, "no words"),
])
def test_an_email_that_cant_be_scheduled_says_why(arguments, why):
    service, *_ = _service()
    registry = _registry(service, email=_Account())
    refused = _run(registry.get("schedule_email").prepare(registry.context, arguments))
    assert refused.ok is False and why in refused.message and "Nothing was scheduled" in refused.message


def test_no_email_account_no_email():
    service, *_ = _service()
    registry = _registry(service, email=None)
    refused = _run(registry.get("schedule_email").prepare(registry.context, {"to": "a@example.com", "message": "Hi",
                                                                             "when": "tomorrow at 9"}))
    assert refused.ok is False and "isn't connected" in refused.message


def test_the_text_card_shows_the_signed_text():
    service, *_ = _service()
    registry = _registry(service, line=_Line())
    tool = registry.get("schedule_text")
    settled = _run(tool.prepare(registry.context, {"to": "Sam", "message": "Happy birthday!", "when": "tomorrow at 9"}))
    card = tool.confirm_summary(settled)
    assert card.startswith("Schedule a text to Sam (") and "for tomorrow at 9:00 AM?" in card
    assert "Happy birthday!\n\n— JARVIS, Alex's AI assistant" in card
    assert _run(tool.handler(registry.context, **settled)).ok
    assert _run(service.all())[0]["shown_to"] == "Sam"
    refused = _run(tool.prepare(registry.context, {"to": "Nobody", "message": "hi", "when": "tomorrow at 9"}))
    assert refused.ok is False and "Nothing was scheduled" in refused.message


def test_sent_at_the_time_through_the_real_senders():
    account, line = _Account(), _Line()
    clock = _Clock()
    service = sm.ScheduledMessages(_Store(), sm.senders_for({"email": account, "phone_line": line}), _Notes(), _Audit(), clock)
    _run(service.add("email", "landlord@example.com", "The rent's in.", NOW + timedelta(minutes=1), subject="Rent"))
    _run(service.add("text", "Sam", "On my way", NOW + timedelta(minutes=1), shown_to="Sam"))
    clock.at = NOW + timedelta(minutes=1)
    done = {r["channel"]: r for r in _run(service.send_due())}
    assert account.sent == [("landlord@example.com", "Rent", "The rent's in.")]
    assert done["text"]["status"] == "sent" and done["text"]["result"] == "Texted Sam (•••4567)."


def test_list_and_cancel_by_chat():
    service, *_ = _service()
    registry = _registry(service)
    tool = registry.get("scheduled_messages")
    assert _run(tool.handler(registry.context)).message == "No messages are scheduled."
    _run(service.add("text", "Sam", "Running late", datetime.now() + timedelta(hours=1), shown_to="Sam"))
    listed = _run(tool.handler(registry.context))
    assert listed.message.startswith("Scheduled to go:\n1. a text to Sam ") and "cancel number 1" in listed.message
    gone = _run(tool.handler(registry.context, action="cancel", which="1"))
    assert gone.ok and gone.message == "Cancelled a text to Sam: it won't be sent."


def test_it_runs_as_jarvis_starts():
    container = (ROOT / "backend/container.py").read_text(encoding="utf-8")
    assert 's["scheduled_messages"].loop()' in container and "senders_for(s)" in container
