"""Quicker answers with the local model (2.4.1): no model is loaded while the owner waits, and nothing is read for nothing.

No Ollama here: its answers are played back.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from backend.ai import understand as u
from backend.ai.providers.base import ProviderError
from backend.ai.providers.ollama_provider import OllamaProvider
from backend.ai.tools import build_registry

CHAT, OTHER = "qwen2.5:latest", "deepseek-r1:latest"


class _Ollama:
    """An Ollama with a graphics card that holds one model."""

    def __init__(self, resident=(), words=("Hello ", "there.")):
        self.resident, self.words, self.calls, self.sent = list(resident), words, [], 0
        self.missing = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        path, model = request.url.path, OllamaProvider._tagged(body.get("model") or "")
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": m} for m in self.resident]})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": CHAT}, {"name": OTHER}]})
        if path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "tools"]})
        if path == "/api/generate":
            if body.get("keep_alive") == 0:
                self.calls.append(("unload", model))
                self.resident = [m for m in self.resident if m != model]
            else:
                self.calls.append(("load", model))
                self.resident = [model]
            return httpx.Response(200, json={"done": True})
        self.calls.append(("ask", model))
        if self.missing:
            return httpx.Response(404, json={"error": "no such model"})
        self.resident = [model]
        if not body.get("stream"):
            return httpx.Response(200, json={"message": {"content": "".join(self.words)}, "done": True})

        async def lines():
            for word in self.words:
                self.sent += 1
                yield json.dumps({"message": {"content": word}}).encode() + b"\n"
                await asyncio.sleep(0)
            yield json.dumps({"message": {}, "done": True, "eval_count": len(self.words)}).encode() + b"\n"
        return httpx.Response(200, content=lines())


def _provider(server) -> OllamaProvider:
    provider = OllamaProvider("http://ollama.test", default_model="qwen2.5", num_ctx=16384)
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(server), base_url="http://ollama.test")
    return provider


SAID = [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]


# -- the chat model comes back by itself ----------------------------------------------------------------------------------
async def test_after_another_model_the_chat_model_comes_back_before_the_next_message():
    server = _Ollama([OTHER])
    provider, back = _provider(server), []

    async def ready():
        back.append(list(server.resident))
    provider.on_return = ready
    provider.come_back(after=0.01)
    await asyncio.sleep(0.2)
    assert server.calls == [("unload", OTHER), ("load", CHAT)] and back == [[CHAT]]


async def test_nothing_happens_when_it_never_left():
    server = _Ollama([CHAT])
    provider = _provider(server)
    provider.come_back(after=0.01)
    await asyncio.sleep(0.1)
    assert server.calls == []


async def test_the_way_back_waits_until_the_other_model_is_done_with():
    server = _Ollama()
    provider = _provider(server)
    provider.RETURN_AFTER_S = 0.15
    for _ in range(3):                                      # the coder, three steps in a row
        await provider.complete(SAID, model=OTHER)
        await asyncio.sleep(0.05)
    assert ("load", CHAT) not in server.calls
    await asyncio.sleep(0.4)
    assert server.calls[-2:] == [("unload", OTHER), ("load", CHAT)]


async def test_the_chat_model_itself_starts_nothing():
    provider = _provider(_Ollama([CHAT]))
    await provider.complete(SAID, model="qwen2.5")
    assert provider._returning is None


async def test_set_to_let_go_after_every_answer_it_stays_gone():
    server = _Ollama([OTHER])
    provider = _provider(server)
    provider.keep_alive = 0
    provider.come_back(after=0)
    await asyncio.sleep(0.05)
    assert server.calls == []


async def test_the_chat_model_is_waited_for_before_a_command_is_worked_out():
    server = _Ollama([OTHER])
    await _provider(server).chat_model_ready()
    assert server.calls == [("unload", OTHER), ("load", CHAT)]
    server.calls.clear()
    await _provider(server).chat_model_ready()
    assert server.calls == []


# -- an answer is stopped once the rest doesn't matter --------------------------------------------------------------------
async def test_it_stops_at_the_word_that_settles_it():
    words = ['{"', 'tool', '":', ' "', 'none', '",', ' "say": "', *["word "] * 400, '"}']
    server = _Ollama([CHAT], words)
    done = await _provider(server).complete_until(SAID, "", "qwen2.5", 100, 0.0, lambda text: '"none"' in text)
    assert done.text == '{"tool": "none",' and server.sent < 60 and done.usage["output_tokens"] == 6


async def test_when_the_rest_matters_it_is_all_there():
    server = _Ollama([CHAT], ['{"tool": "timer",', ' "say": "5 minutes"}'])
    done = await _provider(server).complete_until(SAID, "", "qwen2.5", 100, 0.0, lambda text: False)
    assert json.loads(done.text) == {"tool": "timer", "say": "5 minutes"}


async def test_what_went_wrong_is_still_said():
    server = _Ollama([CHAT])
    server.missing = True
    with pytest.raises(ProviderError, match="is not pulled"):
        await _provider(server).complete_until(SAID, "", "qwen2.5", 100, 0.0, lambda text: False)


@pytest.fixture(scope="module")
def registry():
    return build_registry({})


@pytest.mark.parametrize("said,tool,nothing", [
    ("who wrote hamlet?", "none", True),
    ("who wrote hamlet?", "", True),
    ("who wrote hamlet?", "ask_specialist", True),
    ("what's a good name for a goldfish?", "make_3d_word", True),
    ("I'm done with my lego page for now", "delete_page", True),
    ("set a timer for 5 minutes", "timer", False),
    ("what does serendipity mean?", "define_word", False),
    ("why does a pendulum swing slower on the Moon?", "ask_specialist", False),
])
async def test_stopping_early_decides_the_same_as_reading_on(registry, said, tool, nothing):
    check = u.settled(registry, said)
    whole = json.dumps({"tool": tool, "say": said})
    so_far = ""
    for letter in whole:
        so_far += letter
        if check(so_far):
            break
    assert (len(so_far) < len(whole)) is nothing
    held_early, held_whole = [], []

    async def early(_prompt, _system):
        return u.closed(so_far)

    async def all_of_it(_prompt, _system):
        return whole
    assert await u.understand(early, registry, said, held=held_early) == \
        await u.understand(all_of_it, registry, said, held=held_whole)
    assert held_early == held_whole, "“why didn't you do that?” still knows"


async def test_the_commands_are_read_ahead_word_for_word(registry):
    """What the model keeps is only of use when the next message starts with exactly the same text."""
    seen = []

    async def ask(prompt, system):
        seen.append((system, prompt))
        return "{}"
    learned = [("what's cooking", "weather")]
    await u.get_ready(ask, registry, learned)
    await u.understand(ask, registry, "what's the capital of peru?", learned=learned)
    (first_system, ahead), (system, real) = seen
    same = next(i for i, (a, b) in enumerate(zip(ahead, real)) if a != b)
    assert first_system == system and ahead[:same].endswith('Someone said: "') and same > 15000


async def test_a_specialist_hands_the_graphics_card_back(registry, monkeypatch):
    from backend.ai import specialists
    from backend.ai.tools import specialist_tools

    asked = []
    provider = SimpleNamespace(host="http://ollama.test", come_back=lambda after=None: asked.append(after),
                               _pinned=lambda: {CHAT}, _tagged=OllamaProvider._tagged)

    async def models():
        return [OTHER, CHAT]
    provider.models = models

    async def answer(*_a, **_k):
        return {"text": "Rayleigh scattering.", "model": OTHER, "seconds": 3, "thought_seconds": 1}
    monkeypatch.setattr(specialists, "ask", answer)
    monkeypatch.setattr(specialists, "installed_for", lambda *_a: ("science", OTHER))
    own = build_registry({"orchestrator": SimpleNamespace(providers={"ollama": provider})})
    assert specialist_tools is not None
    handler = own.get("ask_specialist").handler
    result = await handler(own.context, subject="science", question="why is the sky blue?")
    assert result.ok and asked == [1.0]
