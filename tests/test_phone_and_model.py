"""Why JARVIS "wouldn't do any task": a phone that hung up mid-reply lost the
reply, "scratch pull ups off my workout checklist" deleted the item (or did
nothing), "what’s on my plate?" typed on a phone missed every plain phrase, and
the local model was reloaded (~50 s) whenever the warm-up or another copy of
JARVIS asked for it with a different context size."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.ai.orchestrator import straighten
from backend.ai.providers.base import ProviderError
from backend.ai.providers.ollama_provider import OllamaProvider
from backend.ai.tools.brain_tools import brain_said
from backend.ai.tools.checklist_tools import checklist_said


# -- the phone hanging up ---------------------------------------------------------

class _Orchestrator:
    def __init__(self):
        self.finished = False

    async def chat(self, message, conversation_id=None, purpose="", source="", stream=True):
        yield {"type": "start", "conversation_id": "conv_1"}
        await asyncio.sleep(0.05)                 # the model at work, after the phone has gone
        yield {"type": "delta", "text": "Ticked off pull ups."}
        self.finished = True
        yield {"type": "final", "text": "Ticked off pull ups.", "conversation_id": "conv_1"}


class _Notifications:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        self.made.append({"title": title, "body": body, "action": action})
        return {"id": "ntf_1"}


@pytest.fixture
def chat_route(monkeypatch):
    from backend.api import ai_routes
    from backend.container import container

    services = {"orchestrator": _Orchestrator(), "notifications": _Notifications()}
    monkeypatch.setattr(container, "services", {**container.services, **services})
    return ai_routes, services


async def _finish_turns(ai_routes):
    for _ in range(50):
        if not ai_routes._TURNS:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the turn never finished")


async def test_the_reply_is_kept_when_the_phone_hangs_up(chat_route):
    ai_routes, services = chat_route
    response = await ai_routes.chat(ai_routes.ChatRequest(message="scratch off pull ups"), user={})
    stream = response.body_iterator
    first = await stream.__anext__()              # the phone hears that it started...
    assert '"start"' in first
    await stream.aclose()                         # ...then locks its screen
    await _finish_turns(ai_routes)
    assert services["orchestrator"].finished, "the turn carried on without the phone"
    made = services["notifications"].made
    assert len(made) == 1 and "Ticked off pull ups." in made[0]["body"] and "scratch off pull ups" in made[0]["body"]
    assert made[0]["action"] == {"conversation_id": "conv_1"}


async def test_a_phone_that_stays_gets_the_answer_and_no_notification(chat_route):
    ai_routes, services = chat_route
    response = await ai_routes.chat(ai_routes.ChatRequest(message="scratch off pull ups"), user={})
    chunks = [chunk async for chunk in response.body_iterator]
    await _finish_turns(ai_routes)
    assert any('"final"' in c for c in chunks) and chunks[-1] == "data: [DONE]\n\n"
    assert services["notifications"].made == []


# -- what's said on a phone, and how it's said --------------------------------------

def test_scratching_an_item_off_ticks_it_rather_than_deleting_it():
    assert checklist_said("can you scratch pull ups off of my workout checklist") == (
        "check_off", {"item": "pull ups", "checklist": "workout", "done": True})
    assert checklist_said("scratch off pull ups from my checklist") == (
        "check_off", {"item": "pull ups", "checklist": "", "done": True})
    assert checklist_said("cross squats off my workout list")[0] == "check_off"
    assert checklist_said("scratch pull ups off")[0] == "check_off"
    assert checklist_said("remove bread from my grocery list")[0] == "remove_from_checklist"
    for not_a_list in ("check the weather", "check my email", "knock it off"):
        assert checklist_said(not_a_list) is None, not_a_list


def test_curly_quotes_from_a_phone_still_match():
    assert straighten("what’s on my plate?") == "what's on my plate?"
    assert straighten("“hi”") == '"hi"'
    assert brain_said(straighten("what’s on my plate?")) == ("open_loops", {})


# -- the local model, loaded once -------------------------------------------------

class _Client:
    def __init__(self, fail_with=None):
        self.sent = []
        self.fail_with = fail_with

    async def post(self, path, json=None, timeout=None):
        self.sent.append((path, json))
        if self.fail_with is not None:
            raise self.fail_with
        return httpx.Response(200, json={"message": {"content": "ok"}, "done": True},
                              request=httpx.Request("POST", "http://ollama" + path))

    async def get(self, path, timeout=None):
        return httpx.Response(200, json={"models": [{"name": "qwen2.5:latest"}]},
                              request=httpx.Request("GET", "http://ollama" + path))


async def test_warm_up_and_unload_use_the_chat_context_size():
    provider = OllamaProvider(default_model="qwen2.5", num_ctx=16384)
    provider._client = client = _Client()
    await provider.warm()
    await provider.unload("gemma3:latest")
    await provider.complete([{"role": "user", "content": "hi"}], model="qwen2.5")
    contexts = [(path, (body.get("options") or {}).get("num_ctx")) for path, body in client.sent
                if path in ("/api/chat", "/api/generate")]
    assert contexts == [("/api/chat", 16384), ("/api/generate", 16384), ("/api/chat", 16384)], (
        "a different context size makes Ollama reload the whole model")


async def test_a_thinking_model_is_asked_to_answer_directly():
    class Thinker(_Client):
        async def post(self, path, json=None, timeout=None):
            if path == "/api/show":
                self.sent.append((path, json))
                caps = ["completion", "tools", "thinking"] if json["model"].startswith("qwen3") else ["completion", "tools"]
                return httpx.Response(200, json={"capabilities": caps, "details": {}},
                                      request=httpx.Request("POST", "http://ollama" + path))
            return await super().post(path, json, timeout)

        async def get(self, path, timeout=None):
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}, {"name": "qwen2.5:latest"}]},
                                  request=httpx.Request("GET", "http://ollama" + path))

    provider = OllamaProvider(default_model="qwen3:8b", num_ctx=16384)
    provider._client = client = Thinker()
    await provider.complete([{"role": "user", "content": "hi"}], model="qwen3:8b")
    await provider.complete([{"role": "user", "content": "hi"}], model="qwen2.5")
    chats = [body for path, body in client.sent if path == "/api/chat"]
    assert chats[0].get("think") is False, "qwen3 answers directly instead of thinking first"
    assert "think" not in chats[1], "nothing sent to a model that doesn't think"


async def test_a_model_that_doesnt_answer_isnt_asked_three_more_times():
    provider = OllamaProvider(default_model="qwen2.5", num_ctx=16384)
    provider._client = _Client(fail_with=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderError) as caught:
        await provider.complete([{"role": "user", "content": "hi"}], model="qwen2.5")
    assert caught.value.retryable is False and "didn't answer" in str(caught.value)
