"""3.0 AI apps: JARVIS as an MCP connector behind the connector door (OAuth with PKCE, finished only by the owner's yes
on their own screen; tokens kept as hashes; an AI app is a device away from the PC, in its own conversation), and an
optional cloud brain with a sealed key. No AI app, cloud API or real key is ever used."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from backend.ai.orchestrator import Orchestrator
from backend.ai.providers.anthropic_provider import AnthropicProvider
from backend.ai.tools.ai_apps_tools import ai_apps_said
from backend.ai.tools.registry import ToolContext, ToolRegistry, ok
from backend.core import secrets as sealed
from backend.core.permissions import Risk
from backend.online import connector
from backend.online.door import Door
from backend.services import ai_apps as ai_apps_module
from backend.services.ai_apps import AiApps, pkce_ok

ROOT = Path(__file__).resolve().parents[1]
BACK = "https://app.example.com/callback"


class Store:
    def __init__(self):
        self.data = {}

    async def get(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    def get_cached(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    async def set(self, key, value, actor="user"):
        self.data[key] = copy.deepcopy(value)


class Audit:
    def __init__(self):
        self.records = []

    async def record(self, action, subject="", detail=None, result="ok", **_):
        self.records.append((action, result, detail or {}))


class Notes:
    def __init__(self):
        self.made = []

    async def create(self, **note):
        self.made.append(note)


class Owner:
    """The owner's answer to the card on their screen."""

    def __init__(self, says=True):
        self.says, self.asked = says, []

    async def request(self, **card):
        self.asked.append(card)
        return self.says


class Permissions:
    def __init__(self, on=True):
        self.on = on

    def allowed(self, key):
        return self.on if key == "connector.use" else True


class Online:
    async def saved(self):
        return {"link": True, "url": "https://pc.example.ts.net:8443/"}

    async def brief(self):
        return {"link": True, "url": "https://pc.example.ts.net:8443/"}


class Brain:
    """Stands in for JARVIS's orchestrator: notes who asked, from where, in which conversation."""

    def __init__(self):
        self.heard = []

    def _cloud_brain(self):                          # a copy whose brain is chosen in Settings (AI apps)
        return None

    async def chat(self, message, conversation_id=None, source="text", stream=True, **_):
        from backend.security import context

        self.heard.append({"message": message, "conversation": conversation_id, "source": source,
                           "device": context.device_key(), "origin": context.origin()})
        yield {"type": "final", "text": "It's sunny."}


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(ai_apps_module.bus, "publish", lambda *a, **k: None)
    monkeypatch.setattr(sealed, "seal", lambda value: "sealed:" + base64.b64encode(value.encode()).decode()
                        if value else value)
    monkeypatch.setattr(sealed, "unseal", lambda stored: base64.b64decode(stored[7:]).decode()
                        if stored.startswith("sealed:") else stored)


def world(says=True, allowed=True):
    registry = ToolRegistry(ToolContext())

    @registry.add("time_now", "What time it is.", {"type": "object", "properties": {}})
    async def time_now(ctx):
        return ok({}, "It's noon.")

    @registry.add("delete_everything", "Deletes things.", {"type": "object", "properties": {}}, risk=Risk.HIGH)
    async def delete_everything(ctx):
        return ok({}, "Deleted.")

    services = {"settings_store": Store(), "audit": Audit(), "notifications": Notes(), "confirmations": Owner(says),
                "permissions": Permissions(allowed), "online": Online(), "orchestrator": Brain(), "registry": registry}
    apps = AiApps(services)
    door = Door(0)
    door.add("the AI app connector", lambda app: connector.attach(app, apps))
    return apps, services, door


def verifier_and_challenge():
    verifier = "v" * 50
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def sign_in(client, apps, name="Claude"):
    """The whole OAuth dance, as an AI app does it. Returns (client id, tokens)."""
    made = client.post("/register", json={"client_name": name, "redirect_uris": [BACK]})
    assert made.status_code == 201
    client_id = made.json()["client_id"]
    verifier, challenge = verifier_and_challenge()
    page = client.get("/authorize", params={"response_type": "code", "client_id": client_id, "redirect_uri": BACK,
                                            "code_challenge": challenge, "code_challenge_method": "S256",
                                            "state": "xyz"})
    assert page.status_code == 200 and "asking its owner" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    ask_id = json.loads(page.text.split("const id=")[1].split(";")[0])
    for _ in range(50):
        status = client.get("/authorize/status", params={"id": ask_id}).json()
        if not status.get("waiting"):
            break
        time.sleep(0.02)
    return client_id, verifier, status


