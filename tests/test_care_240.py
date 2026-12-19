"""2.4: why JARVIS didn't do something, the nightly self-check, starting Ollama and the coding model."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.ai.phrasebook import check
from backend.ai.tools import build_registry
from backend.ai.tools.care_tools import anyway_said, care_said, didnt_said
from backend.ai.understand import asked_for, understand
from backend.core.permissions import Risk
from backend.core.util import iso, utcnow
from backend.services import held_back, local_ai, self_check


@pytest.fixture(autouse=True)
def _fresh():
    held_back.reset()
    local_ai.reset()
    yield
    held_back.reset()
    local_ai.reset()


# -- the words ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words, tool", [
    ("why didn't you do that?", "why_not"), ("Jarvis, why didn't you do it", "why_not"), ("why didn’t that work?", "why_not"),
    ("what stopped you?", "why_not"), ("so why didn't you?", "why_not"), ("what did you hold back lately", "why_not"),
    ("start ollama", "start_ollama"), ("can you start Ollama please", "start_ollama"), ("open ollama", "start_ollama"),
    ("get the coding model", "get_coding_model"), ("download your coding model", "get_coding_model"),
    ("install qwen2.5-coder:14b", "get_coding_model"), ("stop the model download", "get_coding_model"),
    ("check your phrases", "check_phrases"),
])
def test_the_words(words, tool):
    assert care_said(words)[0] == tool


@pytest.mark.parametrize("words", ["why didn't you tell me about the party", "why didn't the bears win", "start the dishwasher",
                                   "get the model number", "what is ollama", "why is the sky blue", "download the photos"])
def test_words_that_mean_something_else(words):
    assert care_said(words) is None


@pytest.mark.parametrize("words", ["turn on the local ai", "start the local AI", "start your local model", "turn on the offline ai"])
def test_the_local_ai_by_what_it_is(words):
    assert care_said(words) == ("start_ollama", {}) and asked_for("start_ollama", words)


@pytest.mark.parametrize("words", ["you didn't do it", "it didn't work", "huh it didn't work", "what happened", "what happened?", "nothing happened",
                                   "that didn’t work", "Jarvis, you didn't do that"])
def test_it_didnt_work(words):
    assert didnt_said(words) and asked_for("why_not", words)


@pytest.mark.parametrize("words", ["what happened in the news", "it didn't work out between us", "what happened to the bears last night",
                                   "my car didn't start", "you didn't have to"])
def test_not_about_jarvis(words):
    assert not didnt_said(words) and not asked_for("why_not", words)


def test_a_plain_yes_only_right_after_the_reason():
    assert anyway_said("do it anyway", "") and anyway_said("yes, do it anyway", "weather")
    assert anyway_said("yes", "why_not") and anyway_said("go ahead", "why_not")
    assert not anyway_said("yes", "weather") and not anyway_said("yes", "") and not anyway_said("no", "why_not")


# -- held back, and why --------------------------------------------------------------------------------------------
@pytest.fixture
async def jarvis(db, settings_store):
    ran = []
    services = {"db": db, "settings_store": settings_store}
    registry = build_registry(services)

    async def meant(tool, said, reworded, conversation):
        ran.append((tool, said))
        return "Done."
    services["orchestrator"] = registry.context._services["orchestrator"] = SimpleNamespace(
        registry=registry, _run_meant=meant, providers={})
    return registry, db, ran


async def test_why_and_do_it_anyway(jarvis):
    registry, db, ran = jarvis
    nothing = await registry.dispatch("why_not", {}, conversation_id="c")
    assert nothing.ok and "haven't held anything back" in nothing.message
    await held_back.keep(db, "the beach one was nice", "my_images", None, "your words didn't clearly ask for it", "c")
    why = await registry.dispatch("why_not", {}, conversation_id="c")
    assert "the beach one was nice" in why.message and "do it anyway" in why.message and "_" not in why.message
    assert (await registry.dispatch("do_it_anyway", {}, conversation_id="other")).ok is False      # another conversation's
    assert (await registry.dispatch("do_it_anyway", {}, conversation_id="c")).ok and ran == [("my_images", "the beach one was nice")]
    assert (await registry.dispatch("do_it_anyway", {}, conversation_id="c")).ok is False          # once
    assert await held_back.wanted(db, "The beach one was nice!") == ["my_images"]                  # and not held back again
    assert await held_back.wanted(db, "the beach") == []


async def test_it_didnt_work_is_answered_only_right_after(jarvis, monkeypatch):
    """"It didn't work" gets the reason when something was just held back or failed; otherwise it's just talk."""
    from backend.ai.orchestrator import Orchestrator

    registry, db, _ran = jarvis
    brain = Orchestrator.__new__(Orchestrator)
    brain.registry, brain._last_tool = registry, {}
    assert await brain._plain_anyway("huh, it didn't work", "c") is None
    await held_back.keep(db, "the beach one was nice", "my_images", None, "your words didn't clearly ask for it", "c")
    assert "do it anyway" in await brain._plain_anyway("you didn't do it", "c")
    assert await brain._plain_anyway("you didn't do it", "another") is None
    await db.execute("UPDATE held_back SET at = ?", (iso(utcnow() - timedelta(minutes=30)),))
    assert await brain._plain_anyway("what happened?", "c") is None                    # half an hour later it's about something else
    held_back.note_failed("c", "weather", "The weather service didn't answer.")
    assert "didn't answer" in await brain._plain_anyway("what happened?", "c")


