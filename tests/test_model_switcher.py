"""The model switcher (2.0.3): one switch for the model that talks to you, one for the model
that writes code, by voice, on the main screen and on the AI and models screen."""
from __future__ import annotations

import asyncio

import pytest

from backend.ai import specialists
from backend.ai.tools.system_extra_tools import system_said
from backend.services import model_switcher as ms
from backend.services.model_switcher import describe, find_model, switch, switcher_view, try_model

INSTALLED = ["deepseek-r1:latest", "gemma3:latest", "gemma4:12b", "gemma4:26b", "gpt-oss:20b", "medgemma:4b",
             "medgemma2:e4b", "qwen2.5:latest", "qwen3.5:9b", "qwen3.6:27b", "qwen3.8:27b", "devstral-small-2:24b"]
SIZES = {"gemma4:12b": 8.0, "gemma4:26b": 17.0, "gpt-oss:20b": 13.8, "qwen3.8:27b": 17.9, "devstral-small-2:24b": 15.2,
         "qwen3.5:9b": 6.6}
CAPS = {"gemma4:12b": ["completion", "vision", "tools"], "gemma4:26b": ["completion", "vision", "tools", "thinking"],
        "gpt-oss:20b": ["completion", "tools", "thinking"], "devstral-small-2:24b": ["completion", "tools", "vision"],
        "gemma3:latest": ["completion", "vision"], "medgemma2:e4b": ["completion", "vision"],
        "deepseek-r1:latest": ["completion", "tools", "thinking"]}


class Response:
    def __init__(self, data):
        self.data = data
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class Http:
    def __init__(self):
        self.sent = []

    async def post(self, path, json=None, timeout=None):
        self.sent.append((path, json))
        return Response({"message": {"role": "assistant", "content": "Sunlight scatters off air; blue scatters most."},
                         "eval_count": 120, "eval_duration": 2_000_000_000, "load_duration": 9_500_000_000})


class Ollama:
    def __init__(self, installed=None, running=True):
        self.installed = list(installed or INSTALLED)
        self.running = running
        self.overrides_set = {}
        self.warmed, self.unloaded = [], []
        self.http = Http()

    async def available(self):
        return self.running

    async def models(self):
        return list(self.installed)

    async def installed_details(self):
        return [{"name": n, "size_gb": SIZES.get(n, 4.0), "parameters": "", "family": "", "quantization": "",
                 "modified": ""} for n in self.installed]

    async def capabilities(self, refresh=False):
        return {n: {"capabilities": CAPS.get(n, ["completion", "tools"]), "parameters": 0.0, "family": ""}
                for n in self.installed}

    async def loaded(self):
        return [{"model": "gemma4:12b", "vram_gb": 9.1, "size_gb": 9.1, "until": ""}]

    async def resolve_for(self, purpose):
        return self.overrides_set.get(purpose) or {"coding": "gpt-oss:20b", "vision": "gemma3:latest"}.get(
            purpose, "gemma4:12b")

    def overrides(self):
        return dict(self.overrides_set)

    def set_override(self, purpose, model):
        if model:
            self.overrides_set[purpose] = model
        else:
            self.overrides_set.pop(purpose, None)

    async def warm(self, model=""):
        self.warmed.append(model)
        return {"ok": True, "model": model, "detail": f"{model} loaded"}

    async def unload(self, model):
        self.unloaded.append(model)
        return True

    def _keep_alive_for(self, model):
        return -1 if model == "gemma4:12b" else "2m"         # the chat model is held for good

    def _options(self, temperature, max_tokens):
        return {"temperature": temperature, "num_predict": max_tokens}

    async def _thinks(self, model):
        return "thinking" in CAPS.get(model, [])

    def _http(self):
        return self.http


class Orchestrator:
    def __init__(self, ollama, order=("ollama",)):
        self.providers = {"ollama": ollama} if ollama else {}
        self.order = list(order)

    def _provider_order(self):
        return list(self.order)


@pytest.fixture
def published(monkeypatch):
    from backend.core.events import bus

    seen = []
    monkeypatch.setattr(bus, "publish", lambda kind, data=None, source="system": seen.append((kind, data)))
    return seen


