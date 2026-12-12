"""More shapes for 3D models (2.0.3): real letters, flat outlines with a thickness, turned shapes and bent tubes.

Letters are cut from the fonts on this PC. A TrueType file says each letter's outline as straight lines and
curves; `Font` reads those (a small reader of the few tables needed, nothing to install), `triangulate` fills
an outline with its holes, and `extrude` gives it a thickness. Everything comes back as a closed surface wound
outward, which is what a 3D printer needs.
"""
from __future__ import annotations

import math
import os
import re
import struct
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

Point = Tuple[float, float]
Mesh = Tuple[np.ndarray, np.ndarray]


class ShapeError(Exception):
    """Something the owner (or the model designing it) should be told."""


# ======================================================================================
# closed surfaces
# ======================================================================================
def volume(v: np.ndarray, f: np.ndarray) -> float:
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def outward(v: np.ndarray, faces: Any) -> Mesh:
    """Faces that already agree with each other, turned the right way out."""
    f = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    flat = (f[:, 0] == f[:, 1]) | (f[:, 1] == f[:, 2]) | (f[:, 0] == f[:, 2])
    f = f[~flat]
    return v, (f[:, [0, 2, 1]] if volume(v, f) < 0 else f)


def to_unit(v: np.ndarray) -> np.ndarray:
    """Stretched and moved to fill the box from -0.5 to 0.5."""
    low, high = v.min(axis=0), v.max(axis=0)
    span = np.where(high - low < 1e-9, 1.0, high - low)
    return (v - (low + high) / 2) / span


# ======================================================================================
# filling an outline
# ======================================================================================
def area(points: Sequence[Point]) -> float:
    """Positive when the outline runs anticlockwise."""
    p = np.asarray(points, dtype=float)
    q = np.roll(p, -1, axis=0)
    return float((p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]).sum() / 2)


def inside(point: Point, outline: Sequence[Point]) -> bool:
    x, y = point
    p = np.asarray(outline, dtype=float)
    q = np.roll(p, -1, axis=0)
    crosses = (p[:, 1] > y) != (q[:, 1] > y)
    p, q = p[crosses], q[crosses]
    if not len(p):
        return False
    at = p[:, 0] + (y - p[:, 1]) * (q[:, 0] - p[:, 0]) / (q[:, 1] - p[:, 1])
    return bool((at > x).sum() % 2)


def _crossing(points: np.ndarray, a: int, b: int, ring: List[int]) -> bool:
    """Does the line a-b cross any edge of the ring (touching at a or b aside)?"""
    edges = np.array([(ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring))])
    pa, pb = points[a], points[b]
    c, d = points[edges[:, 0]], points[edges[:, 1]]

    def side(o, p, q):
        return (p[..., 0] - o[..., 0]) * (q[..., 1] - o[..., 1]) - (p[..., 1] - o[..., 1]) * (q[..., 0] - o[..., 0])

    apart = ~(np.all(c == pa, axis=1) | np.all(d == pa, axis=1) | np.all(c == pb, axis=1) | np.all(d == pb, axis=1))
    hit = (side(pa, pb, c) * side(pa, pb, d) < 0) & (side(c, d, pa) * side(c, d, pb) < 0)
    return bool((hit & apart).any())


def triangulate(outer: Sequence[Point], holes: Sequence[Sequence[Point]] = ()) -> Tuple[np.ndarray, List[Tuple[int, int, int]]]:
    """(points, triangles) filling `outer` without its holes; the points are outer's, then each hole's."""
    outer = list(outer) if area(outer) > 0 else list(outer)[::-1]
    holes = [list(h)[::-1] if area(h) > 0 else list(h) for h in holes]
    points = np.array([p for ring in [outer, *holes] for p in ring], dtype=float)
    ring = list(range(len(outer)))
    start, rings = len(outer), []
    for hole in holes:
        rings.append(list(range(start, start + len(hole))))
        start += len(hole)
    # A hole is joined to the outside by a cut there and back, rightmost hole first.
    for hole in sorted(rings, key=lambda r: -points[r][:, 0].max()):
        others = [h for h in rings if h is not hole]
        pairs = sorted(((float(np.hypot(*(points[h] - points[o]))), hi, oi) for hi, h in enumerate(hole) for oi, o in enumerate(ring)))
        for _, hi, oi in pairs:
            h, o = hole[hi], ring[oi]
            if not (_crossing(points, h, o, ring) or _crossing(points, h, o, hole) or any(_crossing(points, h, o, x) for x in others)) \
                    and _opens(points, ring, oi, h):
                ring = ring[: oi + 1] + hole[hi:] + hole[: hi + 1] + ring[oi:]
                break
        else:
            raise ShapeError("That outline can't be filled.")
    return points, _ears(points, ring)