def test_signing_in_needs_the_owners_yes_and_pkce():
    apps, services, door = world()
    with TestClient(door.app) as client:
        meta = client.get("/.well-known/oauth-authorization-server").json()
        assert meta["authorization_endpoint"] == "https://pc.example.ts.net:8443/authorize"
        assert meta["code_challenge_methods_supported"] == ["S256"]
        assert client.get("/.well-known/oauth-protected-resource").json()["resource"] == \
            "https://pc.example.ts.net:8443/mcp"
        client_id, verifier, status = sign_in(client, apps)
        card = services["confirmations"].asked[0]
        assert card["always"] is True and card["risk"] == "high" and "“Claude” (an AI app)" in card["summary"]
        back = urlparse(status["go"])
        assert status["go"].startswith(BACK + "?") and parse_qs(back.query)["state"] == ["xyz"]
        code = parse_qs(back.query)["code"][0]
        wrong = client.post("/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                            "code_verifier": "w" * 50, "redirect_uri": BACK})
        assert wrong.status_code == 400 and wrong.json()["error"] == "invalid_grant"
        # A wrong verifier used the code up: it never works twice.
        again = client.post("/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                            "code_verifier": verifier, "redirect_uri": BACK})
        assert again.status_code == 400


def full_tokens(client, apps):
    client_id, verifier, status = sign_in(client, apps)
    code = parse_qs(urlparse(status["go"]).query)["code"][0]
    tokens = client.post("/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                         "code_verifier": verifier, "redirect_uri": BACK})
    assert tokens.status_code == 200 and tokens.headers["cache-control"] == "no-store"
    return client_id, tokens.json()


def rpc(client, token, method, params=None, id_=1):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}},
                       headers=headers)


def test_the_connector_talks_mcp_as_a_device_away_from_the_pc():
    apps, services, door = world()
    with TestClient(door.app) as client:
        no = rpc(client, "", "tools/list")
        assert no.status_code == 401 and 'resource_metadata="https://pc.example.ts.net:8443/' in \
            no.headers["www-authenticate"]
        client_id, tokens = full_tokens(client, apps)
        token = tokens["access_token"]
        hello = rpc(client, token, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
        assert hello["protocolVersion"] == "2025-06-18" and hello["serverInfo"]["name"] == "JARVIS"
        assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                           headers={"Authorization": f"Bearer {token}"}).status_code == 202
        listed = rpc(client, token, "tools/list").json()["result"]["tools"]
        assert [t["name"] for t in listed] == ["ask_jarvis"]
        answer = rpc(client, token, "tools/call", {"name": "ask_jarvis",
                                                   "arguments": {"message": "what's the weather?"}}).json()["result"]
        assert answer == {"content": [{"type": "text", "text": "It's sunny."}], "isError": False}
        heard = services["orchestrator"].heard[-1]
        assert heard["message"] == "[Claude (AI app)] what's the weather?" and heard["source"] == "connector"
        assert heard["conversation"] == f"conv_app_{client_id}"[:60], "its own conversation, never the owner's"
        assert heard["device"] == f"connector:{client_id}", "the per-device limits apply"
        assert heard["origin"]["local"] is False
        refused = rpc(client, token, "tools/call", {"name": "time_now", "arguments": {}}).json()["result"]
        assert refused["isError"] and "doesn't offer" in refused["content"][0]["text"]
        assert services["audit"].records[-1][0] == "connector.call"
        assert "Claude is connected to JARVIS" in services["notifications"].made[-1]["title"]


async def _turn_on_direct(apps):
    await apps.set_direct_tools(True)


def test_direct_tools_are_low_risk_only():
    apps, services, door = world()
    with TestClient(door.app) as client:
        client_id, tokens = full_tokens(client, apps)
        client.portal.call(_turn_on_direct, apps)
        names = [t["name"] for t in rpc(client, tokens["access_token"], "tools/list").json()["result"]["tools"]]
        assert "time_now" in names and "delete_everything" not in names
        done = rpc(client, tokens["access_token"], "tools/call", {"name": "time_now"}).json()["result"]
        assert done["content"][0]["text"] == "It's noon."
        risky = rpc(client, tokens["access_token"], "tools/call", {"name": "delete_everything"}).json()["result"]
        assert risky["isError"]


