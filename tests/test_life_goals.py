"""Medium- and long-term goals, and how they're really going."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from backend.services.life_goals import LifeGoals, deadline_of, describe, goal_said, measure_of, progress_of


def test_goals_are_understood_from_a_sentence():
    today = date(2026, 11, 28)
    assert measure_of("save $5,000 by December") == (5000.0, "$")
    assert measure_of("read 24 books this year") == (24.0, "books")
    assert measure_of("run a 5k by March") == (None, ""), "a race, not 5,000 of something"
    assert deadline_of("save $5,000 by December", today) == date(2026, 12, 31)
    assert deadline_of("learn Spanish by next summer", today) == date(2027, 8, 31)
    assert deadline_of("buy a house in 5 years", today) == date(2031, 11, 28)
    assert deadline_of("finish my degree", today) is None
    assert goal_said("long-term goal: learn Spanish by next summer") == {"title": "Learn Spanish by next summer", "horizon": "long"}
    assert goal_said("I want to eat pizza") is None


def test_progress_is_measured_against_the_time_gone():
    created = (datetime(2026, 1, 1, tzinfo=timezone.utc)).isoformat()
    goal = {"target_value": 5000, "start_value": 0, "current_value": 1000, "deadline": "2026-12-31",
            "created_at": created, "milestones": [], "unit": "$", "status": "active"}
    halfway = progress_of(goal, date(2026, 7, 2))
    assert halfway["percent"] == 20 and halfway["state"] == "behind"
    assert halfway["pace"].startswith("$") and "a week" in halfway["pace"]
    assert progress_of({**goal, "current_value": 2700}, date(2026, 7, 2))["state"] == "on track"
    assert progress_of({**goal, "current_value": 4000}, date(2026, 7, 2))["state"] == "ahead"
    assert progress_of(goal, date(2027, 1, 5))["state"] == "overdue"
    steps = {"target_value": None, "deadline": "2026-12-31", "created_at": created, "status": "active",
             "milestones": [{"done": 1}, {"done": 1}, {"done": 0}, {"done": 0}]}
    assert progress_of(steps, date(2026, 7, 2))["percent"] == 50


async def test_a_measured_goal_from_setting_to_reaching(db):
    goals = LifeGoals(db)
    goal = await goals.create("Save $5,000 by December", today=date(2026, 11, 28))
    assert goal["horizon"] == "medium" and goal["target_value"] == 5000 and goal["deadline"] == "2026-12-31"
    assert (await goals.find("savings"))["id"] == goal["id"]
    after = await goals.check_in(goal["id"], "I saved $300")
    assert after["current_value"] == 300 and after["recorded_value"] == 300
    after = await goals.check_in(goal["id"], "I'm at $4,900 now")
    assert after["current_value"] == 4900
    done = await goals.check_in(goal["id"], "saved another $100")
    assert done["status"] == "done" and done["percent"] == 100
    assert "✅" in describe(done)


async def test_a_milestone_goal(db):
    class Model:
        async def ask(self, prompt, purpose="fast"):
            return '["Finish a beginner course", "Hold a 10 minute conversation", "Pass the A2 test"]'

    goals = LifeGoals(db, Model())
    goal = await goals.create("Learn Spanish by next summer", today=date(2026, 11, 28))
    assert goal["horizon"] == "long" and [m["title"] for m in goal["milestones"]][0] == "Finish a beginner course"
    assert goal["milestones"][-1]["due"] == goal["deadline"], "milestones are spread to the deadline"
    after = await goals.check_in(goal["id"], "finished the beginner course today")
    assert after["ticked"] == "Finish a beginner course" and after["percent"] == 33
    assert await goals.needing_attention() == [] or all(g["state"] != "behind" for g in await goals.needing_attention())


async def test_said_goal_commands_route(db):
    from backend.ai.tools.brain_tools import brain_said, progress_said

    assert brain_said("my goal is to save $5,000 by December") == (
        "set_life_goal", {"goal": "Save $5,000 by December", "horizon": ""})
    assert brain_said("how are my goals going?") == ("life_goals", {})
    assert brain_said("I saved $300 toward my savings goal") == (
        "goal_checkin", {"goal": "savings", "update": "I saved $300"})
    assert brain_said("pause my Spanish goal") == ("life_goal_status", {"goal": "Spanish", "status": "paused"})
    assert progress_said("I read another book") == "I read another book"
    assert progress_said("did I read it?") is None


async def test_the_hint_names_the_goal_so_it_can_be_found(db, registry):
    from backend.ai.tools import brain_tools
    from backend.ai.tools.brain_tools import goal_word

    assert goal_word("Learn Spanish by next summer") == "Spanish"
    assert goal_word("Save $5,000 by December") == "savings"
    assert goal_word("Read 24 books this year") == "books"
    assert goal_word("Run a marathon in 2027") == "marathon"
    goals = LifeGoals(db)
    brain_tools.register_goals(registry)
    registry.context._services.update(life_goals=goals)
    made = await registry.dispatch("set_life_goal", {"goal": "Read 24 books this year"})
    assert "progress on books: 3 more books" in made.message
    assert (await goals.find("books"))["title"] == "Read 24 books this year"
    money = await registry.dispatch("set_life_goal", {"goal": "Save $5,000 by December"})
    assert "I saved $300 toward my savings goal" in money.message and "0 of $5,000." in money.message
    after = await goals.check_in((await goals.find("books"))["id"], "3 more books")
    assert after["current_value"] == 3


async def test_goals_show_in_the_briefs(db, settings_store, scheduler):
    from backend.services.brain import Brain
    from backend.services.notes import NotesService

    goals = LifeGoals(db)
    goal = await goals.create("Read 24 books by next year")
    await db.execute("UPDATE life_goals SET created_at = ?, last_checkin = '' WHERE id = ?",
                     ((datetime.now(timezone.utc) - timedelta(days=20)).isoformat(), goal["id"]))
    brain = Brain(db, NotesService(db), settings_store, None, None, None, services={"life_goals": goals})
    morning = await brain.morning()
    assert "Goals that need you" in morning and "nothing logged for 20 days" in morning
    weekly = await brain.weekly(keep=False)
    assert "Goals:" in weekly and "Read 24 books" in weekly