def _opens(points: np.ndarray, ring: List[int], at: int, to: int) -> bool:
    """Is `to` on the inside of the corner ring[at]? (Where two cuts meet a point is in the ring twice.)"""
    a, b, c, p = (points[ring[at - 1]], points[ring[at]], points[ring[(at + 1) % len(ring)]], points[to])

    def left(o, q, r):
        return (q[0] - o[0]) * (r[1] - o[1]) - (q[1] - o[1]) * (r[0] - o[0])

    if left(a, b, c) >= 0:
        return left(a, b, p) > 0 and left(b, c, p) > 0
    return not (left(a, b, p) <= 0 and left(b, c, p) <= 0)


def _ears(points: np.ndarray, ring: List[int]) -> List[Tuple[int, int, int]]:
    """Cut triangles off the outline one corner at a time."""
    ring, out = list(ring), []
    scale = float(np.ptp(points, axis=0).max()) ** 2 or 1.0
    tiny = scale * 1e-12
    while len(ring) > 3:
        best = None
        corners = points[ring]
        before, after = np.roll(corners, 1, axis=0), np.roll(corners, -1, axis=0)
        turn = ((corners[:, 0] - before[:, 0]) * (after[:, 1] - corners[:, 1])
                - (corners[:, 1] - before[:, 1]) * (after[:, 0] - corners[:, 0]))
        reflex = corners[turn <= tiny]
        for i in np.argsort(-turn):
            if turn[i] <= tiny:
                break
            a, b, c = before[i], corners[i], after[i]
            if len(reflex):
                d1 = (b[0] - a[0]) * (reflex[:, 1] - a[1]) - (b[1] - a[1]) * (reflex[:, 0] - a[0])
                d2 = (c[0] - b[0]) * (reflex[:, 1] - b[1]) - (c[1] - b[1]) * (reflex[:, 0] - b[0])
                d3 = (a[0] - c[0]) * (reflex[:, 1] - c[1]) - (a[1] - c[1]) * (reflex[:, 0] - c[0])
                corner = np.all(reflex == a, axis=1) | np.all(reflex == b, axis=1) | np.all(reflex == c, axis=1)
                if ((d1 >= -tiny) & (d2 >= -tiny) & (d3 >= -tiny) & ~corner).any():
                    continue
            best = int(i)
            break
        if best is None:                              # only straight runs left: drop the flattest point
            best = int(np.argmin(np.abs(turn)))
        out.append((ring[best - 1], ring[best], ring[(best + 1) % len(ring)]))
        ring.pop(best)
    if len(ring) == 3:
        out.append(tuple(ring))                       # type: ignore[arg-type]
    return out


def simplified(points: Sequence[Point], smallest: float) -> List[Point]:
    """Without doubled points and points on a straight line."""
    kept: List[Point] = []
    for p in points:
        if not kept or math.dist(p, kept[-1]) > smallest:
            kept.append((float(p[0]), float(p[1])))
    while len(kept) > 3 and math.dist(kept[0], kept[-1]) <= smallest:
        kept.pop()
    out = []
    for i, p in enumerate(kept):
        a, b = kept[i - 1], kept[(i + 1) % len(kept)]
        bend = abs((p[0] - a[0]) * (b[1] - p[1]) - (p[1] - a[1]) * (b[0] - p[0]))
        if bend > smallest * max(math.dist(a, b), smallest) * 0.05:
            out.append(p)
    return out if len(out) >= 3 else kept


def extrude(outer: Sequence[Point], holes: Sequence[Sequence[Point]] = (), depth: float = 1.0) -> Mesh:
    """The outline with a thickness: front at z = depth/2, back at -depth/2."""
    points, tris = triangulate(outer, holes)
    count = len(points)
    v = np.concatenate([np.column_stack([points, np.full(count, depth / 2)]), np.column_stack([points, np.full(count, -depth / 2)])])
    faces = [*tris, *((a + count, c + count, b + count) for a, b, c in tris)]
    start = 0
    for size in (len(outer), *(len(h) for h in holes)):
        for i in range(size):
            a, b = start + i, start + (i + 1) % size
            faces += [(a, a + count, b), (b, a + count, b + count)]
        start += size
    return outward(v, faces)