async def test_do_it_anyway_still_asks_first(db, settings_store):
    asked = []

    class Confirmations:
        async def request(self, **kw):
            asked.append(kw["tool"])
            return False
    services = {"db": db, "settings_store": settings_store, "confirmations": Confirmations()}
    registry = build_registry(services)
    registry.context._services["orchestrator"] = SimpleNamespace(registry=registry, providers={})
    sent = []

    @registry.add("pretend_send", "Sends something.", {"type": "object", "properties": {"to": {"type": "string"}}}, risk=Risk.HIGH)
    async def pretend_send(ctx, to: str = ""):
        sent.append(to)
    await held_back.keep(db, "let sam know", "pretend_send", {"to": "sam"}, "x", "c")
    done = await registry.dispatch("do_it_anyway", {}, conversation_id="c")
    assert asked == ["pretend_send"] and sent == [] and not done.ok and "did not approve" in done.message


async def test_a_command_that_failed_is_the_answer(jarvis):
    registry, db, _ran = jarvis
    await held_back.keep(db, "first", "my_images", None, "x", "c")
    held_back.note_failed("c", "weather", "The weather service didn't answer.")
    why = await registry.dispatch("why_not", {}, conversation_id="c")
    assert "didn't answer" in why.message and "I did try" in why.message


async def test_only_the_last_200_are_kept_and_they_are_sealed(db):
    for i in range(held_back.MOST + 5):
        await held_back.keep(db, f"words {i}", "weather", {"place": "Paris"}, "x", "c")
    assert await db.fetch_value("SELECT COUNT(*) FROM held_back") == held_back.MOST
    assert (await held_back.latest(db, "c"))["said"] == f"words {held_back.MOST + 4}"
    from backend.security import vault

    raw = (await db.fetch_all_raw("SELECT said, arguments FROM held_back LIMIT 1"))[0]
    if vault.reveal(raw["said"]) != raw["said"]:
        assert "words" not in raw["said"] and "Paris" not in raw["arguments"]


async def test_understanding_says_what_it_held_back_and_learns():
    registry = build_registry({})

    async def ask(_prompt, _system):
        return '{"tool": "volume_control", "say": "turn the volume down"}'
    held = []
    assert await understand(ask, registry, "my brother is so annoying", held=held) is None
    assert held and held[0][0] == "volume_control" and held[0][1]
    again = await understand(ask, registry, "my brother is so annoying", wanted=["volume_control"])
    assert again is not None and again[1] == "volume_control"


