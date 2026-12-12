"""Things that work when they come off a 3D printer (works3d.py).

Checked the way a printer sees them: cut into layers. Parts that move must not touch, must not come out, and
nothing may be printed over air."""
import json
import math
import struct
from collections import Counter

import numpy as np
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from backend.ai.tools import models3d_tools
from backend.services import models3d, works3d
from backend.services.works3d import Solid, WorksError, changed, clean, wanted

FINE = 12                                                   # dots to a millimetre


def asked(text):
    found = wanted(text)
    assert found is not None, text
    return found[0]


EVERYTHING = [asked("fidget board with " + name) for name in works3d.FIDGETS if name != "plain"] + [asked("fidget board with gears and 2 plain squares")] + \
             [asked(t) for t in ("a fidget board that says LEO", "a big fidget board", "a small fidget board", "fidget spinner",
                                 "fidget spinner with 6 arms", "fidget spinner for a bearing", "gyro keychain", "fit test")] + \
             [asked("flexi " + name) for name in works3d.FLEXIS] + \
             [asked(t) for t in ("phone stand", "tablet stand", "cable clip", "cable clip for 1 thick cable", "cable clip for 8 cables",
                                 "nut and bolt", "box with a sliding lid")]


def name_of(o):
    return " ".join(str(x) for x in (o["thing"], o.get("animal", ""), *(o.get("items") or [])[:2], o.get("arms", ""), o.get("words", ""),
                                     "tablet" if o.get("tablet") else "", o.get("cables", ""), o.get("thick", "")) if x != "")


def bodies(pieces):
    """The separate things that come off the bed: each moving piece with what's joined to it, and the rest."""
    moving = {p.name for p in pieces if p.moves}
    out = {}
    for p in pieces:
        out.setdefault(p.name if p.moves else p.on if p.on in moving else "main", []).extend(p.solids)
    return out


def frame(solids):
    points = np.array([q for s in solids for _, ring in s.outer for q in ring])
    return points.min(axis=0) - 2, points.max(axis=0) + 2


def layer(solids, z, box, fine=FINE):
    low, high = box
    size = tuple(int(math.ceil(v * fine)) for v in high - low)
    whole = Image.new("L", size)

    def dots(ring):
        return [((x - low[0]) * fine, (y - low[1]) * fine) for x, y in ring]
    for s in solids:
        outer = works3d.ring_at(s.outer, z)
        if outer is None:
            continue
        one = Image.new("L", size)
        draw = ImageDraw.Draw(one)
        draw.polygon(dots(outer), fill=255)
        for cut in [*s.holes, *s.pits]:
            ring = works3d.ring_at(cut, z)
            if ring is not None:
                draw.polygon(dots(ring), fill=0)
        whole = ImageChops.lighter(whole, one)
    return whole


def grown(image, mm, fine=FINE):
    """Wider all round by `mm`, or narrower when it's less than nothing."""
    by = int(round(abs(mm) * fine))
    return image if not by else image.filter((ImageFilter.MaxFilter if mm > 0 else ImageFilter.MinFilter)(2 * by + 1))


def touch(a, b):
    return ImageChops.multiply(a, b).getbbox() is not None


def hits(a, b, zs, by=0.0):
    box = frame([*a, *b])
    return any(touch(grown(layer(a, z, box), by), layer(b, z, box)) for z in zs)


def moved(solids, turn=0.0, at=(0.0, 0.0), dx=0.0, dy=0.0, dz=0.0):
    return [works3d._moved(works3d._moved(s, -at[0], -at[1]), at[0] + dx, at[1] + dy, dz, turn) for s in solids]


# -- what comes off the bed ---------------------------------------------------------------------------------
@pytest.mark.parametrize("o", EVERYTHING, ids=name_of)
def test_every_piece_is_a_closed_solid_standing_on_the_bed(o):
    lowest = 99.0
    for piece in works3d.pieces(clean(o)):
        for solid in piece.solids:
            v, f = works3d.mesh(solid)
            edges = Counter((int(a), int(b)) for t in f for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])))
            assert all(n == 1 and edges.get((b, a)) == 1 for (a, b), n in edges.items()), piece.name
            t = v[f]
            assert np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() > 0, piece.name
            lowest = min(lowest, float(v[:, 2].min()))
    assert abs(lowest) < 1e-6


