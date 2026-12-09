"""v24 -- permissions for a while (2.0 security: temporary permissions, permission expiration).

`permissions` gains:
  * expires_at   -- when a change made "for a while" runs out (ISO, UTC); '' for a lasting one.
  * then_enabled -- what the switch goes back to when it runs out.

From expires_at the switch reads as then_enabled straight away; the expiry watch then writes
it back, records it in the audit log and tells the owner.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V24: List[str] = [
    "ALTER TABLE permissions ADD COLUMN expires_at TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE permissions ADD COLUMN then_enabled INTEGER NOT NULL DEFAULT 0",
]
