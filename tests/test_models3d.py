"""3D models (2.0.2): shapes, checking a design, designing with the model, the files, the shelf,
the tools and phrases, the panel's API, and the viewer's GLB reader (compiled and run under node)."""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from backend.ai.tools import models3d_tools as m3t
from backend.ai.tools.assist_phrases import assist_said
from backend.services import models3d as m
from backend.services.models3d import ModelError, Models3D

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

TABLE = {"title": "Table", "parts": [
    {"name": "top", "shape": "box", "size": [80, 4, 50], "at": [0, 72, 0], "color": "#8b5a2b"},
    {"name": "leg 1", "shape": "cylinder", "size": [5, 70, 5], "at": [-35, 35, -20], "color": "brown"},
    {"name": "leg 2", "shape": "cylinder", "size": [5, 70, 5], "at": [35, 35, -20], "color": "brown"},
    {"name": "leg 3", "shape": "cylinder", "size": [5, 70, 5], "at": [-35, 35, 20], "color": "brown"},
    {"name": "leg 4", "shape": "cylinder", "size": [5, 70, 5], "at": [35, 35, 20], "color": "brown"},
]}
ROCKET = {"title": "Rocket", "parts": [
    {"name": "body", "shape": "cylinder", "size": [10, 40, 10], "at": [0, 30, 0], "color": "#dddddd"},
    {"name": "nose", "shape": "cone", "size": [10, 12, 10], "at": [0, 56, 0], "color": "red"},
    {"name": "fin", "shape": "wedge", "size": [6, 10, 1], "at": [7, 12, 0], "color": "red"},
    {"name": "flame", "shape": "cone", "axis": "-y", "size": [6, 8, 6], "at": [0, 6, 0], "color": "orange"},
]}


def _model(*replies):
    """A stand-in for the AI: gives back these replies in turn and keeps the prompts."""
    said, asked = list(replies), []

    async def ask(prompt, system="", purpose="", temperature=None, max_tokens=None, **_):
        asked.append({"prompt": prompt, "system": system, "purpose": purpose})
        if not said:
            raise AssertionError("asked more often than expected")
        reply = said.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    return SimpleNamespace(ask=ask, asked=asked)


class Asker:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


# ----------------------------------------------------------------------
# shapes
# ----------------------------------------------------------------------
def _closed_and_outward(vertices, faces):
    edges = Counter()
    for a, b, c in faces:
        for edge in ((a, b), (b, c), (c, a)):
            edges[edge] += 1
    closed = all(count == 1 and edges[(b, a)] == 1 for (a, b), count in edges.items())
    tri = vertices[faces]
    volume = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6
    return closed, volume


@pytest.mark.parametrize("shape", m.SHAPES)
def test_every_shape_is_closed_outward_and_fills_its_box(shape):
    vertices, faces = m.unit_shape(shape)
    closed, volume = _closed_and_outward(vertices, faces)
    assert closed, "every edge is shared by exactly two triangles, wound the same way"
    assert volume > 0.2, "triangles face outward (positive volume)"
    assert np.allclose(vertices.min(axis=0), -0.5) and np.allclose(vertices.max(axis=0), 0.5)


def test_volumes_are_what_the_shapes_are():
    volume = {s: _closed_and_outward(*m.unit_shape(s))[1] for s in ("box", "wedge", "pyramid", "cylinder", "cone")}
    assert volume["box"] == pytest.approx(1)
    assert volume["wedge"] == pytest.approx(0.5)
    assert volume["pyramid"] == pytest.approx(1 / 3)
    assert volume["cylinder"] == pytest.approx(np.pi / 4, rel=0.01)
    assert volume["cone"] == pytest.approx(np.pi / 12, rel=0.01)


@pytest.mark.parametrize("axis,tip", [("y", [0, 10, 0]), ("-y", [0, -10, 0]), ("x", [5, 0, 0]), ("-x", [-5, 0, 0]),
                                      ("z", [0, 0, 15]), ("-z", [0, 0, -15])])
def test_a_cone_points_along_its_axis_and_keeps_its_size(axis, tip):
    part = m.clean_spec({"parts": [{"shape": "cone", "size": [10, 20, 30], "axis": axis}]})["parts"][0]
    vertices, faces = m.part_mesh(part)
    assert np.allclose(vertices.max(axis=0) - vertices.min(axis=0), [10, 20, 30])
    away = -vertices.mean(axis=0)
    away /= np.linalg.norm(away)
    assert np.allclose(vertices[np.argmax(vertices @ away)], tip)
    assert _closed_and_outward(vertices, faces)[1] > 0, "still outward after turning"


