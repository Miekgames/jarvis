"""2.0: one search across everything -- including encrypted conversations, memory, research,
checklists and contacts, which the old search either skipped or queried from tables that
don't exist (so they always came back "failed")."""
from __future__ import annotations

import os

import pytest

from backend.ai.memory import MemoryStore
from backend.ai.tools.search_tools import search_said
from backend.security import vault as vault_module
from backend.security.vault import Vault
from backend.services.checklists import Checklists
from backend.services.search import SearchService, said

NOW = "2026-12-05T10:00:00"


@pytest.fixture
def vaulted():
    vault_module.activate(Vault(os.urandom(32)))
    yield
    vault_module.activate(None)


class Reminders:
    async def list(self):
        return [{"id": "r1", "message": "renew the passport", "next_said": "Friday at 9"},
                {"id": "r2", "message": "water the plants", "next_said": "tomorrow"}]


async def _fill(db):
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                     ("c1", "Travel plans", NOW, NOW))
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     ("m1", "c1", "user", "My passport runs out in March, can you remind me?", "[]", NOW))
    await db.execute("INSERT INTO research_projects (id, question, summary, report, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)",
                     ("p1", "How long does a passport renewal take?", "About three weeks.", "", NOW, NOW))
    await db.execute("INSERT INTO contacts (id, name, email, organization, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)", ("k1", "Passport Office", "help@passport.example", "Gov", NOW, NOW))


async def test_everything_is_searched_and_encrypted_text_is_found(db, vaulted):
    await _fill(db)
    memory = MemoryStore(db)
    await memory.remember("passport number is kept in the desk drawer", category="personal")
    await memory.remember("likes green tea", category="preferences", pinned=True)
    await Checklists(db).create("Before the trip", ["find the passport", "pack chargers"])

    # Encrypted at rest: a plain LIKE on the table can't see it.
    assert await db.fetch_all_raw("SELECT id FROM messages WHERE text LIKE '%passport%'") == []

    service = SearchService({"memory": memory, "reminders": Reminders()}, db)
    found = await service.search("passport", ["conversations", "memory", "research", "checklists",
                                              "reminders", "contacts", "activity"])
    by_source = {}
    for item in found["results"]:
        by_source.setdefault(item["source"], []).append(item)

    assert found["failed"] == {}
    assert by_source["conversations"][0]["title"] == "Travel plans"
    assert "passport runs out" in by_source["conversations"][0]["detail"]
    assert [m["title"] for m in by_source["memory"]] == ["passport number is kept in the desk drawer"]  # not the pinned tea
    assert by_source["research"][0]["id"] == "p1"
    assert "find the passport" in by_source["checklists"][0]["detail"]
    assert [r["id"] for r in by_source["reminders"]] == ["r1"]
    assert by_source["contacts"][0]["title"] == "Passport Office"
    assert found["counts"]["activity"] == 0                    # searched (the real table), nothing there

    text = said(found)
    assert text.startswith("“passport” turns up in:")
    assert text.index("Conversations:") < text.index("Memory:") < text.index("Contacts:")


async def test_a_missing_service_is_said_not_hidden(db):
    found = await SearchService({}, db).search("anything", ["memory", "notes", "research"])
    assert set(found["unavailable"]) == {"memory", "notes"} and found["searched"] == ["research"]
    assert said(found) == "Nothing anywhere matches “anything”."


async def test_a_broken_source_is_named(db):
    class Broken:
        async def list(self):
            raise RuntimeError("scheduler is down")

    found = await SearchService({"reminders": Broken()}, db).search("x", ["reminders"])
    assert "scheduler is down" in found["failed"]["reminders"]
    assert "Couldn't search: Reminders" in said(found)


def test_only_search_everything_wordings_are_taken():
    assert search_said("search everything for heat pumps") == ("search_everything", {"query": "heat pumps"})
    assert search_said("Jarvis, where did I mention the landlord?") == ("search_everything", {"query": "landlord"})
    assert search_said("find tax return anywhere") == ("search_everything", {"query": "tax return"})
    assert search_said("look everywhere for my passport") == ("search_everything", {"query": "passport"})
    assert search_said("find the file budget anywhere") is None
    assert search_said("search the web for cats") is None
    assert search_said("search my research for heat pumps") is None
    assert search_said("find my keys") is None