def test_refresh_rotates_and_disconnect_cuts_off():
    apps, services, door = world()
    with TestClient(door.app) as client:
        client_id, tokens = full_tokens(client, apps)
        stored = json.dumps(services["settings_store"].data)
        assert tokens["access_token"] not in stored and tokens["refresh_token"] not in stored, "hashes only"
        fresh = client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                            "refresh_token": tokens["refresh_token"]})
        assert fresh.status_code == 200
        stale = client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                            "refresh_token": tokens["refresh_token"]})
        assert stale.status_code == 400, "a refresh token works once"
        token = fresh.json()["access_token"]
        assert rpc(client, token, "ping").status_code == 200
        assert client.portal.call(apps.disconnect) == 1
        assert rpc(client, token, "ping").status_code == 401


def test_the_owner_saying_no_connects_nothing():
    apps, services, door = world(says=False)
    with TestClient(door.app) as client:
        client_id, verifier, status = sign_in(client, apps)
        assert "said no" in status["said"] and "go" not in status
        assert services["audit"].records[-1][:2] == ("connector.refused", "refused")


def test_without_the_permission_nothing_connects():
    apps, services, door = world(allowed=False)
    with TestClient(door.app) as client:
        client_id = client.post("/register", json={"client_name": "X", "redirect_uris": [BACK]}).json()["client_id"]
        _verifier, challenge = verifier_and_challenge()
        page = client.get("/authorize", params={"response_type": "code", "client_id": client_id, "redirect_uri": BACK,
                                                "code_challenge": challenge, "code_challenge_method": "S256"})
        assert page.status_code == 400 and "permission is off" in page.text
        assert services["confirmations"].asked == []


def test_bad_sign_ins_are_turned_away():
    apps, _, door = world()
    with TestClient(door.app) as client:
        assert client.post("/register", json={"client_name": "X", "redirect_uris": ["http://evil.example/cb"]}
                           ).status_code == 400
        client_id = client.post("/register", json={"client_name": "X", "redirect_uris": [BACK]}).json()["client_id"]
        plain = client.get("/authorize", params={"response_type": "code", "client_id": client_id, "redirect_uri": BACK,
                                                 "code_challenge": "abc", "code_challenge_method": "plain"})
        assert plain.status_code == 400
        elsewhere = client.get("/authorize", params={"response_type": "code", "client_id": client_id,
                                                     "redirect_uri": "https://other.example/cb", "code_challenge": "a",
                                                     "code_challenge_method": "S256"})
        assert elsewhere.status_code == 400 and "return address" in elsewhere.text


def test_pkce():
    verifier, challenge = verifier_and_challenge()
    assert pkce_ok(verifier, challenge) and not pkce_ok("short", challenge) and not pkce_ok(verifier, "nope")


# -- the cloud brain ---------------------------------------------------------------------------------------------
async def test_the_key_is_sealed_and_never_shown():
    apps, services, _ = world()
    done, said = await apps.set_brain("claude", "", key="sk-test-" + "x" * 30)
    assert done and "thinks with Claude now" in said
    stored = json.dumps(services["settings_store"].data)
    assert "x" * 30 not in stored and "sealed:" in stored
    shown = await apps.shown()
    assert shown["brain"] == {**shown["brain"], "provider": "claude", "has_key": True}
    assert "x" * 30 not in json.dumps(shown)
    assert apps.brain_config()["key"] == "sk-test-" + "x" * 30
    assert (await apps.set_brain("gemini"))[0] is False
    done, said = await apps.set_brain("grok", key="xai-test-" + "g" * 30)          # Grok is off the list (3.0)
    assert not done and said == "The cloud brain can only be Claude." and "g" * 30 not in json.dumps(
        apps.services["settings_store"].data)
    await apps.set_brain("", "", key="")
    assert apps.brain_config() is None


async def test_a_copy_that_picks_its_ai_in_setup_shows_no_chooser():
    apps, services, _ = world()

    class SetupBrain:
        def cloud_config(self):
            return {"provider": "openai", "model": "gpt-x"}
    services["orchestrator"] = SetupBrain()
    shown = await apps.shown()
    assert shown["brain"] == {"elsewhere": True, "provider": "openai", "model": "gpt-x", "has_key": False, "choices": []}
    done, said = await apps.set_brain("claude", key="sk-test-" + "q" * 30)
    assert not done and "Setup" in said and "ai_apps" not in services["settings_store"].data


def orchestrator_with(apps, privacy=None, local_only=True):
    store = Store()
    store.data["privacy"] = privacy or {}
    orch = Orchestrator.__new__(Orchestrator)
    orch.settings = SimpleNamespace(local_only=local_only)
    orch.settings_store = store
    orch.providers = {"ollama": object()}
    orch.ai_apps = apps
    orch.spending = None
    return orch


