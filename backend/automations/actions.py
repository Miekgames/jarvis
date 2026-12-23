"""
The action vocabulary.

Schedules, automations, custom commands and modes all express "do this" using
the same action objects, so a capability added here is immediately available
everywhere. Every action returns a structured result -- including failures --
which is what makes the automation run history trustworthy.

    {"kind": "notify",      "title": ..., "body": ..., "priority": ..., "speak": bool}
    {"kind": "speak",       "text": ...}
    {"kind": "create_task", "name": ..., "type": ..., "params": {...}, "priority": ...}
    {"kind": "run_tool",    "tool": ..., "arguments": {...}}
    {"kind": "ai",          "prompt": ..., "purpose": ..., "notify": bool, "speak": bool}
    {"kind": "launch_app",  "name": ...}
    {"kind": "set_mode",    "mode": ...}
    {"kind": "sleep"} / {"kind": "wake"}
    {"kind": "webhook",     "url": ..., "method": ..., "body": {...}}
    {"kind": "sequence",    "actions": [...]}

Workflow steps (2.0 stage 9), usable anywhere an action is:

    {"kind": "if",      "conditions": [...], "match": "all"|"any", "then": [...], "else": [...]}
    {"kind": "approve", "question": ..., "minutes": 30}     -- asks on Discord and on screen; a no stops the run
    {"kind": "wait",    "seconds": ...}                     -- up to an hour

A test run (context["dry_run"]) checks every If for real but does nothing else,
and reports what each step would have done.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from ..core.events import Events, bus
from ..core.util import truncate

logger = logging.getLogger("jarvis.actions")


class ActionRunner:
    def __init__(self, services: Dict[str, Any]):
        self.services = services

    def _service(self, name: str):
        service = self.services.get(name)
        if service is None:
            raise RuntimeError(f"The '{name}' service isn't available.")
        return service

    # ==================================================================
    async def run(self, action: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        context = context if context is not None else {}
        kind = (action or {}).get("kind", "")
        handler = getattr(self, f"_do_{kind}", None)
        if handler is None:
            message = f"Unknown action kind '{kind}'."
            logger.warning(message)
            return {"status": "error", "kind": kind, "message": message}

        says = describe_action(action)
        if context.get("dry_run") and kind not in FLOW_KINDS:
            _step(context, says, "dry", kind)
            return {"status": "dry", "kind": kind, "says": says}

        _step(context, says, "running", kind)
        started = time.monotonic()
        try:
            from ..security.context import acting_for
            from ..security.device_permissions import TASK_KEY

            with acting_for((action or {}).get(TASK_KEY)):
                result = await handler(action, context)
            out = {"status": "ok", "kind": kind, "says": says, **(result or {})}
        except asyncio.CancelledError:
            _step(context, says, "stopped", kind)
            raise
        except Exception as exc:
            logger.exception("action '%s' failed", kind)
            out = {"status": "error", "kind": kind, "says": says, "message": f"{type(exc).__name__}: {exc}"}
        out["ms"] = int((time.monotonic() - started) * 1000)
        _step(context, says, out["status"], kind)
        return out

    async def run_all(self, actions: List[Dict[str, Any]], context: Optional[Dict[str, Any]] = None
                      ) -> List[Dict[str, Any]]:
        context = context if context is not None else {}
        results = []
        for action in actions or []:
            result = await self.run(action, context)
            results.append(result)
            if result["status"] == "stopped":
                break
            if result["status"] == "error" and (action or {}).get("stop_on_error", True):
                break
        return results

    # ==================================================================
    # workflow steps
    # ==================================================================
    async def _do_if(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        from .conditions import passes

        met = await passes(action.get("conditions") or [], context.get("event_data"),
                           self.services.get("settings_store"), self.services.get("metrics"),
                           match=action.get("match", "all"))
        branch = "then" if met else "else"
        results = await self.run_all(action.get(branch) or [], context)
        return {"branch": branch, "results": results, **_carried(results)}

    async def _do_approve(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """Stop and ask the owner -- on Discord and on the JARVIS screen; whichever answers first."""
        question = (action.get("question") or "Carry on?").strip()
        if context.get("dry_run"):
            return {"status": "dry", "would_ask": question}       # a test run asks nothing
        confirmations = self._service("confirmations")
        name = context.get("automation_name") or "an automation"
        minutes = max(1, min(int(action.get("minutes") or 30), 240))
        approved = await confirmations.request(
            tool="automation_approval",
            summary=f"Automation “{name}”: {question}",
            detail={"approve_on": "discord", "automation_id": context.get("automation_id"),
                    "run_id": context.get("run_id")},
            risk="medium",
            timeout=minutes * 60.0,
            always=True,
            source="automation",
        )
        if not approved:
            return {"status": "stopped", "approved": False,
                    "message": "Not approved (you said no, or there was no answer in time), so it stopped here."}
        return {"approved": True}

    async def _do_wait(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        seconds = max(0.0, min(float(action.get("seconds") or 0), 3600.0))
        if context.get("dry_run"):
            return {"status": "dry", "would_wait_s": seconds}
        await asyncio.sleep(seconds)
        return {"waited_s": seconds}

    # ==================================================================
    async def _do_notify(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        notifications = self._service("notifications")
        record = await notifications.create(
            title=action.get("title", "JARVIS"),
            body=action.get("body", ""),
            priority=action.get("priority", "normal"),
            source=action.get("source", context.get("source", "automation")),
            action=action.get("action"),
        )
        if action.get("speak"):
            await self._speak(f"{action.get('title', '')}. {action.get('body', '')}".strip())
        shown = False
        if action.get("desktop") and not self._hushed():
            # Reaches the owner with no JARVIS tab open.
            from ..integrations import windows_toast

            shown = await windows_toast.show(f"JARVIS · {action.get('title', 'Reminder')}",
                                             action.get("body", ""))
        return {"notification_id": record.get("id"), "windows_notification": shown}

    async def _do_speak(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        text = action.get("text", "")
        await self._speak(text)
        return {"spoken": truncate(text, 120)}

    def _hushed(self) -> bool:
        """Show mode: reminders aren't read out, or popped up, in front of somebody else. They wait in the bell."""
        from ..services import show_mode

        return show_mode.is_on(self.services.get("settings_store"))

    async def _speak(self, text: str) -> None:
        """Speaking happens in the browser (that's where the speakers are), so
        this publishes an event the dashboard picks up."""
        if not text or self._hushed():
            return
        bus.publish(Events.SPEAKING_START, {"text": text, "source": "automation"}, source="voice")

    async def _do_create_task(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        engine = self._service("tasks")
        record = await engine.create(
            name=action.get("name") or action.get("type", "Background task"),
            task_type=action.get("type", "agent"),
            params=action.get("params", {}),
            description=action.get("description", ""),
            priority=action.get("priority", "normal"),
            schedule_id=context.get("schedule_id"),
        )
        return {"task_id": record["id"], "task_name": record["name"]}

    async def _do_brain(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """The morning brief, evening wrap-up or weekly review, delivered."""
        done = await self._service("brain").deliver(action.get("which", "morning"))
        return {"which": done["which"], "chars": len(done["text"])}

    async def _do_loop(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """One round of a loop: a reminder, or a job run as if said -- if it's
        within the loop's hours, not paused, and JARVIS is awake."""
        loops = self._service("loops")
        loop = await loops.due(action.get("loop_id", ""))
        if loop is None:
            return {"skipped": True}
        what = loop["what"]
        if loop["kind"] == "command":
            from ..services.loops import NOTHING, QUIET_ASK

            # A repeating job speaks up only when there's something to say.
            done = await self._do_command({"text": what + QUIET_ASK, "title": f"🔁 {truncate(what, 70)}",
                                           "notify": False}, context)
            reply = (done.get("reply") or "").strip()
            if reply and NOTHING not in reply.upper():
                notifications = self.services.get("notifications")
                if notifications is not None:
                    await notifications.create(title=f"🔁 {truncate(what, 80)}", body=reply[:900],
                                               priority="normal", source="loop")
                return {**done, "told": True}
            return {**done, "told": False}
        return await self._do_notify({"title": f"🔁 {what[:1].upper()}{what[1:]}", "body": "",
                                      "priority": "normal", "source": "reminder", "desktop": True}, context)

    async def _do_command(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """Something said, run as if the owner said it ("tell me the weather"), with
        the answer as a notification -- so anything JARVIS understands can be automated."""
        orchestrator = self._service("orchestrator")
        text = (action.get("text") or "").strip()
        if not text:
            return {"status": "error", "message": "No command to run."}
        conversation = await orchestrator.ensure_conversation(action.get("conversation_id"))
        reply, failed = "", False
        async for event in orchestrator.chat(text, conversation_id=conversation, source="automation"):
            if event.get("type") == "final":
                reply = event.get("text") or reply
            elif event.get("type") == "error":
                reply, failed = f"That didn't work: {event.get('error')}", True
        notifications = self.services.get("notifications")
        if notifications is not None and reply and action.get("notify", True):
            await notifications.create(title=truncate(action.get("title") or text, 80), body=reply[:900],
                                       priority=action.get("priority", "normal"), source="automation")
        if failed:
            # Never "ran" when it didn't: the run's history and a routine's report say it failed (3.0).
            return {"status": "error", "ran": text, "reply": truncate(reply, 1500), "message": truncate(reply, 500)}
        return {"ran": text, "reply": truncate(reply, 1500)}

    async def _do_run_tool(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        registry = self._service("registry")
        result = await registry.dispatch(
            action.get("tool", ""),
            action.get("arguments", {}) or {},
            task_id=context.get("task_id"),
        )
        return {"ok": result.ok, "message": truncate(result.message or result.to_model_string(), 500)}

    async def _do_ai(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        orchestrator = self._service("orchestrator")
        answer = await orchestrator.ask(
            action.get("prompt", ""), purpose=action.get("purpose", "fast")
        )
        if action.get("notify", True):
            await self._service("notifications").create(
                title=action.get("title", "JARVIS"),
                body=truncate(answer, 900),
                priority=action.get("priority", "normal"),
                source="automation",
            )
        if action.get("speak"):
            await self._speak(answer)
        return {"answer": truncate(answer, 2000)}

    async def _do_launch_app(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        registry = self._service("registry")
        result = await registry.dispatch("launch_app", {"name": action.get("name", "")})
        return {"ok": result.ok, "message": result.message}

    async def _do_set_mode(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        modes = self._service("modes")
        record = await modes.activate(action.get("mode", "normal"))
        return {"mode": record.get("key")}

    async def _do_sleep(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        await self._service("presence").sleep(reason=action.get("reason", "automation"))
        return {"sleeping": True}

    async def _do_wake(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        await self._service("presence").wake(reason=action.get("reason", "automation"))
        return {"sleeping": False}

    async def _guarded(self, name: str, arguments: Dict[str, Any], permission: str, risk: str,
                       summary: str, context: Dict[str, Any]) -> Optional[str]:
        """The Security Guardian's say on a step that doesn't go through a tool, as every tool
        call gets it: None to go ahead, or why not. (Lockdown, secrets leaving the PC, and the
        owner's OK when the Guardian wants it.)"""
        guardian = self.services.get("guardian")
        if guardian is None:
            return None
        verdict = await guardian.check(name, arguments, permission, risk, task_id=context.get("task_id"))
        if verdict.action == "block":
            return f"🛡️ The Security Guardian blocked this: {verdict.why.rstrip('.')}."
        if verdict.action == "ask":
            confirmations = self.services.get("confirmations")
            if confirmations is None:
                return f"🛡️ The Security Guardian wants your OK first ({verdict.why.rstrip('.')})."
            approved = await confirmations.request(
                tool=name, summary=f"🛡️ The Security Guardian wants your OK: {verdict.why.rstrip('.')}.\n\n{summary}",
                detail={"arguments": arguments, "category": "automations"}, risk=risk, always=True,
                source="automation")
            if not approved:
                return "You didn't approve it, so it wasn't sent."
        return None

    async def _do_webhook(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        import httpx
        from urllib.parse import urlsplit

        url = action.get("url", "")
        if not url.startswith(("http://", "https://")):
            raise ValueError("Webhook URL must be http(s).")
        method = (action.get("method") or "POST").upper()
        # Data leaving the PC: checked like any tool that sends something (2.0 security). Header
        # values aren't shown to the check -- a token for the owner's own service belongs there.
        host = urlsplit(url).hostname or url[:80]
        why_not = await self._guarded(
            "automation_webhook",
            {"url": url, "method": method, "body": action.get("body"),
             "headers": sorted((action.get("headers") or {}).keys())},
            "web.fetch", "medium", f"An automation wants to send a web request ({method}) to {host}.", context)
        if why_not:
            raise PermissionError(why_not)
        audit = self.services.get("audit")
        if audit is not None:
            try:
                await audit.record("automation.webhook", subject=host, detail={"method": method})
            except Exception:
                logger.debug("audit failed", exc_info=True)
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.request(
                method, url, json=action.get("body"), headers=action.get("headers")
            )
        return {"status_code": response.status_code, "body": truncate(response.text, 500)}

    async def _do_sequence(self, action: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        results = await self.run_all(action.get("actions", []), context)
        failures = [r for r in results if r["status"] == "error"]
        return {"steps": len(results), "failed": len(failures), "results": results,
                **({"status": "stopped"} if any(r["status"] == "stopped" for r in results) else {})}


# Steps that hold other steps or only decide: a test run goes into them (an approval and a
# wait only say what they would do).
FLOW_KINDS = {"if", "sequence", "approve", "wait"}


def _carried(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A branch that stopped, or failed, makes the If step say so too."""
    if any(r.get("status") == "stopped" for r in results):
        return {"status": "stopped"}
    if any(r.get("status") == "error" for r in results):
        return {"status": "error", "message": next(r.get("message", "") for r in results if r.get("status") == "error")}
    return {}


def _step(context: Dict[str, Any], says: str, status: str, kind: str) -> None:
    """Tell whoever is watching this run (the automation engine) which step it's on."""
    watcher: Optional[Callable[..., None]] = context.get("on_step")
    if watcher is None:
        return
    try:
        watcher(says, status, kind)
    except Exception:
        logger.debug("step watcher failed", exc_info=True)


# ---------------------------------------------------------------------------
# Human-readable rendering -- used by the automation builder preview so the
# user sees exactly what will happen before enabling anything.
# ---------------------------------------------------------------------------
def describe_action(action: Dict[str, Any]) -> str:
    kind = (action or {}).get("kind", "?")
    if kind == "notify":
        return f"Send a {action.get('priority', 'normal')}-priority notification: \"{action.get('title', '')}\""
    if kind == "speak":
        return f"Say aloud: \"{truncate(action.get('text', ''), 80)}\""
    if kind == "create_task":
        return f"Start a background '{action.get('type', 'agent')}' task: {action.get('name', '')}"
    if kind == "command":
        if action.get("chain") or action.get("notify") is False:
            return f"do “{action.get('text', '')}”"           # a routine's step: its answer comes at the end
        return f"do “{action.get('text', '')}” and tell you the answer"
    if kind == "run_tool" and action.get("tool") == "open_site":
        return f"Open {str((action.get('arguments') or {}).get('address', '?')).replace('https://', '')}"
    if kind == "run_tool":
        return f"Run the {action.get('tool', '?')} tool"
    if kind == "ai":
        return f"Ask the AI: \"{truncate(action.get('prompt', ''), 80)}\""
    if kind == "launch_app":
        return f"Open {action.get('name', '?')}"
    if kind == "set_mode":
        return f"Switch to {action.get('mode', '?')} mode"
    if kind == "sleep":
        return "Put JARVIS to sleep"
    if kind == "wake":
        return "Wake JARVIS"
    if kind == "webhook":
        return f"Call {action.get('method', 'POST')} {action.get('url', '?')}"
    if kind == "sequence":
        return "Run in order: " + "; ".join(describe_action(a) for a in action.get("actions", []))
    if kind == "if":
        from .conditions import describe as describe_condition

        joiner = " or " if action.get("match") == "any" else " and "
        test = joiner.join(describe_condition(c) for c in action.get("conditions") or []) or "always"
        then = "; ".join(describe_action(a) for a in action.get("then") or []) or "nothing"
        text = f"If {test}: {then}"
        if action.get("else"):
            text += f"; otherwise: {'; '.join(describe_action(a) for a in action['else'])}"
        return text
    if kind == "approve":
        return f"Ask you first: “{action.get('question') or 'Carry on?'}” (a no stops it)"
    if kind == "wait":
        seconds = int(float(action.get("seconds") or 0))
        return f"Wait {seconds // 60} minute{'s' if seconds // 60 != 1 else ''}" if seconds >= 60 and seconds % 60 == 0 \
            else f"Wait {seconds} second{'s' if seconds != 1 else ''}"
    if kind == "brain":
        return {"morning": "Give you the morning brief", "evening": "Give you the evening wrap-up",
                "weekly": "Give you the weekly review"}.get(action.get("which", "morning"), "Give you a briefing")
    if kind == "loop":
        return "One round of a repeating job"
    return f"Unknown action '{kind}'"


ACTION_KINDS = [
    "notify", "speak", "command", "create_task", "run_tool", "ai",
    "launch_app", "set_mode", "sleep", "wake", "webhook", "sequence", "brain",
    "if", "approve", "wait",
]
