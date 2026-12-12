"""A model chosen for a kind of work (or named in .env) that has since been removed isn't asked for."""
import pytest

from backend.ai.providers.ollama_provider import OllamaProvider


def catalogue(*names):
    return {name: {"capabilities": ["completion", "tools"], "parameters": 12.0, "size": 9e9} for name in names}


@pytest.mark.asyncio
async def test_a_removed_model_falls_back_to_one_that_is_there(monkeypatch):
    provider = OllamaProvider("http://x", "m", routing={"coding": "old-coder:14b"})
    installed = catalogue("gpt-oss:20b", "gemma4:12b")
    refreshes = []

    async def capabilities(refresh=False):
        refreshes.append(refresh)
        return installed
    monkeypatch.setattr(provider, "capabilities", capabilities)
    picked = await provider.resolve_for("coding")
    assert picked in installed
    assert refreshes.count(True) == 1
    await provider.resolve_for("coding")
    assert refreshes.count(True) == 1                     # looked once, not on every call
    provider.set_override("coding", "gpt-oss:20b")
    assert await provider.resolve_for("coding") == "gpt-oss:20b"


@pytest.mark.asyncio
async def test_an_installed_choice_is_used_as_is(monkeypatch):
    provider = OllamaProvider("http://x", "m", routing={"coding": "gpt-oss"})

    async def capabilities(refresh=False):
        return catalogue("gpt-oss:latest")
    monkeypatch.setattr(provider, "capabilities", capabilities)
    assert await provider.resolve_for("coding") == "gpt-oss"


@pytest.mark.asyncio
async def test_when_ollama_cant_say_the_choice_stands(monkeypatch):
    provider = OllamaProvider("http://x", "m", routing={"coding": "old-coder:14b"})

    async def capabilities(refresh=False):
        return {}
    monkeypatch.setattr(provider, "capabilities", capabilities)
    assert await provider.resolve_for("coding") == "old-coder:14b"
