"""'sign out everywhere' (2.0 security: session revocation): every browser signed in to the page is
signed out, and the reply says honestly who is let straight back in."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.ai.tools.privacy_tools import let_back_in, privacy_said


@pytest.fixture
def tools(registry, auth, settings, audit):
    from backend.ai.tools import privacy_tools

    registry.context._services.update({"auth": auth, "settings": settings, "audit": audit})
    privacy_tools.register(registry)
    return registry


async def test_every_session_is_ended(tools, auth, db):
    owner = await auth._owner_id()
    for ip in ("100.64.0.10", "192.168.1.20"):
        await auth._issue(owner, ip, "browser")
    assert await db.fetch_value("SELECT COUNT(*) FROM sessions") == 2
    done = await tools.dispatch("sign_out_everywhere", {})
    assert done.ok and "Signed out 2 browser sessions" in done.message
    assert "“disconnect all devices”" in done.message
    assert await db.fetch_value("SELECT COUNT(*) FROM sessions") == 0
    events = [r["event"] for r in await db.fetch_all("SELECT event FROM audit_log WHERE event = 'auth.logout_all'")]
    assert events == ["auth.logout_all"]


def test_it_says_who_gets_straight_back_in():
    assert "This PC is let straight back in" in let_back_in(SimpleNamespace(AUTH_MODE="local", TRUST_TAILNET=False))
    assert "Tailscale" in let_back_in(SimpleNamespace(AUTH_MODE="local", TRUST_TAILNET=True))
    assert let_back_in(SimpleNamespace(AUTH_MODE="password", TRUST_TAILNET=True)) == ""


@pytest.mark.parametrize("said, expected", [
    ("sign out everywhere", ("sign_out_everywhere", {})),
    ("log me out everywhere", ("sign_out_everywhere", {})),
    ("end all sessions", ("sign_out_everywhere", {})),
    ("revoke all my sessions", ("sign_out_everywhere", {})),
    ("sign out of discord", None),
    ("log out", None),
])
def test_the_phrases(said, expected):
    assert privacy_said(said) == expected


def test_agents_never_sign_the_owner_out():
    from backend.intelligence.agents import NEVER_TOOLS

    assert "sign_out_everywhere" in NEVER_TOOLS
