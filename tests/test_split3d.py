"""A model too big for the printer, cut into pieces that each fit (split3d.py): every piece solid, nothing lost."""
import io
import zipfile

import numpy as np
import pytest

from backend.ai.tools import models3d_tools
from backend.services import models3d, shapes3d, split3d


async def _never(*args, **kwargs):
    raise AssertionError("no AI here")


@pytest.fixture
def shelf(tmp_path):
    return models3d.Models3D(tmp_path / "models3d", ask=_never)


def volume(v, f):
    t = v[f]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)


@pytest.mark.parametrize("shape", ["sphere", "box", "torus", "cylinder", "cone", "roundbox"])
def test_a_cut_leaves_two_solids_with_nothing_lost(shape):
    part = {"name": "p", "shape": shape, "at": [0, 1, 0], "size": [2, 2, 2], "color": "#ff0000", "turn": [0, 0, 0]}
    v, f = shapes3d.welded(*models3d.part_mesh(part))
    for axis, at in ((0, 0.13), (1, 1.2), (2, -0.4)):
        below, above = split3d.cut(v, f, axis, at)
        assert split3d.closed(*below) and split3d.closed(*above)
        assert volume(*below) + volume(*above) == pytest.approx(volume(v, f), rel=1e-9)
        assert below[0][:, axis].max() <= at + 1e-3 and above[0][:, axis].min() >= at - 1e-3
    assert not split3d.closed(v, f[1:])


@pytest.mark.asyncio
@pytest.mark.parametrize("bed, toy, pieces", [((180, 180, 180), "a toy castle", 8), ((120, 120, 120), "a toy castle", 12),
                                              ((100, 100, 100), "a toy rocket", 8), ((180, 180, 180), "a teddy bear", 1)])
async def test_each_piece_fits_the_printer(shelf, bed, toy, pieces):
    shelf.set_bed("test", list(bed))
    made = await shelf.make(toy)
    spec = (await shelf.get(made["id"]))["spec"]
    whole = sum(volume(*shapes3d.welded(models3d._on_the_bed(spec, v), f)) for v, f, _ in models3d.build(spec))
    cut = await shelf.pieces(made["id"])
    assert len(cut) == pieces
    total = 0.0
    for piece in cut:
        every = np.vstack([v for v, _, _ in piece])
        assert models3d._fits(tuple(float(x) for x in every.max(axis=0) - every.min(axis=0)), bed)
        assert every[:, 2].min() == pytest.approx(0.0, abs=1e-6)              # standing on the bed
        for v, f, _ in piece:
            assert split3d.closed(v, f)
            total += volume(v, f)
    assert total == pytest.approx(whole, rel=1e-6)
    lows = [np.vstack([v for v, _, _ in p])[:, 0].min() for p in cut]
    highs = [np.vstack([v for v, _, _ in p])[:, 0].max() for p in cut]
    assert all(h + split3d.APART - 1e-6 <= lo for h, lo in zip(highs, lows[1:]))  # laid out apart


@pytest.mark.asyncio
async def test_the_files_and_what_it_wont_cut(shelf):
    castle = await shelf.make("a toy castle")
    with pytest.raises(models3d.ModelError, match="Tell me your printer first"):
        await shelf.pieces(castle["id"])
    shelf.set_bed("test", [180, 180, 180])
    data, name, media = await shelf.export(castle["id"], "3mf", split=True)
    assert name == "Toy castle in 8 pieces.3mf" and media == "model/3mf"
    model = zipfile.ZipFile(io.BytesIO(data)).read("3D/3dmodel.model").decode()
    assert model.count("<item ") == 8 and "piece 8 of 8" in model
    data, name, _ = await shelf.export(castle["id"], "stl", split=True)
    assert name.endswith("in 8 pieces.stl") and int.from_bytes(data[80:84], "little") * 50 + 84 == len(data)
    with pytest.raises(models3d.ModelError, match="STL or 3MF"):
        await shelf.export(castle["id"], "glb", split=True)
    board = await shelf.make("a big fidget board")
    with pytest.raises(models3d.ModelError, match="can't be cut up"):
        await shelf.pieces(board["id"])
    shelf.set_bed("tiny", [60, 60, 60])
    with pytest.raises(models3d.ModelError, match="make it smaller instead"):
        await shelf.pieces(castle["id"])


@pytest.mark.parametrize("said, which", [("split the dragon to fit my printer", "dragon"), ("cut it into pieces that fit my printer", ""),
                                         ("split my 3D dragon to fit on my print bed", "dragon"), ("cut the cake", None)])
def test_split_phrases(said, which):
    found = models3d_tools.model_said(said)
    assert (found[1]["model"] if found and found[0] == "split_3d_model" else None) == which


@pytest.mark.asyncio
async def test_the_split_tool(shelf, registry, everything_granted):
    models3d_tools.register(registry)
    registry.context._services.update({"models3d": shelf})
    castle = await shelf.make("a toy castle")
    shelf.set_bed("Bambu Lab A1 mini", [180, 180, 180])
    done = await registry.dispatch("split_3d_model", {"model": "castle"})
    assert done.ok and done.data["pieces"] == 8 and "glue them together" in done.message
    teddy = await shelf.make("a teddy bear")
    assert "no need to cut it" in (await registry.dispatch("split_3d_model", {"model": teddy["title"]})).message
