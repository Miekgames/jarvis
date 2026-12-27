"""
Tool registry.

A tool declares the permission it needs and its risk tier. Dispatch is uniform:

    permission gate  ->  confirmation (if the risk tier demands it)  ->  run
                     ->  audit (for sensitive tools)  ->  structured result

Handlers receive a `ToolContext` carrying every service they might need, so no
tool module has to reach for a global.
"""
from __future__ import annotations

import difflib
import asyncio
import inspect
import logging
import re
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ...core.events import Events, bus
from ...core.permissions import PermissionDenied, Risk
from ...core.util import truncate

logger = logging.getLogger("orion.tools")

# 2.4: tools whose success has a small animation of its own on screen (frontend lib/moments.ts).
MOMENTS = {"send_email": "sent", "send_mail_reply": "sent", "remember": "remembered", "remember_scoped": "remembered",
           "tell_about_me": "remembered"}

Handler = Callable[..., Awaitable[Any]]


class ToolContext:
    """Everything a tool handler can reach. Populated once at startup."""

    def __init__(self, **services: Any):
        self._services = services
        for key, value in services.items():
            setattr(self, key, value)

    def get(self, name: str, default: Any = None) -> Any:
        return self._services.get(name, default)

    def with_scope(self, **extra: Any) -> "ToolContext":
        """A per-call view carrying conversation/task identifiers."""
        return ToolContext(**{**self._services, **extra})


# Tools that always ask the owner, whatever the confirmation settings: they
# send email in the owner's name or from ORION's own mailbox, put all of
# ORION's data back as an older backup had it, publish ORION itself, or install a new version of it.
ALWAYS_ASK = {"send_email", "send_mail_reply", "send_draft", "restore_backup", "publish_update", "update_orion",
              "undo_orion_update", "text_someone", "call_someone", "schedule_email", "schedule_text"}
# Tools that always ask for some arguments only.
ASK_WHEN: Dict[str, Callable[[Dict[str, Any]], bool]] = {
    "get_coding_model": lambda arguments: not arguments.get("stop"),          # gigabytes: never without a yes
}
# How long a request texted to the owner on Discord waits for their answer.
DISCORD_APPROVAL_S = 600.0


class ToolResult:
    __slots__ = ("ok", "data", "message", "meta")

    def __init__(self, ok: bool = True, data: Any = None, message: str = "", meta: Optional[Dict[str, Any]] = None):
        self.ok = ok
        self.data = data
        self.message = message
        self.meta = meta or {}

    def to_model_string(self) -> str:
        """What the model actually sees. Deliberately compact.

        After dispatch this is the screened version -- credentials removed,
        and outside content that tries to give instructions wrapped in a
        warning (see `core.screening`) -- so every caller that hands a
        result to a model gets that without having to remember to ask.
        """
        screened = self.meta.get("model_text") if self.meta else None
        if isinstance(screened, str):
            return screened
        return self.raw_model_string()

    def raw_model_string(self) -> str:
        import json

        if not self.ok:
            return f"ERROR: {self.message}"
        if self.data is None:
            return self.message or "OK"
        if isinstance(self.data, str):
            return f"{self.message}\n{self.data}".strip() if self.message else self.data
        try:
            body = json.dumps(self.data, default=str, ensure_ascii=False)
        except (TypeError, ValueError):
            body = str(self.data)
        return f"{self.message}\n{body}".strip() if self.message else body

    def to_dict(self) -> Dict[str, Any]:
        return {"ok": self.ok, "data": self.data, "message": self.message, "meta": self.meta}


def ok(data: Any = None, message: str = "", **meta: Any) -> ToolResult:
    return ToolResult(True, data, message, meta)


def fail(message: str, data: Any = None, **meta: Any) -> ToolResult:
    return ToolResult(False, data, message, meta)


class Tool:
    def __init__(
        self,
        name: str,
        description: str,
        input_schema: Dict[str, Any],
        handler: Handler,
        permission: str = "",
        risk: str = Risk.LOW,
        confirm_summary: Optional[Callable[[Dict[str, Any]], str]] = None,
        category: str = "general",
        requires_integration: str = "",
        timeout: float = 120.0,
        prepare: Optional[Callable[..., Any]] = None,
        risk_for: Optional[Callable[..., Optional[str]]] = None,
        approve_on_discord: bool = False,
    ):
        self.name = name
        # When this needs the owner's OK, the request is also texted to them on
        # Discord (a DM from their bot), wherever it was asked: commands that
        # change the PC, which the owner wants to approve from their phone.
        self.approve_on_discord = approve_on_discord
        self.description = description
        self.input_schema = input_schema
        self.handler = handler
        self.permission = permission
        self.risk = risk
        # The risk of this one request, when it depends on what's asked:
        # `risk_for(ctx, arguments)` -> a Risk, or None for the tool's own.
        # Cancelling an event is destructive, moving it isn't; deleting a
        # file in one of ORION's own project folders isn't, elsewhere it is.
        self.risk_for = risk_for
        self.confirm_summary = confirm_summary
        self.category = category
        self.requires_integration = requires_integration
        self.timeout = timeout
        # Runs before the confirmation: `prepare(ctx, arguments)` returns the
        # arguments to ask about and run with -- resolved, so the owner
        # approves what will actually happen ("sam@example.com", not "Sam")
        # -- or a ToolResult to stop with, before anyone is asked anything.
        self.prepare = prepare

    def schema(self) -> Dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}

    def describe(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "permission": self.permission,
            "risk": self.risk,
            "category": self.category,
            "requires_integration": self.requires_integration,
        }


