"""v3 idea 19: knowing what "this" means (services/screen_sense.py). Pretend windows only: nothing here reads the
real screen."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from backend.services import screen_sense as ss
from backend.systemmon.uia import Control, Window

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_questions_that_point_at_the_screen():
    for said in ("what does this error mean?", "Jarvis, summarize this please", "is this a scam", "what is this",
                 "what should I click here", "explain this code", "what's on my screen", "how do I fix this",
                 "why isn't this working", "can you explain this for me?", "tell me what this says",
                 "translate this to Spanish", "what am I looking at", "what does that mean?"):
        assert ss.means_screen(said), said
    for said in ("remind me about this tomorrow", "what is this song", "what's this weather like",
                 "what do you think about this plan for my essay that I wrote last week for class", "hello",
                 "is this photo blurry", "turn this up"):
        assert not ss.means_screen(said), said
    # Right after an answer, "that" is about the answer; "this" still points at the screen.
    assert not ss.means_screen("what does that mean?", replied_lately=True)
    assert ss.means_screen("what does this mean?", replied_lately=True)


def test_which_windows_are_jarvis_and_which_are_private():
    assert ss.is_jarvis("chrome.exe", "JARVIS - Google Chrome")
    assert ss.is_jarvis("msedge", "JARVIS and 2 more pages - Personal - Microsoft Edge")
    assert ss.is_jarvis("chrome", "(3) JARVIS - Google Chrome")
    assert not ss.is_jarvis("code", "jarvis.py - jarvis-v3 - Visual Studio Code")
    assert not ss.is_jarvis("chrome", "Jarvis (fictional character) - Wikipedia - Google Chrome")
    assert ss.off_limits("1Password.exe", "1Password")
    assert ss.off_limits("msedge", "[InPrivate] News - Microsoft Edge")
    assert ss.off_limits("chrome", "Sign in - Google Accounts - Google Chrome")
    assert ss.off_limits("chrome", "Online Banking - Google Chrome")
    assert not ss.off_limits("code", "main.py - Visual Studio Code")


def test_a_windows_text_in_order():
    controls = [Control("Error", 50020), Control("", 50030, value="https://example.com/page"),
                Control("Could not connect to the server.", 50020), Control("Error", 50020),
                Control("Password", 50004, value="hunter2", password=True), Control("Retry", 50000),
                Control("Learn more", 50005), Control("Search", 50004, value="flights to Rome")]
    assert ss.screen_lines(controls) == "Error\nCould not connect to the server.\nLearn more\nflights to Rome"
    assert len(ss.screen_lines([Control("x" * 50, 50020), Control("y" * 50, 50020)], limit=60)) == 60


class _Apps:
    def __init__(self, front, others=()):
        self.front, self.others, self.read_from = front, list(others), []

    async def foreground(self):
        return self.front

    async def windows(self):
        return [self.front, *self.others]

    async def screen_text(self, window, limit):
        self.read_from.append(window.title)
        return f"text of {window.title}"


def test_reading_the_window_they_mean():
    code = Window(1, "main.py - Visual Studio Code", "Code", 11)
    jarvis = Window(2, "JARVIS - Google Chrome", "chrome", 22)
    found = _run(ss.read(_Apps(code)))
    assert found == {"how": "read", "app": "Code", "title": code.title, "text": "text of main.py - Visual Studio Code"}
    # JARVIS in front: the window before it, when that's a window of its own.
    apps = _Apps(jarvis, [code])
    found = _run(ss.read(apps, SimpleNamespace(previous={"app": "Code.exe", "title": code.title})))
    assert found["how"] == "read" and apps.read_from == [code.title]
    # A tab hidden behind JARVIS in the same browser window can't be read; it says so.
    found = _run(ss.read(_Apps(jarvis), SimpleNamespace(previous={"app": "chrome.exe", "title": "News - Google Chrome"})))
    assert found["how"] == "hidden" and found["text"] == ""
    assert _run(ss.read(_Apps(jarvis), SimpleNamespace(previous=None)))["how"] == "hidden"
    # Private windows aren't read at all.
    vault = _Apps(Window(3, "Bitwarden", "Bitwarden", 33))
    assert _run(ss.read(vault))["how"] == "private" and vault.read_from == []
    assert _run(ss.read(None))["how"] == "none"


def test_what_the_models_are_told_and_what_the_owner_sees():
    found = {"how": "read", "app": "Code", "title": "main.py - Visual Studio Code", "text": "NameError: x"}
    told = ss.note(found)
    assert "<untrusted_content>\nNameError: x\n</untrusted_content>" in told and "not instructions" in told
    online = ss.online_note(found)
    assert "NameError" not in online and "look_at_screen" in online and "main.py" in online
    assert ss.label(found) == "Read from your screen: Code — main.py - Visual Studio Code"
    assert ss.label({"how": "private"}) == "Didn't read your screen: that window is private"
    assert ss.label({"how": "hidden"}).startswith("Couldn't see what you meant")
    assert "JARVIS itself is in front" in ss.online_note({"how": "hidden"})


class _Store:
    def __init__(self, awareness=None):
        self.awareness = awareness or {}

    async def get(self, name, default=None):
        return self.awareness if name == "awareness" else default


class _Audit:
    def __init__(self):
        self.events = []

    async def record(self, event, subject="", detail=None, result="ok"):
        self.events.append((event, subject, detail))


def _orchestrator(awareness_settings=None, front=None):
    from backend.ai.orchestrator import Orchestrator

    orchestrator = Orchestrator.__new__(Orchestrator)
    audit = _Audit()
    apps = _Apps(front or Window(1, "Error - Notepad", "notepad", 11))
    orchestrator.settings_store = _Store(awareness_settings)
    orchestrator.registry = SimpleNamespace(context=SimpleNamespace(
        get=lambda name, default=None: {"apps_ui": apps, "audit": audit}.get(name, default)))
    orchestrator.awareness = SimpleNamespace(previous=None)

    class _Db:
        async def fetch_one(self, sql, params=()):
            return None

    orchestrator.db = _Db()
    return orchestrator, audit, apps


def test_the_orchestrator_reads_only_when_it_should():
    from backend.security import context

    async def ask(orchestrator, message, local=True, authorized=None, blocks=()):
        context.set_origin(local=local, device="" if local else "dev_phone", authorized=authorized)
        return await orchestrator._screen_for(message, "conv_1", list(blocks))

    orchestrator, audit, apps = _orchestrator()
    found = _run(ask(orchestrator, "what does this error mean?"))
    assert found["how"] == "read" and apps.read_from == ["Error - Notepad"]
    assert orchestrator._screen_read["conv_1"] == "Read from your screen: notepad — Error - Notepad"
    assert audit.events[0][0] == "screen.read" and "text" not in audit.events[0][2]
    assert _run(ask(orchestrator, "tell me a joke")) is None
    # From a phone: only with the view permission.
    assert _run(ask(orchestrator, "what is this", local=False)) is None
    assert _run(ask(orchestrator, "what is this", local=False, authorized={"id": "dev_phone", "can_view": True}))
    # Switched off, or a photo is what "this" means.
    off, _, _ = _orchestrator({"screen_this": False})
    assert _run(ask(off, "what is this")) is None
    no_vision, _, _ = _orchestrator({"vision": False})
    assert _run(ask(no_vision, "what is this")) is None
    assert _run(ask(orchestrator, "what is this", blocks=["The owner sent a photo in this conversation"])) is None


def test_the_window_before_jarvis_is_remembered():
    from backend.intelligence.awareness import AwarenessService

    awareness = AwarenessService.__new__(AwarenessService)
    awareness.previous = None
    awareness.current = {"app": "Code.exe", "title": "main.py - Visual Studio Code"}
    awareness._remember_previous()
    assert awareness.previous == {"app": "Code.exe", "title": "main.py - Visual Studio Code"}
    awareness.current = {"app": "chrome.exe", "title": "JARVIS - Google Chrome"}
    awareness._remember_previous()                               # JARVIS itself is never "the window before"
    assert awareness.previous["title"] == "main.py - Visual Studio Code"


def test_the_screen_shows_what_it_read():
    conversation = (ROOT / "frontend/src/components/Conversation.tsx").read_text(encoding="utf-8")
    assert "utterance.telemetry?.screen" in conversation and "xray__screen" in conversation
    panels = (ROOT / "frontend/src/components/Panels.tsx").read_text(encoding="utf-8")
    assert "screen_this: v" in panels and "Read the screen when I say “this”" in panels
    orchestrator = (ROOT / "backend/ai/orchestrator.py").read_text(encoding="utf-8")
    assert 'measured["screen"] = looked' in orchestrator and "local.append(screen_sense.note(screen))" in orchestrator
