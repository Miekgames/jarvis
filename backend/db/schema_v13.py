"""v13 -- photos: pictures the owner sends JARVIS, and ones JARVIS shows them.

A photo is shown or sent by its id only; the file behind it is one JARVIS
itself registered (an upload, a screenshot, a picture it found), never a
path a reply asked for.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V13: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS photos (
        id          TEXT PRIMARY KEY,
        path        TEXT NOT NULL,
        caption     TEXT NOT NULL DEFAULT '',
        source      TEXT NOT NULL DEFAULT '',
        conversation_id TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_photos_conversation ON photos(conversation_id, created_at)",
]
