"""3.0: the reply stays in the owner's language.

The owner, 2026-12-23: "i think i found a bug: Do you have any特别想知道关于未来科技的问题？不妨告诉我，我们可以探讨一下。" -- the
local model slid into Chinese part-way through a sentence. The prompt now says to answer in the owner's language; a
reply that slips anyway is asked for once more, and if that slips too, the sentences that slipped are taken out.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai import language_guard as guard
from backend.ai import prompt

ROOT = Path(__file__).resolve().parents[1]
THE_BUG = "Do you have any特别想知道关于未来科技的问题？不妨告诉我，我们可以探讨一下。"


@pytest.mark.parametrize("reply,asked", [
    (THE_BUG, "tell me something about the future"),
    ("Quantum computers use qubits. 这很有趣！", "what are quantum computers?"),
    ("Sure! これは面白いですね。", "tell me a fact"),
    ("Here you go: 좋은 하루 되세요", "say something nice"),
])
def test_a_slip_into_another_language_is_caught(reply, asked):
    assert guard.drifted(reply, asked)


@pytest.mark.parametrize("reply,asked", [
    ("Done. It's on your calendar.", "add lunch at 1"),
    ("你好 means hello.", "what does 你好 mean?"),
    ("Hello is 你好 (nǐ hǎo) in Chinese.", "how do you say hello in Chinese?"),
    ("Thank you is ありがとう.", "translate thank you to japanese"),
    ("当然可以。", "你会说中文吗"),                                     # the owner wrote in Chinese
    ("Run `print('你好')` to try it.", "how do I print in python?"),   # inside code
    ("The sign said 出.", "what did it say?"),                         # one character isn't a slip
])
def test_no_slip_when_it_was_asked_for_or_isnt_one(reply, asked):
    assert not guard.drifted(reply, asked)


def test_what_is_left_when_it_slips_twice():
    assert guard.scrub(THE_BUG) == "", "a sentence cut off half-way says nothing: nothing of it is kept"
    assert guard.scrub("Quantum computers use qubits. They can hold many states at once. 这很有趣！Want to know more?") \
        == "Quantum computers use qubits. They can hold many states at once. Want to know more?"
    assert guard.scrub("First line is fine.\n\nSecond 段落 here.\nThird line is fine too!") == \
        "First line is fine.\n\nThird line is fine too!"
    assert guard.SLIPPED.endswith("?"), "it asks again, so it listens for the answer"


async def test_both_prompts_say_to_answer_in_the_owners_language(db, settings_store):
    settings = SimpleNamespace(ASSISTANT_NAME="JARVIS", OWNER_NAME="Sam")
    compact = await prompt.build_compact_prompt(settings, {}, db, settings_store)
    assert guard.LANGUAGE in compact
    source = (ROOT / "backend" / "ai" / "prompt.py").read_text(encoding="utf-8")
    assert 'OBVIOUS + "\\n" + LANGUAGE)' in source, "the full prompt too"


def test_the_reply_is_asked_for_again_once_then_cleaned():
    source = (ROOT / "backend" / "ai" / "orchestrator.py").read_text(encoding="utf-8")
    start = source.index("final_text = completion.text or collected")
    block = source[start:source.index("dodged_lookup(final_text)", start)]
    assert "if drifted(final_text, message):" in block
    assert "if not language_checked:" in block and "language_checked = True" in block
    assert '"text": LANGUAGE_RETRY}]})' in block and "continue" in block
    assert "final_text = scrub(final_text) or SLIPPED" in block
    assert "language_checked = False" in source