@pytest.fixture
def services(db, settings_store, audit, published, monkeypatch):
    monkeypatch.setattr(ms, "_card_gb", lambda: 12.0)
    ollama = Ollama()
    return {"db": db, "settings_store": settings_store, "audit": audit, "orchestrator": Orchestrator(ollama),
            "ollama": ollama}


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


# -- names, as typed and as a phone hears them ----------------------------------------------------------
@pytest.mark.parametrize("said, meant", [
    ("qwen 3.8", "qwen3.8:27b"), ("Quinn 3.8", "qwen3.8:27b"), ("queen three point eight", "qwen3.8:27b"),
    ("gemma 4 26b", "gemma4:26b"), ("gemma four twenty six b", "gemma4:26b"), ("gemma4:12b", "gemma4:12b"),
    ("the gemma 4 12b", "gemma4:12b"), ("deep seek", "deepseek-r1:latest"), ("gpt oss", "gpt-oss:20b"),
    ("devstral", "devstral-small-2:24b"), ("dev straw", "devstral-small-2:24b"), ("medgemma 2", "medgemma2:e4b"),
    ("qwen 2.5", "qwen2.5:latest"), ("gemma 3", "gemma3:latest"), ("qwen3.6", "qwen3.6:27b"),
])
def test_a_model_is_found_by_what_was_said(said, meant):
    assert find_model(said, INSTALLED) == (meant, [])


def test_a_name_that_could_be_several_lists_them_and_a_missing_one_finds_none():
    assert find_model("gemma 4", INSTALLED) == (None, ["gemma4:12b", "gemma4:26b"])
    assert find_model("qwen", INSTALLED)[1] == ["qwen2.5:latest", "qwen3.5:9b", "qwen3.6:27b", "qwen3.8:27b"]
    assert find_model("chatgpt", INSTALLED) == (None, [])
    assert find_model("", INSTALLED) == (None, [])


def test_who_makes_it():
    assert [ms.maker(n) for n in ("gemma4:26b", "medgemma2:e4b", "qwen3.8:27b", "devstral-small-2:24b",
                                  "gpt-oss:20b", "deepseek-r1:latest", "something:1b")] == [
        "Google", "Google", "Alibaba", "Mistral", "OpenAI", "DeepSeek", ""]


# -- phrases ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, wanted", [
    ("switch to gemma4:26b", ("switch_model", {"role": "talking", "model": "gemma4:26b"})),
    ("switch to qwen 3.8", ("switch_model", {"role": "talking", "model": "qwen 3.8"})),
    ("Jarvis, switch to Quinn 3.8", ("switch_model", {"role": "talking", "model": "Quinn 3.8"})),
    ("switch your brain to deepseek", ("switch_model", {"role": "talking", "model": "deepseek"})),
    ("change the model to gpt oss", ("switch_model", {"role": "talking", "model": "gpt oss"})),
    ("use gemma 4 26b from now on", ("switch_model", {"role": "talking", "model": "gemma 4 26b"})),
    ("switch to gemma 4 for chat", ("switch_model", {"role": "talking", "model": "gemma 4"})),
    ("switch the coding model to devstral", ("switch_model", {"role": "coding", "model": "devstral"})),
    ("use devstral for coding", ("switch_model", {"role": "coding", "model": "devstral"})),
    ("use qwen2.5-coder:14b for coding", ("switch_model", {"role": "coding", "model": "qwen2.5-coder:14b"})),
    ("switch back to the default model", ("switch_model", {"role": "talking", "model": ""})),
    ("use the default model", ("switch_model", {"role": "talking", "model": ""})),
    ("use default for chat", ("switch_model", {"role": "talking", "model": ""})),
    ("what model are you using?", ("current_model", {})),
    ("which model is this", ("current_model", {})),
    ("what’s your brain", ("current_model", {})),
    ("how fast is gemma4:26b?", ("try_model", {"model": "gemma4:26b"})),
    ("test devstral", ("try_model", {"model": "devstral"})),
    ("use gemma3 for pictures", ("use_model", {"purpose": "vision", "model": "gemma3"})),
    ("which models do you use?", ("local_models", {})),
])
def test_switching_is_said_plainly(said, wanted):
    assert system_said(said) == wanted