class ToolRegistry:
    def __init__(self, context: ToolContext):
        self.context = context
        self._tools: Dict[str, Tool] = {}

    # ------------------------------------------------------------------
    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            logger.warning("tool %s registered twice -- overwriting", tool.name)
        self._tools[tool.name] = tool
        return tool

    def unregister(self, name: str) -> bool:
        """Remove a tool -- a plug-in's, when its server disconnects."""
        return self._tools.pop(name, None) is not None

    def add(
        self,
        name: str,
        description: str,
        input_schema: Dict[str, Any],
        permission: str = "",
        risk: str = Risk.LOW,
        confirm_summary: Optional[Callable[[Dict[str, Any]], str]] = None,
        category: str = "general",
        requires_integration: str = "",
        timeout: float = 120.0,
        prepare: Optional[Callable[..., Any]] = None,
        risk_for: Optional[Callable[..., Optional[str]]] = None,
        approve_on_discord: bool = False,
    ):
        """Decorator form: @registry.add("name", "desc", schema, ...)"""

        def decorator(handler: Handler) -> Handler:
            self.register(
                Tool(
                    name, description, input_schema, handler, permission, risk,
                    confirm_summary, category, requires_integration, timeout,
                    prepare, risk_for, approve_on_discord,
                )
            )
            return handler

        return decorator

    # ------------------------------------------------------------------
    def get(self, name: str) -> Optional[Tool]:
        tool = self._tools.get(name)
        if tool is None and name and "jarvis" in name:
            # A routine saved while it was JARVIS (before 3.0) names "check_jarvis_update": it's ORION's now.
            tool = self._tools.get(name.replace("jarvis", "orion"))
        return tool

    def names(self) -> List[str]:
        return sorted(self._tools)

    def all(self) -> List[Tool]:
        return [self._tools[n] for n in sorted(self._tools)]

    def describe_all(self) -> List[Dict[str, Any]]:
        return [t.describe() for t in self.all()]

    def schemas(self, include_denied: bool = False) -> List[Dict[str, Any]]:
        """Tool definitions handed to the model.

        Tools whose permission is disabled are withheld entirely -- the model
        should not be tempted by a capability the user turned off. The gate at
        dispatch is still enforced regardless.
        """
        permissions = self.context.get("permissions")
        out = []
        for tool in self.all():
            if not include_denied and permissions and tool.permission:
                if not permissions.allowed(tool.permission):
                    continue
            out.append(tool.schema())
        return out

    @staticmethod
    def _compact_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
        """Strip a tool definition down to what a small model needs.

        Measured: a 7B local model reliably calls one full-fat schema, but
        stops calling anything once a dozen verbose ones are in context --
        while a dozen *terse* schemas still work. The bulk (usage examples in
        descriptions, per-property prose, enums) is what costs us, so it goes.
        """
        properties = {}
        for name, spec in (schema.get("input_schema", {}).get("properties") or {}).items():
            if not isinstance(spec, dict):
                continue
            trimmed: Dict[str, Any] = {"type": spec.get("type", "string")}
            enum = spec.get("enum")
            if enum and len(enum) <= 5:
                trimmed["enum"] = enum
            properties[name] = trimmed

        description = (schema.get("description") or "").split(". ")[0].strip()
        return {
            "name": schema["name"],
            "description": description[:110],
            "input_schema": {
                "type": "object",
                "properties": properties,
                **({"required": schema["input_schema"]["required"]}
                   if schema.get("input_schema", {}).get("required") else {}),
            },
        }

    def _called_for_by(self, query: str) -> List[str]:
        """Tools a request plainly means, that no keyword could find.

        "I'm back" is the case. Every word of it is scaffolding, so it
        scores nothing against anything, and the one thing it is asking for
        -- hand over what was done while I was out -- was never offered.

        Deliberately narrow: only that phrasing, and only while there is
        unattended work waiting to be handed over. `welcome_back` ends a
        run that is still going, so it is not something to put in front of
        a small model on the strength of the word "back" in "go back a
        track".
        """
        context = getattr(self, "context", None)
        wanted: List[str] = []

        # A skill fits the request: make sure the tool that reads it is
        # in front of the model, whatever the keyword ranking thought.
        skills = context.get("skills") if context is not None else None
        if skills is not None:
            try:
                if skills.match(query or "", limit=1):
                    wanted.append("use_skill")
            except Exception:
                logger.debug("skill matching failed", exc_info=True)

        # Named outright: a skill being run lists the tools it works with.
        for word in re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", query or ""):
            if word in self._tools and word not in wanted:
                wanted.append(word)

        if _SETTING.search(query or ""):
            wanted.append("change_setting")
        if re.search(r"\b(?:undo|(?:change|put|switch)\s+(?:it|that)\s+back|revert)\b", query or "", re.I):
            wanted += ["undo_that", "undo_setting"]
        if _AWAY.search(query or ""):
            wanted += ["start_away_work", "stop_away_work", "im_leaving"]
        if _OPEN.search(query or ""):
            wanted.append("open_panel")
        if _REMIND.search(query or ""):
            wanted += ["schedule_notification", "list_reminders", "cancel_reminder"]
        if _RESEARCH.search(query or ""):
            wanted.append("deep_research")
        if re.search(r"\b(?:stop|cancel|abort)\b.*\b(?:research\w*|task|job|project|build)\b", query or "", re.I):
            wanted.append("stop_task")

        # "How many days until..." is nearly all scaffolding words.
        if _COUNTDOWN.search(query or ""):
            wanted += ["add_countdown", "list_countdowns", "remove_countdown"]
        if _HOW_LONG.search(query or ""):
            wanted.append("how_long_until")
        if _BUILT.search(query or ""):
            wanted.append("away_work_report")
        if _HEAVY.search(query or ""):
            wanted += ["list_processes", "system_status"]
        if _PC_HEALTH.search(query or ""):
            wanted += ["pc_health", "system_status"]
        if _PC_STATS.search(query or ""):
            wanted.append("pc_stats_panel")
        if _FUN.search(query or ""):
            wanted += ["fun_mode", "rock_paper_scissors", "trivia", "flip_coin_roll_dice"]
        if _HABITS.search(query or ""):
            wanted += ["habits"]
        if _TO_CLAUDE_CODE.search(query or ""):
            wanted += ["send_to_claude_code"]
        if _BATTERIES.search(query or ""):
            wanted += ["device_batteries"]
        if _GAMES.search(query or ""):
            wanted += ["play_game", "list_games"]
        if _PRICE_WATCH.search(query or ""):
            wanted += ["watch_price", "price_watches"]
        if _TRACK_NUMBER.search(query or ""):
            wanted += ["track_package", "packages"]
        if _TUNE.search(query or ""):
            wanted.append("tune_wake_word")
        if _ASKED_BEFORE.search(query or ""):
            wanted.append("command_history")
        if _OFFLINE.search(query or ""):
            wanted.append("offline_status")
        if _CRASH.search(query or ""):
            wanted.append("restart_info")
        if _DROP.search(query or ""):
            wanted += ["screenshot_to_phone", "file_to_phone", "phone_drop"]
        if _LAYOUT.search(query or ""):
            wanted += ["snap_window", "side_by_side", "window_layout", "windows_put_back"]
        if _DJ.search(query or ""):
            wanted.append("dj")
        if _NEWS.search(query or ""):
            wanted.append("news_now")
        if _WEATHER_ALERT.search(query or ""):
            wanted.append("weather_alerts")
        if _VOICE_NOTE.search(query or ""):
            wanted.append("voice_notes")
        if _CLIPBOARD.search(query or ""):
            wanted += ["clipboard_history", "copy_clip_again", "clear_clipboard_history"]
        if _FOCUS.search(query or ""):
            wanted += ["start_focus_session", "end_focus", "focus_left"]
        if _TRANSLATE.search(query or ""):
            wanted += ["translate_text", "live_translate"]
        if _DRAFTS.search(query or ""):
            wanted += ["drafts_waiting", "send_draft", "add_draft_event", "discard_draft", "draft_event",
                       "draft_message"]
        if _DEVICE_RULES.search(query or ""):
            wanted += ["devices", "device_permission", "disconnect_device"]
        if re.search(r"\bautomations?\b|\bworkflows?\b", query or "", re.I):
            wanted += ["list_automations", "control_automation", "automation_history"]
        if _ABOUT_ME.search(query or ""):
            wanted += ["about_me", "change_about_me", "tell_about_me", "forget_about_me"]
        if _MY_TEAMS.search(query or ""):
            wanted += ["team_scores", "follow_team"]
        if _BACKUPS.search(query or ""):
            wanted += ["backups", "backup_orion"]
        if _BOOKMARKS.search(query or ""):
            wanted += ["bookmarks", "bookmark_page", "remove_bookmark"]
        if _HISTORY.search(query or ""):
            wanted.append("browser_history")
        if _DOWNLOADED.search(query or ""):
            wanted += ["browser_downloads", "open_download"]
        if _FAKE_SITE.search(query or ""):
            wanted.append("check_site")
        if _IMPORTANT_MAIL.search(query or ""):
            wanted += ["important_emails", "summarise_inbox", "email_watch"]
        if _PACKAGES.search(query or ""):
            wanted.append("packages")
        if _CLASHES.search(query or ""):
            wanted.append("calendar_clashes")
        if _TIME_WENT.search(query or ""):
            wanted.append("where_my_time_went")
        if _REACH_OUT.search(query or ""):
            wanted.append("reach_out")
        if _OVERNIGHT.search(query or ""):
            wanted += ["overnight_work", "send_project_overnight"]
        if _CLAIM.search(query or ""):
            wanted.append("check_claim")
        if _SHEET.search(query or ""):
            wanted += ["analyse_spreadsheet", "find_files"]
        if _PAST_RESEARCH.search(query or ""):
            wanted += ["search_research", "export_research"]

        autonomy = context.get("autonomy") if context is not None else None
        if autonomy is not None and getattr(autonomy, "current", None) is not None \
                and _ARRIVAL.search(query or ""):
            wanted += ["welcome_back", "away_work_report"]
        return wanted

    def select_schemas(
        self,
        query: str,
        limit: int = 12,
        include_denied: bool = False,
        compact: bool = False,
        only: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        """The most relevant tools for one request, capped. `only`: choose among these names
        (an agent's own tools), never outside them.

        Small local models degrade sharply as the tool list grows -- past
        roughly a dozen they stop emitting tool calls and start narrating
        ("I will use tool_44"), which is worse than having no tools at all
        because the model then invents the answer. Cloud models get the full
        set; local ones get a focused slice chosen by keyword overlap.
        """
        available = self.schemas(include_denied=include_denied)
        if only is not None:
            available = [s for s in available if s["name"] in only]
        if len(available) <= limit:
            return [self._compact_schema(s) for s in available] if compact else available

        # Scaffolding words are how a request is phrased, not what it is
        # about, and they were deciding the whole selection. "List unofficial
        # PS5 emulators" scored `list_apps`, `list_folder`, `list_processes`,
        # `list_schedules` and `list_tasks` on the strength of the word
        # "list", filled every slot with them, and left no web search -- so
        # the model said "let me check the web for you" and had nothing to
        # check it with.
        terms = set()
        for word in _words(query):
            if len(word) > 2 and word not in _SCAFFOLDING:
                terms |= _variants(word)
        by_name = {schema["name"]: schema for schema in available}

        scored: List[tuple] = []
        for tool in self.all():
            schema = by_name.get(tool.name)
            if schema is None:
                continue
            haystack = _words(f"{tool.name} {tool.description} {tool.category}")
            overlap = len(terms & haystack)
            # Name matches are worth more than a passing mention in prose.
            name_hit = 2 if terms & _words(tool.name) else 0
            category_hit = 1 if terms & _words(tool.category) else 0
            scored.append((overlap + name_hit + category_hit, tool.name, schema))

        scored.sort(key=lambda entry: entry[0], reverse=True)

        # Looking something up is the universal fallback, so it is reserved a
        # place rather than left to win a keyword contest it cannot win: a
        # question about the outside world rarely contains the word "search".
        # Reading a page comes with it, because finding a link and not being
        # able to open it is no better than not searching.
        chosen: List[Dict[str, Any]] = []
        for reserved in (*_ALWAYS_OFFERED, *self._called_for_by(query)):
            schema = by_name.get(reserved)
            if schema is not None and schema not in chosen:
                chosen.append(schema)

        for score, _name, schema in scored:
            if len(chosen) >= limit:
                break
            if score > 0 and schema not in chosen:
                chosen.append(schema)

        # A small spine, so the model can still orient itself when nothing
        # matched the wording at all.
        for essential in ("system_status", "create_task", "list_tasks",
                          "what_am_i_doing", "recall"):
            if len(chosen) >= limit:
                break
            schema = by_name.get(essential)
            if schema is not None and schema not in chosen:
                chosen.append(schema)

        # Fill any remaining room. An under-filled slice wastes capacity the
        # model is perfectly able to use.
        if len(chosen) < limit:
            for schema in available:
                if len(chosen) >= limit:
                    break
                if schema not in chosen:
                    chosen.append(schema)

        if not chosen:
            chosen = available[:limit]
        chosen = chosen[:limit]
        return [self._compact_schema(s) for s in chosen] if compact else chosen

    # ------------------------------------------------------------------
    async def _device_says_no(self, name: str, tool: "Tool", arguments: Dict[str, Any]) -> Optional[ToolResult]:
        """A refusal when the device this request came from isn't allowed this, else None."""
        from ...security import context as security_context
        from ...security import device_permissions

        device = security_context.device_key()
        if device is None:
            return None
        store = self.context.get("settings_store")
        stored = store.get_cached(device_permissions.SETTING, {}) if store is not None else {}
        group = device_permissions.check(stored, device, name, tool.permission, arguments)
        if group is None:
            return None
        origin = security_context.origin()
        device_name = ((origin.get("authorized") or {}).get("name")
                       or {"discord": "Discord", "unpaired": "a device that isn't paired"}.get(device)
                       or "that device")
        audit = self.context.get("audit")
        if audit is not None:
            try:
                await audit.record("device.blocked", subject=name,
                                   detail={"device": device, "switch": group.key})
            except Exception:
                logger.debug("audit failed", exc_info=True)
        return fail(device_permissions.refusal(group, device_name))

    async def dispatch(
        self,
        name: str,
        arguments: Dict[str, Any],
        conversation_id: Optional[str] = None,
        task_id: Optional[str] = None,
        skip_confirmation: bool = False,
    ) -> ToolResult:
        tool = self.get(name)
        if tool is not None:
            name = tool.name
        if tool is None:
            # This result goes back to the model, so it has to be instruction
            # enough to recover from. A bare "unknown tool" leaves a small
            # local model repeating the same invented call until the round
            # limit, and the user gets nothing.
            close = difflib.get_close_matches(name, list(self._tools), n=3, cutoff=0.5)
            hint = (" Did you mean: " + ", ".join(close) + "?") if close else ""
            return fail(
                f"There is no tool called '{name}'.{hint} Do not call it again. "
                f"If you can answer from what you already know, reply to the user "
                f"directly in plain language instead of calling a tool."
            )

        arguments = arguments if isinstance(arguments, dict) else {}
        # A call missing something the tool can't do without: said back to the model so it can call
        # again, before anything is asked or run -- not a TypeError logged as a failure of ORION's own.
        missing = _missing(tool.handler, arguments)
        if missing:
            logger.info("tool %s called without %s", name, ", ".join(missing))
            wanted = ", ".join(f"'{m}'" for m in missing)
            return fail(f"'{name}' needs {wanted}, which wasn't given, so nothing was done. "
                        f"Call it again with {wanted}, or ask the user for it.")
        permissions = self.context.get("permissions")
        confirmations = self.context.get("confirmations")
        audit = self.context.get("audit")

        bus.publish(
            Events.TOOL_START,
            {
                "tool": name,
                "detail": _summarise(tool, arguments),
                "risk": tool.risk,
                "conversation_id": conversation_id,
                "task_id": task_id,
            },
            source="tools",
        )
        if task_id is None:
            # A reply calling a skill's own tool is using that skill: the
            # screen fades to its colour. Background work never repaints it.
            try:
                from ...skills.activity import skill_activity

                skill_activity.tool_used(name, arguments, self.context.get("skills"))
            except Exception:
                logger.debug("skill colour not updated", exc_info=True)
        started = time.monotonic()

        try:
            # 1. permission gate ----------------------------------------
            if tool.permission and permissions:
                permissions.require(tool.permission)

            # 1a. show mode: what would put private things in front of other people (2.5).
            if task_id is None:
                from ...services import show_mode

                hidden = show_mode.refuses(name, self.context.get("settings_store"))
                if hidden:
                    return fail(hidden)

            # 1b. what this device may do (2.0 stage 8): away from the PC the riskiest things
            # are off until the owner allows them for that device.
            blocked = await self._device_says_no(name, tool, arguments)
            if blocked is not None:
                return blocked

            # 2. integration availability -------------------------------
            if tool.requires_integration:
                integrations = self.context.get("integrations")
                if integrations and not integrations.is_connected(tool.requires_integration):
                    return fail(
                        f"The '{tool.requires_integration}' integration is not connected. "
                        f"Add its credentials in Settings -> Integrations and I'll be able to do this."
                    )

            # 2a. offline (3.0): what needs the internet says so plainly while it's down, and the question waits
            # to be answered when it's back (services/offline.py).
            offline = self.context.get("offline")
            if offline is not None and tool.permission:
                refused = offline.refuses(name, tool.permission)
                if refused:
                    return fail(refused)

            # 2b. preparation: settle what the owner will be asked about --
            # and what will run -- before asking them anything.
            if tool.prepare is not None:
                prepared = tool.prepare(self.context, dict(arguments))
                if inspect.isawaitable(prepared):
                    prepared = await prepared
                if isinstance(prepared, ToolResult):
                    return prepared
                if isinstance(prepared, dict):
                    arguments = prepared

            # 3. confirmation -------------------------------------------
            # Mail goes out only on the owner's yes to the exact text: no
            # setting and no caller can skip asking for these.
            must_ask = name in ALWAYS_ASK or (name in ASK_WHEN and ASK_WHEN[name](arguments))
            risk = tool.risk
            if tool.risk_for is not None:
                try:
                    risk = tool.risk_for(self.context, arguments) or tool.risk
                except Exception:
                    risk = Risk.HIGH                  # can't tell: ask, rather than not

            # 3a. the Security Guardian: fixed rules, its own AI, lockdown.
            # Nothing a caller passes skips it: not skip_confirmation, not a task.
            guardian = self.context.get("guardian")
            guardian_says = ""
            if guardian is not None:
                verdict = await guardian.check(name, arguments, tool.permission, risk,
                                               conversation_id=conversation_id, task_id=task_id)
                if verdict.action == "block":
                    return fail(f"🛡️ The Security Guardian blocked this: {verdict.why.rstrip('.')}.")
                if verdict.action == "ask":
                    must_ask, guardian_says = True, verdict.why.rstrip(".")

            if confirmations and (must_ask or (not skip_confirmation and risk in (Risk.MEDIUM, Risk.HIGH, Risk.CRITICAL))):
                summary = tool.confirm_summary(arguments) if tool.confirm_summary else _summarise(tool, arguments)
                if guardian_says:
                    summary = f"🛡️ The Security Guardian wants your OK: {guardian_says}.\n\n{summary}"
                detail = {"arguments": arguments, "category": tool.category}
                wait = None
                if getattr(tool, "approve_on_discord", False):
                    # Texted to the owner on Discord too, and given time to reach them there.
                    detail["approve_on"] = "discord"
                    wait = DISCORD_APPROVAL_S
                approved = await confirmations.request(
                    tool=name,
                    summary=summary,
                    detail=detail,
                    risk=risk,
                    conversation_id=conversation_id,
                    task_id=task_id,
                    always=must_ask,
                    source=_request_source(),
                    **({"timeout": wait} if wait else {}),
                )
                if not approved:
                    return fail("The user did not approve this action, so it was not performed.")

            # 4. run -----------------------------------------------------
            scoped = self.context.with_scope(conversation_id=conversation_id, task_id=task_id)
            # "Undo that": what this may change, before and after. Only for what was asked for, not background work.
            from ...services import last_action

            held = await last_action.before(name, arguments, self.context) if task_id is None else {}
            result = await asyncio.wait_for(_invoke(tool.handler, scoped, arguments), timeout=tool.timeout)
            if not isinstance(result, ToolResult):
                result = ok(result)
            if task_id is None:
                await last_action.done(name, arguments, result, held, self.context, self)

            # What this request really did, for learning from a correction (ai/lessons.py).
            from ...security.context import note_ran

            note_ran(name, result.ok)
            self._tally(name, result.ok, task_id)
            if result.ok and name in MOMENTS:
                bus.publish("screen.moment", {"kind": MOMENTS[name]}, source="tools")

            # 5. screen what is going back to the model -----------------
            await self._screen(name, result, conversation_id, audit)

            # 6. audit ---------------------------------------------------
            if audit and risk in (Risk.HIGH, Risk.CRITICAL):
                await audit.record(
                    "tool.sensitive",
                    subject=name,
                    detail={"arguments": arguments, "risk": risk, "ok": result.ok},
                    result="ok" if result.ok else "error",
                )
            return result

        except PermissionDenied as exc:
            logger.info("tool %s denied: %s", name, exc.key)
            return fail(str(exc))
        except asyncio.TimeoutError:
            logger.warning("tool %s timed out after %ss", name, tool.timeout)
            self._tally(name, False, task_id)
            return fail(f"'{name}' timed out after {int(tool.timeout)}s and was stopped.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("tool %s failed", name)
            self._tally(name, False, task_id)
            return fail(f"{type(exc).__name__}: {exc}")
        finally:
            bus.publish(
                Events.TOOL_END,
                {
                    "tool": name,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "conversation_id": conversation_id,
                    "task_id": task_id,
                },
                source="tools",
            )


    def _tally(self, name: str, worked: bool, task_id: Optional[str]) -> None:
        """The weekly report's count (services/weekly_report.py): owner requests only, counts only."""
        try:
            from ...services.weekly_report import count

            count(self.context, name, worked, task_id)
        except Exception:
            logger.debug("couldn't count %s", name, exc_info=True)

    async def _screen(self, name: str, result: ToolResult,
                      conversation_id: Optional[str], audit: Any) -> None:
        """Screen a result before any model reads it. Never fails the call."""
        try:
            from ...core.screening import guard_for_model, screener

            cleaned, screen = screener.screen(result.raw_model_string())
            result.meta["model_text"] = guard_for_model(cleaned, name, screen)
            if not (screen.flagged or screen.redacted):
                return
            result.meta["screen"] = screen.as_dict()
            if screen.flagged:
                logger.warning("tool %s returned content flagged as %s: %s", name,
                               screen.level, [f.name for f in screen.findings])
                # The rest of this request is suspect: any action it takes asks first.
                from ...security.context import taint

                taint(f"{name} returned text that tried to give orders "
                      f"({', '.join(sorted({f.name for f in screen.findings}))[:80]})")
                bus.publish("security.flagged", {
                    "tool": name, "level": screen.level,
                    "findings": [f.as_dict() for f in screen.findings[:5]],
                    "conversation_id": conversation_id,
                }, source="screening")
                if audit:
                    await audit.record(
                        "security.injection_flagged", subject=name,
                        detail=screen.as_dict(), result="flagged")
        except Exception:
            logger.debug("screening %s failed", name, exc_info=True)


def _request_source() -> str:
    """Where the request being handled was made (the app, Discord, ...), for asking the owner there."""
    from ...security.context import current

    return str((current() or {}).get("source") or "")


async def _invoke(handler: Handler, context: ToolContext, arguments: Dict[str, Any]) -> Any:
    """Call `handler(ctx, **arguments)`, dropping any argument the handler
    doesn't declare. Models occasionally invent an extra field; that should not
    turn into a TypeError the user sees."""
    result = handler(context, **_bind(handler, arguments))
    if inspect.isawaitable(result):
        return await result
    return result


def _missing(handler: Handler, arguments: Dict[str, Any]) -> List[str]:
    """The handler's arguments that have no default and weren't given."""
    try:
        parameters = list(inspect.signature(handler).parameters.values())[1:]   # after the context
    except (TypeError, ValueError):
        return []
    return [p.name for p in parameters
            if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            and p.default is inspect.Parameter.empty and p.name not in arguments]


def _bind(handler: Handler, arguments: Dict[str, Any]) -> Dict[str, Any]:
    try:
        parameters = inspect.signature(handler).parameters
    except (TypeError, ValueError):
        return dict(arguments)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return dict(arguments)
    accepted = {name for name, p in parameters.items() if p.kind in
                (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)}
    accepted.discard(next(iter(parameters), ""))  # the context parameter
    dropped = set(arguments) - accepted
    if dropped:
        logger.debug("dropping unexpected tool arguments: %s", sorted(dropped))
    return {k: v for k, v in arguments.items() if k in accepted}


# Words that describe how a request is phrased rather than what it is about.
# They match tool *names* -- "list", "find", "show", "what" -- and so used to
# decide the entire selection: asking to "list unofficial PS5 emulators"
# returned every tool whose name begins with "list_".
_SCAFFOLDING = frozenset("""
    list show tell give find get fetch look check see display
    what which who whom whose where when why how
    can could would will shall should may might must
    please thanks thank just only also some any all
    the and for with from about into onto than then that this these those
    are was were been being have has had does did done
    you your yours use using used want need know think make made
    there here now today currently right actually really very
    new old best top good great bad more most less least
    out off down over under again back
""".split())

# Looking something up is the universal fallback, so these are offered on
# every turn rather than left to win a keyword contest they cannot win: a
# question about the outside world rarely contains the word "search".
_ALWAYS_OFFERED = ("web_search", "read_webpage")

_SETTING = re.compile(r"\b(?:turn|switch)\s+(?:on|off)\b|\b(?:turn|switch)\s+.+\s+(?:on|off)\b|"
                      r"\b(?:enable|disable|mute|unmute)\b|\btheme\b|\bset\s+(?:the\s+)?\w+\s+to\b|"
                      r"\bspeak\s+(?:faster|slower|louder|quieter)\b|\b(?:shorter|longer)\s+(?:answers|replies)\b|"
                      r"\b(?:answers|replies)\s+(?:shorter|longer)\b", re.I)
_AWAY = re.compile(r"\bwhile\s+i(?:'m|\s+am)\s+(?:away|out|gone)\b|\bi'?m\s+(?:going\s+out|heading\s+out|leaving)\b|"
                   r"\baway\s+work\b|\bwhen\s+i(?:'m|\s+am)\s+(?:away|out)\b", re.I)
_OPEN = re.compile(r"^\s*(?:please\s+)?(?:open|show(?:\s+me)?|go\s+to|bring\s+up|pull\s+up|"
                   r"take\s+me\s+to|close)\b", re.I)
_REMIND = re.compile(r"\b(?:remind(?:er|ers)?|notify\s+me|alert\s+me|ping\s+me|"
                     r"schedule\s+a\s+notification|notifications?\s+(?:at|every|in))\b", re.I)
_RESEARCH = re.compile(r"\b(?:research|dig\s+(?:in|into)|look\s+into|investigate|"
                       r"find\s+out\s+(?:everything|all|more)\s+about)\b", re.I)
_COUNTDOWN = re.compile(r"\bcount(?:ing)?\s?-?down", re.I)
# "Is the app finished?", "what did you build?", "how's the build going?" -- asking after work done
# unattended. "app" alone loses that keyword contest to every tool with app in its name.
# "Which apps use the most memory?", "what's hogging my CPU": the running processes. The word
# "memory" pulled in ORION's own memory tools and "apps" the screen-time one, whose share of the
# day an agent then reported as a share of the RAM.
_HEAVY = re.compile(r"\b(?:ram|memory|cpu|gpu|vram)\b.*\b(?:us(?:e|es|ed|ing|age)|hog\w*|heav\w*|intensive|eat\w*|"
                    r"most|hungry)\b|\b(?:us(?:e|es|ing)|hog\w*|heav\w*|eat\w*|hungry|intensive)\b.*\b(?:ram|memory|"
                    r"cpu|gpu|vram)\b|\bmemory[\s-]+(?:intensive|hungry|heavy)\b", re.I)
# 3.0: "how's my PC's health?", "is my computer ok?", "why is my PC so slow?", "check my PC".
_PC_HEALTH = re.compile(r"\b(?:pc|computer|laptop|system)(?:'s|s)?\s+health\b|\bhealth\s*check\b|"
                        r"\bis\s+my\s+(?:pc|computer|laptop)\s+(?:ok|okay|alright|all right|healthy|fine)\b|"
                        r"\bwhy\s+is\s+my\s+(?:pc|computer|laptop)\s+(?:so\s+)?slow\b|"
                        r"\bcheck\s+(?:up\s+on\s+)?my\s+(?:pc|computer|laptop)\b", re.I)
# 3.0: "translate for me into Spanish", "how do you say ... in French", "what does merci mean".
# 3.0: focus mode -- "focus for 45 minutes", "stop focusing", "lock in", "pomodoro".
# 3.0: clipboard history -- "what did I copy", "copy that again", "clipboard history".
# 3.0: voice notes -- "take a voice note", "my voice memos".
# 3.0: wake word tuning -- "tune the wake word", "test my mic".
_TUNE = re.compile(r"\bwake\s*word\b|\b(?:mic|microphone)\b", re.I)
# 3.0: fun mode -- "can we play a game", "I'm bored, quiz me on something".
_FUN = re.compile(r"\bfun\s+mode\b|\btrivia\b|\bquiz\b|\brock[\s,]+paper\b|\bplay\s+a\s+game\b", re.I)
# 3.0: habit streaks -- "I kept my reading going", "my streak".
_HABITS = re.compile(r"\bhabits?\b|\bstreaks?\b|\bdays?\s+in\s+a\s+row\b", re.I)
# 3.0: send to Claude Code -- "could Claude Code look at this?".
_TO_CLAUDE_CODE = re.compile(r"\bclaude[\s-]*code\b", re.I)
# 3.0: device batteries -- "how's my controller's battery", "are my earbuds charged".
_BATTERIES = re.compile(r"\bbatter(?:y|ies)\b|\b(?:charged|charge\s+left)\b", re.I)
# 3.0: game launcher -- "launch the game ...", "what games do I have".
_GAMES = re.compile(r"\b(?:play|launch|start|open|run)\b.*\b(?:game|steam|epic)\b|\b(?:what|which)\s+games\b"
                    r"|\bmy\s+games\b", re.I)
# 3.0: price tracker -- "watch the price of https://...", "tell me when it's under $250".
_PRICE_WATCH = re.compile(r"\bprices?\b.*\b(?:watch|track|drop|under|below|watching)|\b(?:watch|track)\w*\s+(?:the\s+)?prices?\b"
                          r"|\bprice\s+(?:watch|drop|alert)", re.I)
# 3.0: package tracker -- "track 1Z999AA10123456784", "stop tracking the keyboard package".
_TRACK_NUMBER = re.compile(r"\btrack(?:ing)?\b.*\d{6}|\btracking\s+number\b|\bstop\s+tracking\b.*\b(?:package|parcel)\b", re.I)
# 3.0: command history -- "show my command history", "what did I ask you yesterday?".
_ASKED_BEFORE = re.compile(r"\bcommand\s+history\b|\bmy\s+history\b|\bwhat\s+(?:did|have)\s+i\s+(?:ask(?:ed)?|said\s+to|told)\s+you\b", re.I)
# 3.0: offline mode -- "is the internet down?".
_OFFLINE = re.compile(r"\b(?:offline|internet|wi-?fi)\b", re.I)
# 3.0: crash recovery -- "did you crash?", "why did you restart?".
_CRASH = re.compile(r"\bcrash(?:ed|ing)?\b|\b(?:did|why\s+did)\s+you\s+(?:just\s+)?restart\b|\bwere\s+you\s+(?:down|offline)\b", re.I)
# 3.0: the phone drop -- "send a screenshot to my phone", "send that file to my phone".
_DROP = re.compile(r"\b(?:to|on)\s+(?:my\s+|the\s+)?phone\b|\bphone\s+drop\b|\bfrom\s+my\s+phone\b"
                   r"|\bto\s+(?:my\s+|the\s+)?(?:pc|computer)\b", re.I)
# 3.0: window layouts -- "put Chrome on the left", "save this layout as coding".
_LAYOUT = re.compile(r"\blayouts?\b|\bside\s+by\s+side\b|\bsplit\s+(?:the\s+|my\s+)?screen\b|\b(?:left|right|top|bottom)\s+half\b"
                     r"|\bsnap\b|\b(?:other|second)\s+(?:screen|monitor)\b|\bwindows?\b.*\b(?:left|right|corner|back)\b", re.I)
# 3.0: the DJ -- "be my DJ", "play something chill".
_DJ = re.compile(r"\bdj\b|\bplay\s+(?:me\s+)?something\b|\bmusic\s+for\b|\bmore\s+like\s+this\b|\bchange\s+it\s+up\b", re.I)
# 3.0: news on request -- "what's the news?", "headlines about the election".
_NEWS = re.compile(r"\b(?:news|headlines?)\b", re.I)
# 3.0: weather alerts -- "any weather alerts?", "is there a tornado warning?".
_WEATHER_ALERT = re.compile(r"\bweather\s+(?:alerts?|warnings?)\b|\b(?:storm|tornado|flood|severe\s+weather)\s+"
                            r"(?:warnings?|watch(?:es)?|alerts?)\b", re.I)
_VOICE_NOTE = re.compile(r"\b(?:voice|audio)\s+(?:notes?|memos?)\b", re.I)
_CLIPBOARD = re.compile(r"\bclipboard\b|\bcop(?:y|ied)\b.{0,30}\b(?:again|earlier|before|today|yesterday)\b|"
                        r"\bwhat\s+(?:did|have)\s+i\s+(?:just\s+)?cop(?:y|ied)\b", re.I)
_FOCUS = re.compile(r"\bfocus(?:ing|ed)?\b|\bpomodoro\b|\block\s+in\b", re.I)
_TRANSLATE = re.compile(r"\btranslat|\binterpret|\bhow\s+do\s+(?:you|i)\s+say\b|\bwhat\s+does\s+.{1,60}\s+mean\b|"
                        r"\bin\s+(?:spanish|french|german|italian|portuguese|japanese|chinese|mandarin|korean|polish|"
                        r"russian|arabic|hindi|dutch|turkish|greek|swedish|ukrainian)\b", re.I)
# 3.0: drafts you approve -- "show my drafts", "send it", "pencil in dinner Friday", "draft a reply to Sam".
_DRAFTS = re.compile(r"\bdrafts?\b|\bpencil\s+(?:in|it)\b|\b(?:send|add)\s+it\b", re.I)
# "Show my PC stats", "open the stats panel", "hide the stats".
_PC_STATS = re.compile(r"\b(?:show|open|bring\s+up|hide|close)\b.{0,20}\bstats\b|\bstats\s+panel\b", re.I)
# "Stop my phone from deleting files", "let Discord use the terminal", "what can my iPhone do?",
# "disconnect my tablet": the per-device switches (2.0 stage 8).
_DEVICE_WORD = r"(?:phone|iphone|ipad|tablet|laptop|discord|devices?|the\s+app|iphone\s+app)"
_DEVICE_RULES = re.compile(
    r"\b(?:let|allow|stop|block|prevent|forbid|disallow|unblock)\b.*\b" + _DEVICE_WORD
    + r"\b.*\b(?:from|to|use|delete|shut|run|change|edit|send|access|anything|everything|do)\b|"
    r"\b(?:disconnect|unpair|revoke)\b.*\b" + _DEVICE_WORD + r"\b|"
    r"\b" + _DEVICE_WORD + r"\b.*\b(?:allowed|permissions?|switch(?:es)?|able\s+to|can\s+(?:do|use|delete|shut|run))\b|"
    r"\bwhat\s+(?:can|may)\s+(?:my\s+|the\s+)?" + _DEVICE_WORD + r"\b|\b(?:which|what|list)\s+(?:my\s+)?devices\b", re.I)
_BUILT = re.compile(r"\b(?:is|are)\s+(?:the|my|it|they)\b.*\b(?:finished|done|ready)\b|"
                    r"\bwhat\s+did\s+you\s+(?:build|make|do)\b|\bhow(?:'s|\s+is)\s+the\s+build\b", re.I)
# The You page (2.0 stage 10): "what have you learned about me", "forget that I open Steam",
# "stop learning from my email", "what are my habits".
_ABOUT_ME = re.compile(
    r"\b(?:learn(?:ed|t|ing)?|know|noticed)\b.*\babout\s+me\b|\babout\s+me\b.*\b(?:learn|know|forget)\b|"
    r"\bmy\s+(?:habits?|routines?|profile|digital\s+twin)\b|\byou\s+page\b|"
    r"\b(?:stop|start|don'?t|do\s+not|quit)\s+learning\b|"
    r"\bforget\s+(?:that|how|when)\s+i\s+(?:usually\s+|always\s+)?(?:open|use|ask|start|play|work|check)\b", re.I)
_MY_TEAMS = re.compile(r"\b(?:my|favou?rite|sports?)\s+teams?\b|\b(?:score|scores)\b.*\b(?:game|match|team)\b", re.I)
# Reliability (2.0 stage 11): "when was the last backup", "are my backups working",
# "back up your data", "is anything wrong with you".
_BACKUPS = re.compile(
    r"\bback(?:ups?|ed\s+up|ing\s+up|\s+up)\b(?!.*\b(?:project|game|app|site|code|repo|folder|photos?|files?)\b)|"
    r"\b(?:is|are)\s+(?:anything|something)\s+wrong\s+with\s+(?:you|orion)\b|\bdatabase\s+(?:check|ok|healthy|damaged)\b",
    re.I)
# The browser section (2.0 spec 5): bookmarks, history, downloads, fake-site checks.
_BOOKMARKS = re.compile(r"\bbookmark(?:s|ed)?\b|\bfavou?rites?\s+(?:folder|bar)\b", re.I)
_HISTORY = re.compile(r"\b(?:browser|browsing|chrome|edge|web)\s+history\b|\bsite\b.*\bi\s+(?:looked\s+at|visited|was\s+on)\b"
                      r"|\bwhen\s+did\s+i\s+(?:last\s+)?visit\b", re.I)
_DOWNLOADED = re.compile(r"\bdownload(?:s|ed)?\b", re.I)
_FAKE_SITE = re.compile(r"\b(?:phishing|scam\s+site|fake\s+site|look-?alike)\b"
                        r"|\bis\s+(?:this|that|the)?\s*(?:site|website|link|page|[\w-]+\.[a-z]{2,})\s+(?:safe|legit|real|a\s+scam|fake)\b",
                        re.I)
# The personal assistant (2.0 spec 9): important mail, packages, clashes, time, reaching the owner.
_IMPORTANT_MAIL = re.compile(r"\b(?:important|urgent|big)\s+(?:e-?mails?|mail)\b|\bsummar(?:y|i[sz]e)\b.*\b(?:inbox|e-?mails?|mail)\b"
                             r"|\bimportant\b.*\binbox\b|\bwatch(?:ing)?\s+my\s+(?:e-?mail|inbox|mail)\b", re.I)
_PACKAGES = re.compile(r"\b(?:packages?|parcels?|deliveries|shipments?)\b|\bwhere(?:'s|\s+is)\s+my\s+order\b"
                       r"|\btracking\s+(?:number|info)\b|\b(?:arriving|being\s+delivered)\s+today\b", re.I)
_CLASHES = re.compile(r"\bclash(?:es)?\b|\bdouble[- ]book(?:ed|ings?)\b|\b(?:calendar|schedule)\s+conflicts?\b", re.I)
_TIME_WENT = re.compile(r"\bwhere\s+(?:did|has|does)\s+(?:all\s+)?my\s+time\s+go(?:ne)?\b|\btime\s+(?:per|by)\s+(?:project|app)\b"
                        r"|\bhow\s+(?:much\s+time|long)\s+(?:did|have)\s+i\s+(?:spen[dt]|work(?:ed)?)\b", re.I)
_REACH_OUT = re.compile(r"\b(?:stop|don'?t)\s+(?:calling|ringing|texting|messaging)\s+me\b|\bquiet\s+hours\b"
                        r"|\b(?:call|ring)\s+me\s+again\b|\bhow\s+(?:will|do)\s+you\s+(?:reach|contact)\s+me\b"
                        r"|\breach(?:ing)?[\s-]*out\b|\b(?:text|message)\s+me\s+when\b", re.I)
_OVERNIGHT = re.compile(r"\bovernight\b|\bin\s+the\s+cloud\b|\b(?:shut|shutting)\s+down\b"
                        r"|\b(?:turn|switch)(?:ing)?\s+(?:off\s+)?(?:the\s+|my\s+)?(?:pc|computer)(?:\s+off)?\b", re.I)
_CLAIM = re.compile(r"\bfact[\s-]?check|\bis\s+it\s+(?:really\s+)?true\b|\bverify\s+(?:that|the\s+claim)"
                    r"|\bcheck\s+(?:this|the|that)\s+claim|\bis\s+(?:this|that)\s+(?:claim\s+)?true\b|\bdebunk", re.I)
_SHEET = re.compile(r"\b(?:spreadsheet|excel|xlsx|xlsm|csv|tsv|workbook)\b|\.xlsx?\b|\.csv\b", re.I)
_PAST_RESEARCH = re.compile(r"\b(?:my|the|your|saved|past|old)\s+research\b|\bresearched\b|\bresearch\s+(?:history|report)", re.I)
_HOW_LONG = re.compile(r"\bhow\s+(?:long|much\s+longer|many\s+(?:days|weeks|months|sleeps))\b"
                       r".*\b(?:until|till|til|before|left)\b", re.I)

# "I'm back", "im home", "I am back", "I've returned" -- said on walking in.
_ARRIVAL = re.compile(
    r"\b(?:i\s*'?m|i\s+am|we\s*'?re|we\s+are)\s+(?:back|home)\b"
    r"|\bi\s*(?:'ve|\s+have)\s+(?:returned|come\s+back|got\s+back)\b",
    re.IGNORECASE)


def _variants(term: str) -> set:
    """A word and its obvious singular/plural forms.

    Not a stemmer -- just enough that asking about "the file called invoice"
    still reaches `find_files`, and "processes" still reaches
    `list_processes`. Exact matching missed both, which reads as the model
    being dim when it was simply never offered the tool.
    """
    forms = {term}
    if term.endswith("es") and len(term) > 4:
        forms.add(term[:-2])
    if term.endswith("s") and len(term) > 3:
        forms.add(term[:-1])
    else:
        forms.add(term + "s")
    return forms


def _words(text: str) -> set:
    import re

    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _summarise(tool: Tool, arguments: Dict[str, Any]) -> str:
    if not arguments:
        return tool.name
    parts = [f"{k}={truncate(v, 80)}" for k, v in list(arguments.items())[:4]]
    return f"{tool.name}({', '.join(parts)})"
