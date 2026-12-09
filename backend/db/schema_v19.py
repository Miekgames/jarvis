"""v19 -- the intelligence upgrade: lessons from corrections, and one conversation everywhere.

`lessons` is what JARVIS learned when the owner corrected it: "no, I meant the
next song" after "skip this" teaches that "skip this" means the next song (a
meaning), and "no, don't open it in the browser" a standing rule. Each is
shown to the owner when learned and can be forgotten.

`messages.source` says where each message was said -- the app, the wake word,
Discord -- now that the app, the phone and Discord carry on one conversation,
so each place can show where a message came from.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V19: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS lessons (
        id              TEXT PRIMARY KEY,
        kind            TEXT NOT NULL,                  -- meaning | rule
        said            TEXT NOT NULL DEFAULT '',       -- the owner's words that were misread
        meant           TEXT NOT NULL DEFAULT '',       -- what they meant, or the rule itself
        tool            TEXT NOT NULL DEFAULT '',       -- the command that got it right
        wrong_tool      TEXT NOT NULL DEFAULT '',       -- what ran instead, the first time
        conversation_id TEXT NOT NULL DEFAULT '',
        created_at      TEXT NOT NULL,
        used            INTEGER NOT NULL DEFAULT 0,
        last_used       TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_lessons_created ON lessons(created_at)",
    "ALTER TABLE messages ADD COLUMN source TEXT NOT NULL DEFAULT ''",
]