@pytest.mark.parametrize("said", ["switch to dark mode", "switch to spotify", "switch to queen", "use chrome",
                                  "test my microphone", "switch to the other window"])
def test_other_switches_are_left_alone(said):
    assert system_said(said) is None


@pytest.mark.parametrize("said, tool", [
    ("switch to qwen 3.8", "switch_model"), ("use devstral for coding", "switch_model"),
    ("what model are you using?", "current_model"), ("how fast is gemma4:26b?", "try_model"),
])
async def test_nothing_earlier_takes_the_phrase(said, tool):
    from backend.ai.tools.assist_phrases import assist_said

    found = await assist_said(said, None)
    assert found is not None and found[0] == tool


# -- switching ------------------------------------------------------------------------------------------
async def test_talking_switches_chat_quick_answers_and_reasoning_together(services, settings_store, audit, published):
    result = await switch(services, "talking", "qwen 3.8")
    assert result["model"] == "qwen3.8:27b" and result["before"] == "gemma4:12b"
    assert result["message"] == "Now talking with qwen3.8:27b. Loading it onto the graphics card now."
    assert await settings_store.get("local_routing", {}) == {p: "qwen3.8:27b" for p in ("conversation", "fast", "reasoning")}
    await settle()
    assert services["ollama"].warmed == ["qwen3.8:27b"]
    assert ("models.changed", {"role": "talking", "model": "qwen3.8:27b"}) in published
    assert any(kind == "models.changed" and data.get("loaded") for kind, data in published)
    logged = await audit.recent(event="models.switch")
    assert logged[0]["detail"] == {"role": "talking", "from": "gemma4:12b", "to": "qwen3.8:27b", "automatic": False}

    back = await switch(services, "talking", "")
    assert back["message"].startswith("Back to automatic: talking with gemma4:12b.")
    assert await settings_store.get("local_routing", {}) == {}


async def test_a_model_without_tools_is_named_as_such(services):
    result = await switch(services, "talking", "gemma 3")
    assert "can't use JARVIS's tools" in result["message"]


async def test_coding_switches_the_route_the_specialist_and_self_edit(services, settings_store):
    result = await switch(services, "coding", "devstral")
    assert result["model"] == "devstral-small-2:24b"
    assert result["message"].startswith("Code now goes to devstral-small-2:24b")
    assert (await settings_store.get("local_routing", {}))["coding"] == "devstral-small-2:24b"
    assert (await settings_store.get(specialists.SETTING, {}))["coding"] == "devstral-small-2:24b"
    assert (await settings_store.get("selfedit", {}))["model"] == "devstral-small-2:24b"
    assert services["ollama"].warmed == []                 # code models load when there's code to write

    await switch(services, "coding", "automatic")
    assert "coding" not in (await settings_store.get("local_routing", {}))
    assert "coding" not in (await settings_store.get(specialists.SETTING, {}))
    assert (await settings_store.get("selfedit", {}))["model"] == ""


async def test_only_an_installed_model_one_job_and_a_running_ollama(services):
    with pytest.raises(ValueError, match="Which one: gemma4:12b, gemma4:26b"):
        await switch(services, "talking", "gemma 4")
    with pytest.raises(ValueError, match="chatgpt isn't installed"):
        await switch(services, "talking", "chatgpt")
    with pytest.raises(ValueError, match="Which job"):
        await switch(services, "pictures", "gemma3")
    services["ollama"].running = False
    with pytest.raises(ValueError, match="Ollama isn't answering"):
        await switch(services, "talking", "gemma4:26b")