@pytest.mark.parametrize("o", EVERYTHING, ids=name_of)
def test_parts_that_move_come_off_the_bed_loose(o):
    if o["thing"] == "fit test":
        return                                               # its gaps are different on purpose: below
    found = list(bodies(works3d.pieces(clean(o))).items())
    top = max(z for _, solids in found for s in solids for z, _ in s.outer)
    box = frame([s for _, solids in found for s in solids])
    for z in np.arange(0.1, top, 0.9):
        seen = Image.new("L", layer([], z, box, 10).size)
        for name, solids in found:
            here = layer(solids, z, box, 10)
            assert not touch(grown(here, 0.2, 10), seen), (name, round(float(z), 2))
            seen = ImageChops.lighter(seen, here)


@pytest.mark.parametrize("o", EVERYTHING, ids=name_of)
def test_nothing_is_printed_over_air(o):
    solids = [s for p in works3d.pieces(clean(o)) for s in p.solids]
    top, box, under = max(z for s in solids for z, _ in s.outer), frame(solids), None
    for z in np.arange(0.1, top, 0.2):
        here = layer(solids, z, box, 5)
        if under is not None:                                # 0.2 mm layers may each stick out a little further
            air = ImageChops.subtract(here, grown(under, 0.8, 5))
            assert air.getbbox() is None, round(float(z), 2)
        under = here


def test_the_fit_test_has_the_gaps_it_says():
    found = bodies(works3d.pieces(clean({"thing": "fit test"})))
    holes = [h for s in found["main"] for h in s.holes]
    for gap in works3d.FIT_GAPS:
        dial = found[f"{gap:g} mm dial"][0]
        middle = np.mean(dial.outer[0][1], axis=0)
        hole = min(holes, key=lambda h: np.hypot(*(np.mean(h[0][1], axis=0) - middle)))
        for z in (1.0, 2.0, 4.0, 6.0):
            around = np.array(works3d.ring_at(hole, z))
            nearest = min(np.hypot(*(around - q).T).min() for q in np.array(works3d.ring_at(dial.outer, z)))
            assert gap <= nearest + 1e-6 <= gap * 1.2, (gap, z)             # level; square to the slope it's the gap itself


# -- they really work ---------------------------------------------------------------------------------------
def cell(name, gap=0.4):
    made = works3d.FIDGETS[name][0](gap, lambda: "#ffffff")
    plate = [Solid([(z, works3d.shapes3d.rounded_plate(100, 100, 3)) for z in (0.0, works3d.TALL)], made.holes, made.pits)]
    return made, plate


def test_the_gears_turn_each_other():
    gears = [p.solids for p in cell("gears")[0].pieces]
    apart = float(np.mean([x for x, _ in gears[2][0].outer[0][1]]) - np.mean([x for x, _ in gears[1][0].outer[0][1]]))
    teeth = 14
    for step in range(8):
        turn = 2 * math.pi / teeth * step / 8                # one tooth's worth: the middle one way, its neighbour the other
        assert not hits(moved(gears[1], turn), moved(gears[2], -turn, (apart, 0.0)), (9.5, 12.0, 15.0), 0.15), step
    assert hits(gears[1], moved(gears[2], math.pi / teeth, (apart, 0.0)), (9.5, 12.0, 15.0))     # turn only one and it pushes the other


def held(part, holder, tall):
    """Pushed up or down, it runs into what holds it by a good part of a millimetre all round, not just a hair."""
    layers = np.arange(0.5, tall, 0.5)
    return all(any(hits(moved(part, dz=way * far), holder, layers, -0.25) for far in np.arange(1.0, tall, 0.5)) for way in (1, -1))


@pytest.mark.parametrize("gap", [works3d.GAP_MIN, works3d.GAP, works3d.GAP_MAX])
@pytest.mark.parametrize("name", ["gears", "dial", "sliders", "joystick", "buttons"])
def test_moving_parts_cant_fall_out(name, gap):
    made, plate = cell(name, gap)
    part = made.pieces[0].solids
    assert not hits(plate, part, np.arange(0.3, works3d.TALL, 0.5))
    assert held(part, plate, works3d.TALL)


