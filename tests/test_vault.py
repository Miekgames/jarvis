"""2.0 stage 1: personal text encrypted at rest, transparently.

Conversations, memories, notes, notifications and kept emails are encrypted as
they're written and decrypted as they're read; searches still find them; a
copied database file shows only ciphertext.
"""
from __future__ import annotations

import os

import pytest

from backend.security import vault as vault_module
from backend.security.vault import PREFIX, Vault, protected_positions


@pytest.fixture
def vaulted():
    vault_module.activate(Vault(os.urandom(32)))
    yield
    vault_module.activate(None)


def test_round_trip_and_passthrough():
    vault = Vault(os.urandom(32))
    sealed = vault.encrypt("the spare key is under the blue pot")
    assert sealed.startswith(PREFIX) and "blue pot" not in sealed
    assert vault.decrypt(sealed) == "the spare key is under the blue pot"
    assert vault.encrypt(sealed) == sealed                     # never twice
    assert vault.decrypt("plain old text") == "plain old text"
    assert vault.encrypt("") == "" and vault.encrypt(None) is None


def test_a_different_key_cant_read_it():
    sealed = Vault(os.urandom(32)).encrypt("secret")
    assert Vault(os.urandom(32)).decrypt(sealed) == vault_module.UNREADABLE


@pytest.mark.parametrize("sql,positions", [
    ("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)", [3, 4]),
    ("UPDATE memory SET value = ?, importance = ?, updated_at = ? WHERE id = ?", [0]),
    ("UPDATE memory SET use_count = use_count + 1, last_used = ? WHERE id = ?", []),
    ("INSERT INTO notifications (id, ts, priority, title, body, source, action) VALUES (?,?,?,?,?,?,?)", [4]),
    ("UPDATE commands SET result_summary = ? WHERE id = (SELECT MAX(id) FROM commands WHERE conversation_id = ?)", [0]),
    ("INSERT INTO tasks (id, name) VALUES (?,?)", []),
    ("INSERT INTO mail_drafts (id, original, draft, status) VALUES (?, ?, ?, 'waiting')", [1, 2]),
    # The summary write: the last bracket is ON CONFLICT's, not VALUES'.
    ("INSERT INTO conversation_summaries (conversation_id, summary, covers_until, messages, updated_at) VALUES "
     "(?,?,?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET summary = excluded.summary", [1]),
    ("INSERT INTO conversations (id, title, created_at, updated_at, project_id) VALUES (?,?,?,?,?)", [1]),
])
def test_which_parameters_are_encrypted(sql, positions):
    assert protected_positions(sql) == positions


@pytest.mark.asyncio
async def test_written_encrypted_read_plain_and_still_searchable(db, vaulted):
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                     ("c1", "Keys", "2026-01-01", "2026-01-01"))
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     ("m1", "c1", "user", "the spare key is under the blue pot", "[]", "2026-01-01"))
    raw = await db.fetch_all_raw("SELECT text, blocks FROM messages")
    assert raw[0]["text"].startswith(PREFIX) and "blue pot" not in raw[0]["text"]
    row = await db.fetch_one("SELECT text, blocks FROM messages WHERE id = ?", ("m1",))
    assert row["text"] == "the spare key is under the blue pot" and row["blocks"] == "[]"
    found = await db.fetch_all("SELECT id FROM messages WHERE reveal(text) LIKE ?", ("%blue pot%",))
    assert [r["id"] for r in found] == ["m1"]


@pytest.mark.asyncio
async def test_memory_search_and_duplicates_still_work(db, vaulted, settings):
    from backend.ai.memory import MemoryStore

    class _Store:
        async def get(self, key, default=None):
            return default

        def get_cached(self, key, default=None):
            return default

    memory = MemoryStore(db, _Store()) if MemoryStore.__init__.__code__.co_argcount > 2 else MemoryStore(db)
    await db.execute("INSERT INTO memory (id, category, key, value, importance, source, pinned, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?)", ("a", "general", "", "I'm vegetarian", 3, "x", 0, "t", "t"))
    await db.execute("INSERT INTO memory (id, category, key, value, importance, source, pinned, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?)", ("b", "general", "", "I'm vegetarian", 3, "x", 0, "t", "t"))
    listed = await memory.list(search="vegetarian")
    assert {m["id"] for m in listed} == {"a", "b"}
    from backend.intelligence.memory2 import MemoryManager

    groups = await MemoryManager(db, memory).find_duplicates()
    assert groups and groups[0]["count"] == 2                   # ciphertexts differ; the words don't


@pytest.mark.asyncio
async def test_the_sweep_encrypts_what_was_there_before(db):
    await db.execute("INSERT INTO notes (id, title, body, tags, kind, pinned, archived, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?)", ("n1", "Wifi", "password is hunter2", "", "note", 0, 0, "t", "t"))
    vault_module.activate(Vault(os.urandom(32)))
    try:
        done = await vault_module.sweep(db)
        assert done.get("notes") == 1
        raw = await db.fetch_all_raw("SELECT body FROM notes")
        assert raw[0]["body"].startswith(PREFIX)
        assert (await db.fetch_one("SELECT body FROM notes"))["body"] == "password is hunter2"
        assert await vault_module.sweep(db) == {}                # nothing left to do
    finally:
        vault_module.activate(None)


@pytest.mark.asyncio
async def test_the_key_is_sealed_and_reused(db, settings_store):
    vault = await vault_module.open_vault(settings_store)
    if vault is None:
        pytest.skip("Windows DPAPI isn't available here")
    stored = await settings_store.get("vault")
    assert stored["key"] and stored["cipher"] == "AES-256-GCM"
    again = await vault_module.open_vault(settings_store)
    assert again.decrypt(vault.encrypt("hello")) == "hello"
