"""Toys in 3D (2.0.3): known by heart, put together from a kit, or changed. No test here asks a real AI."""
from __future__ import annotations

import collections
import json

import pytest

from backend.ai.tools import models3d_tools as m3t
from backend.services import models3d as m
from backend.services import toykits3d, toys3d
from backend.services.models3d import ModelError, Models3D


def _model(*replies):
    """A stand-in for the AI: these replies in turn, with the prompts kept."""
    said, asked = list(replies), []

    async def ask(prompt, system="", **_):
        asked.append({"prompt": prompt, "system": system})
        if not said:
            raise AssertionError("asked more often than expected")
        reply = said.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)
    ask.asked = asked
    return ask


@pytest.fixture
def shelf(tmp_path):
    made = Models3D(tmp_path / "data", ask=None)
    made.folder = lambda: tmp_path / "Documents"
    return made


def _open(spec):
    """Parts with a hole in them: a printer can't fill those."""
    bad = []
    for part in spec["parts"]:
        _, faces = m.part_mesh(part)
        edges = collections.Counter()
        for a, b, c in faces.tolist():
            edges.update(((a, b), (b, c), (c, a)))
        if any(edges[(y, x)] != n for (x, y), n in edges.items()):
            bad.append(part["name"])
    return bad


# ----------------------------------------------------------------------
# every toy here can be built and printed
# ----------------------------------------------------------------------
@pytest.mark.parametrize("key", sorted(toys3d.DESIGNS))
def test_the_designs_are_whole(key):
    spec = m.finished(toys3d.DESIGNS[key])
    assert m.floating(spec) == [] and _open(spec) == []


@pytest.mark.parametrize("title,choices", [(title, choices) for title, _, choices in toys3d.KNOWN])
def test_the_kits_toys_are_whole(title, choices):
    spec = m.finished(toys3d.from_kit(choices, title))
    assert spec["title"] == title and spec["kit"]["kit"] in toykits3d.KITS
    assert m.floating(spec) == [] and _open(spec) == []
    assert len(m.to_stl(spec)) > 1000


@pytest.mark.parametrize("kit", sorted(toykits3d.KITS))
def test_every_option_builds_with_nothing_floating(kit):
    for key, allowed in toykits3d.KITS[kit][2].items():
        if allowed is False:
            tries = [True]
        elif key == "words":
            tries = ["LEO"]
        elif allowed == "":
            tries = ["teal", "#123456", "no such colour"]
        else:
            tries = [[x] for x in allowed] if isinstance(allowed, list) else allowed
        for value in tries:
            spec = m.finished(toys3d.from_kit({"kit": kit, key: value}, "Try"))
            assert m.floating(spec) == [], f"{key} = {value}"


def test_a_kit_ignores_what_it_doesnt_know():
    assert toykits3d.clean({"kit": "ANIMAL", "horns": "seven", "hat": "Crown", "extras": "bat wings", "nonsense": 4,
                            "colours": {"Main_color": "Blue"}}) == {
        **toykits3d.clean({"kit": "animal"}), "hat": "crown", "extras": ["bat wings"], "main": "blue"}
    with pytest.raises(KeyError):
        toykits3d.clean({"kit": "spaceship"})


# ----------------------------------------------------------------------
# by heart: no AI at all
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said,title", [
    ("a toy dinosaur", "Toy dinosaur"), ("toy T-Rex", "Toy dinosaur"), ("dragon", "Dragon"), ("a blue dragon", "Blue dragon"),
    ("a red toy race car for my nephew", "Red race car"), ("an action figure of a knight", "Knight"), ("a teddy bear", "Teddy bear"),
    ("a chess king", "Chess king"), ("king", "King"), ("cats", "Cat"), ("a castle", "Toy castle"), ("a phone stand", "Phone stand"),
])
def test_known_by_heart(said, title):
    assert toys3d.ready_made(said)["title"] == title


@pytest.mark.parametrize("said", ["a dragon with a crown", "a robot dog", "a table", "a dog house", "a cat tower", "a spotty cat", "two cats",
                                  "a knight riding a horse", "a fish tank", "a car garage", "", "a toy"])
def test_not_known_by_heart(said):
    assert toys3d.ready_made(said) is None


@pytest.mark.parametrize("said,title", [
    ("a dinosaur with sunglasses", "Toy dinosaur with sunglasses"), ("cat in a top hat", "Cat with a top hat"),
    ("a duck with a top hat and glasses", "Toy duck with a top hat and glasses"), ("lion with a crown for my son", "Lion with a crown"),
    ("a car with sunglasses", None), ("a wizard with a purple robe", None), ("a cat with a top hat on a boat", None), ("a cat", None),
])
def test_dressed_up(said, title):
    made = toys3d.dressed(said)
    assert (made and made["title"]) == title
    if made:
        assert m.floating(m.finished(made)) == []


async def test_a_known_toy_needs_no_ai(shelf):
    made = await shelf.make("a blue dragon")
    assert made["title"] == "Blue dragon" and made["how"] == "by heart" and made["floating"] == []
    assert made["spec"]["kit"]["main"] == "blue"
    red = await shelf.change(made["id"], "make it red")
    assert red["title"] == "Red dragon" and red["spec"]["kit"]["main"] == "red" and red["versions"] == 1
    with pytest.raises(ModelError, match="like that already"):
        await shelf.change(made["id"], "make the dragon red")
    with pytest.raises(ModelError, match="no AI model here to change"):
        await shelf.change(made["id"], "make the wings red")
    assert (await shelf.undo(made["id"]))["title"] == "Blue dragon"


