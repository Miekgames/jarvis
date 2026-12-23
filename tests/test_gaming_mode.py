"""Gaming mode gives the graphics card to the game (3.0, the owner's list 21).

A pretend Ollama: nothing here touches the real one, its models or its settings."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx

from backend.ai.providers.ollama_provider import OllamaProvider
from backend.services import gaming_mode
from backend.services.gaming_mode import GamingMode


class _Ollama:
    """Two models loaded; records every request."""

    def __init__(self):
        self.loaded = {"qwen2.5:latest": 4_400_000_000, "llava:latest": 1_700_000_000}
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}") if request.content else {}
        self.requests.append((request.url.path, body))
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": n, "size_vram": v, "size": v}
                                                        for n, v in self.loaded.items()]})
        if request.url.path == "/api/generate":
            if body.get("keep_alive") == 0:
                self.loaded.pop(body["model"] if ":" in body["model"] else body["model"] + ":latest", None)
            else:
                self.loaded[body["model"] if ":" in body["model"] else body["model"] + ":latest"] = 4_400_000_000
            return httpx.Response(200, json={"done": True})
        return httpx.Response(200, json={})


def _provider(server) -> OllamaProvider:
    provider = OllamaProvider("http://ollama.test", default_model="qwen2.5", num_ctx=16384)
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(server), base_url="http://ollama.test")
    return provider


async def test_stepping_aside_lets_go_of_every_model_and_says_how_much():
    server = _Ollama()
    provider = _provider(server)
    result = await provider.step_aside()
    assert provider.stepped_aside is True
    assert sorted(result["let_go"]) == ["llava:latest", "qwen2.5:latest"]
    assert result["freed_gb"] == 6.1
    assert server.loaded == {}
    # With the same context size it was loaded with, so Ollama doesn't reload it just to unload it.
    unloads = [b for p, b in server.requests if p == "/api/generate"]
    assert all(b["keep_alive"] == 0 and b["options"]["num_ctx"] == 16384 for b in unloads)


async def test_during_the_game_nothing_is_kept_loaded_and_nothing_comes_back_by_itself():
    provider = _provider(_Ollama())
    assert provider._keep_alive_for("qwen2.5") == provider.keep_alive          # normally the chat model stays
    await provider.step_aside()
    assert provider._keep_alive_for("qwen2.5") == provider.BACKGROUND_KEEP_ALIVE
    provider.come_back(after=0.0)
    assert provider._returning is None                                         # not brought back mid-game


async def test_after_the_game_the_chat_model_loads_again():
    server = _Ollama()
    provider = _provider(server)
    await provider.step_aside()
    provider.step_back_in()
    assert provider.stepped_aside is False
    await asyncio.wait_for(provider._returning, timeout=5)
    assert "qwen2.5:latest" in server.loaded
    loads = [b for p, b in server.requests if p == "/api/generate" and b.get("keep_alive") != 0]
    assert loads and loads[-1]["keep_alive"] == provider.keep_alive           # pinned again, as before


class _Store:
    def __init__(self, gaming=None):
        self.kept = {"gaming": gaming or {}}

    async def get(self, key, default=None):
        return self.kept.get(key, default)


class _Provider:
    def __init__(self):
        self.stepped_aside = False
        self.asides = 0
        self.back = 0

    async def step_aside(self):
        self.asides += 1
        self.stepped_aside = True
        return {"let_go": ["qwen2.5:latest"], "freed_gb": 4.4}

    def step_back_in(self):
        self.back += 1
        self.stepped_aside = False


def _services(provider, gaming=None):
    return {"orchestrator": SimpleNamespace(providers={"ollama": provider}), "settings_store": _Store(gaming)}


async def test_mode_changes_free_the_card_and_take_it_back():
    provider = _Provider()
    mode = GamingMode(_services(provider))
    await mode.on_mode(SimpleNamespace(data={"mode": "gaming", "previous": "normal"}))
    await mode.on_mode(SimpleNamespace(data={"mode": "gaming", "previous": "gaming"}))   # said twice: once
    assert provider.asides == 1 and mode.on
    assert "4.4 GB" in gaming_mode.line(mode.last)
    await mode.on_mode(SimpleNamespace(data={"mode": "focus", "previous": "gaming"}))
    assert provider.back == 1 and not mode.on
    await mode.on_mode(SimpleNamespace(data={"mode": "work", "previous": "focus"}))       # nothing to give back
    assert provider.back == 1


async def test_switched_off_in_settings_the_card_is_left_alone_and_it_says_why():
    provider = _Provider()
    mode = GamingMode(_services(provider, {"free_gpu": False}))
    result = await mode.begin()
    assert provider.asides == 0 and result["freed"] is False
    assert "off in Settings" in gaming_mode.line(result)


async def test_with_no_local_ai_it_says_so_instead_of_claiming_it_freed_anything():
    mode = GamingMode({"orchestrator": SimpleNamespace(providers={}), "settings_store": _Store()})
    result = await mode.begin()
    assert result["freed"] is False and "no local AI" in gaming_mode.line(result)


async def test_saying_gaming_mode_reports_the_graphics_card():
    from backend.ai.tools import work_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    provider = _Provider()
    services = _services(provider)
    record = {"key": "gaming", "name": "Gaming", "config": {"description": "Low visual overhead, high-priority alerts only."}}

    async def activate(key):
        return record

    async def listed():
        return [record]

    services["modes"] = SimpleNamespace(activate=activate, list=listed)
    services["gaming_mode"] = GamingMode(services)
    registry = ToolRegistry(ToolContext(**services))
    work_tools.register(registry)
    result = await registry.get("set_mode").handler(registry.context, mode="gaming")
    assert result.ok, result
    assert "Gaming mode active" in result.message and "4.4 GB" in result.message
    assert provider.asides == 1
