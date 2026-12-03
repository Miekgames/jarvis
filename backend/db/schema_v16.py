"""v16 -- workouts: sessions and the sets logged in them, by voice.

"Jarvis, it's time to work out" starts a session; "did 10 at 50" logs a set of
the exercise in hand. What was logged is kept, so "last time you did 50" is
read from the record, never guessed.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V16: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS workout_sessions (
        id          TEXT PRIMARY KEY,
        started_at  TEXT NOT NULL,
        ended_at    TEXT NOT NULL DEFAULT '',
        checklist   TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workout_sets (
        id          TEXT PRIMARY KEY,
        session_id  TEXT NOT NULL,
        exercise    TEXT NOT NULL,
        reps        INTEGER,
        weight      REAL,
        unit        TEXT NOT NULL DEFAULT '',
        sets        INTEGER NOT NULL DEFAULT 1,
        created_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_workout_sets_exercise ON workout_sets (exercise, created_at)",
]
