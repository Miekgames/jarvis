"""Calls and texts (3.0, idea 18), through a phone provider the owner signs up for themselves (Bland first).

Off until the owner, at the PC, adds their own provider key -- sealed with Windows' DPAPI, never shown again and never
sent to a screen -- JARVIS's number from that provider, and their own number. Then:

* Calls only go out. Each asks first (the card says who, the number and what JARVIS will do), and every call opens
  with "this is JARVIS, an AI assistant calling for ...". JARVIS never says it's a person or the owner; told to stop
  calling, it apologises and hangs up. The owner can end a call from the screen, and Stop ends it too.
* Texts with the owner go both ways: a text from the owner's own number is a message to JARVIS, answered by text.
  It counts as a device away from the PC that isn't paired (a sender's number can be faked), so the risky things
  stay off unless the owner switches them on for "Other devices" in Devices.
* Texts to anyone else only go out. Each asks first and says it's from JARVIS, the owner's AI assistant. Their
  replies are dropped unless the owner allowed that number to reply; then the reply is shown to the owner -- JARVIS
  never takes orders from it.
* Limits: at most MAX_TEXTS_PER_HOUR texts out an hour and MAX_CALLS_PER_DAY calls a day; calls end after
  MAX_CALL_MINUTES. Everything sent, received or dropped is in the audit log; texts and calls are kept in
  Communications.

Incoming texts are fetched from the provider every minute while the line is on: JARVIS stays reachable only through
Tailscale, so there's no public address for a provider to post to. Nothing here signs up, buys a number or pays.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso

logger = logging.getLogger("jarvis.phone_line")

SETTING = "phone_line"
MAX_TEXTS_PER_HOUR = 30
MAX_CALLS_PER_DAY = 10
MAX_CALL_MINUTES = 5
MAX_TEXT = 1200
CHECK_EVERY_S = 60
DEFAULTS: Dict[str, Any] = {"provider": "bland", "secret": "", "agent_number": "", "owner_number": "", "on": False,
                            "replies_from": [], "seen_until": ""}


class PhoneLineError(Exception):
    """Said to the owner as it is."""


def normal_number(text: str) -> str:
    """A phone number as +<country><number>. A 10-digit number is taken as North American (+1)."""
    raw = str(text or "").strip()
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+") and 8 <= len(digits) <= 15:
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    raise PhoneLineError("Write the number with its country code, like +1 555 123 4567.")


def shown_number(number: str) -> str:
    """For the screen: the last 4 digits only."""
    digits = re.sub(r"\D", "", number or "")
    return f"•••{digits[-4:]}" if len(digits) >= 4 else ""


def signed(body: str, owner: str) -> str:
    """A text to someone else: it says who sent it, every time."""
    who = f"{owner}'s AI assistant" if owner else "an AI assistant"
    return f"{body.strip()}\n\n— JARVIS, {who}"


def first_sentence(owner: str) -> str:
    return f"Hi, this is JARVIS, an AI assistant calling for {owner}." if owner else \
        "Hi, this is JARVIS, an AI assistant."


def call_task(purpose: str, owner: str) -> str:
    """What the provider's voice agent is told. The disclosure and the limits aren't the owner's to remove."""
    who = owner or "the person you work for"
    return (
        f"You are JARVIS, an AI assistant phoning on behalf of {who}. Start by saying you are an AI assistant calling "
        f"for {who}. Never say or suggest that you are a person, or that you are {who}. "
        f"Your task: {purpose.strip()} "
        "Be brief, polite and clear. Don't agree to pay, buy, sign up for or promise anything, and don't share any "
        "personal details beyond what the task needs. If they ask you to stop calling or don't want to talk, "
        "apologise and end the call."
    )


# -- the provider -------------------------------------------------------------------------------------------------
Http = Callable[[str, str, Dict[str, str], Optional[Dict[str, Any]], Optional[Dict[str, Any]]],
                Awaitable[Tuple[int, Any]]]