@pytest.mark.parametrize("gap", [works3d.GAP, works3d.GAP_MAX])
def test_rings_and_hubs_cant_fall_out(gap):
    found = list(bodies(works3d.pieces({**asked("gyro"), "gap": gap})).values())
    for outside, inside in zip(found, found[1:]):
        assert held(inside, outside, 14.0)
    body, hub = bodies(works3d.pieces({**asked("fidget spinner"), "gap": gap})).values()
    assert held(hub, body, works3d.TALL)


def test_a_joystick_tilts():
    made, plate = cell("joystick")
    for solid in made.pieces[0].solids:
        for z, ring in solid.outer:                          # tipped 25 degrees about the middle of its ball
            turn, middle = math.radians(25), works3d.TALL / 2 + 0.2
            for x, y in ring:
                up = middle + (z - middle) * math.cos(turn) - x * math.sin(turn)
                out = math.hypot(x * math.cos(turn) + (z - middle) * math.sin(turn), y)
                hole = works3d.ring_at(made.holes[0], up) if 0.5 < up < works3d.TALL else None
                assert hole is None or out < max(math.hypot(*q) for q in hole)


def test_a_gap_so_wide_that_it_would_fall_apart_is_refused():
    with pytest.raises(WorksError, match="come out"):
        works3d.spec({**asked("gyro"), "gap": 0.6, "scale": 0.6})
    loosest = changed(changed(asked("gyro"), "looser"), "looser")
    assert loosest["gap"] == works3d.GAP_MAX
    with pytest.raises(WorksError, match="as loose as"):
        changed(loosest, "looser")


def test_buttons_push_through():
    made, plate = cell("buttons")
    layers = np.arange(0.3, works3d.TALL, 0.5)
    assert not hits(plate, moved(made.pieces[0].solids, dz=-2.0), layers)


@pytest.mark.parametrize("animal", list(works3d.FLEXIS))
def test_wiggly_animals_bend_both_ways_and_hold_together(animal):
    kind = works3d.FLEXIS[animal]
    links = list(bodies(works3d.flexi(asked("flexi " + animal), 0.4)).values())
    layers, y = (0.5, 3.0, 5.0, 8.0, 11.0), 0.0
    for k in range(len(links) - 1):
        for turn in (-25, 25):
            assert not hits(links[k], moved(links[k + 1], math.radians(turn), (0.0, y)), layers), (k, turn)
        assert hits(links[k], moved(links[k + 1], dy=-1.8), layers), k                      # pulled, it holds
        if k < len(kind.widths) - 1:
            y -= works3d._link_length(kind.widths[k], 0.4)


@pytest.mark.parametrize("scale", [works3d.SCALE_MIN, works3d.SCALE_MAX])
def test_another_size_keeps_the_same_gap(scale):
    for text in ("gyro keychain", "fidget spinner", "flexi snake"):
        found = list(bodies(works3d.pieces({**asked(text), "scale": scale})).values())
        a, b = found[0], found[1]
        layers = [z * scale for z in (2.0, 4.0, 5.5)]
        assert not hits(a, b, layers, 0.18), text
        assert hits(a, b, layers, 0.6), text


# -- what they say ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("a fidget board", {"items": works3d.BOARDS["normal"], "words": ""}),
    ("a fidget board with gears and 3 sliders that says LEO", {"items": ["gears", "sliders", "sliders"], "words": "LEO"}),
    ("red fidget board with a joystick, two dials and buttons", {"color": "red", "items": ["joystick", "dial", "dial", "buttons"]}),
    ("a fidget board with the name Max in yellow", {"words": "Max", "color": "yellow"}),
    ("a fidget board with lots of gears", {"items": ["gears", "gears"]}),
    ("a small fidget toy", {"items": works3d.BOARDS["small"]}),
    ("a fidget spinner with 5 arms for a bearing", {"thing": "fidget spinner", "arms": 5, "bearing": True}),
    ("gyro without the loop", {"thing": "gyro", "key ring": False}),
    ("blue flexi dragon with yellow spikes", {"animal": "dragon", "color": "blue", "second": "yellow"}),
    ("articulated lizard", {"animal": "lizard"}),
    ("a fit test", {"thing": "fit test"}),
])
def test_what_they_ask_for(text, expected):
    found = asked(text)
    assert {k: found[k] for k in expected} == expected


