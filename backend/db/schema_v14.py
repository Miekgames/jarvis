"""v14 -- the second brain: open loops.

Everything the owner said they'd do ("I need to email the landlord"), kept
until it's done -- with where it came from, and the reminder made for it if
a time was said.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V14: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS open_loops (
        id           TEXT PRIMARY KEY,
        text         TEXT NOT NULL,
        note_id      TEXT NOT NULL DEFAULT '',
        due_at       TEXT NOT NULL DEFAULT '',
        reminder_id  TEXT NOT NULL DEFAULT '',
        source       TEXT NOT NULL DEFAULT '',
        status       TEXT NOT NULL DEFAULT 'open',
        created_at   TEXT NOT NULL,
        done_at      TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_open_loops_status ON open_loops(status, created_at)",
]
