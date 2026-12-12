"""v26 -- a full calendar (2.0.3).

  * repeat  -- how the event repeats, as JSON (services/calendar_repeat.py): "every Tuesday",
               "the first Monday of every month", until a day or a number of times. '' = once.
  * skipped -- the days a repeating event doesn't happen ("cancel football this week"), as a JSON
               list of YYYY-MM-DD in the PC's own time.
  * alert   -- minutes before it starts to say so; NULL = the usual (15 and 5 minutes), 0 = none.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V26: List[str] = [
    "ALTER TABLE calendar_events ADD COLUMN repeat TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE calendar_events ADD COLUMN skipped TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE calendar_events ADD COLUMN alert INTEGER",
    "CREATE INDEX IF NOT EXISTS idx_cal_source ON calendar_events(source, external_id)",
]
