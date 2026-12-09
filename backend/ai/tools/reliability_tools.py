"""Tools for reliability (2.0 stage 11): JARVIS's own backups and the problems it tells the owner about."""
from __future__ import annotations

from typing import List

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok


def _when(iso_text: str) -> str:
    from ...core.util import parse_iso

    moment = parse_iso(iso_text)
    return f"{moment.astimezone():%A %d %B, %H:%M}" if moment else (iso_text or "never")


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "backups",
        "JARVIS's own backups and health over time: when its data (memory, settings, chats, automations) was "
        "last backed up, where the copies are kept (on another drive), whether each one checked out, the "
        "daily database check, free space on the drives, and any problem JARVIS has told the owner about "
        "that's still going on. Use for 'when was the last backup', 'are my backups working', "
        "'is anything wrong with JARVIS'.",
        {"type": "object", "properties": {}},
        permission="system.info",
        category="system",
    )
    async def backups(ctx):
        reliability = ctx.get("reliability")
        if reliability is None:
            return fail("Backups and problem alerts aren't running.")
        status = await reliability.status()
        lines: List[str] = []
        last = status["last"]
        if last:
            lines.append(f"Last backup: {_when(last['ts'])}, checked and sound, in {status['folder']}.")
        else:
            lines.append(f"There's no checked backup yet. They go to {status['folder']}.")
        place = "another drive from JARVIS's data" if status["other_drive"] else "the same drive as JARVIS's data"
        lines.append(f"A new one is made every day and the last {status['keep']} are kept, on {status['drive']} "
                     f"({place}).")
        kept = [b for b in status["backups"] if b["verified"] and b["exists"]]
        if kept:
            lines.append(f"{len(kept)} checked cop{'y' if len(kept) == 1 else 'ies'} on disk.")
        integrity = status.get("integrity") or {}
        if integrity.get("result"):
            verdict = "sound" if integrity["result"] == "ok" else f"a problem: {integrity['result']}"
            lines.append(f"Database check ({_when(integrity['checked_at'])}): {verdict}.")
        for disk in status["disks"]:
            lines.append(f"Drive {disk['drive']}: {disk['free_gb']} GB free of {disk['total_gb']} GB.")
        if status["problems"]:
            for problem in status["problems"]:
                lines.append(f"Problem: {problem['title']} -- {problem['body']}")
        else:
            lines.append("No problems right now.")
        return ok(status, "\n".join(lines))

    @registry.add(
        "backup_jarvis",
        "Back up JARVIS's own data now (its database: memory, settings, chats, automations, everything it "
        "keeps) to the backup folder on another drive, then check the copy. Not for the owner's code "
        "projects (that's snapshot_project).",
        {"type": "object", "properties": {}},
        permission="system.info",
        risk=Risk.LOW,
        category="system",
    )
    async def backup_jarvis(ctx):
        reliability = ctx.get("reliability")
        if reliability is None:
            return fail("Backups aren't running.")
        try:
            result = await reliability.backup_now(note="asked for")
        except Exception as exc:
            return fail(str(exc) or "The backup failed.")
        size = result["size"] / 1024 ** 2
        pruned = f" The oldest {result['pruned']} went, to keep the last 14." if result["pruned"] else ""
        return ok(result, f"Backed up and checked: {result['path']} ({size:.1f} MB).{pruned}")