def joined(meshes: Sequence[Mesh]) -> Mesh:
    vs, fs, start = [], [], 0
    for v, f in meshes:
        vs.append(v)
        fs.append(f + start)
        start += len(v)
    return np.concatenate(vs), np.concatenate(fs)


# ======================================================================================
# flat outlines by name
# ======================================================================================
def star(points: int = 5, deep: float = 0.45) -> List[Point]:
    points = int(min(max(points, 3), 24))
    return [((1 if i % 2 == 0 else deep) * math.sin(math.pi * i / points), (1 if i % 2 == 0 else deep) * math.cos(math.pi * i / points))
            for i in range(points * 2)][::-1]


def heart(steps: int = 72) -> List[Point]:
    out = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        out.append((16 * math.sin(t) ** 3, 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)))
    return out[::-1]


def gear(teeth: int = 12, hole: float = 0.25) -> Tuple[List[Point], List[List[Point]]]:
    teeth = int(min(max(teeth, 6), 40))
    out = []
    for i in range(teeth):
        for part, r in ((-0.30, 0.8), (-0.17, 1.0), (0.17, 1.0), (0.30, 0.8)):
            a = 2 * math.pi * (i + part) / teeth
            out.append((r * math.cos(a), r * math.sin(a)))
    return out, [circle(hole)] if hole > 0.02 else []


def circle(radius: float = 1.0, steps: int = 40, at: Point = (0.0, 0.0)) -> List[Point]:
    return [(at[0] + radius * math.cos(2 * math.pi * i / steps), at[1] + radius * math.sin(2 * math.pi * i / steps)) for i in range(steps)]


def crescent(steps: int = 28) -> List[Point]:
    outer = [(math.cos(a), math.sin(a)) for a in np.linspace(math.radians(55), math.radians(305), steps)]
    tip = outer[0]
    centre, radius = 0.45, math.dist((0.45, 0.0), tip)
    start = math.atan2(outer[-1][1], outer[-1][0] - centre)
    end = math.atan2(tip[1], tip[0] - centre)
    inner = [(centre + radius * math.cos(a), radius * math.sin(a)) for a in np.linspace(start + 2 * math.pi, end, steps)]
    return outer + inner[1:-1]


def polygon(sides: int) -> List[Point]:
    sides = int(min(max(sides, 3), 24))
    return [(math.sin(-2 * math.pi * (i + (0.5 if sides % 2 == 0 else 0)) / sides), math.cos(2 * math.pi * (i + (0.5 if sides % 2 == 0 else 0)) / sides))
            for i in range(sides)]


def rounded_plate(width: float, height: float, radius: float, steps: int = 8) -> List[Point]:
    radius = min(radius, width / 2 - 1e-6, height / 2 - 1e-6)
    out = []
    for (cx, cy), begin in zip(((width / 2 - radius, height / 2 - radius), (-width / 2 + radius, height / 2 - radius),
                                (-width / 2 + radius, -height / 2 + radius), (width / 2 - radius, -height / 2 + radius)),
                               (0, 90, 180, 270)):
        out += [(cx + radius * math.cos(math.radians(begin + 90 * i / steps)), cy + radius * math.sin(math.radians(begin + 90 * i / steps)))
                for i in range(steps + 1)]
    return out


OUTLINES = ("star", "heart", "gear", "crescent", "arrow", "lightning", "cross", "leaf", "polygon")
_FIXED: Dict[str, List[Point]] = {
    "arrow": [(-1, .3), (-1, -.3), (.2, -.3), (.2, -.8), (1, 0), (.2, .8), (.2, .3)],
    "lightning": [(.1, 1), (-.6, -.1), (-.1, -.1), (-.3, -1), (.6, .25), (.1, .25), (.45, 1)],
    "cross": [(-.33, 1), (-.33, .33), (-1, .33), (-1, -.33), (-.33, -.33), (-.33, -1), (.33, -1), (.33, -.33), (1, -.33), (1, .33),
              (.33, .33), (.33, 1)],
    "leaf": [(-.5 * math.sin(math.pi * t) * (1 - .35 * t), 2 * t - 1) for t in np.linspace(0, 1, 16)][::-1]
            + [(.5 * math.sin(math.pi * t) * (1 - .35 * t), 2 * t - 1) for t in np.linspace(0, 1, 16)][1:-1],
}


