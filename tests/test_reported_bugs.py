"""Bugs from a real Discord call: a report on the apps that went to a web search,
"I'll stop the local coder" with nothing stopped, "Spotify is now open in your
Chrome browser" with nothing opened, a checklist "named Workout", and no way
to talk over JARVIS on a call."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from backend.ai.orchestrator import claims_action
from backend.ai.tools.project_tools import project_said


def test_the_said_requests_go_to_real_tools():
    assert project_said("And you give me a report on the other apps.") == ("project_status", {})
    assert project_said("how are the apps that we're making doing?") == ("project_status", {})
    assert project_said("give me the report on the apps we are currently making") == ("project_status", {})
    assert project_said("can you stop the local coder making an app about letter fonts please") == ("stop_building", {})
    tool, args = project_said("give it the task of making a 2027 planner, include all months, and have holidays already setup")
    assert tool == "start_project" and args["task"].startswith("make a 2027 planner")
    assert project_said("how do I build a website?") is None


def test_claims_of_actions_are_caught():
    for said in ("Sure, I'll stop the local coder from working on that project for now.",
                 "🛠️ On it: The local coder is now working on the 2027 Planner app.",
                 "Spotify is now open in your Chrome browser.",
                 "Opening Spotify... Spotify has opened in a new tab."):
        assert claims_action(said), said
    for said in ("The capital of France is Paris.", "You can start the app by double-clicking index.html.",
                 "The store opens at 9am.", "Here's a summary of your apps."):
        assert not claims_action(said), said


async def test_project_status_reports_what_really_happened(registry, tmp_path):
    from backend.ai.tools import project_tools

    folder = tmp_path / "game"
    folder.mkdir()

    class Engine:
        async def list(self, limit=60, **kw):
            return [{"type": "project", "status": "completed", "name": "Project: board games",
                     "params": {"task": "build a board game app", "folder": str(folder)},
                     "result": {"engine": "claude-code", "minutes": 7.1, "report": "Built Game Table.\n\nDetails."}},
                    {"type": "project", "status": "failed", "name": "Project: fonts",
                     "params": {"task": "build a fonts app", "folder": str(tmp_path / "gone")},
                     "result": {}, "error": "It broke."},
                    {"type": "research", "status": "completed", "name": "Research"}]

    class Away:
        busy = False

        def status(self):
            return {"current": None}

    project_tools.register(registry)
    registry.context._services.update(tasks=Engine(), autonomy=Away())
    result = await registry.dispatch("project_status", {})
    assert "build a board game app**: ✅ done by Claude Code, 7.1 min" in result.message
    assert "Built Game Table." in result.message and "Details." not in result.message
    assert "fonts app" not in result.message, "a project whose folder was deleted is gone"


async def test_stop_building_really_stops(registry):
    from backend.ai.tools import project_tools

    cancelled, stopped = [], []

    class Engine:
        async def list(self, limit=40, **kw):
            return [{"id": "t1", "type": "project", "status": "running", "params": {"task": "build a fonts app"}}]

        async def cancel(self, task_id):
            cancelled.append(task_id)

    class Away:
        busy = True

        def status(self):
            return {"current": {"prompt": "build a letters app", "running": True}}

        async def stop(self):
            stopped.append(True)

    project_tools.register(registry)
    registry.context._services.update(tasks=Engine(), autonomy=Away())
    result = await registry.dispatch("stop_building", {})
    assert cancelled == ["t1"] and stopped == [True]
    assert "build a fonts app" in result.message and "build a letters app" in result.message


def test_talking_over_jarvis_stops_it():
    import numpy as np

    from backend.integrations import discord_listen as dl

    interrupted = []

    class Loop:
        def call_soon_threadsafe(self, fn, *args):
            fn(*args)

    listener = dl.CallListener.__new__(dl.CallListener)
    listener.on_interrupt = lambda: interrupted.append(True)
    listener.loop = Loop()
    listener._lock = __import__("threading").Lock()
    listener._speech = {}
    listener.stats = {"packets": 0}
    listener.paused = True
    loud = (np.sin(np.linspace(0, 400, 1920)) * 8000).astype(np.int16).repeat(2).tobytes()   # 20 ms, stereo
    quiet = np.zeros(3840, dtype=np.int16).tobytes()
    for _ in range(50):
        listener.hear_over(quiet)                     # a silent second: nothing happens
    assert interrupted == []
    for _ in range(30):
        listener.hear_over(loud)                      # 0.6 s of the owner talking over JARVIS
    assert interrupted == [True], "once, not every frame"
    assert dl.rms(quiet) < dl.BARGE_LEVEL <= dl.rms(loud)
    listener.paused = False
    assert listener._barge == 0 and not listener._barged


def test_long_answers_are_cut_for_the_ear():
    from backend.integrations.discord_voice import for_the_ear

    short = "It's 72 degrees and sunny."
    assert for_the_ear(short) == short
    long = " ".join(f"Sentence number {i} says something useful about the apps." for i in range(30))
    spoken = for_the_ear(long)
    assert len(spoken) < 520 and spoken.endswith("The rest is in our messages.")


async def test_interrupting_stops_playback():
    from backend.integrations.discord_voice import VoiceCalls

    class Voice:
        stopped = False

        def is_playing(self):
            return True

        def stop(self):
            self.stopped = True

    calls = VoiceCalls(SimpleNamespace())
    calls.voice = Voice()
    calls.interrupt()
    assert calls.voice.stopped


async def test_a_call_starts_speaking_after_the_first_sentence_and_talking_over_stops_the_rest(monkeypatch):
    """Calls said the whole reply only once all of it was made (~6 s of silence),
    and replies ran 20 to 35 seconds."""
    import backend.integrations.discord_voice as dv

    made, played = [], []

    class TTS:
        async def synthesise(self, text, voice=None, rate=1.0):
            made.append(text)
            return text.encode()

    class Voice:
        def __init__(self, calls):
            self.calls = calls

        def is_connected(self):
            return True

        def is_playing(self):
            return True

        def stop(self):
            pass

        def play(self, source, after=None):
            played.append(source)
            if len(played) == 1:
                self.calls.interrupt()          # the owner talks over the first piece
            after(None)

    monkeypatch.setattr(dv, "mp3_to_pcm", lambda mp3: b"\x00" * 19200)
    monkeypatch.setattr(dv, "encryption_state", lambda voice: {"protocol": 0, "can_encrypt": True})
    store = SimpleNamespace(get=lambda key, default=None: _async({}))
    calls = dv.VoiceCalls(SimpleNamespace(store=store), TTS())
    calls.voice = Voice(calls)
    monkeypatch.setattr(type(calls), "active", property(lambda self: True))
    reply = ("Sure. Your next exercise is chest press, three sets of ten. Last time you did fifty pounds. "
             "Try fifty five today if it feels good. Rest ninety seconds between sets.")
    assert await calls.speak(reply) is True
    assert made[0] == "Sure. Your next exercise is chest press, three sets of ten.", "a short first piece"
    assert len(played) == 1, "talked over: the rest of the reply isn't said"
    assert len(dv.for_the_ear(reply * 3, dv.CALL_SPOKEN_LIMIT)) < 330


def _async(value):
    async def give():
        return value
    return give()


# ---------------------------------------------------------------------------
# 2026-11-29/30, from the owner's own conversations.
# ---------------------------------------------------------------------------
def test_the_self_edit_example_names_the_tool_that_edits():
    """The catalog taught 'edit yourself so ...' as self_edit_model, so 'no, you
    are self editing yourself' changed which model edits code."""
    from backend.services.help import SECTIONS

    lines = {line.say: line.tool for section in SECTIONS for line in section.lines}
    assert lines["edit yourself so the clock shows seconds"] == "edit_yourself"


def test_the_same_words_from_the_app_and_the_wake_word_are_answered_once():
    """Said aloud with the phone's dictation on: the app sent it, and the PC's
    wake word heard it 0.6 s later. JARVIS answered both."""
    from backend.ai.orchestrator import Orchestrator

    brain = Orchestrator.__new__(Orchestrator)
    brain._heard_lately("Okay we need to leave now", "text")
    assert brain.is_echo("Thanks, JAR. Okay, we need to leave now.", "wake_word")
    assert not brain.is_echo("what's the weather tomorrow", "wake_word")
    assert not brain.is_echo("Okay we need to leave now", "text")       # typed twice on purpose: answered twice
