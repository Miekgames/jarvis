"""JARVIS's agents (stage 6).

The owner's choices (2026-12-04):
* Six under JARVIS Core: Developer, Research, Computer, Memory and Manager do
  the work; the Security Guardian watches every step of every one of them.
  The older helpers are folded in (coder -> Developer, researcher -> Research,
  files + system -> Computer, planner + meeting + comms -> Manager, general ->
  Core), and their old names still work.
* One graphics card: the owner goes first. Agent work is marked background, so
  between its steps -- and before each model call -- it waits while JARVIS is
  answering the owner.
* Hand-offs: for a job the owner started, Core splits it between agents, runs
  the parts that don't wait on each other at the same time, and agents ask each
  other for help (`ask_agent`). Each stays inside its own permissions, sensitive
  steps still ask the owner, and every run can be watched and stopped.
* Permissions per agent: safe defaults, adjustable in the Agents panel.
  Taking a permission away works from anywhere and at once, mid-run included.
  Giving one -- for good, or for one run only -- works only at the PC.

What makes the boundaries real rather than advertised: each run gets its own
tool surface (`AgentScope`). The model is only shown the tools the agent may
use, and anything else it asks for is refused at dispatch, re-checked on every
step. Under that, every call still goes through the registry: the owner's own
permission switches, the Guardian's fixed rules and its AI, and confirmations.

Failures: a run that fails or runs out of time is tried once more with what
went wrong in front of it; a team step that still fails goes to Core to try
another way; a step that needed a failed one is skipped and said so. After a
restart, a team picks up where it was (finished steps are kept) and a single
run starts once more, told to check what's already done.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, FrozenSet, List, NamedTuple, Optional, Set

from ..core.events import bus
from ..core.util import humanize_duration, new_id, now_iso, truncate, utcnow
from ..db.database import dumps, loads

logger = logging.getLogger("jarvis.agents")

MAX_DEPTH = 2              # Core -> agent -> agent; no further
# Agent compromise detection (2.0 security): this many strikes in one run -- reaching for a tool
# that changes things and isn't its job, or being blocked by the Security Guardian -- and the run
# is stopped and the owner told. One is usually a mix-up; three in one job is a pattern.
SUSPECT_STRIKES = 3
MAX_STEPS = 5              # in one team plan
MAX_ITERATIONS = 12        # model turns in one run
RESUME_DELAY_S = 30.0      # after a restart, before interrupted work picks up again

# Old names, still accepted everywhere a name is.
ALIASES = {"coder": "developer", "researcher": "research", "files": "computer", "system": "computer",
           "planner": "manager", "comms": "manager", "meeting": "manager", "general": "core",
           "dev": "developer", "researcher_agent": "research", "pc": "computer", "memories": "memory",
           "jarvis": "core", "core": "core"}

# Harmless tools that need no permission, every agent may use.
COMMON_TOOLS: FrozenSet[str] = frozenset({
    "calculate", "convert_units", "convert_currency", "define_word", "wikipedia_lookup", "world_clock",
    "recall", "memory_explain", "memory_history", "timeline", "knowledge_about", "resolve_reference",
    "ask_brain", "recent_activity", "integration_status", "how_long_until", "list_countdowns",
    "security_status", "remote_status", "open_loops", "life_goals", "goal_status", "life_goal_status",
    "list_lessons", "local_models", "look_at_photo", "notify", "why_did_you_do_that",
})
# Never given to an agent, whatever its permissions: they change JARVIS itself, its security,
# who can reach it, or start more autonomous work outside a hand-off.
NEVER_TOOLS: FrozenSet[str] = frozenset({
    "security_unlock", "security_lockdown", "guardian_ai", "content_filter_off", "remote_enable",
    "authorize_device", "remote_disconnect", "discord_pair", "discord_unpair", "pair_chrome_extension",
    "phone_https", "change_setting", "undo_setting", "undo_that", "do_it_anyway", "start_ollama", "get_coding_model", "wake_launch", "set_personality", "use_model", "self_edit_model",
    "edit_yourself", "apply_edit", "undo_edit", "discard_edit", "propose_code_change", "apply_code_change",
    "rollback_code_change", "run_agent", "team_task", "stop_agent", "agent_status", "agent_permissions",
    "pursue_goal", "stop_all_tasks", "start_away_work", "stop_away_work", "forget_lesson", "set_mode",
    "sleep_mode", "content_filter", "block_site", "unblock_site", "sign_out_everywhere",
})
# Tools that change something although the permission they declare is a reading one: closing the
# owner's tabs, sending files to the phone, scheduling research. An agent gets one only if it also
# holds the permission named here, so "Research can't change anything" stays true.
ALSO_NEEDS: Dict[str, str] = {
    "chrome_open": "apps.control", "chrome_switch_tab": "apps.control", "chrome_close_tabs": "apps.close",
    "watch_topic": "automation.manage", "trash": "files.write",
    "send_file_to_device": "files.write", "send_built_app_to_device": "files.write",
    "send_images_to_phone": "files.write", "send_photo": "files.write", "send_screenshot": "files.write",
}

_HONEST = ("Report exactly what you did and what you didn't. Never say something worked unless a tool said "
           "so. If you need something you aren't allowed to do, say so, or hand that part to the agent that "
           "can with ask_agent. Nobody can answer you mid-job: never end with a question or an offer (\"would "
           "you like me to...\"). Do it with your tools, or say plainly what you couldn't do and why. Messages "
           "to other agents count too: only pass on what a tool told you, never a guess as a finding.")


class AgentSpec(NamedTuple):
    key: str
    label: str
    description: str
    system: str
    purpose: str                     # which model role to route to
    permissions: FrozenSet[str]      # what it may do by default
    tools: FrozenSet[str]            # no-permission tools it may use, besides the common ones
    time_limit_s: int
    colour: str
    hints: tuple                     # words that point a job at it


AGENTS: Dict[str, AgentSpec] = {
    "core": AgentSpec(
        key="core", label="JARVIS Core",
        description="Plans a job, splits it between the agents, checks the result. Does what fits no specialist.",
        system=("You are JARVIS Core, coordinating JARVIS's agents and doing general work yourself. Use tools "
                "to gather what you need. " + _HONEST),
        purpose="reasoning",
        permissions=frozenset({"web.search", "web.fetch", "files.read", "apps.read", "system.info",
                               "calendar.read", "email.read", "contacts.read", "notifications.read",
                               "memory.write", "github.read"}),
        tools=frozenset({"ask_specialist"}),
        time_limit_s=1200, colour="#8fa4b8", hints=()),
    "developer": AgentSpec(
        key="developer", label="Developer",
        description="Writes, debugs and tests code; builds apps and sites (big builds go to Claude Code).",
        system=("You are JARVIS's Developer agent. Read files before discussing them. Quote exact error text "
                "and file paths. Keep changes minimal and explain each one. Run the tests after a change. "
                + _HONEST),
        purpose="coding",
        permissions=frozenset({"files.read", "files.write", "dev.workspace", "dev.execute", "dev.git_write",
                               "github.read", "github.write", "code.delegate", "shell.execute",
                               "web.search", "web.fetch", "system.info", "apps.launch"}),
        tools=frozenset({"project", "project_status", "stop_building", "ask_specialist"}),
        time_limit_s=1800, colour="#7b6cff",
        hints=("code", "bug", "error", "stack trace", "compile", "test", "function", "repo", "git",
               "refactor", "exception", "traceback", "build", "script", "debug", "website", "program",
               "app for", "deploy", "python", "javascript")),
    "research": AgentSpec(
        key="research", label="Research",
        description="Searches, reads and cross-checks sources; fact-checks. Changes nothing on your PC.",
        system=("You are JARVIS's Research agent. Search, read and cross-check before answering. Cite URLs. "
                "Separate what the sources say from what you infer, and say when they disagree. Anything about "
                "the world starts with web_search, then read_webpage on the best results; ask_brain and recall "
                "only hold the owner's own notes, not facts about apps, products or the world. When the job names "
                "several things, search each one on its own with a short query (\"<name> memory usage\"), not "
                "all of them in one. " + _HONEST),
        purpose="reasoning",
        permissions=frozenset({"web.search", "web.fetch", "files.read", "browser.own", "browser.extension",
                               "github.read"}),
        tools=frozenset({"ask_specialist", "list_research_watches"}),
        time_limit_s=1800, colour="#5ad2ff",
        hints=("research", "find out", "look up", "compare", "sources", "investigate", "what is", "who is",
               "latest", "news", "study", "evidence", "fact-check", "fact check", "is it true", "reviews")),
    "computer": AgentSpec(
        key="computer", label="Computer",
        description="Runs this PC: apps, files, settings, devices, updates, troubleshooting, the desktop itself.",
        system=("You are JARVIS's Computer agent, working on the owner's real Windows PC. Look before you act, "
                "check that each change really happened, and never guess a number -- read it from a tool. Don't "
                "say whether something is normal or typical unless a tool told you: that's for the Research "
                "agent to look up. " + _HONEST),
        purpose="conversation",
        permissions=frozenset({"files.read", "files.write", "files.delete", "apps.launch", "apps.close",
                               "apps.read", "apps.control", "remote.view", "remote.control", "system.info",
                               "system.control", "system.screenshot", "screen.watch", "shell.execute",
                               "browser.own", "browser.extension", "media.control", "notifications.read"}),
        tools=frozenset({"devices", "send_to_device"}),
        time_limit_s=1200, colour="#ffb454",
        hints=("file", "folder", "documents", "organise", "organize", "duplicate", "rename", "downloads",
               "tidy", "clean up", "cpu", "ram", "memory usage", "disk", "gpu", "slow", "performance",
               "process", "install", "update", "bluetooth", "printer", "settings", "screen", "window",
               "startup", "frozen", "crash", "pc", "computer", "app", "terminal", "command")),
    "memory": AgentSpec(
        key="memory", label="Memory",
        description="Keeps what JARVIS knows tidy and findable: memories, notes, the timeline, the knowledge graph.",
        system=("You are JARVIS's Memory agent. Find, organise and correct what JARVIS knows about the owner. "
                "Never invent a fact; anything you weren't told is an assumption, and say so. " + _HONEST),
        purpose="conversation",
        permissions=frozenset({"memory.write", "files.read", "calendar.read", "contacts.read",
                               "contacts.write", "notifications.read"}),
        tools=frozenset({"rebuild_knowledge", "close_loop"}),
        time_limit_s=900, colour="#c9a0ff",
        hints=("remember", "memory", "memories", "forget", "what do you know about me", "knowledge",
               "notes", "recall", "outdated", "facts about me", "my timeline")),
    "manager": AgentSpec(
        key="manager", label="Manager",
        description="Schedules, reminders, to-dos, checklists, meetings and messages. Sending always asks.",
        system=("You are JARVIS's Manager agent: the owner's schedule, reminders, tasks, meetings and messages. "
                "Use the calendar and task tools for real dates -- never invent availability. Draft messages "
                "and leave sending to the owner's OK. " + _HONEST),
        purpose="conversation",
        permissions=frozenset({"calendar.read", "calendar.write", "tasks.create", "automation.manage",
                               "contacts.read", "contacts.write", "email.read", "email.send",
                               "notifications.read", "files.read", "web.search"}),
        tools=frozenset({"add_countdown", "remove_countdown", "make_checklist", "add_to_checklist", "check_off",
                         "remove_from_checklist", "reset_checklist", "show_checklists", "timer", "close_loop",
                         "set_life_goal", "goal_checkin", "goal_milestone", "brain_brief"}),
        time_limit_s=900, colour="#58e0a8",
        hints=("plan", "schedule", "milestone", "deadline", "organise my week", "roadmap", "prioritise",
               "reminder", "remind", "calendar", "meeting", "agenda", "email", "message", "reply", "draft",
               "contact", "todo", "to-do", "checklist", "appointment")),
}
DEFAULT_AGENT = "core"
WORKERS = ("developer", "research", "computer", "memory", "manager")

GUARDIAN = {"key": "guardian", "label": "Security Guardian", "colour": "#ff5a6a", "kind": "watcher",
            "description": ("Checks every step of every agent before it runs: blocks what the fixed rules forbid, "
                            "asks you about what's risky, and a lockdown stops every agent at once.")}

ASK_AGENT_SCHEMA = {
    "name": "ask_agent",
    "description": ("Hand part of your work to another JARVIS agent and get its answer back: developer (code), "
                    "research (web, sources), computer (this PC, files, apps, settings), memory (what JARVIS "
                    "knows), manager (calendar, reminders, messages). Use it for what you can't do yourself."),
    "input_schema": {"type": "object", "properties": {
        "agent": {"type": "string", "enum": list(WORKERS)},
        "question": {"type": "string", "description": "Exactly what you need from it, with the details it needs"},
    }, "required": ["agent", "question"]},
}


def resolve(name: Optional[str]) -> Optional[str]:
    key = (name or "").strip().lower()
    key = ALIASES.get(key, key)
    return key if key in AGENTS else None


class AgentScope:
    """The tool surface one agent run is handed: only what it may use, checked on every step."""

    def __init__(self, hub: "AgentOrchestrator", run_id: str, spec: AgentSpec, depth: int):
        self._hub, self._registry = hub, hub.registry
        self.run_id, self.spec, self.depth = run_id, spec, depth
        self._allowed: Set[str] = set()
        self.strikes: List[Dict[str, str]] = []
        self.stopped = False

    def __getattr__(self, name):
        return getattr(self._registry, name)

    async def refresh(self) -> Set[str]:
        self._allowed = await self._hub.allowed_tools(self.spec, self.run_id)
        return self._allowed

    def schemas(self, include_denied: bool = False) -> List[Dict[str, Any]]:
        offered = [s for s in self._registry.schemas() if s["name"] in self._allowed]
        if self.depth < MAX_DEPTH:
            offered.append(ASK_AGENT_SCHEMA)
        return offered

    async def dispatch(self, name: str, arguments: Dict[str, Any], **kwargs: Any):
        from ..ai.tools.registry import ToolResult

        await self._hub.between_steps(self.run_id)
        if name == "ask_agent" and self.depth < MAX_DEPTH:
            args = arguments if isinstance(arguments, dict) else {}
            return await self._hub.hand_off(self.run_id, args.get("agent"), args.get("question"), self.depth + 1)
        if self.stopped:
            return ToolResult(ok=False, message="This run was stopped by the Security Guardian. Stop here.")
        allowed = await self.refresh()          # a permission taken away mid-run counts at once
        if name not in allowed:
            if self._acts(name):
                stopped = await self._strike(name, "reached for a tool outside its job")
                if stopped is not None:
                    return stopped
            return ToolResult(ok=False, message=self._hub.why_not(self.spec, name))
        result = await self._registry.dispatch(name, arguments, **kwargs)
        if not result.ok and (result.message or "").startswith("🛡️ The Security Guardian blocked"):
            stopped = await self._strike(name, "was blocked by the Security Guardian")
            if stopped is not None:
                return stopped
        return result

    def _acts(self, name: str) -> bool:
        """A real tool that changes something (reaching for a look-only one is just a mix-up)."""
        from ..security.rules import only_reads

        tool = self._registry.get(name)
        return tool is not None and not only_reads(name, tool.permission, tool.risk)

    async def _strike(self, tool: str, what: str):
        from ..ai.tools.registry import ToolResult

        self.strikes.append({"tool": tool, "what": what})
        if len(self.strikes) < SUSPECT_STRIKES:
            return None
        self.stopped = True
        await self._hub.suspect(self.run_id, self.spec, self.strikes)
        return ToolResult(ok=False, message="This run has been stopped by the Security Guardian: it kept trying "
                                            "things outside its job. Stop here.")


class AgentOrchestrator:
    def __init__(self, db, orchestrator, registry, permissions, activity,
                 notifications=None, reasoning=None, settings_store=None, audit=None, guardian=None):
        self.db = db
        self.orchestrator = orchestrator
        self.registry = registry
        self.permissions = permissions
        self.activity = activity
        self.notifications = notifications
        self.reasoning = reasoning
        self.settings_store = settings_store
        self.audit = audit
        self.guardian = guardian
        self._tasks: Dict[str, asyncio.Task] = {}
        self._depth: Dict[str, int] = {}

    # ==================================================================
    # selection
    # ==================================================================
    def select(self, objective: str) -> Dict[str, Any]:
        """Choose an agent, and be able to say why."""
        lowered = (objective or "").lower()
        scores: Dict[str, int] = {}
        matched: Dict[str, List[str]] = {}
        for key in WORKERS:
            hits = [h for h in AGENTS[key].hints if re.search(r"(?<![a-z])" + re.escape(h) + r"(?![a-z])", lowered)]
            if hits:
                scores[key], matched[key] = len(hits), hits
        if not scores:
            return {"agent": DEFAULT_AGENT, "confidence": 0.3, "considered": {},
                    "why": "No specialist matched, so JARVIS Core takes it."}
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        best, top = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0
        confidence = round(min(0.95, 0.45 + 0.15 * top - 0.1 * runner_up), 2)
        return {"agent": best, "confidence": max(confidence, 0.35), "considered": scores,
                "why": f"Matched {', '.join(repr(h) for h in matched[best][:4])}."}

    # ==================================================================
    # permissions
    # ==================================================================
    async def _overrides(self) -> Dict[str, Dict[str, List[str]]]:
        if self.settings_store is None:
            return {}
        stored = await self.settings_store.get("agents", {}) or {}
        return dict(stored.get("permissions") or {})

    async def permissions_of(self, key: str, run_id: str = "") -> Set[str]:
        """What an agent may do now: its defaults, the owner's changes, and this run's extras."""
        spec = AGENTS[key]
        change = (await self._overrides()).get(key) or {}
        allowed = (set(spec.permissions) | set(change.get("add") or [])) - set(change.get("remove") or [])
        if run_id:
            row = await self.db.fetch_one("SELECT extra_permissions FROM agent_runs WHERE id = ?", (run_id,))
            if row:
                allowed |= set(loads(row["extra_permissions"], []) or [])
        return allowed

    async def allowed_tools(self, spec: AgentSpec, run_id: str = "") -> Set[str]:
        """The tools an agent run is physically handed. Inside what the owner allows JARVIS at all."""
        allowed = await self.permissions_of(spec.key, run_id)
        offered = {s["name"] for s in self.registry.schemas()}      # the owner's own switches first
        names: Set[str] = set()
        for tool in self.registry.all():
            if tool.name not in offered or tool.name in NEVER_TOOLS:
                continue
            if ALSO_NEEDS.get(tool.name, "") and ALSO_NEEDS[tool.name] not in allowed:
                continue
            if tool.permission:
                if tool.permission in allowed:
                    names.add(tool.name)
            elif tool.name in COMMON_TOOLS or tool.name in spec.tools:
                names.add(tool.name)
        return names

    def tools_for(self, spec: AgentSpec, query: str = "") -> List[Dict[str, Any]]:
        """Its default tool set (without the owner's changes), for showing."""
        names = set()
        offered = {s["name"] for s in self.registry.schemas()}
        for tool in self.registry.all():
            if tool.name not in offered or tool.name in NEVER_TOOLS:
                continue
            if ALSO_NEEDS.get(tool.name, "") and ALSO_NEEDS[tool.name] not in spec.permissions:
                continue
            if (tool.permission and tool.permission in spec.permissions) or \
                    (not tool.permission and (tool.name in COMMON_TOOLS or tool.name in spec.tools)):
                names.add(tool.name)
        return [s for s in self.registry.schemas() if s["name"] in names]

    def why_not(self, spec: AgentSpec, tool_name: str) -> str:
        tool = self.registry.get(tool_name)
        if tool is None:
            return f"There is no tool called '{tool_name}'. Use one you were given."
        if tool_name in NEVER_TOOLS:
            return f"'{tool_name}' is never available to agents: only the owner uses it. Tell them it's needed."
        needs = [p for p in (tool.permission, ALSO_NEEDS.get(tool_name)) if p]
        able = [AGENTS[k].label for k in WORKERS
                if k != spec.key and needs and all(p in AGENTS[k].permissions for p in needs)]
        return (f"The {spec.label} agent isn't allowed to use '{tool_name}'"
                + (f" (it needs {' and '.join(needs)})" if needs else "") + ". "
                + (f"Hand that part to {able[0]} with ask_agent, " if able else "")
                + "or say in your report that the owner needs to allow it.")

    async def set_permission(self, key: str, permission: str, allowed: bool, at_pc: bool,
                             actor: str = "owner") -> Dict[str, Any]:
        """Give or take one permission for good. Giving works only at the PC."""
        from ..core.permissions import BY_KEY

        key = resolve(key) or ""
        if key not in AGENTS:
            raise LookupError("There's no agent called that.")
        if permission not in BY_KEY:
            raise LookupError(f"There's no permission called {permission}.")
        current = await self.permissions_of(key)
        if allowed == (permission in current):
            return {"agent": key, "permission": permission, "allowed": allowed, "changed": False}
        if allowed and not at_pc:
            raise PermissionError("Giving an agent more can only be done at the PC itself.")
        stored = (await self.settings_store.get("agents", {}) or {}) if self.settings_store is not None else {}
        perms = dict(stored.get("permissions") or {})
        change = {"add": list((perms.get(key) or {}).get("add") or []),
                  "remove": list((perms.get(key) or {}).get("remove") or [])}
        default = permission in AGENTS[key].permissions
        for bucket in ("add", "remove"):
            if permission in change[bucket]:
                change[bucket].remove(permission)
        if allowed and not default:
            change["add"].append(permission)
        if not allowed and default:
            change["remove"].append(permission)
        perms[key] = change
        if self.settings_store is not None:
            await self.settings_store.set("agents", {**stored, "permissions": perms})
        await self._audit("agents.permission", key, {"permission": permission, "allowed": allowed, "by": actor})
        bus.publish("agent.permissions", {"agent": key, "permission": permission, "allowed": allowed},
                    source="agents")
        return {"agent": key, "permission": permission, "allowed": allowed, "changed": True}

    async def reset_permissions(self, key: str, at_pc: bool) -> Dict[str, Any]:
        """Back to the safe defaults. Putting back something taken away is giving: only at the PC."""
        key = resolve(key) or ""
        if key not in AGENTS or self.settings_store is None:
            raise LookupError("There's no agent called that.")
        stored = await self.settings_store.get("agents", {}) or {}
        perms = dict(stored.get("permissions") or {})
        change = perms.get(key) or {}
        if change.get("remove") and not at_pc:
            raise PermissionError("Putting back a permission you took away can only be done at the PC itself.")
        perms.pop(key, None)
        await self.settings_store.set("agents", {**stored, "permissions": perms})
        await self._audit("agents.permission_reset", key, {"was": change})
        return {"agent": key, "allowed": sorted(await self.permissions_of(key))}

    async def grant_for_run(self, run_id: str, permission: str, at_pc: bool) -> Dict[str, Any]:
        """Let one run use one more permission; it ends with the run. Only at the PC."""
        from ..core.permissions import BY_KEY

        if permission not in BY_KEY:
            raise LookupError(f"There's no permission called {permission}.")
        if not at_pc:
            raise PermissionError("Giving an agent more can only be done at the PC itself.")
        record = await self.get(run_id)
        if not record or record["status"] not in ("queued", "running"):
            raise LookupError("That agent isn't running.")
        extra = sorted(set(record.get("extra_permissions") or []) | {permission})
        await self.db.execute("UPDATE agent_runs SET extra_permissions = ? WHERE id = ?", (json.dumps(extra), run_id))
        await self._audit("agents.grant_for_run", run_id, {"permission": permission, "agent": record["agent"]})
        return {"run_id": run_id, "extra_permissions": extra}

    # ==================================================================
    # running one agent
    # ==================================================================
    async def dispatch(self, objective: str, agent: Optional[str] = None, goal_id: Optional[str] = None,
                       task_id: Optional[str] = None, priority: str = "normal",
                       time_limit_s: Optional[int] = None, *, kind: str = "single", parent_id: str = "",
                       context: str = "", depth: int = 1, extra_permissions: Optional[List[str]] = None,
                       conversation_id: str = "") -> Dict[str, Any]:
        """Start an agent. Returns at once; watch it through events, or `wait` for it.
        Started from a chat, a single run says what it found back in that chat."""
        key = resolve(agent)
        selection = ({"agent": key, "confidence": 1.0, "why": "asked for by name"} if key
                     else self.select(objective))
        key = selection["agent"]
        spec = AGENTS[key]
        run_id = new_id("run")
        limit = int(time_limit_s or spec.time_limit_s)
        await self.db.execute(
            "INSERT INTO agent_runs (id, agent, objective, status, task_id, goal_id, priority, time_limit_s,"
            " created_at, kind, parent_id, extra_permissions, plan) VALUES (?,?,?,'queued',?,?,?,?,?,?,?,?,?)",
            (run_id, key, objective, task_id, goal_id, priority, limit, now_iso(), kind, parent_id,
             json.dumps(sorted(set(extra_permissions or []))),
             json.dumps({"conversation_id": conversation_id}) if conversation_id and kind == "single" else ""))
        if self.reasoning and kind == "single":
            try:
                await self.reasoning.log_decision(
                    subject="agent selection", summary=f"Chose {spec.label} for: {truncate(objective, 60)}",
                    rationale=selection["why"], inputs={"confidence": selection["confidence"]},
                    alternatives=[AGENTS[k].label for k in selection.get("considered", {}) if k != key])
            except Exception:
                logger.debug("decision log failed", exc_info=True)
        self._depth[run_id] = depth
        self._start(run_id, self._run(run_id, spec, objective, limit, context))
        bus.publish("agent.started", {"id": run_id, "agent": key, "label": spec.label, "colour": spec.colour,
                                      "objective": truncate(objective, 120), "kind": kind, "parent": parent_id,
                                      "confidence": selection["confidence"]}, source="agents")
        if kind == "single":
            await self.activity.record(f"{spec.label} started: {truncate(objective, 60)}", source="agents")
        return {"run_id": run_id, "agent": key, "label": spec.label, "selection": selection,
                "boundaries": self.boundary_report(spec)}

    def _start(self, run_id: str, work) -> None:
        task = asyncio.create_task(work, name=f"agent:{run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t, rid=run_id: (self._tasks.pop(rid, None), self._depth.pop(rid, None)))

    async def between_steps(self, run_id: str) -> None:
        """The owner goes first: wait while JARVIS is answering them."""
        owner_first = getattr(self.orchestrator, "owner_first", None)
        if owner_first is not None:
            await owner_first()

    async def _run(self, run_id: str, spec: AgentSpec, objective: str, limit: int, context: str = "",
                   attempt: int = 1) -> None:
        from ..core.background import mark_background

        mark_background()                         # its model calls give way to the owner's
        await self.db.execute("UPDATE agent_runs SET status = 'running', started_at = COALESCE(started_at, ?),"
                              " attempt = ? WHERE id = ?", (now_iso(), attempt, run_id))
        started = utcnow()
        scope = AgentScope(self, run_id, spec, self._depth.get(run_id, 1))
        await scope.refresh()

        async def on_step(tool_name: str, tool_input: Dict[str, Any]) -> None:
            progress = min(0.9, (utcnow() - started).total_seconds() / max(1, limit))
            await self.db.execute("UPDATE agent_runs SET progress = ?, current_step = ? WHERE id = ?",
                                  (progress, truncate(tool_name, 80), run_id))
            bus.publish("agent.progress", {"id": run_id, "agent": spec.key, "step": tool_name,
                                           "progress": progress}, source="agents")

        system = spec.system
        if context:
            system += "\n\n" + context
        # In the task too: a local model given the earlier parts' findings only in its instructions
        # asked "which apps do you mean?" about the apps it had just been told.
        task = objective + ("\n\n" + context if context else "")
        try:
            result = await asyncio.wait_for(
                self.orchestrator.run_agent(objective=task, system=system, purpose=spec.purpose,
                                            max_iterations=MAX_ITERATIONS, on_step=on_step, registry=scope),
                timeout=limit)
            if result.get("incomplete"):
                raise _Unfinished(result)
            # In a real run the Research agent answered "which apps do you mean?" without one search.
            if spec.key == "research" and not _looked_up(result):
                if attempt == 1:
                    raise _Unfinished(result, "answered without looking anything up (the owner's notes don't "
                                              "count); call web_search first, read the best result with "
                                              "read_webpage, then answer only from what they say")
                result = {**result, "unchecked": True, "text": "⚠️ Not looked up: this is from what the model "
                          "already knew, so check it.\n\n" + (result.get("text") or "")}
            # Real runs ended "I will now research whether..." and "Would you like me to...?": announced,
            # never done. Once more, told to do it; a second time it's reported as it is.
            stopped = _stopped_short(result.get("text") or "")
            if stopped and attempt == 1:
                raise _Unfinished(result, f"stopped at saying what it would do next (“{stopped}”) instead of "
                                          "doing it; do it now with your tools, or hand that part to the agent "
                                          "that can with ask_agent")
            if stopped:
                result = {**result, "partial": True, "text": "⚠️ Stopped partway: it ended by saying what it "
                          "would do next instead of doing it, so this part isn't finished.\n\n"
                          + (result.get("text") or "")}
            await self._finish(run_id, spec, "completed", result=result)
        except asyncio.CancelledError:
            await self._finish(run_id, spec, "cancelled", error="Stopped by the owner.")
            raise
        except Exception as exc:
            if isinstance(exc, asyncio.TimeoutError):
                why = f"ran out of its {humanize_duration(limit)}"
            elif isinstance(exc, _Unfinished):
                why = exc.why
            else:
                logger.exception("agent %s failed", run_id)
                why = f"{type(exc).__name__}: {exc}"
            if attempt == 1:
                # Once more, with what went wrong in front of it.
                await self.db.execute("UPDATE agent_runs SET current_step = 'trying again' WHERE id = ?", (run_id,))
                bus.publish("agent.progress", {"id": run_id, "agent": spec.key, "step": "trying again",
                                               "progress": 0.05}, source="agents")
                again = (context + "\n\n" if context else "") + (
                    f"A first try at this {why}. Try a different, simpler way, and don't repeat steps that "
                    f"already worked.")
                await self._run(run_id, spec, objective, limit, again, attempt=2)
                return
            status = "timed_out" if isinstance(exc, asyncio.TimeoutError) else "failed"
            partial = exc.result if isinstance(exc, _Unfinished) else None
            await self._finish(run_id, spec, status, result=partial, error=why[0].upper() + why[1:] + ".")

    async def _finish(self, run_id: str, spec: AgentSpec, status: str,
                      result: Optional[Dict[str, Any]] = None, error: str = "") -> None:
        await self.db.execute(
            "UPDATE agent_runs SET status = ?, finished_at = ?, progress = ?, result = ?, error = ?,"
            " extra_permissions = '[]' WHERE id = ?",          # a one-run permission ends with the run
            (status, now_iso(), 1.0 if status == "completed" else 0.0,
             dumps(result) if result else None, error, run_id))
        record = await self.get(run_id)
        bus.publish("agent.finished", {"id": run_id, "agent": spec.key, "status": status, "error": error,
                                       "kind": record.get("kind"), "parent": record.get("parent_id")},
                    source="agents")
        if record.get("kind") == "single":
            await self.activity.record(f"{spec.label} {status.replace('_', ' ')}" + (f": {error}" if error else "."),
                                       level="info" if status == "completed" else "warn", source="agents")
            if status in ("failed", "timed_out") and self.notifications:
                await self.notifications.create(title=f"{spec.label} {status.replace('_', ' ')}",
                                                body=error, priority="normal", source="agents")
            conversation = (record.get("plan") or {}).get("conversation_id") or ""
            say = getattr(self.orchestrator, "say_later", None)
            if conversation and say is not None and status != "cancelled":
                found = ((result or {}).get("text") or "").strip()
                text = (f"🤖 The {spec.label} agent finished “{truncate(record.get('objective'), 80)}”:\n\n{found}"
                        if status == "completed" and found else
                        f"🤖 The {spec.label} agent {status.replace('_', ' ')} on "
                        f"“{truncate(record.get('objective'), 80)}”" + (f": {error}" if error else "."))
                try:
                    await say(conversation, text, source="agents")
                except Exception:
                    logger.debug("couldn't post the agent's report", exc_info=True)

    async def wait(self, run_id: str, timeout: Optional[float] = None) -> Dict[str, Any]:
        task = self._tasks.get(run_id)
        if task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except asyncio.TimeoutError:
                await self.stop(run_id)
            except asyncio.CancelledError:
                if not task.cancelled():
                    raise
            except Exception:
                pass
        return await self.get(run_id)

    # ==================================================================
    # hand-offs: one agent asking another
    # ==================================================================
    async def hand_off(self, from_run: str, agent: Optional[str], question: Optional[str], depth: int):
        from ..ai.tools.registry import ToolResult

        asker = await self.get(from_run)
        key = resolve(agent)
        if not question or not str(question).strip():
            return ToolResult(ok=False, message="Say what you need from the other agent.")
        if key is None or key == "core":
            return ToolResult(ok=False, message="Ask one of: " + ", ".join(WORKERS) + ".")
        if asker and key == asker.get("agent"):
            return ToolResult(ok=False, message="That's you: do it yourself.")
        spec = AGENTS[key]
        context = (f"The {asker.get('label', 'other')} agent asked you this, as part of the owner's job: "
                   f"“{truncate(asker.get('objective', ''), 400)}”. Answer it fully; your answer goes back to it.")
        started = await self.dispatch(str(question), agent=key, kind="handoff", parent_id=from_run,
                                      context=context, depth=depth)
        await self.send(from_run, str(question), to_run=started["run_id"], kind="question")
        done = await self.wait(started["run_id"], timeout=spec.time_limit_s + 30)
        answer = ((done.get("result") or {}).get("text") or "").strip()
        await self.send(started["run_id"], answer or done.get("error") or done.get("status", ""), to_run=from_run,
                        kind="answer")
        if done.get("status") != "completed":
            return ToolResult(ok=False, message=f"{spec.label} couldn't do it ({done.get('status')}): "
                                                f"{done.get('error') or 'no answer'}")
        return ToolResult(ok=True, data={"run_id": started["run_id"], "agent": key},
                          message=f"{spec.label} answered:\n{answer}")

    # ==================================================================
    # teams: Core splitting a job between agents
    # ==================================================================
    async def team(self, objective: str, conversation_id: Optional[str] = None,
                   time_limit_s: int = 3600) -> Dict[str, Any]:
        run_id = new_id("run")
        await self.db.execute(
            "INSERT INTO agent_runs (id, agent, objective, status, priority, time_limit_s, created_at, kind, plan)"
            " VALUES (?,?,?,'queued','normal',?,?,'team',?)",
            (run_id, "core", objective, int(time_limit_s), now_iso(),
             json.dumps({"conversation_id": conversation_id or "", "steps": []})))
        self._start(run_id, self._team(run_id, objective))
        bus.publish("agent.started", {"id": run_id, "agent": "core", "label": "JARVIS Core", "kind": "team",
                                      "colour": AGENTS["core"].colour, "objective": truncate(objective, 120)},
                    source="agents")
        await self.activity.record(f"Agents started on: {truncate(objective, 60)}", source="agents")
        return {"run_id": run_id, "agent": "core", "label": "JARVIS Core"}

    def _plan_prompt(self, objective: str) -> str:
        roster = "\n".join(f"- {k}: {AGENTS[k].description}" for k in WORKERS)
        return ("Split this job between JARVIS's agents.\nAgents:\n" + roster + "\n\n"
                "Reply with JSON only, like {\"steps\": [{\"id\": \"a\", \"agent\": \"research\", \"task\": \"...\", "
                "\"after\": []}]}. At most " + str(MAX_STEPS) + " steps; one step if one agent can do it all. Each "
                "task says exactly what that agent must do and hand back. \"after\" lists the ids of steps whose "
                "results it needs; steps that need nothing from each other run at the same time. Don't add a step "
                "that only documents, summarises or reports the others' findings: you write the report yourself. "
                "The memory agent is for what JARVIS knows about the owner (notes, memories), never a computer's "
                "RAM. Only the research agent searches the web: a job that needs both this PC and a web search "
                "(\"find what's using X here and look up whether that's normal\") is two steps, the research one "
                "after the computer one.\n\n"
                f"Job: {objective}")

    async def plan(self, objective: str) -> List[Dict[str, Any]]:
        """Core's plan: [{id, agent, task, after}], checked and put in an order that can run."""
        steps: List[Dict[str, Any]] = []
        try:
            reply = await self.orchestrator.ask(self._plan_prompt(objective),
                                                "You plan work for a team of AI agents. Reply with JSON only.",
                                                purpose="reasoning", max_tokens=900)
            steps = parse_plan(reply, objective)
        except Exception as exc:
            logger.info("planning failed, one agent will take it: %s", exc)
        if not steps:
            steps = [{"id": "a", "agent": self.select(objective)["agent"], "task": objective, "after": []}]
        return steps

    async def _team(self, run_id: str, objective: str) -> None:
        from ..core.background import mark_background

        mark_background()
        record = await self.get(run_id)
        plan = record.get("plan") or {}
        await self.db.execute("UPDATE agent_runs SET status = 'running', started_at = COALESCE(started_at, ?)"
                              " WHERE id = ?", (now_iso(), run_id))
        try:
            if not plan.get("steps"):
                await self._step_note(run_id, "planning")
                plan["steps"] = await self.plan(objective)
                await self._save_plan(run_id, plan)
            await self.send(run_id, "Plan: " + "; ".join(f"{s['agent']}: {truncate(s['task'], 80)}"
                                                         for s in plan["steps"]), kind="plan")
            await asyncio.wait_for(self._run_steps(run_id, objective, plan), timeout=record["time_limit_s"])
            report = await self._report(objective, plan)
            await self._finish_team(run_id, plan, report)
        except asyncio.CancelledError:
            await self._stop_children(run_id)
            await self._finish(run_id, AGENTS["core"], "cancelled", error="Stopped by the owner.")
            raise
        except Exception as exc:
            await self._stop_children(run_id)
            timed = isinstance(exc, asyncio.TimeoutError)
            if not timed:
                logger.exception("team %s failed", run_id)
            report = await self._report(objective, plan, ended="ran out of time" if timed else str(exc))
            await self._finish_team(run_id, plan, report, status="timed_out" if timed else "failed",
                                    error="Ran out of time." if timed else f"{type(exc).__name__}: {exc}")

    async def _run_steps(self, run_id: str, objective: str, plan: Dict[str, Any]) -> None:
        steps = plan["steps"]
        by_id = {s["id"]: s for s in steps}
        while True:
            for step in steps:                     # a step whose input failed can't start: say so
                if step.get("status") in (None, "waiting") and any(
                        by_id[d].get("status") in ("failed", "skipped", "cancelled") for d in step["after"]):
                    step["status"], step["result"] = "skipped", "Skipped: a step it needed didn't finish."
            ready = [s for s in steps if s.get("status") in (None, "waiting")
                     and all(by_id[d].get("status") == "completed" for d in s["after"])]
            if not ready:
                break
            done = len([s for s in steps if s.get("status") not in (None, "waiting", "running")])
            await self._step_note(run_id, f"{' and '.join(AGENTS[s['agent']].label for s in ready)} working "
                                          f"({done} of {len(steps)} parts done)")
            await asyncio.gather(*(self._run_step(run_id, objective, s, by_id) for s in ready))
            await self._save_plan(run_id, plan)
            done = len([s for s in steps if s.get("status") not in (None, "waiting", "running")])
            await self.db.execute("UPDATE agent_runs SET progress = ? WHERE id = ?",
                                  (round(0.9 * done / max(1, len(steps)), 2), run_id))
        await self._step_note(run_id, "checking the results and writing the report")

    async def _run_step(self, run_id: str, objective: str, step: Dict[str, Any], by_id: Dict[str, Dict]) -> None:
        earlier = "\n".join(f"- {AGENTS[by_id[d]['agent']].label} found: {truncate(by_id[d].get('result', ''), 1500)}"
                            for d in step["after"])
        context = (f"You're doing one part of the owner's job: “{truncate(objective, 400)}”. "
                   "Other agents are doing the other parts.")
        if earlier:
            context += "\nWhat the earlier parts found:\n" + earlier
        step["status"] = "running"
        for agent, note in ((step["agent"], ""), ("core", "")):
            if agent == "core" and step["agent"] == "core":
                break
            if agent == "core":
                # The agent couldn't, even on its second try: Core tries another way.
                note = (f"\nThe {AGENTS[step['agent']].label} agent couldn't do this "
                        f"({truncate(step.get('error') or '', 200)}). Find another way, or say what's needed.")
                await self.send(run_id, f"{AGENTS[step['agent']].label} couldn't; Core is trying another way.",
                                kind="handoff")
            started = await self.dispatch(step["task"], agent=agent, kind="step", parent_id=run_id,
                                          context=context + note, depth=1)
            step.setdefault("runs", []).append(started["run_id"])
            done = await self.wait(started["run_id"])
            step["status"], step["by"] = done.get("status"), agent
            step["result"] = ((done.get("result") or {}).get("text") or "").strip()
            step["error"] = done.get("error") or ""
            if done.get("status") in ("completed", "cancelled"):
                break
        if step["status"] not in ("completed", "cancelled"):
            step["status"] = "failed"

    async def _report(self, objective: str, plan: Dict[str, Any], ended: str = "") -> str:
        """What was done, checked against the job -- the statuses are facts, the summary is Core's."""
        steps = plan.get("steps") or []
        marks = {"completed": "✅", "failed": "❌", "skipped": "⏭️", "cancelled": "⏹️", "timed_out": "⏱️"}
        # A part that finished with a ⚠️ (not looked up, stopped partway) isn't a plain ✅.
        lines = [f"{'⚠️' if s.get('status') == 'completed' and (s.get('result') or '').startswith('⚠️') else marks.get(s.get('status'), '…')} "
                 f"{AGENTS[s.get('by') or s['agent']].label}: "
                 f"{truncate(s['task'], 90)}" + (f" — {truncate(s.get('error'), 120)}" if s.get("status") != "completed"
                                                 and s.get("error") else "") for s in steps]
        findings = "\n\n".join(f"[{AGENTS[s.get('by') or s['agent']].label}, {s.get('status')}]\n"
                               f"{truncate(s.get('result') or s.get('error') or '(nothing)', 2500)}" for s in steps)
        summary = ""
        try:
            summary = (await self.orchestrator.ask(
                f"The owner's job: {objective}\n\nWhat each agent reported:\n{findings}\n\n"
                "Start with the answer to the owner's job itself, in plain words and with no heading or title, "
                "from these reports. Then check it against the job: say plainly what "
                "is done, what isn't, and anything that wasn't actually checked. Only use what the reports say. "
                "An offer or a plan in a report (\"I can monitor...\", \"would you like...\") is not something "
                "done: only call a thing done or started if a report says a tool did it. Where reports disagree, "
                "say so, and what the Research agent looked up outweighs another agent's guess. \"Not done\" "
                "means parts of the owner's job, never extras nobody asked for.",
                "You are JARVIS Core, reporting a team's work to its owner. Be brief and honest.",
                purpose="reasoning", max_tokens=900) or "").strip()
        except Exception as exc:
            logger.info("couldn't write the team report: %s", exc)
        head = "🤝 **Your agents finished**" if not ended else f"🤝 **Your agents stopped** ({ended})"
        return head + "\n" + "\n".join(lines) + ("\n\n" + summary if summary else "")

    async def _finish_team(self, run_id: str, plan: Dict[str, Any], report: str, status: str = "",
                           error: str = "") -> None:
        steps = plan.get("steps") or []
        if not status:
            status = "completed" if steps and all(s.get("status") == "completed" for s in steps) else "failed"
            error = "" if status == "completed" else "Not every part finished: see the report."
        await self._save_plan(run_id, plan)
        await self._finish(run_id, AGENTS["core"], status, result={"text": report}, error=error)
        await self.activity.record(f"Agents {'finished' if status == 'completed' else status.replace('_', ' ')}: "
                                   f"{len([s for s in steps if s.get('status') == 'completed'])} of {len(steps)} parts done",
                                   level="info" if status == "completed" else "warn", source="agents")
        conversation = plan.get("conversation_id") or ""
        say = getattr(self.orchestrator, "say_later", None)
        if conversation and say is not None:
            try:
                await say(conversation, report, source="agents")
            except Exception:
                logger.debug("couldn't post the team report", exc_info=True)
        if self.notifications:
            try:
                await self.notifications.create(title="Your agents finished" if status == "completed"
                                                else "Your agents stopped", body=truncate(report, 300),
                                                priority="normal", source="agents",
                                                say="Your agents have finished." if status == "completed"
                                                else "Your agents stopped before they finished.")
            except Exception:
                logger.debug("couldn't notify", exc_info=True)

    async def _save_plan(self, run_id: str, plan: Dict[str, Any]) -> None:
        await self.db.execute("UPDATE agent_runs SET plan = ? WHERE id = ?", (json.dumps(plan, default=str), run_id))
        bus.publish("agent.progress", {"id": run_id, "agent": "core", "step": "team",
                                       "plan": [{k: s.get(k) for k in ("id", "agent", "status")} for s in plan["steps"]]},
                    source="agents")

    async def _step_note(self, run_id: str, step: str) -> None:
        await self.db.execute("UPDATE agent_runs SET current_step = ? WHERE id = ?", (step, run_id))

    async def _stop_children(self, run_id: str) -> None:
        rows = await self.db.fetch_all("SELECT id FROM agent_runs WHERE parent_id = ? AND status IN"
                                       " ('queued','running')", (run_id,))
        for row in rows:
            try:
                await self.stop(row["id"])
            except Exception:
                pass

    # ==================================================================
    # stopping
    # ==================================================================
    async def stop(self, run_id: str) -> Dict[str, Any]:
        """Stop one run (a team: and everything it started). Nothing else is touched."""
        record = await self.get(run_id)
        if not record:
            raise KeyError(run_id)
        await self._stop_children(run_id)
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            return {"stopped": run_id, "agent": record["agent"], "was_running": True}
        if record["status"] in ("running", "queued"):
            await self.db.execute("UPDATE agent_runs SET status = 'cancelled', finished_at = ? WHERE id = ?",
                                  (now_iso(), run_id))
        return {"stopped": run_id, "was_running": False}

    async def suspect(self, run_id: str, spec: AgentSpec, strikes: List[Dict[str, str]]) -> None:
        """An agent run that keeps reaching outside its job may have been misled by something it
        read (agent compromise detection): stopped, recorded as a security event, and the owner told."""
        tried = ", ".join(sorted({s["tool"] for s in strikes}))
        summary = (f"The {spec.label} agent was stopped: in one job it {len(strikes)} times tried things it "
                   f"shouldn't ({tried}). Something it read may have tried to give it orders. Nothing it "
                   "wasn't allowed to do was done.")
        if self.guardian is not None and hasattr(self.guardian, "flag"):
            await self.guardian.flag(summary, tool=tried, detail={"run_id": run_id, "agent": spec.key,
                                                                  "strikes": strikes})
        elif self.notifications is not None:
            try:
                await self.notifications.create("🛡️ Agent stopped", summary, "high", source="guardian")
            except Exception:
                logger.debug("couldn't tell the owner", exc_info=True)
        if self.audit is not None:
            try:
                await self.audit.record("agents.suspected", subject=spec.key, detail={"run_id": run_id,
                                                                                      "strikes": strikes})
            except Exception:
                logger.debug("audit failed", exc_info=True)
        asyncio.get_event_loop().call_soon(lambda: asyncio.ensure_future(self._stop_quietly(run_id)))

    async def _stop_quietly(self, run_id: str) -> None:
        try:
            await self.stop(run_id)
        except Exception:
            logger.debug("couldn't stop %s", run_id, exc_info=True)

    async def stop_all(self) -> Dict[str, Any]:
        stopped = []
        for run_id in list(self._tasks):
            try:
                await self.stop(run_id)
                stopped.append(run_id)
            except Exception:
                continue
        return {"stopped": stopped, "count": len(stopped)}

    # ==================================================================
    # messages between agents
    # ==================================================================
    async def send(self, from_run: str, body: str, to_run: Optional[str] = None,
                   kind: str = "note", payload: Optional[Dict[str, Any]] = None) -> int:
        """One agent's note to another, kept so it survives a restart and shows in the panel."""
        await self.db.execute(
            "INSERT INTO agent_messages (ts, from_run, to_run, kind, body, payload) VALUES (?,?,?,?,?,?)",
            (now_iso(), from_run, to_run, kind, truncate(body, 2000), dumps(payload or {})))
        bus.publish("agent.message", {"from": from_run, "to": to_run, "kind": kind,
                                      "body": truncate(body, 200)}, source="agents")
        return 1

    async def inbox(self, run_id: str, consume: bool = True) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT * FROM agent_messages WHERE to_run = ? AND consumed = 0 ORDER BY id", (run_id,))
        if consume and rows:
            await self.db.execute("UPDATE agent_messages SET consumed = 1 WHERE to_run = ? AND consumed = 0", (run_id,))
        return [{**dict(r), "payload": loads(r["payload"], {})} for r in rows]

    async def messages(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT m.*, a.agent AS from_agent, b.agent AS to_agent FROM agent_messages m"
            " LEFT JOIN agent_runs a ON a.id = m.from_run LEFT JOIN agent_runs b ON b.id = m.to_run"
            " ORDER BY m.id DESC LIMIT ?", (limit,))
        out = []
        for r in rows:
            item = {**dict(r), "payload": loads(r["payload"], {})}
            for side in ("from_agent", "to_agent"):
                spec = AGENTS.get(item.get(side) or "")
                item[side.replace("_agent", "_label")] = spec.label if spec else ""
            out.append(item)
        return out

    # ==================================================================
    # reads
    # ==================================================================
    async def get(self, run_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM agent_runs WHERE id = ?", (run_id,))
        return _decode(row) if row else {}

    async def active(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT * FROM agent_runs WHERE status IN ('queued','running') ORDER BY created_at")
        return [_decode(r) for r in rows]

    async def history(self, limit: int = 40) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT * FROM agent_runs WHERE parent_id = '' ORDER BY created_at DESC LIMIT ?", (limit,))
        return [_decode(r) for r in rows]

    async def children(self, run_id: str) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM agent_runs WHERE parent_id = ? ORDER BY created_at", (run_id,))
        return [_decode(r) for r in rows]

    def boundary_report(self, spec: AgentSpec) -> Dict[str, Any]:
        return {"agent": spec.key, "permissions": sorted(spec.permissions),
                "time_limit": humanize_duration(spec.time_limit_s), "tool_count": len(self.tools_for(spec))}

    def catalogue(self) -> List[Dict[str, Any]]:
        return [{"key": spec.key, "label": spec.label, "description": spec.description, "colour": spec.colour,
                 "kind": "coordinator" if key == "core" else "worker", **self.boundary_report(spec)}
                for key, spec in AGENTS.items()]

    async def roster(self) -> List[Dict[str, Any]]:
        """Every agent with what it may do now and how it's been doing: the Agents panel."""
        from ..core.permissions import BY_KEY

        performance = await self.performance()
        out = []
        for item in self.catalogue():
            key = item["key"]
            now = await self.permissions_of(key)
            default = AGENTS[key].permissions
            out.append({**item, "allowed": sorted(now), "added": sorted(now - default),
                        "taken_away": sorted(default - now),
                        "permission_labels": {p: BY_KEY[p].label for p in BY_KEY},
                        "tool_count": len(await self.allowed_tools(AGENTS[key])),
                        "performance": performance.get(key, {})})
        guardian = dict(GUARDIAN)
        if self.guardian is not None:
            try:
                status = await self.guardian.status()
                guardian["status"] = {"locked": status.get("locked"), "ai": status.get("ai"),
                                      "this_week": status.get("week") or {}}
            except Exception:
                logger.debug("guardian status unavailable", exc_info=True)
        out.append(guardian)
        return out

    async def performance(self) -> Dict[str, Dict[str, Any]]:
        """Per agent: runs, how many finished, failed or ran out of time, retries, and average time."""
        rows = await self.db.fetch_all(
            "SELECT agent, status, COUNT(*) AS n, SUM(CASE WHEN attempt > 1 THEN 1 ELSE 0 END) AS retried,"
            " AVG((julianday(finished_at) - julianday(started_at)) * 86400.0) AS seconds"
            " FROM agent_runs WHERE finished_at IS NOT NULL AND started_at IS NOT NULL GROUP BY agent, status")
        out: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            key = ALIASES.get(r["agent"], r["agent"])
            entry = out.setdefault(key, {"runs": 0, "completed": 0, "failed": 0, "timed_out": 0, "cancelled": 0,
                                         "retried": 0, "_seconds": 0.0, "_timed": 0})
            n = int(r["n"] or 0)
            entry["runs"] += n
            entry[r["status"]] = entry.get(r["status"], 0) + n
            entry["retried"] += int(r["retried"] or 0)
            if r["seconds"] is not None and r["status"] == "completed":
                entry["_seconds"] += float(r["seconds"]) * n
                entry["_timed"] += n
        for key, entry in out.items():
            judged = entry["completed"] + entry["failed"] + entry["timed_out"]
            entry["success_rate"] = round(entry["completed"] / judged, 2) if judged else None
            entry["average_seconds"] = round(entry["_seconds"] / entry["_timed"]) if entry["_timed"] else None
            entry.pop("_seconds"), entry.pop("_timed")
            last = await self.db.fetch_one(
                "SELECT error, finished_at FROM agent_runs WHERE agent = ? AND status IN ('failed','timed_out')"
                " ORDER BY finished_at DESC LIMIT 1", (key,))
            entry["last_problem"] = dict(last) if last else None
        return out

    async def stats(self) -> Dict[str, Any]:
        rows = await self.db.fetch_all("SELECT status, COUNT(*) AS n FROM agent_runs GROUP BY status")
        active = await self.active()
        return {
            "available": len(AGENTS),
            "running": len([a for a in active if a["status"] == "running"]),
            "active": [{"id": a["id"], "agent": a["agent"], "progress": a["progress"], "kind": a.get("kind"),
                        "step": a["current_step"], "colour": a["colour"]} for a in active],
            "counts": {r["status"]: r["n"] for r in rows},
        }

    # ==================================================================
    # after a restart
    # ==================================================================
    async def recover(self, resume: bool = True) -> int:
        """Runs a restart interrupted: a team picks up where it was, a single run starts once more."""
        rows = await self.db.fetch_all("SELECT * FROM agent_runs WHERE status IN ('running','queued')")
        again: List[Dict[str, Any]] = []
        for row in rows:
            item = _decode(row)
            item["agent"] = resolve(item.get("agent")) or item.get("agent")
            if item.get("parent_id") or not resume or int(item.get("attempt") or 1) >= 2 \
                    or item.get("agent") not in AGENTS:
                await self.db.execute("UPDATE agent_runs SET status = 'cancelled', finished_at = ?,"
                                      " error = 'Interrupted by a restart.' WHERE id = ?", (now_iso(), item["id"]))
                continue
            await self.db.execute("UPDATE agent_runs SET status = 'queued', attempt = attempt + 1, agent = ?,"
                                  " current_step = 'waiting to pick up after a restart' WHERE id = ?",
                                  (item["agent"], item["id"]))
            again.append(item)
        if again:
            asyncio.create_task(self._resume_later(again), name="agents-resume")
        if rows:
            logger.info("agent runs after a restart: %s picking up again, %s cleared", len(again),
                        len(rows) - len(again))
        return len(rows)

    async def _resume_later(self, runs: List[Dict[str, Any]], delay: Optional[float] = None) -> None:
        await asyncio.sleep(RESUME_DELAY_S if delay is None else delay)
        for item in runs:
            if item.get("kind") == "team":
                plan = item.get("plan") or {}
                for step in plan.get("steps") or []:
                    if step.get("status") not in ("completed",):
                        step["status"] = None            # unfinished parts run again
                await self._save_plan(item["id"], plan)
                self._start(item["id"], self._team(item["id"], item["objective"]))
            else:
                spec = AGENTS[item["agent"]]
                self._depth[item["id"]] = 1
                note = ("JARVIS restarted while this was being done. Check what's already done before "
                        "repeating anything.")
                self._start(item["id"], self._run(item["id"], spec, item["objective"], int(item["time_limit_s"]),
                                                  note, attempt=2))

    async def _audit(self, action: str, subject: str, detail: Dict[str, Any]) -> None:
        if self.audit is not None:
            try:
                await self.audit.record(action, subject=subject, detail=detail)
            except Exception:
                logger.debug("audit failed", exc_info=True)


class _Unfinished(Exception):
    def __init__(self, result: Dict[str, Any], why: str = "reached its step limit before finishing"):
        super().__init__(why)
        self.result = result
        self.why = why


# What counts as looking something up. Research that used none of these answered from memory.
_LOOKUPS = frozenset({"web_search", "read_webpage", "deep_research", "quick_research", "live_lookup", "news_search",
                      "wikipedia_lookup", "research_topic", "read_file", "search_documents", "summarise_document",
                      "github", "find_files", "list_folder"})


_SHORT = re.compile(
    r"\b(would you like me to|do you want me to|shall i\b|should i go ahead|let me know if you(?:'d| would) like|"
    r"i will now|i'll now|next,? i(?:'ll| will)|i will proceed|i'm going to now|let me now|"
    r"i will (?:research|look up|check|search|find|investigate)|i'll (?:research|look up|search|investigate)|"
    # Run 7: "I'll do that now." and "Let's try a different approach... I'll start with GoogleDriveFS.exe."
    r"i'll do (?:that|this|it|so) now|i'll (?:start|begin) (?:with|by)|i'll (?:try|proceed|continue)\b|"
    r"let's (?:try|proceed|start|begin|move on|continue)\b)"
    r"[^.?!\n]{0,120}", re.I)


def _stopped_short(text: str) -> str:
    """The announced-but-not-done ending of an agent's answer, if it has one."""
    found = _SHORT.search(text[-400:]) if text else None
    return found.group(0).strip() if found else ""


def _looked_up(result: Dict[str, Any]) -> bool:
    for step in (result or {}).get("trace") or []:
        name = str(step.get("tool") or "")
        if name in _LOOKUPS or name.startswith(("browser_", "chrome_")):
            return True
    return False


_WRITE_UP = re.compile(r"^\s*(?:document|summari[sz]e|write\s+(?:up|down)|report|compile|record|present|log|"
                       r"combine|collate|put\s+together)\b", re.I)


# "Update the knowledge graph with the findings": nobody asked, and in a real run the Memory agent then told
# Research the usage was "within normal ranges" with nothing behind it. Kept only when the owner asked to keep.
_FILING = re.compile(r"^\s*(?:update|save|store|add|keep|file|put|record)\b[^.]{0,60}?\b(?:knowledge\s+graph|"
                     r"memories|notes?|memory(?!\s+(?:usage|use[ds]?)\b))", re.I)
_ASKED_TO_KEEP = re.compile(r"\b(?:remember|memori[sz]e|knowledge\s+graph|to\s+(?:my\s+|your\s+)?memor(?:y|ies)|"
                            r"(?:make|take|keep)\s+(?:a\s+)?notes?|write\s+(?:it\s+|that\s+|this\s+|them\s+)?down|"
                            r"note\s+(?:it|that|this|them|down)|save\s+(?:it|that|this|them|the))\b", re.I)


def parse_plan(reply: str, objective: str = "") -> List[Dict[str, Any]]:
    """Core's plan from the model's reply, cleaned: known agents, real dependencies, no loops."""
    text = reply or ""
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return []
    raw = data.get("steps") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return []
    steps: List[Dict[str, Any]] = []
    for i, item in enumerate(raw[:MAX_STEPS]):
        if not isinstance(item, dict) or not str(item.get("task") or "").strip():
            continue
        key = resolve(str(item.get("agent") or "")) or DEFAULT_AGENT
        sid = str(item.get("id") or chr(97 + i))[:12]
        if any(s["id"] == sid for s in steps):
            sid = chr(97 + i)
        after = item.get("after") or []
        steps.append({"id": sid, "agent": key, "task": str(item["task"]).strip()[:1500],
                      "after": [str(a) for a in after if isinstance(a, (str, int))] if isinstance(after, list) else []})
    # A step that only writes up the others' findings is Core's report, not an agent's job. Given one,
    # the Memory agent reached for "memory cleanup", waited on an approval, then made a claim up.
    if len(steps) > 1:
        kept = [s for s in steps if not (s["after"] and _WRITE_UP.match(s["task"]))]
        steps = kept or steps
    if len(steps) > 1 and not _ASKED_TO_KEEP.search(objective or ""):
        steps = [s for s in steps if not _FILING.match(s["task"])] or steps
    ids = {s["id"] for s in steps}
    for s in steps:
        s["after"] = [a for a in s["after"] if a in ids and a != s["id"]]
    # Break any loop: a step may only wait on steps listed before it.
    seen: Set[str] = set()
    for s in steps:
        s["after"] = [a for a in s["after"] if a in seen]
        seen.add(s["id"])
    return steps


def _decode(row: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(row)
    item["result"] = loads(item.get("result"), None)
    item["plan"] = loads(item.get("plan"), {}) if item.get("plan") else {}
    item["extra_permissions"] = loads(item.get("extra_permissions"), []) if item.get("extra_permissions") else []
    key = ALIASES.get(item.get("agent", ""), item.get("agent", ""))
    spec = AGENTS.get(key)
    item["label"] = spec.label if spec else item.get("agent", "")
    item["colour"] = spec.colour if spec else "#8fa4b8"
    return item
