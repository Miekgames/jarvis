"""A control session: JARVIS on the real mouse and keyboard, for one task the owner asked for.

Rules it holds itself to (the owner's own):
  * Remote control is switched on once, at the PC. After that the setting stays
    on -- but stopping always works, from everywhere, every time.
  * JARVIS only takes control for a task the owner started, and only while
    that task runs.
  * While it's in control a banner says so, and Ctrl+Alt+End stops it at once.
  * The moment the owner moves the mouse or types, it pauses: their hand on
    the mouse always wins. "Resume" carries on; "stop" ends it.
  * Locking JARVIS down (the Security Guardian) stops it too.

Every action goes through `act()`, which refuses after a stop, waits while
paused, keeps a record of the step, and tells anyone watching (the phone,
Discord, the screen) what happened.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.events import bus
from ..core.util import new_id, now_iso, truncate
from . import desktop
from .banner import Banner
from .hotkey import LABEL as STOP_KEY, StopHotkey

logger = logging.getLogger("jarvis.remote")

PAUSE_TIMEOUT_S = 15 * 60          # paused this long, the session ends
MOVED_PX = 18                      # the pointer this far from where JARVIS left it: the owner moved it
SETTLE_S = 0.4                     # after JARVIS's own input, this long before the owner's counts
KEEP_SHOTS = 60


class Stopped(Exception):
    """The session was stopped: nothing more is done."""


class RemoteControl:
    def __init__(self, db, settings_store, data_dir: Path, notifications=None):
        self.db = db
        self.store = settings_store
        self.notifications = notifications
        self.shots = Path(data_dir) / "remote"
        self.enabled = False
        self.session: Optional[Dict[str, Any]] = None
        self.state = "idle"                    # idle | acting | paused | stopping
        self.pause_reason = ""
        self.banner = Banner()
        self.hotkey = StopHotkey(self._hotkey_pressed)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._watch: Optional[asyncio.Task] = None
        self._expected: Optional[tuple] = None
        self._our_time = 0.0
        self._our_tick = 0
        self._guardian = None
        self.available = desktop.IS_WINDOWS

    async def boot(self, guardian=None) -> None:
        self._guardian = guardian
        state = await self.store.get("remote_control", {}) or {}
        self.enabled = bool(state.get("enabled"))
        if guardian is not None:
            guardian.on_lockdown(self._on_lockdown)

    # -- switching it on (once) ---------------------------------------------------------------
    async def enable(self, local: bool, by: str = "owner") -> Dict[str, Any]:
        if self.enabled:
            return {"enabled": True, "already": True}
        if not local:
            raise PermissionError("Remote control can only be switched on at the PC itself.")
        self.enabled = True
        await self.store.set("remote_control", {"enabled": True, "enabled_at": now_iso(), "by": by})
        return {"enabled": True}

    # -- a session ---------------------------------------------------------------------------
    async def begin(self, goal: str, source: str = "text", device: str = "") -> Dict[str, Any]:
        if not self.available:
            raise RuntimeError("Remote control only works on Windows.")
        if not self.enabled:
            raise PermissionError("Remote control is off. Say “turn on remote control” at the PC to switch it on.")
        if self._guardian is not None and self._guardian.locked:
            raise PermissionError("JARVIS is locked down, so it won't take the mouse and keyboard.")
        if self.session is not None:
            raise RuntimeError(f"JARVIS is already in control for “{self.session['goal']}”. Stop that first.")
        self._loop = asyncio.get_event_loop()
        self.session = {"id": new_id("rc"), "goal": goal, "source": source, "device": device,
                        "started_at": now_iso(), "steps": []}
        self.state, self.pause_reason = "acting", ""
        await self.db.execute("INSERT INTO remote_sessions (id, goal, source, device, started_at) VALUES (?,?,?,?,?)",
                              (self.session["id"], goal, source, device, self.session["started_at"]))
        self.banner.show(self._banner_text())
        self.hotkey.start()
        self._expected, self._our_time, self._our_tick = desktop.cursor(), time.monotonic(), desktop.tick()
        self._watch = asyncio.ensure_future(self._watch_owner())
        self._publish("started")
        logger.info("in control for: %s (%s)", truncate(goal, 80), source)
        return dict(self.session)

    async def end(self, outcome: str) -> None:
        if self.session is None:
            return
        session, self.session = self.session, None
        self.state = "idle"
        if self._watch is not None:
            self._watch.cancel()
            self._watch = None
        self.hotkey.stop()
        self.banner.hide()
        await self.db.execute("UPDATE remote_sessions SET ended_at = ?, outcome = ?, steps = ? WHERE id = ?",
                              (now_iso(), outcome, json.dumps(session["steps"][-200:], default=str), session["id"]))
        self._publish("ended", outcome=outcome, session=session)
        logger.info("let go of the mouse and keyboard: %s", truncate(outcome, 120))

    async def pause(self, why: str, by: str = "owner") -> Dict[str, Any]:
        if self.session is None or self.state != "acting":
            return self.status()
        self.state, self.pause_reason = "paused", why
        self.banner.state("paused")
        self.banner.say(f"JARVIS paused: {why}. Say “resume” to carry on, or “stop”.")
        self._publish("paused", why=why, by=by)
        await self._tell("⏸️ Paused", f"I stopped using the PC for “{truncate(self.session['goal'], 80)}”: {why}. "
                                     "Say “resume” to carry on, or “stop”.")
        return self.status()

    async def resume(self, by: str = "owner") -> Dict[str, Any]:
        if self.session is None or self.state != "paused":
            return self.status()
        if self._guardian is not None and self._guardian.locked:
            raise PermissionError("JARVIS is locked down: it can't resume.")
        self.state, self.pause_reason = "acting", ""
        self._expected, self._our_time, self._our_tick = desktop.cursor(), time.monotonic(), desktop.tick()
        self.banner.state("acting")
        self.banner.say(self._banner_text())
        self._publish("resumed", by=by)
        return self.status()

    async def stop(self, why: str = "stopped", by: str = "owner") -> Dict[str, Any]:
        """Always works. The task loop sees it at its next action and wraps up."""
        if self.session is None:
            return {"stopped": False, "detail": "JARVIS wasn't using the PC."}
        self.state = "stopping"
        self.pause_reason = why
        self.banner.say(f"Stopping: {why}")
        self._publish("stopping", why=why, by=by)
        # Nothing running to notice it (a session left open): end it here.
        await asyncio.sleep(0)
        if self.session is not None and not self.session.get("running"):
            await self.end(f"stopped: {why}")
        return {"stopped": True, "detail": why}

    # -- every action ------------------------------------------------------------------------
    async def act(self, description: str, fn: Callable[..., Any], *args: Any) -> Any:
        """One action on the real desktop, gated: refused after a stop, held while paused."""
        await self.checkpoint()
        loop = asyncio.get_event_loop()
        self._our_time = time.monotonic()
        try:
            result = await loop.run_in_executor(None, fn, *args)
        finally:
            self._expected, self._our_time, self._our_tick = desktop.cursor(), time.monotonic(), desktop.tick()
        self.note(description)
        return result

    async def checkpoint(self) -> None:
        if self.session is None:
            raise Stopped("JARVIS isn't in control.")
        waited = 0.0
        while self.state == "paused":
            await asyncio.sleep(0.25)
            waited += 0.25
            if waited > PAUSE_TIMEOUT_S:
                await self.stop("paused too long", by="jarvis")
        if self.state == "stopping" or self.session is None:
            raise Stopped(self.pause_reason or "stopped")

    def note(self, step: str, **extra: Any) -> None:
        if self.session is None:
            return
        entry = {"at": now_iso(), "step": truncate(step, 300), **extra}
        self.session["steps"].append(entry)
        self.banner.say(f"JARVIS: {truncate(step, 70)} · {STOP_KEY} stops")
        self._publish("step", step=entry["step"], **extra)

    async def shot(self, monitor: Optional[int] = None, max_edge: int = 1280) -> Dict[str, Any]:
        """A screenshot, kept for the phone, Discord or the vision model."""
        loop = asyncio.get_event_loop()

        def take():
            image = desktop.screenshot(monitor)
            full = image.size
            if max(full) > max_edge:
                image.thumbnail((max_edge, max_edge))
            shot_id = new_id("shot")
            path = desktop.save_shot(image, self.shots, shot_id)
            return {"id": shot_id, "path": str(path), "width": image.size[0], "height": image.size[1],
                    "scale": full[0] / image.size[0], "bounds": desktop.screen_bounds(monitor)}

        result = await loop.run_in_executor(None, take)
        self._prune()
        return result

    def shot_path(self, shot_id: str) -> Optional[Path]:
        path = self.shots / f"{shot_id}.jpg"
        return path if path.exists() and path.parent == self.shots and shot_id.startswith("shot_") else None

    def _prune(self) -> None:
        try:
            shots = sorted(self.shots.glob("shot_*.jpg"), key=lambda p: p.stat().st_mtime)
            for old in shots[:-KEEP_SHOTS]:
                old.unlink(missing_ok=True)
        except Exception:
            pass

    # -- the owner's hand wins -----------------------------------------------------------------
    async def _watch_owner(self) -> None:
        try:
            while self.session is not None:
                await asyncio.sleep(0.25)
                if self.state != "acting" or time.monotonic() - self._our_time < SETTLE_S:
                    continue
                moved = self._expected is not None and math.dist(desktop.cursor(), self._expected) > MOVED_PX
                typed = desktop.last_input_tick() - self._our_tick > int(SETTLE_S * 1000)
                if moved or typed:
                    await self.pause("you moved the mouse" if moved else "you used the keyboard", by="owner")
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("the owner watcher failed")

    def _hotkey_pressed(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(
                lambda: asyncio.ensure_future(self.stop(f"you pressed {STOP_KEY}", by="owner")))

    async def _on_lockdown(self, why: str):
        if self.session is not None:
            await self.stop(f"locked down: {why}", by="guardian")
            return "remote control of the PC"
        return ""

    # -- telling ---------------------------------------------------------------------------------
    def _banner_text(self) -> str:
        goal = truncate(self.session["goal"], 60) if self.session else ""
        return f"JARVIS is using your PC: {goal} · {STOP_KEY} stops · moving the mouse pauses"

    def _publish(self, kind: str, **detail: Any) -> None:
        session = detail.pop("session", None) or self.session or {}
        bus.publish("remote.progress", {"kind": kind, "session": session.get("id"), "goal": session.get("goal"),
                                        "state": self.state, **detail}, source="remote")

    async def _tell(self, title: str, body: str) -> None:
        if self.notifications is not None:
            try:
                await self.notifications.create(title, body, "high", source="remote")
            except Exception:
                logger.debug("couldn't tell the owner", exc_info=True)

    def status(self) -> Dict[str, Any]:
        session = self.session or {}
        return {"enabled": self.enabled, "available": self.available, "state": self.state,
                "reason": self.pause_reason, "goal": session.get("goal", ""), "session": session.get("id", ""),
                "steps": (session.get("steps") or [])[-12:], "stop_key": STOP_KEY,
                "monitors": desktop.monitors() if self.available else []}
