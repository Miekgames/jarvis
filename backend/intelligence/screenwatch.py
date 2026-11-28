"""Watching the screen, while the owner has it switched on.

"Watch my screen" -> every few seconds, note what changed in the window in
front: the app, its title, and the text it shows (read through UI
Automation, the cheap and exact way). Now and then -- at most once a minute,
when the picture changed a lot and nothing heavy is running -- the local
vision model describes the screen in a sentence, for what text can't say.

So "what just happened on my screen?", "what was that error?" and "what was
I reading ten minutes ago?" have answers, and an error that pops up can be
offered help with (see proactive.py), without asking for a screenshot.

What keeps this decent:

  * Off until the owner turns it on, and the status rail shows it's on.
  * Everything stays on this PC (the vision model is the local one; a cloud
    model is never used here), and moments older than two hours are deleted.
  * Password managers, private/incognito windows and anything titled like a
    password or bank page are skipped entirely, and games aren't read.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.events import bus
from ..core.util import new_id, now_iso, truncate, utcnow

logger = logging.getLogger("jarvis.screenwatch")

TICK_S = 4.0
LOOK_EVERY_S = 600.0               # the vision model shares the graphics card with the chat model
KEEP_HOURS = 2
PRIVATE_APPS = re.compile(r"1password|keepass|bitwarden|lastpass|dashlane|keeper|roboform|enpass|"
                          r"credential|lockapp|logonui|consent", re.I)
PRIVATE_TITLES = re.compile(r"\bpassword|\bpasscode|\bincognito\b|\binprivate\b|private\s+(?:browsing|window)|"
                            r"\bbank(?:ing)?\b|\bsign\s*in\b|\blog\s*in\b|two.factor|\b2fa\b|verification\s+code", re.I)
ERROR_WORDS = re.compile(r"\b(?:error|exception|traceback|failed|failure|fatal|crash(?:ed)?|not\s+responding|"
                         r"access\s+(?:is\s+)?denied|cannot|can'?t\s+(?:find|open|connect)|couldn'?t|unable\s+to|"
                         r"0x[0-9a-f]{8})\b", re.I)


def private(app: str, title: str) -> bool:
    return bool(PRIVATE_APPS.search(app or "") or PRIVATE_TITLES.search(title or ""))


def new_lines(before: str, after: str) -> List[str]:
    """Lines in `after` that weren't in `before`: what appeared."""
    old = set(l.strip() for l in (before or "").splitlines() if l.strip())
    return [l.strip() for l in (after or "").splitlines() if l.strip() and l.strip() not in old]


def errors_in(lines: List[str], title: str = "") -> List[str]:
    found = [l for l in lines if ERROR_WORDS.search(l) and 6 <= len(l) <= 400]
    if ERROR_WORDS.search(title or ""):
        found.insert(0, title)
    return found[:3]


def picture_changed(before: Optional[List[int]], after: List[int], threshold: float = 12.0) -> bool:
    """Mean difference of two tiny greyscale thumbnails, 0-255."""
    if not before or len(before) != len(after):
        return True
    return sum(abs(a - b) for a, b in zip(before, after)) / len(after) >= threshold


