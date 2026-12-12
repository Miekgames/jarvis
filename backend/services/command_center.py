"""
The Command Center (2.0, spec section 18): one page that oversees the whole
system, a live tile per part. The owner's answers (2026-12-05): one overview
page; a tap opens that part's full panel; it works on the phone.

Every tile is read from the part itself at the moment it's asked for. When a
part can't be read, its tile says so (tone "unknown") rather than showing a
number that isn't real.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, Optional

from ..core.util import parse_iso, since

logger = logging.getLogger("jarvis.command_center")

PART_SECONDS = 4.0          # one slow part can't hold up the page

# The order the tiles appear in (the spec's list, plus backups from stage 11).
ORDER = ("ai", "agents", "tasks", "memory", "security", "automations", "system", "backups",
         "projects", "activity", "devices", "remote", "models", "settings")


def _tile(key: str, title: str, panel: str, value: str, detail: str = "", tone: str = "ok") -> Dict[str, Any]:
    return {"key": key, "title": title, "panel": panel, "value": value, "detail": detail, "tone": tone}


def _plural(count: int, word: str, many: str = "") -> str:
    return f"{count} {word if count == 1 else (many or word + 's')}"


def _short_time(iso_text: Any, now: Optional[datetime] = None) -> str:
    """'today 15:35', 'yesterday 09:10', or 'Thu 3 Dec 18:00'."""
    moment = parse_iso(iso_text)
    if moment is None:
        return ""
    local = moment.astimezone()
    today = (now or datetime.now().astimezone()).date()
    if local.date() == today:
        return f"today {local:%H:%M}"
    if local.date() == today - timedelta(days=1):
        return f"yesterday {local:%H:%M}"
    return f"{local:%a} {local.day} {local:%b %H:%M}"


class CommandCenter:
    def __init__(self, services: Dict[str, Any]):
        self.services = services

    def get(self, name: str) -> Any:
        return self.services.get(name)

    async def overview(self) -> Dict[str, Any]:
        readers: Dict[str, Callable[[], Awaitable[Dict[str, Any]]]] = {
            "ai": self._ai, "agents": self._agents, "tasks": self._tasks, "memory": self._memory,
            "security": self._security, "automations": self._automations, "system": self._system,
            "backups": self._backups, "projects": self._projects, "activity": self._activity,
            "devices": self._devices, "remote": self._remote, "models": self._models, "settings": self._settings,
        }
        results = await asyncio.gather(*(self._read(key, reader) for key, reader in readers.items()))
        tiles = {tile["key"]: tile for tile in results}
        ordered = [tiles[key] for key in ORDER]
        attention = [t["key"] for t in ordered if t["tone"] in ("bad", "warn")]
        return {"tiles": ordered, "attention": attention}

    async def _read(self, key: str, reader: Callable[[], Awaitable[Dict[str, Any]]]) -> Dict[str, Any]:
        titles = {"ai": ("AI status", "models"), "agents": ("Agents", "agents"), "tasks": ("Tasks", "tasks"),
                  "memory": ("Memory", "memory"), "security": ("Security", "security"),
                  "automations": ("Automations", "automations"), "system": ("System", "system"),
                  "backups": ("Backups", "system"), "projects": ("Projects", "apps"),
                  "activity": ("Activity", "activity"), "devices": ("Devices", "devices"),
                  "remote": ("Remote control", "remote"), "models": ("Models", "models"),
                  "settings": ("Settings", "settings")}
        title, panel = titles[key]
        try:
            return await asyncio.wait_for(reader(), timeout=PART_SECONDS)
        except asyncio.TimeoutError:
            return _tile(key, title, panel, "Didn't answer in time", "Open it to look", "unknown")
        except Exception as exc:  # noqa: BLE001 -- said on the tile, never hidden
            logger.info("command center: %s couldn't be read", key, exc_info=True)
            return _tile(key, title, panel, "Couldn't be read", str(exc)[:120], "unknown")

    # ------------------------------------------------------------------
    def _ollama(self):
        orchestrator = self.get("orchestrator")
        return getattr(orchestrator, "providers", {}).get("ollama") if orchestrator is not None else None

    async def _ai(self) -> Dict[str, Any]:
        orchestrator = self.get("orchestrator")
        if orchestrator is None:
            return _tile("ai", "AI status", "models", "Not running", "", "bad")
        ollama = self._ollama()
        order = orchestrator._provider_order() if hasattr(orchestrator, "_provider_order") else []
        state = str(getattr(orchestrator, "state", "") or "")
        if ollama is None:
            first = order[0] if order else "none"
            return _tile("ai", "AI status", "models", f"Answering with {first}", state.capitalize())
        if not await ollama.available():
            cloud = [p for p in order if p != "ollama"]
            if cloud:
                return _tile("ai", "AI status", "models", "Ollama is off", f"Falling back to {cloud[0]}", "warn")
            return _tile("ai", "AI status", "models", "Ollama is off", "JARVIS can't answer until it's running",
                         "bad")
        chat = await ollama.resolve_for("conversation")
        loaded = await ollama.loaded()
        vram = sum(m.get("vram_gb") or 0 for m in loaded)
        detail = (f"{_plural(len(loaded), 'model')} loaded, {vram:.1f} GB of graphics memory" if loaded
                  else "Nothing loaded yet")
        doing = f" · {state}" if state and state not in ("idle", "listening") else ""
        return _tile("ai", "AI status", "models", f"{chat or 'no model'}{doing}", detail)

    async def _models(self) -> Dict[str, Any]:
        from ..ai import specialists

        ollama = self._ollama()
        if ollama is None:
            return _tile("models", "Models", "models", "No local models", "Ollama isn't set up", "unknown")
        if not await ollama.available():
            return _tile("models", "Models", "models", "Ollama is off", "Can't list or switch models until it runs",
                         "unknown")
        table = await ollama.routing_table()
        store = self.get("settings_store")
        installed = await ollama.models()
        maths = specialists.installed_for("maths", installed, store)
        parts = [f"chat {table.get('conversation') or '—'}", f"coding {table.get('coding') or '—'}",
                 f"vision {table.get('vision') or '—'}", f"maths {_short(maths[1]) if maths else '—'}"]
        return _tile("models", "Models", "models", f"{_plural(len(installed), 'model')} installed", " · ".join(parts))

    async def _agents(self) -> Dict[str, Any]:
        agents = self.get("agent_orchestrator")
        if agents is None:
            return _tile("agents", "Agents", "agents", "Not running", "", "unknown")
        stats = await agents.stats()
        running = stats.get("running", 0)
        active = stats.get("active") or []
        if running:
            names = ", ".join(sorted({str(a.get("agent")) for a in active if a.get("agent")}))[:80]
            return _tile("agents", "Agents", "agents", f"{_plural(running, 'agent')} working", names)
        failed = (stats.get("counts") or {}).get("failed", 0)
        return _tile("agents", "Agents", "agents", "None working",
                     f"{stats.get('available', 0)} ready" + (f" · {failed} failed in all" if failed else ""))

    async def _tasks(self) -> Dict[str, Any]:
        tasks = self.get("tasks")
        if tasks is None:
            return _tile("tasks", "Tasks", "tasks", "Not running", "", "bad")
        stats = await tasks.stats()
        counts = stats.get("counts") or {}
        active, queued = stats.get("active", 0), stats.get("queue_depth", 0)
        db = self.get("db")
        failed_today = 0
        if db is not None:
            failed_today = int(await db.fetch_value(
                "SELECT COUNT(*) FROM tasks WHERE status = 'failed' AND COALESCE(finished_at, created_at) >= ?",
                (since(86400),), default=0) or 0)
        value = f"{active} running" + (f", {queued} queued" if queued else "") if active or queued else "Nothing running"
        detail = f"{counts.get('completed', 0)} done in all"
        tone = "ok"
        if failed_today:
            detail = f"{_plural(failed_today, 'task')} failed today · " + detail
            tone = "warn"
        return _tile("tasks", "Tasks", "tasks", value, detail, tone)

    async def _memory(self) -> Dict[str, Any]:
        db = self.get("db")
        if db is None:
            return _tile("memory", "Memory", "memory", "Not running", "", "unknown")
        current = int(await db.fetch_value("SELECT COUNT(*) FROM memory WHERE status = 'current'", default=0) or 0)
        unsure = int(await db.fetch_value(
            "SELECT COUNT(*) FROM memory WHERE status = 'current' AND confirmed = 0", default=0) or 0)
        detail = f"{unsure} to confirm" if unsure else "All confirmed"
        return _tile("memory", "Memory", "memory", f"{_plural(current, 'thing')} remembered", detail)

    async def _security(self) -> Dict[str, Any]:
        guardian = self.get("guardian")
        if guardian is None:
            return _tile("security", "Security", "security", "Guardian not running", "", "bad")
        status = await guardian.status()
        if status.get("locked"):
            since = _short_time(status.get("since"))
            return _tile("security", "Security", "security", "LOCKED DOWN",
                         f"{status.get('reason') or 'Locked'}" + (f" · since {since}" if since else ""), "bad")
        week = status.get("week") or {}
        blocked = sum(n for kind, n in week.items() if "block" in kind)
        asked = sum(n for kind, n in week.items() if "ask" in kind)
        bits = []
        if blocked:
            bits.append(f"{blocked} blocked")
        if asked:
            bits.append(f"{asked} asked first")
        detail = (" · ".join(bits) + " this week") if bits else "Nothing blocked this week"
        review = "" if status.get("ai") else " · AI review off"
        return _tile("security", "Security", "security", "All clear", detail + review,
                     "warn" if blocked else "ok")

    async def _automations(self) -> Dict[str, Any]:
        engine = self.get("automations")
        if engine is None:
            return _tile("automations", "Automations", "automations", "Not running", "", "unknown")
        rules = await engine.list()
        enabled = [r for r in rules if r.get("enabled")]
        live = engine.live() if hasattr(engine, "live") else []
        value = f"{len(enabled)} of {len(rules)} on" if rules else "None yet"
        detail = f"{_plural(len(live), 'running', 'running')} now" if live else "None running now"
        return _tile("automations", "Automations", "automations", value, detail)

    async def _system(self) -> Dict[str, Any]:
        metrics = self.get("metrics")
        health = self.get("health")
        sample = metrics.latest() if metrics is not None else {}
        report = health.last() if health is not None else {}
        overall = (report or {}).get("overall") or "unknown"
        checks = (report or {}).get("checks") or {}
        down = [k.replace("_", " ") for k, c in checks.items() if (c or {}).get("status") in ("offline", "error")]
        # "No dashboard connected" isn't a fault: it's just nobody looking.
        weak = [k.replace("_", " ") for k, c in checks.items()
                if (c or {}).get("status") == "degraded" and k != "realtime"]
        value = (f"CPU {sample.get('cpu', '—')}% · RAM {sample.get('mem', '—')}% · disk {sample.get('disk', '—')}%"
                 if sample else "No readings yet")
        said = [f"{', '.join(down)} down"] if down else []
        said += [f"{', '.join(weak)} degraded"] if weak else []
        if not checks:
            detail = f"Health: {overall}"
        else:
            detail = "Health: " + ("; ".join(said) if said else "every part working")
        tone = "bad" if overall == "offline" else "warn" if down or weak else "ok"
        return _tile("system", "System", "system", value, detail, tone)

    async def _backups(self) -> Dict[str, Any]:
        reliability = self.get("reliability")
        if reliability is None:
            return _tile("backups", "Backups", "system", "Not running", "", "unknown")
        status = await reliability.status()
        problems = status.get("problems") or []
        last = status.get("last")
        value = f"Backed up {_short_time(last['ts'])}, checked" if last else "No backup yet"
        if problems:
            return _tile("backups", "Backups", "system", problems[0]["title"],
                         f"{_plural(len(problems), 'problem')} open · {value}", "bad")
        where = f"on {status.get('drive')}" + ("" if status.get("other_drive") else " (same drive as the data)")
        return _tile("backups", "Backups", "system", value, f"Kept {where} · no problems",
                     "ok" if last else "warn")

    async def _projects(self) -> Dict[str, Any]:
        from ..ai.tools.dev_tools import known_projects

        orchestrator = self.get("orchestrator")
        registry = getattr(orchestrator, "registry", None)
        if registry is None:
            return _tile("projects", "Projects", "apps", "Not available", "", "unknown")
        projects = await known_projects(registry.context)
        latest = projects[0]["name"] if projects else ""
        return _tile("projects", "Projects", "apps", _plural(len(projects), "project"),
                     f"Newest: {latest}" if latest else "None yet")

    async def _activity(self) -> Dict[str, Any]:
        activity = self.get("activity")
        if activity is None:
            return _tile("activity", "Activity", "activity", "Not running", "", "unknown")
        rows = await activity.recent(limit=1)
        if not rows:
            return _tile("activity", "Activity", "activity", "Nothing yet", "")
        row = rows[0]
        message = str(row.get("message") or "")
        return _tile("activity", "Activity", "activity", message[:90] + ("…" if len(message) > 90 else ""),
                     _short_time(row.get("ts")), "warn" if row.get("level") in ("warn", "error") else "ok")

    async def _devices(self) -> Dict[str, Any]:
        devices = self.get("devices")
        if devices is None:
            return _tile("devices", "Devices", "devices", "Not running", "", "unknown")
        paired = await devices.list()
        names = ", ".join(str(d.get("name") or d.get("kind") or "device") for d in paired[:3])
        return _tile("devices", "Devices", "devices", _plural(len(paired), "paired device"),
                     names or "Only this PC")

    async def _remote(self) -> Dict[str, Any]:
        remote = self.get("remote")
        if remote is None:
            return _tile("remote", "Remote control", "remote", "Not available", "", "unknown")
        status = remote.status()
        if not status.get("enabled"):
            return _tile("remote", "Remote control", "remote", "Off", "Turned on only at the PC")
        state = status.get("state") or "idle"
        if state in ("acting", "paused"):
            return _tile("remote", "Remote control", "remote", f"{state.capitalize()}: {status.get('goal') or 'a job'}",
                         "Ctrl+Alt+End stops it", "warn")
        return _tile("remote", "Remote control", "remote", "On, nothing running",
                     "Paired devices can start a job")

    async def _settings(self) -> Dict[str, Any]:
        store = self.get("settings_store")
        if store is None:
            return _tile("settings", "Settings", "settings", "Not available", "", "unknown")
        mode = await store.get("active_mode", "normal")
        personality = await store.get("personality", {}) or {}
        return _tile("settings", "Settings", "settings", f"Mode: {str(mode).replace('_', ' ')}",
                     f"Answers: {personality.get('response_length') or 'normal'}")


async def models_view(services: Dict[str, Any]) -> Dict[str, Any]:
    """Everything the Models screen shows: what's loaded, what does which work, what's installed."""
    from ..ai import specialists
    from ..ai.tools.system_extra_tools import PURPOSES

    orchestrator = services.get("orchestrator")
    ollama = getattr(orchestrator, "providers", {}).get("ollama") if orchestrator is not None else None
    store = services.get("settings_store")
    order = orchestrator._provider_order() if orchestrator is not None and hasattr(orchestrator, "_provider_order") else []
    if ollama is None:
        return {"ollama": False, "running": False, "order": order, "routing": [], "specialists": [],
                "installed": [], "loaded": []}
    running = await ollama.available()
    installed = sorted(await ollama.models()) if running else []
    loaded = await ollama.loaded() if running else []
    table = await ollama.routing_table() if running else {}
    said = (await store.get("local_routing", {}) or {}) if store is not None else {}
    from_env = ollama.overrides()
    labels = {"conversation": "Chat", "fast": "Quick answers", "reasoning": "Reasoning", "coding": "Coding",
              "vision": "Pictures and the screen"}
    routing = [{"purpose": p, "label": labels.get(p, p), "model": table.get(p) or "",
                "how": "you chose it" if p in said else "set in .env" if p in from_env else "automatic"}
               for p in PURPOSES]
    picked = (await store.get(specialists.SETTING, {}) or {}) if store is not None else {}
    experts = []
    for subject, specialist in specialists.SPECIALISTS.items():
        wanted = specialists.model_for(subject, store)
        answering = specialists.installed_for(subject, installed, store)
        own = answering is not None and answering[0] == subject
        row = {"purpose": f"specialist:{subject}", "label": specialist.label[4:].capitalize()
               if specialist.label.startswith("the ") else specialist.label,
               # The model that really answers: the built-in one, or the next best that's installed.
               "model": answering[1] if own else wanted, "default": specialist.model,
               "installed": own, "how": "you chose it" if subject in picked else "built in"}
        if answering is not None and not own:
            row["instead"] = f"{_label_of(answering[0])} ({answering[1]})"
        experts.append(row)
    return {"ollama": True, "running": running, "order": order, "routing": routing, "specialists": experts,
            "installed": installed, "loaded": loaded}


def _short(model: str) -> str:
    from .model_switcher import short
    return short(model)


def _label_of(subject: str) -> str:
    from ..ai import specialists
    return specialists.SPECIALISTS[subject].label


async def choose(services: Dict[str, Any], purpose: str, model: str) -> Dict[str, Any]:
    """The owner picks a model on the Models screen. Their pick is their decision; only
    installed models can be picked. Raises ValueError with what to say."""
    from ..ai import specialists
    from ..ai.tools.system_extra_tools import choose_model

    orchestrator = services.get("orchestrator")
    ollama = getattr(orchestrator, "providers", {}).get("ollama") if orchestrator is not None else None
    store = services.get("settings_store")
    if ollama is None:
        raise ValueError("Local models (Ollama) aren't set up here.")
    model = (model or "").strip()
    if purpose.startswith("specialist:"):
        subject = purpose.split(":", 1)[1]
        if subject not in specialists.SPECIALISTS:
            raise ValueError(f"There's no specialist for {subject}.")
        if model:
            match = specialists.pick_installed(await ollama.models(), model)
            if match is None:
                raise ValueError(f"{model} isn't installed.")
            model = match
        picked = dict((await store.get(specialists.SETTING, {}) or {}) if store is not None else {})
        if model and model != specialists.SPECIALISTS[subject].model:
            picked[subject] = model
        else:
            picked.pop(subject, None)
        if store is not None:
            await store.set(specialists.SETTING, picked)
        label = specialists.SPECIALISTS[subject].label
        answering = specialists.installed_for(subject, await ollama.models(), store)
        now = _short(answering[1]) if answering and answering[0] == subject else specialists.model_for(subject, store)
        return {"message": f"{label[0].upper()}{label[1:]} is now {now}."}
    done, message, data = await choose_model(ollama, store, purpose, model)
    if not done:
        raise ValueError(message)
    return {"message": message.replace("**", ""), **data}