@pytest.mark.parametrize("text", ["a robot", "a toy dinosaur", "a bendy phone stand", "a moving robot arm", "a spinner", "the word FIDGET", "a dragon"])
def test_other_things_arent_these(text):
    assert wanted(text) is None


def test_it_says_what_it_doesnt_have():
    _, note = wanted("a fidget board with gears and a lever")
    assert "lever" in note and "joystick" in note
    with pytest.raises(WorksError, match="snake"):
        wanted("a flexi cat")
    with pytest.raises(WorksError, match="too much"):
        wanted("a fidget board with 9 joysticks and 6 dials")


@pytest.mark.parametrize("start, change, expected", [
    ("a fidget board with gears and dials", "add two joysticks", {"items": ["gears", "dial", "joystick", "joystick"]}),
    ("a fidget board with gears and dials", "swap the dial for buttons", {"items": ["gears", "buttons"]}),
    ("a fidget board with gears and dials", "take off the gears", {"items": ["dial"]}),
    ("a fidget board", "make it say LEO", {"words": "LEO"}),
    ("a fidget board that says LEO", "remove the name", {"words": ""}),
    ("a fidget board", "make it red", {"color": "red"}),
    ("a fidget board", "looser", {"gap": 0.5}),
    ("a fidget board", "the gears are stuck", {"gap": 0.5}),
    ("a fidget board", "make the gap 0.25", {"gap": 0.25}),
    ("a fidget spinner", "give it 4 arms", {"arms": 4}),
    ("flexi dragon", "make the spikes pink", {"second": "pink", "color": "red"}),
    ("flexi dragon", "make it a shark", {"animal": "shark"}),
])
def test_changes(start, change, expected):
    new = changed(asked(start), change)
    assert new is not None and {k: new[k] for k in expected} == expected


def test_the_texture_in_a_square_left_over_can_be_changed_too():
    board = asked("a fidget board with gears, sliders, a joystick and buttons")             # five squares of six
    (spare,) = works3d.extras(board["items"])
    assert works3d.FIDGETS[spare][3] in works3d.left_over(board)
    swapped = changed(board, f"swap the {spare} for a dial")
    assert swapped["items"] == board["items"] + ["dial"] and works3d.extras(swapped["items"]) == []
    plain = changed(board, f"remove the {spare}")
    assert plain["items"] == board["items"] + ["plain"] and works3d.left_over(plain) == ""
    assert works3d.on_it(["gears", "gears", "dial", "dial"]) == "6 gears that turn each other and 2 dials to spin"


def test_changes_it_cant_make():
    board = asked("a fidget board with gears")
    assert changed(board, "make it look like a castle") is None
    with pytest.raises(WorksError, match="three gears"):
        changed(board, "remove the dial")
    with pytest.raises(WorksError, match="no joystick"):
        changed(board, "remove the joystick")
    with pytest.raises(WorksError, match="nothing on it"):
        changed(board, "remove the gears")
    with pytest.raises(WorksError, match="608"):
        changed(asked("fidget spinner for a bearing"), "make it bigger")


@pytest.mark.parametrize("said, tool", [
    ("make me a fidget board with gears and sliders", "make_3d_model"),
    ("3D print me a flexi dragon", "make_3d_model"),
    ("make me a fit test for my printer", "make_3d_model"),
    ("make me a gyro keychain", "make_3d_model"),
    ("my printer's gap is 0.3", "set_printer_gap"),
    ("use a 0.5 mm gap for 3D prints", "set_printer_gap"),
    ("make me a flexible schedule", None),
    ("make me a fit test for my new job", None),
    ("make me a busy board of tasks", None),
    ("make me a list of fidget toys", None),
    ("my printer needs 2 ink cartridges", None),
    ("print a test page", None),
])
def test_said_out_loud(said, tool):
    found = models3d_tools.model_said(said)
    assert (found[0] if found else None) == tool


# -- on the shelf -------------------------------------------------------------------------------------------
async def never(*args, **kwargs):
    raise AssertionError("the AI has no part in this")


