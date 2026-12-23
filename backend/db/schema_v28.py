"""v28 -- earlier days (3.0).

  * days -- one row per day JARVIS was used: a few lines on what was talked about, what was done (the commands
            that ran, as the history has them), and whether the owner said to forget it. Made the first quiet
            moment after the day is over; nothing in it that isn't in the conversations or the history already.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V28: List[str] = [
    """CREATE TABLE IF NOT EXISTS days (
        day TEXT PRIMARY KEY,
        summary TEXT NOT NULL DEFAULT '',
        topics TEXT NOT NULL DEFAULT '[]',
        done TEXT NOT NULL DEFAULT '[]',
        said INTEGER NOT NULL DEFAULT 0,
        by_model INTEGER NOT NULL DEFAULT 0,
        forgotten INTEGER NOT NULL DEFAULT 0,
        made_at TEXT NOT NULL
    )""",
]
