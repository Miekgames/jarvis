"""Dictate anywhere (3.0, the owner's list 71): "type this: see you at six" types the words into whatever app or box
is open on the PC, where the cursor already is.

  "type this: <words>"            types them now
  "type this" / "type what I say"  the next thing said is typed (within a minute)
  "start dictating"               everything said is typed until "stop dictating" (or two quiet minutes)

The rules:
* Only the owner's own words: said at the PC or from a device allowed to control it -- never a text message, a
  Discord message, an AI app or an automation (they'd be typing into the owner's window).
* Where: the window in front. If that's JARVIS itself (the owner spoke to its tab), the window they were in just
  before. Never a password field, a password manager, a private window, or a banking or sign-in page.
* A terminal asks first: typed words there are commands.
* Enter is never pressed: new lines become spaces, so a chat message is never sent by dictating.
* The words aren't kept: the audit log notes the window and how many characters, not the text.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional, Tuple

from .screen_sense import is_jarvis, off_limits

NEXT_S = 60.0          # "type this": the words have this long to come
QUIET_S = 120.0        # "start dictating" ends after this long with nothing said
NOT_OWNER = ("connector", "automation", "loop", "offline_queue", "discord", "discord-call", "texts", "sms",
             "background", "system", "agent", "task")


def owner_speaking() -> bool:
    """The request in hand is the owner's own: at the PC, or from a device allowed to control it."""
    from ..security import context as security_context

    request = security_context.current() or {}
    if str(request.get("source") or "text") in NOT_OWNER:
        return False
    return security_context.may("control")


class Dictation:
    def __init__(self, apps_ui: Any = None, awareness: Any = None, clock: Callable[[], float] = time.monotonic):
        self.apps_ui = apps_ui
        self.awareness = awareness
        self.clock = clock
        self.mode: Optional[str] = None          # None, "next" or "on"
        self.until = 0.0
        self.window_title = ""
        self.typed = 0
        self.asked_terminal: Optional[int] = None  # the terminal window the owner said yes to, this session

    # -- state -----------------------------------------------------------
    def waiting(self) -> bool:
        if self.mode and self.clock() > self.until:
            self.stop()
        return self.mode is not None

    def arm(self, mode: str) -> None:
        self.mode = mode
        self.until = self.clock() + (NEXT_S if mode == "next" else QUIET_S)
        self.typed = 0
        self.asked_terminal = None

    def stop(self) -> Dict[str, Any]:
        was = {"mode": self.mode, "typed": self.typed, "window": self.window_title}
        self.mode = None
        self.until = 0.0
        self.asked_terminal = None
        return was

    def view(self) -> Dict[str, Any]:
        on = self.waiting()
        return {"on": on, "mode": self.mode, "window": self.window_title, "typed": self.typed,
                "seconds_left": max(0, int(self.until - self.clock())) if on else 0}

    # -- where -----------------------------------------------------------
    async def target(self) -> Tuple[Any, str]:
        """(window, "") or (None, why not)."""
        apps = self.apps_ui
        if apps is None or not getattr(apps, "available", lambda: {"ok": False})().get("ok"):
            return None, "Typing into other apps only works on the PC running JARVIS (Windows)."
        window = await apps.foreground()
        if window is not None and is_jarvis(window.process, window.title):
            before = getattr(self.awareness, "previous", None) or {}
            window = None
            if before.get("title") and not is_jarvis(before.get("app", ""), before["title"]):
                window = next((w for w in await apps.windows() if w.title == before["title"]), None)
        if window is None:
            return None, ("I don't know which box you mean: JARVIS is in front. Click the box you want the words in, "
                          "then say it again.")
        if off_limits(window.process, window.title):
            return None, (f"I don't type into {window.title or 'that window'}: password managers, private windows, "
                          "banking and sign-in pages are off limits.")
        return window, ""

    async def type(self, text: str) -> Dict[str, Any]:
        """Types into the target. Raises LookupError / PermissionError with words for the owner."""
        window, why = await self.target()
        if window is None:
            raise LookupError(why)
        words = " ".join((text or "").split())
        if self.mode == "on" and self.typed:
            words = " " + words                       # the next sentence, after the last one
        done = await self.apps_ui.type_here(window, words)
        self.window_title = window.title
        self.typed += len(words)
        if self.mode == "on":
            self.until = self.clock() + QUIET_S
        elif self.mode == "next":
            self.stop()
        return {**done, "window": window.title, "app": window.process}

    def is_terminal(self, window: Any) -> bool:
        check = getattr(self.apps_ui, "is_terminal", None)
        return bool(check(window)) if check else False


__all__ = ["Dictation", "NEXT_S", "QUIET_S", "owner_speaking"]
