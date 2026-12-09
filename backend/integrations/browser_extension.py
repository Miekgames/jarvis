"""The JARVIS browser extension's connections: pairing, and asking it things.

The extension (in extensions/chrome, loaded by the owner into Chrome, Edge or
both) connects to this PC's JARVIS over a WebSocket. JARVIS can then ask it
for the current tab's address, title and text, the selected text, the open
tabs, bookmarks, history and downloads, and to open a tab or add a bookmark --
so "summarise the page I'm on", "find my bookmark about tax forms" and "what
did I just download?" work on the owner's real browser.

Each browser pairs on its own and keeps its own key; with both connected,
JARVIS asks the one the owner used last, or every one of them for searches.

Only a paired extension gets in:

  * Pairing takes a 6-digit code shown by JARVIS, valid for 5 minutes, with
    5 tries, or the owner's yes on JARVIS's own screen; the extension gets a
    long random token, of which only a hash is kept here.
  * Pairing and the connection are refused unless they come from an
    extension origin, so a web page can't pose as the extension.
  * The extension can't send JARVIS commands. It answers JARVIS's questions,
    and on its own says only three things: which browser the owner is using,
    that a big download finished, and (to have it checked) the address of a
    page the owner opened. Each is handled here; none can make JARVIS act.
"""
from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import logging
import re
import secrets as pysecrets
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.util import new_id, now_iso

logger = logging.getLogger("jarvis.extension")

CODE_SECONDS = 300
MAX_TRIES = 5
ASK_TIMEOUT_S = 15.0
MAX_PAIRINGS = 6
_TURN = itertools.count(1)      # which browser the owner used last: a running order, not a clock


def origin_ok(origin: Optional[str]) -> bool:
    return bool(origin) and origin.startswith(("chrome-extension://", "moz-extension://", "edge-extension://"))


def kind_of(label: str) -> str:
    """'Edg/131.0' or 'Edge' -> 'edge'; anything else Chromium -> 'chrome'."""
    return "edge" if re.match(r"\s*(?:microsoft\s+)?edg", label or "", re.I) else "chrome"


def browser_name(kind_or_label: str) -> str:
    return "Edge" if kind_of(kind_or_label) == "edge" else "Chrome"


class _Link:
    """One connected browser."""

    def __init__(self, pairing: str, socket, label: str):
        self.pairing = pairing
        self.socket = socket
        self.label = label[:80]
        self.kind = kind_of(label)
        self.connected_at = now_iso()
        self.used = next(_TURN)          # when the owner was last in this browser (connecting counts)


