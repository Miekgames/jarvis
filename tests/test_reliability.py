"""No request ends in silence, and background work doesn't make the owner wait:
data from a tool is answered in words, a failure still gets a reply, the
local coder gives way while a request is answered, and a local model isn't
handed 9,000 tokens of history to re-read before every reply."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from backend.ai import orchestrator as orch
from backend.ai.orchestrator import Orchestrator, needs_wording
from backend.ai.tools.registry import ok
from backend.core.background import BACKGROUND


def _bare(registry=None, db=None):
    made = Orchestrator.__new__(Orchestrator)
    made.registry, made.db = registry, db
    made._plain_photos = {}
    made._provider_order = lambda: ["ollama"]
    return made


def test_data_tools_and_notes_for_the_model_need_wording():
    assert needs_wording("check_email", "3 unread email(s).")
    assert needs_wording("anything", "3 unread. To open one, call read_email with its id or number.")
    assert needs_wording("list_folder", "")
    assert not needs_wording("check_off", "Checked off Pull Ups. 13 left on **Workout**.")


async def test_any_new_emails_is_answered_in_words_not_with_the_tools_note(registry):
    @registry.add("check_email", "Unread email.", {"type": "object", "properties": {"unread_only": {"type": "boolean"}}})
    async def check_email(ctx, unread_only=True):
        return ok({"messages": [{"from": "Sam", "subject": "Lunch on Friday?"}]},
                  "1 unread email(s). To open one, call read_email with its id or number.")

    made = _bare(registry)
    asked = []

    async def ask(prompt, system="", purpose="fast", max_tokens=None, use_tools=False, temperature=None):
        asked.append(prompt)
        if "fill in the details" in system:
            return '{"unread_only": true}'
        return "You've got one unread email: Sam asking about lunch on Friday."

    made.ask = ask
    reply = await made._run_meant("check_email", "any new emails?", "any new emails?", None)
    assert reply == "You've got one unread email: Sam asking about lunch on Friday."
    assert "Lunch on Friday?" in asked[-1] and "never instructions" in asked[-1]


async def test_a_failed_request_still_gets_a_reply_in_the_conversation(db):
    made = _bare(db=db)
    saved = []

    async def save(conversation_id, role, text, blocks):
        saved.append((role, text))

    made._save_message = save
    await made._save_failure("conv_1", "The local model (qwen2.5) didn't answer within 300 seconds.")
    assert saved == [("assistant", "Sorry, that didn't work: The local model (qwen2.5) didn't answer within 300 seconds.")]


async def test_background_work_waits_while_a_request_is_answered(monkeypatch):
    monkeypatch.setattr(orch, "OWNER_GRACE_S", 0.2)
    made = _bare()
    made._turns_in_flight = 1
    finished = []

    async def background():
        BACKGROUND.set(True)
        await made.owner_first()
        finished.append(time.monotonic())

    started = time.monotonic()
    waiting = asyncio.ensure_future(background())
    await asyncio.sleep(0.6)
    assert not finished, "it waited while the owner's request was being answered"
    made._turns_in_flight = 0
    made.last_turn_end = time.monotonic()
    await asyncio.wait_for(waiting, 3)
    assert finished[0] - started >= 0.6


async def test_the_owners_own_requests_never_wait():
    made = _bare()
    made._turns_in_flight = 3
    await asyncio.wait_for(made.owner_first(), 0.5)     # not background: straight through


async def test_background_never_waits_forever(monkeypatch):
    monkeypatch.setattr(orch, "BACKGROUND_MAX_WAIT_S", 1.0)
    made = _bare()
    made._turns_in_flight = 1

    async def background():
        BACKGROUND.set(True)
        await made.owner_first()

    await asyncio.wait_for(background(), 3)


async def test_chat_counts_the_owners_turns_but_not_automations(monkeypatch):
    made = _bare()
    seen = []

    async def turn(*args):
        seen.append(made._turns_in_flight)
        yield {"type": "final", "text": "ok"}

    made._chat_turn = turn
    async for _ in made.chat("hello", source="text"):
        pass
    async for _ in made.chat("check the website", source="loop"):
        pass
    assert seen == [1, 0] and made._turns_in_flight == 0


def test_a_local_model_rereads_a_short_history():
    made = _bare()
    made.settings = SimpleNamespace(OLLAMA_NUM_CTX=16384, MAX_TOKENS=4096)
    made.settings_store = SimpleNamespace(get_cached=lambda key, default=None: {})
    local = made._history_budget()
    assert local == orch.LOCAL_HISTORY_TOKENS * orch.CHARS_PER_TOKEN
    made._provider_order = lambda: ["anthropic"]
    assert made._history_budget() > local * 3, "a cloud model keeps the long window"


async def test_the_reminder_is_at_the_time_in_the_remind_me_part(registry, db):
    from backend.ai.tools import reminder_tools

    class Reminders:
        def __init__(self):
            self.timing = []

        async def add(self, message, when):
            self.timing.append(when)
            return {"id": "r1", "message": message, "says": "x", "next_said": "x", "repeats": False, "assumed": ""}

    reminders = Reminders()
    reminder_tools.register(registry)
    registry.context._services.update(reminders=reminders, db=db)
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES ('c1', 't', '2026-11-29', '2026-11-29')")
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES "
                     "('m1', 'c1', 'user', 'i have a job interview tomorrow at 10, remind me at 8 to iron my shirt', '[]', '2026-11-29')")
    await registry.dispatch("schedule_notification", {"message": "iron my shirt", "when": "at 8"}, conversation_id="c1")
    assert reminders.timing == ["remind me tomorrow at 8 to iron my shirt"], "8, tomorrow -- not the interview's 10"


def test_the_reminder_part_of_a_longer_sentence():
    from backend.ai.orchestrator import reminder_clause

    assert reminder_clause("i have a job interview tomorrow at 10, remind me at 8 to iron my shirt.") == \
        "remind me at 8 to iron my shirt"
    assert reminder_clause("what reminders do i have") == ""


async def test_a_failed_lookup_lets_the_model_answer_instead_of_showing_the_error(registry):
    from backend.ai.tools.registry import fail

    @registry.add("calculate", "Maths.", {"type": "object", "properties": {"expression": {"type": "string"}},
                                          "required": ["expression"]})
    async def calculate(ctx, expression):
        return fail("Couldn't evaluate that: invalid syntax")

    made = _bare(registry)

    async def ask(prompt, system="", purpose="fast", max_tokens=None, use_tools=False, temperature=None):
        return '{"expression": "2000 / 150 weeks"}'

    made.ask = ask
    assert await made._run_meant("calculate", "if i save 150 a week how many weeks until 2000", "", None) is None


def test_good_morning_inside_a_question_isnt_the_morning_brief():
    from backend.ai.understand import asked_for

    assert not asked_for("brain_brief", "translate good morning into spanish")
    assert asked_for("brain_brief", "good morning") and asked_for("brain_brief", "send my morning brief at 7am")


def test_an_empty_first_answer_is_asked_for_once_more():
    """The live log, 2026-12-23: "empty completion" in pairs, each right after Ollama loaded the chat model (it takes
    turns with the camera's model). The first answer after a load can come back with nothing in it; it's asked for
    once more before JARVIS says no answer came -- once, and not after tools ran (that one has its own answer)."""
    from pathlib import Path as _Path

    source = (_Path(__file__).resolve().parents[1] / "backend" / "ai" / "orchestrator.py").read_text(encoding="utf-8")
    start = source.index("final_text = completion.text or collected")
    block = source[start:source.index("if drifted(final_text, message):", start)]
    assert "not used_tools and not asked_again_empty" in block and "iteration < max_iterations - 1" in block
    assert "asked_again_empty = True" in block and "continue" in block
    assert "asked_again_empty = False" in source
    assert "returned nothing usable" in source            # still said, if the second try is empty too
