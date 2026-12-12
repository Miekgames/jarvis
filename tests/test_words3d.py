"""Words in 3D (2.0.3): real letters, standing up, on a plate or on a key ring. No AI in any of it."""
from __future__ import annotations

import collections

import numpy as np
import pytest

from backend.ai.tools import models3d_tools as m3t
from backend.services import models3d as m
from backend.services import shapes3d, words3d
from backend.services.models3d import ModelError, Models3D


def _has(style):
    try:
        return shapes3d.font(style) is not None
    except shapes3d.ShapeError:
        return False


pytestmark = pytest.mark.skipif(not _has("bold"), reason="this computer has no TrueType font to cut letters from")


@pytest.fixture
def shelf(tmp_path):
    return Models3D(tmp_path / "data", ask=None)


def _closed(part):
    _, faces = m.part_mesh(part)
    edges = collections.Counter()
    for a, b, c in faces.tolist():
        edges.update(((a, b), (b, c), (c, a)))
    return all(edges[(y, x)] == n for (x, y), n in edges.items())


@pytest.mark.parametrize("want", [
    words3d.Wanted("LUCKY"), words3d.Wanted("Olivia", "keychain", color="rainbow"), words3d.Wanted("MOM", "keychain", base="red", tag="heart"),
    words3d.Wanted("JB", "keychain", tag="circle"), words3d.Wanted("Leo", "keychain", tag="star"), words3d.Wanted("Dr. Smith", "plate"),
    words3d.Wanted("jiggly i%&8", "standing"), words3d.Wanted("HAPPY BIRTHDAY", "standing", color="rainbow"),
])
def test_words_are_one_printable_piece(want):
    made = m.ground(m.clean_spec(words3d.spec(want)[0]))
    assert m.floating(made) == [] and all(_closed(p) for p in made["parts"])


async def test_a_word_it_cant_write(shelf):
    with pytest.raises(ModelError):
        await shelf.make_words(words3d.Wanted("\U0001F680\U0001F680"))
    assert await shelf.list() == []


@pytest.mark.parametrize("said,want", [
    ("make me the word lucky in gold", words3d.Wanted("LUCKY", color="gold")),
    ("make the word love in red cursive letters", words3d.Wanted("Love", font="script", color="red")),
    ("make me a red heart keychain that says MOM", words3d.Wanted("MOM", "keychain", base="red", tag="heart")),
    ("make me a name plate for Alex in gold on a black base", words3d.Wanted("Alex", "plate", color="gold", base="black")),
    ("make me a keychain with my name on it", words3d.Wanted("Sam", "keychain")),
    ("make me 3D letters that say HELLO WORLD 12 cm tall", words3d.Wanted("HELLO WORLD", cm=12.0, measure="height")),
    ("make me the number 7", words3d.Wanted("7")),
])
def test_what_they_want(said, want):
    assert words3d.wanted(said, "Sam") == want


@pytest.mark.parametrize("said", [
    "make me a word document about dogs", "make the words bigger", "make me a list that says milk", "make my name bigger", "make me the word count",
    "write a letter to my landlord", "make me a note that says hi", "give me the word of the day", "write the word hello in my notes",
    "give me a number between 1 and 10", "give me a name for my dog", "make me a birthday card that says love you", "make me a keychain of a cat",
])
def test_words_that_arent_for_this(said):
    assert words3d.wanted(said, "Sam") is None


async def test_changing_a_word_needs_no_ai(shelf):
    made = await shelf.make_words(words3d.Wanted("LUCKY"))
    happy = await shelf.change(made["id"], "make it say HAPPY")
    assert happy["title"] == "HAPPY" and happy["spec"]["words"]["text"] == "HAPPY" and happy["versions"] == 1
    gold = await shelf.change(made["id"], "make it a gold heart keychain")
    assert gold["spec"]["words"]["kind"] == "keychain" and gold["spec"]["words"]["tag"] == "heart"
    with pytest.raises(ModelError, match="like that already"):
        await shelf.change(made["id"], "make it say HAPPY")
    with pytest.raises(ModelError, match="no AI model here to change"):
        await shelf.change(made["id"], "add a dragon on top")
    await shelf.undo(made["id"])
    big = await shelf.resize(made["id"], 30, "width")
    dad = await shelf.change(made["id"], "make it say DAD")
    assert big["size_cm"][0] == pytest.approx(30, abs=0.1) and dad["size_cm"][0] == pytest.approx(30, abs=0.1)


async def test_a_plate_prints_lying_down(shelf):
    made = await shelf.make_words(words3d.Wanted("MOM", "keychain"))
    data = m.to_stl(made["spec"])
    count = int.from_bytes(data[80:84], "little")
    record = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("spare", "<u2")])
    corners = np.frombuffer(data, record, count, 84)["corners"].reshape(-1, 3)
    x, y, z = corners.max(axis=0) - corners.min(axis=0)                  # z is up for a printer
    assert made["spec"]["flat"] and z < min(x, y) and abs(corners[:, 2].min()) < 0.01


async def test_my_name_comes_from_what_they_told_jarvis(registry, shelf, audit, settings_store, everything_granted):
    registry.context._services.update({"models3d": shelf, "audit": audit, "settings": settings_store})
    m3t.register(registry)
    assert m3t.model_said("make my name in 3D") == ("make_3d_word", {"text": "", "kind": "standing", "my_name": True})
    unknown = await registry.dispatch("make_3d_word", {"text": "", "my_name": True})
    assert not unknown.ok and "name" in unknown.message and await shelf.list() == []
    made = await registry.dispatch("make_3d_word", {"text": "Sam", "kind": "plate", "color": "gold"})
    assert made.ok and (await shelf.list())[0]["title"].startswith("Sam")


async def test_the_panels_form(shelf, audit, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.api import models3d_routes
    from backend.api.deps import current_user

    services = {"models3d": shelf, "audit": audit}
    monkeypatch.setattr(models3d_routes.container, "get", lambda name: services.get(name))
    app = FastAPI()
    app.include_router(models3d_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        made = await client.post("/api/models3d/words", json={"text": " Leo ", "kind": "keychain", "shape": "star", "font": "bold", "color": "blue"})
        assert made.status_code == 200 and made.json()["spec"]["words"]["text"] == "Leo" and made.json()["spec"]["words"]["tag"] == "star"
        said = await client.post("/api/models3d", json={"description": "the word LUCKY in gold"})
        assert said.status_code == 200 and said.json()["title"] == "LUCKY"
        assert (await client.post("/api/models3d/words", json={"text": "x", "kind": "poster"})).status_code == 422
        assert (await client.post("/api/models3d", json={"description": "a keychain with my name on it"})).status_code == 400
