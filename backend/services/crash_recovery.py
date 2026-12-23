"""Crash recovery (3.0, the owner's list 36).

While JARVIS runs it keeps a small mark in its data folder (running.json): when it started, a heartbeat each
minute, and the questions it is answering right now. A clean stop removes the mark. So when JARVIS starts and finds
one, the last run didn't stop cleanly:

- the PC was running all along (it started before the last heartbeat): JARVIS itself stopped unexpectedly -- a
  crash, or it was ended -- and the supervisor (scripts/autostart.py) brought it back. JARVIS says so, once.
- the PC itself restarted after the last heartbeat (an update, the night restart, power): that's not JARVIS
  crashing, so nothing is said -- unless it was in the middle of answering something.

A question it was cut off on can be answered after all: "pick up where you left off" asks it again (within a day).
Teams of helpers already pick up by themselves (intelligence/agents.py, recover); timers, reminders and
conversations are kept in the database.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("jarvis.crash_recovery")

MARK = "running.json"
BEAT_S = 60.0
PICK_UP_WITHIN_S = 24 * 3600
_PICK_UP = re.compile(r"(?:(?:ok(?:ay)?|so|right)[,\s]+)?(?:(?:please|can\s+you|could\s+you)\s+)?(?:pick\s+(?:it\s+)?up|carry\s+on|continue|start\s+again"
                      r"|go\s+on)\s+(?:from\s+)?where\s+(?:you|we)\s+left\s+off"
                      r"|(?:finish|answer)\s+what\s+(?:you\s+were|i\s+asked)(?:\s+(?:doing|saying|before(?:\s+you\s+(?:crashed|restarted))?))?"
                      r"|(?:answer|do)\s+(?:that|my\s+last\s+question|what\s+i\s+asked)\s+again", re.I)


def _when(stamp: Optional[float]) -> str:
    if not stamp:
        return "a while ago"
    moment = datetime.fromtimestamp(stamp)
    hour = moment.strftime("%I:%M %p").lstrip("0")
    if moment.date() == datetime.now().date():
        return hour
    return f"{hour} on {moment.strftime('%a')} {moment.day} {moment.strftime('%b')}"


def _short(text: str, most: int = 90) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


class CrashRecovery:
    def __init__(self, data_dir: Path, clock=time.time, booted=None) -> None:
        self.path = Path(data_dir) / MARK
        self._clock = clock
        self._booted = booted                       # tests: when the PC started (seconds)
        self.started = 0.0
        self.turns: Dict[str, Dict[str, Any]] = {}
        self.last: Optional[Dict[str, Any]] = None  # what the last run left, when it didn't stop cleanly
        self.cut_off: List[Dict[str, Any]] = []     # questions it was answering when it stopped
        self._task: Optional[asyncio.Task] = None

    # -- the mark -----------------------------------------------------------------------------------
    def _write(self) -> None:
        data = {"pid": os.getpid(), "started": self.started, "seen": self._clock(),
                "turns": list(self.turns.values())[-5:]}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            spare = self.path.with_suffix(".tmp")
            spare.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            spare.replace(self.path)
        except OSError:
            logger.debug("couldn't keep the running mark", exc_info=True)

    def booted_at(self) -> float:
        if self._booted is not None:
            return float(self._booted)
        try:
            import psutil

            return float(psutil.boot_time())
        except Exception:
            return 0.0

    def begin_run(self) -> Optional[Dict[str, Any]]:
        """At start: what the last run left (None when it stopped cleanly), then this run's own mark."""
        previous = None
        if self.path.exists():
            try:
                previous = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                previous = {"seen": self.path.stat().st_mtime, "turns": []}
        self.started = self._clock()
        if isinstance(previous, dict):
            seen = float(previous.get("seen") or 0)
            previous["pc_restarted"] = bool(seen and self.booted_at() > seen)
            previous["back"] = self.started
            self.last = previous
            self.cut_off = [t for t in previous.get("turns") or [] if t.get("purpose", "conversation") == "conversation"
                            and (t.get("message") or "").strip()]
        self._write()
        return self.last

    def clean_stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.debug("couldn't remove the running mark", exc_info=True)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._beat())

    async def _beat(self) -> None:
        while True:
            await asyncio.sleep(BEAT_S)
            await asyncio.get_event_loop().run_in_executor(None, self._write)

    # -- what it's answering now --------------------------------------------------------------------
    def begin(self, message: str, conversation_id: Optional[str], source: str, purpose: str) -> str:
        token = uuid.uuid4().hex[:10]
        self.turns[token] = {"message": (message or "")[:2000], "conversation_id": conversation_id or "",
                             "source": source, "purpose": purpose, "at": self._clock()}
        self._write()
        return token

    def update(self, token: str, conversation_id: str) -> None:
        if token in self.turns and conversation_id and self.turns[token]["conversation_id"] != conversation_id:
            self.turns[token]["conversation_id"] = conversation_id
            self._write()

    def end(self, token: str) -> None:
        if self.turns.pop(token, None) is not None:
            self._write()

    # -- after a crash ------------------------------------------------------------------------------
    def again(self, message: str) -> Optional[Dict[str, Any]]:
        """"Pick up where you left off": the question it was cut off on (once), or None."""
        if not _PICK_UP.fullmatch(" ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())):
            return None
        waiting = [t for t in self.cut_off if self._clock() - float(t.get("at") or 0) < PICK_UP_WITHIN_S]
        if not waiting:
            return None
        turn = waiting[-1]
        self.cut_off = []
        return turn

    def notice(self) -> Optional[Dict[str, str]]:
        """What to tell the owner at start (a title and a line), or None when there's nothing worth saying."""
        last = self.last
        if not last:
            return None
        asked = self.cut_off[-1]["message"] if self.cut_off else ""
        if last.get("pc_restarted"):
            if not asked:
                return None
            return {"title": "The PC restarted while I was answering you",
                    "body": f"You'd asked: “{_short(asked)}”. Say “pick up where you left off” and I'll answer it now."}
        body = f"I stopped unexpectedly around {_when(last.get('seen'))} and was back at {_when(last.get('back'))}."
        if asked:
            body += f" You'd asked: “{_short(asked)}”. Say “pick up where you left off” and I'll answer it now."
        return {"title": "JARVIS restarted after stopping unexpectedly", "body": body}

    def answer(self) -> str:
        """"Did you crash?" """
        last = self.last
        since = f"I've been running since {_when(self.started)}." if self.started else ""
        if not last:
            return f"No: the last time I stopped, it was a clean stop. {since}".strip()
        if last.get("pc_restarted"):
            said = (f"No, the PC restarted (I was running until about {_when(last.get('seen'))}), and I started again "
                    f"at {_when(last.get('back'))}.")
        else:
            said = (f"Yes: I stopped unexpectedly around {_when(last.get('seen'))} and was back at "
                    f"{_when(last.get('back'))}.")
        if self.cut_off:
            said += (f" I was answering “{_short(self.cut_off[-1]['message'])}”: say “pick up where you left off” "
                     "to have it answered.")
        return said
