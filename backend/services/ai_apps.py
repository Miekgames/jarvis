"""AI apps (3.0): JARVIS as a connector for AI apps, and, if the owner wants, a cloud AI as JARVIS's brain.

**The connector.** An AI app that takes a custom MCP connector (Claude does, and Claude Duet, Anthropic's agent
that keeps an eye on things and checks in on its own, uses the same connectors) connects to
https://<this PC's Tailscale name>:8443/mcp -- the connector door (online/door.py), reachable only while the public
link is on (Settings -> Online). The app signs in with OAuth (online/connector.py); the sign-in only finishes when
the owner says yes to a card on their own screens. After that it can:

  * ask_jarvis -- say something to JARVIS, marked as coming from that AI app, and get JARVIS's answer;
  * with "Let AI apps use JARVIS's tools directly" on, call JARVIS's low-risk tools itself.

Either way it's treated as a device away from the PC: the per-device switches (no shutting down, deleting, terminal
or self-editing unless the owner allows it), the Guardian, and the owner's yes for anything risky all apply. It
needs the "AI app connector" permission (off by default in the public copy). Every call is in the audit log, each
app is listed with Disconnect, and a lockdown disconnects them all. Tokens are kept only as hashes.

**The cloud brain.** Optional: Claude, through its API, with the owner's own key -- sealed with Windows'
encryption, never shown again, never sent to the screen. Off in privacy mode, when "Cloud AI" is off, and once the
month's AI spending limit is reached; the local model is the fallback.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import logging
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from ..core.events import bus
from ..core.util import now_iso

logger = logging.getLogger("jarvis.ai_apps")

SETTING = "ai_apps"
PERMISSION = "connector.use"
BRAINS = {"claude": {"label": "Claude", "model": "claude-sonnet-5-5", "url": ""}}
try:
    # The private copy only (the owner, 2026-12-24: "it can just use my login for stuff instead of api stuff"):
    # Claude through the owner's own Claude Code sign-in, no key. Anthropic doesn't let an app offer Claude
    # sign-in to other people, so the public copy has no such choice.
    from ..ai.providers.claude_login_provider import MODEL as _LOGIN_MODEL, NAME as _LOGIN

    BRAINS[_LOGIN] = {"label": "Claude (my Claude Code sign-in)", "model": _LOGIN_MODEL, "url": "", "login": True}
except ImportError:
    pass


def _login(provider: str) -> bool:
    return bool((BRAINS.get(provider) or {}).get("login"))
ACCESS_S = 3600
REFRESH_S = 30 * 86400
CODE_S = 300
ASK_S = 300
MOST_CLIENTS = 20


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def pkce_ok(verifier: str, challenge: str) -> bool:
    if not verifier or not challenge or not 43 <= len(verifier) <= 128:
        return False
    made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii", "ignore")).digest()).rstrip(b"=")
    return secrets.compare_digest(made.decode("ascii"), challenge)


class AiApps:
    def __init__(self, services: Dict[str, Any]):
        self.services = services
        self._codes: Dict[str, Dict[str, Any]] = {}
        self.asks: Dict[str, Dict[str, Any]] = {}

    # -- what's kept ---------------------------------------------------------------------------
    async def _state(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        state = copy.deepcopy(((await store.get(SETTING, {})) or {}) if store is not None else {})
        state.setdefault("clients", {})
        state.setdefault("direct_tools", False)
        state.setdefault("brain", {"provider": "", "model": "", "secret": ""})
        return state

    async def _keep(self, state: Dict[str, Any]) -> None:
        store = self.services.get("settings_store")
        if store is not None:
            await store.set(SETTING, state)

    def allowed(self) -> bool:
        permissions = self.services.get("permissions")
        return permissions is None or permissions.allowed(PERMISSION)

    def brain_here(self) -> bool:
        """Whether this copy's brain is chosen here. The public copy picks its cloud AI (with the owner's own key)
        in Setup instead, so there's nothing to choose here."""
        orchestrator = self.services.get("orchestrator")
        return orchestrator is None or hasattr(orchestrator, "_cloud_brain")

    def _brain_elsewhere(self) -> Dict[str, Any]:
        orchestrator = self.services.get("orchestrator")
        try:
            config = orchestrator.cloud_config() if hasattr(orchestrator, "cloud_config") else {}
        except Exception:
            config = {}
        return {"elsewhere": True, "provider": str((config or {}).get("provider") or ""),
                "model": str((config or {}).get("model") or ""), "has_key": False, "choices": []}

    async def shown(self) -> Dict[str, Any]:
        """For the screen: never a token, never the key."""
        state = await self._state()
        online = self.services.get("online")
        brief = await online.brief() if online is not None else {}
        brain = state["brain"]
        clients = [{"id": cid, "name": c.get("name", ""), "since": c.get("since", ""), "last_used": c.get("last_used", ""),
                    "calls": c.get("calls", 0), "connected": bool(c.get("tokens"))}
                   for cid, c in state["clients"].items() if c.get("tokens")]
        return {"allowed": self.allowed(), "link": bool(brief.get("link")),
                "address": (brief.get("url") or "").rstrip("/") + "/mcp" if brief.get("link") else "",
                "direct_tools": bool(state["direct_tools"]), "clients": clients,
                "brain": {"elsewhere": False,
                          "provider": brain.get("provider", "") if brain.get("provider") in BRAINS else "",
                          "model": brain.get("model", "") if brain.get("provider") in BRAINS else "",
                          "has_key": bool(brain.get("secret")), "choices": [{"id": k, **v} for k, v in BRAINS.items()]}
                if self.brain_here() else self._brain_elsewhere()}

    async def set_direct_tools(self, on: bool, via: str = "screen") -> None:
        state = await self._state()
        state["direct_tools"] = bool(on)
        await self._keep(state)
        await self._audit("connector.settings", via, {"direct_tools": bool(on)})

    # -- signing in (OAuth 2.1 with PKCE; online/connector.py is the HTTP side) ----------------------
    async def register(self, name: str, redirect_uris: List[str]) -> Tuple[Optional[Dict[str, Any]], str]:
        uris = [str(u) for u in redirect_uris or [] if isinstance(u, str)]
        if not uris or any(not (u.startswith("https://") or u.startswith("http://localhost")
                                or u.startswith("http://127.0.0.1")) for u in uris):
            return None, "redirect_uris must be https (or localhost)"
        state = await self._state()
        live = {k: v for k, v in state["clients"].items() if v.get("tokens") or time.time() - v.get("made", 0) < 86400}
        if len(live) >= MOST_CLIENTS:
            return None, "too many AI apps are registered: disconnect one in JARVIS first"
        client_id = "app_" + secrets.token_urlsafe(12)
        live[client_id] = {"name": " ".join(str(name or "An AI app").split())[:60], "redirect_uris": uris[:5],
                           "made": time.time(), "since": "", "last_used": "", "calls": 0, "tokens": []}
        state["clients"] = live
        await self._keep(state)
        return {"client_id": client_id, "client_name": live[client_id]["name"], "redirect_uris": uris[:5],
                "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"]}, ""

    async def client(self, client_id: str) -> Optional[Dict[str, Any]]:
        return (await self._state())["clients"].get(client_id)

    async def ask_owner(self, client_id: str, redirect_uri: str, challenge: str, state_value: str) -> Tuple[str, str]:
        """Start a sign-in: the owner is asked on their screens. (ask id, problem)"""
        client = await self.client(client_id)
        if client is None:
            return "", "This AI app isn't registered with JARVIS."
        if redirect_uri not in client["redirect_uris"]:
            return "", "That return address isn't the one this AI app registered."
        if not self.allowed():
            return "", "AI apps can't connect: the “AI app connector” permission is off in JARVIS."
        for key in [k for k, a in self.asks.items() if time.time() - a["made"] > ASK_S]:
            self.asks.pop(key, None)
        if sum(1 for a in self.asks.values() if a["status"] == "waiting") >= 3:
            return "", "JARVIS is already asking about other AI apps: try again in a few minutes."
        ask_id = secrets.token_urlsafe(16)
        self.asks[ask_id] = {"client_id": client_id, "name": client["name"], "redirect_uri": redirect_uri,
                             "challenge": challenge, "state": state_value, "status": "waiting", "made": time.time(),
                             "code": ""}
        import asyncio

        asyncio.ensure_future(self._ask(ask_id))
        return ask_id, ""

    async def _ask(self, ask_id: str) -> None:
        ask = self.asks[ask_id]
        confirmations = self.services.get("confirmations")
        yes = False
        if confirmations is not None:
            try:
                yes = await confirmations.request(
                    tool="connector_allow",
                    summary=(f"Let “{ask['name']}” (an AI app) connect to JARVIS? It could then ask JARVIS things and "
                             "use its tools, with the limits of a device away from the PC; anything risky still asks "
                             "you here. You can disconnect it in Settings (AI apps)."),
                    detail={"app": ask["name"]}, risk="high", always=True, timeout=ASK_S - 10, source="connector")
            except Exception:
                logger.exception("couldn't ask about an AI app")
        if not yes:
            ask["status"] = "refused"
            await self._audit("connector.refused", "owner", {"app": ask["name"]}, result="refused")
            return
        code = secrets.token_urlsafe(32)
        self._codes[digest(code)] = {"client_id": ask["client_id"], "redirect_uri": ask["redirect_uri"],
                                     "challenge": ask["challenge"], "until": time.time() + CODE_S}
        ask.update(status="allowed", code=code)

    async def exchange(self, client_id: str, code: str, verifier: str, redirect_uri: str) -> Tuple[Optional[Dict[str, Any]], str]:
        kept = self._codes.pop(digest(code or ""), None)
        if kept is None or kept["until"] < time.time():
            return None, "invalid_grant"
        if kept["client_id"] != client_id or kept["redirect_uri"] != redirect_uri or not pkce_ok(verifier, kept["challenge"]):
            return None, "invalid_grant"
        if not self.allowed():
            return None, "access_denied"
        return await self._issue(client_id, first=True), ""

    async def refresh(self, client_id: str, refresh_token: str) -> Tuple[Optional[Dict[str, Any]], str]:
        state = await self._state()
        client = state["clients"].get(client_id)
        wanted = digest(refresh_token or "")
        if client is None or not self.allowed():
            return None, "invalid_grant"
        pair = next((t for t in client["tokens"] if secrets.compare_digest(t["refresh"], wanted)), None)
        if pair is None or pair["refresh_until"] < time.time():
            return None, "invalid_grant"
        client["tokens"] = [t for t in client["tokens"] if t is not pair]          # used once
        await self._keep(state)
        return await self._issue(client_id), ""

    async def _issue(self, client_id: str, first: bool = False) -> Dict[str, Any]:
        state = await self._state()
        client = state["clients"][client_id]
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = time.time()
        client["tokens"] = (client.get("tokens") or [])[-2:] + [
            {"access": digest(access), "access_until": now + ACCESS_S, "refresh": digest(refresh),
             "refresh_until": now + REFRESH_S}]
        if first:
            client["since"] = now_iso()
        await self._keep(state)
        if first:
            await self._audit("connector.connected", "owner", {"app": client["name"]})
            bus.publish("ai_apps.changed", {}, source="ai_apps")
            notifications = self.services.get("notifications")
            if notifications is not None:
                try:
                    await notifications.create(
                        title=f"{client['name']} is connected to JARVIS",
                        body="It can talk to JARVIS with the limits of a device away from the PC. Disconnect it in "
                             "Settings (AI apps), or say “disconnect the AI apps”.",
                        priority="high", source="security", action={"panel": "settings"})
                except Exception:
                    logger.debug("couldn't say an AI app connected", exc_info=True)
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_S, "refresh_token": refresh}

    async def who(self, access_token: str) -> Optional[Tuple[str, Dict[str, Any]]]:
        """The AI app a token belongs to, if it's good: (client id, client)."""
        if not access_token:
            return None
        wanted = digest(access_token)
        state = await self._state()
        for client_id, client in state["clients"].items():
            for pair in client.get("tokens") or []:
                if secrets.compare_digest(pair["access"], wanted) and pair["access_until"] > time.time():
                    return client_id, client
        return None

    async def used(self, client_id: str, tool: str, ok: bool) -> None:
        state = await self._state()
        client = state["clients"].get(client_id)
        if client is None:
            return
        client["calls"] = int(client.get("calls") or 0) + 1
        client["last_used"] = now_iso()
        await self._keep(state)
        await self._audit("connector.call", client["name"], {"app": client["name"], "tool": tool},
                          result="ok" if ok else "failed")

    async def disconnect(self, client_id: str = "", via: str = "screen") -> int:
        """One AI app, or all of them (no id). Its tokens stop working at once."""
        state = await self._state()
        gone = 0
        for cid, client in state["clients"].items():
            if (not client_id or cid == client_id) and client.get("tokens"):
                client["tokens"] = []
                gone += 1
                await self._audit("connector.disconnected", via, {"app": client.get("name", "")})
        await self._keep(state)
        if gone:
            bus.publish("ai_apps.changed", {}, source="ai_apps")
        return gone

    async def lockdown(self, _why: str = "") -> str:
        return "the AI apps" if await self.disconnect(via="lockdown") else ""

    # -- the cloud brain -----------------------------------------------------------------------------------
    async def set_brain(self, provider: str, model: str = "", key: Optional[str] = None,
                        via: str = "screen") -> Tuple[bool, str]:
        if not self.brain_here():
            return False, "This copy picks its cloud AI in Setup (AI provider)."
        provider = (provider or "").strip().lower()
        if provider and provider not in BRAINS:
            return False, "The cloud brain can only be Claude."
        from ..core import secrets as sealed

        state = await self._state()
        brain = dict(state["brain"])
        if key is not None:
            key = key.strip()
            if key and (len(key) < 20 or len(key) > 300 or any(c.isspace() for c in key)):
                return False, "That doesn't look like an API key."
            brain["secret"] = sealed.seal(key) if key else ""
        if provider != brain.get("provider"):
            brain["model"] = ""
        brain["provider"] = provider
        if model is not None:
            brain["model"] = " ".join(str(model or "").split())[:80] or brain.get("model", "")
        if provider and not _login(provider) and not brain.get("secret"):
            state["brain"] = brain
            await self._keep(state)
            return True, f"Saved. {BRAINS[provider]['label']} needs your API key before JARVIS can think with it."
        state["brain"] = brain
        await self._keep(state)
        await self._audit("ai.brain", via, {"provider": provider, "model": brain.get("model", ""),
                                            "key": "saved" if brain.get("secret") else "none"})
        bus.publish("ai_apps.changed", {}, source="ai_apps")
        if not provider:
            return True, "JARVIS thinks with the local model only."
        if _login(provider):
            return True, ("JARVIS thinks with Claude now, through your own Claude Code sign-in: no key, and it counts "
                          "against your Claude plan's limits, not money per use (never in privacy mode; the local model "
                          "steps in when it can't). If Claude Code isn't signed in yet, type claude in a command window "
                          "and sign in once yourself.")
        return True, (f"JARVIS thinks with {BRAINS[provider]['label']} now (not in privacy mode, and the local model "
                      "steps in when it can't). It costs money per use, counted against your monthly AI limit.")

    def brain_config(self) -> Optional[Dict[str, str]]:
        """For the orchestrator, from the cache: {provider, model, key, url} or None. The key stays in memory only."""
        store = self.services.get("settings_store")
        state = (store.get_cached(SETTING, {}) or {}) if store is not None else {}
        brain = state.get("brain") or {}
        provider = brain.get("provider") or ""
        if provider not in BRAINS:
            return None
        if _login(provider):
            return {"provider": provider, "model": brain.get("model") or BRAINS[provider]["model"], "key": "",
                    "url": "", "label": BRAINS[provider]["label"]}
        if not brain.get("secret"):
            return None
        from ..core import secrets as sealed

        try:
            key = sealed.unseal(brain["secret"])
        except Exception:
            logger.warning("the cloud brain's key couldn't be unsealed")
            return None
        if not key:
            return None
        return {"provider": provider, "model": brain.get("model") or BRAINS[provider]["model"], "key": key,
                "url": BRAINS[provider]["url"], "label": BRAINS[provider]["label"]}

    # -- records ---------------------------------------------------------------------------------------------
    async def _audit(self, event: str, via: str, detail: Dict[str, Any], result: str = "ok") -> None:
        audit = self.services.get("audit")
        if audit is None:
            return
        try:
            await audit.record(event, subject=str(detail.get("app") or detail.get("provider") or "ai apps"),
                               detail={"via": via, **detail}, result=result)
        except Exception:
            logger.debug("couldn't write %s to the audit log", event, exc_info=True)


__all__ = ["AiApps", "BRAINS", "PERMISSION", "SETTING", "digest", "pkce_ok"]
