"""
Service container: builds every subsystem, wires them together, and runs the
startup and shutdown sequences.

The boot sequence publishes a `boot.step` event per stage, which is what the
frontend renders as:

    SYSTEM INITIALISING...
    DATABASE ........ ONLINE
    AI CORE ......... ONLINE
    TASK ENGINE ..... ONLINE
    ...
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, Dict, List

from . import __version__
from .ai.memory import MemoryStore
from .ai.orchestrator import Orchestrator
from .ai.tools import build_registry
from .automations.actions import ActionRunner
from .automations.engine import AutomationEngine
from .config import settings as default_settings
from .core.audit import AuditLog
from .core.confirmations import ConfirmationService
from .core.events import Events, bus
from .core.logs import ActivityLog
from .core.notifications import NotificationService
from .core.permissions import PermissionService
from .core.security import AuthService
from .core.util import now_iso
from .core.ws import hub
from .db.database import Database
from .db.settings_store import SettingsStore
from .integrations.registry import IntegrationRegistry
from .intelligence.agents import AgentOrchestrator
from .intelligence.awareness import AwarenessService
from .intelligence.goals2 import GoalPlanner
from .intelligence.memory2 import MemoryManager
from .intelligence.research import ResearchService
from .intelligence.code import CodeIntelligence
from .intelligence.devtools import DevTools
from .intelligence.selfedit import SelfEditService
from .intelligence.resolver import ContextResolver
from .intelligence.gaming import GamingService
from .intelligence.goals import GoalService
from .intelligence.patterns import PatternLearner
from .intelligence.planning import PlanningService
from .intelligence.proactive import ProactiveEngine
from .intelligence.reasoning import ReasoningService
from .intelligence.vision import VisionService
from .intelligence.watchers import WatcherService
from .intelligence.codeaudit import CodeAudit
from .scheduler.service import SchedulerService
from .services.clipboard import ClipboardService
from .services.customise import CustomiseService
from .services.fileops import FileOpsService
from .services.focus import FocusService
from .services.notes import NotesService
from .services.netdiag import NetDiagService
from .services.reading import ReadingService
from .services.search import SearchService
from .services import themes as themes_module
from .services.calendar import CalendarService
from .services.files import FileService
from .services.modes import ModeService
from .services.presence import PresenceService
from .services.weather import WeatherService
from .services.web import WebService
from .systemmon.health import HealthService
from .systemmon.metrics import MetricsService
from .tasks.engine import TaskEngine
from .tasks.handlers import register_all as register_task_handlers
from .business.service import BusinessService
from .integrations.desktop_notifications import DesktopNotificationService
from .voice.hotword import HotwordService
from .voice.service import VoiceService

logger = logging.getLogger("jarvis.container")


BOOT_STEPS = [
    ("database", "DATABASE"),
    ("security", "SECURITY"),
    ("ai", "AI CORE"),
    ("tools", "TOOL SYSTEM"),
    ("tasks", "TASK ENGINE"),
    ("scheduler", "SCHEDULER"),
    ("automations", "AUTOMATION"),
    ("monitoring", "MONITORING"),
    ("awareness", "AWARENESS"),
    ("intelligence", "INTELLIGENCE"),
    ("voice", "VOICE"),
    ("integrations", "INTEGRATIONS"),
]


class Container:
    def __init__(self, settings=None):
        self.settings = settings or default_settings
        self.services: Dict[str, Any] = {}
        self.started = False
        # Identifies this run of the backend. The interface compares it on
        # every reconnect: a page left open across a restart is running code
        # older than the server, and in this project that has already meant a
        # stale tab submitting a command the backend now handles itself.
        self.instance_id = now_iso()
        self.boot_log: List[Dict[str, Any]] = []
        self._boot_started = 0.0
        self._last_step_at = 0.0

    # ==================================================================
    def __getattr__(self, name: str) -> Any:
        services = self.__dict__.get("services", {})
        if name in services:
            return services[name]
        raise AttributeError(name)

    def get(self, name: str, default: Any = None) -> Any:
        return self.services.get(name, default)

    # ==================================================================
    def _step(self, key: str, label: str, status: str, detail: str = "", since: float = 0.0) -> None:
        """One line of the start-up. `since`: when this part began, for one that went on beside the others."""
        now = time.monotonic()
        elapsed_ms = int((now - (since or self._last_step_at or self._boot_started)) * 1000)
        if not since:
            self._last_step_at = now

        entry = {"key": key, "label": label, "status": status, "detail": detail,
                 "elapsed_ms": elapsed_ms, "ts": now_iso()}
        self.boot_log.append(entry)
        bus.publish(Events.BOOT_STEP, entry, source="boot")
        symbol = {"online": "ONLINE", "degraded": "DEGRADED",
                  "offline": "OFFLINE"}.get(status, status.upper())
        logger.info("%-16s %s  %5dms%s", label, symbol, elapsed_ms,
                    f"  ({detail})" if detail else "")

    # ==================================================================
    async def start(self) -> Dict[str, Any]:
        if self.started:
            return {"already_running": True}
        self._boot_started = time.monotonic()
        self._last_step_at = self._boot_started
        logger.info("SYSTEM INITIALISING...")

        # ---- database ------------------------------------------------
        # A restore the owner asked for happens now, before anything opens the database.
        from .systemmon.restore import apply_pending

        apply_pending(self.settings.DATA_DIR, self.settings.DB_PATH)
        db = Database(self.settings.DB_PATH)
        await db.connect()
        self.services["db"] = db
        self.services["settings"] = self.settings
        # 3.0 (the owner's list 36): whether the last run stopped cleanly (services/crash_recovery.py).
        from .services.crash_recovery import CrashRecovery
        self.services["crash_recovery"] = CrashRecovery(self.settings.DATA_DIR)
        self.services["crash_recovery"].begin_run()

        settings_store = SettingsStore(db)
        await settings_store.bootstrap()
        self.services["settings_store"] = settings_store
        await self._open_vault(db, settings_store)
        # The web content filter's categories, as the owner last set them.
        from .services import web_safety

        saved_filter = await settings_store.get("web_filter", {}) or {}
        chosen = saved_filter.get("on")
        if saved_filter.get("level") in web_safety.LEVELS:
            chosen = list(web_safety.LEVELS[saved_filter["level"]])
        web_safety.set_enabled(chosen if isinstance(chosen, list) else web_safety.DEFAULT_ON)
        saved_sites = await settings_store.get(web_safety.SITES_SETTING, {}) or {}
        web_safety.set_own_sites(saved_sites.get("sites") or [] if isinstance(saved_sites, dict) else [])

        activity = ActivityLog(db)
        self.services["activity"] = activity
        version = await db.schema_version()
        self._step("database", "DATABASE", "online", f"schema v{version}")

        # ---- security ------------------------------------------------
        audit = AuditLog(db)
        auth = AuthService(db, self.settings, audit)
        await auth.ensure_owner()
        await auth.purge_expired()

        permissions = PermissionService(db, audit)
        await permissions.bootstrap()

        confirmations = ConfirmationService(db, audit, settings_store)
        await confirmations.expire_stale()

        self.services.update({"audit": audit, "auth": auth, "permissions": permissions,
                              "confirmations": confirmations})
        enabled = sum(1 for p in await permissions.list() if p["enabled"])
        self._step("security", "SECURITY", "online",
                   f"{self.settings.AUTH_MODE} auth, {enabled} permissions enabled")

        # ---- supporting services ------------------------------------
        notifications = NotificationService(db, settings_store)
        files = FileService(self.settings)
        web = WebService(self.settings)
        weather = WeatherService(self.settings, settings_store)
        calendar = CalendarService(db, activity, notifications)
        memory = MemoryStore(db, settings_store)
        self.services.update({
            "notifications": notifications, "files": files, "web": web,
            "weather": weather, "calendar": calendar, "memory": memory,
        })
        from .services.quickfacts import QuickFacts
        self.services["quickfacts"] = QuickFacts()

        # ---- AI ------------------------------------------------------
        registry = build_registry(self.services)
        self.services["registry"] = registry

        orchestrator = Orchestrator(db, self.settings, settings_store, registry, memory, activity)
        self.services["orchestrator"] = orchestrator
        orchestrator.crash_mark = self.services.get("crash_recovery")
        # This month's AI spending and the optional monthly limit (ai/spending.py).
        from .ai.spending import Spending

        orchestrator.spending = self.services["spending"] = Spending(db, settings_store, notifications)
        # What JARVIS learns when the owner corrects it ("no, I meant ...").
        from .ai.lessons import Lessons

        orchestrator.lessons = self.services["lessons"] = Lessons(db)
        # The owner's important events (stage 4 memory).
        from .intelligence.timeline import Timeline

        orchestrator.life_events = self.services["timeline"] = Timeline(db)
        # The tool context is built from the same dict, so late additions are visible.
        registry.context._services.update(self.services)
        for key, value in self.services.items():
            setattr(registry.context, key, value)

        if self.settings.local_only:
            model = self.settings.OLLAMA_MODEL or "auto-selected per purpose"
            self._step("ai", "AI CORE", "online", f"local only via Ollama ({model})")

            # Load the weights now, in the background. Ollama reads 4.4 GB
            # off disk the first time a model is used, which measured 12.0s
            # against 0.04s once resident -- and without this that cost lands
            # on whatever the user happens to ask first.
            async def _warm() -> None:
                try:
                    provider = orchestrator.providers.get("ollama")
                    if provider is None:
                        return
                    # The model that will actually answer: the owner's choice
                    # ("use gemma4 for conversation") over the .env default.
                    # Warming the default instead kept it on the graphics card
                    # for good, crowding out the model really in use.
                    if hasattr(provider, "set_override"):
                        for purpose, chosen in (await settings_store.get("local_routing", {}) or {}).items():
                            provider.set_override(purpose, chosen)
                    if (await settings_store.get("active_mode", "normal") == "gaming"
                            and ((await settings_store.get("gaming", {})) or {}).get("free_gpu", True) is not False
                            and hasattr(provider, "step_aside")):
                        provider.stepped_aside = True        # started in gaming mode (3.0): the card stays the game's
                        provider.on_return = orchestrator.get_ready
                        logger.info("model warmup skipped: gaming mode is on")
                        return
                    target = ""
                    if hasattr(provider, "resolve_for"):
                        target = await provider.resolve_for("conversation") or ""
                    result = await provider.warm(target)
                    logger.info("model warmup: %s", result.get("detail", ""))
                    if result.get("ok"):
                        provider.on_return = orchestrator.get_ready      # after another model, the same again
                        await orchestrator.get_ready()
                except Exception:
                    logger.debug("model warmup failed", exc_info=True)

            asyncio.create_task(_warm(), name="ollama-warmup")
        elif self.settings.has_ai_provider():
            self._step("ai", "AI CORE", "online", f"primary: {self.settings.MODEL_PRIMARY}")
        else:
            # The provider chosen in setup (with the owner's own key) comes
            # first; an ANTHROPIC_API_KEY in .env is the older route.
            chosen = orchestrator.cloud_config()
            provider = chosen.get("provider") or ""
            if provider and provider != "ollama" and (
                    orchestrator.keys.get(provider) or provider == "custom"):
                self._step("ai", "AI CORE", "online",
                           f"{provider} · {chosen.get('model') or 'no model chosen'}")
            elif provider == "ollama":
                self._step("ai", "AI CORE", "online", "local models (Ollama)")
            elif self.settings.has_ai_provider():
                self._step("ai", "AI CORE", "online", f"primary: {self.settings.MODEL_PRIMARY}")
            else:
                self._step("ai", "AI CORE", "degraded",
                           "no AI chosen yet -- finish setup, or install Ollama for local models")

        self._step("tools", "TOOL SYSTEM", "online", f"{len(registry.names())} tools registered")

        # ---- overnight work (2.0): before the engine, so a job resumed at boot finds its cloud copy
        from .services.overnight import Overnight
        self.services["overnight"] = Overnight(self.services, settings_store,
                                               Path(getattr(self.settings, "DATA_DIR", "data")), audit)
        try:
            await self.services["overnight"].start()
        except Exception:
            logger.exception("overnight work couldn't start")

        # ---- task engine --------------------------------------------
        tasks = TaskEngine(db, self.settings, activity, notifications, self.services)
        register_task_handlers(tasks)
        self.services["tasks"] = tasks
        await tasks.start()
        recovery = await tasks.stats()
        self._step("tasks", "TASK ENGINE", "online",
                   f"{self.settings.WORKER_COUNT} workers, {recovery['active']} active")

        # ---- actions, scheduler, automations ------------------------
        actions = ActionRunner(self.services)
        self.services["actions"] = actions

        scheduler = SchedulerService(db, self.settings, activity, actions, notifications)
        self.services["scheduler"] = scheduler
        await scheduler.start()
        schedule_stats = await scheduler.stats()
        self._step("scheduler", "SCHEDULER", "online", f"{schedule_stats['enabled']} enabled")

        metrics = MetricsService(db, self.settings, settings_store, activity, notifications)
        self.services["metrics"] = metrics

        automations = AutomationEngine(db, activity, actions, settings_store, metrics)
        self.services["automations"] = automations
        await automations.start()
        automation_count = int(await db.fetch_value(
            "SELECT COUNT(*) FROM automations WHERE enabled = 1", default=0))
        self._step("automations", "AUTOMATION", "online", f"{automation_count} enabled")

        # ---- modes & presence ----------------------------------------
        modes = ModeService(db, settings_store, activity, actions)
        await modes.bootstrap()
        self.services["modes"] = modes

        # Sleep turns the monitor off and wakes at a key press: the real display, never under the tests.
        import os as _os

        from .services.presence import WindowsScreen
        on_this_pc = _os.name == "nt" and "PYTEST_CURRENT_TEST" not in _os.environ
        presence = PresenceService(db, self.settings, settings_store, activity, orchestrator, metrics,
                                   screen=WindowsScreen() if on_this_pc else None)
        self.services["presence"] = presence
        modes.presence = presence                 # "Sleep" as a mode is the real sleep

        # ---- monitoring ----------------------------------------------
        await metrics.start()
        await calendar.start()
        self._step("monitoring", "MONITORING", "online" if metrics.running else "degraded",
                   f"sampling every {self.settings.METRICS_INTERVAL_SECONDS}s"
                   if metrics.running else "psutil unavailable")

        # ---- ambient awareness ----------------------------------------
        awareness = AwarenessService(db, self.settings, settings_store, activity,
                                     notifications, metrics)
        self.services["awareness"] = awareness
        await awareness.start()

        watchers = WatcherService(db, self.settings, settings_store, activity, files, metrics)
        self.services["watchers"] = watchers
        await watchers.start()
        # 3.0 (the owner's list 37): offline mode (services/offline.py).
        from .services.offline import Offline
        self.services["offline"] = Offline(self.services)
        self.services["offline"].start()
        orchestrator.offline = self.services["offline"]

        gaming = GamingService(db, settings_store, activity, awareness, metrics, modes,
                               notifications, orchestrator)
        self.services["gaming"] = gaming
        await gaming.start()

        self._step(
            "awareness", "AWARENESS", "online" if awareness.running else "degraded",
            f"tracking focus, {len(await watchers.watched_folders())} watched folder(s)"
            if awareness.running else "psutil unavailable",
        )

        # ---- intelligence ---------------------------------------------
        patterns = PatternLearner(db, settings_store, activity)
        reasoning = ReasoningService(db, settings_store, activity, awareness, patterns)
        vision = VisionService(db, self.settings, settings_store, orchestrator, activity, awareness)
        planning = PlanningService(db, settings_store, calendar, tasks, orchestrator,
                                   awareness, notifications)
        goals = GoalService(db, orchestrator, tasks, activity, reasoning)
        # "devices" is the one device registry (remote/devices.py), set up with remote control below.
        # The older device mesh (services/devices.py) was shadowed by it since stage 2 and is retired.
        self.services.update({
            "patterns": patterns, "reasoning": reasoning, "vision": vision,
            "planning": planning, "goals": goals,
        })

        # ---- Update 3: the operating environment -----------------------
        agent_orchestrator = AgentOrchestrator(db, orchestrator, registry, permissions,
                                               activity, notifications, reasoning,
                                               settings_store=settings_store, audit=audit)
        await agent_orchestrator.recover()

        research = ResearchService(db, orchestrator, web, activity, tasks, notifications)
        memory2 = MemoryManager(db, memory, orchestrator, activity)
        await memory2.expire()

        goal_planner = GoalPlanner(db, orchestrator, tasks, activity, goals, scheduler,
                                   notifications, reasoning, planning)
        resolver = ContextResolver(db, awareness, tasks, goals, calendar, planning, research)
        selfedit = SelfEditService(db, self.settings, orchestrator, activity, audit, reasoning)
        code = CodeIntelligence(db, self.settings, orchestrator, activity, files)
        devtools = DevTools(db, self.settings, orchestrator, activity, code, audit)

        self.services.update({
            "agent_orchestrator": agent_orchestrator, "research": research,
            "memory2": memory2, "goal_planner": goal_planner, "resolver": resolver, "selfedit": selfedit,
            "code": code, "devtools": devtools,
        })
        orchestrator.attach_resolver(resolver)

        proactive = ProactiveEngine(db, settings_store, activity, notifications, self.services)
        self.services["proactive"] = proactive
        await proactive.expire_stale()
        await proactive.start()

        # The digital twin (2.0 stage 10): what JARVIS learns about how you work, on the You page.
        from .intelligence.twin import DigitalTwin
        twin = DigitalTwin(db, settings_store, activity, self.services)
        self.services["twin"] = twin
        await twin.start()

        # The orchestrator gained context sources, so let it see them.
        orchestrator.attach_intelligence(awareness=awareness, patterns=patterns,
                                         reasoning=reasoning)

        awareness_settings = await settings_store.get("awareness", {})
        self._step(
            "intelligence", "INTELLIGENCE", "online",
            f"learning {'on' if awareness_settings.get('learning', True) else 'off'}, "
            f"proactive {'on' if awareness_settings.get('proactive') else 'off'}",
        )

        # ---- voice ---------------------------------------------------
        voice = VoiceService(self.settings, settings_store, activity)
        self.services["voice"] = voice
        voice_health = await voice.health(quick=True)
        self._step("voice", "VOICE", voice_health["status"], voice_health["detail"])

        # Local always-on wake word. Built here but deliberately NOT started:
        # continuous microphone capture waits for the user to ask for it.
        hotword = HotwordService(self.settings, settings_store, voice, activity, audit)
        hotword.run_command = self._run_spoken_command
        hotword.why_quiet = self._why_wake_quiet       # 2.0: waits during calls and games
        # "Wake up, Jarvis": awake, and on this PC's screen; from a listener of its own while JARVIS is closed (2.4).
        from .services.wake_up import WakeUp

        wake_up = WakeUp(self.settings, settings_store, self.get("presence"), activity, audit,
                         speaker=lambda: self.get("pc_speaker"))
        self.services["wake_up"] = wake_up
        hotword.on_wake_phrase = wake_up.show
        hotword.hears_quiet = lambda: (settings_store.get_cached("voice", {}) or {}).get("wake_quiet", True) is not False
        self.services["hotword"] = hotword
        from .services.wake_tuning import WakeTuning
        self.services["wake_tuning"] = WakeTuning(self.services)      # 3.0: tune the wake word, test the mic
        try:
            self._wire_pc_speaker(hotword)
        except Exception:
            logger.warning("the PC won't answer the wake word out loud", exc_info=True)

        # Reading the machine's own notifications. Built, never auto-started:
        # it needs a permission that defaults to off, and Windows asks the
        # user separately on top of that.
        desktop = DesktopNotificationService(self.settings, permissions, activity,
                                             audit, settings_store)
        self.services["desktop_notifications"] = desktop

        # The image maker (2.2: the wallpaper-pack maker around it was removed).
        # Entirely local -- it writes images into data/images and reaches no
        # network at all, which a test enforces. Cheap to construct, so
        # there is nothing to defer here.
        self.services["business"] = BusinessService(self.settings, activity, audit)

        # Sending files to the owner's other devices over Tailscale. Not part
        # of the image maker: it is simply how a picture gets onto a phone.
        from .integrations.taildrop import Taildrop
        self.services["taildrop"] = Taildrop(self.settings, activity, audit)

        # Working unattended. Every permission is granted now, so the hold
        # queue in here is the principal safeguard rather than a backstop.
        from .autonomy.service import AutonomyService
        self.services["autonomy"] = AutonomyService(
            self.settings, orchestrator, registry, activity, audit)

        # Skills: SKILL.md know-how, bundled and the owner's own.
        from .skills.library import SkillLibrary
        self.services["skills"] = SkillLibrary(
            Path(self.settings.DATA_DIR) / "skills", web=self.services.get("web"))

        # The owner's documents, searchable. Kept current in the background.
        from .documents.index import DocumentIndex
        documents = DocumentIndex(db, self.services.get("files"), activity, self.services.get("settings_store"))
        self.services["documents"] = documents
        await documents.allow_granted()
        asyncio.create_task(documents.refresh_all(), name="documents-refresh")

        # The owner's mailbox, if they connected one (IMAP/SMTP with an app
        # password, sealed with DPAPI). Nothing touches the network here.
        from .integrations.email_account import EmailAccount
        self.services["email"] = EmailAccount(Path(self.settings.DATA_DIR), activity, audit)

        # Checklists: grocery lists, workouts -- things to tick off.
        from .services.checklists import Checklists
        self.services["checklists"] = Checklists(db)
        # Your pages: small screens designed from a description (section 17).
        from .services.custom_pages import CustomPages
        self.services["custom_pages"] = CustomPages(db)
        # Widgets: the optional cards round the core (2.4).
        from .services.widgets import Widgets
        self.services["widgets"] = Widgets(db)

        # Reminders: scheduled notifications, also shown by Windows itself.
        from .services.reminders import Reminders
        self.services["reminders"] = Reminders(self.services["scheduler"])

        # The results board that was up is up again after a restart (2.4).
        from .services import stage_board

        await stage_board.load(db)

        # Countdowns on the main screen, and the news behind each.
        from .services.countdowns import Countdowns
        self.services["countdowns"] = Countdowns(
            db, web=self.services.get("web"), activity=activity, settings=self.settings)

        # MCP plug-ins: connected in the background, so a slow or broken
        # server never holds up start-up.
        from .integrations.mcp_manager import MCPManager
        mcp = MCPManager(Path(self.settings.DATA_DIR), registry, activity)
        self.services["mcp"] = mcp
        asyncio.create_task(mcp.start(), name="mcp-start")

        # Plugins (3.0): folders in data/plugins, each off until the owner looks at it and turns it on.
        from .services.plugins import Plugins
        plugins = Plugins(Path(self.settings.DATA_DIR) / "plugins", mcp, settings_store, audit,
                          self.services.get("notifications"), registry)
        self.services["plugins"] = plugins
        asyncio.create_task(plugins.start(), name="plugins-start")

        # Discord: the owner's own bot, if they set one up. Connects in the
        # background; only paired accounts get JARVIS (see discord_bridge).
        from .integrations.discord_bridge import DiscordBridge
        discord_bridge = DiscordBridge(settings_store, orchestrator, permissions, confirmations,
                                       activity, audit, voice=self.services.get("voice"))
        self.services["discord"] = discord_bridge
        asyncio.create_task(discord_bridge.start(), name="discord-start")

        try:
            await wake_up.start()
        except Exception:
            logger.warning("couldn't look after the “wake up, Jarvis” listener", exc_info=True)

        # Beside everything else (2.4.1): its library took 40 to 60 s of every start at sign-in, and nobody
        # could reach JARVIS until it was done. The status says it's getting ready until it really listens.
        self._wake_task = asyncio.create_task(self._start_wake_word(hotword, voice, settings_store),
                                              name="wake-word-start")

        # ---- integrations --------------------------------------------
        integrations = IntegrationRegistry(db, self.settings, activity, audit)
        integrations.build(weather_service=weather, web_service=web,
                           email_account=self.services.get("email"))
        self.services["integrations"] = integrations
        # DevTools was built before the integration registry existed; give it
        # the reference now so CI status works.
        devtools.integrations = integrations
        health_summary = await integrations.bootstrap(probe=True)
        self._step(
            "integrations", "INTEGRATIONS", "online",
            f"{len(integrations.keys())} registered, {health_summary['available']} need credentials "
            f"(probing in the background)",
        )

        # ---- personal operating layer --------------------------------
        notes = NotesService(db, activity, orchestrator)
        self.services["notes"] = notes

        clipboard = ClipboardService(db, settings_store, activity)
        self.services["clipboard"] = clipboard
        await clipboard.start()

        focus = FocusService(db, activity, notifications)
        self.services["focus"] = focus
        awareness.focus = focus
        from .services.focus_guard import FocusGuard
        self.services["focus_guard"] = FocusGuard(self.services)    # 3.0: focus mode with the time on the screen
        from .services.weather_alerts import WeatherAlerts
        weather_alerts = WeatherAlerts(self.services)                # 3.0: weather alerts, told once each
        self.services["weather_alerts"] = weather_alerts
        if (await weather_alerts.config()).get("on", True):
            weather_alerts.start()

        fileops = FileOpsService(db, self.settings, activity, confirmations)
        fileops.files = self.services.get("files")
        self.services["fileops"] = fileops
        from .services.translate import Translator
        self.services["translator"] = Translator(self.services)        # 3.0: live translation
        from .services.voice_notes import VoiceNotes
        self.services["voice_notes"] = VoiceNotes(self.services)       # 3.0: voice notes
        from .services.drafts import Drafts
        self.services["drafts"] = Drafts(db, self.services)            # 3.0: drafts you approve
        from .services.file_finder import FileFinder
        self.services["file_finder"] = FileFinder(self.services.get("files"))   # 3.0: finding a file as described

        from .services.updates import Updates
        self.services["updates"] = Updates(audit)          # winget: checked weekly, installed when asked

        # Stage 7: local git snapshots of a project, and fix-and-retest when its tests or build fail.
        from .services.autofix import AutoFix
        from .services.snapshots import Snapshots
        self.services["snapshots"] = Snapshots(audit)
        self.services["autofix"] = AutoFix(self.services["snapshots"], audit)
        from .services.pages import Pages
        self.services["pages"] = Pages(self.services.get("integrations"), audit)  # GitHub Pages, asked each time
        from .services.ios_build import IosBuilder
        self.services["ios_build"] = IosBuilder(self.services["pages"], audit)    # .ipa on GitHub's Macs, asked each time

        netdiag = NetDiagService(self.settings, activity)
        self.services["netdiag"] = netdiag

        reading = ReadingService(db, web, orchestrator, activity)
        self.services["reading"] = reading

        customise = CustomiseService(db, settings_store, themes_module)
        self.services["customise"] = customise







        codeaudit = CodeAudit(code, activity, orchestrator)
        self.services["codeaudit"] = codeaudit

        search = SearchService(self.services, db)
        self.services["search"] = search

        habit_count = len(await focus.habits())
        note_count = (await notes.stats())["notes"]
        self._step(
            "personal", "PERSONAL LAYER", "online",
            f"{note_count} note(s), {habit_count} habit(s), "
            f"clipboard {'capturing' if clipboard.running else 'idle'}",
        )

        # ---- the assistant layer --------------------------------------
        await self._start_assist_layer()

        # ---- websocket + health --------------------------------------
        hub.start()
        self.services["hub"] = hub

        health = HealthService(self.services, self.settings)
        self.services["health"] = health
        await health.start()

        # Reliability (2.0 stage 11): daily backups on another drive, the daily integrity
        # check, and a Discord DM + notification for what restarting can't fix.
        # Security follow-up: how long JARVIS keeps its own records, the weekly check-up and the
        # permission report. Tidying and the check-up run from the reliability check below.
        from .security.checkup import CheckUp
        from .security.permission_report import PermissionReport
        from .security.retention import Retention
        self.services["retention"] = Retention(db, settings_store, self.services.get("audit"), activity)
        self.services["checkup"] = CheckUp(self.services, self.settings)
        self.services["permission_report"] = PermissionReport(self.services)

        from .systemmon.reliability import Reliability
        reliability = Reliability(db, self.settings, settings_store, activity,
                                  self.services.get("notifications"), self.services)
        self.services["reliability"] = reliability
        await reliability.start()

        # ---- the Security Guardian (2.0): every action passes through it --
        await self._start_guardian()

        # Personal assistant (2.0): reaching the owner on Discord when something big happens,
        # important mail and packages from the inbox, and calendar clashes.
        from .services.reach_out import ReachOut
        from .services.mail_watch import MailWatch
        from .services.clashes import ClashWatch
        reach_out = ReachOut(self.services, settings_store, self.services.get("audit"), activity)
        self.services["reach_out"] = reach_out
        if self.services.get("discord") is not None:
            self.services["discord"].reach_out = reach_out       # it leaves these texts to reach-out
        await reach_out.start()
        self.services["mail_watch"] = MailWatch(self.services, settings_store, activity)
        await self.services["mail_watch"].start()
        self.services["clash_watch"] = ClashWatch(self.services, settings_store)
        await self.services["clash_watch"].start()

        # Suspicious downloads (2.0 security): new files that could run something are checked
        # (Defender, name tricks, where they came from, signature, macros) as they land.
        from .services.download_watch import DownloadWatch
        self.services["download_watch"] = DownloadWatch(settings_store, self.services.get("notifications"),
                                                        self.services.get("audit"))
        await self.services["download_watch"].start()

        # Permissions given for a while (2.0 security) are taken back when the time is up.
        from .security.expiry import PermissionExpiry
        self.services["permission_expiry"] = PermissionExpiry(self.services)
        await self.services["permission_expiry"].start()

        # Speech recognition hears the owner's own names (2.0): projects, checklists, countdowns.
        from .voice.vocabulary import Vocabulary
        self.services["vocabulary"] = Vocabulary(self.services, registry.context)
        await self.services["vocabulary"].start()

        # Overnight work (2.0): when Windows shuts down, save where things are and hand
        # unfinished project jobs to the cloud (if the owner set that up).
        from .systemmon.shutdown_watch import ShutdownWatch
        watch = ShutdownWatch(asyncio.get_running_loop(), self._on_windows_shutdown)
        self.services["shutdown_watch"] = watch
        try:
            watch.start()
        except Exception:
            logger.exception("the shutdown watch couldn't start")

        # Late wiring: services created after the registry context was built.
        registry.context._services.update(self.services)
        for key, value in self.services.items():
            setattr(registry.context, key, value)

        # ---- done -----------------------------------------------------
        elapsed = time.monotonic() - self._boot_started
        self.started = True
        await self._crash_notice()
        summary = {
            "steps": self.boot_log,
            "elapsed_seconds": round(elapsed, 2),
            "tools": len(registry.names()),
            "task_types": tasks.handler_types(),
        }
        bus.publish(Events.BOOT_COMPLETE, summary, source="boot")
        await activity.record(
            f"JARVIS online in {elapsed:.1f}s ({len(registry.names())} tools, "
            f"{self.settings.WORKER_COUNT} workers).",
            source="boot",
        )
        logger.info("JARVIS ........... ONLINE  (%.1fs)", elapsed)
        return summary

    # ==================================================================
    async def _why_wake_quiet(self) -> str:
        """Why the wake word should wait right now: a call, or a game (each can be switched off)."""
        settings_store = self.get("settings_store")
        prefs = (await settings_store.get("voice", {}) or {}) if settings_store is not None else {}
        if prefs.get("auto_pause_calls", True):
            calls = getattr(self.get("discord"), "calls", None)
            if calls is not None and getattr(calls, "active", False):
                return "on a Discord call with JARVIS"
            from .voice.hotword import apps_using_microphone, call_app

            app = call_app(await asyncio.get_running_loop().run_in_executor(None, apps_using_microphone))
            if app:
                return f"on a {app} call"
        if prefs.get("auto_pause_games", True):
            gaming = self.get("gaming")
            if gaming is not None:
                try:
                    playing = await gaming.current()
                except Exception:
                    playing = None
                if playing:
                    return f"playing {playing.get('game') or 'a game'}"
        return ""

    async def _on_windows_shutdown(self) -> Dict[str, Any]:
        """Windows is ending the session: project jobs go to the cloud if that's set up; either
        way their Claude Code sessions are already checkpointed, so they pick up at the next start."""
        outcome: Dict[str, Any] = {}
        overnight = self.get("overnight")
        if overnight is not None:
            try:
                outcome = await overnight.on_shutdown()
            except Exception:
                logger.exception("overnight hand-off at shutdown failed")
        activity = self.get("activity")
        if activity is not None:
            try:
                handed = len(outcome.get("handed") or [])
                await activity.record("Windows is shutting down: work saved"
                                      + (f", {handed} project job(s) carried on in the cloud" if handed else "")
                                      + ".", source="system")
            except Exception:
                pass
        return outcome

    async def _open_vault(self, db, settings_store) -> None:
        """Encrypt personal text at rest (security/vault.py): conversations, memories,
        notes, notifications and kept emails. Anything still in plain text is
        encrypted now, and the file is compacted so no plain copy lingers in it."""
        from .security import vault as vault_module

        try:
            vault = await vault_module.open_vault(settings_store)
        except Exception:
            logger.exception("the vault couldn't open; personal text stays as it is")
            return
        vault_module.activate(vault)
        if vault is None:
            self._step("vault", "ENCRYPTION", "degraded", "Windows DPAPI unavailable: personal text not encrypted")
            return
        swept = await vault_module.sweep(db)
        if swept:
            logger.info("encrypted existing personal text: %s", swept)
            try:
                await db.execute("VACUUM")
                await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                logger.warning("couldn't compact the database after encrypting", exc_info=True)
        self._step("vault", "ENCRYPTION", "online",
                   "personal text encrypted" + (f" ({sum(swept.values())} rows just now)" if swept else ""))

    async def _recovery_notice(self) -> None:
        from .core.util import now_iso
        from .security import vault

        store, notifications = self.get("settings_store"), self.get("notifications")
        if store is None or notifications is None:
            return
        status = await vault.recovery_status(store)
        if status["locked"]:
            await notifications.create(
                "Your conversations, memories and notes are locked",
                "This Windows account can't open them -- usually after Windows was reset. "
                + ("Enter your recovery code under Security → Recovery code, at the PC, to get them back."
                   if status["recoverable"] else "No recovery code was made for them, so they can't be read here."),
                priority="high", source="security", action={"panel": "security"})
        elif status["encrypted"] and not status["has_code"]:
            stored = dict(await store.get("vault", {}) or {})
            if not stored.get("asked_for_code"):
                await notifications.create(
                    "Make a recovery code",
                    "If Windows is ever reset, it's the only way to read your conversations, memories and notes "
                    "again. Open Security → Recovery code at the PC, or say “make a recovery code”.",
                    source="security", action={"panel": "security"})
                stored["asked_for_code"] = now_iso()
                await store.set("vault", stored)

    async def _start_guardian(self) -> None:
        """The Guardian, and what a lockdown stops."""
        from .security.guardian import Guardian

        orchestrator = self.get("orchestrator")

        async def ask(prompt: str, system: str) -> str:
            return await orchestrator.ask(prompt, system, purpose="fast", max_tokens=80, temperature=0.0)

        guardian = Guardian(self.get("db"), self.get("settings_store"), self.get("notifications"),
                            self.get("audit"), ask if orchestrator is not None else None)
        await guardian.boot()

        async def stop_tasks(_why: str):
            tasks = self.get("tasks")
            if tasks is not None:
                result = await tasks.stop_all()
                count = int((result or {}).get("count") or 0)
                return f"{count} background task(s)" if count else ""

        async def stop_away_work(_why: str):
            autonomy = self.get("autonomy")
            if autonomy is not None:
                result = await autonomy.cancel()
                return "the work it was doing while you were away" if result.get("cancelled") else ""

        async def hang_up(_why: str):
            bridge = self.get("discord")
            calls = getattr(bridge, "calls", None) if bridge is not None else None
            if calls is not None and await calls.hang_up("locked down"):
                return "a Discord call"

        async def stop_agents(_why: str):
            agents = self.get("agent_orchestrator")
            if agents is not None:
                result = await agents.stop_all()
                return f"{result['count']} agent run(s)" if result.get("count") else ""

        async def stop_automations(_why: str):
            automations = self.get("automations")
            if automations is not None and hasattr(automations, "stop_all_runs"):
                count = automations.stop_all_runs()
                return f"{count} automation run(s)" if count else ""

        agents = self.get("agent_orchestrator")
        if agents is not None:
            agents.guardian = guardian                    # shown with the agents it watches

        async def close_link(why: str):
            online = self.get("online")                   # 3.0: a lockdown takes JARVIS offline
            return await online.lockdown(why) if online is not None else ""

        async def stop_ordering(why: str):
            shopping = self.get("shopping")               # 3.0: a lockdown cancels waiting orders, stops ordering
            return await shopping.lockdown(why) if shopping is not None else ""

        async def disconnect_apps(why: str):
            apps = self.get("ai_apps")                    # 3.0: a lockdown disconnects every AI app
            return await apps.lockdown(why) if apps is not None else ""

        async def phone_off(why: str):
            line = self.get("phone_line")                 # 3.0: a lockdown ends calls and turns texting off
            return await line.lockdown(why) if line is not None else ""

        for hook in (stop_tasks, stop_away_work, hang_up, stop_agents, stop_automations, close_link, stop_ordering,
                     disconnect_apps, phone_off):
            guardian.on_lockdown(hook)
        self.services["guardian"] = guardian

        # The Remote Control Engine (2.0 stage 2): the real desktop, for tasks the owner starts.
        from .remote import desktop as remote_desktop
        from .remote.engine import RemoteControl

        remote = RemoteControl(self.get("db"), self.get("settings_store"), Path(self.settings.DATA_DIR),
                               self.get("notifications"))
        await remote.boot(guardian)
        self.services["remote"] = remote
        from .remote.devices import Devices

        self.services["devices"] = Devices(self.get("db"), self.get("audit"))
        screens = len(remote_desktop.monitors()) if remote.available else 0
        self._step("remote", "REMOTE CONTROL", "online" if remote.available else "degraded",
                   (("on" if remote.enabled else "off until you switch it on at the PC") + f" · {screens} screen(s)")
                   if remote.available else "Windows only")
        self._step("guardian", "SECURITY GUARDIAN", "online",
                   "LOCKED DOWN: " + guardian.locked_reason if guardian.locked
                   else "watching every action" + ("" if guardian.ai_enabled else " (rules only)"))

    async def _run_spoken_command(self, text: str) -> None:
        """Run a command the wake word heard, here rather than in the browser.

        `chat()` is an async generator that publishes each message to the
        event bus as it goes, so draining it is enough: every connected page
        renders the exchange, and a page does not have to be open at all.
        """
        orchestrator = self.get("orchestrator")
        if orchestrator is None:
            logger.warning("spoken command dropped: no orchestrator")
            return

        # Continue the conversation already in play. Without this every
        # spoken command opened a fresh thread with no history, so JARVIS
        # repeated itself and could not refer back to anything -- including
        # what it had just said a moment earlier.
        if orchestrator.is_echo(text, "wake_word"):
            # Typed or dictated in the app a moment ago: the PC heard the same words.
            logger.info("wake word: heard what the app just sent; not answering twice")
            return
        conversation_id = await orchestrator.current_conversation()
        reply = ""
        # "Activate sleep mode": the monitor goes off once this is answered out loud, not halfway through -- the
        # sound can come from the monitor's speakers (services/presence.py).
        presence = self.get("presence")
        holding = presence is not None and hasattr(presence, "hold")
        if holding:
            presence.hold()
        spoke = False
        speaker = self.get("pc_speaker")
        try:
            async for event in orchestrator.chat(
                    text, conversation_id=conversation_id, source="wake_word"):
                if event.get("type") == "final":
                    # 3.0: a stopped reply, or "be quiet", isn't said out loud (the owner's list 40).
                    reply = "" if event.get("quiet") else event.get("text", "")
                elif event.get("type") == "error" and not reply:
                    reply = "Sorry, something went wrong with that."
            # The PC heard it, so the PC answers out loud -- not a browser tab
            # that may be closed, muted by the browser, or on the phone.
            if speaker is not None and reply:
                spoke = await speaker.say(reply)
        finally:
            if holding:
                presence.release()
        if speaker is not None and reply:
            # "Want me to add it?": listen for the answer without the wake word (voice/follow_up.py). Only
            # when the whole reply was said -- not cut off, not talked over.
            hotword = self.get("hotword")
            if hotword is not None:
                try:
                    await hotword.follow_up(getattr(speaker, "last_spoken", "") if spoke else "")
                except Exception:
                    logger.debug("couldn't listen for the answer", exc_info=True)

    def _wire_pc_speaker(self, hotword) -> None:
        """The wake word's chime, "didn't catch that", and spoken replies, from the PC."""
        from .voice.pc_speaker import NOT_CAUGHT, PcSpeaker

        speaker = PcSpeaker(self.get("voice"), self.get("settings_store"))
        self.services["pc_speaker"] = speaker
        hotword.on_heard = speaker.chime
        hotword.pc_speaks = lambda: speaker.enabled

        def missed(problem: str) -> None:
            how = speaker.missed(problem)
            if how == "closing":
                speaker.closing()
            elif how == "sorry":
                hotword._spawn_async(lambda: speaker.say(NOT_CAUGHT))

        hotword.on_missed = missed

    async def _start_wake_word(self, hotword, voice, settings_store) -> None:
        """The wake word, when it's switched on: its library, the microphone, and speech-to-text."""
        began = time.monotonic()
        try:
            prefs = await settings_store.get("voice", {}) or {}
            if not prefs.get("wake_word_enabled"):
                there = hotword.status()["available"]
                # Not loaded: whoever switches it on pays a second for it, not every start.
                self._step("hotword", "WAKE WORD", "offline" if there else "degraded",
                           "Off. Turn it on in Settings -> Voice." if there
                           else (await hotword.ready())["detail"], since=began)
                return
            state = await hotword.begin()
            # Warm speech-to-text as well. The first command after the wake word would otherwise stall on a
            # model load, which from the outside is indistinguishable from the wake word not working.
            if prefs.get("local_command_capture", True):
                asyncio.create_task(voice.preload())
            self._step("hotword", "WAKE WORD",
                       "online" if state["phase"] in ("listening", "starting", "held") else "degraded",
                       state["detail"], since=began)
        except Exception:
            logger.exception("the wake word couldn't be started")

    async def _start_assist_layer(self) -> None:
        """Using other apps, screen watching, pictures by look, the knowledge
        graph, research watches, the API hub, JARVIS's own browser, the Chrome
        extension, context-aware notifications and the doctor."""
        from .core.attention import attention
        from .integrations.api_hub import ApiHub
        from .integrations.browser_extension import BrowserExtension
        from .integrations.own_browser import OwnBrowser
        from .intelligence.graph import KnowledgeGraph
        from .intelligence.picture_index import PictureIndex
        from .intelligence.research_watch import ResearchWatches
        from .intelligence.screenwatch import ScreenWatch
        from .systemmon.doctor import Doctor
        from .systemmon.uia import AppControl

        s = self.services
        data_dir = Path(self.settings.DATA_DIR)
        apps_ui = AppControl()
        s["apps_ui"] = apps_ui if apps_ui.available()["ok"] else None
        from .services.window_layouts import WindowLayouts
        s["window_layouts"] = WindowLayouts(s) if s["apps_ui"] is not None else None    # 3.0: window layouts
        s["attention"] = lambda: attention(self.services)
        if s.get("notifications") is not None:
            s["notifications"].attention = s["attention"]
        # Notifications on the phone (web push), for devices that turned them on.
        from .integrations.web_push import WebPush
        s["web_push"] = WebPush(s["settings_store"])
        from .services.phone_drop import PhoneDrop
        s["phone_drop"] = PhoneDrop(s)                               # 3.0: screenshots and files to and from the phone
        from .services.package_tracker import PackageTracker
        s["package_tracker"] = PackageTracker(s["settings_store"])   # 3.0: tracking numbers the owner gives
        from .services.price_watch import PriceWatch
        s["price_watch"] = PriceWatch(s)                             # 3.0: prices watched twice a day
        s["price_watch"].start()
        from .services.game_library import GameLibrary
        s["game_library"] = GameLibrary()                            # 3.0: the Steam and Epic games installed
        from .services.device_batteries import DeviceBatteries
        s["device_batteries"] = DeviceBatteries(s)                   # 3.0: headphones, controllers ... low-battery heads-ups
        s["device_batteries"].start()
        from .services.claude_handoff import ClaudeHandoff
        s["claude_handoff"] = ClaudeHandoff(s)                       # 3.0: "send this to Claude Code"
        from .services.addon_builder import AddonBuilder
        s["addon_builder"] = _addon_builder(self.settings, s)        # 3.0 (67): Claude Code builds add-ons
        from .services import directions as _outing_map
        from .services.outings import Outings
        s["outings"] = Outings(_outing_map.shared(), s.get("weather"))  # 3.0 (68): "plan a night out in Leeds"
        from .core.events import bus as _video_bus
        from .services.video_breakdown import VideoBreakdown
        s["video_breakdown"] = VideoBreakdown(s, publish=lambda kind, data: _video_bus.publish(kind, data, source="video"))
        from .services.habit_nudges import HabitNudges
        s["habit_nudges"] = HabitNudges(s)                           # 3.0: a habit's reminder, if it isn't done
        s["habit_nudges"].start()
        from .services.fun import Fun
        s["fun"] = Fun(s)                                            # 3.0: fun mode, rock paper scissors, trivia
        if s.get("notifications") is not None:
            async def to_phone(record):
                if not await s["web_push"].devices():
                    return
                # Which kinds, quiet hours, only while away (3.0): services/phone_push.py.
                from datetime import datetime

                from .services import phone_push

                away = None
                if record.get("priority") != "critical":
                    try:
                        away = bool((await s["attention"]()).get("away"))
                    except Exception:
                        away = None
                send, why = phone_push.decide(record, await s["settings_store"].get(phone_push.SETTING, {}),
                                              datetime.now(), away)
                if not send:
                    logger.info("notification '%s' not sent to the phone: %s", record.get("title", ""), why)
                    return
                await s["web_push"].send(record.get("title", ""), record.get("body", ""), url=phone_push.opens(record),
                                         urgent=record.get("priority") in ("high", "critical"))
            s["notifications"].push = to_phone
        s["screen_watch"] = ScreenWatch(s["db"], self.settings, s["settings_store"], s["activity"],
                                        s.get("vision"), s.get("apps_ui"), s.get("gaming"))
        s["pictures"] = PictureIndex(s["db"], s["settings_store"], s["activity"], s.get("vision"), s.get("gaming"))
        s["graph"] = KnowledgeGraph(s["db"], self.settings, s.get("orchestrator"))
        s["research_watches"] = ResearchWatches(s["db"], s["scheduler"], s.get("orchestrator"), s["activity"])
        s["api_hub"] = ApiHub(data_dir, s.get("audit"))
        s["own_browser"] = OwnBrowser(data_dir, s.get("audit"))
        s["browser_extension"] = BrowserExtension(data_dir, s.get("audit"))
        from .services.browser_watch import BrowserWatch
        BrowserWatch(s).wire(s["browser_extension"])      # download notes, fake-site warnings
        s["doctor"] = Doctor(s, self.settings)
        from .services.loops import Loops
        s["loops"] = Loops(s["db"], s["scheduler"], s["settings_store"])
        from .services.brain import Brain
        s["brain"] = Brain(s["db"], s["notes"], s["settings_store"], s.get("orchestrator"), s.get("reminders"),
                           s.get("graph"), services=s)
        from .services.camera_mode import CameraMode
        s["camera"] = CameraMode(s)                       # 2.2: camera mode (looks, asks, learns more)
        from .services.room_memory import RoomMemory      # 3.0 (81): where things were last seen, on this PC
        s["room_memory"] = RoomMemory(s["settings_store"], Path(self.settings.DATA_DIR) / "room")
        from .services.desk import Desk
        s["desk"] = Desk(s)                               # 3.0: the virtual desk's menu, on and off
        from .services.online import Online
        s["online"] = Online(s, self.settings)            # 3.0: how JARVIS is reached; the public link (off)
        await s["online"].boot()
        from .services.shopping import Shopping
        s["shopping"] = Shopping(s, self.settings)        # 3.0: ordering from trusted shops, inside the limits
        from .services.ai_apps import AiApps
        from .online import connector as _connector
        s["ai_apps"] = AiApps(s)                          # 3.0: JARVIS as a connector for AI apps; a cloud brain
        s["online"].door.add("the AI app connector", lambda door_app: _connector.attach(door_app, s["ai_apps"]))
        from .services.phone_line import PhoneLine
        s["phone_line"] = PhoneLine(s, self.settings)     # 3.0: calls and texts, off until the owner adds a key
        from .services.scheduled_messages import ScheduledMessages, senders_for
        s["scheduled_messages"] = ScheduledMessages(      # 3.0: emails and texts that go later, asked first
            s["settings_store"], senders_for(s), s.get("notifications"), s.get("audit"))
        from .services.live_tv import LiveTv, tmdb_fetch
        s["live_tv"] = LiveTv(s["settings_store"], fetch=tmdb_fetch, audit=s.get("audit"))  # 3.0: live TV, films
        from .services.gods_eye import GodsEye
        s["gods_eye"] = GodsEye(s["settings_store"],        # 3.0: the globe of flights, satellites and ships
                                keep=data_dir / "globe-orbits.json")
        from .services.santa import Santa
        s["santa"] = Santa()                              # "where's Santa?", from Google's Santa Tracker
        from .services.gaming_mode import GamingMode
        s["gaming_mode"] = GamingMode(s)                  # 3.0: gaming mode gives the graphics card to the game
        from .services.life_goals import LifeGoals
        s["life_goals"] = LifeGoals(s["db"], s.get("orchestrator"))
        from .services.workouts import Workouts
        s["workouts"] = Workouts(s["db"], s.get("checklists"))
        from .integrations.spotify import Spotify
        s["spotify"] = Spotify(s["settings_store"], getattr(self.settings, "PORT", 8000))
        from .services.song_finder import SongFinder
        s["song_finder"] = SongFinder(s.get("web"), s["spotify"])     # 3.0 (69): "what's the song that goes …"
        from .services.dj import DJ
        s["dj"] = DJ(s)                                    # 3.0: the DJ
        # Times in replies follow the clock setting (12- or 24-hour, else Windows'), now and when it changes (2.1.1).
        try:
            from .core.events import bus as _bus
            from .core.util import set_clock_format

            set_clock_format(((await s["settings_store"].get("clock", {})) or {}).get("format", ""))

            async def _clock_changed(event) -> None:
                if (event.data or {}).get("key") == "clock":
                    set_clock_format(((event.data or {}).get("value") or {}).get("format", ""))

            _bus.subscribe("settings.changed", _clock_changed)
        except Exception:
            logger.debug("the clock setting couldn't be read", exc_info=True)
        try:
            await s["spotify"].restore_hold()           # Spotify's "not until …" outlives a restart (2.1.1)
        except Exception:
            logger.debug("Spotify's wait couldn't be read back", exc_info=True)
        from .services.photos import PhotoShelf
        s["photos"] = PhotoShelf(s["db"], data_dir)
        # JARVIS about itself: its code, tests, log and GitHub, and publishing its own updates.
        from .services.self_release import SelfRelease
        orchestrator = s.get("orchestrator")
        s["self_release"] = SelfRelease(self.settings, s["settings_store"], s["db"], s["activity"], s.get("audit"),
                                        s.get("snapshots"), s.get("notifications"), orchestrator,
                                        s.get("integrations"), getattr(orchestrator, "registry", None))
        # "I'm leaving": lock up, upkeep, the leaving list, alerts to the phone, a catch-up on return.
        from .services.leaving import Leaving
        s["leaving"] = Leaving(s["settings_store"], s["activity"], s.get("audit"), s.get("notifications"),
                               getattr(orchestrator, "registry", None), s.get("autonomy"), s["self_release"],
                               s.get("reliability"), s.get("research_watches"), s.get("web_push"))
        await s["leaving"].start()
        # Saved places for directions ("save home as …", then "directions home"), encrypted.
        from .services import directions as _directions
        from .services.saved_places import SavedPlaces
        s["saved_places"] = _directions.shared().saved = SavedPlaces(s["settings_store"])
        # 3D models from a sentence, built from simple shapes; STL, 3MF, OBJ and GLB files.
        from .services.models3d import Models3D
        s["models3d"] = Models3D(data_dir, getattr(orchestrator, "ask", None), s["activity"])
        # Word documents, spreadsheets, PDFs and text files, saved in the owner's documents folder.
        from .documents.writer import DocumentWriter
        s["document_writer"] = DocumentWriter(s["settings_store"], s["files"], s.get("documents"),
                                              getattr(orchestrator, "ask", None), data_dir, s["activity"],
                                              getattr(self.settings, "OWNER_NAME", ""))
        # Getting to know the owner: the questions, what each answer sets up, and their teams' scores.
        from .services.sports import Sports
        s["sports"] = Sports(s["settings_store"], data_dir, s.get("notifications"))
        await s["sports"].start()
        from .services.about_you import AboutYou
        s["about_you"] = AboutYou(s["settings_store"], getattr(orchestrator, "ask", None), s["activity"], s.get("audit"), s,
                                  online=lambda: orchestrator is not None and orchestrator._provider_order()[:1] == ["anthropic"])
        # Calendars linked by their private iCal address (Google, Outlook, iCloud), read every 30 minutes.
        from .services.calendar_files import CalendarFeeds
        s["calendar_feeds"] = CalendarFeeds(s["calendar"], s["settings_store"], s.get("audit"))
        await s["calendar_feeds"].start()
        # Speaking up unasked: an important email, a meeting about to start (services/announcer.py).
        from .services.announcer import Announcer
        s["announcer"] = Announcer(s, s["settings_store"], s["attention"])
        s["announcer"].start()
        # Proactive mode (3.0): an OK it's waiting for, homework due tomorrow, the PC running out of space.
        from .services.needs_you import NeedsYou
        s["needs_you"] = NeedsYou(s, s["settings_store"], s["announcer"])
        import os as _os
        if "PYTEST_CURRENT_TEST" not in _os.environ:
            s["needs_you"].watch()
        # Restarting the PC once a night, and starting asleep again if it was asleep (services/night_restart.py).
        import os as _os
        from datetime import datetime as _datetime

        from .services.night_restart import NightRestart
        from .systemmon import control as _control
        on_this_pc = _os.name == "nt" and "PYTEST_CURRENT_TEST" not in _os.environ

        def _booted():
            try:
                import psutil

                return _datetime.fromtimestamp(psutil.boot_time())
            except Exception:
                return None

        from .intelligence.awareness import idle_seconds as _idle_seconds
        s["night_restart"] = NightRestart(
            s["settings_store"], activity=s["activity"], audit=s.get("audit"), permissions=s.get("permissions"),
            presence=s.get("presence"), tasks=s.get("tasks"),
            restart=_control.restart_signed_in if on_this_pc else None, idle=_idle_seconds,
            signs_in=_control.signs_back_in if on_this_pc else None, booted=_booted)
        s["night_restart"].start()
        # 3.0 (87): the phone's notifications popping up on the JARVIS screen (services/phone_alerts.py), off
        # until the owner turns it on; the notification reader's own permission still rules.
        from .services.phone_alerts import PhoneAlerts
        s["phone_alerts"] = PhoneAlerts(s["settings_store"], s.get("desktop_notifications"))
        if "PYTEST_CURRENT_TEST" not in _os.environ:
            await s["phone_alerts"].start()
        # A downloaded copy updating itself (services/jarvis_update.py): told once when a new version is out,
        # "update JARVIS" installs it. What the last update did is said once, now.
        from .config import ROOT as _jarvis_root
        from .services.jarvis_update import JarvisUpdate
        s["jarvis_update"] = JarvisUpdate(_jarvis_root, s["settings_store"], notifications=s.get("notifications"),
                                          audit=s.get("audit"))
        try:
            await s["jarvis_update"].after_start()
        except Exception:
            logger.exception("couldn't read what the last update did")
        if "PYTEST_CURRENT_TEST" not in _os.environ:
            s["jarvis_update"].start()
        # 3.0 (the owner's list 71-80): dictation, clips, the alarm and goodnight, GitHub, backups, holidays, the week.
        from .services.dictation import Dictation
        from .services.folder_backups import FolderBackups
        from .services.game_clips import GameClips
        from .services.github_watch import GitHubWatch
        from .services.goodnight import Goodnight
        from .services.holidays import Holidays
        from .services.wake_routine import WakeRoutine
        from .services.weekly_report import WeeklyReport

        s["dictation"] = Dictation(s.get("apps_ui"), s.get("awareness"))
        s["game_clips"] = GameClips() if on_this_pc else None
        s["wake_routine"] = WakeRoutine(s["settings_store"], s)
        s["goodnight"] = Goodnight(s, power=_control.power if on_this_pc else None)
        s["github_watch"] = GitHubWatch(s["settings_store"], s.get("notifications"),
                                        token_file=Path(self.settings.DATA_DIR) / "vault" / "github-watch.token")
        s["folder_backups"] = FolderBackups(s["settings_store"], s.get("notifications"))
        from .services.downloads_tidy import DownloadsTidy             # 3.0 (88): Downloads sorted by type weekly
        s["downloads_tidy"] = DownloadsTidy(s["settings_store"], s.get("notifications"), s.get("audit"),
                                            keep=Path(self.settings.DATA_DIR) / "downloads-tidy-last.json")
        from .services.screen_recorder import ScreenRecorder              # 3.0 (84): "record my screen"
        from .services.smart_plugs import SmartPlugs                      # Smart Life / Tuya plugs (Aoycocr ...)
        s["smart_plugs"] = SmartPlugs(s["settings_store"], s.get("audit"), permissions=s.get("permissions"),
                                      notifications=s.get("notifications"))
        if s.get("leaving") is not None:
            s["leaving"].smart_plugs = s["smart_plugs"]           # "turn off the lamp when I leave"
        s["screen_recorder"] = ScreenRecorder(audit=s.get("audit")) if _os.name == "nt" else None
        s["holidays"] = Holidays(s["settings_store"])
        s["weekly_report"] = WeeklyReport(s["db"], s["settings_store"], s.get("notifications"))
        if "PYTEST_CURRENT_TEST" not in _os.environ:
            for _loop in ("wake_routine", "github_watch", "folder_backups", "weekly_report", "downloads_tidy",
                          "smart_plugs"):
                s[_loop].start()
        try:
            await s["spending"].refresh()
        except Exception:
            logger.debug("couldn't add up this month's AI spending", exc_info=True)
        # A problem report to send to whoever helps (services/problem_report.py): no chats, keys or personal details.
        from .services.problem_report import ProblemReport
        from .services.self_release import _private_terms
        s["problem_report"] = ProblemReport(
            _jarvis_root, self.settings, lambda name: self.boot_log if name == "boot_log" else self.get(name),
            owner=getattr(self.settings, "OWNER_NAME", ""), extra_private=[t[1] for t in _private_terms()])
        # The recovery code (security/vault.py): said plainly when this Windows account can't open the data key
        # (a reset), and asked for once when there isn't one yet -- on a new install, that's at setup.
        try:
            await self._recovery_notice()
        except Exception:
            logger.exception("couldn't check the recovery code")
        if s.get("presence") is not None:
            asyncio.create_task(s["presence"].resume(), name="presence-resume")
        from .integrations.assistant_mail import AssistantMail
        s["assistant_mail"] = AssistantMail(data_dir, s["db"], s["settings_store"], s.get("orchestrator"),
                                            s.get("notifications"), s["activity"], s.get("audit"))

        # Local models the owner chose by saying so ("use X for coding").
        ollama = getattr(s.get("orchestrator"), "providers", {}).get("ollama")
        if ollama is not None and hasattr(ollama, "set_override"):
            for purpose, model in (await s["settings_store"].get("local_routing", {}) or {}).items():
                ollama.set_override(purpose, model)

        for name in ("screen_watch", "pictures", "assistant_mail"):
            try:
                await s[name].boot()
            except Exception:
                logger.exception("could not resume %s", name)
        await s["doctor"].start()
        try:
            await s["brain"].ensure_rhythm()        # the morning brief, evening wrap-up, weekly review
        except Exception:
            logger.exception("brain rhythm not scheduled")

        # Held notifications go out when the owner is free again; the graph
        # fills in from what JARVIS already keeps, a little after boot.
        async def release_loop() -> None:
            while True:
                await asyncio.sleep(30)
                try:
                    await s["notifications"].release_held()
                except Exception:
                    logger.debug("releasing held notifications failed", exc_info=True)

        self._assist_tasks = [asyncio.create_task(release_loop(), name="notifications-release")]

        async def build_graph() -> None:
            await asyncio.sleep(180)
            try:
                await s["graph"].rebuild(use_model=True, limit_model_calls=25)
            except Exception:
                logger.exception("knowledge graph build failed")

        self._assist_tasks.append(asyncio.create_task(build_graph(), name="graph-build"))

        # Study mode (2.5): on as JARVIS closed, it goes on from where its timer is.
        from .services.study import Study
        s["study"] = Study(s)
        s["study"].watch()

        # Earlier days (3.0): each day that's over is written up at the next quiet moment.
        from .services.days import Days
        s["days"] = Days(s["db"], s["settings_store"], s.get("memory"), s.get("orchestrator"))
        s["days"].fileops = s.get("fileops")      # where the things worked on are, for "pick up where I left off"
        if "PYTEST_CURRENT_TEST" not in _os.environ:
            s["days"].watch()

        # Routines (3.0): "set up for homework" runs the steps the owner saved for it.
        from .services.chains import Chains
        s["chains"] = Chains(s)

        # Sets of widgets that come up by themselves at a time of day; and what 2.4.0's JARVIS.exe left on the PC.
        from .services.wake_up import tidy_240
        from .services.widgets import mood_loop
        if "PYTEST_CURRENT_TEST" not in _os.environ:
            self._assist_tasks.append(asyncio.create_task(asyncio.to_thread(tidy_240), name="tidy-240"))
            self._assist_tasks.append(asyncio.create_task(mood_loop(s["widgets"], s["settings_store"]), name="widget-moods"))
            # Christmas mode on from before there was a Santa tracker: it goes up (services/christmas.py).
            from .services import christmas as _christmas
            self._assist_tasks.append(asyncio.create_task(_christmas.santa_at_start(
                {"widgets": s["widgets"], "settings_store": s["settings_store"]}), name="santa-tracker"))

        # Gaming mode (3.0): starting or leaving it lets go of the graphics card or takes it back.
        try:
            from .core.events import Events as _Events, bus as _mode_bus
            _mode_bus.subscribe(_Events.MODE_CHANGED, s["gaming_mode"].on_mode)
        except Exception:
            logger.exception("gaming mode couldn't follow mode changes")

        # Focus mode (3.0): it watches what is in front (for nudges) and ends if focus mode is switched off.
        try:
            from .core.events import Events as _Events, bus as _focus_bus
            _focus_bus.subscribe("awareness.focus", s["focus_guard"].on_window)
            _focus_bus.subscribe("awareness.title", s["focus_guard"].on_window)
            _focus_bus.subscribe(_Events.MODE_CHANGED, s["focus_guard"].on_mode)
        except Exception:
            logger.exception("focus mode couldn't follow the window in front")

        # Calls and texts (3.0): if the owner turned them on, new texts are checked every minute.
        if s.get("phone_line") is not None and "PYTEST_CURRENT_TEST" not in _os.environ:
            try:
                if s["phone_line"].status()["on"]:
                    s["phone_line"].start()
            except Exception:
                logger.exception("calls and texts didn't start")

        # Emails and texts the owner scheduled: each goes at its time (services/scheduled_messages.py).
        if "PYTEST_CURRENT_TEST" not in _os.environ:
            self._assist_tasks.append(asyncio.create_task(s["scheduled_messages"].loop(), name="scheduled-messages"))

        # Each night: do the everyday phrases still reach their commands (services/self_check.py)?
        from .services import self_check
        if s.get("orchestrator") is not None and "PYTEST_CURRENT_TEST" not in _os.environ:
            self._assist_tasks.append(asyncio.create_task(
                self_check.loop(s["orchestrator"].registry, s["db"]), name="self-check"))

        # Publishing its own updates from this copy: the starting point for carrying changes over
        # to the public copy is how the code is now, taken once (a copy of the code, kept in data/).
        async def release_baseline() -> None:
            await asyncio.sleep(90)
            try:
                await s["self_release"].ensure_baseline()
            except Exception:
                logger.exception("self-release starting point failed")

        self._assist_tasks.append(asyncio.create_task(release_baseline(), name="self-release-baseline"))

        # Memory stays tidy by itself, losing nothing: short-term entries that
        # have expired, and exact repeats (the same words, same category) kept
        # once. Anything that needs judging -- never-recalled entries -- is
        # still only removed when the owner says so ("clean up my memory").
        async def tidy_memory() -> None:
            await asyncio.sleep(600)
            while True:
                try:
                    manager = s.get("memory2")
                    if manager is not None:
                        removed = await manager.cleanup(expired=True, duplicates=True, unused=False)
                        if removed.get("total"):
                            logger.info("memory tidy: %d expired, %d repeated entries removed",
                                        removed["expired"], removed["duplicates"])
                except Exception:
                    logger.debug("memory tidy failed", exc_info=True)
                await asyncio.sleep(24 * 3600)

        self._assist_tasks.append(asyncio.create_task(tidy_memory(), name="memory-tidy"))
        self._step("assist", "ASSISTANT LAYER", "online",
                   "app control " + ("ready" if s["apps_ui"] else "unavailable")
                   + f", screen watching {'on' if await s['screen_watch'].is_on() else 'off'}")

    async def _crash_notice(self) -> None:
        """Said once at start when the last run didn't stop cleanly (services/crash_recovery.py)."""
        crash = self.services.get("crash_recovery")
        if crash is None:
            return
        await crash.start()
        notice = crash.notice()
        notes = self.services.get("notifications")
        if notice and notes is not None:
            try:
                await notes.create(notice["title"], notice["body"], priority="high", source="jarvis")
            except Exception:
                logger.exception("couldn't say JARVIS restarted")

    async def stop(self) -> None:
        if not self.started:
            return
        logger.info("shutting down...")
        if self.get("crash_recovery") is not None:
            self.get("crash_recovery").clean_stop()          # a clean stop: nothing to tell next time
        bus.publish(Events.SHUTDOWN, {"at": now_iso()}, source="system")
        from .services import stage_board

        await stage_board.saved()

        for task in getattr(self, "_assist_tasks", []):
            task.cancel()
        for name, how in (("screen_watch", "stop"), ("pictures", "halt"), ("doctor", "stop"),
                          ("own_browser", "close"), ("assistant_mail", "stop"), ("study", "close"), ("days", "close"), ("needs_you", "close"),
                          ("chains", "close"), ("online", "close"),
                          ("shopping", "close"), ("phone_line", "close"), ("weather_alerts", "stop"),
                          ("dj", "stop_watching"), ("offline", "stop"), ("price_watch", "stop"),
                          ("device_batteries", "stop"), ("habit_nudges", "stop")):
            service = self.get(name)
            if service is not None:
                try:
                    await getattr(service, how)()
                except Exception:
                    logger.exception("error stopping %s", name)

        if self.get("announcer") is not None:
            self.get("announcer").stop()
        if self.get("night_restart") is not None:
            await self.get("night_restart").stop()
        if self.get("phone_alerts") is not None:
            await self.get("phone_alerts").stop()
        if self.get("downloads_tidy") is not None:
            await self.get("downloads_tidy").stop()
        if self.get("smart_plugs") is not None:
            await self.get("smart_plugs").stop()
        if self.get("screen_recorder") is not None and self.get("screen_recorder").recording():
            try:
                await self.get("screen_recorder").stop()                   # the clip so far is saved
            except Exception:
                logger.exception("error stopping the screen recording")
        if self.get("jarvis_update") is not None:
            await self.get("jarvis_update").stop()
        if self.get("calendar_feeds") is not None:
            await self.get("calendar_feeds").stop()
        desktop = self.get("desktop_notifications")
        if desktop is not None:
            try:
                await desktop.stop()
            except Exception:
                logger.exception("error stopping the notification watcher")

        mcp = self.get("mcp")
        if mcp is not None:
            try:
                await mcp.stop()
            except Exception:
                logger.exception("error stopping MCP plug-ins")

        discord_bridge = self.get("discord")
        if discord_bridge is not None:
            try:
                await discord_bridge.stop()
            except Exception:
                logger.exception("error stopping the Discord bot")

        hotword = self.get("hotword")
        if hotword is not None:
            starting = getattr(self, "_wake_task", None)
            if starting is not None and not starting.done():
                starting.cancel()
            try:
                await hotword.shutdown()
            except Exception:
                logger.exception("error stopping the wake word detector")

        confirmations = self.get("confirmations")
        if confirmations:
            confirmations.cancel_all()

        for name in ("wake_up", "leaving", "about_you", "sports", "overnight", "shutdown_watch", "vocabulary", "reach_out", "mail_watch", "clash_watch", "download_watch", "permission_expiry",
                     "reliability", "twin", "proactive", "gaming", "watchers", "awareness",
                     "health", "calendar", "metrics", "automations", "scheduler"):
            service = self.get(name)
            if service is not None:
                try:
                    await service.stop()
                except Exception:
                    logger.exception("error stopping %s", name)

        tasks = self.get("tasks")
        if tasks is not None:
            await tasks.stop(grace=8.0)

        await hub.close_all()
        hub.stop()
        await bus.drain(timeout=3.0)

        for name in ("orchestrator", "web", "weather", "integrations", "quickfacts"):
            service = self.get(name)
            if service is not None:
                try:
                    await service.close()
                except Exception:
                    logger.exception("error closing %s", name)

        db = self.get("db")
        if db is not None:
            await db.close()

        self.started = False
        logger.info("shutdown complete")

    # ==================================================================
    async def status(self) -> Dict[str, Any]:
        health = self.get("health")
        report = health.last() if health else {"checks": {}, "overall": "unknown"}
        tasks = self.get("tasks")
        orchestrator = self.get("orchestrator")
        presence = self.get("presence")

        return {
            "online": self.started,
            "state": orchestrator.state if orchestrator else "offline",
            "presence": await presence.status() if presence else {},
            "health": report,
            "tasks": await tasks.stats() if tasks else {},
            "boot": self.boot_log,
            "clients": hub.client_count,
            "version": __version__,
            "instance_id": self.instance_id,
        }


container = Container()

def _addon_builder(settings, services):
    """The self-upgrade builder (67): Claude Code found the same way projects find it, looked up each time."""
    from .ai.tools.assist_phrases import assist_said
    from .core.events import bus
    from .services.addon_builder import AddonBuilder

    def find():
        from .autonomy import claude_code
        return claude_code.find_claude()

    async def said(words):
        registry = services.get("tool_registry") or services.get("registry")
        context = getattr(registry, "context", None) if registry is not None else None
        return await assist_said(words, context if context is not None else services)

    return AddonBuilder(Path(settings.DATA_DIR), services.get("plugins"), said=said,
                        notifications=services.get("notifications"), audit=services.get("audit"),
                        publish=lambda kind, data: bus.publish(kind, data, source="addons"), find_claude=find)