# -- what the switcher shows ------------------------------------------------------------------------------
async def test_the_view_is_real_measurements(services, db, settings_store):
    for speed in (80.0, 86.0):
        await db.execute("INSERT INTO reply_telemetry (ts, provider, model, output_tokens, tokens_per_sec, ttft_ms)"
                         " VALUES (datetime('now'), 'ollama', 'gemma4:12b', 100, ?, 900)", (speed,))
    await settings_store.set(specialists.SETTING, {"health": "medgemma2:e4b"})
    view = await switcher_view(services)
    assert view["talking"] == "gemma4:12b" and view["coding"] == "gpt-oss:20b" and view["card_gb"] == 12.0
    by = {m["name"]: m for m in view["models"]}
    assert by["gemma4:12b"]["measured"] == {"replies": 2, "tok_s": 83.0, "first_word_s": 0.9}
    assert by["gemma4:12b"]["fits"] and not by["gemma4:26b"]["fits"] and not by["gpt-oss:20b"]["fits"]
    assert by["gemma4:12b"]["loaded"] and by["gemma4:12b"]["jobs"] == ["talking"]
    assert by["gpt-oss:20b"]["jobs"] == ["coding"] and by["gemma3:latest"]["jobs"] == ["pictures"]
    assert by["medgemma2:e4b"]["jobs"] == ["health"] and "medical questions" in by["medgemma2:e4b"]["good_at"]
    assert by["devstral-small-2:24b"]["good_at"][0] == "made for code"
    assert by["gemma4:26b"]["maker"] == "Google" and by["gemma4:26b"]["measured"] is None
    assert view["talking_how"] == view["coding_how"] == "automatic" and view["answering"] == "ollama"


async def test_without_ollama_it_shows_nothing_to_switch(services):
    services["ollama"].running = False
    view = await switcher_view(services)
    assert view["running"] is False and view["models"] == []
    assert await describe(services) == ("Ollama isn't answering, so no local model is running. "
                                        "Start it from the Start menu.")
    assert (await switcher_view({"orchestrator": Orchestrator(None)}))["ollama"] is False


async def test_a_model_set_in_env_says_so(services):
    services["ollama"].overrides_set["coding"] = "qwen2.5:latest"         # JARVIS_OLLAMA_CODING, not a pick
    view = await switcher_view(services)
    assert view["coding"] == "qwen2.5:latest" and view["coding_how"] == "set in .env"
    assert view["talking_how"] == "automatic"


async def test_a_name_set_without_its_tag_still_gets_its_job(services):
    """Found on the live PC: .env said JARVIS_OLLAMA_VISION=gemma3, Ollama lists gemma3:latest."""
    services["ollama"].overrides_set["vision"] = "gemma3"
    jobs = {m["name"]: m["jobs"] for m in (await switcher_view(services))["models"]}
    assert "pictures" in jobs["gemma3:latest"]


async def test_a_cloud_model_answering_first_is_said(services):
    services["orchestrator"].order = ["anthropic", "ollama"]
    assert (await switcher_view(services))["answering"] == "anthropic"


async def test_what_model_are_you_using(services, db):
    await db.execute("INSERT INTO reply_telemetry (ts, provider, model, output_tokens, tokens_per_sec)"
                     " VALUES (datetime('now'), 'ollama', 'gemma4:12b', 100, 83.0)")
    told = await describe(services)
    assert told.startswith("Talking to you: gemma4:12b (Google, about 83 tokens a second here), automatic.\n"
                           "Writing code: gpt-oss:20b (OpenAI), automatic.\nAlso installed: ")
    assert "qwen3.8:27b" in told and "gemma3" not in told.split("Also installed:")[1].split("\n")[0]


# -- trying a model -----------------------------------------------------------------------------------------
async def test_trying_a_model_times_it_and_gives_the_card_back(services, settings_store, published):
    result = await try_model(services, "gemma 4 26b")
    assert result["model"] == "gemma4:26b" and result["tok_s"] == 60.0 and result["load_s"] == 9.5
    assert result["answer"].startswith("Sunlight scatters")
    sent = services["ollama"].http.sent[0][1]
    assert sent["model"] == "gemma4:26b" and sent["think"] is False and sent["messages"][0]["content"] == ms.TRY_QUESTION
    saved = (await settings_store.get(ms.TRIED, {}))["gemma4:26b"]
    assert saved["tok_s"] == 60.0 and saved["load_s"] == 9.5
    await settle()
    assert services["ollama"].unloaded == ["gemma4:26b"] and services["ollama"].warmed == ["gemma4:12b"]
    view = await switcher_view(services)
    assert next(m for m in view["models"] if m["name"] == "gemma4:26b")["tried"]["tok_s"] == 60.0