@pytest.mark.asyncio
async def test_made_changed_resized_and_undone_without_the_ai(tmp_path):
    shelf = models3d.Models3D(tmp_path, ask=never)
    board = await shelf.make("a fidget board with gears and a joystick that says LEO")
    assert board["title"] == "LEO fidget board" and board["floating"] == []
    assert "no supports" in board["printing"] and "0.4 mm" in board["printing"]
    assert "solids" not in json.dumps(board)                                  # the screen doesn't need the outlines
    more = await shelf.change(board["id"], "add a dial")
    assert more["spec"]["works"]["items"] == ["gears", "joystick", "dial"]
    loose = await shelf.change(board["id"], "looser")
    assert loose["note"] and loose["spec"]["works"]["gap"] == 0.5
    sized = await shelf.resize(board["id"], 12.0, "height")                   # lying down, nobody means how thick
    assert max(sized["size_cm"]) == pytest.approx(12.0, abs=0.1) and sized["spec"]["works"]["gap"] == 0.5
    for _ in range(3):
        back = await shelf.undo(board["id"])
    assert back["spec"]["works"] == board["spec"]["works"] and back["size_cm"] == board["size_cm"]
    copy = await shelf.copy(board["id"])
    assert copy["size_cm"] == board["size_cm"]
    with pytest.raises(models3d.ModelError, match="to still work|To still work"):
        await shelf.resize(board["id"], 90.0)
    with pytest.raises(models3d.ModelError, match="You can change"):
        await shelf.change(board["id"], "make it look like a castle")


