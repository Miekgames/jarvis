"""The doctor: what's broken in ORION's own setup, why, and how to fix it.

The health monitor answers "is each part running?". This goes further, into
the things that quietly stop working: a model named in .env that isn't
installed, a Discord bot that dropped its connection, a plug-in that crashed,
a mailbox whose password stopped working, the voice-call extras missing or
at a version that makes calls silent, Claude Code signed out, a database
that needs checking, a drive filling up, a task stuck for hours.

Every finding says what to do about it in plain words. The few repairs that
are safe -- reconnecting the Discord bot, restarting a plug-in that crashed
-- are done on the spot and said so. Every 30 minutes a sweep runs; a new
problem becomes one notification (not one every sweep), and a fixed one says
it's fixed.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.util import now_iso, parse_iso, truncate, utcnow

logger = logging.getLogger("orion.doctor")

SWEEP_S = 30 * 60


def finding(area: str, problem: str, fix: str, severity: str = "warn", repaired: str = "") -> Dict[str, Any]:
    return {"area": area, "problem": problem, "fix": fix, "severity": severity, "repaired": repaired}


class Doctor:
    def __init__(self, services: Dict[str, Any], settings):
        self.services = services
        self.settings = settings
        self._task: Optional[asyncio.Task] = None
        self._known: Dict[str, Dict[str, Any]] = {}       # problem key -> finding, as last told
        self.last: Dict[str, Any] = {}

    # -- the checks --------------------------------------------------------
    async def examine(self, repair: bool = True) -> Dict[str, Any]:
        findings: List[Dict[str, Any]] = []
        passed: List[str] = []
        for check in (self._models, self._discord, self._plugins, self._email, self._voice_extras,
                      self._claude_code, self._database, self._storage, self._stuck_tasks,
                      self._failing_automations, self._phone_https, self._assistant_mail):
            try:
                found, ok_note = await check(repair)
                findings.extend(found)
                if ok_note:
                    passed.append(ok_note)
            except Exception as exc:
                logger.debug("doctor check %s failed", check.__name__, exc_info=True)
                findings.append(finding(check.__name__.strip("_"), f"the check itself failed: {exc}",
                                        "Tell me if this keeps happening.", "info"))
        self.last = {"checked_at": now_iso(), "findings": findings, "passed": passed}
        return self.last

    async def _models(self, repair: bool):
        orchestrator = self.services.get("orchestrator")
        ollama = getattr(orchestrator, "providers", {}).get("ollama") if orchestrator else None
        if ollama is None:
            return [], ""
        try:
            if not await ollama.available():
                return [finding("local AI", "Ollama isn't answering, so local models can't run.",
                                "Start Ollama (it's in the Start menu), or reinstall it from ollama.com.", "error")], ""
            installed = set(await ollama.models())
        except Exception as exc:
            return [finding("local AI", f"Ollama couldn't be asked which models it has ({exc}).",
                            "Restart Ollama.", "error")], ""
        found = []
        bare = {m.split(":")[0] for m in installed}
        for purpose in ("conversation", "fast", "reasoning", "coding", "vision"):
            wanted = os.getenv(f"ORION_OLLAMA_{purpose.upper()}", "").strip()
            if wanted and wanted not in installed and wanted not in bare and f"{wanted}:latest" not in installed:
                found.append(finding("local AI", f"The {purpose} model in .env, {wanted}, isn't installed.",
                                     f"Run `ollama pull {wanted}`, or change ORION_OLLAMA_{purpose.upper()} "
                                     f"in .env to one you have ({', '.join(sorted(installed)[:5])})."))
        try:
            if not await ollama.vision_model():
                found.append(finding("local AI", "No local model can see pictures, so screen watching and "
                                     "finding pictures by look can't describe anything.",
                                     "Run `ollama pull gemma3` (3.3 GB).", "info"))
        except Exception:
            pass
        return found, f"Ollama is up with {len(installed)} models"

    async def _discord(self, repair: bool):
        bridge = self.services.get("discord")
        if bridge is None:
            return [], ""
        status = await bridge.status()
        if not status["token_saved"] or not status["enabled"]:
            return [], ""
        if status["connected"]:
            if not status["owners"]:
                return [finding("Discord", "The bot is connected but nobody is paired with it.",
                                "Say “pair Discord” and DM the bot the code.", "info")], "Discord bot connected"
            return [], "Discord bot connected"
        repaired = ""
        if repair and status.get("allowed"):
            try:
                await bridge.restart()
                await asyncio.sleep(6)
                if (await bridge.status())["connected"]:
                    repaired = "Reconnected the Discord bot."
            except Exception as exc:
                logger.debug("discord restart failed: %s", exc)
        if repaired:
            return [finding("Discord", "The Discord bot had dropped its connection.", "Nothing: it's back.",
                            "info", repaired)], ""
        why = status.get("error") or "it isn't connected"
        fix = ("Make a new token in the Discord Developer Portal (Bot → Reset Token) and paste it in the "
               "Discord panel." if "token" in why.lower() or "401" in why else
               "Check the internet connection; if it's fine, turn Discord off and on in the Discord panel.")
        return [finding("Discord", f"The Discord bot is switched on but {why}.", fix, "error")], ""

    async def _plugins(self, repair: bool):
        mcp = self.services.get("mcp")
        if mcp is None:
            return [], ""
        found = []
        servers = mcp.status()
        for server in servers:
            if not server["enabled"] or server["state"] not in ("error", "failed", "crashed", "stopped"):
                continue
            repaired = ""
            if repair:
                try:
                    result = await mcp.connect(server["name"])
                    if (result or {}).get("state") in ("running", "ready", "connected"):
                        repaired = f"Restarted the {server['name']} plug-in."
                except Exception:
                    pass
            found.append(finding("plug-ins", f"The {server['name']} plug-in stopped"
                                 + (f": {truncate(server['error'], 160)}" if server["error"] else "."),
                                 "Nothing: it's running again." if repaired else
                                 "Open Plug-ins and check its command and settings, or remove it.",
                                 "info" if repaired else "warn", repaired))
        return found, (f"{len(servers)} plug-in(s) checked" if servers else "")

    async def _email(self, repair: bool):
        email = self.services.get("email")
        if email is None:
            return [], ""
        info = email.describe()
        if not info.get("connected"):
            return [], ""
        if info.get("send_problem"):
            return [finding("email", f"Sending from {info['address']} doesn't work: {truncate(info['send_problem'], 160)}",
                            "Make a new app password for the account and reconnect it in the Email panel.")], ""
        return [], f"Email connected ({info['address']})"

    async def _voice_extras(self, repair: bool):
        bridge = self.services.get("discord")
        if bridge is None or not (await bridge.config()).get("token"):
            return [], ""
        try:
            import nacl  # noqa: F401
        except ImportError:
            return [finding("Discord calls", "The voice-call extra (PyNaCl) isn't installed, so calls can't connect.",
                            "Run `pip install -r requirements-voice.txt` in the ORION folder, then restart.")], ""
        try:
            from importlib.metadata import version

            v = version("davey")
            major, minor = (int(x) for x in v.split(".")[:2])
            if (major, minor) >= (0, 2):
                return [finding("Discord calls", f"davey {v} is installed; with it the bot joins calls but "
                                "can't be heard.", "Run `pip install \"davey>=0.1.7,<0.2\"`, then restart.", "error")], ""
        except Exception:
            return [finding("Discord calls", "davey (Discord's voice encryption) isn't installed, so calls are silent.",
                            "Run `pip install -r requirements-voice.txt`, then restart.")], ""
        return [], "Discord call extras installed"

    async def _claude_code(self, repair: bool):
        try:
            from ..autonomy.claude_code import find_claude
        except Exception:
            return [], ""
        exe = find_claude()
        if exe is None:
            return [finding("projects", "Claude Code isn't installed, so projects go to the slower local coder.",
                            "Install Claude Code and sign in, if you want projects built by it.", "info")], ""
        signed_in = (Path.home() / ".claude" / ".credentials.json").exists() or bool(os.getenv("ANTHROPIC_API_KEY"))
        if not signed_in:
            return [finding("projects", "Claude Code is installed but doesn't look signed in.",
                            "Open Claude Code once and sign in; then projects go to it again.")], ""
        return [], "Claude Code installed and signed in"

    async def _database(self, repair: bool):
        db = self.services.get("db")
        if db is None:
            return [], ""
        result = await db.fetch_value("PRAGMA quick_check", default="ok")
        if str(result).lower() != "ok":
            return [finding("database", f"The database check reported: {truncate(str(result), 200)}",
                            "Say “back up the database” now, then tell me: it may need repairing.", "error")], ""
        path = Path(getattr(self.settings, "DB_PATH", "") or Path(getattr(self.settings, "DATA_DIR", ".")) / "orion.db")
        size = path.stat().st_size / 1e6 if path.exists() else 0
        if size > 2000:
            return [finding("database", f"The database is {size:.0f} MB.", "Say “run housekeeping” to prune old "
                            "logs and metrics.", "info")], ""
        return [], f"Database OK ({size:.0f} MB)"

    async def _storage(self, repair: bool):
        found = []
        places = {"ORION's data": Path(getattr(self.settings, "DATA_DIR", "."))}
        models = os.getenv("OLLAMA_MODELS", "")
        if models:
            places["the local models"] = Path(models)
        seen = set()
        for what, place in places.items():
            try:
                usage = shutil.disk_usage(place)
            except OSError:
                continue
            drive = place.anchor
            if drive in seen:
                continue
            seen.add(drive)
            free_gb = usage.free / 1e9
            if free_gb < 5:
                found.append(finding("storage", f"Only {free_gb:.1f} GB free on {drive} (where {what} lives).",
                                     "Free some space there; below a few GB, saving and model downloads fail.",
                                     "error" if free_gb < 1.5 else "warn"))
        return found, "" if found else "Enough disk space"

    async def _stuck_tasks(self, repair: bool):
        tasks = self.services.get("tasks")
        if tasks is None:
            return [], ""
        found = []
        for task in await tasks.list(status="running", limit=50):
            started = parse_iso(task.get("started_at") or task.get("created_at"))
            if not started:
                continue
            hours = (utcnow() - started).total_seconds() / 3600
            limit = 9 if task.get("type") == "project" else 3
            if hours > limit:
                found.append(finding("tasks", f"“{truncate(task.get('name', ''), 60)}” has been running for "
                                     f"{hours:.0f} hours.", "Say “stop that task” if it's stuck.", "warn"))
        return found, ""

    async def _failing_automations(self, repair: bool):
        db = self.services.get("db")
        if db is None:
            return [], ""
        try:
            rows = await db.fetch_all(
                "SELECT a.name, COUNT(*) AS n FROM automation_runs r JOIN automations a ON a.id = r.automation_id "
                "WHERE r.status = 'error' AND r.ts > ? GROUP BY a.name HAVING n >= 3",
                ((utcnow().replace(microsecond=0) - __import__("datetime").timedelta(days=1)).isoformat(),))
        except Exception:
            return [], ""
        return [finding("automations", f"The automation “{r['name']}” failed {r['n']} times today.",
                        "Say “what automations do I have?” and fix or delete it.") for r in rows], ""

    async def _assistant_mail(self, repair: bool):
        mail = self.services.get("assistant_mail")
        if mail is None or not mail.account.connected or not (await mail.config())["on"]:
            return [], ""
        if mail.last_error:
            return [finding("ORION's mailbox", f"Checking it failed: {mail.last_error}",
                            "If the password changed, connect ORION's mailbox again in the Assistant panel.")], ""
        return [], f"ORION's mailbox connected ({mail.account.address})"

    async def _phone_https(self, repair: bool):
        """The phone's microphone needs an https page; Tailscale can give one."""
        exe = shutil.which("tailscale") or (r"C:\Program Files\Tailscale\tailscale.exe"
                                            if os.path.exists(r"C:\Program Files\Tailscale\tailscale.exe") else "")
        if not exe:
            return [], ""
        from ..core.proc import run

        try:
            result = await asyncio.get_event_loop().run_in_executor(
                None, lambda: run([exe, "serve", "status"], capture_output=True, text=True, timeout=8))
        except Exception:
            return [], ""
        if "https://" in (result.stdout or ""):
            return [], "Phone voice works over https (Tailscale)"
        return [finding("phone voice", "Your phone reaches ORION over plain http, where phones block the "
                        "microphone, so voice mode on the phone can't listen.",
                        "Turn on HTTPS Certificates in the Tailscale admin console (DNS page), then say "
                        "“set up https for my phone”.", "info")], ""

    # -- the sweep ---------------------------------------------------------
    async def sweep(self) -> List[Dict[str, Any]]:
        """Tell the owner about new problems (once each) and ones now fixed."""
        report = await self.examine(repair=True)
        notifications = self.services.get("notifications")
        current = {f"{f['area']}|{f['problem']}": f for f in report["findings"] if f["severity"] != "info" or f["repaired"]}
        told = []
        for key, f in current.items():
            if key in self._known:
                continue
            told.append(f)
            if notifications is not None:
                await notifications.create(
                    title=f"ORION check: {f['area']}",
                    body=(f"{f['repaired']} ({f['problem']})" if f["repaired"] else f"{f['problem']} Fix: {f['fix']}"),
                    priority="high" if f["severity"] == "error" else "normal", source="doctor",
                    action={"panel": "system"})
        for key, f in self._known.items():
            if key not in current and not f["repaired"] and notifications is not None:
                await notifications.create(title=f"ORION check: {f['area']} fixed",
                                           body=f"No longer a problem: {f['problem']}", priority="low",
                                           source="doctor")
        self._known = {k: v for k, v in current.items() if not v["repaired"]}
        return told

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="doctor")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(120)                     # let everything finish starting first
        while True:
            try:
                await self.sweep()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("doctor sweep failed")
            await asyncio.sleep(SWEEP_S)


def describe(report: Dict[str, Any], health: Optional[Dict[str, Any]] = None) -> str:
    lines = []
    problems = [f for f in report.get("findings", []) if not f["repaired"]]
    repaired = [f for f in report.get("findings", []) if f["repaired"]]
    if health:
        down = [f"{name}: {c['detail']}" for name, c in (health.get("checks") or {}).items()
                if c.get("status") in ("offline", "error", "degraded")]
        for item in down:
            lines.append(f"- ⚠️ {item}")
    for f in problems:
        icon = {"error": "❌", "warn": "⚠️"}.get(f["severity"], "ℹ️")
        lines.append(f"- {icon} **{f['area']}**: {f['problem']} *Fix:* {f['fix']}")
    for f in repaired:
        lines.append(f"- 🔧 **{f['area']}**: {f['repaired']}")
    head = "All clear." if not lines else f"{len(problems)} thing(s) to look at:"
    passed = report.get("passed") or []
    tail = ("\nWorking: " + "; ".join(passed) + ".") if passed else ""
    return head + ("\n" + "\n".join(lines) if lines else "") + tail