async def test_trying_gpt_oss_thinks_a_little_and_the_talking_model_stays(services):
    await try_model(services, "gpt oss")
    assert services["ollama"].http.sent[0][1]["think"] == "low"
    await try_model(services, "gemma4:12b")
    await settle()
    assert "gemma4:12b" not in services["ollama"].unloaded
    # Trying the model in use must not shorten how long it's kept: Ollama takes keep_alive from each request.
    assert services["ollama"].http.sent[1][1]["keep_alive"] == -1
    assert services["ollama"].http.sent[0][1]["keep_alive"] == "2m"


async def test_trying_needs_one_installed_model(services):
    with pytest.raises(ValueError, match="Which one"):
        await try_model(services, "qwen")
    with pytest.raises(ValueError, match="isn't installed"):
        await try_model(services, "chatgpt")


# -- the tools ----------------------------------------------------------------------------------------------
@pytest.fixture
def tools(services, permissions, audit, everything_granted):
    from backend.ai.tools import system_extra_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(permissions=permissions, audit=audit, db=services["db"],
                                        settings_store=services["settings_store"],
                                        orchestrator=services["orchestrator"]))
    system_extra_tools.register(registry)
    return registry


async def test_the_tools(tools, settings_store):
    switched = await tools.dispatch("switch_model", {"role": "talking", "model": "qwen 3.8"})
    assert switched.ok and switched.message.startswith("Now talking with qwen3.8:27b.")
    assert switched.data["open_panel"] == "models"
    refused = await tools.dispatch("switch_model", {"role": "talking", "model": "gemma 4"})
    assert not refused.ok and "Which one" in refused.message
    current = await tools.dispatch("current_model", {})
    assert current.ok and current.message.startswith("Talking to you: qwen3.8:27b (Alibaba), you chose it.")
    timed = await tools.dispatch("try_model", {"model": "devstral"})
    assert timed.ok and timed.message.startswith("devstral-small-2:24b: 60 tokens a second, after 9.5s loading it.")


# -- the routes ---------------------------------------------------------------------------------------------
def test_the_routes(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import command_routes
    from backend.api.deps import current_user

    async def fake_view(services):
        return {"running": True, "models": []}

    async def fake_switch(services, role, model):
        if model == "gemma 4":
            raise ValueError("Which one: gemma4:12b, gemma4:26b?")
        return {"message": f"Now talking with {model}.", "role": role, "model": model, "before": ""}

    async def fake_try(services, model):
        if model == "missing":
            raise ValueError("missing isn't installed.")
        return {"model": model, "tok_s": 60.0, "load_s": 9.5, "seconds": 12.0, "answer": "Blue.", "at": ""}

    monkeypatch.setattr(ms, "switcher_view", fake_view)
    monkeypatch.setattr(ms, "switch", fake_switch)
    monkeypatch.setattr(ms, "try_model", fake_try)
    app = FastAPI()
    app.include_router(command_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    assert client.get("/api/models/switcher").json() == {"running": True, "models": []}
    done = client.put("/api/models/switch", json={"role": "talking", "model": "qwen3.8:27b"})
    assert done.status_code == 200 and done.json()["message"] == "Now talking with qwen3.8:27b."
    assert done.json()["switcher"]["running"] is True
    unclear = client.put("/api/models/switch", json={"role": "talking", "model": "gemma 4"})
    assert unclear.status_code == 400 and unclear.json()["detail"].startswith("Which one")
    timed = client.post("/api/models/try", json={"model": "gemma4:26b"})
    assert timed.status_code == 200 and timed.json()["tok_s"] == 60.0
    assert client.post("/api/models/try", json={"model": "missing"}).status_code == 400


def test_saying_its_name_opens_the_screen_and_help_lists_it():
    from backend.ai.tools.ui_tools import which_panel
    from backend.services import help as help_module

    assert which_panel("the model switcher") == "models"
    said = {line.say: line.tool for section in help_module.SECTIONS for line in section.lines}
    assert said["switch to qwen 3.8"] == said["use devstral for coding"] == "switch_model"
    assert said["what model are you using?"] == "current_model" and said["how fast is gemma4:26b?"] == "try_model"
    for phrase, tool in said.items():
        if tool in ("switch_model", "current_model", "try_model"):
            assert system_said(phrase)[0] == tool, phrase
