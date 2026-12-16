"""The security check-up (2.0 security: diagnostics and credential exposure).

One pass over everything that keeps JARVIS safe, each answered from what is really there:

- personal text really is encrypted on disk (rows still plain are counted, never shown);
- keys and passwords are sealed: .env and JARVIS's own files are read for secrets kept in plain
  text (names only, never a value);
- no keys or passwords are sitting in past chats (counted with the same patterns that keep them
  away from the model);
- who can get in: the sign-in mode, the network address it answers on, and sign-ins;
- paired devices, what each may do, and the ones not seen for a month;
- remote control, the browser extension and Discord;
- the Guardian, the permissions, the web filter, backups, the audit log and record tidying;
- Windows' own antivirus.

Every check is separate: one that fails to read says "Couldn't check" rather than passing.
Statuses: ok, info (worth knowing, nothing wrong), warn (worth fixing), bad (fix it), unknown.
The result keeps no secrets, so it is saved as it is and shown on any screen.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.util import now_iso, parse_iso

logger = logging.getLogger("jarvis.checkup")

SETTING = "security_checkup"
RUN_EVERY_DAYS = 7
CHECK_TIMEOUT = 25.0
CHAT_SCAN_LIMIT = 20000
UNSEEN_DAYS = 30
ORDER = {"bad": 0, "warn": 1, "unknown": 2, "info": 3, "ok": 4}

_SECRET_FIELD = ("password", "token", "secret", "api_key", "apikey", "client_secret", "refresh", "access_key")
_HASHED_FIELD = ("sha256", "hash", "fingerprint", "_at", "storage", "saved", "expires")


def check(id: str, title: str, status: str, detail: str, fix: str = "",
          action: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {"id": id, "title": title, "status": status, "detail": detail, "fix": fix}
    if action:
        out["action"] = action
    return out


def _ago(iso: str) -> str:
    when = parse_iso(iso or "")
    if when is None:
        return "never"
    days = (datetime.now(timezone.utc) - when.astimezone(timezone.utc)).days
    return "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"


def _plural(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


class CheckUp:
    def __init__(self, services: Dict[str, Any], settings, root: Optional[Path] = None):
        self.services = services
        self.settings = settings
        self.root = Path(root) if root else Path(getattr(settings, "ROOT", Path(".")))
        self._lock = asyncio.Lock()

    def _get(self, name: str) -> Any:
        return self.services.get(name)

    # ==================================================================
    async def run(self) -> Dict[str, Any]:
        async with self._lock:
            checks: List[Callable[[], Awaitable[Dict[str, Any]]]] = [
                self.encryption, self.secrets_on_disk, self.secrets_in_chats, self.sign_in, self.devices,
                self.remote_control, self.browser_extension, self.discord, self.guardian, self.permissions,
                self.web_filter, self.backups, self.audit_log, self.tidying, self.antivirus,
            ]

            async def one(fn) -> Dict[str, Any]:
                name = fn.__name__
                try:
                    return await asyncio.wait_for(fn(), timeout=CHECK_TIMEOUT)
                except asyncio.TimeoutError:
                    return check(name, _TITLES.get(name, name), "unknown", "Couldn't check: it took too long.")
                except Exception as exc:
                    logger.debug("check %s failed", name, exc_info=True)
                    return check(name, _TITLES.get(name, name), "unknown", f"Couldn't check: {exc}")

            results = list(await asyncio.gather(*(one(fn) for fn in checks)))
            counts: Dict[str, int] = {}
            for item in results:
                counts[item["status"]] = counts.get(item["status"], 0) + 1
            result = {"ran_at": now_iso(), "counts": counts, "checks": results,
                      "summary": summary_line(counts)}
            await self._remember(result)
            return result

    async def last(self) -> Optional[Dict[str, Any]]:
        store = self._get("settings_store")
        if store is None:
            return None
        saved = await store.get(SETTING, {}) or {}
        return saved.get("last") or None

    async def _remember(self, result: Dict[str, Any]) -> None:
        store = self._get("settings_store")
        if store is None:
            return
        saved = dict(await store.get(SETTING, {}) or {})
        saved["previous_bad"] = sorted(c["id"] for c in ((saved.get("last") or {}).get("checks") or [])
                                       if c.get("status") == "bad")
        saved["last"] = result
        await store.set(SETTING, saved)

    async def run_if_due(self, now: Optional[datetime] = None) -> str:
        """Weekly, from the reliability check. A newly failing check is one notification."""
        last = await self.last()
        current = now or datetime.now(timezone.utc)
        ran = parse_iso((last or {}).get("ran_at") or "")
        if ran is not None and current - ran.astimezone(timezone.utc) < timedelta(days=RUN_EVERY_DAYS):
            return "not due"
        before = set()
        if last:
            before = {c["id"] for c in last.get("checks") or [] if c.get("status") == "bad"}
        result = await self.run()
        new_bad = [c for c in result["checks"] if c["status"] == "bad" and c["id"] not in before]
        notifications = self._get("notifications")
        if new_bad and notifications is not None:
            try:
                await notifications.create(
                    "Security check-up: " + _plural(len(new_bad), "thing needs", "things need") + " fixing",
                    "\n".join(f"{c['title']}: {c['detail']}" for c in new_bad)[:900]
                    + "\nOpen the Security Center to see what to do.",
                    priority="high", source="security", action={"panel": "security"})
            except Exception:
                logger.debug("check-up notification failed", exc_info=True)
        return result["summary"]

    # ==================================================================
    # the checks
    # ==================================================================
    async def encryption(self) -> Dict[str, Any]:
        from . import vault

        title = _TITLES["encryption"]
        if vault.locked():
            return check("encryption", title, "bad",
                         "This Windows account can't open the key to your conversations, memories and notes "
                         "(usually after Windows was reset), so they can't be read.",
                         "Enter your recovery code under Security → Recovery code, at the PC."
                         if vault.locked().get("recoverable") else "No recovery code was made, so they can't be "
                         "opened here.", {"kind": "open", "label": "Recovery code", "section": "recovery"})
        if not vault.active():
            return check("encryption", title, "bad",
                         "The vault isn't open, so new personal text is being saved without encryption.",
                         "Restart JARVIS. If this stays, the log says why the vault couldn't open.")
        db = self._get("db")
        plain = 0
        where: List[str] = []
        for table, columns in vault.PROTECTED.items():
            for column in columns:
                try:
                    n = int(await db.fetch_value(
                        f"SELECT COUNT(*) FROM {table} WHERE {column} IS NOT NULL AND {column} != ''"
                        f" AND substr({column}, 1, 5) != ?", (vault.PREFIX,), default=0) or 0)
                except Exception:
                    continue                          # a table this database doesn't have
                if n:
                    plain += n
                    where.append(table)
        for table, columns in vault.FINGERPRINTED.items():
            for column in columns:
                try:
                    n = int(await db.fetch_value(
                        f"SELECT COUNT(*) FROM {table} WHERE {column} IS NOT NULL AND {column} != ''"
                        f" AND substr({column}, 1, 4) != ?", (vault.FINGERPRINT,), default=0) or 0)
                except Exception:
                    continue
                if n:
                    plain += n
                    where.append(table)
        if plain:
            return check("encryption", title, "warn",
                         f"{_plural(plain, 'entry', 'entries')} in {', '.join(sorted(set(where)))} "
                         "aren't encrypted yet.",
                         "They're encrypted the next time JARVIS starts. Restart it to do it now.")
        store = self._get("settings_store")
        recovery = (await vault.recovery_status(store)) if store is not None else {"has_code": True}
        if not recovery["has_code"]:
            return check("encryption", title, "ok",
                         "Chats, memory, notes, the activity log and everything else personal are encrypted on "
                         "disk with a key only this Windows account can open. There's no recovery code yet, so "
                         "if Windows is ever reset they can't be read again.",
                         "Make a recovery code under Security → Recovery code, at the PC.",
                         {"kind": "open", "label": "Make a recovery code", "section": "recovery"})
        return check("encryption", title, "ok",
                     "Chats, memory, notes, the activity log and everything else personal are encrypted on "
                     "disk with a key only this Windows account can open, and a recovery code opens it after a "
                     "Windows reset.")

    async def secrets_on_disk(self) -> Dict[str, Any]:
        from .sealed_env import env_copies, plain_secrets, sealed_names

        title = _TITLES["secrets_on_disk"]
        env = self.root / ".env"
        loop = asyncio.get_event_loop()
        names = await loop.run_in_executor(None, plain_secrets, env)
        files = await loop.run_in_executor(None, _plain_in_files, Path(self.settings.DATA_DIR))
        sealed = await loop.run_in_executor(None, sealed_names, env)
        copies = await loop.run_in_executor(None, env_copies, self.root)
        problems = []
        if names:
            problems.append(f"in .env: {', '.join(names)}")
        if copies:
            problems.append("in old copies of .env, which JARVIS never reads: "
                            + "; ".join(f"{name} ({', '.join(keys)})" for name, keys in copies.items()))
        if files:
            problems.append("in " + "; ".join(f"{name} ({', '.join(fields)})" for name, fields in files.items()))
        if problems:
            action: Optional[Dict[str, Any]] = None
            if names or copies:
                action = {"kind": "seal_env", "label": "Seal them", "names": names}
                if copies:
                    action["copies"] = list(copies)
            return check("secrets_on_disk", title, "warn",
                         "Kept in plain text " + "; ".join(problems) + ".",
                         ("Seal moves the .env ones into .env.sealed, encrypted for this Windows account; "
                          "JARVIS reads them from there. " if names else "")
                         + ("Seal also cleans the old copies without losing anything: a key that's the same as "
                            "the one in use is taken out, and a different one is sealed in a file beside the "
                            "copy. " if copies else "")
                         + ("Reconnect the others from their own screen to have them saved sealed." if files else ""),
                         action)
        extra = f" {_plural(len(sealed), 'key')} from .env {'is' if len(sealed) == 1 else 'are'} sealed." if sealed else ""
        return check("secrets_on_disk", title, "ok",
                     "Saved passwords and tokens are sealed with Windows' own encryption; nothing secret is "
                     "in plain text in .env or JARVIS's files." + extra)

    async def secrets_in_chats(self) -> Dict[str, Any]:
        title = _TITLES["secrets_in_chats"]
        found = await find_secrets_in_chats(self._get("db"))
        if not found["messages"]:
            return check("secrets_in_chats", title, "ok", "No keys, tokens or passwords in your past chats.")
        kinds = ", ".join(f"{_plural(n, k.replace('_', ' '))}" for k, n in sorted(found["kinds"].items()))
        return check("secrets_in_chats", title, "warn",
                     f"{_plural(found['messages'], 'message')} in your chats hold what look like keys "
                     f"or tokens ({kinds}). They're encrypted on disk, but they don't need to be kept at all.",
                     "Remove them: each one is replaced with a note saying a key was removed. "
                     "If one is still in use, add it in its own settings screen instead.",
                     {"kind": "clear_chat_secrets", "label": "Remove them", "count": found["messages"]})

    async def sign_in(self) -> Dict[str, Any]:
        title = _TITLES["sign_in"]
        mode = (getattr(self.settings, "AUTH_MODE", "local") or "local").lower()
        host = str(getattr(self.settings, "HOST", "127.0.0.1") or "")
        tailnet = bool(getattr(self.settings, "TRUST_TAILNET", False))
        everywhere = host in ("0.0.0.0", "::", "")
        lan = _lan_addresses() if everywhere else []
        sessions = await self._sessions()
        seen = f" {_plural(sessions, 'sign-in')} used in the last 30 days." if sessions is not None else ""
        if mode == "local":
            who = "this PC" + (" and your own Tailscale devices" if tailnet else "")
            if everywhere and lan:
                return check("sign_in", title, "info",
                             f"Only {who} are let in. Devices on your home network can reach the page "
                             f"({', '.join(lan[:3])}) but are turned away." + seen,
                             "To stop it answering on the home network at all, set JARVIS_HOST in .env to "
                             "this PC's Tailscale address and restart.")
            return check("sign_in", title, "ok", f"Only {who} are let in." + seen)
        auth_db = self._get("db")
        has_password = False
        try:
            has_password = bool(await auth_db.fetch_value(
                "SELECT password_hash FROM users WHERE role = 'owner' LIMIT 1", default=""))
        except Exception:
            pass
        if not has_password:
            return check("sign_in", title, "bad", "Password sign-in is on but no password is set, so nobody "
                         "can sign in from another device.", "Set JARVIS_PASSWORD in .env and restart.")
        if everywhere and lan:
            return check("sign_in", title, "warn",
                         f"Anyone on your home network ({', '.join(lan[:3])}) can reach the sign-in page and "
                         "try the password." + seen,
                         "Use a long password, or set JARVIS_HOST to a Tailscale address to keep it off "
                         "the home network.")
        return check("sign_in", title, "ok", "A password is needed from other devices." + seen)

    async def _sessions(self) -> Optional[int]:
        db = self._get("db")
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
            return int(await db.fetch_value(
                "SELECT COUNT(DISTINCT COALESCE(ip, '') || '|' || COALESCE(client, '')) FROM sessions"
                " WHERE last_seen > ?", (cutoff,), default=0) or 0)
        except Exception:
            return None

    async def devices(self) -> Dict[str, Any]:
        from . import device_permissions as dp

        title = _TITLES["devices"]
        registry = self._get("devices")
        if registry is None or not hasattr(registry, "list"):
            return check("devices", title, "unknown", "Couldn't check: the device list isn't running.")
        paired = await registry.list()
        store = self._get("settings_store")
        stored = (await store.get(dp.SETTING, {}) or {}) if store is not None else {}
        loosened = []
        for key, name in [(d["id"], d.get("name") or "a device") for d in paired] + [
                (dp.DISCORD, "Discord"), (dp.UNPAIRED, "devices that aren't paired")]:
            allowed = dp.allowed_for(stored, key)
            extra = [g.label.lower() for g in dp.GROUPS if allowed.get(g.key) and not g.default]
            if extra:
                loosened.append((name, extra, key in (dp.DISCORD, dp.UNPAIRED)))
        unseen = [d for d in paired if _older_than(d.get("last_seen") or d.get("created_at"), UNSEEN_DAYS)]
        if not paired and not loosened:
            return check("devices", title, "ok", "No devices are paired: only this PC can use JARVIS fully.")
        lines = [f"{_plural(len(paired), 'paired device')}."]
        for name, extra, risky in loosened:
            lines.append(f"{name} may also: {', '.join(extra)}.")
        status = "info" if loosened else "ok"
        if any(risky for _, _, risky in loosened):
            status = "warn"
        fix = ""
        action = None
        if unseen:
            status = "warn" if status != "bad" else status
            names = ", ".join(f"{d.get('name') or 'a device'} ({_ago(d.get('last_seen') or '')})" for d in unseen)
            lines.append(f"Not seen for over {UNSEEN_DAYS} days: {names}.")
            fix = "Revoke devices you don't use any more."
            action = {"kind": "open", "label": "Open Devices", "panel": "devices"}
        if any(risky for _, _, risky in loosened):
            fix = (fix + " " if fix else "") + ("Discord or unpaired devices are allowed risky things: switch "
                                               "them off in Devices unless you meant it.")
            action = {"kind": "open", "label": "Open Devices", "panel": "devices"}
        return check("devices", title, status, " ".join(lines), fix, action)

    async def remote_control(self) -> Dict[str, Any]:
        title = _TITLES["remote_control"]
        remote = self._get("remote")
        if remote is None:
            return check("remote_control", title, "ok", "Remote control isn't part of this JARVIS.")
        if not getattr(remote, "enabled", False):
            return check("remote_control", title, "ok", "Off. It can only be turned on at the PC.")
        controllers = []
        registry = self._get("devices")
        if registry is not None and hasattr(registry, "list"):
            controllers = [d.get("name") or "a device" for d in await registry.list() if d.get("can_control")]
        who = (f"{', '.join(controllers)} can use the mouse and keyboard" if controllers
               else "no device may use the mouse and keyboard yet")
        return check("remote_control", title, "info",
                     f"On: {who}. A banner shows while it works and Ctrl+Alt+End stops it.",
                     "Say “turn off remote control” when you don't need it.")

    async def browser_extension(self) -> Dict[str, Any]:
        title = _TITLES["browser_extension"]
        extension = self._get("browser_extension")
        if extension is None:
            return check("browser_extension", title, "ok", "No browser extension is paired.")
        status = extension.status()
        browsers = status.get("browsers") or []
        if not browsers:
            return check("browser_extension", title, "ok", "No browser extension is paired.")
        names = ", ".join(f"{b.get('name') or 'Chrome'}" + (" (connected)" if b.get("connected") else "")
                          for b in browsers)
        return check("browser_extension", title, "info",
                     f"Paired: {names}. It can read your tabs, bookmarks, history and downloads; each pairing "
                     "key is stored only as a fingerprint.",
                     "Forget a browser in Assist → Browser extension if you no longer use it.")

    async def discord(self) -> Dict[str, Any]:
        title = _TITLES["discord"]
        bridge = self._get("discord")
        if bridge is None or not hasattr(bridge, "status"):
            return check("discord", title, "ok", "Discord isn't set up.")
        status = await bridge.status()
        if not status.get("token_saved"):
            return check("discord", title, "ok", "Discord isn't set up.")
        storage = status.get("token_storage") or ""
        owners = status.get("owners") or []
        line = (f"Your bot is {'connected' if status.get('connected') else 'not connected'}; "
                f"{_plural(len(owners), 'account')} paired to give it orders.")
        if storage == "stored as typed":
            return check("discord", title, "warn", line + " Its token is saved in plain text.",
                         "Paste the bot token again in Integrations → Discord to save it sealed.")
        return check("discord", title, "ok", line + " Its token is sealed.")

    async def guardian(self) -> Dict[str, Any]:
        title = _TITLES["guardian"]
        guardian = self._get("guardian")
        if guardian is None:
            return check("guardian", title, "bad", "The Security Guardian isn't running.",
                         "Restart JARVIS. If it stays off, the log says why.")
        status = await guardian.status()
        week = status.get("week") or {}
        happened = ", ".join(f"{n} {k}" for k, n in sorted(week.items()) if n) or "nothing blocked or asked about"
        if status.get("locked"):
            return check("guardian", title, "info",
                         f"Locked down since {str(status.get('since', ''))[:16].replace('T', ' ')}: "
                         f"{status.get('reason') or 'no reason given'}.",
                         "Say “unlock” at the PC when it's safe.")
        if not status.get("ai"):
            return check("guardian", title, "warn",
                         f"Watching every action with its fixed rules, but its AI review is off. This week: {happened}.",
                         "Say “turn on the guardian ai” to have it look at each risky step too.")
        return check("guardian", title, "ok", f"Watching every action, AI review on. This week: {happened}.")

    async def permissions(self) -> Dict[str, Any]:
        from ..core import permissions as perms

        title = _TITLES["permissions"]
        if perms.ALL_GRANTED:
            return check("permissions", title, "info",
                         "Every capability is switched on (your choice): approvals, device switches and the "
                         "Guardian are what stand between a request and a risky action.",
                         "Say “permission report” to see who may do what.")
        service = self._get("permissions")
        risky = []
        if service is not None:
            for p in perms.REGISTRY:
                if p.risk in (perms.Risk.HIGH, perms.Risk.CRITICAL) and service.allowed(p.key):
                    risky.append(p.label)
        if not risky:
            return check("permissions", title, "ok", "No high-risk capability is switched on.")
        return check("permissions", title, "info",
                     f"{_plural(len(risky), 'high-risk capability', 'high-risk capabilities')} on: "
                     f"{', '.join(risky)}. Each still asks before it does anything risky.",
                     "Switch off any you don't use in Settings → Permissions.")

    async def web_filter(self) -> Dict[str, Any]:
        from ..services import web_safety

        title = _TITLES["web_filter"]
        store = self._get("settings_store")
        saved = (await store.get("web_filter", {}) or {}) if store is not None else {}
        if saved and saved.get("on") is False:
            return check("web_filter", title, "warn", "The web filter is off.",
                         "Say “turn the web filter on”.")
        level = web_safety.level()
        sites = web_safety.own_sites()
        own = (f" You've also blocked {len(sites)} site{'s' if len(sites) != 1 else ''} JARVIS may not contact."
               if sites else "")
        return check("web_filter", title, "ok",
                     f"On, at {level}: adult sites and “nudify” tools are blocked everywhere JARVIS browses." + own)

    async def backups(self) -> Dict[str, Any]:
        title = _TITLES["backups"]
        reliability = self._get("reliability")
        if reliability is None:
            return check("backups", title, "unknown", "Couldn't check: backups aren't running.")
        last = await reliability.last_backup()
        if not last:
            return check("backups", title, "warn", "There's no checked backup yet.", "Say “back up JARVIS”.")
        if _older_than(last.get("ts"), 2):
            return check("backups", title, "warn", f"The last checked backup is from {_ago(last['ts'])}.",
                         "Say “back up JARVIS”. If the daily one keeps failing, the System screen says why.")
        settings_kept = bool(last.get("path")) and Path(str(last["path"])).with_suffix(".config").exists()
        return check("backups", title, "ok", f"The last checked backup was made {_ago(last['ts'])}, "
                     "on another drive" + (", with the settings files (.env, mail accounts) sealed beside it."
                                           if settings_kept else "."))

    async def audit_log(self) -> Dict[str, Any]:
        title = _TITLES["audit_log"]
        db = self._get("db")
        count = int(await db.fetch_value("SELECT COUNT(*) FROM audit_log", default=0) or 0)
        last = await db.fetch_value("SELECT MAX(ts) FROM audit_log", default="") or ""
        if not count:
            return check("audit_log", title, "warn", "The audit log is empty.",
                         "It fills as you sign in, approve things and change settings.")
        return check("audit_log", title, "ok",
                     f"Recording: {_plural(count, 'entry', 'entries')}, the latest {_ago(last)}. "
                     "It's kept for 90 days at least.")

    async def tidying(self) -> Dict[str, Any]:
        title = _TITLES["tidying"]
        retention = self._get("retention")
        if retention is None:
            return check("tidying", title, "unknown", "Couldn't check: record tidying isn't running.")
        view = await retention.view()
        if view["on"]:
            last = view.get("last_run") or ""
            return check("tidying", title, "ok",
                         f"On: old records are tidied daily, after the backup (last {_ago(last)}).")
        waiting = view.get("would_remove") or 0
        detail = "Off: JARVIS's own records (activity log, finished tasks, read notifications…) are kept for ever."
        if waiting:
            detail += f" {_plural(waiting, 'record')} {'is' if waiting == 1 else 'are'} past the suggested limits."
        return check("tidying", title, "info", detail,
                     "Turn it on in “What JARVIS keeps” below: it shows what would go and asks first.",
                     {"kind": "open", "label": "What JARVIS keeps", "section": "retention"})

    async def antivirus(self) -> Dict[str, Any]:
        title = _TITLES["antivirus"]
        import sys

        if sys.platform != "win32":
            return check("antivirus", title, "unknown", "Only checked on Windows.")
        loop = asyncio.get_event_loop()
        state = await loop.run_in_executor(None, _defender)
        if state is None:
            return check("antivirus", title, "unknown",
                         "Couldn't read Windows Security (another antivirus may be in charge).")
        if not state.get("RealTimeProtectionEnabled"):
            return check("antivirus", title, "bad", "Windows Defender's real-time protection is off.",
                         "Turn it on in Windows Security → Virus & threat protection (unless another "
                         "antivirus is protecting this PC).")
        age = state.get("AntivirusSignatureAge")
        if isinstance(age, int) and age > 7:
            return check("antivirus", title, "warn",
                         f"Real-time protection is on, but its virus definitions are {age} days old.",
                         "Run Windows Update, or Check for updates in Windows Security.")
        watch = self.services.get("download_watch")
        extra = ""
        if watch is not None:
            try:
                extra = (" JARVIS also checks new downloads that could run something." if await watch.is_on()
                         else " JARVIS's own download checks are off (“check my downloads again”).")
            except Exception:
                extra = ""
        return check("antivirus", title, "ok", "Windows Defender's real-time protection is on and up to date." + extra)


_TITLES = {
    "encryption": "Personal text encrypted",
    "secrets_on_disk": "Keys and passwords sealed",
    "secrets_in_chats": "No keys left in chats",
    "sign_in": "Who can get in",
    "devices": "Paired devices",
    "remote_control": "Remote control",
    "browser_extension": "Browser extension",
    "discord": "Discord",
    "guardian": "Security Guardian",
    "permissions": "Permissions",
    "web_filter": "Web filter",
    "backups": "Backups",
    "audit_log": "Audit log",
    "tidying": "Old records",
    "antivirus": "Antivirus",
}


def summary_line(counts: Dict[str, int]) -> str:
    bad, warn = counts.get("bad", 0), counts.get("warn", 0)
    if bad:
        return f"{_plural(bad, 'thing needs', 'things need')} fixing" + (f", {warn} worth a look" if warn else "")
    if warn:
        return f"Nothing urgent; {_plural(warn, 'thing is', 'things are')} worth a look"
    return "All clear"


def _older_than(iso: Optional[str], days: int) -> bool:
    when = parse_iso(iso or "")
    if when is None:
        return False
    return datetime.now(timezone.utc) - when.astimezone(timezone.utc) > timedelta(days=days)


def _lan_addresses() -> List[str]:
    """This PC's addresses that aren't loopback or Tailscale: where the home network reaches it."""
    try:
        import psutil
    except ImportError:
        return []
    out = []
    for addresses in psutil.net_if_addrs().values():
        for item in addresses:
            text = str(getattr(item, "address", "") or "")
            try:
                address = ipaddress.ip_address(text.split("%")[0])
            except ValueError:
                continue
            if address.version != 4 or address.is_loopback or address.is_link_local:
                continue
            if address in ipaddress.ip_network("100.64.0.0/10"):
                continue                          # Tailscale
            if address.is_private:
                out.append(text)
    return sorted(set(out))


def _plain_in_files(data_dir: Path) -> Dict[str, List[str]]:
    """JARVIS's own JSON files with a secret-named field holding a plain value: file -> field names."""
    found: Dict[str, List[str]] = {}
    if not data_dir.exists():
        return found
    for path in sorted(data_dir.glob("*.json")):
        try:
            if path.stat().st_size > 2_000_000:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        fields = sorted(set(_plain_fields(data)))
        if any(word in path.stem.lower() for word in ("keys", "tokens", "secrets")) and isinstance(data, dict):
            # A file of keys by name (provider_keys.json): every value is a key.
            fields = sorted(set(fields) | {str(k) for k, v in data.items() if isinstance(v, str) and len(v) >= 8
                                            and not v.startswith(("dpapi:", "enc1:", "${"))})
        if fields:
            found[path.name] = fields
    return found


