"""v12 -- the assistant layer.

    screen_moments    what was on screen, while the owner has screen watching on
    image_index       pictures described by the local vision model, to find by look
    kg_nodes/kg_edges the knowledge graph: people, projects, events, files, memories
    research_watches  topics researched on a schedule, with the last report kept
                      so the next one can say what changed

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V12: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS screen_moments (
        id       TEXT PRIMARY KEY,
        ts       TEXT NOT NULL,
        app      TEXT NOT NULL DEFAULT '',
        title    TEXT NOT NULL DEFAULT '',
        text     TEXT NOT NULL DEFAULT '',
        summary  TEXT NOT NULL DEFAULT '',
        kind     TEXT NOT NULL DEFAULT 'change'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_screen_moments_ts ON screen_moments(ts DESC)",
    """
    CREATE TABLE IF NOT EXISTS image_index (
        path        TEXT PRIMARY KEY,
        folder      TEXT NOT NULL DEFAULT '',
        mtime       REAL NOT NULL DEFAULT 0,
        size        INTEGER NOT NULL DEFAULT 0,
        width       INTEGER NOT NULL DEFAULT 0,
        height      INTEGER NOT NULL DEFAULT 0,
        caption     TEXT NOT NULL DEFAULT '',
        text        TEXT NOT NULL DEFAULT '',
        colours     TEXT NOT NULL DEFAULT '',
        indexed_at  TEXT NOT NULL,
        error       TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_image_index_folder ON image_index(folder)",
    """
    CREATE TABLE IF NOT EXISTS kg_nodes (
        id          TEXT PRIMARY KEY,
        kind        TEXT NOT NULL,
        name        TEXT NOT NULL,
        key         TEXT NOT NULL,
        detail      TEXT NOT NULL DEFAULT '',
        source      TEXT NOT NULL DEFAULT '',
        ref         TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        UNIQUE (kind, key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kg_edges (
        id          TEXT PRIMARY KEY,
        src         TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
        dst         TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
        relation    TEXT NOT NULL,
        source      TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL,
        UNIQUE (src, dst, relation)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_kg_edges_src ON kg_edges(src)",
    "CREATE INDEX IF NOT EXISTS idx_kg_edges_dst ON kg_edges(dst)",
    """
    CREATE TABLE IF NOT EXISTS loops (
        id           TEXT PRIMARY KEY,
        what         TEXT NOT NULL,
        kind         TEXT NOT NULL DEFAULT 'notify',
        every_s      INTEGER NOT NULL DEFAULT 0,
        cron         TEXT NOT NULL DEFAULT '',
        says         TEXT NOT NULL DEFAULT '',
        until_at     TEXT NOT NULL DEFAULT '',
        times_left   INTEGER NOT NULL DEFAULT -1,
        start_hhmm   TEXT NOT NULL DEFAULT '',
        end_hhmm     TEXT NOT NULL DEFAULT '',
        schedule_id  TEXT NOT NULL DEFAULT '',
        paused       INTEGER NOT NULL DEFAULT 0,
        runs         INTEGER NOT NULL DEFAULT 0,
        skipped      INTEGER NOT NULL DEFAULT 0,
        last_run     TEXT NOT NULL DEFAULT '',
        created_at   TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mail_drafts (
        id            TEXT PRIMARY KEY,
        message_id    TEXT NOT NULL,
        reply_to      TEXT NOT NULL,
        reply_name    TEXT NOT NULL DEFAULT '',
        subject       TEXT NOT NULL DEFAULT '',
        original      TEXT NOT NULL DEFAULT '',
        draft         TEXT NOT NULL DEFAULT '',
        status        TEXT NOT NULL DEFAULT 'waiting',
        note          TEXT NOT NULL DEFAULT '',
        created_at    TEXT NOT NULL,
        decided_at    TEXT NOT NULL DEFAULT '',
        UNIQUE (message_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS research_watches (
        id           TEXT PRIMARY KEY,
        topic        TEXT NOT NULL,
        cadence      TEXT NOT NULL,
        schedule_id  TEXT NOT NULL DEFAULT '',
        last_report  TEXT NOT NULL DEFAULT '',
        last_run     TEXT NOT NULL DEFAULT '',
        runs         INTEGER NOT NULL DEFAULT 0,
        enabled      INTEGER NOT NULL DEFAULT 1,
        created_at   TEXT NOT NULL
    )
    """,
]
