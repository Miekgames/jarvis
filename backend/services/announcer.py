"""JARVIS speaking up by itself, without being asked: "You've got an important email from Sam: the lease",
"The dentist starts in 15 minutes."

A notification whose maker gave it a line to say (`say`, see core/notifications.py) is said out loud as it
arrives -- an important email (mail_watch.py), a meeting about to start (calendar.py) -- where the owner is:

  * at the PC (they used it in the last 10 minutes): from the PC's speakers;
  * away from it: by the JARVIS app if it's open on their phone (the page that holds the speaker says it);
    otherwise it's the notification on the phone that reaches them, as before.

It stays quiet in a call, a game, something full screen or a focus session (it's still on the screen), in quiet
hours (22:30 to 07:30 unless changed), while JARVIS is asleep or in a quiet mode (the notification isn't
delivered then at all), and when voice replies are off. Each kind can be switched off ("stop announcing
emails"), and "don't say who emails are from" keeps it to "You've got an important email."
Reminders aren't here: they already speak for themselves.

Proactive mode (3.0) adds the rest of what needs the owner, each with its own switch: work they asked for
finishing (research, a project, a task, the agents), an OK JARVIS is waiting for, homework due tomorrow, the PC
running out of space, and security warnings (a dangerous download, an agent stopped). The last three come from
services/needs_you.py and the Guardian; the rest from the notification their maker gives a line to say.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, time as clock
from typing import Any, Dict, Optional

from ..core.events import Events, bus

logger = logging.getLogger("jarvis.announcer")

SETTING = "announce"
KINDS = {"mail": "important emails", "calendar": "meetings about to start", "work": "work you asked for finishing",
         "waiting": "an OK I'm waiting for", "due": "homework due tomorrow", "pc": "the PC running out of space",
         "security": "security warnings", "weather": "weather warnings", "dj": "the DJ between songs"}
# What each kind is said as when it's on (for "how are you set up to speak up?").
WHEN = {"mail": "an important email comes in", "calendar": "a meeting is 15 minutes away",
        "work": "research, a project or a task you asked for is done", "waiting": "I'm waiting for your OK",
        "due": "homework is due tomorrow", "pc": "the PC is running out of space",
        "security": "I stop something dangerous", "weather": "a weather warning comes in for your city",
        "dj": "the DJ moves on to a new song (every few songs)"}
# The notifications' makers, and the kind each one's lines are.
SOURCES = {"mail": "mail", "calendar": "calendar", "tasks": "work", "research": "work", "project": "work",
           "agents": "work", "remote": "work", "routine": "work", "security": "security", "guardian": "security", "due": "due",
           "disk": "pc", "waiting": "waiting", "weather": "weather"}
DEFAULTS: Dict[str, Any] = {"on": True, **{kind: True for kind in KINDS}, "details": True,
                            "quiet_from": "22:30", "quiet_to": "07:30"}
SHORT = {"mail": "You've got an important email.", "calendar": "Something on your calendar starts soon."}
EVENT = "jarvis.announce"          # to the app on the phone: {"text", "where": "app", "pc_too"}


def _clock(value: str, fallback: str) -> clock:
    try:
        hours, minutes = (value or fallback).split(":")
        return clock(int(hours), int(minutes))
    except (ValueError, TypeError):
        hours, minutes = fallback.split(":")
        return clock(int(hours), int(minutes))


def in_quiet_hours(settings: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    start = _clock(settings.get("quiet_from", ""), DEFAULTS["quiet_from"])
    end = _clock(settings.get("quiet_to", ""), DEFAULTS["quiet_to"])
    if start == end:
        return False
    at = (now or datetime.now()).time()
    return (start <= at < end) if start < end else (at >= start or at < end)


def kind_of(record: Dict[str, Any]) -> str:
    return SOURCES.get(str(record.get("source") or "").lower(), "")


def line_for(record: Dict[str, Any], settings: Dict[str, Any]) -> str:
    """What to say for this notification, or "" to say nothing."""
    kind = kind_of(record)
    said = " ".join(str(record.get("say") or "").split())
    if not kind or not said or not settings.get(kind, True):
        return ""
    return said if settings.get("details", True) or kind not in SHORT else SHORT[kind]


class Announcer:
    def __init__(self, services: Dict[str, Any], settings_store, attention=None) -> None:
        self.services = services
        self.settings_store = settings_store
        self.attention = attention                 # async () -> {"busy", "away", ...} (core/attention.py)
        self._unsubscribe = None
        self._lock = asyncio.Lock()
        self.last: Dict[str, Any] = {}
        self._away = False

    def start(self) -> None:
        if self._unsubscribe is None:
            self._unsubscribe = bus.subscribe(Events.NOTIFICATION, self._on_notification)

    def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    # -- settings -------------------------------------------------------------------------
    async def settings(self) -> Dict[str, Any]:
        stored = await self.settings_store.get(SETTING, {}) or {}
        return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}

    async def change(self, **changes: Any) -> Dict[str, Any]:
        clean: Dict[str, Any] = {}
        for key, value in changes.items():
            if value is None or key not in DEFAULTS:
                continue
            if key in ("quiet_from", "quiet_to"):
                if not re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", str(value)):
                    raise ValueError(f"“{value}” isn't a time like 22:30.")
                hours, minutes = str(value).split(":")
                value = f"{int(hours):02d}:{minutes}"
            else:
                value = bool(value)
            clean[key] = value
        if clean:
            await self.settings_store.patch(SETTING, clean, actor="user")
        return await self.settings()

    # -- where ----------------------------------------------------------------------------
    def _voice_on(self) -> bool:
        voice = (self.settings_store.get_cached("voice", {}) or {}) if hasattr(self.settings_store, "get_cached") else {}
        return bool(voice.get("enabled", True))

    async def where(self, settings: Dict[str, Any], now: Optional[datetime] = None) -> str:
        """"pc", "app", or "" (say nothing), and why not when it's ""."""
        if not settings.get("on", True) or not self._voice_on() or in_quiet_hours(settings, now):
            return ""
        state: Dict[str, Any] = {}
        if self.attention is not None:
            try:
                state = await self.attention()
            except Exception:
                state = {}
        if state.get("busy"):
            return ""
        self._away = bool(state.get("away"))
        if not self._away:
            speaker = self.services.get("pc_speaker")
            if speaker is not None and getattr(speaker, "enabled", False):
                return "pc"
        return "app"

    # -- saying it ------------------------------------------------------------------------
    async def _on_notification(self, event) -> None:
        record = getattr(event, "data", event) or {}
        if record.get("quiet") or record.get("was_held"):
            return                                  # a catch-up after a call: the list on screen is enough
        try:
            await self.announce(record)
        except Exception:
            logger.debug("couldn't say the notification out loud", exc_info=True)

    async def announce(self, record: Dict[str, Any], now: Optional[datetime] = None) -> str:
        """Say it, if it's one to say and the owner can hear it. Returns where it went ("pc", "app" or "")."""
        settings = await self.settings()
        text = line_for(record, settings)
        if not text:
            return ""
        return await self._say(kind_of(record), text, settings, now, record.get("id", ""))

    async def speak(self, kind: str, text: str, now: Optional[datetime] = None) -> str:
        """Something that needs the owner and has no notification of its own (an OK JARVIS is waiting for):
        said by the same rules. Returns where it went, or ""."""
        settings = await self.settings()
        text = " ".join(str(text or "").split())
        if kind not in KINDS or not text or not settings.get(kind, True):
            return ""
        return await self._say(kind, text, settings, now, "")

    async def _say(self, kind: str, text: str, settings: Dict[str, Any], now: Optional[datetime], record_id: str) -> str:
        where = await self.where(settings, now)
        if not where:
            return ""
        async with self._lock:                      # one at a time, in the order they came
            if where == "pc":
                spoke = await self.services["pc_speaker"].say(text)
                if not spoke:
                    where = "app"
            if where == "app":
                # Away from the PC, a JARVIS page left open on it stays quiet: only the phone's says it.
                bus.publish(EVENT, {"text": text, "where": "app", "pc_too": not self._away, "id": record_id},
                            source="announcer")
        self.last = {"kind": kind, "where": where, "at": datetime.now().astimezone().isoformat(timespec="seconds")}
        logger.info("said a %s line out loud (%s)", kind, "PC speakers" if where == "pc" else "the app")
        return where


__all__ = ["Announcer", "DEFAULTS", "KINDS", "WHEN", "SOURCES", "EVENT", "in_quiet_hours", "line_for", "kind_of"]