# ----------------------------------------------------------------------
# checking a design
# ----------------------------------------------------------------------
def test_a_design_is_tidied():
    spec = m.clean_spec({"title": "  A\n  rocket ", "parts": [
        {"type": "Ball", "dimensions": 4, "position": {"x": 1, "y": 2, "z": 3}, "colour": "#F00"},
        {"shape": "tube", "size": [1, 2, 3], "rotation": [370, -90, 0], "color": "teal", "top": 3},
        {"shape": "ring", "size": [600, 0, 1], "hole": 0.01, "axis": "+x", "color": "nonsense"},
        {"shape": "box", "size": [1, 1, 1], "axis": "z", "name": "   "},
    ]})
    assert spec["title"] == "A rocket"
    ball, tube, ring, box = spec["parts"]
    assert (ball["shape"], ball["size"], ball["at"], ball["color"]) == ("sphere", [4, 4, 4], [1, 2, 3], "#ff0000")
    assert (tube["shape"], tube["turn"], tube["color"], tube["top"]) == ("cylinder", [10, 270, 0], "#2a9d8f", 1.0)
    assert ring["shape"] == "torus" and ring["size"] == [m.SIZE_MAX, m.SIZE_MIN, 1] and ring["hole"] == 0.05
    assert ring["axis"] == "x" and ring["color"] == m.DEFAULT_COLOUR
    assert "axis" not in box and box["name"] == "part 4"     # a box has no axis to point


@pytest.mark.parametrize("raw,problem", [
    (["not", "a", "model"], "isn't a model"),
    ({"parts": []}, "no parts"),
    ({"parts": [{"shape": "teapot", "size": 1}]}, "teapot"),
    ({"parts": [{"shape": "box", "size": "big"}]}, "three numbers"),
    ({"parts": [{"shape": "box", "size": [1, "x", 1]}]}, "isn't a number"),
    ({"parts": [{"shape": "box", "size": [1, float("nan"), 1]}]}, "isn't a number"),
    ({"parts": [{"shape": "box", "size": 1, "at": [0, 5000, 0]}]}, "away"),
    ({"parts": [{"shape": "cone", "size": 1, "axis": "w"}]}, "axes"),
    ({"parts": [{"shape": "box", "size": 1}] * (m.MAX_PARTS + 1)}, f"at most {m.MAX_PARTS}"),
])
def test_bad_designs_say_why(raw, problem):
    with pytest.raises(ModelError, match=problem):
        m.clean_spec(raw)


def test_it_stands_on_the_ground_in_the_middle():
    spec = m.ground(m.clean_spec({"parts": [{"shape": "box", "size": [2, 2, 2], "at": [10, -5, 3]},
                                            {"shape": "box", "size": [2, 4, 2], "at": [12, -4, 3]}]}))
    low = np.min([m.part_mesh(p)[0].min(axis=0) for p in spec["parts"]], axis=0)
    high = np.max([m.part_mesh(p)[0].max(axis=0) for p in spec["parts"]], axis=0)
    assert low[1] == pytest.approx(0)
    assert (low[0] + high[0]) / 2 == pytest.approx(0) and (low[2] + high[2]) / 2 == pytest.approx(0)
    assert m.dimensions(spec) == [4.0, 4.0, 2.0]


def test_floating_parts_are_found():
    spec = m.ground(m.clean_spec(TABLE))
    assert m.floating(spec) == []
    spec["parts"].append({"name": "lamp", "shape": "sphere", "size": [5, 5, 5], "at": [0, 150, 0], "turn": [0, 0, 0],
                          "color": "#ffffff"})
    assert m.floating(spec) == ["lamp"]


def test_a_whole_turned_design_is_turned_back_together():
    # Every part laid down by the same turn, but placed as if standing: the places get the turn too.
    sword = m.clean_spec({"parts": [
        {"name": "blade", "shape": "box", "size": [4, 60, 1], "at": [0, 40, 0], "turn": [90, 0, 0]},
        {"name": "guard", "shape": "box", "size": [16, 2, 3], "at": [0, 9, 0], "turn": [90, 0, 0]},
        {"name": "grip", "shape": "cylinder", "size": [3, 8, 3], "at": [0, 4, 0], "turn": [90, 0, 0]}]})
    laid = m.ground(json.loads(json.dumps(sword)))
    assert m.floating(laid)
    whole = m.turned_whole(laid)
    assert whole is not None and m.floating(whole) == []
    assert m.turned_whole(m.ground(m.clean_spec(TABLE))) is None      # no turn: nothing to do


