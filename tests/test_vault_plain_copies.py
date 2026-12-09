"""2.0 follow-up: the last plain-text copies are encrypted too.

The activity log, the command patterns JARVIS learns from, and research
(questions, reports, sources, watched topics) were still plain text in the
database. They're now encrypted like conversations; the one column that's looked
up by exact value (a command's normalised form) holds a keyed fingerprint.
"""
from __future__ import annotations

import os

import pytest

from backend.core.logs import ActivityLog
from backend.intelligence.patterns import PatternLearner, normalise
from backend.security import vault as vault_module
from backend.security.vault import FINGERPRINT, PREFIX, Vault, protected_positions
from backend.services.search import SearchService


@pytest.fixture
def vaulted():
    vault_module.activate(Vault(os.urandom(32)))
    yield
    vault_module.activate(None)


@pytest.mark.parametrize("sql,positions", [
    ("INSERT INTO activity_log (ts, level, source, message, meta, task_id) VALUES (?,?,?,?,?,?)", [3, 4]),
    ("INSERT INTO research_projects (id, question, depth, status, created_at, updated_at, goal_id)"
     " VALUES (?,?,?,'active',?,?,?)", [1]),
    ("UPDATE research_projects SET summary = ?, report = ?, status = 'complete', updated_at = ? WHERE id = ?", [0, 1]),
    ("UPDATE research_watches SET last_report = ?, last_run = ?, runs = runs + 1 WHERE id = ?", [0]),
    ("UPDATE command_patterns SET count = ?, hour_hist = ?, weekday_hist = ?, last_used = ?, avg_gap_s = ?,"
     " example = ? WHERE id = ?", [5]),
])
def test_which_parameters_are_encrypted(sql, positions):
    assert protected_positions(sql) == positions


def test_a_fingerprint_is_stable_unreadable_and_keyed():
    vault = Vault(os.urandom(32))
    one = vault.fingerprint("open spotify")
    assert one.startswith(FINGERPRINT) and "spotify" not in one
    assert vault.fingerprint("open spotify") == one                  # same words, same fingerprint
    assert vault.fingerprint("open steam") != one
    assert vault.fingerprint(one) == one                             # never twice
    assert Vault(os.urandom(32)).fingerprint("open spotify") != one   # another key, another fingerprint
    assert vault_module.fingerprint("open spotify") == "open spotify"  # no key: the words as they are


@pytest.mark.asyncio
async def test_the_activity_log_is_encrypted_and_still_searchable(db, vaulted):
    log = ActivityLog(db)
    await log.record("Opened the tax return draft", source="files", meta={"path": "C:/tax/2026.pdf"})

    raw = await db.fetch_all_raw("SELECT message, meta FROM activity_log")
    assert raw[0]["message"].startswith(PREFIX) and raw[0]["meta"].startswith(PREFIX)
    assert await db.fetch_all_raw("SELECT id FROM activity_log WHERE message LIKE '%tax%'") == []

    found = await log.recent(search="tax return")
    assert [r["message"] for r in found] == ["Opened the tax return draft"]
    assert found[0]["meta"] == {"path": "C:/tax/2026.pdf"}

    everywhere = await SearchService({}, db).search("tax return", ["activity"])
    assert [r["title"] for r in everywhere["results"]] == ["Opened the tax return draft"]


@pytest.mark.asyncio
async def test_command_patterns_keep_no_plain_words(db, settings_store, vaulted):
    patterns = PatternLearner(db, settings_store)
    for said in ("Open Spotify please", "check the weather", "open spotify", "check the weather"):
        await patterns.record(said)

    raw = await db.fetch_all_raw("SELECT normalised, example, count FROM command_patterns ORDER BY id")
    assert len(raw) == 2 and raw[0]["count"] == 2                   # the two phrasings are one pattern
    for row in raw:
        assert row["normalised"].startswith(FINGERPRINT) and row["example"].startswith(PREFIX)
    assert not any("spotify" in (r["normalised"] + r["example"]).lower() for r in raw)

    frequent = {f["example"]: f for f in await patterns.frequent()}
    assert set(frequent) == {"open spotify", "check the weather"}
    assert frequent["open spotify"]["normalised"] == normalise("open spotify")   # readable again, from the example

    nxt = await patterns.likely_next("open spotify")
    assert [n["command"] for n in nxt] == ["check the weather"]


