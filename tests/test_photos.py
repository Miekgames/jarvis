"""Photos both ways: the owner sends one and asks; JARVIS shows or sends one."""
from __future__ import annotations

import json

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from backend.ai.tools.photo_tools import photo_said
from backend.services.photos import PhotoShelf, image_kind


def _png(path: Path, colour=(200, 40, 40)) -> Path:
    Image.new("RGB", (120, 80), colour).save(path)
    return path


async def test_uploads_are_checked_and_kept_by_id(db, tmp_path):
    shelf = PhotoShelf(db, tmp_path)
    data = _png(tmp_path / "x.png").read_bytes()
    assert image_kind(data) == ".png" and image_kind(b"%PDF-1.4") is None
    photo = await shelf.save_upload(data, "../../evil name.png", "upload", "conv_1")
    path = await shelf.path_of(photo["id"])
    assert path.parent == tmp_path / "photos" and path.suffix == ".png" and ".." not in path.name
    with pytest.raises(ValueError):
        await shelf.save_upload(b"#!/bin/sh\necho hi", "script.png")        # not really a picture
    with pytest.raises(ValueError):
        await shelf.add(tmp_path / "notes.txt")
    assert (await shelf.latest_from_owner("conv_1"))["id"] == photo["id"]
    assert await shelf.path_of("pho_made_up") is None


async def test_a_sent_photo_is_looked_at_and_followed_up(registry, db, tmp_path):
    from backend.ai.tools import photo_tools

    shelf = PhotoShelf(db, tmp_path)
    photo = await shelf.save_upload(_png(tmp_path / "plant.png", (30, 160, 40)).read_bytes(), "plant.png",
                                    "upload", "conv_1")
    asked = []

    class Vision:
        async def describe_locally(self, prompt, path=None, **kw):
            asked.append((prompt, Path(path)))
            return "A green leafy plant in a pot."

    photo_tools.register(registry)
    registry.context._services.update(photos=shelf, vision=Vision())
    result = await registry.dispatch("look_at_photo", {"question": "what plant is this?"}, conversation_id="conv_1")
    assert result.ok and result.message == "A green leafy plant in a pot."
    assert "what plant is this?" in asked[0][0] and asked[0][1] == await shelf.path_of(photo["id"])
    nothing = await registry.dispatch("look_at_photo", {"question": "and this?"}, conversation_id="conv_other")
    assert not nothing.ok and "Send me one first" in nothing.message


async def test_a_screenshot_comes_back_as_a_photo(registry, permissions, db, tmp_path, monkeypatch):
    from backend.ai.tools import photo_tools
    from backend.systemmon import control

    def fake_screenshot(folder):
        folder.mkdir(parents=True, exist_ok=True)
        return {"ok": True, "path": str(_png(folder / "screen.png"))}

    monkeypatch.setattr(control, "screenshot", fake_screenshot)
    shelf = PhotoShelf(db, tmp_path)
    photo_tools.register(registry)
    await permissions.set("system.screenshot", True)
    registry.context._services.update(photos=shelf, settings=SimpleNamespace(DATA_DIR=tmp_path))
    result = await registry.dispatch("send_screenshot", {}, conversation_id="conv_1")
    assert result.ok and result.meta["photos"][0]["id"].startswith("pho_")
    assert (await shelf.path_of(result.meta["photos"][0]["id"])).name == "screen.png"


def test_photo_phrases():
    assert photo_said("send me a screenshot") == ("send_screenshot", {"to_discord": False})
    assert photo_said("send me a screenshot on Discord") == ("send_screenshot", {"to_discord": True})
    assert photo_said("show me your browser") == ("show_browser_page", {"to_discord": False})
    assert photo_said("send me the photo of my dog on the beach") == (
        "send_photo", {"description": "my dog on the beach", "to_discord": False})
    assert photo_said("look at the photo again: what colour is the car")[0] == "look_at_photo"
    assert photo_said("take a screenshot") is None, "the existing screenshot tool keeps that"


async def test_the_timeline_brings_photos_back(db):
    from backend.ai.orchestrator import Orchestrator

    orchestrator = Orchestrator.__new__(Orchestrator)
    orchestrator.db = db
    await db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES ('c1', 't', '2026-11-28', '2026-11-28')")
    await db.execute("INSERT INTO messages (id, conversation_id, role, text, blocks, created_at) VALUES "
                     "('m1', 'c1', 'user', '📷 what is this?', ?, '2026-11-28T10:00:00')",
                     ('[{"type": "text", "text": "x"}, {"type": "photos", "photos": [{"id": "pho_1"}]}]',))
    page = await orchestrator.timeline(limit=5)
    assert page["messages"][0]["photos"] == [{"id": "pho_1"}]


async def test_background_models_make_room_instead_of_hanging():
    """With the chat model pinned, a vision request used to wait forever for room."""
    from backend.ai.providers.ollama_provider import OllamaProvider

    provider = OllamaProvider(default_model="qwen2.5", routing={"conversation": "qwen2.5"})
    resident = ["qwen2.5:latest"]
    unloaded = []

    async def loaded():
        return [{"model": name} for name in resident]

    async def unload(name):
        unloaded.append(name)
        resident.remove(name)
        return True

    loads = []

    async def load(name):                     # never the real Ollama on this PC
        loads.append(name)
        resident.append(provider._tagged(name))
        return True

    provider.loaded = loaded
    provider.unload = unload
    provider._load = load
    assert provider._keep_alive_for("qwen2.5") == provider.keep_alive          # the chat model stays
    assert provider._keep_alive_for("gemma3:latest") == "2m"                    # the others let go
    await provider._make_room("qwen2.5:latest")
    assert unloaded == [], "already loaded: nothing to do"
    await provider._make_room("gemma3:latest")
    assert unloaded == ["qwen2.5:latest"], "the chat model steps aside for the vision model"
    assert loads == ["gemma3:latest"], "and the vision model is loaded on its own time, not the answer's"


async def test_loading_after_a_swap_has_its_own_time_allowance():
    import httpx

    from backend.ai.providers.ollama_provider import OllamaProvider

    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.extensions.get("timeout", {}).get("read"), request.content))
        return httpx.Response(200, json={})

    provider = OllamaProvider(default_model="qwen2.5", routing={"conversation": "qwen2.5"})
    provider.num_ctx = 8192
    provider._client = httpx.AsyncClient(base_url="http://ollama.test", transport=httpx.MockTransport(answer))
    assert await provider._load("qwen2.5-coder:14b") is True
    path, read_timeout, body = seen[0]
    assert path == "/api/generate" and read_timeout == provider.LOAD_TIMEOUT_S == 600.0
    sent = json.loads(body)
    assert sent == {"model": "qwen2.5-coder:14b", "keep_alive": "2m", "options": {"num_ctx": 8192}}   # no prompt
    await provider._client.aclose()
