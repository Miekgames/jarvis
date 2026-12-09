"""v17 -- the Security Guardian: what it stopped or questioned, and permissions given for a while.

`security_events` is the Guardian's own record -- every action it blocked or
sent to the owner for approval, every lockdown and unlock, every alert -- kept
apart from the general audit log so "what has the guardian done?" has a direct
answer. `permission_grants` holds permissions given for a limited time ("let
it delete files for ten minutes"), each with its expiry.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V17: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS security_events (
        id              TEXT PRIMARY KEY,
        ts              TEXT NOT NULL,
        kind            TEXT NOT NULL,
        severity        TEXT NOT NULL DEFAULT 'info',
        tool            TEXT NOT NULL DEFAULT '',
        rule            TEXT NOT NULL DEFAULT '',
        summary         TEXT NOT NULL DEFAULT '',
        detail          TEXT NOT NULL DEFAULT '{}',
        conversation_id TEXT,
        source          TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_security_events_ts ON security_events(ts)",
    """
    CREATE TABLE IF NOT EXISTS permission_grants (
        id          TEXT PRIMARY KEY,
        key         TEXT NOT NULL,
        scope       TEXT NOT NULL DEFAULT 'owner',
        granted_at  TEXT NOT NULL,
        expires_at  TEXT NOT NULL,
        granted_by  TEXT NOT NULL DEFAULT 'owner',
        revoked     INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_permission_grants_key ON permission_grants(key, expires_at)",
]
