"""v25 -- your pages (2.0 section 17: AI-generated application interfaces).

`custom_pages`: small screens JARVIS designs from a description (services/custom_pages.py).
  * title -- the page's name (encrypted, like everything personal)
  * spec  -- its design: which parts, checked before it's kept (encrypted)
  * data  -- what's been entered (encrypted)

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V25: List[str] = [
    """CREATE TABLE IF NOT EXISTS custom_pages (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL DEFAULT '',
        spec TEXT NOT NULL DEFAULT '{}',
        data TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_custom_pages_updated ON custom_pages(updated_at)",
]
