"""v20 -- the memory upgrade: what's current, what's assumed, and a timeline.

`memory` gains:
  * status      -- current, outdated (something newer replaced it: "I moved to
                   Denver" after "I live in Chicago"), expired (a temporary fact
                   whose time ran out: "I'm in Paris this week"), or rejected
                   (an assumption the owner said was wrong -- kept so it isn't
                   picked up again). Only current memories are used; the rest
                   is history the owner can read and restore.
  * confirmed   -- 1 when the owner said it or confirmed it, 0 when JARVIS picked
                   it up on its own (an assumption until confirmed).
  * confidence  -- 0-100: how sure JARVIS is.
  * replaced_by -- the memory that replaced this one.
  * ended_at    -- when it stopped being current.
  * asked_at    -- when JARVIS last asked the owner to confirm it.

`timeline` holds the important events the owner mentions ("I started a new
job") and each day's journal highlights. Finished goals and projects and past
calendar events are read from their own tables when the timeline is shown, so
nothing is kept twice.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V20: List[str] = [
    "ALTER TABLE memory ADD COLUMN status TEXT NOT NULL DEFAULT 'current'",
    "ALTER TABLE memory ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE memory ADD COLUMN confidence INTEGER NOT NULL DEFAULT 100",
    "ALTER TABLE memory ADD COLUMN replaced_by TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE memory ADD COLUMN ended_at TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE memory ADD COLUMN asked_at TEXT NOT NULL DEFAULT ''",
    # What was picked up without being asked is an assumption until confirmed.
    "UPDATE memory SET confirmed = 0, confidence = 70 WHERE source = 'learned'",
    "CREATE INDEX IF NOT EXISTS idx_memory_status ON memory(status)",
    """
    CREATE TABLE IF NOT EXISTS timeline (
        id          TEXT PRIMARY KEY,
        happened_on TEXT NOT NULL,                  -- YYYY-MM-DD (local date)
        title       TEXT NOT NULL,
        detail      TEXT NOT NULL DEFAULT '',
        kind        TEXT NOT NULL DEFAULT 'life',   -- life | journal
        source      TEXT NOT NULL DEFAULT '',       -- said | learned | journal
        ref         TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_timeline_when ON timeline(happened_on)",
]
