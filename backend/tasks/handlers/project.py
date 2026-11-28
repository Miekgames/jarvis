"""A coding project: Claude Code does it; the local coder steps in if it can't.

Started by "build me a habit tracker", "make me a Discord bot that ...",
"work on my game for two hours". Claude Code works in the project's folder
for as long as the job needs (and, with a time given, keeps testing and
improving until it's used). Its report comes back into the conversation the
job was asked in and as a notification -- which reaches Discord too, when
the owner has asked for that.

If Claude Code can't take it (not installed, not signed in, out of usage),
the reason is said plainly and the job goes to away mode, where the best
local coding model builds what it can.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List

from ...core.util import truncate
from ..engine import TaskContext

logger = logging.getLogger("jarvis.tasks.project")

# Claude Code jobs one at a time: two at once would fight over the owner's usage.
_ONE_AT_A_TIME = asyncio.Lock()


async def project_handler(ctx: TaskContext) -> Dict[str, Any]:
    from ...autonomy import claude_code

    task = (ctx.params.get("task") or "").strip()
    if not task:
        raise ValueError("No project to work on.")
    minutes = int(ctx.params.get("minutes") or 0)
    folder = Path(ctx.params.get("folder") or "")

    async def log(line: str) -> None:
        ctx.checkpoint_now()                     # stopping takes effect between steps too
        await ctx.log(line)

    await ctx.log(f"Project: {task}" + (f" (about {minutes} minutes)" if minutes else "")
                  + f" -- in {folder}")
    try:
        async with _ONE_AT_A_TIME:
            result = await claude_code.run_job(task, folder, minutes, log, lambda: ctx.cancelled)
        message = _finished(task, result)
        try:
            log_project(folder, task, result)
        except OSError:
            logger.debug("project log not written", exc_info=True)
    except claude_code.JobStopped:
        ctx.checkpoint_now()                     # raises: the task ends as cancelled
        raise
    except claude_code.ClaudeUnavailable as why:
        await ctx.log(f"Claude Code couldn't take it: {why}")
        result, message = await _local_coder(ctx, task, minutes, str(why))

    await _deliver(ctx, task, message)
    # Only when asked ("...and send it to my Discord"); otherwise "send me the
    # tip calculator on Discord" sends it later.
    if result.get("engine") in ("claude-code", "local") and result.get("folder") and ctx.params.get("send_files"):
        await _send_to_discord(ctx, task, result)
    return result


async def _send_to_discord(ctx: TaskContext, task: str, result: Dict[str, Any]) -> None:
    """The finished project to the owner's Discord DMs: a zip, and how it looks."""
    from ...autonomy.packing import pack, screenshots

    bridge = ctx.services.get("discord")
    folder = Path(result.get("folder") or "")
    if bridge is None or bridge.client is None or not folder.is_dir():
        return
    try:
        if not (await bridge.config())["owners"]:
            return
        settings = getattr(ctx.engine, "settings", None) or ctx.services.get("settings")
        out = Path(getattr(settings, "DATA_DIR", folder.parent)) / "outbox"
        files = [pack(folder, out)] + screenshots(folder)
        said = await bridge.send_files(files, f"📦 **{truncate(task, 80)}**: the files, and how it looks.")
        await ctx.log(said)
    except Exception as exc:
        await ctx.log(f"Couldn't send the files to Discord: {exc}")


async def _local_coder(ctx: TaskContext, task: str, minutes: int, why: str):
    """Hand the job to away mode, where the local coding model works on it."""
    autonomy = ctx.services.get("autonomy")
    reason = _plain_reason(why)
    if autonomy is None:
        message = (f"I couldn't start “{truncate(task, 80)}”: {reason}, and the local coder isn't "
                   "available either.")
        return {"engine": "none", "reason": why}, message
    # Busy with another build: wait for it rather than refusing this one.
    if getattr(autonomy, "busy", False):
        current = ((autonomy.status().get("current") or {}).get("prompt") or "another app")[:80]
        await _deliver(ctx, task, f"⏳ Claude Code can't take “{truncate(task, 80)}” right now ({reason}), and the "
                                  f"local coder is still building “{current}”. This one will start as soon as that "
                                  "finishes. Say “stop the local coder” to start it sooner.")
        await ctx.log(f"Waiting for the local coder to finish “{current}”.")
        waited = 0
        while autonomy.busy and waited < 12 * 3600:
            ctx.checkpoint_now()                     # "stop the project" still works while waiting
            await asyncio.sleep(20)
            waited += 20
    try:
        run = await autonomy.start(task, float(minutes or 60), float(minutes or 60), False)
    except (RuntimeError, ValueError) as exc:
        message = f"I couldn't start “{truncate(task, 80)}”: {reason}, and the local coder said: {exc}"
        return {"engine": "none", "reason": why, "local_error": str(exc)}, message
    await ctx.log("Handed to the local coder (away mode).")
    budget = int(minutes or 60)
    await _deliver(ctx, task, f"🛠️ Claude Code couldn't take “{truncate(task, 80)}” ({reason}), so the local "
                              f"coder is on it instead, for up to {budget} minutes. It's less capable, so expect "
                              "a smaller result. I'll bring you the app when it's done.")
    return await _follow_local(ctx, autonomy, task, why, budget)


