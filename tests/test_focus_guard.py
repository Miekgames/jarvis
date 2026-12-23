"""Focus mode (3.0, the owner's list 26). A pretend clock, pretend modes and a pretend focus record: nothing real
is watched, switched or closed."""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import focus_guard as fg
from backend.services.focus_guard import FocusGuard, distraction

ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class PretendModes:
    SETS = {"focus": {"notifications": {"min_priority": "critical"}}, "work": {"notifications": {"min_priority": "normal"}}}

    def __init__(self, mode="normal", store=None):
        self.mode, self.switched, self.store = mode, [], store

    async def get(self, key):
        return {"config": {"settings": self.SETS.get(key, {})}}

    async def active(self):
        return self.mode

    async def activate(self, key):
        self.switched.append(key)
        self.mode = key
        if self.store is not None:                     # like the real modes: Normal sets nothing back
            for name, values in self.SETS.get(key, {}).items():
                await self.store.patch(name, values)


class PretendStore:
    def __init__(self):
        self.saved = {"notifications": {"min_priority": "low"}}

    def get_cached(self, key, default=None):
        return self.saved.get(key, default)

    async def get(self, key, default=None):
        return self.saved.get(key, default)

    async def patch(self, key, updates, actor="user"):
        self.saved[key] = {**self.saved.get(key, {}), **updates}


class PretendFocus:
    def __init__(self):
        self.started, self.ended, self.drifts = [], [], []

    async def start_session(self, goal="", minutes=25, kind="focus"):
        if len(self.started) > len(self.ended):
            raise ValueError("A focus session is already running.")
        self.started.append((goal, minutes))
        return {"id": f"s{len(self.started)}"}

    async def end_session(self, status="completed", notes=""):
        self.ended.append(status)
        return {"ok": True}

    async def interrupt(self, app=""):
        self.drifts.append(app)
        return {"ok": True}


class PretendDb:
    def __init__(self, held=0):
        self.held = held

    async def fetch_value(self, sql, params=(), default=None):
        assert "FROM notifications" in sql
        return self.held


@pytest.fixture()
def made(monkeypatch):
    from backend.core.events import bus

    published = []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, source="": published.append((name, data)))
    monkeypatch.setattr(fg, "TICK_S", 3600.0)            # the tests look themselves, with tick()
    store = PretendStore()
    clock, modes, focus = Clock(), PretendModes("work", store), PretendFocus()
    guard = FocusGuard({"modes": modes, "focus": focus, "db": PretendDb(3), "settings_store": store}, clock=clock)
    guard.store = store
    yield guard, clock, modes, focus, published
    if guard._task is not None:
        guard._task.cancel()


def test_what_counts_as_distracting():
    assert distraction("chrome.exe", "Funny cats - YouTube - Google Chrome", []) == "YouTube"
    assert distraction("msedge.exe", "Home / X", []) is None
    assert distraction("firefox.exe", "r/aww - reddit", []) == "Reddit"
    assert distraction("steam.exe", "Steam", []) == "steam"
    assert distraction("Code.exe", "youtube_parser.py - Visual Studio Code", []) is None   # not a browser
    assert distraction("chrome.exe", "Lofi beats - YouTube Music", ["music"]) is None      # allowed words win
    assert distraction("Spotify.exe", "Spotify Premium", ["spotify"]) is None
    assert distraction("WINWORD.EXE", "essay.docx - Word", []) is None


async def test_a_session_turns_focus_mode_on_and_shows_the_time(made):
    guard, clock, modes, focus, published = made
    state = await guard.begin(45, "my essay")
    assert state == {"on": True, "goal": "my essay", "minutes": 45, "left_s": 2700, "drifts": 0}
    assert modes.switched == ["focus"] and focus.started == [("my essay", 45)]
    assert published[-1] == ("focus.changed", state)
    clock.t += 600
    assert guard.state()["left_s"] == 2100
    with pytest.raises(ValueError, match="already running"):
        await guard.begin(25, "")


async def test_a_drift_gets_one_gentle_nudge(made):
    guard, clock, modes, focus, published = made
    await guard.begin(45, "my essay")
    await guard.on_window(type("E", (), {"data": {"app": "chrome.exe", "title": "Cats - YouTube"}})())
    clock.t += 30
    assert await guard.tick() is None                      # not a minute yet
    clock.t += 31
    assert await guard.tick() == "Back to your essay? YouTube will keep."
    assert published[-1] == ("focus.nudge", {"text": "Back to your essay? YouTube will keep.", "what": "YouTube"})
    assert focus.drifts == ["YouTube"]
    clock.t += 120
    assert await guard.tick() is None                      # once per drift
    guard.saw("WINWORD.EXE", "essay.docx - Word")          # back to work: the drift is counted
    assert guard.state()["drifts"] == 1
    guard.saw("chrome.exe", "Twitch")
    clock.t += 90
    assert await guard.tick() is None                      # at most one nudge every ten minutes
    guard.saw("chrome.exe", "Google Docs")
    clock.t += 1
    guard.saw("chrome.exe", "reddit")
    clock.t += 10
    guard.saw("WINWORD.EXE", "essay.docx")                 # a glance isn't a drift
    assert guard.state()["drifts"] == 2


