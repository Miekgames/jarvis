"""2.2: a doer, and someone you'd talk to often.

From the owner: JARVIS should finish jobs instead of describing them ("plan my evening" checks the calendar,
weather and reminders, then sets the reminders, picks defaults and says which, and sums up), and be like a
chief of staff they trust -- proactive without spamming, does the legwork, honest, warm and curious (follows
up: "how did the quiz go?"), talks like a person, and leaves the decisions to them.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.ai import persona, prompt
from backend.ai.steps import wrap_up
from backend.scheduler import phrases
from backend.services import followups, plan_time

NOW = datetime(2026, 12, 16, 16, 0)          # a Wednesday, 4 PM


# -- the persona, in both prompts ---------------------------------------------------------------------------
RULES = {
    "proactive": ("deadlines", "calendar clashes", "schoolwork", "only when it changes what", "spam"),
    "legwork": ("look things up", "check before", "answer", "pick"),
    "honest": ("unsure", "admit", "mistake", "never claim you did"),
    "warm": ("remember", "follow up", "how did the quiz go", "joke", "stressed"),
    "talk": ("lead with the answer", "short", "plain everyday words", "certainly", "great question"),
    "respect": ("decides", "advise", "risky", "spends money", "messaging"),
}


async def _prompts(db, settings_store, personality=None):
    settings = SimpleNamespace(ASSISTANT_NAME="JARVIS", OWNER_NAME="Sam")
    registry = SimpleNamespace(schemas=lambda: [], all=lambda: [], context=SimpleNamespace(get=lambda *_: None))
    compact = await prompt.build_compact_prompt(settings, personality or {}, db, settings_store)
    full = await prompt.build_system_prompt(settings, personality or {}, "", registry, db, settings_store)
    return compact, full


async def test_the_full_prompt_has_every_rule_and_examples(db, settings_store):
    _, full = await _prompts(db, settings_store)
    lowered = full.lower()
    assert "chief of staff sam trusts" in lowered
    for rule, words in RULES.items():
        for word in words:
            assert word.lower() in lowered, (rule, word)
    # Doing, not describing; defaults said; a summary after several steps; a follow-up question now and then.
    for word in ("finish the job", "plan my evening", "sensible defaults", "say in a few words which",
                 "short summary of what you did", "follow-up question", "small talk"):
        assert word in lowered, word
    # A few example exchanges showing the tone, and the warning not to parrot them.
    assert lowered.count("\nsam: ") >= 4 and lowered.count("\nyou: ") >= 4
    assert "never repeat them word for word" in lowered


async def test_the_local_models_prompt_has_the_short_form(db, settings_store):
    compact, _ = await _prompts(db, settings_store)
    lowered = compact.lower()
    for word in ("proactive", "never spam", "do the legwork", "honest", "admit mistakes", "warm and curious",
                 "follow up later", "talk like a person", "no filler", "decides, you advise", "spending money",
                 "finish the job", "say which you picked", "one-line summary"):
        assert word in lowered, word
    assert "tone, not a script" in lowered
    # Still small: the local model drowns in a long prompt.
    assert len(persona.compact_lines("Sam")) <= 10
    assert sum(len(line) for line in persona.compact_lines("Sam")) < 1600


async def test_the_owners_own_personality_still_comes_after(db, settings_store):
    _, full = await _prompts(db, settings_store, {"description": "dry wit, very short"})
    assert full.index("Who you are") < full.index("dry wit, very short")


def test_the_examples_talk_like_a_person():
    for said, answer in persona.EXAMPLES:
        lowered = answer.lower()
        assert not any(filler in lowered for filler in ("certainly", "great question", "i'd be happy", "as an ai"))
        assert len(answer) < 220, answer
    assert any("didn't send" in a for _, a in persona.EXAMPLES), "an honest 'no, I didn't' is shown"
    assert any("set two reminders" in a for _, a in persona.EXAMPLES), "a job done, not described"


# -- a summary after a job of several steps -------------------------------------------------------------------
def test_several_steps_end_with_how_many_got_done():
    assert wrap_up([("a", "Done.")]) == ""
    assert wrap_up([("a", "Reminder set."), ("b", "Added eggs.")]).strip() == "Both done."
    assert wrap_up([("a", "Set."), ("b", "Added."), ("c", "Opened Spotify.")]).strip() == "That's all 3 done."
    assert wrap_up([("a", "Set."), ("b", "I couldn't find that list."), ("c", "Opened.")]).strip() \
        == "2 of 3 done; the one that didn't work says why above."


# -- plan my evening: it does the job -----------------------------------------------------------------------
class _Calendar:
    def __init__(self, events):
        self.events = events

    async def range(self, start, end):
        return self.events


class _Reminders:
    def __init__(self, existing=()):
        self.existing = list(existing)
        self.added = []

    async def list(self):
        return self.existing

    async def add(self, message, when, now=None):
        found = phrases.parse(when, now)
        assert found is not None, when
        self.added.append((message, found.run_at.replace(tzinfo=None)))
        return {"id": f"r{len(self.added)}"}


class _Weather:
    def __init__(self, rain):
        self.rain = rain

    async def current(self):
        return {"ok": True, "conditions": "light rain", "forecast": [
            {"conditions": "rain", "precipitation_chance": self.rain},
            {"conditions": "clear", "precipitation_chance": 5}]}


class _Brain:
    async def open_loops(self, limit=5):
        return [{"text": "finish the chem worksheet"}]


def _event(title, start, minutes=60, where=""):
    return {"title": title, "start_at": start.astimezone().isoformat(),
            "end_at": (start + timedelta(minutes=minutes)).astimezone().isoformat(), "location": where}


@pytest.mark.parametrize("said, which", [
    ("plan my evening", "evening"), ("Plan my evening for me", "evening"), ("plan tonight", "evening"),
    ("plan my day", "day"), ("can you plan tomorrow", "tomorrow"), ("plan my morning", "morning"),
    ("help me plan my afternoon", "afternoon"), ("plan out my day tomorrow", "tomorrow"),
    ("jarvis, sort out my evening", "evening"),
])
def test_asking_to_plan(said, which):
    assert plan_time.plan_said(said) == which
    from backend.ai.tools.doer_tools import doer_said

    assert doer_said(said) == ("plan_my_time", {"which": which})


@pytest.mark.parametrize("said", ["plan a trip to Rome", "what's the plan", "how do I plan my evening better?",
                                  "plan my week"])
def test_other_plans_are_not_this(said):
    assert plan_time.plan_said(said) is None


async def test_plan_my_evening_checks_everything_then_sets_the_reminders():
    calendar = _Calendar([_event("Dentist", NOW.replace(hour=19), 45, "Main St"),
                          _event("Call with Sam", NOW.replace(hour=21), 30)])
    reminders = _Reminders([{"message": "Take the bins out", "next": NOW.replace(hour=20).astimezone().isoformat()}])
    result = await plan_time.plan("evening", calendar=calendar, reminders=reminders, weather=_Weather(70),
                                  brain=_Brain(), now=NOW)
    said = result["said"]
    assert result["looked"] == ["calendar", "reminders", "weather"]
    # Done, not described: a leave-by with the umbrella, and the to-do in the free gap.
    assert ("Leave for Dentist (Main St) -- take an umbrella", NOW.replace(hour=18, minute=30)) in reminders.added
    assert ("Free until 7 PM: a good time for “finish the chem worksheet”", NOW.replace(hour=17)) in reminders.added
    assert len(reminders.added) == 2
    # Said in a few lines: what's on, the weather, what it set, what was already set, the default it picked.
    assert said.startswith("This evening: Dentist 7-7:45 PM at Main St; Call with Sam 9-9:30 PM.")
    assert "70% chance of rain -- bring an umbrella" in said
    assert "I set 2 reminders: 5 PM “Free until 7 PM" in said and "6:30 PM “Leave for Dentist" in said
    assert "Already set: 8 PM Take the bins out." in said
    assert "I allowed 30 minutes to get there" in said and result["picked"] == ["30 minutes to get there"]


async def test_nothing_is_set_twice():
    calendar = _Calendar([_event("Dentist", NOW.replace(hour=19), 45, "Main St")])
    reminders = _Reminders([{"message": "Leave for Dentist (Main St)", "next": NOW.replace(hour=18, minute=30).astimezone().isoformat()}])
    result = await plan_time.plan("evening", calendar=calendar, reminders=reminders, weather=None, brain=None, now=NOW)
    assert reminders.added == [] and result["set"] == []


async def test_an_empty_evening_is_said_plainly_and_the_weather_failure_honestly():
    class _NoWeather:
        async def current(self):
            return {"ok": False, "message": "No weather location is set."}

    result = await plan_time.plan("evening", calendar=_Calendar([]), reminders=_Reminders(), weather=_NoWeather(),
                                  brain=None, now=NOW)
    assert result["said"].startswith("Nothing on the calendar this evening.")
    assert "I couldn't check the weather." in result["said"]
    assert result["set"] == []


def test_the_reminder_times_read_the_same_in_either_clock():
    for hour, minute in ((6, 30), (12, 0), (18, 45), (0, 15)):
        moment = NOW.replace(hour=hour, minute=minute) + (timedelta(days=1) if hour < 16 else timedelta())
        day = "tomorrow" if hour < 16 else "today"
        found = phrases.parse(plan_time.when_words(moment, day), NOW)
        assert found is not None and found.run_at.replace(tzinfo=None) == moment, (hour, minute)


def test_asked_after_the_evening_plans_tomorrows():
    late = NOW.replace(hour=23, minute=30)
    span = plan_time.window("evening", late)
    assert span.day_word == "tomorrow" and span.start == (late + timedelta(days=1)).replace(hour=17, minute=0)
    assert plan_time.window("day", NOW).start == NOW


async def test_the_tool_does_it(tmp_path):
    from backend.ai.tools import build_registry

    reminders = _Reminders()
    tomorrow = (datetime.now() + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)
    registry = build_registry({"calendar": _Calendar([_event("Gym", tomorrow, 60, "Fit Club")]),
                               "reminders": reminders})
    result = await registry.get("plan_my_time").handler(registry.context, which="tomorrow")
    assert result.ok and reminders.added and "Leave for Gym" in result.message


# -- following up: "how did the quiz go?" ---------------------------------------------------------------------
@pytest.mark.parametrize("said, what, day", [
    ("I have a chem quiz tomorrow", "chem quiz", "2026-12-17"),
    ("ugh i've got a job interview on friday", "job interview", "2026-12-18"),
    ("my driving test is on Monday", "driving test", "2026-12-21"),
    ("I'm going to a concert on Saturday", "concert", "2026-12-19"),
    ("we have a big game tonight", "game", "2026-12-16"),
    ("I have my math final tomorrow morning", "math final", "2026-12-17"),
])
def test_noticing_things_to_ask_about(said, what, day):
    found = followups.noticed(said, NOW)
    assert found is not None and found["what"] == what and found["day"] == day


@pytest.mark.parametrize("said", [
    "I don't have a quiz tomorrow", "what's the weather tomorrow", "I have class tomorrow",
    "remind me about the meeting tomorrow", "my quiz went fine", "I have a headache",
])
def test_not_everything_is_a_follow_up(said):
    assert followups.noticed(said, NOW) is None


async def test_it_asks_once_after_the_day_and_can_be_seen_and_forgotten(settings_store):
    kept = await followups.notice(settings_store, "I have a chem quiz tomorrow", NOW)
    assert kept["ask_from"] == "2026-12-18T07:00"
    assert await followups.notice(settings_store, "I have a chem quiz tomorrow!", NOW) is None, "once"
    assert followups.due(settings_store, NOW + timedelta(hours=10)) is None, "not before it happened"
    after = datetime(2026, 12, 18, 9, 0)
    assert followups.question(followups.due(settings_store, after)) == "How did your chem quiz go?"
    assert await followups.greeting_line(settings_store, after) == "How did your chem quiz go?"
    assert await followups.greeting_line(settings_store, after) == "", "asked once"
    # A week late is too late.
    await followups.notice(settings_store, "my interview is on Friday", NOW)
    assert followups.due(settings_store, datetime(2026, 12, 30, 9, 0)) is None
    # Seen and forgotten.
    assert [i["what"] for i in followups.listing(settings_store)] == ["interview"]
    gone = await followups.forget(settings_store, "the interview")
    assert [g["what"] for g in gone] == ["interview"] and followups.listing(settings_store) == []


async def test_the_model_is_told_for_a_turn_or_two(settings_store):
    await followups.notice(settings_store, "I've got a recital tonight", NOW)
    morning = datetime(2026, 12, 17, 9, 0)
    first = await followups.for_context(settings_store, morning)
    assert "How did your recital go?" in first and "ask once" in first
    assert await followups.for_context(settings_store, morning)
    assert await followups.for_context(settings_store, morning) == "", "not nagged about forever"


async def test_following_up_can_be_turned_off(settings_store):
    from backend.ai.tools import build_registry
    from backend.ai.tools.doer_tools import doer_said

    registry = build_registry({"settings_store": settings_store})
    assert doer_said("stop following up") == ("follow_ups", {"action": "off"})
    await registry.get("follow_ups").handler(registry.context, action="off")
    assert await followups.notice(settings_store, "I have a quiz tomorrow", NOW) is None
    assert doer_said("follow up on things again") == ("follow_ups", {"action": "on"})
    await registry.get("follow_ups").handler(registry.context, action="on")
    assert await followups.notice(settings_store, "I have a quiz tomorrow", NOW) is not None
    listed = await registry.get("follow_ups").handler(registry.context, action="list")
    assert "How did your quiz go?" in listed.message
    assert doer_said("what are you going to ask me about?") == ("follow_ups", {"action": "list"})
    assert doer_said("don't ask me about the quiz") == ("follow_ups", {"action": "forget", "what": "the quiz"})
    forgot = await registry.get("follow_ups").handler(registry.context, action="forget", what="the quiz")
    assert "won't ask about quiz" in forgot.message


# -- hello like a person --------------------------------------------------------------------------------------
def test_the_wake_greeting_says_whats_next_and_follows_up():
    from backend.services.presence import PresenceService

    service = PresenceService.__new__(PresenceService)
    service.settings = SimpleNamespace(OWNER_NAME="Sam")
    soon = (datetime.now().astimezone() + timedelta(minutes=20)).replace(second=0, microsecond=0)
    summary = {"next_events": [{"title": "Dentist", "start_at": soon.isoformat()}],
               "notifications": [], "tasks_finished": []}
    said = service._greeting(summary, "How did your chem quiz go?")
    assert "back online" not in said and "Dentist" in said and said.endswith("How did your chem quiz go?")
    quiet = service._greeting({"next_events": [], "notifications": [], "tasks_finished": []})
    assert quiet.endswith("Nothing new while you were away.")
