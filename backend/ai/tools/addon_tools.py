"""Self-upgrade by chat (3.0, idea 67): services/addon_builder.py.

"build an add-on that tells me the moon phase", "teach yourself to convert recipes", "stop the add-on",
"yep" / "install it" (only while the built add-on waits for an answer), "not now", "build it anyway",
"change the moon-phase add-on to show tomorrow too", "remove the moon-phase add-on".

Installing needs the owner's own yes: their words (a one-time ticket made by JARVIS's word matcher when they say
it, which the model never sees) or the card's Install button. The model asking to install gets a no."""
from __future__ import annotations

import re
import secrets
import time
from typing import Any, Dict, Optional, Tuple

from .registry import Risk, ToolRegistry, fail, ok

ASK_FOR_S = 10 * 60            # the build question (a long card to read) waits ten minutes for an answer
READY_FOR_S = 30 * 60          # "yep" means install for half an hour after the card came up
_tickets: Dict[str, float] = {}

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis))+$", re.I)          # not "now": "not now" is an answer
_BUILD = re.compile(r"(?:build|make|write|create)\s+(?:me\s+|yourself\s+)?(?:an?\s+)?(?:new\s+)?(?:add-?on|plugin)\s+"
                    r"(?:that|which|to|for)\s+(.{4,300})|(?:upgrade|teach)\s+yourself\s+to\s+(.{4,300})", re.I)
_ANYWAY = re.compile(r"build\s+it\s+anyway|make\s+(?:the\s+)?add-?on\s+anyway|build\s+the\s+add-?on\s+anyway", re.I)
_STOP = re.compile(r"stop\s+(?:building\s+)?(?:the\s+|that\s+)?(?:add-?on|build|plugin)(?:\s+build)?|cancel\s+the\s+add-?on", re.I)
_YES = re.compile(r"(?:yes|yeah|yep|yup|sure|ok(?:ay)?|do\s+it|go\s+ahead|install\s+it|install\s+(?:the\s+)?add-?on|"
                  r"put\s+it\s+in)(?:[\s,!.]+(?:please|jarvis|install\s+it|go\s+ahead|do\s+it|now))*", re.I)
_NOT_NOW = re.compile(r"not\s+now|no\s+thanks?|don'?t\s+install\s+it|leave\s+it(?:\s+for\s+now)?|maybe\s+later", re.I)
_CHANGE = re.compile(r"change\s+(?:the\s+|my\s+)?([a-z0-9][a-z0-9 -]{0,30}?)\s+(?:add-?on|plugin)\s+(?:so\s+it|to)\s+(.{4,300})",
                     re.I)
_REMOVE = re.compile(r"(?:remove|uninstall|get\s+rid\s+of|delete)\s+(?:the\s+|my\s+)?([a-z0-9][a-z0-9 -]{0,30}?)\s+(?:add-?on|plugin)",
                     re.I)