class BrowserExtension:
    def __init__(self, data_dir: Path, audit=None):
        self.path = Path(data_dir) / "extension.json"
        self.audit = audit
        self._code = ""
        self._code_until = 0.0
        self._tries = 0
        self._links: Dict[str, _Link] = {}
        self._waiting: Dict[str, asyncio.Future] = {}
        self._waiting_on: Dict[str, str] = {}
        # Set by the container: a big download finished; a page to check.
        self.on_download: Optional[Callable[[Dict[str, Any], str], Awaitable[None]]] = None
        self.check_site: Optional[Callable[[Dict[str, Any], str], Awaitable[Dict[str, Any]]]] = None

    # -- the pairings file -------------------------------------------------------
    def _pairings(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if isinstance(data, dict) and data.get("token_sha256"):        # the one-browser format of 1.x
            return [{"id": "p-first", **{k: data.get(k, "") for k in ("token_sha256", "origin", "name", "paired_at")}}]
        found = data.get("pairings") if isinstance(data, dict) else None
        return [p for p in found or [] if isinstance(p, dict) and p.get("token_sha256")]

    def _write(self, pairings: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"pairings": pairings}, indent=2), encoding="utf-8")

    def _add(self, origin: str, name: str) -> str:
        """A new key for this browser; a browser pairing again replaces its old key."""
        token = pysecrets.token_urlsafe(32)
        name = browser_name(name or "Chrome")
        kept = [p for p in self._pairings() if not (p.get("origin") == origin and p.get("name") == name)]
        kept.append({"id": "p-" + pysecrets.token_hex(4), "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                     "origin": origin, "name": name, "paired_at": now_iso()})
        self._write(kept[-MAX_PAIRINGS:])
        return token

    # -- pairing with a code -----------------------------------------------------
    def start_pairing(self) -> str:
        self._code = f"{pysecrets.randbelow(1_000_000):06d}"
        self._code_until = time.time() + CODE_SECONDS
        self._tries = 0
        return self._code

    def pair(self, code: str, origin: Optional[str], name: str = "") -> str:
        if not origin_ok(origin):
            raise PermissionError("Pairing only works from the JARVIS extension.")
        if not self._code or time.time() > self._code_until:
            raise PermissionError("There's no pairing code right now. In JARVIS, say “pair the browser extension”.")
        self._tries += 1
        if self._tries > MAX_TRIES:
            self._code = ""
            raise PermissionError("Too many wrong codes. Ask JARVIS for a new one.")
        if not pysecrets.compare_digest(str(code).strip(), self._code):
            raise PermissionError("That code isn't right.")
        token = self._add(origin, name)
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
        name = browser_name(name or "Chrome")
        current = getattr(self, "_ask", None)
        if (current and current["origin"] == origin and current["name"] == name and time.time() < current["until"]
                and current["status"] == "waiting"):
            return {"request_id": current["id"], "new": False, "name": name}
        self._ask = {"id": pysecrets.token_urlsafe(12), "origin": origin, "name": name, "status": "waiting",
                     "token": "", "until": time.time() + CODE_SECONDS}
        return {"request_id": self._ask["id"], "new": True, "name": name}

    def decide(self, request_id: str, approved: bool) -> None:
        ask = getattr(self, "_ask", None)
        if not ask or ask["id"] != request_id or ask["status"] != "waiting":
            return
        if not approved:
            ask["status"] = "denied"
            return
        ask.update(status="approved", token=self._add(ask["origin"], ask["name"]))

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
        return bool(self._pairings())

    def which(self, token: str, origin: Optional[str]) -> Optional[Dict[str, Any]]:
        """The pairing this key belongs to, or None."""
        if not token or not origin_ok(origin):
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        for pairing in self._pairings():
            if pairing.get("origin") and origin != pairing["origin"]:
                continue
            if pysecrets.compare_digest(digest, pairing["token_sha256"]):
                return pairing
        return None

    def check(self, token: str, origin: Optional[str]) -> bool:
        return self.which(token, origin) is not None

    def unpair(self, pairing_id: str = "") -> int:
        """Forget one browser's key, or every key; their connections close now."""
        pairings = self._pairings()
        gone = [p for p in pairings if not pairing_id or p["id"] == pairing_id]
        self._write([p for p in pairings if p not in gone])
        for pairing in gone:
            link = self._links.pop(pairing["id"], None)
            if link is not None:
                asyncio.ensure_future(link.socket.close())
        if not pairing_id:                               # links from before pairings had ids
            for key in list(self._links):
                asyncio.ensure_future(self._links.pop(key).socket.close())
        return len(gone)

    # -- the live connections --------------------------------------------------
    async def serve(self, socket, browser: str = "", pairing: str = "") -> None:
        """Hold a connected browser's socket; route its answers to whoever asked."""
        old = self._links.get(pairing)
        if old is not None:
            try:
                await old.socket.close()
            except Exception:
                pass
        link = self._links[pairing] = _Link(pairing, socket, browser or "Chrome")
        try:
            while True:
                message = await socket.receive_text()
                try:
                    data = json.loads(message)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                kind = data.get("type")
                if kind == "ping":
                    await socket.send_text(json.dumps({"type": "pong"}))
                elif kind == "focus":
                    link.used = next(_TURN)
                elif kind == "download_done":
                    await self._download_done(data, link)
                elif kind == "site":
                    await self._site(data, link)
                else:
                    waiting = self._waiting.pop(str(data.get("id")), None)
                    self._waiting_on.pop(str(data.get("id")), None)
                    if waiting is not None and not waiting.done():
                        waiting.set_result(data)
        finally:
            if self._links.get(pairing) is link:
                del self._links[pairing]
            for ask_id, on in list(self._waiting_on.items()):
                if on != pairing:
                    continue
                future = self._waiting.pop(ask_id, None)
                self._waiting_on.pop(ask_id, None)
                if future is not None and not future.done():
                    future.set_exception(ConnectionError(f"{browser_name(link.label)} disconnected."))

    async def _download_done(self, data: Dict[str, Any], link: _Link) -> None:
        if self.on_download is None:
            return
        try:
            await self.on_download(data, browser_name(link.label))
        except Exception:
            logger.debug("couldn't tell the owner about a download", exc_info=True)

    async def _site(self, data: Dict[str, Any], link: _Link) -> None:
        verdict: Dict[str, Any] = {"level": "ok", "reasons": []}
        if self.check_site is not None:
            try:
                verdict = await self.check_site(data, browser_name(link.label))
            except Exception:
                logger.debug("the site check failed", exc_info=True)
        await link.socket.send_text(json.dumps({"type": "site", "id": str(data.get("id", ""))[:40], **verdict}))

    @property
    def online(self) -> bool:
        return bool(self._links)

    @property
    def browser(self) -> str:
        link = self._pick()
        return link.label if link else ""

    def _pick(self, browser: str = "") -> Optional[_Link]:
        """The browser to ask: the one named, else the one the owner used last."""
        if browser in self._links:
            return self._links[browser]
        links = list(self._links.values())
        if browser:
            wanted = kind_of(browser)
            links = [l for l in links if l.kind == wanted]
        return max(links, key=lambda l: l.used) if links else None

    def _not_connected(self, browser: str = "") -> ConnectionError:
        if browser and self._links:
            return ConnectionError(f"{browser_name(browser)} isn't connected to JARVIS right now"
                                   f" ({', '.join(sorted(browser_name(l.label) for l in self._links.values()))} is).")
        if self.paired():
            names = sorted({p.get("name") or "Chrome" for p in self._pairings()})
            return ConnectionError(f"The JARVIS browser extension isn't connected. Open {' or '.join(names)} "
                                   "(the extension connects by itself).")
        return ConnectionError("The JARVIS browser extension isn't installed yet. Load it from the extensions/chrome "
                               "folder into Chrome or Edge and pair it: say “pair the browser extension”.")

    async def ask(self, op: str, browser: str = "", **args: Any) -> Dict[str, Any]:
        link = self._pick(browser)
        if link is None:
            raise self._not_connected(browser)
        ask_id = new_id("ext")
        future = asyncio.get_event_loop().create_future()
        self._waiting[ask_id] = future
        self._waiting_on[ask_id] = link.pairing
        await link.socket.send_text(json.dumps({"id": ask_id, "op": op, **args}))
        try:
            answer = await asyncio.wait_for(future, timeout=ASK_TIMEOUT_S)
        except asyncio.TimeoutError:
            self._waiting.pop(ask_id, None)
            self._waiting_on.pop(ask_id, None)
            raise ConnectionError(f"{browser_name(link.label)} didn't answer in time.")
        if not answer.get("ok"):
            if answer.get("error") == "Unknown request.":        # an extension from before this request existed
                where = "edge://extensions" if link.kind == "edge" else "chrome://extensions"
                raise RuntimeError(f"The JARVIS extension in {browser_name(link.label)} is an older version. "
                                   f"Reload it in {where} (and allow what it asks for), then ask again.")
            raise RuntimeError(answer.get("error") or "The extension couldn't do that.")
        if self.audit is not None:
            try:
                await self.audit.record("extension.ask", subject=op, detail={"browser": browser_name(link.label)})
            except Exception:
                pass
        data = answer.get("data") or {}
        if isinstance(data, dict):
            data.setdefault("via", browser_name(link.label))
            data.setdefault("via_id", link.pairing)
        return data

    async def ask_all(self, op: str, **args: Any) -> List[Dict[str, Any]]:
        """Ask every connected browser; [{'browser', 'id', 'data'} or {'browser', 'id', 'error'}]."""
        if not self._links:
            raise self._not_connected()

        async def one(link: _Link) -> Dict[str, Any]:
            try:
                return {"browser": browser_name(link.label), "id": link.pairing,
                        "data": await self.ask(op, browser=link.pairing, **args)}
            except (ConnectionError, RuntimeError) as exc:
                return {"browser": browser_name(link.label), "id": link.pairing, "error": str(exc)}

        links = sorted(self._links.values(), key=lambda l: -l.used)
        return list(await asyncio.gather(*(one(link) for link in links)))

    def status(self) -> Dict[str, Any]:
        pairings = self._pairings()
        browsers = []
        for p in pairings:
            link = self._links.get(p["id"])
            browsers.append({"id": p["id"], "name": p.get("name") or "Chrome", "paired_at": p.get("paired_at", ""),
                             "connected": link is not None, "version": link.label if link else ""})
        current = self._pick()
        return {"paired": bool(pairings), "connected": self.online,
                "browser": browser_name(current.label) if current else "",
                "paired_at": max((p.get("paired_at", "") for p in pairings), default=""),
                "pairing": bool(self._code and time.time() < self._code_until), "browsers": browsers}