def outline_mesh(kind: str, count: int = 0, hole: Optional[float] = None, ring: bool = False) -> Mesh:
    """A flat shape by name, filling the unit box, facing +z."""
    holes: List[List[Point]] = []
    if kind == "star":
        outer = star(count or 5)
    elif kind == "heart":
        outer = heart()
        if ring:                                         # for a key ring, under the dip
            holes = [circle(1.6, 28, (0.0, 1.7))]
    elif kind == "gear":
        outer, holes = gear(count or 12, 0.25 if hole is None else min(max(hole, 0.0), 0.7))
    elif kind == "crescent":
        outer = crescent()
    elif kind == "polygon":
        outer = polygon(count or 6)
    elif kind in _FIXED:
        outer = _FIXED[kind]
    else:
        raise ShapeError(f"There's no “{kind}” outline.")
    v, f = extrude(outer, holes)
    return to_unit(v), f


def custom_outline(points: Sequence[Point]) -> Mesh:
    """An outline someone drew, as points in order round it."""
    span = max(max(p[0] for p in points) - min(p[0] for p in points), max(p[1] for p in points) - min(p[1] for p in points), 1e-9)
    clean = simplified(points, span * 1e-4)
    if len(clean) < 3 or abs(area(clean)) < span * span * 1e-4:
        raise ShapeError("An outline needs at least three points that aren't in a line.")
    if crosses_itself(clean):
        raise ShapeError("An outline can't cross itself; give the points in order round the edge.")
    v, f = extrude(clean)
    return to_unit(v), f


def crosses_itself(points: Sequence[Point]) -> bool:
    p = np.asarray(points, dtype=float)
    n = len(p)
    for i in range(n):
        a, b = p[i], p[(i + 1) % n]
        for j in range(i + 2, n):
            if (j + 1) % n == i:
                continue
            c, d = p[j], p[(j + 1) % n]

            def side(o, q, r):
                return (q[0] - o[0]) * (r[1] - o[1]) - (q[1] - o[1]) * (r[0] - o[0])

            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                return True
    return False


# ======================================================================================
# turned shapes, rounded boxes, bent tubes
# ======================================================================================
def smooth_profile(profile: Sequence[Point], steps: int = 4) -> List[Point]:
    """A curve through the points (Catmull-Rom), never past the axis."""
    p = [tuple(map(float, q)) for q in profile]
    if len(p) < 3:
        return p
    ext = [p[0], *p, p[-1]]
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = (np.array(ext[k]) for k in (i - 1, i, i + 1, i + 2))
        for s in range(steps):
            t = s / steps
            q = 0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3)
            out.append((max(float(q[0]), 0.0), float(min(max(q[1], min(p1[1], p2[1])), max(p1[1], p2[1])))))
    return out + [p[-1]]


def lathe(profile: Sequence[Point], segments: int = 32) -> Mesh:
    """Turned about the upright axis from (radius, height) points, bottom to top, like a vase or a chess piece."""
    rows = [(max(float(r), 0.0), float(y)) for r, y in profile]
    rows = [p for i, p in enumerate(rows) if i == 0 or math.dist(p, rows[i - 1]) > 1e-9]
    if len(rows) < 2 or max(r for r, _ in rows) < 1e-9:
        raise ShapeError("A turned shape needs at least two points with a width.")
    if rows[0][0] > 1e-9:
        rows.insert(0, (0.0, rows[0][1]))
    if rows[-1][0] > 1e-9:
        rows.append((0.0, rows[-1][1]))
    points: List[Tuple[float, float, float]] = []
    index: List[List[int]] = []
    angles = [2 * math.pi * i / segments for i in range(segments)]
    for r, y in rows:
        if r <= 1e-9:
            index.append([len(points)] * segments)
            points.append((0.0, y, 0.0))
        else:
            index.append(list(range(len(points), len(points) + segments)))
            points += [(r * math.cos(a), y, r * math.sin(a)) for a in angles]
    faces = []
    for low, high in zip(index, index[1:]):
        for i in range(segments):
            j = (i + 1) % segments
            faces += [(low[i], high[i], low[j]), (low[j], high[i], high[j])]
    return outward(np.array(points, dtype=float), faces)


