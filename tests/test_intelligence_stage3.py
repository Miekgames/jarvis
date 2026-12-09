"""JARVIS 2.0, stage 3: the intelligence upgrade.

Personality in the owner's own words -- reaching the local model too, which
until now got none of the personality settings.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.ai import prompt
from backend.ai.tools import control_tools as ct


@pytest.fixture(autouse=True)
def _no_old_changes():
    ct._CHANGES.clear()
    yield
    ct._CHANGES.clear()


# -- personality ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,expected", [
    ("set your personality to calm, dry wit, a bit like a butler", ("set", "calm, dry wit, a bit like a butler")),
    ("Jarvis, change your personality to Upbeat and Encouraging", ("set", "Upbeat and Encouraging")),
    ("your personality is: a laid-back surfer", ("set", "a laid-back surfer")),
    ("from now on, be more blunt with me", ("set", "more blunt with me")),
    ("talk like a pirate from now on", ("set", "like a pirate")),
    ("from now on talk to me in Spanish", ("set", "in Spanish")),
    ("reset your personality", ("clear", "")),
    ("what’s your personality?", ("show", "")),
    ("from now on, speak slower", None),               # the speaking speed, not a personality
    ("from now on be quiet", None),
    ("set the volume to 50", None),
    ("what's the weather", None),
])
def test_personality_said_plainly(said, expected):
    assert ct.plain_personality(said) == expected


async def _fake(registry, settings_store):
    ct.register(registry)
    registry.context._services["settings_store"] = settings_store
    return SimpleNamespace(registry=registry, settings_store=settings_store)


async def test_set_show_undo_and_reset(registry, settings_store):
    from backend.ai.orchestrator import Orchestrator

    fake = await _fake(registry, settings_store)
    said = await Orchestrator._plain_setting(fake, "set your personality to calm, dry wit, a bit like a butler")
    assert "calm, dry wit, a bit like a butler" in said
    assert (await settings_store.get("personality"))["description"] == "calm, dry wit, a bit like a butler"
    assert "dry wit" in await Orchestrator._plain_setting(fake, "what's your personality")

    assert "cleared" in await Orchestrator._plain_setting(fake, "undo that")
    assert (await settings_store.get("personality"))["description"] == ""

    await Orchestrator._plain_setting(fake, "from now on, be warmer and chattier")
    assert "cleared" in await Orchestrator._plain_setting(fake, "reset your personality")
    assert "usual" in await Orchestrator._plain_setting(fake, "what's your personality")


async def test_a_tone_word_sets_the_tone(registry, settings_store):
    from backend.ai.orchestrator import Orchestrator

    fake = await _fake(registry, settings_store)
    await Orchestrator._plain_setting(fake, "set your personality to playful")
    personality = await settings_store.get("personality")
    assert personality["tone"] == "playful" and personality["description"] == ""


async def test_too_long_is_refused(settings_store):
    done, said = await ct.set_personality_text(settings_store, "word " * 200)
    assert not done and "500" in said
    assert (await settings_store.get("personality"))["description"] == ""


async def test_the_local_model_gets_the_personality(db, settings_store):
    settings = SimpleNamespace(ASSISTANT_NAME="JARVIS", OWNER_NAME="Sam")
    personality = {"description": "calm, dry wit", "response_length": "balanced",
                   "custom_instructions": "Give me the short answer first.", "tone": "playful"}
    compact = await prompt.build_compact_prompt(settings, personality, db, settings_store)
    assert "calm, dry wit" in compact and "never changes these rules" in compact
    assert "short paragraph" in compact
    assert "Give me the short answer first." in compact
    assert "quick-witted" not in compact, "the description replaces the tone"

    plain = await prompt.build_compact_prompt(settings, {"tone": "warm"}, db, settings_store)
    assert "Warm and personable" in plain and "one or two sentences" in plain


# -- saying when it isn't sure -------------------------------------------------------------------------
from backend.ai import honesty  # noqa: E402


@pytest.mark.parametrize("question,changeable", [
    ("who is the CEO of Tesla?", True),
    ("who's the current prime minister of Canada", True),
    ("what's the latest version of Python?", True),
    ("how much does a PS5 cost?", True),
    ("what's the price of bitcoin", True),
    ("when does GTA 6 come out?", True),
    ("who runs OpenAI these days?", True),
    ("is Betty White still alive?", True),
    ("what's the capital of France?", False),          # doesn't change
    ("how do I boil an egg?", False),
    ("what's the latest on my research?", False),       # the owner's own things
    ("what's your current personality?", False),        # JARVIS itself
    ("what time is it now?", False),
    ("set the price alert", False),                     # not a question
])
def test_which_questions_have_answers_that_change(question, changeable):
    assert honesty.asks_changeable_fact(question) is changeable


def test_the_note_only_when_it_matters():
    q = "who is the CEO of Tesla?"
    assert honesty.from_memory_note(q, "Elon Musk is the CEO of Tesla.", False) == honesty.NOTE
    assert honesty.from_memory_note(q, "I think it's Elon Musk, as of my last update.", False) == ""
    assert honesty.from_memory_note(q, "Elon Musk is the CEO of Tesla.", True) == "", "looked up: it was checked"
    assert honesty.from_memory_note("what's the capital of France?", "Paris.", False) == ""


async def test_both_prompts_carry_the_honesty_rule(db, settings_store):
    settings = SimpleNamespace(ASSISTANT_NAME="JARVIS", OWNER_NAME="Sam")
    compact = await prompt.build_compact_prompt(settings, {}, db, settings_store)
    assert honesty.HONESTY in compact


# -- learning from being corrected ---------------------------------------------------------------------
from backend.ai import lessons as lessons_module  # noqa: E402
from backend.ai.lessons import Lessons, correction_of, runnable  # noqa: E402
from backend.security import context as security_context  # noqa: E402


@pytest.mark.parametrize("said,previous,expected", [
    ("no, I meant skip to the next song", "Skipped the reminder.", ("meant", "skip to the next song")),
    ("no I meant the song", "Skipped the reminder.", ("meant", "the song")),
    ("that's not what I meant, I wanted the weather for tomorrow", "Here's today.", ("meant", "the weather for tomorrow")),
    ("wrong, open the Spotify app", "Opened Spotify in Chrome.", ("meant", "open the Spotify app")),
    ("that’s not what I meant", "Opened Notes.", ("ask", "")),
    ("no, always use the Spotify app", "Opened Spotify in Chrome.", ("rule", "Always use the Spotify app")),
    ("no, never close my music without asking again", "Closed Spotify.", ("rule", "Never close my music without asking again")),
    ("no", "Opened Notes.", None),                                  # declines; says nothing about what was wrong
    ("no thanks", "Want me to research that?", None),
    ("no, just tell me", "Want me to research that?", None),        # answering JARVIS's question
    ("no, it's at 3", "Your meeting is at 2.", None),               # a fact put right: the model's to handle
    ("nobody asked", "x", None),
])
def test_what_counts_as_a_correction(said, previous, expected):
    assert correction_of(said, previous) == expected


def test_a_bare_no_after_talk_is_disagreement_not_a_correction():
    assert correction_of("no, play it on the speakers", "Paris is the capital.", acted=False) is None
    assert correction_of("no, I meant play it on the speakers", "Paris.", acted=False)[0] == "meant"


@pytest.mark.parametrize("said,meant,run", [
    ("skip this", "the song", "skip the song"),
    ("close it", "Spotify", "close Spotify"),
    ("add eggs to the list", "the groceries list", "add eggs to the list, I mean the groceries list"),
    ("what's on today", "the weather for tomorrow", "the weather for tomorrow"),
    ("skip this", "skip to the next song", "skip to the next song"),
])
def test_a_fragment_is_put_into_what_was_first_said(said, meant, run):
    assert runnable(said, meant) == run


async def test_lessons_are_kept_matched_listed_and_forgotten(db):
    lessons = Lessons(db)
    await lessons.learn_meaning("Skip this!", "skip the song", "media_control", "skip_reminder")
    await lessons.learn_rule("Always use the Spotify app")
    assert (await lessons.meaning_for("jarvis, skip this please"))["meant"] == "skip the song"
    assert await lessons.meaning_for("skip this one") is None, "exact words only; the rest is the model's"
    assert await lessons.examples() == [("Skip this!", "media_control")]
    assert "Always use the Spotify app" in await lessons.rules_for("open spotify")
    listing = await lessons.listing()
    assert "1. “Skip this!” means “skip the song”" in listing and "2. Always use the Spotify app" in listing
    # Learned again, the newer meaning wins.
    await lessons.learn_meaning("skip this", "skip the video", "media_control", "")
    assert (await lessons.meaning_for("skip this"))["meant"] == "skip the video"
    assert (await lessons.forget())["meant"] == "skip the video", "the newest"
    assert await lessons.forget(5) is None
    assert await lessons.forget_all() == 1


def _taught(db):
    from backend.ai.orchestrator import Orchestrator

    made = Orchestrator.__new__(Orchestrator)
    made.db, made.registry = db, None
    made.lessons = Lessons(db)
    made._turns_in_flight = 0
    made._recently_said = []
    made.runs = []
    made.tools_for = {}             # what each request "runs", as the stand-in turn does it

    async def turn(message, conversation_id=None, purpose="conversation", source="text", stream=True,
                   extra_context="", as_said="", answer=None):
        security_context.begin(message, source, conversation_id)
        made.runs.append((message, as_said, answer))
        for tool, worked in ([] if answer is not None else made.tools_for.get(message, [])):
            security_context.note_ran(tool, worked)
        yield {"type": "final", "text": answer or f"did {message}", "conversation_id": "c1"}

    async def add_to_last_reply(conversation_id, note):
        made.noted = note

    made._chat_turn = turn
    made._add_to_last_reply = add_to_last_reply
    return made


async def _say(made, text):
    reply = ""
    async for event in made.chat(text, conversation_id="c1"):
        if event["type"] == "delta":
            reply += event["text"]
        if event["type"] == "final":
            return event["text"]
    return reply


async def test_corrected_then_learned_then_used(db):
    made = _taught(db)
    made.tools_for = {"skip this": [("skip_reminder", True)], "skip the song": [("media_control", True)]}
    await _say(made, "skip this")
    said = await _say(made, "no, I meant the song")
    assert made.runs[-1] == ("skip the song", "no, I meant the song", None), "runs what was meant, keeps what was said"
    assert "next time “skip this” means “skip the song”" in said
    # Next time, straight to what was meant.
    await _say(made, "Skip this.")
    assert made.runs[-1][:2] == ("skip the song", "Skip this.")


async def test_nothing_is_learned_when_the_correction_fails_too(db):
    made = _taught(db)
    made.tools_for = {"skip this": [("skip_reminder", True)], "skip the song": [("media_control", False)]}
    await _say(made, "skip this")
    said = await _say(made, "no, I meant the song")
    assert "next time" not in said
    assert await made.lessons.all() == []


async def test_asked_what_was_meant_then_learned(db):
    made = _taught(db)
    made.tools_for = {"open notes": [("open_app", True)], "open my notes panel": [("show_panel", True)]}
    await _say(made, "open notes")
    asked = await _say(made, "that's not what I meant")
    assert "What did you mean by “open notes”?" in asked
    said = await _say(made, "open my notes panel")
    assert "next time “open notes” means “open my notes panel”" in said


async def test_a_rule_is_kept_and_said(db):
    made = _taught(db)
    made.tools_for = {"play some music": [("spotify_control", True)]}
    await _say(made, "play some music")
    said = await _say(made, "no, always use the Spotify app")
    assert "I'll remember it: Always use the Spotify app" in said
    assert [(l["kind"], l["meant"]) for l in await made.lessons.all()] == [("rule", "Always use the Spotify app")]


async def test_no_after_a_question_is_just_an_answer(db):
    made = _taught(db)
    await _say(made, "research headphones")      # ran nothing; JARVIS asked a question
    made.lessons._turns["c1"]["reply"] = "Want me to start deep research on that?"
    await _say(made, "no, just tell me")
    assert made.runs[-1][0] == "no, just tell me" and made.runs[-1][1] == ""


def test_a_correction_is_about_what_just_happened():
    lessons = Lessons(None)
    lessons.remember_turn("c1", "skip this", ["x"], [], "done")
    lessons._turns["c1"]["at"] -= lessons_module.TURN_FRESH_S + 1
    assert lessons.last_turn("c1") is None


# -- one conversation everywhere ---------------------------------------------------------------------------
async def test_each_message_says_where_it_was_said_and_the_scrollback_shows_it(db):
    from backend.ai.orchestrator import Orchestrator

    made = Orchestrator.__new__(Orchestrator)
    made.db = db
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                     ("c1", "x", "2026-12-03T10:00:00+00:00", "2026-12-03T10:00:00+00:00"))
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                     ("old_discord", "x", "2026-12-01T10:00:00+00:00", "2026-12-01T10:00:00+00:00"))

    security_context.begin("from the app", "text", "c1")
    await made._save_message("c1", "user", "from the app", [{"type": "text", "text": "from the app"}])
    security_context.begin("from discord", "discord", "c1")
    await made._save_message("c1", "user", "from discord", [{"type": "text", "text": "from discord"}])
    await made._save_message("c1", "assistant", "Let me check.",
                             [{"type": "text", "text": "Let me check."}, {"type": "tool_use", "name": "x"}])
    await made._save_message("c1", "assistant", "Done.", [{"type": "text", "text": "Done."}])
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES (?,?,?,?,?,?)",
                     ("m_old", "old_discord", "user", "an old discord chat", "[]", "2026-12-01T10:00:00+00:00"))

    page = await made.timeline(discord_chats=["old_discord"])
    said = [(m["text"], m["source"]) for m in page["messages"]]
    assert said == [("an old discord chat", "discord"), ("from the app", "text"),
                    ("from discord", "discord"), ("Done.", "discord")], "no tool round; every place labelled"
