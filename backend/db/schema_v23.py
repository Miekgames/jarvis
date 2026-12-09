"""v23 -- notifications learn what matters to you (2.0, experimental).

  * kind           -- what sort of notification it is: its source and the shape of its
                      title ("tasks:task finished"), so "these" can be learned about.
  * answered       -- how you dealt with it, when you did it one by one: read,
                      dismissed (without reading it) or snoozed. "Mark all read" leaves
                      it empty: a sweep says nothing about any one of them.
  * asked_priority -- the priority the sender asked for, set only when what was learned
                      changed it, so the screen can say so and you can put it back.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V23: List[str] = [
    "ALTER TABLE notifications ADD COLUMN kind TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE notifications ADD COLUMN answered TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE notifications ADD COLUMN asked_priority TEXT NOT NULL DEFAULT ''",
    "CREATE INDEX IF NOT EXISTS idx_notif_kind ON notifications(kind, ts DESC)",
]