def rounded_box(size: Sequence[float], amount: float = 0.3, steps: int = 4) -> Mesh:
    """A box this size (cm) with every edge and corner rounded; amount 1 = as round as it goes."""
    half = np.array(size, dtype=float) / 2
    radius = float(min(max(amount, 0.0), 1.0)) * float(half.min()) * 0.999
    core = half - radius
    quarter = [math.pi / 2 * i / steps for i in range(steps + 1)]
    across = [(math.cos(q * math.pi / 2 + a), math.sin(q * math.pi / 2 + a), sx, sz)
              for q, (sx, sz) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))) for a in quarter]
    rows = [(math.cos(a), math.sin(a), s) for s, angles in ((-1, [-a for a in reversed(quarter)]), (1, quarter)) for a in angles]
    points, cols = [], len(across)
    for flat, up, sy in rows:
        for cx, cz, sx, sz in across:
            points.append((sx * core[0] + radius * flat * cx, sy * core[1] + radius * up, sz * core[2] + radius * flat * cz))
    faces = []
    for r in range(len(rows) - 1):
        for c in range(cols):
            a, b = r * cols + c, r * cols + (c + 1) % cols
            faces += [(a, a + cols, b), (b, a + cols, b + cols)]
    bottom, top = len(points), len(points) + 1
    points += [(0.0, -half[1], 0.0), (0.0, half[1], 0.0)]
    last = (len(rows) - 1) * cols
    for c in range(cols):
        faces += [(bottom, c, (c + 1) % cols), (top, last + (c + 1) % cols, last + c)]
    return welded(*outward(np.array(points, dtype=float), faces))


def welded(v: np.ndarray, f: np.ndarray) -> Mesh:
    """Points in the same place made one, so the surface is joined up."""
    scale = float(np.ptp(v, axis=0).max()) or 1.0
    _, first, where = np.unique(np.round(v / scale, 7), axis=0, return_index=True, return_inverse=True)
    return outward(v[first], where.reshape(-1)[f])