async def test_when_the_time_is_up_it_says_how_it_went(made):
    guard, clock, modes, focus, published = made
    await guard.begin(45, "my essay")
    guard.saw("chrome.exe", "Cats - YouTube")
    clock.t += 240
    guard.saw("WINWORD.EXE", "essay.docx")
    clock.t += 45 * 60
    await guard.tick()
    assert guard.session is None and modes.mode == "work"  # focus mode off, back to what it was
    assert focus.ended == ["completed"]
    done = [data for name, data in published if name == "focus.done"][0]
    assert done["said"] == ("Focus done: 45 minutes on your essay. You drifted 1 time (YouTube 4 minutes). "
                            "3 notifications came in while you focused — say “what did I miss” to hear them.")
    assert published[-2] == ("focus.changed", {"on": False})


async def test_notifications_come_back_up_after_focus(made):
    guard, clock, modes, focus, published = made
    modes.mode = "normal"
    await guard.begin(25, "")
    assert guard.store.saved["notifications"]["min_priority"] == "critical"
    await guard.end()
    assert modes.mode == "normal" and guard.store.saved["notifications"]["min_priority"] == "low"
    modes.mode, modes.switched = "normal", []
    await guard.begin(25, "")
    await modes.activate("work")                           # the owner picked Work: its own level stays
    await guard.on_mode(type("E", (), {"data": {"mode": "work", "previous": "focus"}})())
    assert guard.session is None and guard.store.saved["notifications"]["min_priority"] == "normal"


async def test_ending_early_or_switching_modes_ends_it(made):
    guard, clock, modes, focus, published = made
    await guard.begin(25, "")
    clock.t += 300
    result = await guard.end()
    assert result["said"].startswith("Focus ended after 5 minutes. You didn't drift once.")
    assert focus.ended == ["ended"] and modes.mode == "work"
    assert (await guard.end())["said"] == "No focus session is running."
    await guard.begin(25, "maths")
    modes.mode = "gaming"
    await guard.on_mode(type("E", (), {"data": {"mode": "gaming", "previous": "focus"}})())
    assert guard.session is None and modes.mode == "gaming"   # left where the owner put it


async def test_the_phrases_and_tools(made):
    guard, clock, modes, focus, published = made
    from backend.ai.tools import focus_guard_tools, intelligence_tools
    from backend.ai.tools.focus_guard_tools import focus_said
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    assert focus_said("focus for 45 minutes on my essay") == ("start_focus_session", {"minutes": 45, "intent": "my essay"})
    assert focus_said("Jarvis, lock in for an hour") == ("start_focus_session", {"minutes": 60})
    assert focus_said("start a focus session for half an hour") == ("start_focus_session", {"minutes": 30})
    assert focus_said("stop focusing") == ("end_focus", {}) and focus_said("I'm done focusing") == ("end_focus", {})
    for other in ("focus on the road", "focus the camera", "lock in the order", "focus"):
        assert focus_said(other) is None, other
    assert focus_said("how long left?") is None                       # a timer's, unless focusing
    registry = ToolRegistry(ToolContext(focus_guard=guard))
    intelligence_tools.register(registry)
    focus_guard_tools.register(registry)
    started = await registry.get("start_focus_session").handler(registry.context, minutes=45, intent="my essay")
    assert started.ok and started.message.startswith("Focusing for 45 minutes on your essay.")
    assert focus_said("how long left?", guard) == ("focus_left", {})
    clock.t += 600
    left = await registry.get("focus_left").handler(registry.context)
    assert left.message == "35 minutes left of your focus session on your essay."
    again = await registry.get("start_focus_session").handler(registry.context, minutes=25)
    assert not again.ok and "already running" in again.message
    ended = await registry.get("end_focus").handler(registry.context)
    assert ended.ok and ended.message.startswith("Focus ended after 10 minutes on your essay.")


def test_the_pill_and_routes():
    pill = (ROOT / "frontend/src/components/FocusPill.tsx").read_text(encoding="utf-8")
    assert "'/focus/now'" in pill and "'/focus/end'" in pill and "'jarvis:focus'" in pill
    assert "<FocusPill />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    from backend.api import personal_routes

    paths = {getattr(r, "path", "") for r in personal_routes.router.routes}
    assert {"/focus/now", "/focus/start", "/focus/end"} <= paths
