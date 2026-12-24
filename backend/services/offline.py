"""Offline mode (3.0, the owner's list 37).

When the internet drops (the network watcher, intelligence/watchers.py, checks every 20 seconds), JARVIS keeps
working on the PC -- the local AI, timers, reminders, notes, files, apps -- and the screen shows "Offline". What
needs the internet (a web search, a web page, the news) says so plainly instead of failing oddly, and the question
waits: when the connection is back, JARVIS answers it by itself and says so ("Back online: ..."). At most a few
wait, for a few hours; "forget what's waiting" drops them.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("jarvis.offline")

MOST_WAITING = 5
WAIT_S = 6 * 3600
WEB_PERMISSIONS = ("web.search", "web.fetch")
# Opened anyway while the internet's down, with a note: the globe shows what it has (the satellites from the last
# orbits saved on the PC). From the tester's hand-test of 3.0.0-alpha1.
OPENS_OFFLINE = ("gods_eye_view",)
STILL_WORKS = "the local AI, timers, reminders, notes, your files and apps, and music on the PC"

# The reply in progress: whether something in it needed the internet (set by the tool registry).
_turn: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar("offline_turn", default=None)


def _short(text: str, most: int = 70) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


class Offline:
    def __init__(self, services: Dict[str, Any], clock=time.time) -> None:
        self.services = services
        self._clock = clock
        self.waiting: List[Dict[str, Any]] = []
        self.forced: Optional[bool] = None          # tests: pretend the connection is up or down
        self._unsubscribe: List[Any] = []
        self._answering: Optional[asyncio.Task] = None
        self.down_since: Optional[float] = None

    # -- the connection -------------------------------------------------------------------------
    def online(self) -> bool:
        if self.forced is not None:
            return self.forced
        watchers = self.services.get("watchers")
        return True if watchers is None else bool(getattr(watchers, "online", True))

    def start(self) -> None:
        if self._unsubscribe:
            return
        from ..core.events import bus

        self._unsubscribe = [bus.subscribe("network.offline", self._went_down),
                             bus.subscribe("network.online", self._came_back)]

    async def stop(self) -> None:                # awaited by the container's stop list
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        if self._answering is not None:
            self._answering.cancel()

    async def _went_down(self, event=None) -> None:
        self.down_since = self._clock()
        self._tell_screens()

    async def _came_back(self, event=None) -> None:
        self.down_since = None
        self._tell_screens()
        if self.waiting and (self._answering is None or self._answering.done()):
            self._answering = asyncio.ensure_future(self.answer_waiting())

    def _tell_screens(self) -> None:
        try:
            from ..core.events import bus

            bus.publish("offline.changed", self.status(), source="offline")
        except Exception:
            logger.debug("couldn't tell the screens", exc_info=True)

    def status(self) -> Dict[str, Any]:
        return {"online": self.online(), "waiting": [_short(w["message"]) for w in self.waiting],
                "still_works": STILL_WORKS}

    # -- a reply that needed the internet --------------------------------------------------------
    def begin_turn(self) -> Dict[str, Any]:
        """Called where a reply starts, before its own task: the task sees the same note."""
        note: Dict[str, Any] = {"missed": []}
        _turn.set(note)
        return note

    def refuses(self, tool_name: str, permission: str) -> Optional[str]:
        """The tool registry asks before running a tool: why it can't run now, or None."""
        if permission not in WEB_PERMISSIONS or self.online() or tool_name in OPENS_OFFLINE:
            return None
        note = _turn.get()
        if note is not None:
            note["missed"].append(tool_name)
        return ("The internet is down right now, so I can't reach that. I'll answer it by myself as soon as the "
                "connection is back (say “forget what's waiting” to drop it). Everything on the PC still works.")

    def end_turn(self, note: Dict[str, Any], message: str, conversation_id: Optional[str], purpose: str,
                 source: str) -> bool:
        """After the reply: keep the question for later if it needed the internet. Whether it was kept."""
        if not note.get("missed") or purpose != "conversation" or source == "offline_queue" or not (message or "").strip():
            return False
        now = self._clock()
        self.waiting = [w for w in self.waiting if now - w["at"] < WAIT_S and w["message"] != message]
        self.waiting.append({"message": message, "conversation_id": conversation_id or "", "at": now})
        self.waiting = self.waiting[-MOST_WAITING:]
        self._tell_screens()
        return True

    def forget(self) -> int:
        count = len(self.waiting)
        self.waiting = []
        self._tell_screens()
        return count

    # -- back online ----------------------------------------------------------------------------
    async def answer_waiting(self) -> List[Dict[str, str]]:
        """Each question that waited, answered now (in its own conversation), and one note saying so."""
        orchestrator = self.services.get("orchestrator")
        waiting, self.waiting = [w for w in self.waiting if self._clock() - w["at"] < WAIT_S], []
        answered: List[Dict[str, str]] = []
        for item in waiting:
            if not self.online():
                self.waiting.append(item)                     # down again: it waits for next time
                continue
            text = ""
            try:
                async for event in orchestrator.chat(item["message"], item["conversation_id"] or None,
                                                     source="offline_queue"):
                    if event.get("type") == "final":
                        text = event.get("text") or ""
            except Exception as exc:
                logger.info("a waiting question couldn't be answered: %s", exc)
                continue
            if text:
                answered.append({"asked": item["message"], "answer": text})
        self._tell_screens()
        notes = self.services.get("notifications")
        if answered and notes is not None:
            if len(answered) == 1:
                title = f"Back online: “{_short(answered[0]['asked'], 50)}”"
                body = _short(answered[0]["answer"], 380)
            else:
                title = f"Back online: I answered the {len(answered)} things you asked while it was down"
                body = "\n".join(f"• {_short(a['asked'], 60)}: {_short(a['answer'], 90)}" for a in answered)
            try:
                await notes.create(title, body, priority="normal", source="jarvis")
            except Exception:
                logger.debug("couldn't say what was answered", exc_info=True)
        return answered

    def answer(self) -> str:
        """"Are we offline?" """
        if self.online():
            waiting = f" ({len(self.waiting)} question{'s' if len(self.waiting) != 1 else ''} still waiting)" \
                if self.waiting else ""
            return f"The internet is working{waiting}."
        since = ""
        if self.down_since:
            minutes = max(1, int((self._clock() - self.down_since) // 60))
            since = f" for about {minutes} minute{'s' if minutes != 1 else ''}"
        waiting = ""
        if self.waiting:
            waiting = (f" When it's back I'll answer what's waiting: "
                       + "; ".join(f"“{_short(w['message'], 50)}”" for w in self.waiting) + ".")
        return f"The internet is down{since}. Still working: {STILL_WORKS}.{waiting}"
