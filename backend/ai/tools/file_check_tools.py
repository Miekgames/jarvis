"""Is this file safe? (2.0 security: suspicious file detection)

  "is my last download safe?", "check setup.exe", "scan invoice.pdf.exe",
  "what downloads did you check?", "stop checking my downloads" (asks first),
  "check my downloads again".

The checks are services/file_check.py: Windows Defender scans the file (report only), and the
name, where it came from, its signature, macros and zip contents are looked at. Nothing is ever
opened, run, moved or deleted here.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from ...services import file_check
from ...services.download_watch import downloads_folder
from .registry import ToolRegistry, fail, ok

_EXTENSIONS = sorted((file_check.PROGRAMS | file_check.SHORTCUTS | file_check.DISK_IMAGES | file_check.MACRO_TYPES
                      | file_check.OFFICE_ZIP | file_check.OFFICE_OLD | file_check.ARCHIVES
                      | file_check.LOOKS_LIKE) - {".com", ".url", ".html", ".htm"}, key=len, reverse=True)
_NAME = r"[^\s\"“”'?]+(?:" + "|".join(re.escape(e) for e in _EXTENSIONS) + r")"
_SAFE = r"(?:safe(?:\s+to\s+open)?|ok(?:ay)?\s+to\s+open|legit(?:imate)?|a\s+virus|malware|dangerous|suspicious|trustworthy)"
_LATEST = r"(?:my|the)\s+(?:last|latest|newest|most\s+recent)\s+download(?:ed\s+file)?|the\s+file\s+i\s+(?:just\s+)?downloaded"

_CHECK_LATEST = re.compile(rf"(?:is\s+(?:{_LATEST})\s+{_SAFE}|(?:check|scan)\s+(?:{_LATEST})(?:\s+for\s+(?:viruses|malware))?)",
                           re.I)
_EXT = "(?:" + "|".join(re.escape(e) for e in _EXTENSIONS) + ")"
_FILE = rf"(?:[\"“](?P<quoted>[^\"“”]+{_EXT})[\"”]|(?P<name>{_NAME}))"     # quoted names may have spaces
_IS_NAME_SAFE = re.compile(rf"is\s+{_FILE}\s+{_SAFE}", re.I)
_CHECK_NAME = re.compile(rf"(?:check|scan)\s+(?:the\s+file\s+)?{_FILE}(?:\s+for\s+(?:viruses|malware))?", re.I)
_CHECKED = re.compile(r"(?:what|which)\s+downloads\s+(?:did|have)\s+you\s+check(?:ed)?|show\s+(?:me\s+)?(?:the\s+)?checked\s+downloads"
                      r"|download\s+checks", re.I)
_SWITCH = re.compile(r"(?:turn|switch)\s+(?P<a>on|off)\s+(?:the\s+)?download\s+checks?|(?:turn|switch)\s+(?:the\s+)?download\s+checks?\s+(?P<b>on|off)"
                     r"|(?P<stop>stop|don'?t\s+keep)\s+checking\s+my\s+downloads|(?P<start>start|keep)\s+checking\s+my\s+downloads"
                     r"|check\s+my\s+downloads\s+again", re.I)


def file_check_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    if _CHECK_LATEST.fullmatch(said):
        return "check_file", {"latest": True}
    named = _IS_NAME_SAFE.fullmatch(said) or _CHECK_NAME.fullmatch(said)
    if named:
        return "check_file", {"path": named.group("quoted") or named.group("name")}
    switch = _SWITCH.fullmatch(said)
    if switch:
        off = bool(switch.group("stop")) or (switch.group("a") or switch.group("b") or "").lower() == "off"
        return "download_checks", {"on": not off}
    if _CHECKED.fullmatch(said):
        return "checked_downloads", {}
    return None


# ----------------------------------------------------------------------
def _newest(folder: Path) -> Optional[Path]:
    try:
        files = [p for p in folder.iterdir() if p.is_file() and not p.name.lower().endswith(
            (".crdownload", ".partial", ".part", ".tmp")) and p.name.lower() != "desktop.ini"]
    except OSError:
        return None
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def _named(name: str) -> Optional[Path]:
    """A bare file name: the Downloads folder first, then the Desktop."""
    for folder in (downloads_folder(), Path.home() / "Desktop"):
        candidate = folder / name
        if candidate.is_file():
            return candidate
        try:
            for p in folder.iterdir():
                if p.is_file() and p.name.lower() == name.lower():
                    return p
        except OSError:
            continue
    return None


def _confine(ctx, path: Path) -> Path:
    service = ctx.get("files")
    if service is None:
        return path
    return service.resolve(str(path))         # raises PathNotAllowed outside JARVIS's folders


def _where(ctx, path: str, latest: bool) -> Path:
    from ...services.files import PathNotAllowed

    if latest or not path.strip():
        found = _newest(downloads_folder())
        if found is None:
            raise FileNotFoundError("There's nothing in your Downloads folder.")
        return _confine(ctx, found)
    raw = path.strip().strip('"“”')
    if not any(sep in raw for sep in ("\\", "/")):
        found = _named(raw)
        if found is None:
            raise FileNotFoundError(f"I can't find “{raw}” in Downloads or on the Desktop. Tell me where it is.")
        return _confine(ctx, found)
    try:
        return _confine(ctx, Path(raw).expanduser())
    except PathNotAllowed:
        raise


def checked_text(status: Dict[str, Any], on: bool) -> str:
    head = ("🔎 New downloads that could run something are checked as they land."
            if on else "🔎 Download checks are **off**: new downloads aren't checked (Windows Defender still runs).")
    recent = status.get("recent") or []
    if not recent:
        return head + " Nothing new has been checked since JARVIS started."
    icon = {"danger": "⛔", "caution": "⚠️", "fine": "✅"}
    lines = [head, "Checked since JARVIS started:"]
    lines += [f"- {icon.get(r.get('verdict'), '•')} {r.get('name')} ({r.get('verdict')})" for r in recent[:10]]
    return "\n".join(lines)


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "check_file",
        "Check whether a file is safe to open: Windows Defender scans it (report only), and JARVIS looks "
        "for a program dressed as a document, a download from a fake-looking site, a missing or broken "
        "signature, Office macros and risky zip files. Nothing is opened or run. With latest=true (or no "
        "path), the newest file in Downloads; a bare file name is looked for in Downloads, then the Desktop.",
        {"type": "object", "properties": {
            "path": {"type": "string", "description": "A full path or just a file name"},
            "latest": {"type": "boolean", "description": "Check the newest download"},
        }},
        permission="files.read",
        category="file safe virus scan malware suspicious download check open trust dangerous exe",
        timeout=180.0,
    )
    async def check_file(ctx, path: str = "", latest: bool = False):
        from ...services.files import PathNotAllowed

        try:
            target = _where(ctx, path or "", bool(latest))
        except (FileNotFoundError, PathNotAllowed) as exc:
            return fail(str(exc))
        try:
            result = await asyncio.get_event_loop().run_in_executor(None, file_check.check, target)
        except FileNotFoundError as exc:
            return fail(str(exc))
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("file.checked", subject=result["name"],
                                   detail={"verdict": result["verdict"], "kind": result["kind"]})
            except Exception:
                pass
        return ok(result, file_check.said(result))

    @registry.add(
        "checked_downloads",
        "Which new downloads JARVIS checked by itself, and what it found; and whether download checks are on.",
        {"type": "object", "properties": {}},
        permission="files.read",
        category="downloads checked safe virus scan suspicious",
    )
    async def checked_downloads(ctx):
        watch = ctx.get("download_watch")
        if watch is None:
            return fail("Download checks aren't running.")
        on = await watch.is_on()
        status = watch.status()
        return ok({"on": on, **status}, checked_text(status, on))

    async def _switch_prepare(ctx, args: Dict[str, Any]):
        on = args.get("on", True)
        if isinstance(on, str):
            on = on.strip().lower() not in ("false", "off", "no", "0")
        if not on:
            from ...security.context import is_local

            if not is_local():
                return fail("Download checks can only be switched off at the PC itself.")
        return {"on": bool(on)}

    @registry.add(
        "download_checks",
        "Turn the automatic check of new downloads on or off. Turning it off asks first.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        permission="files.read",
        category="downloads check scan turn on off stop start",
        prepare=_switch_prepare,
        risk_for=lambda ctx, args: Risk.LOW if args.get("on") else Risk.MEDIUM,
        confirm_summary=lambda args: ("Stop checking new downloads? Windows Defender still protects the PC, "
                                      "but JARVIS won't warn about programs dressed as documents or files "
                                      "from fake sites."),
    )
    async def download_checks(ctx, on: bool = True):
        watch = ctx.get("download_watch")
        if watch is None:
            return fail("Download checks aren't running.")
        await watch.switch(bool(on))
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("download_check.switched", subject="on" if on else "off")
            except Exception:
                pass
        if on:
            return ok({"on": True}, "Download checks are on: new downloads that could run something are checked "
                                    "as they land, and you get a notification if one needs care.")
        return ok({"on": False}, "Download checks are off. “check my downloads again” turns them back on.")
