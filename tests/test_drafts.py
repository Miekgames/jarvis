"""Drafts you approve (3.0, the owner's list 24): emails and calendar events that wait for Send / Add. A pretend
email account and a temporary database: nothing is ever sent, and no real calendar is touched."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services.drafts import DraftError, Drafts, said_list

ROOT = Path(__file__).resolve().parents[1]


class PretendMail:
    def __init__(self, connected=True):
        self.connected = connected
        self.address = "jarvis-test@example.com"
        self.sent = []

    async def send(self, to, subject, body, cc="", reply_to=""):
        self.sent.append({"to": to, "subject": subject, "body": body, "reply_to": reply_to})
        return {"to": [to], "cc": [], "subject": subject or "(no subject)", "from": self.address}


class PretendCalendar:
    def __init__(self):
        self.made = []

    async def create(self, **event):
        self.made.append(event)
        return {"id": f"ev{len(self.made)}", **event}


class Allowed:
    def __init__(self, off=()):
        self.off = set(off)

    def allowed(self, key):
        return key not in self.off


@pytest.fixture
async def drafts(db, audit, monkeypatch):
    from backend.core.events import bus

    published = []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, source="": published.append((name, data)))
    services = {"email": PretendMail(), "calendar": PretendCalendar(), "audit": audit, "permissions": Allowed()}
    service = Drafts(db, services)
    service.published = published
    return service


async def test_an_email_draft_waits_and_sends_only_the_text_approved(drafts, db):
    item = await drafts.save_email("Sam", "Yes, Friday works.", "Friday", contact={"id": None, "email": "sam@example.com"})
    assert item["kind"] == "email" and item["to_address"] == "sam@example.com"
    assert ("drafts.changed", {"show": True}) in drafts.published
    assert drafts.services["email"].sent == []                                  # saved, not sent
    waiting = await drafts.waiting()
    assert [w["number"] for w in waiting] == [1] and waiting[0]["body"] == "Yes, Friday works."
    done = await drafts.send(item["id"], body="Yes, Friday at 7 works.")      # changed on the card, then Send
    assert drafts.services["email"].sent == [{"to": "sam@example.com", "subject": "Friday",
                                              "body": "Yes, Friday at 7 works.", "reply_to": ""}]
    assert done["said"].startswith("Sent to sam@example.com")
    assert await drafts.waiting() == []
    with pytest.raises(DraftError, match="already sent"):
        await drafts.send(item["id"])
    rows = await db.fetch_all("SELECT event, result FROM audit_log WHERE event = 'draft.send'")
    assert rows and rows[-1]["result"] == "ok"


async def test_send_is_refused_plainly_and_the_draft_kept(drafts):
    no_address = await drafts.save_email("the landlord", "The boiler is fixed, thanks.")
    with pytest.raises(DraftError, match="email address for “the landlord”"):
        await drafts.send(no_address["id"])
    drafts.services["email"].connected = False
    typed = await drafts.save_email("sam@example.com", "Hi")
    with pytest.raises(DraftError, match="Email isn't connected"):
        await drafts.send(typed["id"])
    drafts.services["email"].connected = True
    drafts.services["permissions"] = Allowed(off={"email.send"})
    with pytest.raises(DraftError, match="switched off in Permissions"):
        await drafts.send(typed["id"])
    assert drafts.services["email"].sent == [] and len(await drafts.waiting()) == 2


async def test_a_calendar_draft_is_added_only_on_add(drafts):
    item = await drafts.save_event("dinner with Sam on Friday at 7pm", note="from Sam's email")
    assert item["kind"] == "calendar" and "Dinner with Sam" in item["when"] and item["note"] == "from Sam's email"
    assert drafts.services["calendar"].made == []
    done = await drafts.add(item["id"], "dinner with Sam on Friday at 8pm")   # the time changed on the card
    made = drafts.services["calendar"].made
    from backend.core.util import parse_iso

    assert len(made) == 1 and made[0]["title"] == "Dinner with Sam"
    assert parse_iso(made[0]["start_at"]).astimezone().hour == 20                # stored in UTC, 8pm here
    assert done["said"].startswith("Added:")
    with pytest.raises(DraftError):
        await drafts.save_event("sometime maybe")
    with pytest.raises(DraftError, match="it's added, not sent"):
        await drafts.send((await drafts.save_event("dentist tomorrow at 3pm"))["id"])


async def test_finding_a_draft_by_number_name_or_it(drafts):
    sam = await drafts.save_email("Sam", "About the trip", "Trip", contact={"id": None, "email": "sam@example.com"})
    dinner = await drafts.save_event("dinner with Alex on Saturday at 7pm")
    assert (await drafts.find(""))["id"] == dinner["id"]                       # "send it": the newest
    assert (await drafts.find("the one to Sam"))["id"] == sam["id"]
    assert (await drafts.find("2"))["id"] == sam["id"] and (await drafts.find("the second one"))["id"] == sam["id"]
    assert (await drafts.find("", kind="email"))["id"] == sam["id"]
    assert await drafts.find("9") is None
    discarded = await drafts.discard(dinner["id"])
    assert discarded["said"] == "Discarded the event." and len(await drafts.waiting()) == 1
    text = said_list(await drafts.waiting(), mailbox_waiting=2)
    assert "1. Email to **Sam**: “Trip”" in text and "JARVIS's own mailbox also has 2 replies" in text


async def test_the_tools_ask_with_the_stored_text_and_hold_back_when_told_not_to_send(drafts, db):
    from backend.ai.steps import SENDING_TOOLS
    from backend.ai.tools import draft_tools, personal_tools
    from backend.ai.tools.registry import ALWAYS_ASK, ToolContext, ToolRegistry

    assert "send_draft" in ALWAYS_ASK and "send_draft" in SENDING_TOOLS
    registry = ToolRegistry(ToolContext(drafts=drafts, db=db, email=drafts.services["email"]))
    personal_tools.register(registry)
    draft_tools.register(registry)
    written = await registry.get("draft_message").handler(registry.context, to="sam@example.com",
                                                          body="See you at 7.", subject="Tonight")
    assert written.ok and "not sent" in written.message and "Communications panel" not in written.message
    send = registry.get("send_draft")
    # The model can't change what is sent: the prepared arguments are the stored draft, word for word.
    prepared = await send.prepare(registry.context, {"which": "", "body": "something else entirely"})
    assert prepared["body"] == "See you at 7." and prepared["to"] == "sam@example.com"
    assert "See you at 7." in send.confirm_summary(prepared) and send.risk == "high"
    done = await send.handler(registry.context, **prepared)
    assert done.ok and drafts.services["email"].sent[-1]["body"] == "See you at 7."
    pencilled = await registry.get("draft_event").handler(registry.context, words="football on Tuesday at 6pm")
    assert pencilled.ok and "Drafted, not added" in pencilled.message
    add = registry.get("add_draft_event")
    prepared = await add.prepare(registry.context, {"which": "football"})
    assert "Football" in add.confirm_summary(prepared)
    assert (await add.handler(registry.context, **prepared)).ok and len(drafts.services["calendar"].made) == 1
    nothing = await send.prepare(registry.context, {"which": ""})
    assert not nothing.ok and "show my drafts" in nothing.message


def test_show_my_drafts_is_instant_and_the_card_is_there():
    from backend.ai.tools.draft_tools import drafts_said

    assert drafts_said("show my drafts") == ("drafts_waiting", {})
    assert drafts_said("Jarvis, what drafts do I have?") == ("drafts_waiting", {})
    assert drafts_said("draft an email to Sam") is None
    card = (ROOT / "frontend/src/components/DraftsCard.tsx").read_text(encoding="utf-8")
    assert "/drafts/${encodeURIComponent(draft.id)}/${action}" in card and "jarvis:drafts" in card
    assert "!waiting.email.connected" in card                           # Send is off, and says why, without email
    assert "<DraftsCard />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    from backend.api import work_routes

    paths = {getattr(r, "path", "") for r in work_routes.router.routes}
    assert {"/drafts", "/drafts/{draft_id}/send", "/drafts/{draft_id}/add", "/drafts/{draft_id}/discard"} <= paths
