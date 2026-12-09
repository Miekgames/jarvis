"""v22 -- the digital twin (2.0 stage 10): what JARVIS has learned about how you work.

`twin_items` is the "You" page. One row per thing learned:

  * key        -- a stable id for the thing (kind + a hash, so no names sit in
                  plain text), so a refresh updates the same row instead of
                  adding another.
  * source     -- where it came from: commands, apps, projects, calendar, email.
  * kind       -- favourite_app, app_routine, app_pair, command_routine, ...
  * text       -- the sentence shown ("You usually open Spotify around 9:00").
  * evidence   -- why JARVIS thinks so, in words.
  * data       -- the details it was worked out from (JSON).
  * status     -- active, corrected (owner_text holds the owner's own words) or
                  deleted (kept only so it is never learned again).
  * offer      -- the "ask once" question about it: '' (none yet), asked, yes,
                  no, or undone.
  * rule       -- what a yes set up (an automation id, or a setting and its old
                  value), so it can be undone (JSON).
  * feedback   -- how its quiet suggestion cards went: shown, used, dismissed,
                  ignored, muted (JSON).

text, evidence, data and owner_text are encrypted at rest (security/vault.py).

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V22: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS twin_items (
        id          TEXT PRIMARY KEY,
        key         TEXT NOT NULL UNIQUE,
        source      TEXT NOT NULL,
        kind        TEXT NOT NULL,
        text        TEXT NOT NULL DEFAULT '',
        evidence    TEXT NOT NULL DEFAULT '',
        data        TEXT NOT NULL DEFAULT '{}',
        confidence  REAL NOT NULL DEFAULT 0,
        status      TEXT NOT NULL DEFAULT 'active',
        owner_text  TEXT NOT NULL DEFAULT '',
        offer       TEXT NOT NULL DEFAULT '',
        rule        TEXT NOT NULL DEFAULT '{}',
        feedback    TEXT NOT NULL DEFAULT '{}',
        first_seen  TEXT NOT NULL,
        last_seen   TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_twin_source ON twin_items(source, status)",
]
