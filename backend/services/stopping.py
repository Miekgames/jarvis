"""Stop, now (3.0, the owner's ask: "if its doing a task or thinking you can still stop it").

One stop for whatever JARVIS is busy with: the screens' Stop button (it shows while JARVIS is thinking or working),
Esc, POST /api/ai/stop, and saying "stop" / "stop that" / "never mind" while something is going on. It ends:

  * every reply in progress, wherever it is -- waiting on the model, or in the middle of a tool -- which then
    answers "Stopped." (the orchestrator runs each reply as a job of its own: Orchestrator.stop_turns);
  * the talking, on the PC and every screen;
  * the jobs it's running: tasks (research and the like), routines and automations going on now, and agents.

What was already done stays done (a file already saved stays saved); nothing new starts from what was stopped.
Scheduled things still come at their time. Every stop is in the audit log.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

logger = logging.getLogger("jarvis.stopping")

STOPPED = "Stopped."
_GOING = ("queued", "running", "waiting")
NOTHING = "Nothing was going on to stop."

# Said on its own (with or without "JARVIS"), it's a stop -- but only while something is going on, so "stop" with
# nothing running still means what it meant before (the music, a timer...).
_SAID = re.compile(
    r"^(?:(?:hey|ok|okay)\s+)?(?:jarvis[,!.\s]+)?(?:"
    r"stop(?:\s+(?:it|that|this|now|thinking|working|everything|all of it|what you'?re doing|right now|please))?"
    r"|(?:please\s+)?stop(?:\s+please)?"
    r"|cancel(?:\s+(?:it|that|this|everything))?"
    r"|never\s*mind|forget\s+it|hold\s+on,?\s+stop|abort(?:\s+(?:it|that))?"
    r")(?:[,\s]+jarvis)?[.!\s]*$", re.I)


def said_stop(text: str) -> bool:
    return bool(_SAID.match((text or "").strip().replace("’", "'")))


# 3.0 (the owner's list 40): words that mean "stop talking" -- always, even with nothing else going on.
_QUIET = re.compile(
    r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,!.\s]+)?(?:(?:ok(?:ay)?|alright|please)[,\s]+)?(?:"
    r"stop\s+(?:talking|speaking)|you\s+can\s+stop\s+(?:talking|speaking|now)|be\s+quiet|quiet|hush|shh+|"
    r"shut\s+up|silence|that'?s\s+enough(?:\s+talking)?|enough(?:\s+talking)?"
    r")(?:[,\s]+(?:please|now|jarvis|thanks|thank\s+you))*[.!\s]*$", re.I)
QUIETED = "Okay."


def said_quiet(text: str) -> bool:
    return bool(_QUIET.match((text or "").strip().replace("’", "'")))


def kept_so_far(said: str) -> str:
    """What a reply stopped part way had shown, ending "— stopped." (or just "Stopped." when it hadn't begun)."""
    shown = (said or "").rstrip()
    if not shown.strip():
        return STOPPED
    return shown.rstrip(" ,;:-—") + " — stopped."


async def busy(services: Dict[str, Any], orchestrator: Any = None) -> bool:
    """Whether anything is going on that a stop would end (other than the reply asking)."""
    if orchestrator is not None and orchestrator.turns_running(others_only=True):
        return True
    automations = services.get("automations")
    if automations is not None and automations.live():
        return True
    tasks = services.get("tasks")
    if tasks is not None:
        try:
            row = await tasks.db.fetch_one("SELECT COUNT(*) AS n FROM tasks WHERE status IN (?,?,?)", _GOING)
            if row and row["n"]:
                return True
        except Exception:
            logger.debug("couldn't count the running tasks", exc_info=True)
    agents = services.get("agent_orchestrator")
    return bool(agents is not None and getattr(agents, "_tasks", None))


async def stop_everything(services: Dict[str, Any], orchestrator: Any = None, how: str = "button") -> Dict[str, Any]:
    """Ends what's going on now. {"replies", "tasks", "routines", "agents", "said"}."""
    from ..core.events import Events, bus

    replies = orchestrator.stop_turns() if orchestrator is not None else 0
    bus.publish(Events.SPEAKING_STOP, {"why": "stop"}, source="stopping")
    stopped: Dict[str, Any] = {"replies": replies, "tasks": 0, "routines": 0, "agents": 0, "calls": 0, "skipped": []}
    tasks = services.get("tasks")
    if tasks is not None:
        # Going or about to go; a task the owner paused stays paused (the panel's emergency stop takes those too).
        try:
            rows = await tasks.db.fetch_all("SELECT id, name, cancellable FROM tasks WHERE status IN (?,?,?)", _GOING)
        except Exception:
            rows = []
            logger.exception("couldn't list the running tasks")
        for row in rows:
            if not row["cancellable"]:
                stopped["skipped"].append(row["name"])
                continue
            try:
                await tasks.cancel(row["id"])
                stopped["tasks"] += 1
            except Exception:
                logger.exception("couldn't stop the task %s", row["id"])
                stopped["skipped"].append(row["name"])
    automations = services.get("automations")
    if automations is not None:
        try:
            stopped["routines"] = automations.stop_all_runs()
        except Exception:
            logger.exception("stopping the routines failed")
    agents = services.get("agent_orchestrator")
    if agents is not None:
        try:
            stopped["agents"] = (await agents.stop_all()).get("count", 0)
        except Exception:
            logger.exception("stopping the agents failed")
    phone = services.get("phone_line")                   # 3.0: a call JARVIS is making ends too
    if phone is not None:
        try:
            stopped["calls"] = await phone.end_calls("stop")
        except Exception:
            logger.exception("ending the calls failed")
    if orchestrator is not None:
        try:
            orchestrator.set_state("idle")
        except Exception:
            pass
    total = stopped["replies"] + stopped["tasks"] + stopped["routines"] + stopped["agents"] + stopped["calls"]
    stopped["said"] = STOPPED if total else NOTHING
    if stopped["skipped"]:
        stopped["said"] += " " + "Couldn't stop: " + ", ".join(stopped["skipped"][:4]) + "."
    audit = services.get("audit")
    if audit is not None:
        try:
            await audit.record("jarvis.stop", detail={k: v for k, v in stopped.items() if k != "said"} | {"how": how})
        except Exception:
            logger.debug("couldn't log the stop", exc_info=True)
    logger.info("stop (%s): %s", how, {k: v for k, v in stopped.items() if k != "said"})
    return stopped


__all__ = ["NOTHING", "STOPPED", "busy", "said_stop", "stop_everything"]
