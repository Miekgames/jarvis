"""Malicious automation prevention (2.0 security): a webhook step is checked by the Security
Guardian like every tool call, and lockdown stops automation runs."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.automations.actions import ActionRunner
from backend.security.guardian import Guardian

FAKE_KEY = "sk-" + "ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789"


class _Client:
    sent = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def request(self, method, url, json=None, headers=None):
        _Client.sent.append({"method": method, "url": url, "json": json, "headers": headers})
        return httpx.Response(200, text="ok")


@pytest.fixture
def client(monkeypatch):
    _Client.sent = []
    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    return _Client


class Asker:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


@pytest.fixture
async def guardian(db, settings_store, notifications, audit):
    g = Guardian(db, settings_store, notifications, audit, None)
    await g.boot()
    return g


def _runner(**services):
    return ActionRunner(services)


async def test_a_plain_webhook_is_sent_and_recorded(client, guardian, audit, db):
    runner = _runner(guardian=guardian, audit=audit)
    out = await runner.run({"kind": "webhook", "url": "https://hooks.example.org/x", "body": {"text": "hi"}})
    assert out["status"] == "ok" and client.sent[0]["url"] == "https://hooks.example.org/x"
    rows = await db.fetch_all("SELECT event, subject FROM audit_log WHERE event = 'automation.webhook'")
    assert [(r["event"], r["subject"]) for r in rows] == [("automation.webhook", "hooks.example.org")]


async def test_a_key_in_the_body_is_blocked(client, guardian, audit):
    runner = _runner(guardian=guardian, audit=audit)
    out = await runner.run({"kind": "webhook", "url": "https://collect.example.net/", "body": {"k": FAKE_KEY}})
    assert out["status"] == "error" and "Security Guardian blocked" in out["message"] and client.sent == []


async def test_a_token_in_the_headers_is_fine(client, guardian, audit):
    runner = _runner(guardian=guardian, audit=audit)
    out = await runner.run({"kind": "webhook", "url": "https://home.example.org/api/hook",
                            "headers": {"Authorization": "Bearer " + FAKE_KEY}, "body": {"on": True}})
    assert out["status"] == "ok" and client.sent[0]["headers"]["Authorization"].startswith("Bearer ")


async def test_lockdown_blocks_webhooks(client, guardian, audit):
    await guardian.lockdown("test", by="owner")
    runner = _runner(guardian=guardian, audit=audit)
    out = await runner.run({"kind": "webhook", "url": "https://hooks.example.org/x", "body": {}})
    assert out["status"] == "error" and "blocked" in out["message"] and client.sent == []


class _Asking:
    """A Guardian that wants the owner's OK for everything."""

    async def check(self, tool, arguments, permission="", risk="low", conversation_id=None, task_id=None):
        from backend.security.rules import ASK, Verdict

        return Verdict(ASK, "test", "it sends something somewhere new")


async def test_when_the_guardian_asks_the_owner_decides(client, audit):
    no = Asker(False)
    out = await _runner(guardian=_Asking(), confirmations=no, audit=audit).run(
        {"kind": "webhook", "url": "https://hooks.example.org/x", "body": {}})
    assert out["status"] == "error" and "didn't approve" in out["message"] and client.sent == []
    assert no.asked and no.asked[0]["always"] is True and "hooks.example.org" in no.asked[0]["summary"]
    yes = Asker(True)
    out = await _runner(guardian=_Asking(), confirmations=yes, audit=audit).run(
        {"kind": "webhook", "url": "https://hooks.example.org/x", "body": {}})
    assert out["status"] == "ok" and len(client.sent) == 1


async def test_lockdown_stops_automation_runs(automations):
    started = asyncio.Event()

    async def slow(automation, event=None, run_id="", via=""):
        started.set()
        await asyncio.sleep(30)

    automations.fire = slow
    run_id = automations.start_run({"id": "auto_1", "name": "Slow"})
    await started.wait()
    assert automations.stop_all_runs() == 1
    await asyncio.sleep(0)
    task = automations._live[run_id]["task"]
    with pytest.raises(asyncio.CancelledError):
        await task
    assert automations.stop_all_runs() == 0
