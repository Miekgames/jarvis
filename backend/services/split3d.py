"""A model too big for the printer, cut into pieces that each fit (2.0.3).

Each part is cut with flat planes and every cut is closed with a flat cap, so each piece is solid. Nothing is
turned: a piece cut from the top stands on its flat cut face, the rest stand as the model does, and the flat faces
glue together after printing. Things with moving parts are never cut: they'd stop working.
"""
from __future__ import annotations

import math
import struct
import zipfile
from io import BytesIO
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape, quoteattr

import numpy as np

from . import shapes3d

MOST_PIECES = 12
EDGE = 6.0                     # mm left clear on the bed round each piece
APART = 10.0                   # mm between pieces as they're laid out

Mesh = Tuple[np.ndarray, np.ndarray]
Piece = List[Tuple[np.ndarray, np.ndarray, str]]


class SplitError(Exception):
    """Said to the owner as it is."""


def cut(v: np.ndarray, f: np.ndarray, axis: int, at: float) -> Tuple[Optional[Mesh], Optional[Mesh]]:
    """A closed mesh cut by the plane where v[axis] == at: (below, above), each closed with a flat cap; None for a
    side with nothing on it."""
    span = float(np.ptp(v, axis=0).max()) or 1.0
    tiny = 1e-5 * span
    d = v[:, axis] - at
    for _ in range(50):                                      # nothing exactly on the plane
        if not np.any(np.abs(d) < tiny):
            break
        at += tiny * 1.37
        d = v[:, axis] - at
    up = d > 0
    if up.all():
        return None, (v, f)
    if not up.any():
        return (v, f), None
    s = up[f]
    count = s.sum(axis=1)
    below, above = [list(map(tuple, f[count == 0]))], [list(map(tuple, f[count == 3]))]
    points = [v]
    made: Dict[Tuple[int, int], int] = {}
    placed: Tuple[Dict[Tuple[int, ...], int], Dict[Tuple[int, ...], int]] = ({}, {})
    extra: List[np.ndarray] = []
    near = 1e-7 * span

    def meet(a: int, b: int) -> int:
        key = (a, b) if a < b else (b, a)
        if key not in made:
            t = d[a] / (d[a] - d[b])
            point = v[a] + t * (v[b] - v[a])
            # Two edges lying along each other (a sliver left by an earlier cut) cross here at one point: one point.
            spots = [tuple(np.floor(point / near + shift).astype(np.int64).tolist()) for shift in (0.0, 0.5)]
            same = next((grid[spot] for grid, spot in zip(placed, spots) if spot in grid), None)
            if same is None:
                extra.append(point)
                same = len(v) + len(extra) - 1
                for grid, spot in zip(placed, spots):
                    grid.setdefault(spot, same)
            made[key] = same
        return made[key]

    edges: Dict[int, int] = {}                               # the below side's cap, edge by edge (start -> end)
    for tri, flags in zip(f[(count == 1) | (count == 2)], s[(count == 1) | (count == 2)]):
        lone_up = int(flags.sum()) == 1
        k = int(np.where(flags == lone_up)[0][0])
        a, b, c = int(tri[k]), int(tri[(k + 1) % 3]), int(tri[(k + 2) % 3])
        ab, ac = meet(a, b), meet(a, c)
        (above if lone_up else below)[0].append((a, ab, ac))
        (below if lone_up else above)[0].extend([(ab, b, c), (ab, c, ac)])
        start, end = (ab, ac) if lone_up else (ac, ab)
        if start == end:
            continue
        if start in edges:
            raise SplitError("That model's surface isn't closed, so I can't cut it cleanly.")
        edges[start] = end
    points.append(np.array(extra).reshape(-1, 3))
    every = np.vstack(points)
    cap = _cap(every, edges, axis)
    return _kept(every, below[0] + cap), _kept(every, above[0] + [(a, c, b) for a, b, c in cap])


