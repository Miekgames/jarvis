"""Encrypting what JARVIS keeps that's personal: conversations, memories, notes, kept emails.

Secrets (API keys, tokens) were already sealed with Windows' own encryption.
2.0 also encrypts the sensitive text JARVIS stores, column by column:

  messages       text, blocks        what was said, both ways
  commands       text, result_summary every request, as the history shows it
  memory         value               what JARVIS remembers about the owner
  notes          body                notes and journal entries
  notifications  body                what JARVIS told the owner
  mail_drafts    original, draft     emails it kept to draft replies to
  conversations  title               made from the first thing said
  conversation_summaries  summary    the running summary of a long conversation

One random data key (AES-256-GCM) does the encrypting; the key itself is
sealed with Windows DPAPI, tied to the owner's Windows account, and kept in
settings. A copied database file is unreadable without that account.

It's transparent to the rest of JARVIS: the database layer encrypts these
columns as they're written and decrypts any encrypted value as it's read.
Searching them happens after decrypting, in Python -- SQL `LIKE` can't see
inside ciphertext.

The one cost: if the Windows account itself is lost (a reset, a new PC
without migrating the profile), these columns can't be read again. Values
written before encryption existed, or by anything this layer doesn't
recognise, stay readable and are encrypted by the sweep at the next start.
"""
from __future__ import annotations

import base64
import logging
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("jarvis.vault")

PREFIX = "enc1:"
PROTECTED: Dict[str, Tuple[str, ...]] = {
    "messages": ("text", "blocks"),
    "commands": ("text", "result_summary"),
    "memory": ("value",),
    "notes": ("body",),
    "notifications": ("body",),
    "mail_drafts": ("original", "draft"),
    "conversations": ("title",),
    "conversation_summaries": ("summary",),
    "remote_sessions": ("goal", "steps"),
    "lessons": ("said", "meant"),
    "timeline": ("title", "detail"),
    "twin_items": ("text", "evidence", "data", "owner_text"),
}
UNREADABLE = "[encrypted with a key this Windows account doesn't have]"


