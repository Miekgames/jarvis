"""Tools for reliability (2.0 stage 11): JARVIS's own backups and the problems it tells the owner about."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

# "restore yesterday's backup", "go back to the backup from Monday morning", "restore backup #3",
# "restore your data from last night", "undo the restore". Only JARVIS's own backups: restoring
# files, photos or a project's snapshot belong to other tools.
_RESTORE = re.compile(
    r"(?:restore|roll\s+back\s+to|go\s+back\s+to)\s+(?P<pre>(?:[\w'#]+\s+){0,3}?)backup"
    r"(?:\s+(?:from|of|made\s+on|taken\s+on|made|taken)\s+(?P<post>.{1,60})"
    r"|\s+(?P<num>(?:number\s+|no\.?\s*|#)\d+))?"
    r"|restore\s+(?:jarvis'?s?|your)\s+(?:data|database|memory)"
    r"(?:\s+from\s+(?:the\s+)?(?:backup\s+(?:from|of)\s+)?(?P<frm>.{1,60}))?"
    r"|(?P<undo>undo\s+(?:the|that|my)\s+(?:last\s+)?restore)",
    re.I)
_NOT_JARVIS = re.compile(r"\b(?:files?|folders?|photos?|pictures?|projects?|code|snapshots?|phone|drive|games?|saves?)\b",
                         re.I)


# "put my settings files back from yesterday's backup", "restore my .env from backup #3",
# "undo the settings restore": the files outside the database, kept sealed with each backup.
_SETTINGS_FILES = re.compile(
    r"(?:restore|put\s+back|bring\s+back)\s+(?:my\s+|the\s+|jarvis'?s?\s+|your\s+)?"
    r"(?:settings?\s+files?|config(?:uration)?(?:\s+files?)?|\.env(?:\s+file)?|keys?\s+files?)(?:\s+back)?"
    r"(?:\s+(?:from|as\s+(?:it|they)\s+(?:was|were)\s+in)\s+(?P<which>.{1,60}))?"
    r"|(?:put|bring)\s+(?:my\s+|the\s+)?(?:settings?\s+files?|config(?:uration)?(?:\s+files?)?|\.env(?:\s+file)?)"
    r"\s+back(?:\s+from\s+(?P<which2>.{1,60}))?"
    r"|(?P<undo>undo\s+(?:the|that|my)\s+(?:last\s+)?settings?\s+(?:files?\s+)?restore)",
    re.I)


def _settings_files_said(said: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    m = _SETTINGS_FILES.fullmatch(said)
    if m is None:
        return None
    if m.group("undo"):
        return ("restore_settings_files", {"which": "before the settings restore"})
    which = (m.group("which") or m.group("which2") or "").strip()
    which = re.sub(r"'s\b", "", which)
    which = re.sub(r"^(?:the|a|my|your)\s+", "", which, flags=re.I)
    which = re.sub(r"^backup\s+(?:from|of)\s+|\s*\bbackup\b\s*", " ", which, flags=re.I).strip()
    return ("restore_settings_files", {"which": which})


def restore_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    files = _settings_files_said(said)
    if files is not None:
        return files
    m = _RESTORE.fullmatch(said)
    if m is None:
        return None
    if m.group("undo"):
        return ("restore_backup", {"which": "before the restore"})
    pre = (m.group("pre") or "").strip()
    if _NOT_JARVIS.search(pre):
        return None
    which = " ".join(x.strip() for x in (pre, m.group("post") or "", m.group("num") or "", m.group("frm") or "") if x)
    which = re.sub(r"'s\b", "", which)
    while True:
        trimmed = re.sub(r"^(?:the|a|an|my|your|jarvis'?s?)(?:\s+|$)", "", which, flags=re.I)
        if trimmed == which:
            break
        which = trimmed
    return ("restore_backup", {"which": which.strip()})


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
            lines.append(f"{len(kept)} checked cop{'y' if len(kept) == 1 else 'ies'} on disk (any can be "
                         "restored -- say which):")
            for number, backup in enumerate(kept, 1):
                lines.append(f"  #{number}: {_when(backup['ts'])}" + (f" ({backup['note']})" if backup["note"] else ""))
        waiting = status.get("restore_waiting")
        if waiting:
            lines.append(f"Waiting for JARVIS to restart: restoring {waiting['said']}.")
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

    async def _which_backup(ctx, arguments):
        """Settle which copy before the owner is asked, so they approve that exact one."""
        from ...services.snapshots import pick

        reliability = ctx.get("reliability")
        if reliability is None:
            return fail("Backups aren't running.")
        status = await reliability.status()
        kept = [b for b in status["backups"] if b["verified"] and b["exists"]]
        if not kept:
            return fail(f"There's no checked backup to restore. They're kept in {status['folder']}.")
        listing = [{"number": n, "label": b["note"] or "", "when": b["ts"], "backup": b}
                   for n, b in enumerate(kept, 1)]
        chosen = pick(listing, str(arguments.get("which") or ""))
        if chosen is None:
            options = "; ".join(f"#{c['number']} {_when(c['when'])}" + (f" ({c['label']})" if c["label"] else "")
                                for c in listing[:8])
            return fail(f"I couldn't tell which backup you mean by “{arguments.get('which')}”. "
                        f"The checked copies: {options}.")
        backup = chosen["backup"]
        return {**arguments, "id": backup["id"], "said": f"the backup from {_when(backup['ts'])}"
                + (f" ({backup['note']})" if backup["note"] else "")}

    def _restore_summary(arguments):
        return (f"Put back {arguments.get('said') or 'that backup'}? Everything JARVIS keeps -- memory, chats, "
                "notes, settings, automations -- goes back to how it was then; anything since is replaced. "
                "A checked copy of how things are now is made first, so this can be undone. "
                "JARVIS restarts to do it (about a minute). Its settings files (.env, mail accounts) are left "
                "as they are.")

    @registry.add(
        "restore_backup",
        "Put JARVIS's own data back as one of its backups had it (memory, chats, notes, settings, "
        "automations -- everything in its database), replacing what's there now. A checked copy of the "
        "current data is made first so it can be undone, then JARVIS restarts to finish. Always asks the "
        "owner first. `which`: the latest, '#3', 'yesterday', 'Monday morning', 'before the restore' (the "
        "copy made just before the last restore, to undo it). Not for the owner's code projects (that's "
        "restore_snapshot) or files.",
        {"type": "object", "properties": {
            "which": {"type": "string", "description": "Which backup, as the owner said it. Empty = the latest."},
        }},
        permission="system.info",
        risk=Risk.CRITICAL,
        category="system",
        prepare=_which_backup,
        confirm_summary=_restore_summary,
    )
    async def restore_backup(ctx, which: str = "", id: str = "", said: str = ""):
        reliability = ctx.get("reliability")
        if reliability is None or not id:
            return fail("Backups aren't running.")
        try:
            result = await reliability.restore(id, said=said)
        except Exception as exc:
            return fail(str(exc) or "The restore couldn't be started.")
        if result["restarting"]:
            return ok(result, f"Restoring {result['said']}. JARVIS is restarting to put it in place -- back in "
                              "about a minute. How things were just now is kept as a checked backup, so this "
                              "can be undone.")
        return ok(result, f"Ready to restore {result['said']}: it happens the next time JARVIS starts. "
                          "JARVIS isn't running under its Startup supervisor, so it can't restart itself -- "
                          "restart it to finish. How things are now is kept as a checked backup.")

    async def _which_settings(ctx, arguments):
        from ...security.context import is_local

        if not is_local():
            return fail("Putting the settings files back changes .env on the PC, so it's only done at the PC itself.")
        which = str(arguments.get("which") or "")
        if re.search(r"\bbefore\b.*\brestore\b|\bundo\b", which, re.I):
            return {**arguments, "undo": True, "said": "how they were before the last settings restore"}
        chosen = await _which_backup(ctx, arguments)
        if not isinstance(chosen, dict) or chosen.get("ok") is False or "id" not in chosen:
            return chosen
        reliability = ctx.get("reliability")
        status = await reliability.status()
        backup = next((b for b in status["backups"] if b["id"] == chosen["id"]), None)
        if backup is not None and not backup.get("settings"):
            return fail(f"{chosen['said'][0].upper()}{chosen['said'][1:]} has no copy of the settings files "
                        "(backups from before JARVIS 2.0.1 don't).")
        return chosen

    def _settings_summary(arguments):
        if arguments.get("undo"):
            return ("Put the settings files (.env, the sealed keys, mail accounts) back to how they were before "
                    "the last settings restore? The files as they are now are sealed into a copy first.")
        return (f"Put the settings files (.env, the sealed keys, mail accounts) back as {arguments.get('said') or 'that backup'} "
                "had them? The files as they are now are sealed into a copy first, so this can be undone. "
                "JARVIS's data (memory, chats, settings) isn't changed.")

    @registry.add(
        "restore_settings_files",
        "Put JARVIS's settings files -- .env, the sealed keys and the connected mail accounts, which live "
        "outside its database -- back as one of its backups kept them (sealed with each backup). At the PC "
        "only; always asks. The files as they are now are sealed into a copy first. `which`: as for "
        "restore_backup, or 'before the settings restore' to undo the last one. Doesn't touch the database.",
        {"type": "object", "properties": {
            "which": {"type": "string", "description": "Which backup, as the owner said it. Empty = the latest."},
        }},
        permission="system.info",
        risk=Risk.CRITICAL,
        category="system backup settings files env config restore",
        prepare=_which_settings,
        confirm_summary=_settings_summary,
    )
    async def restore_settings_files(ctx, which: str = "", id: str = "", said: str = "", undo: bool = False):
        from ...systemmon.config_backup import said as files_said

        reliability = ctx.get("reliability")
        if reliability is None or (not id and not undo):
            return fail("Backups aren't running.")
        try:
            result = await reliability.restore_settings(id, undo=undo, said=said)
        except Exception as exc:
            return fail(str(exc) or "The settings files couldn't be put back.")
        return ok(result, f"Put back {files_said(result['restored'])} from {result['said']}. They take effect "
                          "the next time JARVIS starts. How they were just now is sealed in a copy: "
                          "“undo the settings restore” puts it back.")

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
        kept = (" The settings files (.env, sealed keys, mail accounts) are kept with it, sealed."
                if result.get("settings") else
                f" The settings files couldn't be kept with it: {result['settings_error']}"
                if result.get("settings_error") else "")
        return ok(result, f"Backed up and checked: {result['path']} ({size:.1f} MB).{pruned}{kept}")
