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

3.0: both get the same brief -- what "done" means for this kind of job
(autonomy/brief.py) -- and may read the owner's files in the folders ORION
may use. Neither deletes anything: what should go is listed, and ORION asks
the owner with one card ("deletion still asks for ok").
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List

from ...autonomy import additions
from ...core.util import truncate
from ..engine import TaskContext

logger = logging.getLogger("orion.tasks.project")

# Claude Code jobs one at a time: two at once would fight over the owner's usage.
_ONE_AT_A_TIME = asyncio.Lock()
# How long the "OK to delete these?" card waits: the job is otherwise done, so there's no hurry.
DELETE_TIMEOUT = 30 * 60.0
_ORION_ROOT = Path(__file__).resolve().parents[3]
ASKED_FOR_LOCAL = "you asked for the local coder"


class _ForTheLocalCoder(Exception):
    """The owner named the local coder: Claude Code isn't asked at all."""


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

    if ctx.params.get("mode") == "fix":
        return await _fix_only(ctx, task, folder, log)
    if ctx.params.get("mode") == "package":
        return await _package(ctx, task, folder, log)

    # A shutdown in the middle (2.0): the job carries on from its checkpoint -- in the cloud if it was
    # handed there overnight, else in the same Claude Code session on this PC.
    saved = ctx.load_checkpoint()
    overnight = ctx.services.get("overnight")
    if overnight is not None and overnight.job_for(ctx.task_id):
        await ctx.log("This job was handed to the cloud when the PC shut down; waiting for it to come back.")
        came_back = await overnight.wait(ctx.task_id, log)
        if came_back.get("done"):
            result = came_back["result"]
            fixed = await _check_and_fix(ctx, folder, log)
            if fixed:
                result["autofix"] = fixed
            message = _finished(task, result)
            try:
                log_project(folder, task, result)
            except OSError:
                logger.debug("project log not written", exc_info=True)
            await _deliver(ctx, task, message)
            return result
        await ctx.log(f"The cloud didn't finish it ({came_back.get('why', 'no reason given')}), so it "
                      "carries on here.")
        saved = ctx.load_checkpoint() or saved
    state: Dict[str, Any] = dict(saved)
    resumed = bool(state.get("session"))
    before_now = float(state.get("used_minutes") or 0)
    state.update(used_before=before_now, run_started=time.time())

    async def remember(session: str) -> None:
        state.update(session=session, used_minutes=round(_used(state), 1))
        await ctx.save_checkpoint(state)

    async def log(line: str) -> None:            # as before, and the time worked is kept every minute
        ctx.checkpoint_now()
        await ctx.log(line)
        # 3.0: the card shows what it's doing now, and how far through its time it is when it was given one --
        # before, a Claude Code job sat at "Starting" and 0% from start to finish.
        if line.strip():
            await ctx.progress(min(0.95, _used(state) / minutes) if minutes else 0.0, truncate(line.strip(), 110))
        if state.get("session") and time.time() - float(state.get("saved_at") or 0) > 60:
            state.update(used_minutes=round(_used(state), 1), saved_at=time.time())
            await ctx.save_checkpoint(state)
    await ctx.log((f"Resuming project: {task}" if resumed else f"Project: {task}")
                  + (f" (about {minutes} minutes)" if minutes else "") + f" -- in {folder}")
    job, reach = await _prepare(ctx, task, folder)
    try:
        if ctx.params.get("engine") == "local":
            raise _ForTheLocalCoder()
        async with _ONE_AT_A_TIME:
            before = ({"number": state["snapshot_before"]} if state.get("snapshot_before")
                      else await _snapshot(ctx, folder, f"before: {task}"))
            if before and not state.get("snapshot_before"):
                state["snapshot_before"] = before["number"]
                await ctx.save_checkpoint(state)
            # 3.0: what the owner adds while it works ("add rain to the game") goes in between its steps.
            result = await claude_code.run_job(job, folder, minutes, log, lambda: ctx.cancelled or ctx.paused,
                                               resume=state.get("session", "") if resumed else "",
                                               used_minutes=before_now, on_session=remember, reach=reach,
                                               incoming=lambda: additions.take(ctx.task_id))
            _look_over(result, folder)
            after = await _snapshot(ctx, folder, f"after: {task}")
            if before:
                result["snapshot_before"] = before["number"]
            if after:
                result["snapshot_after"] = after["number"]
            # The owner's rule: a failing build or test is fixed and retested, up to three times.
            fixed = await _check_and_fix(ctx, folder, log)
            if fixed:
                result["autofix"] = fixed
        message = _finished(task, result)
        try:
            log_project(folder, task, result)
        except OSError:
            logger.debug("project log not written", exc_info=True)
    except claude_code.JobStopped:
        ctx.checkpoint_now()                     # raises: the task ends as cancelled
        raise
    except _ForTheLocalCoder:
        await ctx.log("The local coder does this one, as you asked.")
        result, message = await _local_coder(ctx, task, minutes, ASKED_FOR_LOCAL, reach)
    except claude_code.ClaudeUnavailable as why:
        await ctx.log(f"Claude Code couldn't take it: {why}")
        result, message = await _local_coder(ctx, task, minutes, str(why), reach)

    await _deliver(ctx, task, message)
    if result.get("to_delete"):
        await _ask_to_delete(ctx, task, result)
    # Only when asked ("...and send it to my Discord"); otherwise "send me the
    # tip calculator on Discord" sends it later.
    if result.get("engine") in ("claude-code", "local") and result.get("folder") and ctx.params.get("send_files"):
        await _send_to_discord(ctx, task, result)
    return result


