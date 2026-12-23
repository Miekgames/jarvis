"""v29 -- what was worked on each day (3.0).

  * days.work -- the documents, projects and pages the owner spent time on that day, read from the focused windows'
                 titles JARVIS already notes (services/work_log.py). Encrypted like the rest of the day.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V29: List[str] = [
    "ALTER TABLE days ADD COLUMN work TEXT NOT NULL DEFAULT '[]'",
]
