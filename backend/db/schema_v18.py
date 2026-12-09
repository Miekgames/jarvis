"""v18 -- the Remote Control Engine: control sessions, their steps, and authorized devices.

`remote_sessions` is every time JARVIS took the real mouse and keyboard: for
what, who asked (and from which device), every step it took, and how it ended.
`remote_devices` is each phone or Discord account the owner authorized to
watch or control the PC: a hashed token (the token itself never stored), what
it may do, when it was last seen, when it expires, and whether it was
disconnected.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V18: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS remote_sessions (
        id          TEXT PRIMARY KEY,
        goal        TEXT NOT NULL DEFAULT '',
        source      TEXT NOT NULL DEFAULT '',
        device      TEXT NOT NULL DEFAULT '',
        started_at  TEXT NOT NULL,
        ended_at    TEXT NOT NULL DEFAULT '',
        outcome     TEXT NOT NULL DEFAULT '',
        steps       TEXT NOT NULL DEFAULT '[]'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_remote_sessions_started ON remote_sessions(started_at)",
    """
    CREATE TABLE IF NOT EXISTS remote_devices (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL,
        kind        TEXT NOT NULL DEFAULT 'phone',
        token_hash  TEXT NOT NULL DEFAULT '',
        can_view    INTEGER NOT NULL DEFAULT 1,
        can_control INTEGER NOT NULL DEFAULT 0,
        can_approve INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL,
        last_seen   TEXT NOT NULL DEFAULT '',
        expires_at  TEXT NOT NULL,
        revoked     INTEGER NOT NULL DEFAULT 0
    )
    """,
]
