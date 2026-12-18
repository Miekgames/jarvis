"""2.1, second list: fixes 1-4 (the step split, the owner's own words on a list, short exercise names, Windows-only tests)."""
from __future__ import annotations

import pytest

from backend.ai.steps import split_steps


# -- 1: two things asked for by name are two steps -------------------------------------------------------------
@pytest.mark.parametrize("said,steps", [
    ("what's the weather tomorrow and my calendar", ["what's the weather tomorrow", "what's on my calendar tomorrow"]),
    ("weather tomorrow and my calendar", ["what's the weather tomorrow", "what's on my calendar tomorrow"]),
    ("whats the weather and the news", ["what's the weather", "what's the news"]),
    ("check my email and calendar", ["any new emails", "what's on my calendar"]),
    # 2.1.1: the second question, naming no day, takes the first one's
    ("what's the weather tomorrow and what's on my calendar", ["what's the weather tomorrow", "what's on my calendar tomorrow"]),
    ("what's on my calendar today and the weather tomorrow", ["what's on my calendar today", "what's the weather tomorrow"]),
    ("what is the weather and what time is it", ["what is the weather", "what time is it"]),
])
def test_things_asked_for_by_name_are_separate_steps(said, steps):
    assert split_steps(said) == steps


@pytest.mark.parametrize("said", ["salt and pepper", "the weather", "add eggs and milk to my grocery list",
                                  "remind me to check the weather and my calendar"])
def test_one_job_stays_one(said):
    assert split_steps(said) == [said]


# -- 2: the list keeps what the owner wrote -------------------------------------------------------------------
def test_the_models_respelling_gives_way_to_the_owners_words():
    from backend.ai.tools.checklist_tools import in_their_words

    assert in_their_words(["Mac and cheese", "Eggs", "bananas"], "put mac n cheese, eggs on the shopping list") == \
        ["mac n cheese", "eggs", "bananas"]                      # bananas: the model's own idea, left alone
    assert in_their_words(["Mac & Cheese"], "add Mac 'n' Cheese to groceries") == ["Mac 'n' Cheese"]


def test_mac_n_cheese_is_one_item_however_its_spelled():
    from backend.services.checklists import _key, split_items

    assert split_items("eggs, mac n cheese and milk") == ["eggs", "mac n cheese", "milk"]
    assert _key("Mac n Cheese") == _key("mac and cheese") == _key("mac & cheese") == _key("mac 'n' cheese")


async def test_a_list_keeps_the_spelling_and_ticks_off_either_way(db):
    from backend.services.checklists import Checklists

    lists = Checklists(db)
    made = await lists.create("Groceries", ["mac n cheese"])
    again = await lists.add(made["id"], ["Mac and cheese"])            # the same thing: not added twice
    assert [i["text"] for i in again["items"]] == ["mac n cheese"]
    assert lists.find_item(again, "mac and cheese")["text"] == "mac n cheese"


# -- 3: "bench" is Bench Press the first time --------------------------------------------------------------
def test_short_names_and_the_words_that_arent_exercises():
    from backend.services.workouts import short_for

    assert short_for("bench", "Bench Press") and short_for("incline bench", "Incline Bench Press")
    assert short_for("lat", "Lat Pulldown")
    assert not short_for("press", "Bench Press")                  # which press?
    assert not short_for("morning", "Morning Run") and not short_for("day", "Leg Day Stretches")


async def test_bench_finds_bench_press_first_time(db):
    from backend.services.checklists import Checklists
    from backend.services.workouts import Workouts

    lists = Checklists(db)
    await lists.create("Workout", ["Bench Press", "Leg Press", "Leg Curl", "Lat Pulldown"])
    gym = Workouts(db, lists)
    assert await gym.known("bench") and await gym.full_name("bench") == "Bench Press"
    assert await gym.canonical("bench") == "Bench Press"
    assert await gym.full_name("leg") is None                     # Leg Press or Leg Curl: ask, don't guess
    assert not await gym.known("my morning") and not await gym.known("savings goal")
    await gym.log("bench", 8, 135.0)
    assert [row["weight"] for row in await gym.progress("bench")] == [135.0]


# -- 4. the tests that need Windows are skipped on other systems ----------------------------------------------
class _Item:
    def __init__(self, *marks):
        self.keywords = {mark: True for mark in marks}
        self.added = []

    def add_marker(self, mark):
        self.added.append(mark)


def test_a_windows_only_test_is_skipped_elsewhere_and_run_on_windows(monkeypatch):
    import sys

    from tests import conftest

    windows, anywhere = _Item("windows"), _Item("asyncio")
    monkeypatch.setattr(sys, "platform", "linux")
    conftest.pytest_collection_modifyitems(None, [windows, anywhere])
    assert [m.kwargs.get("reason") for m in windows.added] == ["needs Windows"] and anywhere.added == []

    windows = _Item("windows")
    monkeypatch.setattr(sys, "platform", "win32")
    conftest.pytest_collection_modifyitems(None, [windows])
    assert windows.added == [], "on Windows it runs"