async def _prepare(ctx: TaskContext, task: str, folder: Path):
    """The job as the coder is given it -- the request plus what "done" means for it -- and the owner's
    folders it may read."""
    from ...autonomy import brief as briefing

    files = ctx.services.get("files")
    reach = briefing.reach_for(list(getattr(files, "roots", None) or []), folder)
    the_brief = briefing.brief_for(task)
    if the_brief.kind == "learning" and not (folder / briefing.ENGINE_NAME).exists():
        # In the folder, where Claude Code may work: it never has to reach into ORION's own code for it.
        from ...autonomy.kit import engine_into

        try:
            engine_into(folder)
            await ctx.log(f"Put ORION's tested learning engine in the folder as {briefing.ENGINE_NAME}.")
        except OSError as exc:
            await ctx.log(f"Couldn't put the learning engine in the folder: {exc}")
    if the_brief.kind == "3d":
        from ...autonomy.studio import kits_for, kits_into

        try:
            put = kits_into(folder, kits_for(task))
            if put:
                await ctx.log("Put ORION's tested 3D kit in the folder: " + ", ".join(put) + ".")
        except OSError as exc:
            await ctx.log(f"Couldn't put the 3D kit in the folder: {exc}")
    if the_brief.kind != "general":
        await ctx.log(f"Brief: a {the_brief.kind} job, with {len(the_brief.done)} things it must be before "
                      "it's done" + (", and proof to show" if the_brief.proof else "") + ".")
    if reach:
        await ctx.log("It may read your files in: " + ", ".join(str(p) for p in reach[:6])
                      + (f" and {len(reach) - 6} more" if len(reach) > 6 else "") + ". It deletes nothing.")
    return task + the_brief.for_claude(), reach


def _look_over(result: Dict[str, Any], folder: Path) -> None:
    """What the coder changed outside its folder, and what it says should be deleted: both to the owner."""
    from ...autonomy import brief as briefing

    result["outside"] = briefing.outside(result.get("files") or [], folder)[:20]
    result["to_delete"] = [str(item.path) for item in briefing.deletions(result.get("report") or "", folder)]