def _plain_fields(data: Any, depth: int = 0) -> List[str]:
    if depth > 4:
        return []
    out: List[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            name = str(key).lower()
            if isinstance(value, str):
                if (value and any(m in name for m in _SECRET_FIELD) and not any(m in name for m in _HASHED_FIELD)
                        and not value.startswith(("dpapi:", "enc1:", "${")) and len(value) >= 8):
                    out.append(str(key))
            else:
                out.extend(_plain_fields(value, depth + 1))
    elif isinstance(data, list):
        for item in data[:200]:
            out.extend(_plain_fields(item, depth + 1))
    return out


def _defender() -> Optional[Dict[str, Any]]:
    from ..core import proc

    try:
        done = proc.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                         "Get-MpComputerStatus | Select-Object RealTimeProtectionEnabled,AntivirusEnabled,"
                         "AntivirusSignatureAge | ConvertTo-Json -Compress"],
                        capture_output=True, text=True, timeout=20)
    except Exception:
        return None
    if done.returncode != 0 or not (done.stdout or "").strip():
        return None
    try:
        data = json.loads(done.stdout.strip())
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# ----------------------------------------------------------------------
# keys and tokens in past chats
# ----------------------------------------------------------------------
async def find_secrets_in_chats(db, limit: int = CHAT_SCAN_LIMIT) -> Dict[str, Any]:
    """Messages (newest first, up to `limit`) holding what looks like a key: ids and kinds, never values.

    Both the text shown and the copy kept for the model (`blocks`) are read.
    """
    from ..core.screening import screener

    rows = await db.fetch_all("SELECT id, text, blocks FROM messages ORDER BY created_at DESC LIMIT ?", (limit,))
    ids: List[Any] = []
    kinds: Dict[str, int] = {}
    for row in rows:
        text = row.get("text") if isinstance(row.get("text"), str) else ""
        blocks = row.get("blocks") if isinstance(row.get("blocks"), str) else ""
        _, counts = screener.strip_credentials(text or "")
        _, in_blocks = screener.strip_credentials(blocks or "")
        if counts or in_blocks:
            ids.append(row["id"])
            for kind, n in (counts or in_blocks).items():
                kinds[kind] = kinds.get(kind, 0) + n
    return {"messages": len(ids), "ids": ids, "kinds": kinds}