# -- the nightly self-check -------------------------------------------------------------------------------------------
async def test_every_everyday_phrase_works_now():
    found = await check(build_registry({}))
    assert found["checked"] > 400 and found["broken"] == []


async def test_camera_mode_being_on_is_not_a_fault(monkeypatch):
    """With camera mode on, "tell me about ..." is about what it sees; the check is about the everyday meaning."""
    from types import SimpleNamespace

    from backend.ai.tools.camera_tools import camera_said
    from backend.services import camera_mode

    monkeypatch.setattr(camera_mode, "CURRENT", SimpleNamespace(on=True, pending=None))
    assert camera_said("tell me about the Eiffel Tower")[0] == "camera_learn_more"
    assert (await check(build_registry({})))["broken"] == []
    assert camera_said("tell me about the Eiffel Tower")[0] == "camera_learn_more"          # the camera's own rules are back


async def test_it_runs_once_a_night_and_speaks_up_only_when_broken(db, monkeypatch):
    registry, night = build_registry({}), datetime.now().replace(hour=3, minute=30)
    assert await self_check.tick(registry, db, night.replace(hour=1)) is False
    assert await self_check.tick(registry, db, night) is True
    assert await self_check.tick(registry, db, night) is False
    assert await self_check.brief_line(db) == ""
    from backend.ai import understand as rules

    monkeypatch.setattr(rules, "asked_for", lambda tool, said: not (tool == "screen_view" and "that" in said))
    result = await self_check.run(registry, db)
    assert {b["said"] for b in result["broken"]} >= {"put that away", "get rid of that"}
    line = await self_check.brief_line(db)
    assert "Self-check" in line and "put that away" in line and "\n" not in line
    assert "put that away" in self_check.describe(result)


async def test_a_check_runs_nothing(db, monkeypatch):
    registry = build_registry({"db": db})

    async def never(*_a, **_k):
        raise AssertionError("the self-check ran a command")
    monkeypatch.setattr(registry, "dispatch", never)
    await self_check.run(registry, db)


# -- starting Ollama ----------------------------------------------------------------------------------------------------
class _Ollama:
    def __init__(self, host="http://127.0.0.1:11434", answers=(False, False, True), installed=("qwen2.5:latest",)):
        self.host, self.answers, self.installed, self.pinned = host, list(answers), list(installed), {}

    async def available(self):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    async def models(self):
        return list(self.installed)

    async def capabilities(self, refresh=False):
        return {}

    async def resolve_for(self, _purpose):
        return self.installed[0]

    def overrides(self):
        return dict(self.pinned)

    def set_override(self, purpose, model):
        self.pinned[purpose] = model


@pytest.fixture
def quick(monkeypatch):
    launched = []
    monkeypatch.setattr(local_ai, "_launch", lambda command, host: launched.append(command))
    monkeypatch.setattr(local_ai, "programs", lambda: [["ollama app.exe", "hidden"], ["ollama.exe", "serve"]])
    real = asyncio.sleep
    monkeypatch.setattr(local_ai.asyncio, "sleep", lambda _s: real(0))
    return launched


async def test_starting_it(quick):
    done = await local_ai.start(_Ollama())
    assert done["ok"] and quick == [["ollama app.exe", "hidden"]]


async def test_already_running_starts_nothing(quick):
    assert (await local_ai.start(_Ollama(answers=(True,))))["ok"] and quick == []


async def test_two_presses_start_it_once(quick):
    ollama = _Ollama()
    first, second = await asyncio.gather(local_ai.start(ollama), local_ai.start(ollama))
    assert first["ok"] and second["ok"] and len(quick) == 1


async def test_on_another_computer_or_not_installed(quick, monkeypatch):
    away = await local_ai.start(_Ollama(host="http://192.0.2.7:11434", answers=(False,)))
    assert not away["ok"] and "another computer" in away["message"] and not local_ai.can_start("http://192.0.2.7:11434")
    monkeypatch.setattr(local_ai, "programs", lambda: [])
    gone = await local_ai.start(_Ollama(answers=(False,)))
    assert not gone["ok"] and "can't find" in gone["message"] and quick == []