async def _httpx(method: str, url: str, headers: Dict[str, str], body: Optional[Dict[str, Any]],
                 params: Optional[Dict[str, Any]]) -> Tuple[int, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=20.0) as client:
        answer = await client.request(method, url, headers=headers, json=body, params=params)
    try:
        return answer.status_code, answer.json()
    except ValueError:
        return answer.status_code, {"message": answer.text[:300]}


class Bland:
    """Bland (bland.ai): calls by its voice agent, and texts. The owner's own account and key.

    Calls: POST /v1/calls, POST /v1/calls/{id}/stop, GET /v1/calls/{id} -- as Bland's API reference gives them.
    Texts: Bland's pages give only the pattern /v1/sms/* and the fields (user_number, agent_number, agent_message;
    a conversation's data.messages with sender USER or AGENT). The three paths below follow that pattern and are
    untested here without an account: if Bland names them differently, they're fixed in this one place. Texts need
    a Bland plan with SMS and a number registered for it (A2P in the US)."""

    name, label = "bland", "Bland"
    BASE = "https://api.bland.ai"
    SMS_SEND = "/v1/sms/send"
    SMS_CONVERSATIONS = "/v1/sms/conversations"

    def __init__(self, key: str, http: Optional[Http] = None):
        self._key = key
        self._http = http or _httpx

    async def _ask(self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
                   params: Optional[Dict[str, Any]] = None) -> Any:
        try:
            status, answer = await self._http(method, self.BASE + path, {"authorization": f"Bearer {self._key}"},
                                              body, params)
        except Exception as exc:
            raise PhoneLineError(f"Bland couldn't be reached ({type(exc).__name__}).")
        if status >= 400 or (isinstance(answer, dict) and (answer.get("status") == "error" or answer.get("errors"))):
            said = ""
            if isinstance(answer, dict):
                errors = answer.get("errors")
                said = answer.get("message") or (json.dumps(errors)[:200] if errors else "")
            raise PhoneLineError(f"Bland said no ({status}): {said or 'no reason given'}.")
        return answer

    async def call(self, to: str, task: str, opening: str, max_minutes: int) -> str:
        answer = await self._ask("POST", "/v1/calls", {
            "phone_number": to, "task": task, "first_sentence": opening, "max_duration": max_minutes,
            "record": False, "wait_for_greeting": True, "metadata": {"from": "jarvis"}})
        call_id = (answer or {}).get("call_id") if isinstance(answer, dict) else None
        if not call_id:
            raise PhoneLineError("Bland didn't say the call started.")
        return str(call_id)

    async def end_call(self, call_id: str) -> None:
        await self._ask("POST", f"/v1/calls/{call_id}/stop")

    async def call_details(self, call_id: str) -> Dict[str, Any]:
        answer = await self._ask("GET", f"/v1/calls/{call_id}") or {}
        return {"status": answer.get("status") or answer.get("queue_status") or "unknown",
                "done": bool(answer.get("completed")), "summary": answer.get("summary") or "",
                "transcript": answer.get("concatenated_transcript") or "", "answered_by": answer.get("answered_by")}

    async def text(self, to: str, body: str, from_number: str) -> str:
        answer = await self._ask("POST", self.SMS_SEND, {"user_number": to, "agent_number": from_number,
                                                         "agent_message": body})
        data = (answer or {}).get("data") or {} if isinstance(answer, dict) else {}
        return str(data.get("message_id") or data.get("conversation_id") or "")

    async def incoming_since(self, since: str, agent_number: str) -> List[Dict[str, str]]:
        """Texts people sent to JARVIS's number after `since` (ISO time), oldest first."""
        filters = [{"field": "agent_number", "operator": "eq", "value": agent_number}]
        if since:
            filters.append({"field": "updated_at", "operator": "gt", "value": since})
        listed = await self._ask("GET", self.SMS_CONVERSATIONS, params={
            "limit": 20, "sort_by": "last_message_at", "ascending": "false", "filters": json.dumps(filters)})
        found: List[Dict[str, str]] = []
        for conversation in ((listed or {}).get("data") or [])[:20]:
            if since and str(conversation.get("last_message_at") or "") <= since:
                continue
            one = await self._ask("GET", f"{self.SMS_CONVERSATIONS}/{conversation.get('id')}")
            for message in (((one or {}).get("data") or {}).get("messages") or []):
                if message.get("sender") != "USER" or str(message.get("created_at") or "") <= since:
                    continue
                found.append({"id": str(message.get("id") or ""), "from": str(message.get("from") or
                                                                              conversation.get("user_number") or ""),
                              "body": str(message.get("message") or ""), "at": str(message.get("created_at") or "")})
        return sorted(found, key=lambda m: m["at"])