def _why_not_delete(path: Path, files) -> str:
    """Why ORION won't even ask about deleting this, or "" if the owner may be asked."""
    from ...autonomy.brief import _SECRET

    if not path.is_absolute():
        return "not a full path"
    try:
        target = path.resolve()
    except (OSError, RuntimeError):
        return "not a usable path"
    if not target.exists():
        return "not there"
    if _SECRET.search(str(target)):
        return "private (passwords and keys)"
    roots = [Path(r).resolve() for r in getattr(files, "roots", []) or []]
    for root in roots:
        if target == root or root.is_relative_to(target):
            return "a whole folder ORION uses"
    project_roots = [Path(r).resolve() for r in getattr(files, "project_roots", []) or []]
    if (target == _ORION_ROOT or target.is_relative_to(_ORION_ROOT)) and \
            not any(target.is_relative_to(r) and target != r for r in project_roots):
        return "part of ORION itself"
    try:
        files.resolve(str(target))
    except PermissionError:
        return "outside the folders ORION may use"
    except Exception:
        return "not a usable path"
    return ""


async def _ask_to_delete(ctx: TaskContext, task: str, result: Dict[str, Any]) -> None:
    """"deletion still asks for ok": the coder listed what should go; the owner answers once, on one card, and
    a yes moves them to ORION's trash -- where they can be got back -- never deletes them outright."""
    from ...core.permissions import Risk

    files = ctx.services.get("files")
    confirmations = ctx.services.get("confirmations")
    audit = ctx.services.get("audit")
    asked: List[Path] = []
    refused: List[str] = []
    for raw in result.get("to_delete") or []:
        path = Path(raw)
        why = _why_not_delete(path, files) if files is not None else "no file access here"
        if why:
            refused.append(f"{path} ({why})")
        elif path.resolve() not in asked:
            asked.append(path.resolve())
    result["delete_refused"] = refused
    if refused:
        await ctx.log("Won't delete: " + "; ".join(refused[:6]))
    if not asked:
        if refused:
            await _deliver(ctx, task, "🗑️ I didn't ask about deleting anything: " + "; ".join(refused[:6]) + ".")
        return
    if confirmations is None or files is None:
        await ctx.log("Nothing was deleted: there's no way to ask you here. The list is in the report.")
        return
    shown = "\n".join(f"• {p}" for p in asked[:12]) + (f"\n…and {len(asked) - 12} more" if len(asked) > 12 else "")
    await ctx.log(f"Waiting for your OK to move {len(asked)} item(s) to ORION's trash (the card in ORION).")
    approved = await confirmations.request(
        tool="project_delete", risk=Risk.HIGH, always=True, timeout=DELETE_TIMEOUT,
        summary=(f"The coder on “{truncate(task, 60)}” says {'this should' if len(asked) == 1 else 'these should'} "
                 f"be deleted. Move {'it' if len(asked) == 1 else 'them'} to ORION's trash? You can get "
                 f"{'it' if len(asked) == 1 else 'them'} back from there.\n\n{shown}"),
        detail={"paths": [str(p) for p in asked], "task": task},
        conversation_id=ctx.params.get("conversation_id"), task_id=getattr(ctx, "task_id", None))
    if not approved:
        result["deleted"] = []
        await ctx.log("You didn't OK it, so nothing was deleted.")
        if audit is not None:
            await audit.record("project.delete", subject=truncate(task, 180),
                               detail={"paths": [str(p) for p in asked]}, result="declined")
        await _deliver(ctx, task, f"🗑️ Nothing was deleted for “{truncate(task, 70)}”: you didn't OK it.")
        return
    moved: List[Dict[str, Any]] = []
    failed: List[str] = []
    for path in asked:
        try:
            moved.append(await files.delete(str(path)))
        except Exception as exc:
            failed.append(f"{path.name}: {exc}")
    result["deleted"] = [m["deleted"] for m in moved]
    if audit is not None:
        await audit.record("project.delete", subject=truncate(task, 180),
                           detail={"moved": moved, "failed": failed}, result="ok" if not failed else "partial")
    lines = [f"🗑️ Moved {len(moved)} to ORION's trash, as you OK'd (get any back from {files.trash})."]
    lines += [f"• {m['deleted']}" for m in moved[:12]]
    if failed:
        lines.append("Couldn't move: " + "; ".join(failed[:6]))
    await ctx.log(lines[0])
    await _deliver(ctx, task, "\n".join(lines))


