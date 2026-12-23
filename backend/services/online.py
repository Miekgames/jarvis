"""JARVIS online (3.0): how JARVIS can be reached, and a public link for AI apps -- off unless the owner turns it on.

Three levels, shown in Settings -> Online:

* This PC -- always.
* Your devices -- the owner's own Tailscale devices (their phone), when JARVIS is set up for it in .env
  (JARVIS_HOST and JARVIS_TRUST_TAILNET). Shown as it is, with how to change it; never changed from here.
* A public link -- a https address on the internet, through Tailscale Funnel (Tailscale only, as decided for
  2.0; no router ports). It leads to the connector door (online/door.py) and nothing else: never to JARVIS's
  main server, which trusts this PC. Off by default, it needs the "Public link" permission, turning it on asks
  first, it's in the audit log and the notifications, a sign shows while it's on, and turning it off always
  works -- a lockdown turns it off too.

Tailscale's own answer is what counts: the link is only called on once `tailscale funnel status` lists it, and
JARVIS never takes over a Funnel port the owner uses for something else.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Dict, Optional, Tuple

from ..core.events import bus
from ..core.util import now_iso
from ..online.door import Door

logger = logging.getLogger("jarvis.online")

SETTING = "online"
LINK_PORT = 8443            # Funnel allows 443, 8443 and 10000; 443 is left for the owner's own `tailscale serve`
PERMISSION = "online.link"
EVENT = "online.changed"
_LOOPBACK = ("127.0.0.1", "localhost", "::1", "")


def _short(text: str, limit: int = 300) -> str:
    return " ".join((text or "").split())[:limit]


class Online:
    def __init__(self, services: Dict[str, Any], settings: Any = None):
        self.services = services
        self.settings = settings
        port = int(getattr(settings, "PORT", 8000) or 8000)
        self.door_port = int(os.getenv("JARVIS_DOOR_PORT", "") or port + 43)
        self.door = Door(self.door_port)
        self.last_said = ""                 # Tailscale's last words, shown when something didn't work
        self._made_lock: Optional[asyncio.Lock] = None

    @property
    def _lock(self) -> asyncio.Lock:
        # Made on first use, inside the running loop (Python 3.9 ties a lock to the loop it was made in).
        if self._made_lock is None:
            self._made_lock = asyncio.Lock()
        return self._made_lock

    # -- Tailscale ------------------------------------------------------------------------------
    async def _exec(self, *args: str, timeout: float = 30.0) -> Tuple[int, str]:
        """Run the Tailscale command line. (code, what it printed); 127 when it isn't installed."""
        taildrop = self.services.get("taildrop")
        exe = getattr(taildrop, "executable", None) if taildrop is not None else None
        if exe is None:
            return 127, "Tailscale isn't installed on this PC."
        from ..core.proc import exec_async

        try:
            process = await exec_async(str(exe), *args, stdout=asyncio.subprocess.PIPE,
                                       stderr=asyncio.subprocess.STDOUT)
        except Exception as exc:
            return 1, f"Tailscale couldn't be run: {exc}"
        try:
            out, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                process.kill()
            except Exception:
                pass
            return 124, "Tailscale didn't finish in time (it may be waiting for Funnel to be approved)."
        return process.returncode or 0, out.decode("utf-8", errors="replace")

    async def tailscale(self) -> Dict[str, Any]:
        code, out = await self._exec("status", "--json", timeout=10)
        if code == 127:
            return {"installed": False, "running": False, "name": "", "detail": out}
        try:
            data = json.loads(out or "{}")
        except ValueError:
            return {"installed": True, "running": False, "name": "",
                    "detail": "Tailscale didn't say how it is: " + _short(out, 160)}
        state = str(data.get("BackendState") or "")
        name = str((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
        running = state == "Running"
        return {"installed": True, "running": running, "name": name,
                "detail": "Signed in and running." if running else
                f"Tailscale is {state.lower() or 'not running'}: sign in to it on this PC first."}

    async def _funnel(self) -> Dict[str, Any]:
        code, out = await self._exec("funnel", "status", "--json", timeout=10)
        if code != 0:
            return {}
        try:
            data = json.loads(out or "{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _who_has(self, config: Dict[str, Any]) -> Tuple[bool, bool]:
        """(the link to our door is on, LINK_PORT is used by something else)."""
        suffix = f":{LINK_PORT}"
        ours = f"127.0.0.1:{self.door_port}"
        web = config.get("Web") or {}
        allow = config.get("AllowFunnel") or {}
        mine = theirs = False
        for key in set(web) | set(allow):
            if not str(key).endswith(suffix):
                continue
            if ours in json.dumps(web.get(key) or {}):
                mine = mine or bool(allow.get(key))
            else:
                theirs = True
        tcp = config.get("TCP") or {}
        if str(LINK_PORT) in {str(k) for k in tcp} and not any(str(k).endswith(suffix) for k in web):
            theirs = True                       # a plain TCP forward on that port: someone else's
        return mine, theirs

    # -- the parts ------------------------------------------------------------------------------
    def allowed(self) -> bool:
        permissions = self.services.get("permissions")
        return permissions is None or permissions.allowed(PERMISSION)

    def devices(self) -> Dict[str, Any]:
        host = str(getattr(self.settings, "HOST", "127.0.0.1") or "127.0.0.1")
        trust = bool(getattr(self.settings, "TRUST_TAILNET", False))
        password = str(getattr(self.settings, "AUTH_MODE", "local")) == "password"
        listening = host not in _LOOPBACK
        if listening and (trust or password):
            how = ("Your Tailscale devices can open JARVIS" + (" with your password." if password and not trust
                                                                else ", your phone included."))
            return {"on": True, "how": how}
        return {"on": False,
                "how": "Only this PC can open JARVIS. For your phone, over Tailscale only: set JARVIS_HOST=0.0.0.0 "
                       "and JARVIS_TRUST_TAILNET=true in .env, then restart JARVIS. Nothing else on the network "
                       "gets in."}

    async def saved(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        return ((await store.get(SETTING, {})) or {}) if store is not None else {}

    async def _save(self, **changes: Any) -> None:
        store = self.services.get("settings_store")
        if store is not None:
            await store.set(SETTING, {**(await self.saved()), **changes})

    async def brief(self) -> Dict[str, Any]:
        """Cheap (no Tailscale call): the screen's sign uses it."""
        saved = await self.saved()
        return {"link": bool(saved.get("link")), "url": saved.get("url", ""), "since": saved.get("since", ""),
                "door": self.door.counts()}

    async def status(self) -> Dict[str, Any]:
        return {**(await self.brief()), "this_pc": True, "devices": self.devices(),
                "tailscale": await self.tailscale(), "allowed": self.allowed(), "port": LINK_PORT,
                "last_said": self.last_said}

    async def summary(self) -> str:
        status = await self.status()
        parts = ["This PC can always reach JARVIS.", status["devices"]["how"]]
        if status["link"]:
            parts.append(f"The public link is on ({status['url']}): it reaches only the connector door"
                         + (f", which has {', '.join(status['door']['behind_it'])} behind it." if
                            status["door"]["behind_it"] else ", and nothing is behind the door yet."))
        else:
            parts.append("There's no public link.")
        return " ".join(parts)

    # -- the public link -----------------------------------------------------------------------------
    async def link_on(self, via: str = "screen") -> Tuple[bool, str]:
        if not self.allowed():
            return False, ("A public link needs the “Public link” permission, and it's off. Turn it on in "
                           "Permissions if you want one.")
        async with self._lock:
            ts = await self.tailscale()
            if not ts["installed"]:
                return False, "The public link goes through Tailscale Funnel, and Tailscale isn't installed on this PC."
            if not ts["running"] or not ts["name"]:
                return False, ts["detail"]
            mine, theirs = self._who_has(await self._funnel())
            if theirs:
                return False, (f"Tailscale already uses port {LINK_PORT} for something else, so JARVIS won't take "
                               "it over.")
            opened = await asyncio.get_running_loop().run_in_executor(None, self.door.start)
            if not opened:
                return False, (f"The connector door couldn't open on port {self.door_port}: something else may be "
                               "using it (JARVIS_DOOR_PORT picks another).")
            if not mine:
                _code, out = await self._exec("funnel", "--bg", "--yes", f"--https={LINK_PORT}",
                                              f"http://127.0.0.1:{self.door_port}", timeout=40)
                self.last_said = _short(out)
                mine, _ = self._who_has(await self._funnel())
            if not mine:
                await asyncio.get_running_loop().run_in_executor(None, self.door.stop)
                await self._record("online.link.on", via, result="failed")
                return False, ("Tailscale didn't turn the public link on" + (f": {self.last_said}" if self.last_said
                                                                              else ".")
                               + " Funnel needs HTTPS certificates and the funnel attribute in your tailnet's "
                                 "policy; Tailscale's admin page turns them on.")
            url = f"https://{ts['name']}:{LINK_PORT}/"
            await self._save(link=True, url=url, since=now_iso())
        await self._record("online.link.on", via)
        await self._notify("JARVIS has a public link",
                           f"{url} leads to the connector door, and only that. Turn it off in Settings (Online), or "
                           "say “take JARVIS offline”.")
        bus.publish(EVENT, await self.brief(), source="online")
        behind = self.door.behind()
        return True, (f"JARVIS has a public link: {url}. It reaches only the connector door"
                      + (f" ({', '.join(behind)} behind it)." if behind else ", and nothing is behind the door yet.")
                      + " Say “take JARVIS offline” to close it.")

    async def link_off(self, via: str = "screen") -> Tuple[bool, str]:
        """Always works: whatever Tailscale says, the door is shut, so nothing gets through."""
        async with self._lock:
            was = bool((await self.saved()).get("link"))
            mine, _ = self._who_has(await self._funnel())
            tail = ""
            if mine:
                _code, out = await self._exec("funnel", f"--https={LINK_PORT}", "off", timeout=20)
                still, _ = self._who_has(await self._funnel())
                if still:
                    tail = (" Tailscale still lists the link" + (f" ({_short(out, 160)})" if out.strip() else "")
                            + f", but the door behind it is shut, so nothing gets through. To remove it: "
                              f"tailscale funnel --https={LINK_PORT} off")
            await asyncio.get_running_loop().run_in_executor(None, self.door.stop)
            await self._save(link=False, url="", since="")
        if was or mine:
            await self._record("online.link.off", via)
            bus.publish(EVENT, await self.brief(), source="online")
        if not was and not mine:
            return True, "There's no public link: nothing of JARVIS can be reached from the internet."
        return True, ("The public link is off: nothing of JARVIS can be reached from the internet." if not tail
                      else "The public link is off on JARVIS's side: the door is shut." + tail)

    async def boot(self) -> None:
        """At start: a link that was on gets its door back (Tailscale keeps the link itself across restarts)."""
        try:
            if not (await self.saved()).get("link"):
                return
            mine, _ = self._who_has(await self._funnel())
            if mine and self.allowed():
                await asyncio.get_running_loop().run_in_executor(None, self.door.start)
                return
            await self._save(link=False, url="", since="")
            logger.info("the public link was on, but Tailscale no longer lists it: marked off")
        except Exception:
            logger.exception("couldn't check the public link at start")

    async def close(self) -> None:
        """JARVIS shutting down: the door shuts (the link stays set; it answers again when JARVIS is back)."""
        await asyncio.get_running_loop().run_in_executor(None, self.door.stop)

    async def lockdown(self, _why: str = "") -> str:
        if (await self.saved()).get("link") or self.door.running:
            await self.link_off("lockdown")
            return "the public link"
        return ""

    # -- records ----------------------------------------------------------------------------------------
    async def _record(self, event: str, via: str, result: str = "ok") -> None:
        audit = self.services.get("audit")
        if audit is None:
            return
        try:
            await audit.record(event, subject=f"port {LINK_PORT}", detail={"via": via, "door_port": self.door_port},
                               result=result)
        except Exception:
            logger.debug("couldn't write %s to the audit log", event, exc_info=True)

    async def _notify(self, title: str, body: str) -> None:
        notifications = self.services.get("notifications")
        if notifications is None:
            return
        try:
            await notifications.create(title=title, body=body, priority="high", source="security",
                                       action={"panel": "settings"})
        except Exception:
            logger.debug("couldn't say the link changed", exc_info=True)


__all__ = ["Online", "LINK_PORT", "PERMISSION", "SETTING", "EVENT"]