@pytest.mark.asyncio
async def test_research_is_encrypted_and_still_found(db, vaulted):
    await db.execute("INSERT INTO research_projects (id, question, depth, status, summary, report, created_at,"
                     " updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     ("p1", "Which heat pump suits a cold loft?", "standard", "complete",
                      "Air-to-air units lose efficiency below -10C.", "Full report", "t", "t"))
    await db.execute("INSERT INTO research_watches (id, topic, cadence, created_at) VALUES (?,?,?,?)",
                     ("w1", "heat pump grants", "weekly", "t"))

    raw = await db.fetch_all_raw("SELECT question, summary, report FROM research_projects")
    assert all(raw[0][c].startswith(PREFIX) for c in ("question", "summary", "report"))
    assert (await db.fetch_all_raw("SELECT topic FROM research_watches"))[0]["topic"].startswith(PREFIX)

    found = await SearchService({}, db).search("heat pump", ["research"])
    assert [r["id"] for r in found["results"]] == ["p1"]
    assert (await db.fetch_one("SELECT topic FROM research_watches"))["topic"] == "heat pump grants"


@pytest.mark.asyncio
async def test_the_sweep_handles_existing_plain_rows(db, settings_store):
    # Written before there was a key.
    await db.execute("INSERT INTO activity_log (ts, level, source, message, meta) VALUES (?,?,?,?,?)",
                     ("t", "info", "system", "Looked up the divorce lawyer", "{}"))
    patterns = PatternLearner(db, settings_store)
    await patterns.record("open spotify")
    await patterns.record("open steam")

    vault_module.activate(Vault(os.urandom(32)))
    try:
        # One phrasing was also recorded under its fingerprint (as if a key existed for a while):
        # the plain duplicate gives way instead of breaking the unique index.
        await db.execute("INSERT INTO command_patterns (normalised, example, last_used, first_used, count)"
                         " VALUES (?,?,?,?,?)", (vault_module.fingerprint(normalise("open steam")),
                                                 "open steam", "t", "t", 4))
        done = await vault_module.sweep(db)
        assert done["activity_log"] == 1 and done["command_patterns"] >= 2

        raw = await db.fetch_all_raw("SELECT normalised, example, count FROM command_patterns ORDER BY id")
        assert [r["count"] for r in raw] == [1, 4]
        assert all(r["normalised"].startswith(FINGERPRINT) and r["example"].startswith(PREFIX) for r in raw)
        assert (await db.fetch_all_raw("SELECT message FROM activity_log"))[0]["message"].startswith(PREFIX)

        # Recording carries on against the swept rows.
        await patterns.record("Open Spotify")
        assert (await db.fetch_value("SELECT count FROM command_patterns WHERE normalised = ?",
                                     (vault_module.fingerprint(normalise("open spotify")),))) == 2
        assert await vault_module.sweep(db) == {}                    # nothing left to do
    finally:
        vault_module.activate(None)


@pytest.mark.asyncio
async def test_words_said_after_opening_an_app_are_kept_encrypted(db, settings_store, vaulted):
    import time as _time


    # Kept the old way: plain words, keyed by them.
    await settings_store.set("workflows", {"spotify||play focus playlist": {
        "app": "Spotify", "text": "play my focus playlist", "count": 3, "days": ["2026-12-01", "2026-12-02"]}})
    learner = PatternLearner(db, settings_store)
    found = await learner.workflows()
    assert [f["says"] for f in found] == ["when Spotify opens, play my focus playlist"]

    stored = await settings_store.get("workflows", {})
    [(key, flow)] = stored.items()
    assert key.startswith("spotify||" + FINGERPRINT) and flow["text"].startswith(PREFIX)
    assert "focus" not in key + flow["text"]

    # A new sighting of the same words joins it.
    learner._last_launch = ("Spotify", _time.monotonic())
    await learner.record("play my focus playlist")
    [(key2, flow2)] = (await settings_store.get("workflows", {})).items()
    assert key2 == key and flow2["count"] == 4 and flow2["text"].startswith(PREFIX)
