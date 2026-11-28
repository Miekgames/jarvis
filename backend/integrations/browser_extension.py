"""The JARVIS Chrome extension's connection: pairing, and asking it things.

The extension (in extensions/chrome, loaded by the owner) connects to this
PC's JARVIS over a WebSocket. JARVIS can then ask it for the current tab's
address, title and text, the selected text, the open tabs, and to open a new
tab -- so "summarise the page I'm on", "what did I select?" and "open my
GitHub in Chrome" work on the owner's real Chrome.

Only a paired extension gets in:

  * Pairing takes a 6-digit code shown by JARVIS, valid for 5 minutes, with
    5 tries; the extension gets a long random token, of which only a hash is
    kept here.
  * Pairing and the connection are refused unless they come from a
    chrome-extension:// origin, so a web page can't pose as the extension.
  * The extension can't send JARVIS commands; it only answers JARVIS's
    questions, and each answer is screened like any web content.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets as pysecrets
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ..core.util import new_id, now_iso

logger = logging.getLogger("jarvis.extension")

CODE_SECONDS = 300
MAX_TRIES = 5
ASK_TIMEOUT_S = 15.0


def origin_ok(origin: Optional[str]) -> bool:
    return bool(origin) and origin.startswith(("chrome-extension://", "moz-extension://", "edge-extension://"))


class BrowserExtension:
    def __init__(self, data_dir: Path, audit=None):
        self.path = Path(data_dir) / "extension.json"
        self.audit = audit
        self._code = ""
        self._code_until = 0.0
        self._tries = 0
        self._socket = None
        self._waiting: Dict[str, asyncio.Future] = {}
        self.connected_at = ""
        self.browser = ""

    # -- pairing -------------------------------------------------------------
    def _load(self) -> Dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def start_pairing(self) -> str:
        self._code = f"{pysecrets.randbelow(1_000_000):06d}"
        self._code_until = time.time() + CODE_SECONDS
        self._tries = 0
        return self._code

    def pair(self, code: str, origin: Optional[str], name: str = "") -> str:
        if not origin_ok(origin):
            raise PermissionError("Pairing only works from the JARVIS extension.")
        if not self._code or time.time() > self._code_until:
            raise PermissionError("There's no pairing code right now. In JARVIS, say “pair the Chrome extension”.")
        self._tries += 1
        if self._tries > MAX_TRIES:
            self._code = ""
            raise PermissionError("Too many wrong codes. Ask JARVIS for a new one.")
        if not pysecrets.compare_digest(str(code).strip(), self._code):
            raise PermissionError("That code isn't right.")
        token = pysecrets.token_urlsafe(32)
        self._save({"token_sha256": hashlib.sha256(token.encode()).hexdigest(), "origin": origin,
                    "name": name[:60], "paired_at": now_iso()})
        self._code = ""
        return token

    # -- pairing by asking: no code to type -------------------------------------
    #
    # A freshly loaded extension asks to connect; JARVIS asks the owner (a
    # confirmation on its own screen, always shown); on a yes the extension
    # collects its token once. Only an extension origin can ask, one request at
    # a time, and an unanswered one lapses after five minutes.
    def ask_to_pair(self, origin: Optional[str], name: str = "") -> Dict[str, Any]:
        if not origin_ok(origin):
            raise PermissionError("Only the JARVIS extension can ask to connect.")
        current = getattr(self, "_ask", None)
        if current and current["origin"] == origin and time.time() < current["until"] and current["status"] == "waiting":
            return {"request_id": current["id"], "new": False}
        self._ask = {"id": pysecrets.token_urlsafe(12), "origin": origin, "name": name[:60], "status": "waiting",
                     "token": "", "until": time.time() + CODE_SECONDS}
        return {"request_id": self._ask["id"], "new": True}

    def decide(self, request_id: str, approved: bool) -> None:
        ask = getattr(self, "_ask", None)
        if not ask or ask["id"] != request_id or ask["status"] != "waiting":
            return
        if not approved:
            ask["status"] = "denied"
            return
        token = pysecrets.token_urlsafe(32)
        self._save({"token_sha256": hashlib.sha256(token.encode()).hexdigest(), "origin": ask["origin"],
                    "name": ask["name"], "paired_at": now_iso()})
        ask.update(status="approved", token=token)

    def collect(self, request_id: str, origin: Optional[str]) -> Dict[str, Any]:
        """The answer for the extension that asked -- its token handed over once."""
        ask = getattr(self, "_ask", None)
        if not ask or ask["id"] != request_id or ask["origin"] != origin:
            return {"status": "unknown"}
        if ask["status"] == "waiting" and time.time() > ask["until"]:
            ask["status"] = "expired"
        if ask["status"] == "approved":
            token, ask["token"], ask["status"] = ask["token"], "", "collected"
            return {"status": "approved", "token": token}
        return {"status": ask["status"]}

    def paired(self) -> bool:
        return bool(self._load().get("token_sha256"))

    def check(self, token: str, origin: Optional[str]) -> bool:
        data = self._load()
        if not data.get("token_sha256") or not origin_ok(origin) or not token:
            return False
        if data.get("origin") and origin != data["origin"]:
            return False
        return pysecrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), data["token_sha256"])

    def unpair(self) -> None:
        self._save({})
        socket, self._socket = self._socket, None
        if socket is not None:
            asyncio.ensure_future(socket.close())

    # -- the live connection ---------------------------------------------------
    async def serve(self, socket, browser: str = "") -> None:
        """Hold a connected extension's socket; route its answers to whoever asked."""
        if self._socket is not None:
            try:
                await self._socket.close()
            except Exception:
                pass
        self._socket = socket
        self.connected_at = now_iso()
        self.browser = browser[:80]
        try:
            while True:
                message = await socket.receive_text()
                try:
                    data = json.loads(message)
                except ValueError:
                    continue
                if data.get("type") == "ping":
                    await socket.send_text(json.dumps({"type": "pong"}))
                    continue
                waiting = self._waiting.pop(str(data.get("id")), None)
                if waiting is not None and not waiting.done():
                    waiting.set_result(data)
        finally:
            if self._socket is socket:
                self._socket = None
            for future in self._waiting.values():
                if not future.done():
                    future.set_exception(ConnectionError("The extension disconnected."))
            self._waiting.clear()

    @property
    def online(self) -> bool:
        return self._socket is not None

    async def ask(self, op: str, **args: Any) -> Dict[str, Any]:
        if self._socket is None:
            raise ConnectionError("The JARVIS Chrome extension isn't connected. "
                                  + ("Open Chrome (the extension connects by itself)." if self.paired() else
                                     "Install it from the extensions/chrome folder and pair it: say “pair the Chrome extension”."))
        ask_id = new_id("ext")
        future = asyncio.get_event_loop().create_future()
        self._waiting[ask_id] = future
        await self._socket.send_text(json.dumps({"id": ask_id, "op": op, **args}))
        try:
            answer = await asyncio.wait_for(future, timeout=ASK_TIMEOUT_S)
        except asyncio.TimeoutError:
            self._waiting.pop(ask_id, None)
            raise ConnectionError("The Chrome extension didn't answer in time.")
        if not answer.get("ok"):
            raise RuntimeError(answer.get("error") or "The extension couldn't do that.")
        if self.audit is not None:
            try:
                await self.audit.record("extension.ask", subject=op)
            except Exception:
                pass
        return answer.get("data") or {}

    def status(self) -> Dict[str, Any]:
        data = self._load()
        return {"paired": bool(data.get("token_sha256")), "connected": self.online,
                "browser": self.browser if self.online else "", "paired_at": data.get("paired_at", ""),
                "pairing": bool(self._code and time.time() < self._code_until)}
