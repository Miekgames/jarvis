"""3.0 (the owner, 2026-12-24: "sometimes again, when i do the voice thing it doesnt show up below the last messages").

A screen skipped every broadcast message in a conversation it had typed in, so a spoken command landing in that
conversation never showed on it. Now each said message carries the screen that sent it ("" when none did: the wake
word, Siri, a schedule), and a screen skips only what it sent itself."""
from __future__ import annotations

import contextvars
from pathlib import Path

from backend.core.events import Event, Events, bus
from backend.security import context

ROOT = Path(__file__).resolve().parents[1]


def _made_in(screen: str = "", begun: bool = False) -> Event:
    def make() -> Event:
        context._ORIGIN.set({})             # nothing left over from another test: like the wake word's own task
        context._REQUEST.set(None)
        if screen or begun:
            context.set_origin(local=True, device="pc", screen=screen)
        if begun:
            context.begin("what's the weather", "text", "conv_1")
        return Event(Events.MESSAGE, {"conversation_id": "conv_1", "role": "user", "text": "hi", "source": "text"})
    return contextvars.copy_context().run(make)


def test_what_the_wake_word_says_names_no_screen():
    assert _made_in().data["screen"] == ""


def test_what_a_screen_sends_names_that_screen():
    assert _made_in("screen_abc123").data["screen"] == "screen_abc123"
    assert _made_in("screen_abc123", begun=True).data["screen"] == "screen_abc123"


def test_a_screen_named_already_is_kept_and_other_events_are_untouched():
    named = Event(Events.MESSAGE, {"conversation_id": "c", "role": "assistant", "text": "x", "screen": "screen_zzz999"})
    assert named.data["screen"] == "screen_zzz999"
    assert "screen" not in Event("jarvis.state", {"state": "idle"}).data


async def test_the_bus_carries_it_to_the_screens():
    context._ORIGIN.set({})
    context._REQUEST.set(None)
    seen = []

    async def screens(event):
        seen.append(event.data)

    off = bus.subscribe(Events.MESSAGE, screens)
    try:
        await bus.publish_and_wait(Events.MESSAGE, {"conversation_id": "c", "role": "user", "text": "where's Santa?",
                                                    "source": "wake_word"})
    finally:
        off()
    assert seen and seen[-1]["screen"] == ""


def test_a_screen_skips_only_what_it_sent_itself():
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "if (ownConversations.has(conversationId) && !event.data.late) break;" not in store
    assert "event.data.screen === SCREEN_ID" in store and "if (sentHere && !event.data.late) break;" in store
    assert "import { forThisScreen, SCREEN_ID } from '../lib/screen';" in store
    # Every request a screen makes says which screen it is, so the PC can name it.
    assert "'X-Jarvis-Screen': SCREEN_ID" in (ROOT / "frontend/src/lib/api.ts").read_text(encoding="utf-8")