async def _follow_local(ctx: TaskContext, autonomy, task: str, why: str, budget: int):
    """Stay with the local coder's build to the end, then hand over the app itself.

    Until this existed, the hand-off said "its report will come" and the task
    ended there: the app was built in away mode's own folder and nothing ever
    said so. Now the project gets the app in its own folder, a report in the
    chat, a notification, its project log, and Discord if asked.
    """
    import shutil

    session = autonomy.current
    started = time.monotonic()
    last_step = ""
    try:
        while session is not None and session.running:
            ctx.checkpoint_now()                 # "stop the project" stops the local coder too
            status = session.status()
            elapsed = float(status.get("elapsed_minutes") or 0)
            await ctx.progress(min(0.95, elapsed / max(1.0, float(budget))),
                               f"Local coder: {status.get('phase', 'working')}")
            step = ((status.get("jobs") or [{}])[-1] or {}).get("title", "") if status.get("jobs") else ""
            if step and step != last_step:
                last_step = step
                await ctx.log(f"Local coder: {truncate(step, 120)}")
            await asyncio.sleep(10)
    except BaseException:
        if session is not None and session.running:
            session.request_stop()               # the owner stopped the project: stop the build
        raise

    report = (session.report or session.write_report()) if session is not None else ""
    workspace = Path(session.workspace) if session is not None else None
    artifact = (session.artifact or "") if session is not None else ""
    try:
        await autonomy.welcome_back()            # handed over here; clears the way for the next run
    except Exception:
        logger.debug("away run not acknowledged", exc_info=True)

    # Into the project's own folder, where everything else looks for projects.
    folder = Path(ctx.params.get("folder") or "")
    files: List[str] = []
    if workspace is not None and workspace.is_dir() and str(folder):
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copytree(workspace, folder, dirs_exist_ok=True)
        files = [str(p) for p in folder.rglob("*") if p.is_file()][:200]
    minutes = round((time.monotonic() - started) / 60, 1)
    result = {"engine": "local", "reason": why, "report": report.strip(), "folder": str(folder),
              "files": files, "minutes": minutes, "artifact": artifact}
    try:
        log_project(folder, task, result)
    except OSError:
        logger.debug("project log not written", exc_info=True)

    first = "\n\n".join(report.strip().split("\n\n")[:2]) if report else ""
    if artifact and (folder / artifact).exists():
        head = (f"✅ **Project done: {truncate(task, 70)}** (the local coder, {minutes} min)\n\n"
                f"Open it: `{folder / artifact}`")
    else:
        head = (f"⚠️ **{truncate(task, 70)}**: the local coder finished ({minutes} min) but no working app "
                f"came out of it. What it managed is in `{folder}`.")
    return result, f"{head}\n\n{truncate(first, 1500)}\n\n📁 {folder}"


def _plain_reason(why: str) -> str:
    lower = why.lower()
    if "login" in lower or "logged in" in lower or "authentication" in lower:
        return "it isn't signed in on this PC yet"
    if "limit" in lower or "quota" in lower or "credit" in lower:
        resets = re.search(r"resets\s+(\d{1,2}(?::\d{2})?\s*[ap]m)", why, re.I)
        return ("your Claude usage limit has been reached"
                + (f" (it resets {resets.group(1).strip()})" if resets else ""))
    if "installed" in lower:
        return "it isn't installed on this PC"
    return truncate(why, 160)


def log_project(folder: Path, task: str, result: Dict[str, Any]) -> Path:
    """PROJECT_LOG.md in the project: every job done on it, newest last.

    Claude Code keeps README.md and CHANGELOG.md itself (it's told to); this
    is JARVIS's own record of what was asked, by whom it was done, and which
    files changed, so the project's history is in the project."""
    from datetime import datetime

    path = Path(folder) / "PROJECT_LOG.md"
    files = []
    for name in result.get("files") or []:
        try:
            files.append(str(Path(name).resolve().relative_to(Path(folder).resolve())).replace("\\", "/"))
        except (ValueError, OSError):
            files.append(Path(name).name)
    engine = {"claude-code": "Claude Code", "local": "the local coder"}.get(result.get("engine"), "JARVIS")
    passes = result.get("passes", 1)
    entry = [f"## {datetime.now().strftime('%Y-%m-%d %H:%M')}: {task.strip()}", "",
             f"- Done by {engine}" + (f" in {result.get('minutes', 0)} min" if result.get("minutes") else "")
             + (f", {passes} passes" if passes > 1 else ""),
             f"- Files changed: {', '.join(sorted(set(files))[:40]) or 'none recorded'}", ""]
    report = (result.get("report") or "").strip()
    if report:
        entry += [truncate(report, 3000), ""]
    head = "" if path.exists() else ("# Project log\n\nKept by JARVIS: every job done on this project, "
                                     "what was asked, and what changed.\n\n")
    with path.open("a", encoding="utf-8") as out:
        out.write(head + "\n".join(entry) + "\n")
    return path


def _finished(task: str, result: Dict[str, Any]) -> str:
    passes = result.get("passes", 1)
    head = (f"✅ **Project done: {truncate(task, 70)}** (Claude Code, {result.get('minutes', 0)} min"
            + (f", {passes} passes" if passes > 1 else "") + ")")
    report = result.get("report") or "It finished without writing a report."
    return f"{head}\n\n{report}\n\n📁 {result.get('folder', '')}"


async def _deliver(ctx: TaskContext, task: str, message: str) -> None:
    """Into the conversation it was asked in, and as a notification."""
    from ...core.events import Events, bus

    services = ctx.services
    conversation_id = ctx.params.get("conversation_id")
    orchestrator = services.get("orchestrator")
    if conversation_id and orchestrator is not None:
        try:
            await orchestrator._save_message(conversation_id, "assistant", message,
                                             [{"type": "text", "text": message}])
            bus.publish(Events.MESSAGE, {"conversation_id": conversation_id, "role": "assistant",
                                         "text": message, "late": True}, source="project")
        except Exception:
            logger.debug("could not post the project report to the conversation", exc_info=True)
    notifications = services.get("notifications")
    if notifications is not None:
        await notifications.create(title=f"Project: {truncate(task, 70)}", body=message[:900],
                                   priority="high", source="project", action={"panel": "tasks"})