class Vault:
    def __init__(self, key: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if len(key) != 32:
            raise ValueError("the data key must be 32 bytes")
        self._aead = AESGCM(key)

    def encrypt(self, value: Any) -> Any:
        if not isinstance(value, str) or not value or value.startswith(PREFIX):
            return value
        nonce = os.urandom(12)
        sealed = self._aead.encrypt(nonce, value.encode("utf-8"), None)
        return PREFIX + base64.urlsafe_b64encode(nonce + sealed).decode("ascii")

    def decrypt(self, value: Any) -> Any:
        if not isinstance(value, str) or not value.startswith(PREFIX):
            return value
        try:
            raw = base64.urlsafe_b64decode(value[len(PREFIX):].encode("ascii"))
            return self._aead.decrypt(raw[:12], raw[12:], None).decode("utf-8")
        except Exception:
            return UNREADABLE


_active: Optional[Vault] = None


def activate(vault: Optional[Vault]) -> None:
    global _active
    _active = vault


def active() -> bool:
    return _active is not None


def reveal(value: Any) -> Any:
    """A value as read from the database: decrypted if it was encrypted."""
    if _active is None or not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    return _active.decrypt(value)


def protect(value: Any) -> Any:
    return _active.encrypt(value) if _active is not None else value


# -- which parameters of a statement go into protected columns -------------------------------------
_INSERT = re.compile(r"^\s*(?:INSERT|REPLACE)\s+(?:OR\s+\w+\s+)?INTO\s+(\w+)\s*\(([^)]*)\)\s*VALUES\s*\(", re.I | re.S)


def _bracketed(text: str) -> str:
    """What's inside the bracket that `text` starts just after, up to its matching close."""
    depth, quote = 1, ""
    for index, char in enumerate(text):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[:index]
    return text
_UPDATE = re.compile(r"^\s*UPDATE\s+(\w+)\s+SET\s+(.*?)(?:\s+WHERE\s+.*)?$", re.I | re.S)


def _split_top(text: str) -> List[str]:
    """Split on commas that aren't inside brackets or quotes."""
    parts, depth, quote, current = [], 0, "", []
    for char in text:
        if quote:
            current.append(char)
            if char == quote:
                quote = ""
            continue
        if char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    parts.append("".join(current))
    return [p.strip() for p in parts]


def protected_positions(sql: str) -> List[int]:
    """Indexes of the `?` parameters in this statement that are written to protected columns."""
    found = _INSERT.match(sql or "")
    if found:
        table = found.group(1).lower()
        if table not in PROTECTED:
            return []
        columns = [c.strip().strip('"').lower() for c in found.group(2).split(",")]
        values = _split_top(_bracketed(sql[found.end():]))
        if len(values) != len(columns):
            return []
        positions, index = [], 0
        for column, value in zip(columns, values):
            count = value.count("?")
            if value == "?" and column in PROTECTED[table]:
                positions.append(index)
            index += count
        return positions
    found = _UPDATE.match(sql or "")
    if found:
        table = found.group(1).lower()
        if table not in PROTECTED:
            return []
        positions, index = [], 0
        for assignment in _split_top(found.group(2)):
            column, _, value = assignment.partition("=")
            value = value.strip()
            if value == "?" and column.strip().strip('"').lower() in PROTECTED[table]:
                positions.append(index)
            index += value.count("?")
        return positions
    return []


def protect_params(sql: str, params: Sequence[Any]) -> Tuple[Any, ...]:
    params = tuple(params)
    if _active is None or not params:
        return params
    positions = protected_positions(sql)
    if not positions:
        return params
    out = list(params)
    for position in positions:
        if position < len(out):
            out[position] = _active.encrypt(out[position])
    return tuple(out)


# -- the key, and the sweep ---------------------------------------------------------------------
async def open_vault(settings_store) -> Optional[Vault]:
    """The data key: made once, sealed with Windows DPAPI, kept in settings."""
    from ..core.secrets import PLAIN, seal, unseal

    stored = await settings_store.get("vault", {}) or {}
    sealed = stored.get("key")
    if sealed:
        try:
            key = base64.b64decode(unseal(sealed))
        except Exception:
            logger.error("the data key can't be unsealed by this Windows account; encrypted text stays unreadable")
            return None
        return Vault(key)
    probe = seal("probe")
    if probe.startswith(PLAIN):
        logger.warning("Windows DPAPI isn't available, so text isn't encrypted (the key would sit in plain text)")
        return None
    key = os.urandom(32)
    vault = Vault(key)
    if vault.decrypt(vault.encrypt("round trip")) != "round trip":
        raise RuntimeError("the vault failed its own round trip")
    await settings_store.set("vault", {"key": seal(base64.b64encode(key).decode("ascii")), "cipher": "AES-256-GCM"})
    logger.info("made a new data key, sealed with Windows DPAPI")
    return vault


async def sweep(db) -> Dict[str, int]:
    """Encrypt anything in a protected column that isn't yet: what was there before
    encryption existed, or written by a statement this layer didn't recognise."""
    if _active is None:
        return {}
    done: Dict[str, int] = {}
    for table, columns in PROTECTED.items():
        # The stored form, not decrypted on the way out: what's already encrypted is left alone.
        try:
            raw = await db.fetch_all_raw(f"SELECT rowid AS _rid, {', '.join(columns)} FROM {table}")
        except Exception:
            continue                                   # a table this copy doesn't have
        count = 0
        for row in raw:
            plain = [c for c in columns if isinstance(row.get(c), str) and row[c] and not row[c].startswith(PREFIX)]
            if not plain:
                continue
            assignments = ", ".join(f"{c} = ?" for c in plain)
            await db.execute(f"UPDATE {table} SET {assignments} WHERE rowid = ?",
                             [row[c] for c in plain] + [row["_rid"]])
            count += 1
        if count:
            done[table] = count
    return done