def _used(state: Dict[str, Any]) -> float:
    """Minutes of the job's time already worked: before this run (kept in the checkpoint), plus this
    run so far. Hours with the PC off don't count."""
    run = float(state.get("run_started") or 0)
    return float(state.get("used_before") or 0) + ((time.time() - run) / 60 if run else 0)


async def _snapshot(ctx: TaskContext, folder: Path, label: str):
    """A local git snapshot of the project, when it exists. Never stops the job if it can't be made."""
    snapshots = ctx.services.get("snapshots")
    if snapshots is None or not str(folder) or not Path(folder).is_dir() or not any(Path(folder).iterdir()):
        return None
    try:
        snap = await snapshots.take(Path(folder), truncate(label, 180))
        await ctx.log(f"Snapshot #{snap['number']}: {snap['label']}" + ("" if snap.get("changed") else
                                                                       " (nothing new since)"))
        return snap
    except Exception as exc:
        await ctx.log(f"Couldn't snapshot {folder}: {exc}")
        return None


async def _check_and_fix(ctx: TaskContext, folder: Path, log) -> Dict[str, Any]:
    """Run the project's own check; if it fails, fix and retest up to three times. {} if it can't."""
    from ...autonomy import claude_code
    from ...services.autofix import best_fixer

    autofix = ctx.services.get("autofix")
    if autofix is None or not str(folder) or not Path(folder).is_dir():
        return {}
    fixer = best_fixer(None, lambda: ctx.cancelled, log)
    if fixer is None:
        async def fixer(_folder, _prompt, _attempt):          # nobody to fix it: say so, don't pretend
            raise RuntimeError("Claude Code isn't installed here, so there was no one to make a fix")
    try:
        return await autofix.run(Path(folder), fixer, log=log)
    except claude_code.JobStopped:
        raise
    except Exception as exc:
        logger.warning("auto-fix failed", exc_info=True)
        await ctx.log(f"The check after the job couldn't finish: {exc}")
        return {"status": "error", "why": str(exc)}


async def _fix_only(ctx: TaskContext, task: str, folder: Path, log) -> Dict[str, Any]:
    """"Fix the tests in my game": check, fix and retest, report. Nothing else is built."""
    from ...services.autofix import report

    if not folder.is_dir():
        raise ValueError(f"There's no folder at {folder}.")
    await ctx.log(f"Checking {folder.name} and fixing what fails -- in {folder}")
    async with _ONE_AT_A_TIME:
        outcome = await _check_and_fix(ctx, folder, log)
    if outcome.get("status") == "error":
        message = f"❌ I couldn't finish checking {folder.name}: {outcome.get('why')}"
    else:
        message = report(folder.name, outcome) + f"\n\n📁 {folder}"
    await _deliver(ctx, task, message)
    return {"engine": "autofix", "folder": str(folder), "autofix": outcome, "report": message}


