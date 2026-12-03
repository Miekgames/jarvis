"""Marks work as background, so its model calls give way to the owner.

Set at the start of a task worker or the local coder's session. Tasks they
create inherit it. The orchestrator waits before a background model call
while the owner is talking to JARVIS: one graphics card holds one model at a
time, and a coder writing a file held it for a minute at a stretch.
"""
from __future__ import annotations

import contextvars

BACKGROUND: "contextvars.ContextVar[bool]" = contextvars.ContextVar("jarvis_background", default=False)


def mark_background() -> None:
    BACKGROUND.set(True)