# ----------------------------------------------------------------------
# designing with the AI
# ----------------------------------------------------------------------
def test_the_reply_can_be_fenced_chatty_or_trailing_commas():
    assert m.parse_design("Sure!\n```json\n" + json.dumps(TABLE) + "\n```")["title"] == "Table"
    assert m.parse_design('{"title": "T", "parts": [{"shape": "box", "size": 1},],}')["parts"][0]["shape"] == "box"
    with pytest.raises(ModelError, match="without a model"):
        m.parse_design("I can't do that.")
    with pytest.raises(ModelError, match="garbled"):
        m.parse_design("{ this is not json }")


async def test_designing_asks_again_when_the_reply_cant_be_used():
    ai = _model("no idea", json.dumps(TABLE))
    spec, loose = await m.design(ai.ask, "a table")
    assert spec["title"] == "Table" and loose == []
    assert "a table" in ai.asked[0]["prompt"] and "couldn't be used" in ai.asked[1]["prompt"]
    assert ai.asked[0]["system"] == m.DESIGN_SYSTEM


async def test_designing_fixes_floating_parts_once():
    loose = json.loads(json.dumps(TABLE))
    loose["parts"].append({"name": "lamp", "shape": "sphere", "size": 5, "at": [0, 150, 0]})
    fixed = json.loads(json.dumps(TABLE))
    fixed["parts"].append({"name": "lamp", "shape": "sphere", "size": 5, "at": [0, 76, 0]})
    ai = _model(json.dumps(loose), json.dumps(fixed))
    spec, left = await m.design(ai.ask, "a table with a lamp")
    assert left == [] and len(spec["parts"]) == 6
    assert "lamp" in ai.asked[1]["prompt"] and ai.asked[1]["system"] == m.CHANGE_SYSTEM

    ai = _model(json.dumps(loose), "no")          # the fix didn't come: keep the first, and say what floats
    spec, left = await m.design(ai.ask, "a table with a lamp")
    assert left == ["lamp"]


async def test_no_ai_says_so_and_nothing_else():
    ai = _model(RuntimeError("connection refused"))
    with pytest.raises(ModelError, match="No AI model could design it"):
        await m.design(ai.ask, "a rocket")
    with pytest.raises(ModelError, match="couldn't design"):
        await m.design(_model("no", "still no").ask, "a rocket")
    with pytest.raises(ModelError, match="Say what to make"):
        await m.design(_model().ask, " ")


async def test_changing_hands_over_the_model_and_the_change():
    ai = _model(json.dumps(ROCKET))
    spec, _ = await m.redesign(ai.ask, m.ground(m.clean_spec(TABLE)), "make it a rocket")
    assert spec["title"] == "Rocket"
    assert '"title": "Table"' in ai.asked[0]["prompt"] and "make it a rocket" in ai.asked[0]["prompt"]


