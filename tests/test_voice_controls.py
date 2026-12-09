"""2.0 voice: pausing the wake word, waiting during calls and games, and the owner's own words."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from backend.ai.tools.voice_tools import listening_said, voice_said
from backend.voice import vocabulary as vocab
from backend.voice.hotword import UNTIL_TOLD, HotwordService, call_app
from backend.voice.service import VOCABULARY, VoiceService


# -- what's said ------------------------------------------------------------------------
def test_pausing_and_resuming_are_understood():
    assert voice_said("stop listening for an hour") == ("wake_word_pause", {"action": "pause", "minutes": 60.0})
    assert voice_said("Jarvis, pause the wake word for 30 minutes") == (
        "wake_word_pause", {"action": "pause", "minutes": 30.0})
    assert voice_said("don't listen for two hours") == ("wake_word_pause", {"action": "pause", "minutes": 120.0})
    assert voice_said("stop listening until I say") == ("wake_word_pause", {"action": "pause"})
    assert voice_said("start listening again") == ("wake_word_pause", {"action": "resume"})
    assert voice_said("are you listening?") == ("wake_word_pause", {"action": "status"})


def test_the_windows_microphone_mute_is_left_alone():
    assert voice_said("mute the microphone") is None
    assert voice_said("unmute the mic") is None


def test_status_says_why_it_isnt_listening():
    assert "Discord call" in listening_said({"running": True, "auto_paused": "on a Discord call"})
    assert "start listening again" in listening_said({"held": True, "held_until": "until you say", "detail": ""})
    assert "off" in listening_said({"running": False})


def test_calling_apps_are_recognised():
    assert call_app(["chrome.exe", "Discord.exe"]) == "Discord"
    assert call_app(["Zoom.exe"]) == "Zoom"
    assert call_app(["MSTeams_8wekyb3d8bbwe"]) == "Teams"
    assert call_app(["obs64.exe", "chrome.exe"]) == ""


# -- the owner's pause ------------------------------------------------------------------------
class Store:
    def __init__(self, voice=None):
        self.values = {"voice": dict(voice or {})}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def patch(self, key, updates, actor="user"):
        self.values.setdefault(key, {}).update(updates)
        return self.values[key]


def _hotword(store):
    service = HotwordService(SimpleNamespace(), store, voice=None, activity=None)
    service.availability = lambda: {"available": True, "missing": [], "detail": ""}
    return service


async def test_a_pause_until_told_survives_a_restart():
    store = Store({"wake_word_enabled": False})
    service = _hotword(store)
    state = await service.hold(None)
    assert state["held"] and state["held_until"] == "until you say" and state["phase"] == "held"
    assert store.values["voice"]["wake_hold_until"] == UNTIL_TOLD

    again = _hotword(store)                       # JARVIS restarted
    state = await again.start()
    assert state["held"] and not state["running"] and again._thread is None   # the mic stays off

    state = await again.release()
    assert not state["held"] and store.values["voice"]["wake_hold_until"] == 0
    assert again._thread is None                  # the wake word itself is off, so it doesn't start


async def test_a_timed_pause_ends_by_itself():
    store = Store({"wake_word_enabled": False})
    service = _hotword(store)
    await service.hold(0.002)                    # about a tenth of a second
    assert service.held()
    await asyncio.sleep(0.4)
    assert not service.held() and store.values["voice"]["wake_hold_until"] == 0


async def test_calls_and_games_make_it_wait_and_it_comes_back():
    service = _hotword(Store())
    reasons = ["on a Discord call"]

    async def why():
        return reasons[0]

    service.why_quiet = why
    task = asyncio.create_task(service._watch_quiet())
    await asyncio.sleep(0.05)
    assert service.status()["auto_paused"] == "on a Discord call"
    task.cancel()
    reasons[0] = ""
    task = asyncio.create_task(service._watch_quiet())
    await asyncio.sleep(0.05)
    assert service.status()["auto_paused"] == ""
    task.cancel()


# -- the owner's own words ------------------------------------------------------------------
def test_names_are_said_the_way_people_say_them():
    assert vocab.spoken("habit-tracker_v2") == "habit tracker v2"
    assert vocab.spoken("PixelQuill") == "Pixel Quill"
    assert vocab.pick(["app", "test", "Pixelquill", "pixelquill", "Gym list", "42"]) == ["Pixelquill", "Gym list"]


async def test_vocabulary_comes_from_checklists_and_countdowns():
    class Lists:
        async def all(self):
            return [{"title": "Groceries"}, {"title": "Leg day"}]

    class Countdowns:
        async def list(self):
            return [{"title": "Mum's birthday"}]

    voice = SimpleNamespace(extra_words=[])
    words = await vocab.Vocabulary({"checklists": Lists(), "countdowns": Countdowns(), "voice": voice}).refresh()
    assert words == ["Groceries", "Leg day", "Mum's birthday"] and voice.extra_words == words


def test_speech_model_accuracy_counts_numbers_and_spellings_fairly():
    from backend.voice.model_check import accuracy

    assert accuracy("Call the dentist at three thirty.", "Call the dentist at 3:30") == 1.0
    assert accuracy("Start a forty five minute session", "Start a 45 minute session.") == 1.0
    assert accuracy("Turn it down to twenty percent", "Turn it down to 20%") == 1.0
    assert accuracy("Summarise my inbox", "Summarize my inbox") == 1.0
    assert abs(accuracy("Add oat milk to my list", "Adult milk to my list") - 4 / 6) < 1e-9


def test_the_comparison_never_claims_a_switch():
    from backend.voice.model_check import said

    result = {"clips": 8, "models": {"base.en": {"accuracy": 0.9, "seconds": 0.8},
                                      "small.en": {"accuracy": 0.97, "seconds": 2.9}}}
    text = said(result, "base.en")
    assert "small.en heard better" in text and "won't switch by myself" in text
    alone = said({"clips": 8, "models": {"base.en": {"accuracy": 0.96, "seconds": 0.8}}}, "base.en")
    assert "switch" not in alone


def test_whisper_is_given_the_owner_words():
    service = VoiceService(SimpleNamespace(), None, None)
    assert service.prompt() == VOCABULARY
    service.extra_words = ["Pixelquill", "Leg day"]
    assert service.prompt().endswith("Pixelquill, Leg day.") and service.prompt().startswith(VOCABULARY)
