"""v15 -- life goals: medium and long term, with progress.

A goal is either measurable (save $5,000; read 24 books) -- progress is its
number -- or not (learn Spanish; run a 5k) -- progress is its milestones.
Check-ins are kept, so "how am I doing?" is arithmetic over what was
reported, never a guess.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V15: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS life_goals (
        id             TEXT PRIMARY KEY,
        title          TEXT NOT NULL,
        horizon        TEXT NOT NULL DEFAULT 'medium',
        unit           TEXT NOT NULL DEFAULT '',
        start_value    REAL NOT NULL DEFAULT 0,
        target_value   REAL,
        current_value  REAL NOT NULL DEFAULT 0,
        deadline       TEXT NOT NULL DEFAULT '',
        why            TEXT NOT NULL DEFAULT '',
        status         TEXT NOT NULL DEFAULT 'active',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL,
        last_checkin   TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS goal_milestones (
        id          TEXT PRIMARY KEY,
        goal_id     TEXT NOT NULL REFERENCES life_goals(id) ON DELETE CASCADE,
        title       TEXT NOT NULL,
        due         TEXT NOT NULL DEFAULT '',
        done        INTEGER NOT NULL DEFAULT 0,
        position    INTEGER NOT NULL DEFAULT 0,
        done_at     TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS goal_checkins (
        id          TEXT PRIMARY KEY,
        goal_id     TEXT NOT NULL REFERENCES life_goals(id) ON DELETE CASCADE,
        value       REAL,
        note        TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_goal_checkins ON goal_checkins(goal_id, created_at)",
]
