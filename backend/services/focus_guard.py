"""Focus mode (3.0, the owner's list 26): "focus for 45 minutes on my essay".

A real focus session (services/focus.py counts it), focus mode on (only critical interruptions get through), the
time left on the screen (components/FocusPill.tsx) with an End button, and a gentle nudge when the owner drifts
to something distracting -- YouTube in the browser, a game, Netflix -- for over a minute: "Back to your essay?".
A nudge is only words on the screen, at most one every ten minutes; nothing is closed or blocked. When the time
is up (or they say "stop focusing") the mode goes back to what it was and JARVIS says how it went: how long, how
often they drifted and to what, and how many notifications waited.

What counts as distracting is worked out from the app's name and the window's title, on the PC. The owner's
"allowed" words (music by default) never count.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Callable, Dict, List, Optional

from ..core.util import now_iso

logger = logging.getLogger("jarvis.focus_guard")

SETTING = "focus_guard"
DEFAULTS = {"nudge": True, "nudge_after_s": 60, "allowed": ["spotify", "music"]}
NUDGE_GAP_S = 600                 # at most one nudge every ten minutes
TICK_S = 5.0

_SITES = (("youtube", "YouTube"), ("netflix", "Netflix"), ("twitch", "Twitch"), ("reddit", "Reddit"),
          ("tiktok", "TikTok"), ("instagram", "Instagram"), ("facebook", "Facebook"), ("twitter", "X"),
          ("x.com", "X"), ("disney+", "Disney+"), ("prime video", "Prime Video"), ("hulu", "Hulu"),
          ("9gag", "9GAG"), ("crunchyroll", "Crunchyroll"), ("kick.com", "Kick"))
_GAMES = ("steam", "epicgameslauncher", "riotclient", "leagueoflegends", "valorant", "battle.net", "minecraft",
          "csgo", "cs2", "dota2", "fortniteclient", "rocketleague", "gtav", "eldenring", "robloxplayerbeta",
          "overwatch", "eadesktop", "ubisoftconnect")
_BROWSERS = ("chrome", "firefox", "msedge", "brave", "opera", "arc", "zen", "safari")


def distraction(app: str, title: str, allowed: List[str]) -> Optional[str]:
    """The distracting thing in front ("YouTube", "Steam"), or None. Allowed words always win."""
    app_l = (app or "").lower().replace(".exe", "")
    title_l = (title or "").lower()
    if any(word and (word.lower() in app_l or word.lower() in title_l) for word in allowed):
        return None
    if any(game in app_l for game in _GAMES):
        return (app or "a game").replace(".exe", "")
    if any(browser in app_l for browser in _BROWSERS) or "netflix" in app_l:
        for needle, name in _SITES:
            if re.search(r"(?<![a-z])" + re.escape(needle) + r"(?![a-z])", title_l):
                return name
    return None


def yours(goal: str) -> str:
    """"my essay" said by the owner is "your essay" said back."""
    return re.sub(r"\bmy\b", "your", re.sub(r"\bMy\b", "Your", goal or ""))


def _minutes(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return "under a minute"
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


class FocusGuard:
    def __init__(self, services: Dict[str, Any], clock: Callable[[], float] = time.monotonic) -> None:
        self.services = services
        self.clock = clock
        self.session: Optional[Dict[str, Any]] = None
        self._task: Optional[asyncio.Task] = None

    # -- settings --------------------------------------------------------------
    def _settings(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        saved = store.get_cached(SETTING, {}) if store is not None else {}
        return {**DEFAULTS, **(saved or {})}

    # -- starting and ending -------------------------------------------------------
    async def begin(self, minutes: int = 25, goal: str = "") -> Dict[str, Any]:
        if self.session is not None:
            left = max(0, self.session["ends"] - self.clock())
            raise ValueError(f"A focus session is already running ({_minutes(left)} left). Say “stop focusing” "
                             "to end it first.")
        minutes = max(1, min(int(minutes or 25), 480))
        goal = " ".join((goal or "").split())[:120]
        focus = self.services.get("focus")
        record = None
        if focus is not None:
            try:
                record = await focus.start_session(goal, minutes)
            except ValueError:
                await focus.end_session("ended", "replaced by a new focus session")
                record = await focus.start_session(goal, minutes)
        store = self.services.get("settings_store")
        notify_before = ""
        if store is not None:
            try:
                notify_before = str(((await store.get("notifications", {})) or {}).get("min_priority") or "low")
            except Exception:
                notify_before = ""
        modes = self.services.get("modes")
        previous = "normal"
        if modes is not None:
            try:
                previous = await modes.active()
                if previous != "focus":
                    await modes.activate("focus")
            except Exception:
                logger.debug("focus mode not switched on", exc_info=True)
        now = self.clock()
        self.session = {"goal": goal, "minutes": minutes, "started": now, "ends": now + minutes * 60,
                        "started_at": now_iso(), "previous_mode": previous if previous != "focus" else "normal",
                        "drifts": [], "drifting": None, "nudged_at": None,
                        "record_id": (record or {}).get("id"), "notify_before": notify_before}
        self._publish()
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._watch())
        return self.state()

    async def end(self, status: str = "ended") -> Dict[str, Any]:
        """Ends the session (status "completed" when the time ran out) and says how it went."""
        session = self.session
        if session is None:
            return {"on": False, "said": "No focus session is running."}
        self._close_drift(session)
        self.session = None
        held = await self._held_since(session["started_at"])     # before the "finished" note of its own
        if self._task is not None and not self._task.done() and self._task is not asyncio.current_task():
            self._task.cancel()
        self._task = None
        modes = self.services.get("modes")
        if modes is not None:
            try:
                if await modes.active() == "focus":
                    await modes.activate(session["previous_mode"])
            except Exception:
                logger.debug("mode not restored", exc_info=True)
        await self._restore_notifications(session.get("notify_before") or "")
        focus = self.services.get("focus")
        if focus is not None:
            try:
                await focus.end_session(status, f"{len(session['drifts'])} drift(s)")
            except Exception:
                logger.debug("focus session not closed", exc_info=True)
        said = self.summary(session, status, held, self.clock())
        self._publish()
        from ..core.events import bus

        bus.publish("focus.done", {"said": said, "status": status}, source="focus")
        return {"on": False, "said": said, "drifts": session["drifts"], "held": held}

    @staticmethod
    def summary(session: Dict[str, Any], status: str, held: int, now: float) -> str:
        spent = min(now, session["ends"]) - session["started"] if status == "completed" else now - session["started"]
        what = f" on {yours(session['goal'])}" if session["goal"] else ""
        text = (f"Focus done: {_minutes(spent)}{what}." if status == "completed"
                else f"Focus ended after {_minutes(spent)}{what}.")
        drifts = session["drifts"]
        if not drifts:
            text += " You didn't drift once."
        else:
            by: Dict[str, float] = {}
            for drift in drifts:
                by[drift["what"]] = by.get(drift["what"], 0.0) + drift["seconds"]
            parts = ", ".join(f"{name} {_minutes(seconds)}" for name, seconds in
                              sorted(by.items(), key=lambda kv: -kv[1])[:3])
            text += f" You drifted {len(drifts)} time{'s' if len(drifts) != 1 else ''} ({parts})."
        if held:
            text += (f" {held} notification{'s' if held != 1 else ''} came in while you focused — say “what did I "
                     "miss” to hear them.")
        return text

    async def _restore_notifications(self, before: str) -> None:
        """Focus mode turns notifications down to critical-only, and the Normal mode doesn't turn them back up:
        they go back to what they were, unless the mode now on sets its own level."""
        store, modes = self.services.get("settings_store"), self.services.get("modes")
        if store is None or not before or before == "critical":
            return
        try:
            if modes is not None:
                spec = await modes.get(await modes.active()) or {}
                own = ((spec.get("config") or {}).get("settings") or {}).get("notifications") or {}
                if own.get("min_priority"):
                    return
            if ((await store.get("notifications", {})) or {}).get("min_priority") == "critical":
                await store.patch("notifications", {"min_priority": before}, actor="focus")
        except Exception:
            logger.debug("notifications not turned back up", exc_info=True)

    # -- watching -----------------------------------------------------------------
    async def on_window(self, event) -> None:
        """awareness.focus / awareness.title: the app or the title in front changed."""
        if self.session is None:
            return
        data = getattr(event, "data", event) or {}
        self.saw(str(data.get("app") or ""), str(data.get("title") or ""))

    async def on_mode(self, event) -> None:
        """The owner switched focus mode off some other way (the mode picker, "gaming mode"): the session ends too."""
        data = getattr(event, "data", None) or {}
        if self.session is not None and data.get("previous") == "focus" and data.get("mode") != "focus":
            self.session["previous_mode"] = data.get("mode") or "normal"
            await self.end("ended")

    def saw(self, app: str, title: str) -> None:
        session = self.session
        if session is None:
            return
        name = distraction(app, title, list(self._settings().get("allowed") or []))
        drifting = session["drifting"]
        if name and drifting and drifting["what"] == name:
            return
        self._close_drift(session)
        if name:
            session["drifting"] = {"what": name, "since": self.clock(), "nudged": False}

    def _close_drift(self, session: Dict[str, Any]) -> None:
        drifting = session.get("drifting")
        if drifting is None:
            return
        seconds = self.clock() - drifting["since"]
        if seconds >= 20:                          # a glance at a tab isn't a drift
            session["drifts"].append({"what": drifting["what"], "seconds": seconds})
        session["drifting"] = None

    async def tick(self) -> Optional[str]:
        """One look: is the time up, and has a drift gone on long enough for a nudge? Returns a nudge's words."""
        session = self.session
        if session is None:
            return None
        now = self.clock()
        if now >= session["ends"]:
            await self.end("completed")
            return None
        drifting = session["drifting"]
        settings = self._settings()
        if (drifting is None or drifting["nudged"] or not settings.get("nudge", True)
                or now - drifting["since"] < float(settings.get("nudge_after_s", 60))):
            return None
        if session["nudged_at"] is not None and now - session["nudged_at"] < NUDGE_GAP_S:
            return None
        drifting["nudged"] = True
        session["nudged_at"] = now
        goal = session["goal"]
        words = (f"Back to {yours(goal)}? {drifting['what']} will keep." if goal
                 else f"Still focusing? {drifting['what']} will keep.")
        focus = self.services.get("focus")
        if focus is not None:
            try:
                await focus.interrupt(drifting["what"])
            except Exception:
                logger.debug("drift not counted", exc_info=True)
        from ..core.events import bus

        bus.publish("focus.nudge", {"text": words, "what": drifting["what"]}, source="focus")
        return words

    async def _watch(self) -> None:
        try:
            while self.session is not None:
                await asyncio.sleep(TICK_S)
                await self.tick()
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("focus watch stopped")

    # -- telling -----------------------------------------------------------------
    def state(self) -> Dict[str, Any]:
        session = self.session
        if session is None:
            return {"on": False}
        now = self.clock()
        return {"on": True, "goal": session["goal"], "minutes": session["minutes"],
                "left_s": int(max(0, session["ends"] - now)), "drifts": len(session["drifts"])}

    def _publish(self) -> None:
        from ..core.events import bus

        bus.publish("focus.changed", self.state(), source="focus")

    async def _held_since(self, started_at: str) -> int:
        db = self.services.get("db")
        if db is None:
            return 0
        try:
            return int(await db.fetch_value("SELECT COUNT(*) FROM notifications WHERE ts >= ?", (started_at,),
                                            default=0) or 0)
        except Exception:
            return 0
