"""2.0.2 bug fixes found in the live log:

* a phone dropping its connection was logged as an asyncio error (hundreds a day) and showed up
  in "check yourself" as errors of JARVIS's own;
* "no crashes on record" was logged as "couldn't read the event log: PowerShell failed" every
  time an app closed;
* a tool called without an argument it needs crashed with a TypeError logged as a failure,
  instead of telling the model what was missing.
"""
from __future__ import annotations

import asyncio
import logging

from backend.app import quiet_dropped_connections
from backend.services import troubleshoot


# ----------------------------------------------------------------------
# dropped connections
# ----------------------------------------------------------------------
async def test_a_dropped_connection_is_not_an_error(caplog):
    loop = asyncio.get_running_loop()
    seen = []
    before = loop.get_exception_handler()
    loop.set_exception_handler(lambda loop, context: seen.append(context))
    try:
        quiet_dropped_connections(loop)
        with caplog.at_level(logging.DEBUG):
            loop.call_exception_handler({
                "message": "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)",
                "exception": ConnectionResetError(10054, "An existing connection was forcibly closed")})
            loop.call_exception_handler({
                "message": "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)",
                "exception": ConnectionAbortedError(10053, "aborted")})
        assert seen == [], "dropped connections don't reach the error handler"
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

        # Anything else still goes where it went before.
        loop.call_exception_handler({"message": "Task exception was never retrieved", "exception": ValueError("x")})
        loop.call_exception_handler({"message": "Exception in callback something_else()",
                                     "exception": ConnectionResetError(10054, "reset")})
        assert [str(c["exception"]) for c in seen] == ["x", "[Errno 10054] reset"]
    finally:
        loop.set_exception_handler(before)


# ----------------------------------------------------------------------
# the crash log
# ----------------------------------------------------------------------
async def test_no_crashes_on_record_is_not_a_failure(monkeypatch, caplog):
    scripts = []

    async def fake(script, timeout=45.0):
        scripts.append(script)
        return []

    monkeypatch.setattr(troubleshoot, "powershell_json", fake)
    with caplog.at_level(logging.INFO, logger="jarvis.troubleshoot"):
        assert await troubleshoot.recent_crashes("discord", days=1) == []
    assert scripts[0].startswith("@(Get-WinEvent") and "-ErrorAction SilentlyContinue) | ForEach-Object" in scripts[0]
    assert not [r for r in caplog.records if "couldn't read" in r.getMessage()]


async def test_crashes_are_still_found_and_filtered(monkeypatch):
    async def fake(script, timeout=45.0):
        return [{"when": "2026-12-09T10:00:00", "kind": "crashed", "app": "Discord.exe", "detail": " Faulting\n"},
                {"when": "2026-12-09T09:00:00", "kind": "stopped responding", "app": "Steam.exe", "detail": "x"}]

    monkeypatch.setattr(troubleshoot, "powershell_json", fake)
    found = await troubleshoot.recent_crashes("discord")
    assert [(r["app"], r["detail"]) for r in found] == [("Discord.exe", "Faulting")]


# ----------------------------------------------------------------------
# a tool called without what it needs
# ----------------------------------------------------------------------
async def test_a_missing_argument_is_said_back_not_crashed(registry, everything_granted, caplog):
    ran = []

    @registry.add("make_thing", "Make a thing.", {"type": "object", "properties": {
        "name": {"type": "string"}, "kind": {"type": "string"}}, "required": ["name", "kind"]},
        risk="high")
    async def make_thing(ctx, name: str, kind: str, colour: str = "red"):
        ran.append((name, kind, colour))
        return {"made": name}

    asker = []

    class Confirm:
        async def request(self, **kwargs):
            asker.append(kwargs)
            return True

    registry.context._services["confirmations"] = Confirm()
    with caplog.at_level(logging.INFO):
        result = await registry.dispatch("make_thing", {"name": "box"})
    assert not result.ok and "'make_thing' needs 'kind'" in result.message and "nothing was done" in result.message
    assert ran == [] and asker == [], "nothing run, and the owner isn't asked about an incomplete call"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    done = await registry.dispatch("make_thing", {"name": "box", "kind": "crate", "extra": 1})
    assert done.ok and ran == [("box", "crate", "red")]
    # A null is still passed through as before (some tools take None to mean "none").
    await registry.dispatch("make_thing", {"name": "box", "kind": None})
    assert ran[-1] == ("box", None, "red")
