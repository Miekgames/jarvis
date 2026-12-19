"""v27 -- widgets, and a screen that's still there after a restart (2.4).

  * widgets        -- the optional cards on the main screen: what kind, where, how big, its settings. Removing
                      one only hides it, so "bring back my pushup widget" has everything it had.
  * widget_presets -- a whole layout kept under a name ("school day", "gaming").
  * saved_state    -- small things to find again at the next start: the results board that's up, the last one
                      cleared, the last nightly self-check.
  * held_back      -- commands JARVIS's own rules stopped because the words didn't seem to ask for them, so
                      "why didn't you do that?" has an answer.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V27: List[str] = [
    """CREATE TABLE IF NOT EXISTS widgets (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        settings TEXT NOT NULL DEFAULT '{}',
        x INTEGER NOT NULL DEFAULT 0,
        y INTEGER NOT NULL DEFAULT 0,
        w INTEGER NOT NULL DEFAULT 2,
        h INTEGER NOT NULL DEFAULT 2,
        hidden INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS widget_presets (
        name TEXT PRIMARY KEY,
        layout TEXT NOT NULL DEFAULT '[]',
        moods TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS saved_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS held_back (
        id TEXT PRIMARY KEY,
        at TEXT NOT NULL,
        said TEXT NOT NULL DEFAULT '',
        tool TEXT NOT NULL,
        arguments TEXT NOT NULL DEFAULT '{}',
        why TEXT NOT NULL DEFAULT '',
        conversation_id TEXT NOT NULL DEFAULT '',
        ran_at TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_held_back_at ON held_back(at)",
]