def _cap(points: np.ndarray, edges: Dict[int, int], axis: int) -> List[Tuple[int, int, int]]:
    """Triangles filling the cut's outlines, facing +axis (the below side's lid)."""
    loops, left = [], dict(edges)
    while left:
        start, _ = left.popitem()
        loop, at = [start], edges[start]
        while at != start:
            if at not in left:
                raise SplitError("That model's surface isn't closed, so I can't cut it cleanly.")
            loop.append(at)
            at = left.pop(at)
        if len(loop) >= 3:
            loops.append(loop)
        else:
            raise SplitError("I couldn't close one of the cuts cleanly.")
    u, w = [i for i in range(3) if i != axis]
    flat = [[(float(points[i, u]), float(points[i, w])) for i in loop] for loop in loops]
    size = [abs(shapes3d.area(ring)) for ring in flat]
    keep = [i for i in range(len(loops)) if size[i] > 1e-9]
    inside = {i: [j for j in keep if j != i and size[j] > size[i] and shapes3d.inside(flat[i][0], flat[j])] for i in keep}
    out: List[Tuple[int, int, int]] = []
    for i in range(len(loops)):
        if i not in keep:                                    # a corner only just clipped: next to nothing to fill, but filled
            out += [(loops[i][0], loops[i][k], loops[i][k + 1]) for k in range(1, len(loops[i]) - 1)]
    for i in keep:
        if len(inside[i]) % 2:
            continue                                         # a hole: filled round with the outline it's in
        holes = [j for j in keep if i in inside[j] and len(inside[j]) == len(inside[i]) + 1]
        rings = [loops[i] if shapes3d.area(flat[i]) > 0 else loops[i][::-1]]
        rings += [loops[j][::-1] if shapes3d.area(flat[j]) > 0 else loops[j] for j in holes]
        try:
            _, triangles = shapes3d.triangulate(flat[i], [flat[j] for j in holes])
        except shapes3d.ShapeError:
            raise SplitError("I couldn't close one of the cuts cleanly.")
        index = [p for ring in rings for p in ring]
        for a, b, c in triangles:
            tri = (index[a], index[b], index[c])
            normal = np.cross(points[tri[1]] - points[tri[0]], points[tri[2]] - points[tri[0]])
            out.append(tri if normal[axis] >= 0 else (tri[0], tri[2], tri[1]))
    return out


def closed(v: np.ndarray, f: np.ndarray) -> bool:
    """Every edge used once each way: a solid with no gaps."""
    edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    forward = edges[:, 0].astype(np.int64) * (len(v) + 1) + edges[:, 1]
    backward = edges[:, 1].astype(np.int64) * (len(v) + 1) + edges[:, 0]
    unique, counts = np.unique(forward, return_counts=True)
    return bool((counts == 1).all() and np.array_equal(np.sort(forward), np.sort(backward)))


def _weld(v: np.ndarray, f: np.ndarray) -> Mesh:
    """Points in the same place made one (on two grids half a step apart, so two points either side of a grid line
    are still found), and the triangles that leaves with no area dropped."""
    eps = 1e-6 * (float(np.ptp(v, axis=0).max()) or 1.0)
    for shift in (0.0, 0.5):
        _, first, where = np.unique(np.floor(v / eps + shift), axis=0, return_index=True, return_inverse=True)
        v, f = v[first], where.reshape(-1)[f]
    real = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
    kept = _kept(v, list(map(tuple, f[real])))
    if kept is None:
        raise SplitError("That model has nothing solid to cut.")
    return kept


def _kept(points: np.ndarray, faces: Sequence[Tuple[int, int, int]]) -> Optional[Mesh]:
    if not faces:
        return None
    f = np.array(faces, dtype=int)
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]          # made nothing by a merged point
    if not len(f):
        return None
    used, where = np.unique(f, return_inverse=True)
    return points[used], where.reshape(f.shape)


