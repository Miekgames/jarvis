"""v30 -- what JARVIS did each day, counted (3.0, the owner's list 80: the weekly JARVIS report).

  * tool_tally -- for each day and command (tool), how many times it ran for the owner and how many of those
                  failed. Only counts: never what was asked or what came back.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V30: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS tool_tally (
        day     TEXT NOT NULL,
        tool    TEXT NOT NULL,
        ran     INTEGER NOT NULL DEFAULT 0,
        failed  INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, tool)
    )
    """,
]