class ScreenWatch:
    def __init__(self, db, settings, settings_store, activity, vision=None, apps_ui=None, gaming=None):
        self.db = db
        self.settings = settings
        self.settings_store = settings_store
        self.activity = activity
        self.vision = vision
        self.apps_ui = apps_ui
        self.gaming = gaming
        self._task: Optional[asyncio.Task] = None
        self._last_key = ""
        self._last_text: Dict[str, str] = {}
        self._last_thumb: Optional[List[int]] = None
        self._last_look = 0.0
        self._last_error = ""
        self._last_purge = 0.0
        self.looking = False

    # -- on / off --------------------------------------------------------
    async def is_on(self) -> bool:
        return bool((await self.settings_store.get("screen_watch", {}) or {}).get("on"))

    async def switch(self, on: bool) -> Dict[str, Any]:
        config = dict(await self.settings_store.get("screen_watch", {}) or {})
        config["on"] = bool(on)
        await self.settings_store.set("screen_watch", config)
        if on:
            await self.start()
        else:
            await self.stop()
            removed = await self.forget()
            config["forgot"] = removed
        bus.publish("screen_watch.changed", {"on": bool(on)}, source="screenwatch")
        await self.activity.record("Screen watching " + ("on" if on else "off"), source="screenwatch")
        return config

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="screen-watch")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def boot(self) -> None:
        """At start-up: carry on if the owner left it on."""
        if await self.is_on():
            await self.start()

    # -- the loop --------------------------------------------------------
    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("screen watch tick failed", exc_info=True)
            await asyncio.sleep(TICK_S)

    async def tick(self) -> Optional[Dict[str, Any]]:
        """One look at the window in front. Returns the moment recorded, if any."""
        if time.monotonic() - self._last_purge > 600:
            self._last_purge = time.monotonic()
            await self.purge()
        if self.apps_ui is None:
            return None
        if self.gaming is not None:
            try:
                if await self.gaming.current():
                    return None                           # games aren't read
            except Exception:
                pass
        window = await self.apps_ui.foreground()
        if window is None or private(window.process, window.title):
            return None
        try:
            text = await asyncio.wait_for(self.apps_ui.text_of(window), timeout=4.0)
        except (asyncio.TimeoutError, Exception):
            text = ""
        text = truncate(text, 6000)
        key = hashlib.sha1(f"{window.process}|{window.title}|{text}".encode("utf-8", "replace")).hexdigest()
        moment = None
        if key != self._last_key:
            self._last_key = key
            appeared = new_lines(self._last_text.get(window.title, ""), text)
            self._last_text[window.title] = text
            if len(self._last_text) > 40:
                self._last_text.pop(next(iter(self._last_text)))
            errors = errors_in(appeared, window.title)
            moment = await self._save(window.process, window.title,
                                      "\n".join(appeared[:40]) if appeared else truncate(text, 1500),
                                      kind="error" if errors else "change")
            if errors and errors[0] != self._last_error:
                self._last_error = errors[0]
                bus.publish("screen.error", {"app": window.process, "title": window.title,
                                             "error": truncate(errors[0], 300), "moment": moment["id"]},
                            source="screenwatch")
        await self._maybe_look(window)
        return moment

    async def _maybe_look(self, window) -> None:
        """A sentence from the local vision model when the picture changed a lot."""
        if self.vision is None or self.looking or time.monotonic() - self._last_look < LOOK_EVERY_S:
            return
        # Not mid-conversation: loading the vision model would push the chat model out.
        orchestrator = getattr(self.vision, "orchestrator", None)
        if orchestrator is not None and time.monotonic() - getattr(orchestrator, "last_chat_at", 0.0) < 180:
            return
        thumb = await asyncio.get_event_loop().run_in_executor(None, _thumbnail)
        if thumb is None or not picture_changed(self._last_thumb, thumb):
            return
        self._last_thumb = thumb
        self._last_look = time.monotonic()
        self.looking = True
        try:
            said = await self.vision.describe_locally(
                "In one or two sentences, say what is on this screen: the app, what the person is "
                "doing, and any message, error or dialog shown. Only what you can see.")
        except Exception as exc:
            logger.debug("screen look skipped: %s", exc)
            said = ""
        finally:
            self.looking = False
        if said:
            await self._save(window.process, window.title, "", summary=truncate(said, 600), kind="look")

    async def _save(self, app: str, title: str, text: str, summary: str = "", kind: str = "change") -> Dict[str, Any]:
        moment = {"id": new_id("scr"), "ts": now_iso(), "app": app, "title": truncate(title, 300),
                  "text": truncate(text, 4000), "summary": summary, "kind": kind}
        await self.db.execute(
            "INSERT INTO screen_moments (id, ts, app, title, text, summary, kind) VALUES (?,?,?,?,?,?,?)",
            tuple(moment[k] for k in ("id", "ts", "app", "title", "text", "summary", "kind")))
        return moment

    # -- reading back ----------------------------------------------------
    async def recent(self, minutes: int = 10, limit: int = 60) -> List[Dict[str, Any]]:
        since = (utcnow() - timedelta(minutes=max(1, minutes))).isoformat()
        rows = await self.db.fetch_all(
            "SELECT * FROM screen_moments WHERE ts >= ? ORDER BY ts DESC, rowid DESC LIMIT ?", (since, limit))
        return list(reversed([dict(r) for r in rows]))

    async def errors(self, minutes: int = 30) -> List[Dict[str, Any]]:
        return [m for m in await self.recent(minutes, 200) if m["kind"] == "error"]

    async def purge(self) -> int:
        cutoff = (utcnow() - timedelta(hours=KEEP_HOURS)).isoformat()
        return await self.db.execute("DELETE FROM screen_moments WHERE ts < ?", (cutoff,))

    async def forget(self) -> int:
        self._last_text.clear()
        self._last_key = ""
        return await self.db.execute("DELETE FROM screen_moments")

    async def status(self) -> Dict[str, Any]:
        count = await self.db.fetch_value("SELECT COUNT(*) FROM screen_moments", default=0)
        return {"on": await self.is_on(), "running": self.running, "moments": int(count or 0),
                "keeps_hours": KEEP_HOURS}


def describe_moments(moments: List[Dict[str, Any]]) -> str:
    """The moments as notes the model (or a person) can read."""
    from ..core.util import parse_iso

    lines = []
    for m in moments:
        try:
            when = parse_iso(m["ts"]).astimezone().strftime("%H:%M:%S")
        except Exception:
            when = m["ts"][11:19]
        what = m.get("summary") or m.get("text") or ""
        tag = {"error": "ERROR ", "look": "seen: "}.get(m.get("kind"), "")
        lines.append(f"[{when}] {m.get('app')} — {m.get('title')}: {tag}{truncate(' '.join(what.split()), 500)}")
    return "\n".join(lines)


def _thumbnail() -> Optional[List[int]]:
    """A 32x18 greyscale picture of the screen, to tell if it changed."""
    try:
        from PIL import ImageGrab

        image = ImageGrab.grab(all_screens=False)
        small = image.convert("L").resize((32, 18))
        return list(small.getdata())
    except Exception:
        return None