PROVIDERS = {"bland": Bland}


# -- the line -----------------------------------------------------------------------------------------------------
class PhoneLine:
    def __init__(self, services: Dict[str, Any], settings: Any = None, http: Optional[Http] = None,
                 checks_texts: bool = True):
        self.services = services
        self.settings = settings
        self._http = http
        self._checks_texts = checks_texts                  # False: nothing runs by itself (tests)
        self._sent: List[float] = []
        self._calls: List[float] = []
        self._live: Dict[str, Dict[str, Any]] = {}
        self._task: Optional[asyncio.Task] = None
        self._conversation: Optional[str] = None          # the owner's texts carry on one conversation

    # -- settings ---------------------------------------------------------------------------------------------
    def _state(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        kept = (store.get_cached(SETTING, {}) or {}) if store is not None else {}
        return {**DEFAULTS, **kept}

    async def _keep(self, state: Dict[str, Any]) -> None:
        store = self.services.get("settings_store")
        if store is not None:
            await store.set(SETTING, state)

    def status(self) -> Dict[str, Any]:
        """For the screen: never the key, and only the last digits of the numbers."""
        state = self._state()
        missing = [what for what, have in (("your provider key", state["secret"]),
                                           ("JARVIS's number", state["agent_number"]),
                                           ("your number", state["owner_number"])) if not have]
        return {"on": bool(state["on"]) and not missing, "provider": state["provider"],
                "providers": [{"name": k, "label": v.label} for k, v in PROVIDERS.items()],
                "key": "saved" if state["secret"] else "none",
                "agent_number": shown_number(state["agent_number"]), "owner_number": shown_number(state["owner_number"]),
                "replies_from": [shown_number(n) for n in state["replies_from"]],
                "missing": missing, "live_calls": [{"id": k, **{x: v[x] for x in ("to", "started")}}
                                                   for k, v in self._live.items()],
                "limits": {"texts_per_hour": MAX_TEXTS_PER_HOUR, "calls_per_day": MAX_CALLS_PER_DAY,
                           "call_minutes": MAX_CALL_MINUTES}}

    async def configure(self, changes: Dict[str, Any], at_pc: bool, via: str = "screen") -> str:
        """Giving more (a key, numbers, turning on, letting someone reply) only at the PC; taking away anywhere."""
        state = self._state()
        if "on" in changes:
            changes = {**changes, "on": changes["on"] is True}
        gives = any(k in changes for k in ("key", "agent_number", "owner_number", "allow_reply")) or \
            changes.get("on") is True or changes.get("provider") not in (None, state["provider"])
        if gives and not at_pc:
            raise PhoneLineError("That's done at the PC: calls and texts cost money and speak for you.")
        said: List[str] = []
        if "provider" in changes:
            if changes["provider"] not in PROVIDERS:
                raise PhoneLineError("JARVIS can call and text through Bland for now.")
            state["provider"] = changes["provider"]
        if "key" in changes:
            key = str(changes["key"] or "").strip()
            if key and (len(key) < 16 or len(key) > 400 or any(c.isspace() for c in key)):
                raise PhoneLineError("That doesn't look like an API key.")
            from ..core import secrets as sealed

            state["secret"] = sealed.seal(key) if key else ""
            said.append("Key saved (sealed on this PC)." if key else "Key removed.")
            if not key:
                state["on"] = False
        for field in ("agent_number", "owner_number"):
            if field in changes:
                state[field] = normal_number(changes[field]) if changes[field] else ""
                said.append(("JARVIS's" if field == "agent_number" else "Your") + " number saved." if state[field]
                            else ("JARVIS's" if field == "agent_number" else "Your") + " number removed.")
        if changes.get("allow_reply"):
            number = normal_number(changes["allow_reply"])
            if number not in state["replies_from"]:
                state["replies_from"] = state["replies_from"] + [number]
            said.append(f"Replies from {shown_number(number)} will reach you.")
        if changes.get("stop_reply"):
            gone = str(changes["stop_reply"])
            state["replies_from"] = [n for n in state["replies_from"]
                                     if shown_number(n) != gone and n != gone]
            said.append("Their replies won't reach you any more.")
        if "on" in changes:
            if changes["on"]:
                missing = [what for what, have in (("your provider key", state["secret"]),
                                                   ("JARVIS's number", state["agent_number"]),
                                                   ("your number", state["owner_number"])) if not have]
                if missing:
                    raise PhoneLineError("First add " + ", ".join(missing) + ".")
                state["on"] = True
                state["seen_until"] = state["seen_until"] or now_iso()
                said.append("Calls and texts are on.")
            else:
                state["on"] = False
                said.append("Calls and texts are off.")
        await self._keep(state)
        await self._audit("phone_line.settings", via, {k: ("set" if v else "cleared") for k, v in changes.items()})
        if state["on"] and self._checks_texts:
            self.start()
        return " ".join(said) or "Nothing changed."

    async def lockdown(self, _why: str = "") -> str:
        state = self._state()
        was = bool(state["on"])
        if was:
            state["on"] = False
            await self._keep(state)
        ended = await self.end_calls("locked down")
        return "calls and texts" if was or ended else ""

    # -- the provider ---------------------------------------------------------------------------------------------
    def _provider(self):
        state = self._state()
        if not state["on"]:
            raise PhoneLineError("Calls and texts are off. Turn them on at the PC: Settings, Calls and texts.")
        from ..core import secrets as sealed

        try:
            key = sealed.unseal(state["secret"])
        except Exception:
            key = ""
        if not key:
            raise PhoneLineError("The provider key couldn't be opened on this PC: add it again in Settings.")
        return PROVIDERS[state["provider"]](key, http=self._http), state

    async def _owner(self) -> str:
        from ..ai.tools.models3d_tools import owner_name

        return await owner_name({**self.services, "settings": self.services.get("settings") or self.settings})

    async def who(self, to: str) -> Tuple[str, str]:
        """(name, number) for a contact's name or a number."""
        try:
            return "", normal_number(to)
        except PhoneLineError:
            pass
        db = self.services.get("db")
        row = None
        if db is not None and (to or "").strip():
            row = await db.fetch_one("SELECT name, phone FROM contacts WHERE name LIKE ? ORDER BY name LIMIT 1",
                                     (f"%{to.strip()}%",))
        if row is None:
            raise PhoneLineError(f"There's no contact called “{to}”. Give the number, or save them as a contact.")
        try:
            from ..security.vault import reveal

            phone = reveal(row["phone"])
        except Exception:
            phone = row["phone"]
        if not phone:
            raise PhoneLineError(f"{row['name']} has no phone number saved.")
        return row["name"], normal_number(phone)

    # -- out ------------------------------------------------------------------------------------------------------
    def _room(self, kept: List[float], most: int, span_s: float, what: str) -> None:
        now = time.monotonic()
        kept[:] = [t for t in kept if now - t < span_s]
        if len(kept) >= most:
            raise PhoneLineError(f"That's the limit of {most} {what}. It resets on its own.")
        kept.append(now)

    async def send_text(self, to: str, body: str, via: str = "chat") -> Dict[str, Any]:
        provider, state = self._provider()
        name, number = await self.who(to)
        body = (body or "").strip()
        if not body:
            raise PhoneLineError("There's nothing to text.")
        to_owner = number == state["owner_number"]
        text = body[:MAX_TEXT] if to_owner else signed(body[:MAX_TEXT], await self._owner())
        self._room(self._sent, MAX_TEXTS_PER_HOUR, 3600, "texts an hour")
        sent_id = await provider.text(number, text, state["agent_number"])
        await self._remember("sms", "outbound", text, "sent", {"to": shown_number(number), "name": name,
                                                               "id": sent_id})
        await self._audit("phone_line.text", via, {"to": shown_number(number), "name": name, "owner": to_owner})
        return {"to": name or shown_number(number), "number": shown_number(number), "text": text, "owner": to_owner}

    async def place_call(self, to: str, purpose: str, via: str = "chat") -> Dict[str, Any]:
        provider, state = self._provider()
        name, number = await self.who(to)
        purpose = (purpose or "").strip()
        if not purpose:
            raise PhoneLineError("What should JARVIS say on the call?")
        owner = await self._owner()
        self._room(self._calls, MAX_CALLS_PER_DAY, 86400, "calls a day")
        call_id = await provider.call(number, call_task(purpose, owner), first_sentence(owner), MAX_CALL_MINUTES)
        self._live[call_id] = {"to": name or shown_number(number), "started": now_iso()}
        await self._remember("call", "outbound", purpose, "calling", {"to": shown_number(number), "name": name,
                                                                      "id": call_id})
        await self._audit("phone_line.call", via, {"to": shown_number(number), "name": name, "call": call_id})
        return {"id": call_id, "to": name or shown_number(number), "number": shown_number(number),
                "opening": first_sentence(owner)}

    async def call_status(self, call_id: str = "") -> Dict[str, Any]:
        provider, _ = self._provider()
        call_id = call_id or next(reversed(self._live), "")
        if not call_id:
            raise PhoneLineError("There's no call to look at.")
        details = await provider.call_details(call_id)
        if details["done"]:
            self._live.pop(call_id, None)
        return {"id": call_id, **details}

    async def end_calls(self, why: str = "") -> int:
        """Ends every call JARVIS has going (the screen's button, Stop, a lockdown)."""
        if not self._live:
            return 0
        try:
            provider, _ = self._provider()
        except PhoneLineError:
            provider = None
        ended = 0
        for call_id in list(self._live):
            try:
                if provider is not None:
                    await provider.end_call(call_id)
                ended += 1
            except PhoneLineError as exc:
                logger.warning("couldn't end call %s: %s", call_id, exc)
            self._live.pop(call_id, None)
        if ended:
            await self._audit("phone_line.hang_up", why or "screen", {"calls": ended})
        return ended

    # -- in -------------------------------------------------------------------------------------------------------
    async def check_incoming(self) -> Dict[str, int]:
        """New texts: the owner's are messages to JARVIS (answered by text); allowed people's are shown to the
        owner; everyone else's are dropped."""
        provider, state = self._provider()
        texts = await provider.incoming_since(state["seen_until"], state["agent_number"])
        counts = {"owner": 0, "shown": 0, "dropped": 0}
        newest = state["seen_until"]
        for message in texts[:10]:
            newest = max(newest, message["at"])
            try:
                sender = normal_number(message["from"])
            except PhoneLineError:
                sender = ""
            if sender and sender == state["owner_number"]:
                counts["owner"] += 1
                await self._remember("sms", "inbound", message["body"], "received", {"from": "you"})
                # Its own task, so the origin it sets (a device that isn't paired) stays with that answer.
                await asyncio.get_event_loop().create_task(self._answer_owner(message["body"]))
            elif sender and sender in state["replies_from"]:
                counts["shown"] += 1
                await self._remember("sms", "inbound", message["body"], "received", {"from": shown_number(sender)})
                notes = self.services.get("notifications")
                if notes is not None:
                    await notes.create(f"Text from {await self._name_of(sender)}", message["body"][:300],
                                       source="texts")
            else:
                counts["dropped"] += 1
        if newest != state["seen_until"]:
            fresh = self._state()
            fresh["seen_until"] = newest
            await self._keep(fresh)
        if any(counts.values()):
            await self._audit("phone_line.incoming", "provider", counts)
        return counts

    async def _name_of(self, number: str) -> str:
        db = self.services.get("db")
        if db is not None:
            try:
                for row in await db.fetch_all("SELECT name, phone FROM contacts WHERE phone != ''"):
                    try:
                        from ..security.vault import reveal

                        phone = reveal(row["phone"])
                    except Exception:
                        phone = row["phone"]
                    try:
                        if normal_number(phone) == number:
                            return row["name"]
                    except PhoneLineError:
                        continue
            except Exception:
                pass
        return shown_number(number)

    async def _answer_owner(self, words: str) -> None:
        orchestrator = self.services.get("orchestrator")
        if orchestrator is None or not words.strip():
            return
        from ..security.context import set_origin

        # A sender's number can be faked: the owner's texts count as a device that isn't paired.
        set_origin(local=False, device="text:owner", authorized=None)
        final = ""
        try:
            async for event in orchestrator.chat(words.strip()[:2000], conversation_id=self._conversation,
                                                 source="sms", stream=False):
                if event.get("type") == "final":
                    final = event.get("text") or ""
                    self._conversation = event.get("conversation_id") or self._conversation
                elif event.get("type") == "error":
                    final = "Sorry, I couldn't answer that just now."
        except Exception:
            logger.exception("answering a text failed")
            final = "Sorry, I couldn't answer that just now."
        if final:
            from .shortcut_keys import speakable

            try:
                provider, state = self._provider()
                self._room(self._sent, MAX_TEXTS_PER_HOUR, 3600, "texts an hour")
                await provider.text(state["owner_number"], speakable(final)[:MAX_TEXT], state["agent_number"])
                await self._remember("sms", "outbound", speakable(final)[:MAX_TEXT], "sent", {"to": "you"})
            except PhoneLineError as exc:
                logger.warning("couldn't text the answer back: %s", exc)

    # -- running ----------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._task is None or self._task.done():
            try:
                self._task = asyncio.get_event_loop().create_task(self._run(), name="phone-line")
            except RuntimeError:
                self._task = None

    async def _run(self) -> None:
        while self._state()["on"]:
            try:
                await self.check_incoming()
            except PhoneLineError as exc:
                logger.info("texts not checked: %s", exc)
            except Exception:
                logger.exception("checking texts failed")
            await asyncio.sleep(CHECK_EVERY_S)

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()

    # -- records ------------------------------------------------------------------------------------------------
    async def _remember(self, channel: str, direction: str, body: str, status: str, meta: Dict[str, Any]) -> None:
        db = self.services.get("db")
        if db is None:
            return
        try:
            await db.execute(
                "INSERT INTO communications (id, ts, contact_id, channel, direction, subject, body, status, meta)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (new_id("cmm"), now_iso(), None, channel, direction, "", body[:4000], status, json.dumps(meta)))
        except Exception:
            logger.debug("couldn't keep the text/call", exc_info=True)

    async def _audit(self, event: str, via: str, detail: Dict[str, Any]) -> None:
        audit = self.services.get("audit")
        if audit is not None:
            try:
                await audit.record(event, subject="calls and texts", detail={"via": via, **detail})
            except Exception:
                logger.debug("audit failed", exc_info=True)


__all__ = ["Bland", "MAX_CALLS_PER_DAY", "MAX_CALL_MINUTES", "MAX_TEXTS_PER_HOUR", "PROVIDERS", "PhoneLine",
           "PhoneLineError", "SETTING", "call_task", "first_sentence", "normal_number", "shown_number", "signed"]
