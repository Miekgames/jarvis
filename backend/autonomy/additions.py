"""What the owner adds to a build while it's being built (3.0).

The owner (2026-12-26): "make it so i can like add things while it is working like how i do with you". Said while
a project is running -- "add rain to the game", "tell Claude to also add a night mode" -- it's put here, under the
project's task, and the coder doing the job takes it:

* Claude Code gets it as soon as the step it's on finishes (claude_code.run_pass stops between steps and the
  same session carries on with the addition included), or straight after its pass if that ends first.
* The local coder gets it as its very next job (session.add_owner_jobs).

Nothing is dropped: whatever wasn't taken when the job ends is said in the report.
"""
from __future__ import annotations

import threading
from typing import Dict, List

__all__ = ["add", "take", "waiting", "taken", "forget"]

_LOCK = threading.Lock()
_WAITING: Dict[str, List[str]] = {}
_TAKEN: Dict[str, List[str]] = {}


def add(key: str, text: str) -> int:
    """Put an addition in for a project; how many are now waiting for it."""
    text = " ".join((text or "").split())
    if not key or not text:
        return 0
    with _LOCK:
        queue = _WAITING.setdefault(key, [])
        if text.lower() not in {item.lower() for item in queue}:
            queue.append(text)
        return len(queue)


def take(key: str) -> List[str]:
    """Everything waiting for a project, now handed to its coder."""
    with _LOCK:
        items = _WAITING.pop(key, [])
        if items:
            _TAKEN.setdefault(key, []).extend(items)
        return items


def waiting(key: str) -> List[str]:
    with _LOCK:
        return list(_WAITING.get(key, []))


def taken(key: str) -> List[str]:
    """What the coder was given while it worked -- for the report."""
    with _LOCK:
        return list(_TAKEN.get(key, []))


def forget(key: str) -> None:
    with _LOCK:
        _WAITING.pop(key, None)
        _TAKEN.pop(key, None)