@pytest.mark.asyncio
async def test_the_stl_is_the_same_thing_in_millimetres(tmp_path):
    shelf = models3d.Models3D(tmp_path, ask=never)
    made = await shelf.make("a fidget spinner")
    data = (await shelf.export(made["id"], "stl"))[0]
    count = struct.unpack("<I", data[80:84])[0]
    tris = np.frombuffer(data[84:], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")], count=count)["v"]
    v = tris.reshape(-1, 3).astype(float)
    straight = np.concatenate([works3d.mesh(s)[0] for p in works3d.pieces(made["spec"]["works"]) for s in p.solids])
    assert np.allclose(v.max(axis=0) - v.min(axis=0), straight.max(axis=0) - straight.min(axis=0), atol=0.02)
    assert abs(v[:, 2].min()) < 1e-3
    volume = np.einsum("ij,ij->i", tris[:, 0].astype(float), np.cross(tris[:, 1], tris[:, 2])).sum() / 6
    expected = 0.0
    for p in works3d.pieces(made["spec"]["works"]):
        for s in p.solids:
            a, f = works3d.mesh(s)
            t = a[f]
            expected += np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6
    assert volume == pytest.approx(expected, rel=0.01)                        # not mirrored, not inside out


@pytest.mark.asyncio
async def test_the_printers_gap_is_remembered(tmp_path):
    shelf = models3d.Models3D(tmp_path, ask=never)
    before = await shelf.make("a gyro")
    assert before["spec"]["works"]["gap"] == works3d.GAP
    assert shelf.set_gap(0.3) == 0.3
    again = models3d.Models3D(tmp_path, ask=never)
    assert (await again.make("a gyro"))["spec"]["works"]["gap"] == 0.3
    assert (await again.get(before["id"]))["spec"]["works"]["gap"] == works3d.GAP       # what's made stays as it is
    assert len(await again.list()) == 2                                                # (printer.json isn't a model)
    with pytest.raises(models3d.ModelError):
        shelf.set_gap(5)


@pytest.mark.asyncio
async def test_the_tools(tmp_path, registry, everything_granted):
    models3d_tools.register(registry)
    registry.context._services.update({"models3d": models3d.Models3D(tmp_path, ask=never)})
    made = await registry.dispatch("make_3d_model", {"description": "a fidget board with gears and a lever", "to_print": True})
    assert made.ok and "lever" in made.message and "three gears" in made.message and "can't start a 3D printer" in made.message
    assert "solids" not in json.dumps(made.data)
    gap = await registry.dispatch("set_printer_gap", {"gap_mm": 0.3})
    assert gap.ok and "0.3 mm" in gap.message
    assert not (await registry.dispatch("set_printer_gap", {"gap_mm": 9})).ok
    cat = await registry.dispatch("make_3d_model", {"description": "a flexi cat"})
    assert not cat.ok and "snake" in cat.message


def test_an_ai_design_cant_use_the_fitted_shape():
    raw = {"title": "x", "parts": [{"name": "a", "shape": "fitted", "size": [1, 1, 1], "at": [0, 0, 0], "color": "#ffffff", "solids": []}]}
    with pytest.raises(models3d.ModelError, match="the shapes are"):
        models3d.clean_spec(raw)


# -- the 3MF file -------------------------------------------------------------------------------------------
def read_3mf(data):
    import xml.etree.ElementTree as ET
    import zipfile
    from io import BytesIO

    package = zipfile.ZipFile(BytesIO(data))
    assert {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= set(package.namelist())
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    root = ET.fromstring(package.read("3D/3dmodel.model"))
    assert root.get("unit") == "millimeter"
    colours = [b.get("displaycolor") for b in root.find("m:resources/m:basematerials", ns)]
    parts = {}
    for obj in root.findall("m:resources/m:object", ns):
        mesh = obj.find("m:mesh", ns)
        if mesh is None:
            continue
        v = np.array([[float(p.get(k)) for k in "xyz"] for p in mesh.find("m:vertices", ns)])
        f = np.array([[int(t.get(k)) for k in ("v1", "v2", "v3")] for t in mesh.find("m:triangles", ns)])
        parts[obj.get("id")] = (v, f, colours[int(obj.get("pindex"))], obj.get("name"))
    built = root.find("m:build/m:item", ns).get("objectid")
    return parts, built, root, ns


def stl_triangles(data):
    count = struct.unpack("<I", data[80:84])[0]
    return np.frombuffer(data[84:], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")], count=count)["v"].astype(float)


def volume(tris):
    return float(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum() / 6)


@pytest.mark.asyncio
@pytest.mark.parametrize("asked_for", ["a fidget board that says LEO", "a flexi dragon", "a fit test"])
async def test_the_3mf_is_the_stl_with_its_colours(tmp_path, asked_for):
    shelf = models3d.Models3D(tmp_path, ask=never)
    made = await shelf.make(asked_for)
    data, name, media = await shelf.export(made["id"], "3mf")
    assert name.endswith(".3mf") and media == "model/3mf"
    parts, built, root, ns = read_3mf(data)
    colours = {p["color"].upper() for p in (await shelf.get(made["id"]))["spec"]["parts"]}
    assert {c[:7] for _, _, c, _ in parts.values()} == colours and len(parts) == len(colours)
    whole = root.find(f"m:resources/m:object[@id='{built}']", ns)
    assert len(whole.findall("m:components/m:component", ns)) == len(parts)            # one thing, in coloured parts
    for v, f, _, part in parts.values():
        edges = Counter((int(a), int(b)) for t in f for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])))
        assert all(edges.get((b, a)) == n for (a, b), n in edges.items()), part      # closed, facing out
    tris = np.concatenate([v[f] for v, f, _, _ in parts.values()])
    stl = stl_triangles((await shelf.export(made["id"], "stl"))[0])
    assert np.allclose(tris.reshape(-1, 3).min(0), stl.reshape(-1, 3).min(0), atol=0.01)
    assert np.allclose(tris.reshape(-1, 3).max(0), stl.reshape(-1, 3).max(0), atol=0.01)
    assert volume(tris) == pytest.approx(volume(stl), rel=1e-4) and volume(tris) > 0
    assert abs(tris[..., 2].min()) < 1e-3                                                # on the bed


@pytest.mark.asyncio
async def test_a_one_colour_3mf_and_a_flat_one(tmp_path):
    shelf = models3d.Models3D(tmp_path, ask=never)
    made = await shelf.make_words(models3d.words3d.Wanted(text="LEO", kind="keychain", color="red", base="red"), "x")
    parts, built, _, _ = read_3mf((await shelf.export(made["id"], "3mf"))[0])
    stl = stl_triangles((await shelf.export(made["id"], "stl"))[0])
    tris = np.concatenate([v[f] for v, f, _, _ in parts.values()])
    assert len(parts) == 1 and built in parts
    assert np.allclose(tris.reshape(-1, 3).max(0) - tris.reshape(-1, 3).min(0), stl.reshape(-1, 3).max(0) - stl.reshape(-1, 3).min(0), atol=0.01)


