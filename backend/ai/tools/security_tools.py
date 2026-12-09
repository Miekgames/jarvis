"""The Security Guardian, by saying it: lock down, unlock, what has it stopped?"""
from __future__ import annotations

import re

from ...core.util import truncate
from .registry import ToolRegistry, fail, ok

# Said plainly, these run at once without the model -- stopping must always work.
LOCKDOWN_SAID = re.compile(r"(?:jarvis[,\s]+)?(?:lock\s*(?:yourself\s+)?down|lockdown|emergency\s+(?:stop|lockdown)|"
                           r"freeze(?:\s+(?:yourself|everything|now|jarvis))?|kill\s+switch)(?:\s+now)?(?:\s+please)?",
                           re.I)
UNLOCK_SAID = re.compile(r"(?:jarvis[,\s]+)?(?:unlock(?:\s+yourself)?|unfreeze|end\s+(?:the\s+)?lockdown|"
                         r"lift\s+(?:the\s+)?lockdown)(?:\s+now)?(?:\s+please)?", re.I)
STATUS_SAID = re.compile(r"(?:what'?s\s+(?:the\s+)?|show\s+(?:me\s+)?(?:the\s+)?)?security\s+(?:status|report|events)"
                         r"|what\s+has\s+the\s+(?:security\s+)?guardian\s+(?:done|blocked|stopped)"
                         r"|(?:are\s+you|is\s+jarvis)\s+locked\s+down", re.I)


def security_said(message: str):
    said = " ".join((message or "").strip().rstrip("?!.").split())
    if LOCKDOWN_SAID.fullmatch(said):
        return "security_lockdown", {"reason": "the owner said so"}
    if UNLOCK_SAID.fullmatch(said):
        return "security_unlock", {}
    if STATUS_SAID.fullmatch(said):
        return "security_status", {}
    return None


def _only_at_the_pc(ctx, arguments):
    """Before any approval card: from the phone or Discord, unlocking is refused outright."""
    from ...security.context import is_local

    guardian = ctx.get("guardian")
    if guardian is not None and guardian.locked and not is_local():
        return fail("JARVIS can only be unlocked at the PC itself: type or say “unlock” there.")
    return arguments


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "security_lockdown",
        "Lock JARVIS down at once: stop background tasks, unattended work and calls, and allow only reading "
        "and stopping things until the owner unlocks it at the PC. 'lock down', 'emergency stop', 'freeze'. "
        "Always allowed, from any device.",
        {"type": "object", "properties": {"reason": {"type": "string"}}},
        category="security lockdown emergency stop freeze guardian",
    )
    async def security_lockdown(ctx, reason: str = ""):
        guardian = ctx.get("guardian")
        if guardian is None:
            return fail("The Security Guardian isn't running.")
        state = await guardian.lockdown(reason or "the owner asked", by="owner")
        stopped = state.get("stopped") or []
        return ok(state, "🛡️ Locked down." + (f" Stopped: {'; '.join(stopped)}." if stopped else "")
                  + " Only reading and stopping things works now. Say “unlock” at the PC to undo it.")

    @registry.add(
        "security_unlock",
        "End a lockdown. Only works from the PC itself (typed there, or said to its wake word), never from "
        "the phone or Discord.",
        {"type": "object", "properties": {}},
        risk="high",
        confirm_summary=lambda a: "Unlock JARVIS and let it act again?",
        category="security unlock unfreeze lockdown guardian",
        prepare=_only_at_the_pc,
    )
    async def security_unlock(ctx):
        from ...security.context import is_local

        guardian = ctx.get("guardian")
        if guardian is None:
            return fail("The Security Guardian isn't running.")
        if not guardian.locked:
            return ok({"locked": False}, "JARVIS isn't locked down.")
        try:
            await guardian.unlock(by="owner", local=is_local())
        except PermissionError as exc:
            return fail(f"{exc} Ask at the PC, or use the Security panel there.")
        return ok({"locked": False}, "🛡️ Unlocked. I can act again.")

    @registry.add(
        "security_status",
        "What the Security Guardian has done: whether JARVIS is locked down, and the actions it blocked or "
        "asked about lately, with why. 'security status', 'what has the guardian blocked?'.",
        {"type": "object", "properties": {"limit": {"type": "integer"}}},
        category="security status guardian blocked events report",
    )
    async def security_status(ctx, limit: int = 8):
        guardian = ctx.get("guardian")
        if guardian is None:
            return fail("The Security Guardian isn't running.")
        status = await guardian.status()
        events = await guardian.events(max(1, min(int(limit or 8), 30)))
        lines = [("🛡️ **Locked down** since " + status["since"][:16].replace("T", " ") + f": {status['reason']}."
                  if status["locked"] else "🛡️ The Security Guardian is watching every action"
                  + ("." if status["ai"] else " (fixed rules only; its AI is off)."))]
        week = status.get("week") or {}
        if week:
            lines.append("This week: " + ", ".join(f"{n} {kind}" for kind, n in sorted(week.items())) + ".")
        if events:
            lines.append("Lately:")
            lines += [f"- {e['ts'][5:16].replace('T', ' ')} — {truncate(e['summary'], 140)}" for e in events]
        else:
            lines.append("Nothing blocked or questioned yet.")
        return ok({"status": status, "events": events}, "\n".join(lines))

    @registry.add(
        "guardian_ai",
        "Switch the Security Guardian's own AI review on or off. The fixed rules always apply; turning the "
        "AI off asks first.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        category="security guardian ai review",
        risk_for=lambda ctx, a: "low" if a.get("on") else "high",
    )
    async def guardian_ai(ctx, on: bool):
        guardian = ctx.get("guardian")
        if guardian is None:
            return fail("The Security Guardian isn't running.")
        await guardian.set_ai(bool(on))
        return ok({"ai": bool(on)}, "The Guardian's AI review is " + ("on." if on else
                  "off. The fixed rules still check every action."))