# ----------------------------------------------------------------------
# the AI picks, the kit builds
# ----------------------------------------------------------------------
async def test_the_ai_only_picks(shelf):
    shelf.ask = _model({"kit": "animal", "title": "Royal Dragon", "main": "purple", "hat": "crown", "missing": "a treasure pile"})
    made = await shelf.make("a purple dragon with a crown, guarding treasure")
    assert made["title"] == "Royal Dragon" and made["how"] == "kit" and made["note"] == "I couldn't show a treasure pile."
    kit = made["spec"]["kit"]
    assert (kit["main"], kit["hat"], kit["horns"]) == ("purple", "crown", "dragon")      # the horns are our dragon's
    assert "Our usual dragon" in shelf.ask.asked[0]["prompt"] and "missing" not in made["spec"]


async def test_no_kit_fits_so_the_ai_designs_it(shelf):
    cup = {"title": "Volcano", "parts": [{"name": "hill", "shape": "cone", "size": [10, 8, 10], "at": [0, 4, 0], "color": "brown"}]}
    shelf.ask = _model({"kit": "none"}, cup)
    made = await shelf.make("a volcano")
    assert made["title"] == "Volcano" and made["how"] == "designed" and "kit" not in made["spec"]
    shelf.ask = _model("not json at all", cup)
    assert (await shelf.make("a volcano"))["how"] == "designed"
    shelf.ask = _model(RuntimeError("Ollama is off"))
    with pytest.raises(ModelError, match="No AI model could design it"):
        await shelf.make("a volcano")


async def test_changing_a_kit_toy_keeps_its_size_and_the_rest(shelf):
    made = await shelf.make("a cat")
    big = await shelf.resize(made["id"], 40)
    shelf.ask = _model({**made["spec"]["kit"], "hat": "party hat", "title": "Cat"})
    hat = await shelf.change(made["id"], "give it a party hat")
    assert hat["spec"]["kit"]["hat"] == "party hat" and hat["spec"]["kit"]["tail"] == made["spec"]["kit"]["tail"]
    assert hat["size_cm"][2] == pytest.approx(big["size_cm"][2], rel=0.03)           # still 40 cm long
    # The kit can't do a table, so the AI changes the parts; a kit's choices would no longer be true.
    shelf.ask = _model({"kit": "none"}, {"add": [{"name": "table", "shape": "box", "size": [60, 4, 60], "at": [0, 2, 0], "color": "brown"}]})
    table = await shelf.change(made["id"], "stand it on a table")
    assert table["parts"] == hat["parts"] + 1 and "kit" not in table["spec"]


async def test_small_changes_from_the_ai(shelf):
    spec = m.finished(toys3d.DESIGNS["robot"])
    names = [p["name"] for p in spec["parts"]]
    out = m.edited(spec, {"change": [{"name": "Head", "color": "red"}], "remove": [names[-1]]})
    assert len(out["parts"]) < len(spec["parts"]) and next(p for p in out["parts"] if p["name"] == "head")["color"] != spec["parts"][0]["color"]
    for bad in ({}, {"change": [{"name": "no such part", "color": "red"}]}, {"change": ["head"]}, {"remove": ["nothing"]}):
        with pytest.raises(ModelError):
            m.edited(spec, bad)


# ----------------------------------------------------------------------
# keychains, and asking for nothing in particular
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said", ["a cat keychain", "keychain of a cat", "a cat-shaped keychain"])
async def test_a_toy_on_a_key_ring(shelf, said):
    made = await shelf.make(said)
    assert made["title"] == "Cat keychain" and max(made["size_cm"]) < 6 and made["spec"]["parts"][-1]["name"] == "key ring"
    assert m.floating(made["spec"]) == []


@pytest.mark.parametrize("said", ["a toy", "a keychain for my mom", "a gold keychain", "something", "cool toys"])
async def test_it_asks_what(shelf, said):
    with pytest.raises(ModelError, match="Say something like"):
        await shelf.make(said)
    assert await shelf.list() == []


# ----------------------------------------------------------------------
# saying it
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said,description", [
    ("make me a toy dinosaur", "toy dinosaur"), ("make me an action figure of a knight", "action figure of a knight"),
    ("make my son a toy train", "toy train"), ("make me a keychain of a cat", "keychain of a cat"),
])
async def test_asking_for_a_toy(said, description):
    assert m3t.model_said(said) == ("make_3d_model", {"description": description})


@pytest.mark.parametrize("said", ["make me a toy story quiz", "make me a list of toys", "make me a page to track toys", "make me a drawing of a toy car",
                                  "make me a sandwich", "how do i 3d print a car", "write me a story about a toy", "make me a toy store website"])
async def test_not_asking_for_a_toy(said):
    assert m3t.model_said(said) is None


async def test_the_tool_says_what_it_made(registry, shelf, audit, everything_granted):
    registry.context._services.update({"models3d": shelf, "audit": audit})
    m3t.register(registry)
    made = await registry.dispatch("make_3d_model", {"description": "toy dragon"})
    assert made.ok and "Made “Dragon”" in made.message and "AI" not in made.message
    vague = await registry.dispatch("make_3d_model", {"description": "toy"})
    assert not vague.ok and "What should it be?" in vague.message