async def _package(ctx: TaskContext, task: str, folder: Path, log) -> Dict[str, Any]:
    """"Make my game an exe": PyInstaller, then the .exe is started once to prove it runs."""
    from ...services.packaging import PackagingError, package_desktop
    from ...services.pages import PagesError

    if not folder.is_dir():
        raise ValueError(f"There's no folder at {folder}.")
    settings = getattr(ctx.engine, "settings", None) or ctx.services.get("settings")
    cache = Path(getattr(settings, "DATA_DIR", folder.parent)) / "build-cache"
    try:
        built = await package_desktop(folder, cache, log)
    except (PackagingError, PagesError) as exc:
        message = f"❌ I couldn't package {folder.name} as a Windows app: {exc}"
        await _deliver(ctx, task, message)
        return {"engine": "package", "folder": str(folder), "ok": False, "report": message}
    if built["runs"]:
        message = (f"🖥️ **{built['name']}.exe is ready** ({built['size_mb']} MB): `{built['exe']}`\n\n"
                   f"Checked: I {built['how']}."
                   + ("\n\nDouble-click it to open the app in its own window (it uses Microsoft Edge, which "
                      "every Windows 11 PC has)." if built["kind"] == "web" else ""))
    else:
        message = (f"⚠️ I built `{built['exe']}`, but it doesn't run properly: {built['how']}\n\nSay “fix the "
                   "project” and I'll fix it and try again.")
    await _deliver(ctx, task, message)
    return {"engine": "package", "folder": str(folder), "ok": built["runs"], "report": message, **built}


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


async def _local_coder(ctx: TaskContext, task: str, minutes: int, why: str, reach=None):
    """Hand the job to away mode, where the local coding model works on it."""
    autonomy = ctx.services.get("autonomy")
    reason = _plain_reason(why)
    asked = why == ASKED_FOR_LOCAL
    if autonomy is None:
        message = (f"I couldn't start “{truncate(task, 80)}”: the local coder isn't available here." if asked else
                   f"I couldn't start “{truncate(task, 80)}”: {reason}, and the local coder isn't available either.")
        return {"engine": "none", "reason": why}, message
    # Busy with another build: wait for it rather than refusing this one.
    if getattr(autonomy, "busy", False):
        current = ((autonomy.status().get("current") or {}).get("prompt") or "another app")[:80]
        await _deliver(ctx, task, (f"⏳ The local coder is still building “{current}”, so “{truncate(task, 80)}” "
                                   if asked else
                                   f"⏳ Claude Code can't take “{truncate(task, 80)}” right now ({reason}), and the "
                                   f"local coder is still building “{current}”. This one ")
                       + "will start as soon as that finishes. Say “stop the local coder” to start it sooner.")
        await ctx.log(f"Waiting for the local coder to finish “{current}”.")
        waited = 0
        while autonomy.busy and waited < 12 * 3600:
            ctx.checkpoint_now()                     # "stop the project" still works while waiting
            await asyncio.sleep(20)
            waited += 20
    try:
        await autonomy.start(task, float(minutes or 60), float(minutes or 60), False,
                             **({"reach": list(reach)} if reach else {}))
    except (RuntimeError, ValueError) as exc:
        message = (f"The local coder couldn't start “{truncate(task, 80)}”: {exc}" if asked else
                   f"I couldn't start “{truncate(task, 80)}”: {reason}, and the local coder said: {exc}")
        return {"engine": "none", "reason": why, "local_error": str(exc)}, message
    await ctx.log("Handed to the local coder (away mode).")
    budget = int(minutes or 60)
    await _deliver(ctx, task, (f"🛠️ The local coder is on “{truncate(task, 80)}”, as you asked, for up to {budget} "
                               "minutes. I'll bring you the app when it's done." if asked else
                               f"🛠️ Claude Code couldn't take “{truncate(task, 80)}” ({reason}), so the local "
                               f"coder is on it instead, for up to {budget} minutes. It's less capable, so expect "
                               "a smaller result. I'll bring you the app when it's done."))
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
            added = additions.take(ctx.task_id)  # 3.0: what the owner adds while it works: its next job
            if added:
                session.add_owner_jobs(added)
                await ctx.log("You added: " + "; ".join(added) + ". The local coder does it next.")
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
              "files": files, "minutes": minutes, "artifact": artifact,
              "added": additions.taken(ctx.task_id)}
    try:
        log_project(folder, task, result)
    except OSError:
        logger.debug("project log not written", exc_info=True)

    first = "\n\n".join(report.strip().split("\n\n")[:2]) if report else ""
    if result["added"]:
        first += "\n\n➕ You added while it worked: " + "; ".join(f"“{a}”" for a in result["added"]) + "."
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
    is ORION's own record of what was asked, by whom it was done, and which
    files changed, so the project's history is in the project."""
    from datetime import datetime

    path = Path(folder) / "PROJECT_LOG.md"
    files = []
    for name in result.get("files") or []:
        try:
            files.append(str(Path(name).resolve().relative_to(Path(folder).resolve())).replace("\\", "/"))
        except (ValueError, OSError):
            files.append(Path(name).name)
    engine = {"claude-code": "Claude Code", "local": "the local coder"}.get(result.get("engine"), "ORION")
    passes = result.get("passes", 1)
    entry = [f"## {datetime.now().strftime('%Y-%m-%d %H:%M')}: {task.strip()}", "",
             f"- Done by {engine}" + (f" in {result.get('minutes', 0)} min" if result.get("minutes") else "")
             + (f", {passes} passes" if passes > 1 else ""),
             f"- Files changed: {', '.join(sorted(set(files))[:40]) or 'none recorded'}", ""]
    report = (result.get("report") or "").strip()
    if report:
        entry += [truncate(report, 3000), ""]
    head = "" if path.exists() else ("# Project log\n\nKept by ORION: every job done on this project, "
                                     "what was asked, and what changed.\n\n")
    with path.open("a", encoding="utf-8") as out:
        out.write(head + "\n".join(entry) + "\n")
    return path