async def test_the_app_not_answering_tries_the_command_too(quick):
    done = await local_ai.start(_Ollama(answers=(False,)), wait=0.05)
    assert not done["ok"] and [c[-1] for c in quick] == ["hidden", "serve"]


# -- the coding model ---------------------------------------------------------------------------------------------------
def _services(ollama, store=None, notes=None):
    async def create(**kw):
        (notes if notes is not None else []).append(kw)
    return {"orchestrator": SimpleNamespace(providers={"ollama": ollama}), "settings_store": store,
            "notifications": SimpleNamespace(create=create)}


async def test_missing_is_said_plainly_with_what_else_is_there():
    note = await local_ai.missing_note(_services(_Ollama(installed=("qwen2.5:latest", "devstral-small-2:24b"))))
    assert "qwen2.5-coder:14b" in note and "isn't installed" in note and "9 GB" in note and "devstral-small-2:24b" in note
    assert await local_ai.missing_note(_services(_Ollama(installed=("qwen2.5:latest", "qwen2.5-coder:14b")))) == ""
    assert await local_ai.missing_note(_services(_Ollama(installed=()))) == ""            # closed: that's another message


async def test_the_one_in_env_is_the_one_meant():
    ollama = _Ollama()
    ollama.pinned["coding"] = "codestral:22b"
    assert local_ai.wanted_model(ollama) == "codestral:22b"


async def test_downloading_it(monkeypatch):
    ollama, notes = _Ollama(answers=(True,)), []

    async def steps(_ollama, model):
        yield {"status": "pulling manifest"}
        yield {"digest": "a", "total": 100, "completed": 50}
        yield {"digest": "a", "total": 100, "completed": 100}
        ollama.installed.append(model)
        yield {"status": "success"}
    monkeypatch.setattr(local_ai, "_pull_steps", steps)
    monkeypatch.setattr(local_ai, "_free_gb", lambda _f: 500.0)
    done = await local_ai.get_coding_model(_services(ollama, notes=notes))
    assert done["ok"] and "9 GB" in done["message"]
    await local_ai._pulling
    assert local_ai.pull_state()["percent"] == 100 and not local_ai.pull_state()["running"]
    assert notes and "ready" in notes[0]["title"]
    assert "already installed" in (await local_ai.get_coding_model(_services(ollama)))["message"]


async def test_no_room_downloads_nothing(monkeypatch):
    async def steps(*_a):
        raise AssertionError("it downloaded")
        yield
    monkeypatch.setattr(local_ai, "_pull_steps", steps)
    monkeypatch.setattr(local_ai, "_free_gb", lambda _f: 4.0)
    done = await local_ai.get_coding_model(_services(_Ollama(answers=(True,))))
    assert not done["ok"] and "room" in done["message"]


async def test_a_download_that_fails_says_so(monkeypatch):
    notes = []

    async def steps(*_a):
        yield {"error": "max retries exceeded"}
    monkeypatch.setattr(local_ai, "_pull_steps", steps)
    monkeypatch.setattr(local_ai, "_free_gb", lambda _f: 500.0)
    await local_ai.get_coding_model(_services(_Ollama(answers=(True,)), notes=notes))
    await local_ai._pulling
    assert "didn't download" in notes[0]["title"] and "max retries" in notes[0]["body"]


async def test_the_download_always_asks_whatever_the_settings(settings_store, monkeypatch):
    asked = []

    class Confirmations:
        async def request(self, **kw):
            asked.append((kw["tool"], kw["always"], kw["summary"]))
            return False
    registry = build_registry({"settings_store": settings_store, "confirmations": Confirmations(),
                               **_services(_Ollama(answers=(True,)))})
    done = await registry.dispatch("get_coding_model", {}, skip_confirmation=True)
    assert not done.ok and asked[0][0] == "get_coding_model" and asked[0][1] is True and "GB" in asked[0][2]
    assert (await registry.dispatch("get_coding_model", {"stop": True})).ok and len(asked) == 1