# -- the owner's printer ------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, name, bed", [
    ("my printer is a Bambu A1 mini", "Bambu Lab A1 mini", [180, 180, 180]),
    ("I have an Ender 3 V2", "Creality Ender 3", [220, 220, 250]),
    ("my print bed is 220 by 220", "", [220, 220, 0]),
    ("256x256x256 mm", "", [256, 256, 256]),
])
def test_printers_by_name_or_size(said, name, bed):
    assert models3d.printer_said(said) == {"name": name, "bed_mm": bed}


@pytest.mark.parametrize("said", ["my printer is out of ink", "my printer needs 2 ink cartridges", "30 by 40"])
def test_not_a_3d_printer(said):
    assert models3d.printer_said(said) is None


@pytest.mark.parametrize("said, tool", [
    ("my printer is a Bambu A1 mini", "set_printer"),
    ("my print bed is 220 by 220", "set_printer"),
    ("will the dragon fit my printer", "check_3d_print"),
    ("how much filament does the fidget board need", "check_3d_print"),
    ("my bed is 200 by 200", None),                       # furniture
    ("will the sofa fit in my bed", None),
    ("my printer is broken", None),
])
def test_printer_phrases(said, tool):
    found = models3d_tools.model_said(said)
    assert (found[0] if found else None) == tool


def test_what_fits():
    assert models3d._fits((150, 150, 20), (180, 180, 180)) == "straight"
    assert models3d._fits((185, 21, 12), (180, 180, 180)) == "corner"              # a long thin snake, across the bed
    assert models3d._fits((183, 73, 16), (180, 180, 180)) == ""                    # (183 + 73) / sqrt 2 is over 180
    assert models3d._fits((100, 100, 200), (180, 180, 180)) == ""                  # too tall
    assert models3d._fits((200, 100, 300), (220, 220, 0)) == "straight"            # height not known: not held against it


@pytest.mark.asyncio
async def test_each_model_says_if_it_fits(tmp_path):
    shelf = models3d.Models3D(tmp_path, ask=never)
    dragon = await shelf.make("a flexi dragon")
    assert "too big for some printers" in dragon["printing"] and "g of filament" in dragon["printing"]
    shelf.set_bed("Bambu Lab A1 mini", [180, 180, 180])
    shelf.set_gap(0.3)
    assert shelf.printer() == {"name": "Bambu Lab A1 mini", "bed_mm": [180, 180, 0 + 180], "gap_mm": 0.3}       # both kept
    told = (await shelf.get(dragon["id"]))["printing"]
    assert "too big for Bambu Lab A1 mini" in told
    biggest = float(told.split("Make it ")[1].split(" cm")[0])
    smaller = await shelf.resize(dragon["id"], biggest)
    assert "It fits Bambu Lab A1 mini's bed" in smaller["printing"]
    board = await shelf.make("a fidget board")
    assert "It fits" in board["printing"]
    grams = float(board["printing"].split("Roughly ")[1].split(" g")[0])
    assert 40 < grams < 150


@pytest.mark.asyncio
async def test_the_printer_tools(tmp_path, registry, everything_granted):
    models3d_tools.register(registry)
    shelf = models3d.Models3D(tmp_path, ask=never)
    registry.context._services.update({"models3d": shelf})
    await shelf.make("a fidget board")
    unknown = await registry.dispatch("check_3d_print", {"model": "fidget board"})
    assert unknown.ok and "Tell me your printer" in unknown.message
    assert not (await registry.dispatch("set_printer", {"printer": "a fancy new one"})).ok
    kept = await registry.dispatch("set_printer", {"printer": "Bambu A1 mini"})
    assert kept.ok and "180 × 180 × 180 mm" in kept.message
    known = await registry.dispatch("check_3d_print", {"model": ""})
    assert known.ok and "It fits Bambu Lab A1 mini's bed" in known.message and "Tell me your printer" not in known.message