def _finished(task: str, result: Dict[str, Any]) -> str:
    passes = result.get("passes", 1)
    head = (f"✅ **Project done: {truncate(task, 70)}** (Claude Code, {result.get('minutes', 0)} min"
            + (f", {passes} passes" if passes > 1 else "") + ")")
    report = result.get("report") or "It finished without writing a report."
    checked = _checked(Path(result.get("folder") or "").name or "it", result.get("autofix") or {})
    if result.get("outside"):
        checked += ("\n\n⚠️ It also changed files outside the project folder: "
                    + ", ".join(f"`{f}`" for f in result["outside"][:8])
                    + (f" and {len(result['outside']) - 8} more" if len(result["outside"]) > 8 else "") + ".")
    if result.get("to_delete"):
        checked += ("\n\n🗑️ It deleted nothing. It says " + str(len(result["to_delete"]))
                    + " item(s) should go; I'll ask you before anything moves to ORION's trash.")
    if result.get("added"):
        checked += "\n\n➕ You added while it worked: " + "; ".join(f"“{a}”" for a in result["added"]) + "."
    saved = ""
    if result.get("snapshot_before"):
        saved = (f"\n\n📸 Snapshot #{result['snapshot_before']} holds it as it was before; say “go back to "
                 f"snapshot {result['snapshot_before']}” to undo this job.")
    return f"{head}\n\n{report}{checked}{saved}\n\n📁 {result.get('folder', '')}"


def _checked(name: str, outcome: Dict[str, Any]) -> str:
    """What ORION's own check after the job found: measured, not taken from Claude Code's report."""
    from ...services.autofix import report

    if not outcome:
        return ""
    if outcome.get("status") == "error":
        return f"\n\n⚠️ My check afterwards couldn't finish: {outcome.get('why')}"
    if outcome.get("status") == "uncheckable":
        return f"\n\n(I couldn't check it myself afterwards: {outcome.get('why')}.)"
    return "\n\n**My check afterwards:** " + report(name, outcome)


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
                                   priority="high", source="project", action={"panel": "tasks"},
                                   say=f"The work on {truncate(task, 60)} has finished. The report is in the chat.")