def _without_keys(text: str) -> str:
    from ..core.screening import screener

    cleaned, counts = screener.strip_credentials(text or "")
    for kind in counts:
        cleaned = cleaned.replace(f"[REDACTED {kind}]", "[a key was removed here]")
    return cleaned


async def clear_secrets_in_chats(db, audit=None) -> int:
    """Replace each key in past chats (text and the model's copy) with a note. Returns messages changed."""
    found = await find_secrets_in_chats(db)
    changed = 0
    for message_id in found["ids"]:
        row = await db.fetch_one("SELECT text, blocks FROM messages WHERE id = ?", (message_id,))
        if not row:
            continue
        text = row.get("text") if isinstance(row.get("text"), str) else ""
        blocks = row.get("blocks") if isinstance(row.get("blocks"), str) else ""
        new_text, new_blocks = _without_keys(text), _without_keys(blocks)
        if new_text == text and new_blocks == blocks:
            continue
        await db.execute("UPDATE messages SET text = ?, blocks = ? WHERE id = ?", (new_text, new_blocks, message_id))
        changed += 1
    if changed and audit is not None:
        try:
            await audit.record("data.deleted", subject="keys in chats", detail={"messages": changed})
        except Exception:
            logger.debug("audit write failed", exc_info=True)
    return changed