def pieces_for(meshes: Sequence[Tuple[np.ndarray, np.ndarray, str]], bed: Sequence[float]) -> List[Piece]:
    """The parts (millimetres, z up, as on the printer) cut into a grid of pieces that each fit the bed, laid out in
    a row on it. One piece when it fits already."""
    from .models3d import _fits

    width, depth, height = (float(x) for x in (list(bed) + [0, 0, 0])[:3])
    every = np.vstack([v for v, _, _ in meshes])
    low, high = every.min(axis=0), every.max(axis=0)
    size = high - low
    if _fits(tuple(float(x) for x in size), (width, depth, height)):
        return [list(meshes)]
    many = [max(1, math.ceil(size[0] / (width - EDGE))), max(1, math.ceil(size[1] / (depth - EDGE))),
            max(1, math.ceil(size[2] / (height - 1.0))) if height else 1]
    if math.prod(many) > MOST_PIECES:
        raise SplitError(f"It would take {math.prod(many)} pieces to fit your printer: make it smaller instead.")
    cells: Dict[Tuple[int, int, int], Piece] = {(0, 0, 0): [(*_weld(v, f), colour) for v, f, colour in meshes]}
    for axis in range(3):
        if many[axis] < 2:
            continue
        # Where to cut: near each even share, but as far from every corner as can be (a symmetric model has its
        # centre points right where an even cut goes, and a cut a hair's width from them leaves slivers). Chosen
        # after the cuts before, so it keeps clear of their corners too.
        seen = np.sort(np.concatenate([v[:, axis] for piece in cells.values() for v, _, _ in piece]))
        places = []
        for k in range(1, many[axis]):
            tries = low[axis] + size[axis] * k / many[axis] + np.linspace(-1.5, 1.5, 121)
            at = np.clip(np.searchsorted(seen, tries), 1, len(seen) - 1)
            room = np.minimum(np.abs(seen[at] - tries), np.abs(seen[at - 1] - tries))
            places.append(float(tries[int(np.argmax(room))]))
        split: Dict[Tuple[int, int, int], Piece] = {}
        for where, piece in cells.items():
            for v, f, colour in piece:
                rest: Optional[Mesh] = (v, f)
                for k, place in enumerate(places):
                    below, rest = cut(rest[0], rest[1], axis, place)
                    if below is not None:
                        split.setdefault(tuple(k if i == axis else x for i, x in enumerate(where)), []).append((*below, colour))
                    if rest is None:
                        break
                if rest is not None:
                    split.setdefault(tuple(len(places) if i == axis else x for i, x in enumerate(where)), []).append((*rest, colour))
        cells = split
    if not all(closed(v, f) for piece in cells.values() for v, f, _ in piece):
        raise SplitError("I couldn't cut it into pieces cleanly: make it smaller instead.")
    out, x = [], 0.0
    for where in sorted(cells, key=lambda c: (c[2], c[1], c[0])):
        piece = cells[where]
        corner = np.vstack([v for v, _, _ in piece]).min(axis=0)
        reach = np.vstack([v for v, _, _ in piece]).max(axis=0) - corner
        out.append([(v - corner + np.array([x, 0.0, 0.0]), f, colour) for v, f, colour in piece])
        x += float(reach[0]) + APART
    return out


def to_3mf(title: str, pieces: Sequence[Piece], rgb) -> bytes:
    """Each piece its own object (made of one part for each colour), so a printer's app can put them on plates."""
    from .models3d import _3MF_RELS, _3MF_TYPES

    colours = list(dict.fromkeys(colour for piece in pieces for _, _, colour in piece))
    objects, items, next_id = [], [], 2
    for number, piece in enumerate(pieces, 1):
        mine = []
        for colour in dict.fromkeys(c for _, _, c in piece):
            vertices, triangles, offset = [], [], 0
            for v, f, c in piece:
                if c != colour:
                    continue
                vertices += [f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in v.tolist()]
                triangles += [f'<triangle v1="{a + offset}" v2="{b + offset}" v3="{c2 + offset}"/>' for a, b, c2 in f.tolist()]
                offset += len(v)
            objects.append(f'<object id="{next_id}" type="model" name={quoteattr(f"piece {number}")} pid="1" pindex="{colours.index(colour)}">'
                           "<mesh><vertices>" + "".join(vertices) + "</vertices><triangles>" + "".join(triangles) + "</triangles></mesh></object>")
            mine.append(next_id)
            next_id += 1
        if len(mine) > 1:
            objects.append(f'<object id="{next_id}" type="model" name={quoteattr(f"{title}, piece {number} of {len(pieces)}")}><components>'
                           + "".join(f'<component objectid="{i}"/>' for i in mine) + "</components></object>")
            items.append(next_id)
            next_id += 1
        else:
            items.append(mine[0])
    shades = ["#{:02X}{:02X}{:02X}FF".format(*(int(round(c * 255)) for c in rgb(colour))) for colour in colours]
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<metadata name="Title">{escape(title)}</metadata><metadata name="Application">JARVIS</metadata><resources>'
             '<basematerials id="1">' + "".join(f'<base name={quoteattr(c)} displaycolor="{s}"/>' for c, s in zip(colours, shades))
             + "</basematerials>" + "".join(objects) + "</resources><build>" + "".join(f'<item objectid="{i}"/>' for i in items)
             + "</build></model>")
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", _3MF_TYPES)
        package.writestr("_rels/.rels", _3MF_RELS)
        package.writestr("3D/3dmodel.model", model)
    return out.getvalue()


def to_stl(title: str, pieces: Sequence[Piece]) -> bytes:
    """Every piece in one binary STL, side by side (a printer's app can split it into objects)."""
    tris = np.concatenate([v[f] for piece in pieces for v, f, _ in piece]).astype(float)
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    normal = normal / np.where(length == 0, 1, length)
    header = f"JARVIS 3D model: {title}, {len(pieces)} pieces".encode("ascii", "replace")[:80].ljust(80, b" ")
    records = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    records["n"], records["v"] = normal, tris
    return header + struct.pack("<I", len(tris)) + records.tobytes()