def _slug(words: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", words.lower()))[:30]


def ticket() -> str:
    """One install, for the owner's own words: made here, used once, never shown to the model."""
    now = time.time()
    for old in [t for t, at in _tickets.items() if now - at > 120]:
        _tickets.pop(old, None)
    made = secrets.token_hex(12)
    _tickets[made] = now
    return made


def _spend(made: str) -> bool:
    return bool(made) and _tickets.pop(made, None) is not None and True


def addon_said(message: str, builder: Any) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    said = _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")
    if not said:
        return None
    job = (builder.job if builder is not None else None) or {}
    waiting = job.get("status") == "ready" and time.time() - float(job.get("ready_at") or 0) < READY_FOR_S
    if waiting and _YES.fullmatch(said):
        return "install_addon", {"ticket": ticket()}
    if waiting and _NOT_NOW.fullmatch(said):
        return "addon_not_now", {}
    if job.get("status") == "kept" and re.fullmatch(r"install\s+(?:the\s+|that\s+)?add-?on|install\s+it", said, re.I):
        return "install_addon", {"ticket": ticket()}
    if _STOP.fullmatch(said):
        return "stop_addon", {}
    if job.get("status") == "existing" and _ANYWAY.fullmatch(said):
        return "build_addon", {"ask": job.get("ask", ""), "anyway": True}
    found = _CHANGE.fullmatch(said)
    if found:
        return "change_addon", {"name": _slug(found.group(1)), "ask": found.group(2).strip()}
    found = _REMOVE.fullmatch(said)
    if found:
        return "remove_addon", {"name": _slug(found.group(1))}
    found = _BUILD.fullmatch(said)
    if found:
        return "build_addon", {"ask": (found.group(1) or found.group(2)).strip()}
    return None


def register(registry: ToolRegistry) -> None:
    async def _start(ctx, ask: str, anyway: bool, change: str = ""):
        builder = ctx.get("addon_builder")
        if builder is None:
            return fail("Building add-ons isn't available.")
        if builder.busy():
            return fail("An add-on is already being built. Say “stop the add-on” to stop it.")
        from ...services.addon_builder import name_for

        what = (f"change your {change} add-on: “{ask}”" if change else f"build an add-on that {ask}")
        folder = change or name_for(ask)
        confirmations = ctx.get("confirmations")
        question = (f"Have Claude Code {what}?\n\nIt works in a folder of its own ({folder}), with Python's standard "
                    "library only and nothing installed, and JARVIS tests it. You'll see what it built, what it can "
                    "reach and the words to say before anything is installed.")
        if confirmations is None:
            return fail("You didn't OK it, so nothing was built.")
        asked_at = time.monotonic()
        if not await confirmations.request(tool="build_addon", risk=Risk.HIGH, always=True, summary=question,
                                           detail={"ask": ask, "change": change}, timeout=ASK_FOR_S):
            if time.monotonic() - asked_at >= ASK_FOR_S - 1:
                return fail(f"The question waited {ASK_FOR_S // 60} minutes without an answer, so nothing was built. "
                            "Ask again when you're ready.")
            return fail("You said no, so nothing was built.")
        try:
            view = await builder.build(ask, anyway=anyway, change=change)
        except (ValueError, KeyError) as exc:
            return fail(str(exc))
        return ok(view, "Claude Code is building it: the progress window is on the screen. "
                        "Say “stop the add-on” to stop it; nothing is installed without your yes.")

    @registry.add(
        "build_addon",
        "Self-upgrade: have Claude Code build a new JARVIS add-on (a plugin) that does what the owner asks, in a "
        "folder of its own; JARVIS tests it and shows it, and installs it only after the owner's yes. "
        "anyway: build it even though JARVIS can already do it. Asks first.",
        {"type": "object", "properties": {"ask": {"type": "string"}, "anyway": {"type": "boolean"}}, "required": ["ask"]},
        permission="code.delegate",
        category="add-on addon plugin self-upgrade upgrade yourself teach yourself new skill build claude code",
        timeout=ASK_FOR_S + 60.0,            # the question waits up to ten minutes (not the usual 120 s)
    )
    async def build_addon(ctx, ask: str = "", anyway: bool = False):
        return await _start(ctx, ask, anyway)

    @registry.add(
        "change_addon",
        "Have Claude Code change one of the owner's add-ons (a new build from it; installed only after their yes).",
        {"type": "object", "properties": {"name": {"type": "string"}, "ask": {"type": "string"}},
         "required": ["name", "ask"]},
        permission="code.delegate",
        category="add-on addon plugin change update",
        timeout=ASK_FOR_S + 60.0,            # the question waits up to ten minutes (not the usual 120 s)
    )
    async def change_addon(ctx, name: str = "", ask: str = ""):
        return await _start(ctx, ask, False, change=_slug(name))

    @registry.add(
        "stop_addon",
        "Stop the add-on that's being built. Nothing is installed.",
        {"type": "object", "properties": {}},
        category="add-on addon stop build",
    )
    async def stop_addon(ctx):
        builder = ctx.get("addon_builder")
        if builder is None or not builder.busy():
            return ok({}, "No add-on is being built.")
        builder.stop()
        return ok({}, "Stopping it. Nothing will be installed.")

    @registry.add(
        "install_addon",
        "Install the add-on that was just built and tested. Only the owner's own yes installs it: their words, or "
        "the Install button. Never call this yourself.",
        {"type": "object", "properties": {"ticket": {"type": "string"}}},
        category="add-on addon install",
    )
    async def install_addon(ctx, ticket: str = ""):
        builder = ctx.get("addon_builder")
        if builder is None:
            return fail("Building add-ons isn't available.")
        if not _spend(ticket):
            return fail("Add-ons are only installed when you say so yourself: say “yep” or press Install.")
        try:
            view = await (builder.install_kept() if (builder.job or {}).get("status") == "kept" else builder.install())
        except (ValueError, KeyError) as exc:
            return fail(str(exc))
        job = view.get("job") or {}
        if job.get("status") != "installed":
            return fail(job.get("message") or "It wasn't installed.")
        words = ((job.get("card") or {}).get("grid") or {}).get("you_can_say") or []
        tail = f" Try “{words[0]}”." if words and not words[0].startswith("(") else ""
        return ok(view, f"{job['message']}{tail} You can turn it off or remove it any time.")

    @registry.add(
        "addon_not_now",
        "Don't install the add-on that was just built; keep it to install later.",
        {"type": "object", "properties": {}},
        category="add-on addon not now later",
    )
    async def addon_not_now(ctx):
        builder = ctx.get("addon_builder")
        try:
            view = await builder.not_now()
        except (AttributeError, ValueError) as exc:
            return fail(str(exc) or "There's no add-on waiting.")
        return ok(view, "Not installed. It's kept: say “install the add-on” when you want it.")

    @registry.add(
        "remove_addon",
        "Remove one of the owner's add-ons: turned off and moved to the removed add-ons folder (kept, not deleted).",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        category="add-on addon plugin remove uninstall",
    )
    async def remove_addon(ctx, name: str = ""):
        builder = ctx.get("addon_builder")
        if builder is None:
            return fail("Add-ons aren't available.")
        try:
            done = await builder.remove(_slug(name))
        except KeyError:
            return fail(f"There's no add-on called {name}.")
        return ok(done, f"Removed the {done['removed']} add-on. It's kept in the removed add-ons folder, not deleted.")


__all__ = ["register", "addon_said", "ticket"]
