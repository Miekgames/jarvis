"""Updating JARVIS itself, for a copy installed from the download (services/jarvis_update.py).

"is there a new version of JARVIS?", "update JARVIS" (asked first, every time), "stop telling me about
new versions". Not for the other apps on the PC -- that's check_updates / install_updates (winget).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_ME = r"(?:you|yourself|jarvis)"
_NEW = r"(?:new|newer|newest|latest)"
_CHECK = re.compile(
    rf"(?:is\s+there|are\s+there|is\s+there\s+going\s+to\s+be)\s+(?:an?\s+|any\s+)?(?:{_NEW}\s+)?"
    rf"(?:version|update|release)s?\s+(?:of|for)\s+{_ME}(?:\s+out)?(?:\s+yet)?"
    rf"|(?:is\s+there|are\s+there)\s+(?:an?\s+|any\s+)?(?:new\s+)?jarvis\s+(?:updates?|versions?|releases?)(?:\s+out)?"
    rf"|(?:check|look)\s+(?:for|if\s+there(?:'s|\s+is)\s+an?)\s+(?:an?\s+|any\s+)?(?:new\s+)?(?:jarvis|your)\s+"
    rf"(?:updates?|versions?)|(?:check|look)\s+for\s+(?:an?\s+|any\s+)?updates?\s+(?:to|for)\s+{_ME}"
    rf"|(?:check\s+if\s+)?(?:are\s+you|is\s+jarvis|you'?re|jarvis\s+is)\s+up\s+to\s+date"
    rf"|any\s+(?:new\s+)?jarvis\s+updates?|do\s+you\s+need\s+(?:an?\s+|to\s+)?updat(?:e|ing)", re.I)
_INSTALL = re.compile(
    rf"(?:update|upgrade)\s+{_ME}(?:\s+to\s+(?:the\s+)?{_NEW}(?:\s+version)?(?:\s+of\s+{_ME})?)?"
    rf"|(?:install|get|download)\s+(?:the\s+|a\s+)?(?:{_NEW}\s+)?(?:jarvis\s+)?(?:update|version|release)"
    rf"(?:\s+(?:of|for)\s+{_ME})?|(?:install|get)\s+(?:the\s+)?{_NEW}\s+jarvis", re.I)
_OFF = re.compile(
    r"(?:stop|quit)\s+(?:telling|reminding)\s+me\s+(?:about|when\s+there'?s)\s+(?:a\s+)?(?:new\s+versions?|"
    r"jarvis\s+updates?|updates?\s+(?:to|for)\s+(?:you|jarvis))(?:\s+of\s+(?:you|jarvis))?"
    r"|(?:don'?t|do\s+not)\s+tell\s+me\s+about\s+new\s+versions(?:\s+of\s+(?:you|jarvis))?"
    r"|(?:turn|switch)\s+off\s+(?:the\s+)?(?:jarvis\s+)?(?:update|new\s+version)\s+(?:alerts|notifications)", re.I)
_ON = re.compile(
    r"tell\s+me\s+when\s+(?:a\s+new\s+(?:version\s+of\s+)?(?:you|jarvis)|there'?s\s+a\s+new\s+version"
    r"(?:\s+of\s+(?:you|jarvis))?)\s+(?:is\s+)?out|(?:turn|switch)\s+on\s+(?:the\s+)?(?:jarvis\s+)?"
    r"(?:update|new\s+version)\s+(?:alerts|notifications)", re.I)


def update_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|will\s+you\s+|i\s+want\s+you\s+to\s+)", "", said, flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me|now|then)$", "", said, flags=re.I)
    if not re.search(r"\b(?:updat|upgrad|version|release|up\s+to\s+date)", said, re.I):
        return None
    if _OFF.fullmatch(said):
        return "jarvis_update_alerts", {"on": False}
    if _ON.fullmatch(said):
        return "jarvis_update_alerts", {"on": True}
    if _CHECK.fullmatch(said):
        return "check_jarvis_update", {}
    if _INSTALL.fullmatch(said):
        return "update_jarvis", {}
    return None


def _service(ctx):
    return ctx.get("jarvis_update")


def register(registry: ToolRegistry) -> None:
    from ...services.jarvis_update import UPDATE_DIR, UpdateError, megabytes, unchecked_why

    @registry.add(
        "check_jarvis_update",
        "Whether a newer version of JARVIS itself is out (from its GitHub releases; public data, no sign-in), "
        "what it brings, and whether this copy can update itself ('is there a new version of JARVIS?', "
        "'are you up to date?'). Installs nothing. Not for other apps (that's check_updates).",
        {"type": "object", "properties": {}},
        permission="system.info",
        category="self jarvis update version newer release upgrade",
        timeout=40.0,
    )
    async def check_jarvis_update(ctx):
        service = _service(ctx)
        if service is None:
            return fail("Looking for JARVIS updates isn't running.")
        try:
            result = await service.check(fresh=True)
        except UpdateError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"I couldn't reach GitHub just now ({type(exc).__name__}). Try again in a bit.")
        release = result["release"]
        if release is None:
            return ok(result, f"I couldn't find a JARVIS release to compare with. You have {result['current']}.")
        if not result["newer"]:
            return ok(result, f"You have the newest JARVIS, {result['current']}.")
        lines = [f"JARVIS {release['version']} is out -- you have {result['current']}."]
        if release["notes"]:
            first = [line.strip("-* ").strip() for line in release["notes"].splitlines() if line.strip()]
            lines.append("It brings: " + "; ".join(first[1:6] if first and first[0].startswith("#") else first[:5]))
        if result["downloaded"] and not release["sha256"]:
            lines.append(unchecked_why(release))
        elif result["downloaded"]:
            lines.append(f"Say “update JARVIS” to install it ({megabytes(release['size'])}). Your conversations, "
                         "memories, notes and settings stay as they are.")
        else:
            lines.append("This copy wasn't installed from the download, so it updates the way it was set up "
                         f"(a git copy: `git pull`). The release: {release['page']}")
        return ok(result, "\n".join(lines))

    async def _ready(ctx, arguments):
        """Settle what would be installed before the owner is asked, so they approve that exact version."""
        service = _service(ctx)
        if service is None:
            return fail("Updating JARVIS isn't running.")
        why = service.can_install()
        if why:
            return fail(why)
        try:
            result = await service.check(fresh=True)
        except UpdateError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"I couldn't reach GitHub just now ({type(exc).__name__}), so nothing was changed.")
        release = result["release"]
        if release is None or not result["newer"]:
            return fail(f"You already have the newest JARVIS ({result['current']}).")
        if not release["sha256"]:                      # 2.1.1: never installed unchecked
            return fail(unchecked_why(release))
        return {**arguments, "version": release["version"], "current": result["current"],
                "size": release["size"], "checked": bool(release["sha256"])}

    def _summary(arguments):
        checksum = ("checks it against GitHub's checksum" if arguments.get("checked")
                    else "checks it against GitHub's checksum (and stops if there isn't one)")
        return (f"Update JARVIS from {arguments.get('current')} to {arguments.get('version')}? It downloads the new "
                f"version from JARVIS's GitHub releases ({megabytes(int(arguments.get('size') or 0))}), {checksum}, "
                "and restarts JARVIS to put it in place -- about a minute or two. Your conversations, memories, "
                "notes, settings, keys and backups aren't touched, and the files it replaces are kept so a failed "
                "update is put back.")

    @registry.add(
        "update_jarvis",
        "Install the newest version of JARVIS itself, for a copy installed from the download: download it from "
        "JARVIS's GitHub releases, check it, and restart JARVIS to put it in place. The owner's data (chats, "
        "memories, notes, settings, keys, backups) is never touched. Always asks the owner first. Not for other "
        "apps (that's install_updates).",
        {"type": "object", "properties": {}},
        permission="system.control",
        risk=Risk.HIGH,
        category="self jarvis update install upgrade new version",
        prepare=_ready,
        confirm_summary=_summary,
        timeout=900.0,
    )
    async def update_jarvis(ctx, version: str = "", current: str = "", size: int = 0, checked: bool = False):
        service = _service(ctx)
        if service is None:
            return fail("Updating JARVIS isn't running.")
        try:
            result = await service.install()
        except UpdateError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"The update couldn't be got ready ({type(exc).__name__}: {exc}). Nothing was changed.")
        return ok(result, f"JARVIS {result['version']} is downloaded and checked. I'm restarting to put it in place "
                          "-- back in about a minute or two. Nothing of yours is touched.")

    async def _undo_ready(ctx, arguments):
        """Settle what would be put back before the owner is asked."""
        service = _service(ctx)
        if service is None:
            return fail("Updating JARVIS isn't running.")
        why = service.can_undo()
        if why:
            return fail(why)
        last = service.last_update()
        return {**arguments, "version": last["from"], "current": last["version"], "files": last["files"],
                "kept": f"{UPDATE_DIR}/{last['previous']}"}

    def _undo_summary(arguments):
        return (f"Undo the last JARVIS update, going from {arguments.get('current')} back to {arguments.get('version')}? "
                f"It puts back the {arguments.get('files')} files that update changed (kept in {arguments.get('kept')}), "
                "moves aside the ones it added, and restarts JARVIS -- about a minute. Your conversations, memories, "
                "notes, settings, keys and backups aren't touched; anything saved since the update stays.")

    @registry.add(
        "undo_jarvis_update",
        "Undo the last update of JARVIS itself ('undo the last update', 'go back to the previous version of "
        "JARVIS'): put back the files it replaced, kept from the update, and restart. The owner's data is never "
        "touched. Always asks the owner first. Only for a copy installed from the download.",
        {"type": "object", "properties": {}},
        permission="system.control",
        risk=Risk.HIGH,
        category="self jarvis update undo roll back revert previous version downgrade",
        prepare=_undo_ready,
        confirm_summary=_undo_summary,
        timeout=120.0,
    )
    async def undo_jarvis_update(ctx, version: str = "", current: str = "", files: int = 0, kept: str = ""):
        service = _service(ctx)
        if service is None:
            return fail("Updating JARVIS isn't running.")
        try:
            result = await service.undo()
        except UpdateError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"The undo couldn't be got ready ({type(exc).__name__}: {exc}). Nothing was changed.")
        return ok(result, f"I'm restarting to put JARVIS {result['version']} back -- back in about a minute. "
                          "Nothing of yours is touched.")

    @registry.add(
        "jarvis_update_alerts",
        "Turn on or off being told when a new version of JARVIS is out ('stop telling me about new versions').",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        permission="system.info",
        category="self jarvis update alerts notifications new version",
    )
    async def jarvis_update_alerts(ctx, on: bool = True):
        service = _service(ctx)
        if service is None:
            return fail("Looking for JARVIS updates isn't running.")
        await service.set_tell_me(bool(on))
        if on:
            return ok({"tell_me": True}, "OK -- I'll tell you once when a new version of JARVIS is out."
                      + ("" if service.downloaded else " (This copy wasn't installed from the download, so it "
                                                           "won't look by itself.)"))
        return ok({"tell_me": False}, "OK -- I won't tell you about new versions. Ask “is there a new version of "
                                      "JARVIS?” any time.")