def bent_tube(points: Sequence[Sequence[float]], thick: float, end: Optional[float] = None, segments: int = 14, steps: int = 6) -> Mesh:
    """A round tube along a curve through the points (cm); `end` is its thickness at the far end (a tail's tip)."""
    p = [np.array(q, dtype=float) for q in points]
    p = [q for i, q in enumerate(p) if i == 0 or np.linalg.norm(q - p[i - 1]) > 1e-6]
    if len(p) < 2:
        raise ShapeError("A bent tube needs at least two points.")
    ext = [2 * p[0] - p[1], *p, 2 * p[-1] - p[-2]]
    line = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1:i + 3]
        for s in range(steps if len(p) > 2 else 1):
            t = s / steps
            line.append(0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3))
    line.append(p[-1])
    path = np.array(line)
    along = np.gradient(path, axis=0)
    along /= np.linalg.norm(along, axis=1, keepdims=True)
    up = np.array([0.0, 1.0, 0.0]) if abs(along[0][1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    side = np.cross(along[0], up)
    side /= np.linalg.norm(side)
    far = np.linspace(0, 1, len(path))
    radii = (thick + ((thick if end is None else end) - thick) * far) / 2
    rings, rounded = [], []
    for k in (0.0, 0.5, 0.85):                           # round ends
        rounded.append((k, math.sqrt(1 - k * k)))
    frames = []
    for t in along:                                      # the same way round all along: no twist
        side = side - np.dot(side, t) * t
        side /= np.linalg.norm(side)
        frames.append((side.copy(), np.cross(t, side)))
    for k, r in reversed(rounded[1:]):
        rings.append((path[0] - along[0] * radii[0] * k, radii[0] * r, frames[0]))
    rings += [(path[i], radii[i], frames[i]) for i in range(len(path))]
    for k, r in rounded[1:]:
        rings.append((path[-1] + along[-1] * radii[-1] * k, radii[-1] * r, frames[-1]))
    verts = []
    for centre, r, (s, u) in rings:
        r = max(r, 1e-4)
        verts += [centre + r * (math.cos(2 * math.pi * i / segments) * s + math.sin(2 * math.pi * i / segments) * u) for i in range(segments)]
    faces = []
    for ring in range(len(rings) - 1):
        for i in range(segments):
            a, b = ring * segments + i, ring * segments + (i + 1) % segments
            faces += [(a, b, a + segments), (b, b + segments, a + segments)]
    first, last = len(verts), len(verts) + 1
    verts += [path[0] - along[0] * radii[0], path[-1] + along[-1] * max(radii[-1], 1e-4)]
    final = (len(rings) - 1) * segments
    for i in range(segments):
        faces += [(first, (i + 1) % segments, i), (last, final + i, final + (i + 1) % segments)]
    return outward(np.array(verts), faces)


# ======================================================================================
# letters
# ======================================================================================
class Letter(NamedTuple):
    char: str
    islands: List[Tuple[List[Point], List[List[Point]]]]      # (outline, its holes), in ems, in place
    left: float
    right: float


class Font:
    """The outlines in one TrueType file."""

    def __init__(self, path: Path):
        self.path = path
        self.data = data = path.read_bytes()
        if data[:4] not in (b"\0\1\0\0", b"true"):
            raise ShapeError(f"{path.name} isn't a font I can read outlines from.")
        count = struct.unpack(">H", data[4:6])[0]
        self.tables = {}
        for i in range(count):
            tag, _, offset, length = struct.unpack(">4sLLL", data[12 + 16 * i:28 + 16 * i])
            self.tables[tag.decode("latin-1")] = (offset, length)
        if not {"glyf", "loca", "head", "cmap", "hmtx", "hhea", "maxp"} <= set(self.tables):
            raise ShapeError(f"{path.name} isn't a font I can read outlines from.")
        head = self.tables["head"][0]
        self.em = struct.unpack(">H", data[head + 18:head + 20])[0]
        self.long = struct.unpack(">h", data[head + 50:head + 52])[0] == 1
        self.glyphs = struct.unpack(">H", data[self.tables["maxp"][0] + 4:self.tables["maxp"][0] + 6])[0]
        self.metrics = struct.unpack(">H", data[self.tables["hhea"][0] + 34:self.tables["hhea"][0] + 36])[0]
        self.map = self._cmap()
        self.kerning = self._kern()

    def _cmap(self) -> Dict[int, int]:
        data, base = self.data, self.tables["cmap"][0]
        best, rank = None, -1
        for i in range(struct.unpack(">H", data[base + 2:base + 4])[0]):
            platform, encoding, offset = struct.unpack(">HHL", data[base + 4 + 8 * i:base + 12 + 8 * i])
            kind = struct.unpack(">H", data[base + offset:base + offset + 2])[0]
            score = {(3, 10): 3, (0, 4): 3, (3, 1): 2, (0, 3): 2}.get((platform, encoding), 0 if platform == 0 else -1)
            if kind in (4, 12) and score > rank:
                best, rank = (base + offset, kind), score
        if best is None:
            raise ShapeError(f"{self.path.name} has no letters I can look up.")
        at, kind = best
        out: Dict[int, int] = {}
        if kind == 12:
            for i in range(min(struct.unpack(">L", data[at + 12:at + 16])[0], 20000)):
                first, last, glyph = struct.unpack(">LLL", data[at + 16 + 12 * i:at + 28 + 12 * i])
                for code in range(first, min(last, first + 70000) + 1):
                    out[code] = glyph + code - first
            return out
        n = struct.unpack(">H", data[at + 6:at + 8])[0] // 2
        ends = struct.unpack(f">{n}H", data[at + 14:at + 14 + 2 * n])
        starts = struct.unpack(f">{n}H", data[at + 16 + 2 * n:at + 16 + 4 * n])
        deltas = struct.unpack(f">{n}h", data[at + 16 + 4 * n:at + 16 + 6 * n])
        offsets_at = at + 16 + 6 * n
        offsets = struct.unpack(f">{n}H", data[offsets_at:offsets_at + 2 * n])
        for i in range(n):
            for code in range(starts[i], ends[i] + 1):
                if code == 0xFFFF:
                    continue
                if offsets[i] == 0:
                    glyph = (code + deltas[i]) & 0xFFFF
                else:
                    where = offsets_at + 2 * i + offsets[i] + 2 * (code - starts[i])
                    glyph = struct.unpack(">H", data[where:where + 2])[0] if where + 2 <= len(data) else 0
                    glyph = (glyph + deltas[i]) & 0xFFFF if glyph else 0
                if glyph:
                    out[code] = glyph
        return out

    def _kern(self) -> Dict[Tuple[int, int], int]:
        out: Dict[Tuple[int, int], int] = {}
        if "kern" not in self.tables:
            return out
        at = self.tables["kern"][0]
        version, count = struct.unpack(">HH", self.data[at:at + 4])
        if version != 0 or not count:
            return out
        length, coverage, pairs = struct.unpack(">HHH", self.data[at + 6:at + 12])
        if coverage >> 8 == 0 and coverage & 1:
            for i in range(pairs):
                chunk = self.data[at + 18 + 6 * i:at + 24 + 6 * i]
                if len(chunk) < 6:
                    break
                left, right, value = struct.unpack(">HHh", chunk)
                out[(left, right)] = value
        return out

    def advance(self, glyph: int) -> int:
        at = self.tables["hmtx"][0] + 4 * min(glyph, self.metrics - 1)
        return struct.unpack(">H", self.data[at:at + 2])[0]

    def _where(self, glyph: int) -> Tuple[int, int]:
        loca, glyf = self.tables["loca"][0], self.tables["glyf"][0]
        if self.long:
            a, b = struct.unpack(">LL", self.data[loca + 4 * glyph:loca + 4 * glyph + 8])
        else:
            a, b = (2 * x for x in struct.unpack(">HH", self.data[loca + 2 * glyph:loca + 2 * glyph + 4]))
        return glyf + a, b - a

    def contours(self, glyph: int, depth: int = 0) -> List[List[Tuple[float, float, bool]]]:
        """Each outline of a glyph as (x, y, on the curve?) points, in font units."""
        if glyph >= self.glyphs or depth > 5:
            return []
        at, length = self._where(glyph)
        if length < 10:
            return []
        data = self.data
        count = struct.unpack(">h", data[at:at + 2])[0]
        at += 10
        if count < 0:
            return self._compound(at, depth)
        ends = struct.unpack(f">{count}H", data[at:at + 2 * count])
        at += 2 * count
        at += 2 + struct.unpack(">H", data[at:at + 2])[0]
        total = ends[-1] + 1 if ends else 0
        flags: List[int] = []
        while len(flags) < total:
            flag = data[at]
            at += 1
            flags.append(flag)
            if flag & 8:
                flags += [flag] * data[at]
                at += 1
        axes = []
        for short, same in ((2, 16), (4, 32)):
            value, values = 0, []
            for flag in flags[:total]:
                if flag & short:
                    value += data[at] if flag & same else -data[at]
                    at += 1
                elif not flag & same:
                    value += struct.unpack(">h", data[at:at + 2])[0]
                    at += 2
                values.append(value)
            axes.append(values)
        out, start = [], 0
        for end in ends:
            out.append([(float(axes[0][i]), float(axes[1][i]), bool(flags[i] & 1)) for i in range(start, end + 1)])
            start = end + 1
        return out

    def _compound(self, at: int, depth: int):
        data, out = self.data, []
        while True:
            flags, glyph = struct.unpack(">HH", data[at:at + 4])
            at += 4
            if flags & 1:
                dx, dy = struct.unpack(">hh", data[at:at + 4])
                at += 4
            else:
                dx, dy = struct.unpack(">bb", data[at:at + 2])
                at += 2
            a, b, c, d = 1.0, 0.0, 0.0, 1.0
            if flags & 8:
                a = d = struct.unpack(">h", data[at:at + 2])[0] / 16384
                at += 2
            elif flags & 64:
                a, d = (x / 16384 for x in struct.unpack(">hh", data[at:at + 4]))
                at += 4
            elif flags & 128:
                a, b, c, d = (x / 16384 for x in struct.unpack(">hhhh", data[at:at + 8]))
                at += 8
            if not flags & 2:
                dx = dy = 0                              # placed by matching points: rare, and near enough unmoved
            for contour in self.contours(glyph, depth + 1):
                out.append([(a * x + c * y + dx, b * x + d * y + dy, on) for x, y, on in contour])
            if not flags & 32:
                return out

    def islands(self, char: str, steps: int = 5) -> List[Tuple[List[Point], List[List[Point]]]]:
        """The separate pieces of a letter ("i" has two), each with its holes, in ems."""
        rings = []
        for contour in self.contours(self.map.get(ord(char), 0)):
            ring = simplified(flattened(contour, steps), self.em * 0.0005)
            if len(ring) >= 3 and abs(area(ring)) > self.em * self.em * 1e-6:
                rings.append([(x / self.em, y / self.em) for x, y in ring])
        rings.sort(key=lambda r: -abs(area(r)))
        # Inside an even number of others: solid. Odd: a hole in the smallest one round it.
        out: List[Tuple[List[Point], List[List[Point]]]] = []
        solid: List[int] = []
        for i, ring in enumerate(rings):
            around = [j for j in range(i) if inside(ring[0], rings[j])]
            if len(around) % 2 == 0:
                solid.append(i)
                out.append((ring, []))
            else:
                parent = max(j for j in around)
                if parent in solid:
                    out[solid.index(parent)][1].append(ring)
        return out


def flattened(contour: List[Tuple[float, float, bool]], steps: int = 5) -> List[Point]:
    """TrueType's curves as short straight lines. Two curve handles in a row have a point between them."""
    n = len(contour)
    if n < 2:
        return []
    full: List[Tuple[float, float, bool]] = []
    for i, (x, y, on) in enumerate(contour):
        px, py, pon = contour[i - 1]
        if not on and not pon:
            full.append(((x + px) / 2, (y + py) / 2, True))
        full.append((x, y, on))
    first = next((i for i, p in enumerate(full) if p[2]), 0)
    full = full[first:] + full[:first]
    out: List[Point] = []
    i, n = 0, len(full)
    while i < n:
        x, y, on = full[i]
        if on:
            out.append((x, y))
            i += 1
            continue
        (ax, ay), (bx, by, _) = out[-1], full[(i + 1) % n]
        for s in range(1, steps):
            t = s / steps
            out.append(((1 - t) ** 2 * ax + 2 * t * (1 - t) * x + t * t * bx, (1 - t) ** 2 * ay + 2 * t * (1 - t) * y + t * t * by))
        i += 1
    return out


# What people call a style -> font files, first found wins (Windows, then what Linux and Macs have).
FONTS: Dict[str, Tuple[str, ...]] = {
    "bold": ("arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf", "FreeSansBold.ttf"),
    "block": ("ariblk.ttf", "impact.ttf", "Arial Black.ttf", "Impact.ttf"),
    "round": ("ARLRDBD.TTF", "comicbd.ttf", "Arial Rounded Bold.ttf", "Comic Sans MS Bold.ttf"),
    "fun": ("comicbd.ttf", "ARLRDBD.TTF", "Comic Sans MS Bold.ttf"),
    "serif": ("georgiab.ttf", "timesbd.ttf", "DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf", "Georgia Bold.ttf"),
    "script": ("segoescb.ttf", "segoeprb.ttf", "Brush Script.ttf"),
    "typewriter": ("courbd.ttf", "consolab.ttf", "DejaVuSansMono-Bold.ttf", "LiberationMono-Bold.ttf", "Courier New Bold.ttf"),
}


def font_folders() -> List[Path]:
    home = Path.home()
    return [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts", home / "AppData/Local/Microsoft/Windows/Fonts",
            Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path("/Library/Fonts"), Path("/System/Library/Fonts/Supplemental")]


@lru_cache(maxsize=16)
def font(style: str = "bold") -> Font:
    wanted = [*FONTS.get(style, ()), *FONTS["bold"]]
    folders = [f for f in font_folders() if f.is_dir()]
    for name in dict.fromkeys(wanted):
        for folder in folders:
            places = [folder / name] if "Windows" in folder.parts or folder.name == "Fonts" else list(folder.rglob(name))[:1]
            for path in places:
                if path.is_file():
                    try:
                        return Font(path)
                    except (ShapeError, OSError, struct.error):
                        continue
    raise ShapeError("There's no font here that I can cut letters from.")


def can_write(text: str, style: str = "bold") -> Tuple[str, str]:
    """(what of this can be cut in that font, the characters that can't)."""
    f = font(style)
    kept = "".join(c for c in text if c == " " or (ord(c) in f.map and f.contours(f.map[ord(c)])))
    return re.sub(r" +", " ", kept).strip(), "".join(dict.fromkeys(c for c in text if c not in kept and not c.isspace()))


@lru_cache(maxsize=64)
def letters(text: str, style: str = "bold") -> Tuple[Letter, ...]:
    """Each letter of one line in its place, in ems, the baseline at y = 0."""
    f, x, before, out = font(style), 0.0, None, []
    for char in text:
        glyph = f.map.get(ord(char), 0)
        if before is not None:
            x += f.kerning.get((before, glyph), 0) / f.em
        moved = [([(a + x, b) for a, b in outer], [[(a + x, b) for a, b in h] for h in holes]) for outer, holes in f.islands(char)]
        if moved:
            xs = [p[0] for outer, _ in moved for p in outer]
            out.append(Letter(char, moved, min(xs), max(xs)))
        x += f.advance(glyph) / f.em
        before = glyph
    return tuple(out)


@lru_cache(maxsize=64)
def text_mesh(text: str, style: str = "bold") -> Mesh:
    """One line of letters, one em = 1, thickness 1, in place (baseline at y = 0)."""
    pieces = [extrude(outer, holes) for letter in letters(text, style) for outer, holes in letter.islands]
    if not pieces:
        raise ShapeError("There are no letters in that.")
    return joined(pieces)