# ----------------------------------------------------------------------
# the files
# ----------------------------------------------------------------------
def test_stl_is_binary_millimetres_z_up_and_outward():
    spec = m.ground(m.clean_spec(TABLE))
    data = m.to_stl(spec)
    count = struct.unpack("<I", data[80:84])[0]
    assert count == m.triangles(spec) and len(data) == 84 + 50 * count
    records = np.frombuffer(data[84:], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    corners = records["v"].reshape(-1, 3)
    assert corners[:, 2].min() == pytest.approx(0, abs=1e-3) and corners[:, 2].max() == pytest.approx(740, rel=1e-4)
    assert corners[:, 0].max() - corners[:, 0].min() == pytest.approx(800, rel=1e-4)
    tri = records["v"].astype(float)
    volume = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6
    assert volume > 0, "still outward after Y up became Z up"
    assert np.allclose(np.linalg.norm(records["n"], axis=1), 1, atol=1e-4)


def test_obj_has_every_part_and_its_colour():
    spec = m.ground(m.clean_spec(TABLE))
    obj, mtl = m.to_obj(spec, "Table.mtl")
    lines = obj.splitlines()
    assert "mtllib Table.mtl" in lines
    assert sum(1 for line in lines if line.startswith("o ")) == 5
    vertices = [line for line in lines if line.startswith("v ")]
    faces = [line for line in lines if line.startswith("f ")]
    assert len(faces) == m.triangles(spec)
    assert max(int(i) for line in faces for i in line.split()[1:]) == len(vertices)
    assert mtl.count("newmtl") == 2 and "Kd 0.5451 0.3529 0.1686" in mtl          # #8b5a2b
    assert max(float(line.split()[2]) for line in vertices) == pytest.approx(0.74, abs=1e-4)   # metres


def test_glb_is_valid_gltf():
    spec = m.ground(m.clean_spec(ROCKET))
    data = m.to_glb(spec)
    magic, version, length = struct.unpack("<III", data[:12])
    assert (magic, version, length) == (0x46546C67, 2, len(data))
    json_length, kind = struct.unpack("<II", data[12:20])
    assert kind == 0x4E4F534A and json_length % 4 == 0
    doc = json.loads(data[20:20 + json_length])
    bin_length, kind = struct.unpack("<II", data[20 + json_length:28 + json_length])
    assert kind == 0x004E4942 and bin_length == doc["buffers"][0]["byteLength"]
    primitives = doc["meshes"][0]["primitives"]
    assert len(primitives) == len({p["color"] for p in spec["parts"]})
    assert sum(doc["accessors"][p["attributes"]["POSITION"]]["count"] for p in primitives) == 3 * m.triangles(spec)
    for view in doc["bufferViews"]:
        assert view["byteOffset"] % 4 == 0 and view["byteOffset"] + view["byteLength"] <= bin_length


def test_a_picture_of_it():
    png = m.preview_png(m.ground(m.clean_spec(TABLE)), size=120)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from io import BytesIO

    from PIL import Image
    image = Image.open(BytesIO(png))
    assert image.size == (120, 120) and image.mode == "RGBA"
    alpha = np.array(image)[..., 3]
    assert 0.05 < (alpha > 0).mean() < 0.9, "something drawn, on a see-through background"


# ----------------------------------------------------------------------
# the shelf
# ----------------------------------------------------------------------
@pytest.fixture
def shelf(tmp_path):
    made = Models3D(tmp_path / "data", ask=None)
    made.folder = lambda: tmp_path / "Documents" / "JARVIS 3D Models"
    return made


async def test_making_changing_undoing_and_deleting(shelf):
    shelf.ask = _model(json.dumps(TABLE)).ask
    made = await shelf.make("a table")
    assert (made["title"], made["parts"], made["versions"], made["size_cm"]) == ("Table", 5, 0, [80.0, 74.0, 50.0])
    assert [x["title"] for x in await shelf.list()] == ["Table"]

    taller = json.loads(json.dumps(TABLE))
    taller["title"] = "Tall table"
    shelf.ask = _model(json.dumps(taller)).ask
    changed = await shelf.change(made["id"], "make it taller")
    assert changed["title"] == "Tall table" and changed["versions"] == 1
    back = await shelf.undo(made["id"])
    assert back["title"] == "Table" and back["undone"] == "make it taller" and back["versions"] == 0
    with pytest.raises(ModelError, match="nothing to undo"):
        await shelf.undo(made["id"])

    assert (await shelf.find("the table"))["id"] == made["id"]
    assert (await shelf.find(""))["id"] == made["id"]               # "it": the latest
    assert await shelf.find("rocket") is None
    gone = await shelf.delete(made["id"])
    assert gone["title"] == "Table" and await shelf.list() == []


async def test_only_so_many_versions_are_kept(shelf):
    shelf.ask = _model(*[json.dumps(TABLE)] * (m.KEEP_VERSIONS + 3)).ask
    made = await shelf.make("a table")
    for n in range(m.KEEP_VERSIONS + 2):
        await shelf.change(made["id"], f"change {n}")
    assert (await shelf.get(made["id"]))["versions"] == m.KEEP_VERSIONS


async def test_files_and_saving(shelf, tmp_path):
    shelf.ask = _model(json.dumps(ROCKET)).ask
    made = await shelf.make("a rocket lamp")
    data, name, media = await shelf.export(made["id"], "STL")
    assert name == "Rocket.stl" and media == "model/stl" and len(data) > 84
    assert (await shelf.export(made["id"], ".glb"))[0][:4] == b"glTF"
    with pytest.raises(ModelError, match="STL, 3MF, OBJ, GLB"):
        await shelf.export(made["id"], "fbx")
    saved = await shelf.save(made["id"])
    folder = tmp_path / "Documents" / "JARVIS 3D Models" / "Rocket"
    assert saved["folder"] == str(folder)
    assert sorted(p.name for p in folder.iterdir()) == ["Rocket.3mf", "Rocket.glb", "Rocket.mtl", "Rocket.obj", "Rocket.stl"]
    only = await shelf.save(made["id"], ["stl", "exe"])
    assert [Path(p).name for p in only["files"]] == ["Rocket.stl"]
    picture = await shelf.picture(made["id"])
    assert picture[:4] == b"\x89PNG" and await shelf.picture(made["id"]) is picture     # kept until it changes


@pytest.mark.parametrize("bad", ["../../etc/passwd", "m3d_..\\x", "nope", "", "m3d_a/b"])
async def test_ids_cant_reach_outside_the_shelf(shelf, bad):
    with pytest.raises(ModelError, match="no such model"):
        await shelf.get(bad)


async def test_no_ai_no_model(shelf):
    with pytest.raises(ModelError, match="no AI model"):
        await shelf.make("a rocket lamp")


# ----------------------------------------------------------------------
# phrases
# ----------------------------------------------------------------------
@pytest.mark.parametrize("said,expected", [
    ("make me a 3D model of a rocket", ("make_3d_model", {"description": "a rocket"})),
    ("Jarvis, make a low-poly treasure chest", ("make_3d_model", {"description": "treasure chest"})),
    ("can you make a 3d rocket please", ("make_3d_model", {"description": "rocket"})),
    ("make my desk as a 3D model", ("make_3d_model", {"description": "my desk"})),
    ("show my 3D models", ("my_3d_models", {})),
    ("3D models", ("my_3d_models", {})),
    ("change the rocket 3D model so the fins are red",
     ("change_3d_model", {"model": "rocket", "change": "the fins are red"})),
    ("undo the last change to the 3d model", ("undo_3d_model", {"model": ""})),
    ("save the rocket model as an STL", ("save_3d_model", {"model": "rocket", "format": "stl"})),
    ("save it as an obj", ("save_3d_model", {"model": "", "format": "obj"})),
    ("delete the rocket 3D model", ("delete_3d_model", {"model": "rocket"})),
    ("resize the rocket 3D model to 150mm",
     ("resize_3d_model", {"model": "rocket", "size": 150.0, "unit": "mm", "measure": "longest"})),
    ("scale my 3D chair to 4 inches wide",
     ("resize_3d_model", {"model": "chair", "size": 4.0, "unit": "in", "measure": "width"})),
    ("make the 3d rocket model 10 cm tall",
     ("resize_3d_model", {"model": "rocket", "size": 10.0, "unit": "cm", "measure": "height"})),
    ("make the rocket 3D model twice as big", ("resize_3d_model", {"model": "rocket", "times": 2.0})),
    ("make my 3d chair half the size", ("resize_3d_model", {"model": "chair", "times": 0.5})),
    ("make the castle 3D model 3 times bigger", ("resize_3d_model", {"model": "castle", "times": 3.0})),
    ("make the castle 3D model three times as big", ("resize_3d_model", {"model": "castle", "times": 3.0})),
    ("make the rocket 3D model 50% bigger", ("resize_3d_model", {"model": "rocket", "times": 1.5})),
    ("make the rocket 3D model 20 percent smaller", ("resize_3d_model", {"model": "rocket", "times": 0.8})),
    ("scale the rocket 3D model by 1.5", ("resize_3d_model", {"model": "rocket", "times": 1.5})),
    ("scale the rocket 3D model up by 2x", ("resize_3d_model", {"model": "rocket", "times": 2.0})),
])
def test_saying_it(said, expected):
    assert m3t.model_said(said) == expected


@pytest.mark.parametrize("said", ["change the model to gemma", "change the AI model to llama", "which model do you use",
                                  "make me a page to track water", "save the file", "undo that", "update the model",
                                  "what's the 3d printer doing", "make a website"])
def test_not_these(said):
    assert m3t.model_said(said) is None


async def test_named_only_when_a_model_has_that_name(registry, shelf):
    registry.context._services["models3d"] = shelf
    context = registry.context
    for said in ("change my chat model to qwen", "change the rocket model so it's taller"):
        found = await assist_said(said, context)
        assert found is None or found[0] != "change_3d_model"
    shelf.ask = _model(json.dumps(ROCKET)).ask
    await shelf.make("a rocket lamp")
    assert await assist_said("change the rocket model so it's taller", context) == (
        "change_3d_model", {"model": "rocket", "change": "it's taller"})
    assert await assist_said("export the rocket model", context) == ("save_3d_model", {"model": "rocket"})
    found = await assist_said("change my chat model to qwen", context)
    assert found is None or found[0] != "change_3d_model"


def test_the_panel_can_be_opened_by_name():
    from backend.ai.tools.ui_tools import which_panel

    assert which_panel("3d models") == "models3d"


# ----------------------------------------------------------------------
# the tools
# ----------------------------------------------------------------------
@pytest.fixture
def tools(registry, shelf, audit, everything_granted):
    registry.context._services.update({"models3d": shelf, "audit": audit})
    m3t.register(registry)
    return registry


async def test_making_by_asking(tools, shelf):
    shelf.ask = _model(json.dumps(TABLE)).ask
    made = await tools.dispatch("make_3d_model", {"description": "a table"})
    assert made.ok and "Made “Table”: 5 parts, 80 × 74 × 50 cm" in made.message and "STL" in made.message
    assert "spec" not in made.data["model"]
    shelf.ask = _model("no", "no").ask
    failed = await tools.dispatch("make_3d_model", {"description": "an odd lamp"})
    assert not failed.ok and "couldn't design" in failed.message
    assert len(await shelf.list()) == 1


async def test_seeing_changing_and_saving(tools, shelf, tmp_path):
    shelf.ask = _model(json.dumps(ROCKET)).ask
    await tools.dispatch("make_3d_model", {"description": "a rocket lamp"})
    listed = await tools.dispatch("my_3d_models", {})
    assert listed.ok and "Rocket" in listed.message
    one = await tools.dispatch("my_3d_models", {"model": "rocket"})
    assert one.ok and "nose (cone)" in one.message
    missing = await tools.dispatch("my_3d_models", {"model": "teapot"})
    assert not missing.ok and "There's Rocket" in missing.message

    bigger = json.loads(json.dumps(ROCKET))
    bigger["parts"][0]["size"] = [10, 80, 10]
    shelf.ask = _model(json.dumps(bigger)).ask
    changed = await tools.dispatch("change_3d_model", {"change": "make the body twice as long"})
    assert changed.ok and "Changed “Rocket”" in changed.message
    undone = await tools.dispatch("undo_3d_model", {"model": "rocket"})
    assert undone.ok and "make the body twice as long" in undone.message

    saved = await tools.dispatch("save_3d_model", {"model": "rocket", "format": "stl"})
    assert saved.ok and "Rocket.stl" in saved.message
    assert (tmp_path / "Documents" / "JARVIS 3D Models" / "Rocket" / "Rocket.stl").exists()


async def test_deleting_asks_first(tools, shelf, db):
    assert tools.get("delete_3d_model").risk == "high"
    shelf.ask = _model(json.dumps(ROCKET)).ask
    await shelf.make("a rocket lamp")
    no = Asker(False)
    tools.context._services["confirmations"] = no
    refused = await tools.dispatch("delete_3d_model", {"model": "rocket"})
    assert not refused.ok and "earlier versions" in no.asked[0]["summary"]
    assert len(await shelf.list()) == 1
    tools.context._services["confirmations"] = Asker(True)
    done = await tools.dispatch("delete_3d_model", {"model": "rocket"})
    assert done.ok and await shelf.list() == []
    events = [r["event"] for r in await db.fetch_all("SELECT event FROM audit_log WHERE event LIKE 'models3d.%'")]
    assert events == ["models3d.deleted"]


async def test_no_models_yet(tools):
    said = await tools.dispatch("change_3d_model", {"change": "make it red"})
    assert not said.ok and "no 3D models yet" in said.message


# ----------------------------------------------------------------------
# the panel's API
# ----------------------------------------------------------------------
async def test_the_panel_api(shelf, audit, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.api import models3d_routes
    from backend.api.deps import current_user

    services = {"models3d": shelf, "audit": audit}
    monkeypatch.setattr(models3d_routes.container, "get", lambda name: services.get(name))
    app = FastAPI()
    app.include_router(models3d_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    shelf.ask = _model(json.dumps(TABLE), "no", "no", json.dumps(ROCKET)).ask
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        made = (await client.post("/api/models3d", json={"description": "a table"})).json()
        assert made["title"] == "Table" and made["spec"]["parts"][0]["name"] == "top"
        bad = await client.post("/api/models3d", json={"description": "an odd lamp"})
        assert bad.status_code == 400 and "couldn't design" in bad.json()["detail"]
        changed = (await client.post(f"/api/models3d/{made['id']}/change", json={"change": "a rocket"})).json()
        assert changed["title"] == "Rocket"
        assert (await client.post(f"/api/models3d/{made['id']}/undo")).json()["title"] == "Table"

        stl = await client.get(f"/api/models3d/{made['id']}/file.stl")
        assert stl.status_code == 200 and stl.headers["content-disposition"] == 'attachment; filename="Table.stl"'
        glb = await client.get(f"/api/models3d/{made['id']}/file.glb?inline=true")
        assert glb.content[:4] == b"glTF" and "content-disposition" not in glb.headers
        assert (await client.get(f"/api/models3d/{made['id']}/file.exe")).status_code == 400
        picture = await client.get(f"/api/models3d/{made['id']}/picture.png")
        assert picture.headers["content-type"] == "image/png"
        listed = (await client.get("/api/models3d")).json()
        assert [x["title"] for x in listed["models"]] == ["Table"] and listed["formats"] == ["stl", "3mf", "obj", "glb"]
        assert (await client.get("/api/models3d/m3d_nope0000")).status_code == 404
        assert (await client.delete(f"/api/models3d/{made['id']}")).status_code == 200
        assert (await client.get("/api/models3d")).json()["models"] == []


# ----------------------------------------------------------------------
# the viewer reads these files (the real TypeScript, compiled and run under node)
# ----------------------------------------------------------------------
needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
    reason="needs node and an installed frontend (npm install --prefix frontend)")


@needs_node
def test_the_viewer_reads_jarvis_glb_files(tmp_path):
    folder = tmp_path / "glb"
    folder.mkdir()
    expected = {}
    for name, raw in (("table.glb", TABLE), ("rocket.glb", ROCKET)):
        spec = m.ground(m.clean_spec(raw))
        (folder / name).write_bytes(m.to_glb(spec))
        corners = np.concatenate([v for v, _, _ in m.build(spec)]) / 100.0
        colours = []
        for colour in dict.fromkeys(p["color"] for p in spec["parts"]):
            colours.append([int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)])
        expected[name] = {"triangles": m.triangles(spec), "colours": colours,
                          "min": corners.min(axis=0).tolist(), "max": corners.max(axis=0).tolist()}
    (folder / "expected.json").write_text(json.dumps(expected))

    compiled = tmp_path / "out"
    build = subprocess.run(
        ["npx", "tsc", str(FRONTEND / "src" / "lib" / "mesh3d.ts"), "--outDir", str(compiled),
         "--module", "commonjs", "--target", "es2020", "--strict", "--lib", "es2020,dom"],
        cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert build.returncode == 0, f"mesh3d.ts did not compile:\n{build.stdout}{build.stderr}"
    result = subprocess.run(["node", str(FRONTEND / "src" / "lib" / "mesh3d.test.cjs"), str(compiled / "mesh3d.js"),
                             str(folder)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "passed" in result.stdout


# ----------------------------------------------------------------------
# an exact size, for printing
# ----------------------------------------------------------------------
async def test_an_exact_size_scales_every_part_evenly_and_can_be_undone(shelf):
    shelf.ask = _model(json.dumps(TABLE)).ask
    made = await shelf.make("a table")
    assert made["size_cm"] == [80.0, 74.0, 50.0]
    sized = await shelf.resize(made["id"], 7.4, "height")
    assert sized["size_cm"] == [8.0, 7.4, 5.0] and sized["versions"] == 1
    assert min(min(p["at"][1] - p["size"][1] / 2 for p in sized["spec"]["parts"]), 0) > -1e-6   # still on the ground
    wide = await shelf.resize(made["id"], 16, "longest")
    assert wide["size_cm"] == [16.0, 14.8, 10.0]
    back = await shelf.undo(made["id"])
    assert back["size_cm"] == [8.0, 7.4, 5.0] and back["undone"] == "resized to 16 cm on its longest side"
    with pytest.raises(ModelError, match="thinner than"):
        await shelf.resize(made["id"], 0.01, "height")
    with pytest.raises(ModelError, match="Say a size"):
        await shelf.resize(made["id"], 0, "height")


async def test_resizing_by_saying_it(tools, shelf):
    shelf.ask = _model(json.dumps(TABLE)).ask
    await shelf.make("a table")
    result = await tools.dispatch("resize_3d_model", {"model": "table", "size": 2, "unit": "in", "measure": "height"})
    assert result.ok, result.message
    assert result.data["model"]["size_cm"][1] == 5.1 and "is now" in result.message
    assert "millimetres" in result.message
    missing = await tools.dispatch("resize_3d_model", {"model": "rocket", "size": 10})
    assert not missing.ok and "no 3D model called" in missing.message


# ----------------------------------------------------------------------
# a copy to try things on, and renaming
# ----------------------------------------------------------------------
async def test_a_copy_leaves_the_original_and_names_find_the_right_one(shelf):
    shelf.ask = _model(json.dumps(TABLE)).ask
    made = await shelf.make("a table")
    copy = await shelf.copy(made["id"])
    assert copy["title"] == "Table (copy)" and copy["id"] != made["id"] and copy["versions"] == 0
    await shelf.resize(copy["id"], 10, "height")
    assert (await shelf.get(made["id"]))["size_cm"] == [80.0, 74.0, 50.0]       # the original as it was
    assert (await shelf.find("the table"))["id"] == made["id"]                     # not the newer copy
    assert (await shelf.find("the table copy"))["id"] == copy["id"]
    named = await shelf.rename(copy["id"], "  Doll's table. ")
    assert named["title"] == "Doll's table" and named["was"] == "Table (copy)"
    assert (await shelf.find("doll's table"))["id"] == copy["id"]
    with pytest.raises(ModelError, match="new name"):
        await shelf.rename(copy["id"], " ")
    second = await shelf.copy(made["id"], "Garden table")
    assert second["title"] == "Garden table"


async def test_copying_and_renaming_by_saying_it(tools, shelf):
    shelf.ask = _model(json.dumps(ROCKET)).ask
    await shelf.make("a rocket lamp")
    made = await tools.dispatch("copy_3d_model", {"model": "rocket"})
    assert made.ok and made.message.startswith("Made a copy: “") and "as it is" in made.message
    named = await tools.dispatch("rename_3d_model", {"model": "rocket copy", "title": "Saturn V"})
    assert named.ok and named.message.endswith("to “Saturn V”.")
    assert sorted(m["title"] for m in await shelf.list())[1] == "Saturn V"


@pytest.mark.parametrize("said,expected", [
    ("copy the 3D rocket model", ("copy_3d_model", {"model": "rocket"})),
    ("duplicate the 3d chair model as Kitchen chair", ("copy_3d_model", {"model": "chair", "title": "Kitchen chair"})),
    ("rename the 3D rocket model to Saturn V", ("rename_3d_model", {"model": "rocket", "title": "Saturn V"})),
])
def test_saying_copy_and_rename(said, expected):
    assert m3t.model_said(said) == expected


async def test_times_the_size_it_is(shelf, tools):
    shelf.ask = _model(json.dumps(TABLE)).ask
    made = await shelf.make("a table")
    assert made["size_cm"] == [80.0, 74.0, 50.0]
    bigger = await shelf.resize(made["id"], 0, "longest", factor=2)
    assert bigger["size_cm"] == [160.0, 148.0, 100.0]
    back = await shelf.undo(made["id"])
    assert back["undone"] == "scaled ×2 (160 cm on its longest side)" and back["size_cm"] == [80.0, 74.0, 50.0]
    with pytest.raises(ModelError, match="between"):
        await shelf.resize(made["id"], 0, "longest", factor=50)
    said = await tools.dispatch("resize_3d_model", {"model": "table", "times": 0.5})
    assert said.ok and said.data["model"]["size_cm"] == [40.0, 37.0, 25.0]
    assert "0.5× the size it was" in said.message
    nothing = await tools.dispatch("resize_3d_model", {"model": "table"})
    assert not nothing.ok and "twice as big" in nothing.message
    named = m3t.model_named_said("make the table model twice as big")
    assert named == ("resize_3d_model", {"model": "table", "times": 2.0})


async def test_the_resize_route_takes_a_factor(shelf):
    from fastapi import HTTPException

    from backend.api import models3d_routes as routes

    shelf.ask = _model(json.dumps(TABLE)).ask
    made = await shelf.make("a table")
    routes_shelf = routes._shelf
    routes._shelf = lambda: shelf
    try:
        doubled = await routes.resize(made["id"], routes.Resize(factor=2), user={})
        assert doubled["size_cm"] == [160.0, 148.0, 100.0]
        exact = await routes.resize(made["id"], routes.Resize(cm=74, measure="height"), user={})
        assert exact["size_cm"] == [80.0, 74.0, 50.0]
        with pytest.raises(HTTPException) as refused:
            await routes.resize(made["id"], routes.Resize(), user={})          # neither: refused
        assert refused.value.status_code == 400 and "Say a size" in refused.value.detail
    finally:
        routes._shelf = routes_shelf


@pytest.mark.parametrize("change, expected", [
    ("twice as big", {"times": 2.0}),
    ("make it half the size", {"times": 0.5}),
    ("Make it 20% smaller.", {"times": 0.8}),
    ("scale it by 1.5", {"times": 1.5}),
    ("make it 10 cm tall", {"size": 10.0, "unit": "cm", "measure": "height"}),
    ("150mm", {"size": 150.0, "unit": "mm", "measure": "longest"}),
    ("make the fins red", None),
    ("make it taller", None),
    ("add a window", None),
    ("", None),
])
def test_a_change_that_is_only_a_size(change, expected):
    assert m3t.size_change(change) == expected


async def test_a_size_typed_as_a_change_is_exact_and_needs_no_ai(shelf, tools):
    from backend.api import models3d_routes as routes

    shelf.ask = _model(json.dumps(TABLE)).ask
    made = await shelf.make("a table")

    async def no_ai(*args, **kwargs):
        raise AssertionError("the AI was asked")

    shelf.ask = no_ai
    routes_shelf = routes._shelf
    routes._shelf = lambda: shelf
    try:
        doubled = await routes.change(made["id"], routes.Change(change="make it twice as big"), user={})
        assert doubled["size_cm"] == [160.0, 148.0, 100.0]
        tall = await routes.change(made["id"], routes.Change(change="7.4 cm tall"), user={})
        assert tall["size_cm"] == [8.0, 7.4, 5.0]
    finally:
        routes._shelf = routes_shelf
    said = await tools.dispatch("change_3d_model", {"model": "table", "change": "half the size"})
    assert said.ok and said.data["model"]["size_cm"] == [4.0, 3.7, 2.5] and "0.5× the size it was" in said.message