async def test_the_brain_is_used_only_when_chosen_and_privacy_allows():
    if not hasattr(Orchestrator, "_cloud_brain"):
        pytest.skip("this copy picks its cloud AI in Setup (tested above)")
    apps, _, _ = world()
    orch = orchestrator_with(apps)
    assert orch._provider_order() == ["ollama"]
    await apps.set_brain("claude", "claude-sonnet-5-5", key="sk-test-" + "y" * 30)
    apps.services["settings_store"].get_cached = apps.services["settings_store"].get_cached
    assert orch._provider_order() == ["cloud_brain", "ollama"]
    assert isinstance(orch.providers["cloud_brain"], AnthropicProvider)
    assert await orch._model_for_provider("cloud_brain", "conversation") == "claude-sonnet-5-5"
    assert orchestrator_with(apps, {"privacy_mode": True})._provider_order() == ["ollama"]
    assert orchestrator_with(apps, {"cloud_ai": False})._provider_order() == ["ollama"]
    assert orch.providers["cloud_brain"].name == "anthropic", "Claude's use counts toward the monthly AI limit"
    # Grok is off the list (3.0): a Grok brain saved before is never used, and the screen shows no brain chosen.
    store = apps.services["settings_store"]
    store.data["ai_apps"]["brain"] = {"provider": "grok", "model": "grok-x", "secret": sealed.seal("xai-test-" + "z" * 30)}
    assert apps.brain_config() is None and orch._provider_order() == ["ollama"]
    assert "cloud_brain" not in orch.providers
    shown = (await apps.shown())["brain"]
    # The private copy also has Claude through the owner's own Claude Code sign-in (test_claude_login.py).
    login = ["claude_login"] if (ROOT / "backend/ai/providers/claude_login_provider.py").exists() else []
    assert shown["provider"] == "" and [c["id"] for c in shown["choices"]] == ["claude"] + login
    source = (ROOT / "backend/ai/orchestrator.py").read_text(encoding="utf-8")
    assert "api.x.ai" not in source and "api.x.ai" not in (ROOT / "backend/services/ai_apps.py").read_text(encoding="utf-8")


# -- words and wiring ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, tool", [("which AI apps are connected?", "ai_apps_status"),
                                        ("show the connected AI apps", "ai_apps_status"),
                                        ("disconnect the AI apps", "ai_apps_disconnect"),
                                        ("Jarvis, disconnect all AI apps", "ai_apps_disconnect")])
def test_the_words(said, tool):
    assert ai_apps_said(said)[0] == tool


@pytest.mark.parametrize("said", ["which apps are open", "disconnect the printer", "what AI do you use"])
def test_words_that_are_not_these(said):
    assert ai_apps_said(said) is None


def test_the_wiring():
    orchestrator = (ROOT / "backend/ai/orchestrator.py").read_text(encoding="utf-8")
    assert 'owner = source not in ("automation", "loop", "connector")' in orchestrator
    assert 'if source != "connector":\n            self.active_conversation_id = conversation_id' in orchestrator
    container = (ROOT / "backend/container.py").read_text(encoding="utf-8")
    assert "disconnect_apps" in container and '_connector.attach(door_app, s["ai_apps"])' in container
    source = (ROOT / "backend/core/permissions.py").read_text(encoding="utf-8")
    block = source[source.index('PermissionDef("connector.use"'):]
    assert block.index("Risk.HIGH, False)") < block.index("PermissionDef(", 10), "off by default"
    screen = (ROOT / "frontend/src/components/panels/AiAppsSettings.tsx").read_text(encoding="utf-8")
    assert 'type="password"' in screen and "has_key" in screen and "never shown again" in screen


# -- Claude Duet (3.0, idea 9: "connect to AI apps like Claude Duet"; Grok is off the list) ------------------------------
async def test_claude_duet_is_named_and_its_check_ins_are_answered_plainly():
    from backend.ai.tools.assist_phrases import assist_said

    # A connected app is told which questions to check in with, and each is one JARVIS answers without its model.
    assert all(said in connector.INSTRUCTIONS for said in connector.CHECK_INS)
    for said in connector.CHECK_INS:
        assert await assist_said(said, None) is not None, said
    screen = (ROOT / "frontend/src/components/panels/AiAppsSettings.tsx").read_text(encoding="utf-8")
    assert "Claude Duet uses Claude’s connectors" in screen and "Grok" not in screen
    assert "Grok" not in (ROOT / "backend/ai/tools/ai_apps_tools.py").read_text(encoding="utf-8").replace("grok", "Grok")
