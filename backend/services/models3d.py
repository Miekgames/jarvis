"""3D models from a sentence (2.0.2): "make me a 3D model of a rocket".

JARVIS's own AI designs the model out of simple shapes -- boxes, spheres, cylinders, cones,
rings, capsules, wedges, pyramids, domes -- each with a size, a place, a turn and a colour.
Everything after that is plain code, not the model's say-so:

  * the design is checked (known shapes, sane sizes, at most MAX_PARTS parts) and stood on
    the ground, centred;
  * parts left floating (touching nothing) are named back to the model once to fix;
  * the mesh is built here (numpy), and written as STL (millimetres, Z up -- what 3D printer
    slicers expect), OBJ with colours (metres, Y up) and GLB (glTF 2.0 binary, metres, Y up --
    games, Blender, the viewer in the app).

The look is low-poly: good for game props, toys and printable things; not realistic faces or
animals. Changing a model ("make the fins red") hands the model the current design and the
change, and keeps the last versions for undo. Nothing is downloaded and no code is run.

Models live in data/models3d/<id>.json; saving copies the files to Documents\\JARVIS 3D Models.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import struct
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import numpy as np

from ..core.events import bus
from ..core.util import new_id, now_iso

logger = logging.getLogger("jarvis.models3d")

MAX_PARTS = 80
MAX_MODELS = 200
KEEP_VERSIONS = 10
SIZE_MIN, SIZE_MAX = 0.05, 500.0          # centimetres, per side of a part
PLACE_MAX = 1000.0
SEGMENTS, RINGS = 32, 16                  # round shapes
FORMATS = ("stl", "obj", "glb")

SHAPES = ("box", "sphere", "cylinder", "cone", "torus", "capsule", "wedge", "pyramid", "dome")
_ALIASES = {
    "cube": "box", "cuboid": "box", "block": "box", "rectangle": "box", "plank": "box", "slab": "box",
    "ball": "sphere", "ellipsoid": "sphere", "orb": "sphere",
    "tube": "cylinder", "rod": "cylinder", "disc": "cylinder", "disk": "cylinder", "pipe": "cylinder",
    "column": "cylinder", "pole": "cylinder",
    "ring": "torus", "donut": "torus", "doughnut": "torus",
    "pill": "capsule",
    "ramp": "wedge", "prism": "wedge", "triangle": "wedge",
    "hemisphere": "dome", "half sphere": "dome", "half-sphere": "dome",
    "frustum": "cone", "spike": "cone",
}
_COLOURS = {
    "red": "#d63a3a", "green": "#3fa34d", "blue": "#3a6fd6", "yellow": "#f2c230", "orange": "#ef8a2b",
    "purple": "#8a4fd0", "pink": "#ef7fb4", "white": "#f2f2f2", "black": "#222222", "grey": "#8a8f98",
    "gray": "#8a8f98", "silver": "#c0c4cc", "gold": "#d4a82a", "brown": "#7a4f2a", "wood": "#9a6a3a",
    "cyan": "#38c6d9", "teal": "#2a9d8f", "navy": "#24346b",
}
DEFAULT_COLOUR = "#9aa3ad"


class ModelError(Exception):
    """Something the owner should hear, as it is."""


def default_folder() -> Path:
    return Path.home() / "Documents" / "JARVIS 3D Models"


# ======================================================================================
# shapes: each fills the unit box [-0.5, 0.5]^3, as triangles wound outward
# ======================================================================================

def _quad_grid(points: np.ndarray, rows: int, cols: int, wrap: bool = True) -> List[Tuple[int, int, int]]:
    """Triangles between rows of `cols` points (row-major)."""
    tris = []
    for r in range(rows - 1):
        for c in range(cols if wrap else cols - 1):
            a, b = r * cols + c, r * cols + (c + 1) % cols
            d, e = a + cols, b + cols
            tris += [(a, d, b), (b, d, e)]
    return tris


def _fan(center: int, ring: List[int]) -> List[Tuple[int, int, int]]:
    return [(center, ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring))]


def _orient(vertices: np.ndarray, faces: np.ndarray, refs: np.ndarray) -> np.ndarray:
    """Wind every triangle outward: its normal points away from its reference point."""
    tri = vertices[faces]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = np.linalg.norm(normal, axis=1)
    keep = area > 1e-12
    faces, tri, normal, refs = faces[keep], tri[keep], normal[keep], refs[keep]
    outward = np.einsum("ij,ij->i", normal, tri.mean(axis=1) - refs) < 0
    faces = faces.copy()
    faces[outward] = faces[outward][:, [0, 2, 1]]
    return faces


def _convex(vertices: np.ndarray, faces: List[Tuple[int, int, int]], center=(0.0, 0.0, 0.0)):
    faces_arr = np.array(faces, dtype=np.int64)
    refs = np.tile(np.array(center, dtype=float), (len(faces_arr), 1))
    return vertices, _orient(vertices, faces_arr, refs)


def _box():
    v = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)], dtype=float)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
             (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return _convex(v, faces)


def _lathe(profile: List[Tuple[float, float]], segments: int = SEGMENTS):
    """A round shape about the y axis from (radius, y) points, bottom to top; ends closed."""
    angles = np.linspace(0, 2 * math.pi, segments, endpoint=False)
    points, rows = [], []
    for radius, y in profile:
        if radius <= 1e-9:
            rows.append([len(points)])
            points.append((0.0, y, 0.0))
        else:
            rows.append(list(range(len(points), len(points) + segments)))
            points += [(radius * math.cos(a), y, radius * math.sin(a)) for a in angles]
    faces: List[Tuple[int, int, int]] = []
    for lower, upper in zip(rows, rows[1:]):
        if len(lower) == 1 and len(upper) == 1:
            continue
        if len(lower) == 1:
            faces += _fan(lower[0], upper)
        elif len(upper) == 1:
            faces += _fan(upper[0], lower)
        else:
            for i in range(segments):
                j = (i + 1) % segments
                faces += [(lower[i], upper[i], lower[j]), (lower[j], upper[i], upper[j])]
    for row, y in ((rows[0], profile[0][1]), (rows[-1], profile[-1][1])):
        if len(row) > 1:                                   # cap an open end
            points.append((0.0, y, 0.0))
            faces += _fan(len(points) - 1, row)
    v = np.array(points, dtype=float)
    # Outward from the axis, at the height of the triangle (the caps: from the middle).
    faces_arr = np.array(faces, dtype=np.int64)
    centroids = v[faces_arr].mean(axis=1)
    refs = np.zeros_like(centroids)
    refs[:, 1] = np.clip(centroids[:, 1], profile[0][1] + 1e-6, profile[-1][1] - 1e-6)
    tri = v[faces_arr]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    flat = np.abs(normal[:, 1]) > 0.999 * np.linalg.norm(normal, axis=1)
    refs[flat] = [0.0, (profile[0][1] + profile[-1][1]) / 2, 0.0]
    return v, _orient(v, faces_arr, refs)


def _sphere():
    profile = [(0.5 * math.sin(t), -0.5 * math.cos(t)) for t in np.linspace(0, math.pi, RINGS + 1)]
    return _lathe(profile)


def _dome():
    # Flat at the bottom (y = -0.5), round up to the top (y = 0.5): a ball's upper half, stretched to fill.
    side = [(0.5 * math.cos(t), -0.5 + math.sin(t)) for t in np.linspace(0, math.pi / 2, RINGS // 2 + 1)]
    return _lathe([(0.0, -0.5)] + side)


def _tube(top: float = 1.0):
    top = min(max(top, 0.0), 1.0)
    return _lathe([(0.0, -0.5), (0.5, -0.5), (0.5 * top, 0.5)] + ([] if top <= 1e-9 else [(0.0, 0.5)]))


def _capsule():
    cap = RINGS // 2
    lower = [(0.5 * math.sin(t), -0.25 - 0.25 * math.cos(t)) for t in np.linspace(0, math.pi / 2, cap + 1)]
    upper = [(0.5 * math.cos(t), 0.25 + 0.25 * math.sin(t)) for t in np.linspace(0, math.pi / 2, cap + 1)]
    return _lathe(lower + upper)


def _wedge():
    v = np.array([[-.5, -.5, -.5], [.5, -.5, -.5], [-.5, .5, -.5],
                  [-.5, -.5, .5], [.5, -.5, .5], [-.5, .5, .5]], dtype=float)
    faces = [(0, 1, 2), (3, 5, 4), (0, 3, 4), (0, 4, 1), (0, 2, 5), (0, 5, 3), (1, 4, 5), (1, 5, 2)]
    return _convex(v, faces, center=(-1 / 6, -1 / 6, 0.0))


def _pyramid():
    v = np.array([[-.5, -.5, -.5], [.5, -.5, -.5], [.5, -.5, .5], [-.5, -.5, .5], [0, .5, 0]], dtype=float)
    faces = [(0, 1, 2), (0, 2, 3), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)]
    return _convex(v, faces, center=(0.0, -0.25, 0.0))


def _torus(hole: float = 0.4):
    hole = min(max(hole, 0.05), 0.9)
    r = (0.5 - hole / 2) / 2                       # tube radius, across
    major = 0.5 - r
    rows = []
    phis = np.linspace(0, 2 * math.pi, RINGS, endpoint=False)
    thetas = np.linspace(0, 2 * math.pi, SEGMENTS, endpoint=False)
    for theta in thetas:
        rows += [((major + r * math.cos(p)) * math.cos(theta), 0.5 * math.sin(p),
                  (major + r * math.cos(p)) * math.sin(theta)) for p in phis]
    v = np.array(rows, dtype=float)
    faces = np.array(_quad_grid(v, SEGMENTS + 1, RINGS)[: SEGMENTS * RINGS * 2], dtype=np.int64) % len(v)
    centroids = v[faces].mean(axis=1)
    angle = np.arctan2(centroids[:, 2], centroids[:, 0])
    refs = np.stack([major * np.cos(angle), np.zeros_like(angle), major * np.sin(angle)], axis=1)
    return v, _orient(v, faces, refs)


def unit_shape(shape: str, top: float = 1.0, hole: float = 0.4):
    if shape == "box":
        return _box()
    if shape == "sphere":
        return _sphere()
    if shape == "dome":
        return _dome()
    if shape == "cylinder":
        return _tube(top)
    if shape == "cone":
        return _tube(0.0 if top >= 1.0 else top)
    if shape == "capsule":
        return _capsule()
    if shape == "wedge":
        return _wedge()
    if shape == "pyramid":
        return _pyramid()
    if shape == "torus":
        return _torus(hole)
    raise ModelError(f"There's no “{shape}” shape.")


def _rotation(turn: List[float]) -> np.ndarray:
    ax, ay, az = (math.radians(t) for t in turn)
    rx = np.array([[1, 0, 0], [0, math.cos(ax), -math.sin(ax)], [0, math.sin(ax), math.cos(ax)]])
    ry = np.array([[math.cos(ay), 0, math.sin(ay)], [0, 1, 0], [-math.sin(ay), 0, math.cos(ay)]])
    rz = np.array([[math.cos(az), -math.sin(az), 0], [math.sin(az), math.cos(az), 0], [0, 0, 1]])
    return rz @ ry @ rx


# Which way a round part points ("axis"): its upright y turned onto that axis, before sizing, so "size"
# is always the part's final width, height and depth -- easier for a small model than working out turns.
AXES = ("y", "-y", "x", "-x", "z", "-z")
_AXIS_TURN = {"y": [0, 0, 0], "-y": [180, 0, 0], "z": [90, 0, 0], "-z": [-90, 0, 0], "x": [0, 0, -90],
              "-x": [0, 0, 90]}
POINTED = ("cylinder", "cone", "capsule", "torus", "pyramid", "dome")


def part_mesh(part: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    """(vertices in cm, faces) of one part, in place."""
    v, f = unit_shape(part["shape"], part.get("top", 1.0 if part["shape"] != "cone" else 0.0), part.get("hole", 0.4))
    if part.get("axis", "y") != "y":
        v = v @ _rotation(_AXIS_TURN[part["axis"]]).T
    v = v * np.array(part["size"], dtype=float)
    v = v @ _rotation(part.get("turn") or [0, 0, 0]).T
    return v + np.array(part.get("at") or [0, 0, 0], dtype=float), f


def build(spec: Dict[str, Any]) -> List[Tuple[np.ndarray, np.ndarray, str]]:
    return [(*part_mesh(part), part["color"]) for part in spec["parts"]]


# ======================================================================================
# checking a design
# ======================================================================================

def _number(value: Any, what: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ModelError(f"{what} isn't a number.")
    if not math.isfinite(number):
        raise ModelError(f"{what} isn't a number.")
    return number


def _triple(value: Any, what: str, default: Optional[List[float]] = None) -> List[float]:
    if value is None and default is not None:
        return list(default)
    if isinstance(value, (int, float)):
        value = [value, value, value]
    if isinstance(value, dict):
        value = [value.get("x", value.get("w", value.get("width"))), value.get("y", value.get("h", value.get("height"))),
                 value.get("z", value.get("d", value.get("depth")))]
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ModelError(f"{what} should be three numbers.")
    return [_number(v, what) for v in value]


def _colour(value: Any) -> str:
    text = str(value or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", text):
        return text
    if re.fullmatch(r"#[0-9a-f]{3}", text):
        return "#" + "".join(c * 2 for c in text[1:])
    return _COLOURS.get(text, DEFAULT_COLOUR)


def clean_spec(raw: Any) -> Dict[str, Any]:
    """A design as JARVIS keeps it, or ModelError saying what's wrong with it."""
    if not isinstance(raw, dict):
        raise ModelError("The design isn't a model.")
    parts_in = raw.get("parts")
    if not isinstance(parts_in, list) or not parts_in:
        raise ModelError("The design has no parts.")
    if len(parts_in) > MAX_PARTS:
        raise ModelError(f"The design has {len(parts_in)} parts; at most {MAX_PARTS}.")
    parts = []
    for index, item in enumerate(parts_in, 1):
        if not isinstance(item, dict):
            raise ModelError(f"Part {index} isn't a part.")
        shape = str(item.get("shape") or item.get("type") or "").strip().lower()
        shape = _ALIASES.get(shape, shape)
        if shape not in SHAPES:
            raise ModelError(f"Part {index} is a “{shape or 'nothing'}”; the shapes are {', '.join(SHAPES)}.")
        size = _triple(item.get("size", item.get("dimensions", item.get("scale"))), f"Part {index}'s size")
        size = [min(max(abs(s), SIZE_MIN), SIZE_MAX) for s in size]
        at = _triple(item.get("at", item.get("position", item.get("center", item.get("pos")))), f"Part {index}'s place",
                     [0, 0, 0])
        if any(abs(a) > PLACE_MAX for a in at):
            raise ModelError(f"Part {index} is placed {max(abs(a) for a in at):.0f} cm away; at most {PLACE_MAX:.0f}.")
        turn = _triple(item.get("turn", item.get("rotation", item.get("rotate"))), f"Part {index}'s turn", [0, 0, 0])
        part: Dict[str, Any] = {
            "name": re.sub(r"\s+", " ", str(item.get("name") or f"part {index}")).strip()[:40] or f"part {index}",
            "shape": shape, "size": [round(s, 3) for s in size], "at": [round(a, 3) for a in at],
            "turn": [round(t % 360, 2) for t in turn],
            "color": _colour(item.get("color", item.get("colour"))),
        }
        if shape in ("cylinder", "cone") and item.get("top") is not None:
            part["top"] = round(min(max(_number(item["top"], f"Part {index}'s top"), 0.0), 1.0), 3)
        if shape == "torus" and item.get("hole") is not None:
            part["hole"] = round(min(max(_number(item["hole"], f"Part {index}'s hole"), 0.05), 0.9), 3)
        axis = str(item.get("axis") or "y").strip().lower().replace("+", "")
        if axis not in AXES:
            raise ModelError(f"Part {index} points along “{axis}”; the axes are {', '.join(AXES)}.")
        if shape in POINTED and axis != "y":
            part["axis"] = axis
        parts.append(part)
    title = re.sub(r"\s+", " ", str(raw.get("title") or "3D model")).strip()[:80] or "3D model"
    return {"title": title, "units": "cm", "parts": parts}


def _boxes(spec: Dict[str, Any]) -> List[Tuple[np.ndarray, np.ndarray]]:
    out = []
    for part in spec["parts"]:
        v, _ = part_mesh(part)
        out.append((v.min(axis=0), v.max(axis=0)))
    return out


def ground(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Stood on the ground (lowest point at y = 0) and centred over the middle."""
    boxes = _boxes(spec)
    low = np.min([b[0] for b in boxes], axis=0)
    high = np.max([b[1] for b in boxes], axis=0)
    shift = np.array([-(low[0] + high[0]) / 2, -low[1], -(low[2] + high[2]) / 2])
    for part in spec["parts"]:
        part["at"] = [round(a + s, 3) for a, s in zip(part["at"], shift)]
    return spec


def dimensions(spec: Dict[str, Any]) -> List[float]:
    boxes = _boxes(spec)
    low = np.min([b[0] for b in boxes], axis=0)
    high = np.max([b[1] for b in boxes], axis=0)
    return [round(float(h - l), 1) for l, h in zip(low, high)]


MEASURES = {"height": 1, "width": 0, "depth": 2}
UNITS_CM = {"mm": 0.1, "cm": 1.0, "m": 100.0, "in": 2.54}


def resized(spec: Dict[str, Any], cm: float, measure: str = "longest") -> Dict[str, Any]:
    """The same model, scaled evenly so its height (or width, depth, longest side) is exactly `cm`.

    Plain arithmetic, not the AI: every part's size and place times one factor, then stood on the
    ground again. Refused when a part would end up smaller or bigger than JARVIS builds."""
    if not cm or cm <= 0:
        raise ModelError("Say a size, e.g. “make it 10 cm tall”.")
    dims = dimensions(spec)
    index = MEASURES.get(measure, max(range(3), key=lambda i: dims[i]))
    now = dims[index]
    if now <= 0:
        raise ModelError("It has no size that way to scale from.")
    factor = cm / now
    scaled = json.loads(json.dumps(spec))
    for part in scaled["parts"]:
        size = [s * factor for s in part["size"]]
        if min(size) < SIZE_MIN:
            raise ModelError(f"At {cm:g} cm, “{part['name']}” would be thinner than {SIZE_MIN * 10:g} mm. "
                             "Try a bigger size.")
        if max(size) > SIZE_MAX:
            raise ModelError(f"At {cm:g} cm, “{part['name']}” would be over {SIZE_MAX / 100:g} m. Try a smaller size.")
        at = [a * factor for a in part["at"]]
        if any(abs(a) > PLACE_MAX for a in at):
            raise ModelError(f"At {cm:g} cm the model would be too big to build. Try a smaller size.")
        part["size"], part["at"] = [round(s, 3) for s in size], [round(a, 3) for a in at]
    return ground(scaled)


def floating(spec: Dict[str, Any]) -> List[str]:
    """Names of parts that touch nothing joined to the biggest piece (by their boxes)."""
    boxes = _boxes(spec)
    if len(boxes) < 2:
        return []
    span = max(dimensions(spec)) or 1.0
    slack = max(span * 0.02, 0.2)
    count = len(boxes)
    links = [[] for _ in range(count)]
    for i in range(count):
        for j in range(i + 1, count):
            (lo1, hi1), (lo2, hi2) = boxes[i], boxes[j]
            if np.all(lo1 <= hi2 + slack) and np.all(lo2 <= hi1 + slack):
                links[i].append(j)
                links[j].append(i)
    seen, groups = set(), []
    for start in range(count):
        if start in seen:
            continue
        group, todo = [], [start]
        seen.add(start)
        while todo:
            node = todo.pop()
            group.append(node)
            for other in links[node]:
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        groups.append(group)
    groups.sort(key=lambda g: (-sum(np.prod(boxes[i][1] - boxes[i][0]) for i in g), g[0]))
    return [spec["parts"][i]["name"] for g in groups[1:] for i in g]


def turned_whole(spec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """When every part has the same turn, the model often meant "turn the whole thing" (a sword laid down)
    but placed the parts as if it weren't turned. The same design with the places turned too, or None."""
    turns = {tuple(part["turn"]) for part in spec["parts"]}
    if any(part.get("axis", "y") != "y" for part in spec["parts"]):
        return None
    if len(turns) != 1 or not any(next(iter(turns))):
        return None
    rotation = _rotation(list(next(iter(turns))))
    copy = json.loads(json.dumps(spec))
    for part in copy["parts"]:
        part["at"] = [round(float(a), 3) for a in rotation @ np.array(part["at"], dtype=float)]
    return ground(copy)


def triangles(spec: Dict[str, Any]) -> int:
    return int(sum(len(f) for _, f, _ in build(spec)))


# ======================================================================================
# designing with the model
# ======================================================================================

DESIGN_SYSTEM = (
    "You design simple 3D models out of basic shapes, like low-poly game art or a 3D-printable toy.\n"
    "Reply with ONE JSON object and nothing else:\n"
    '{"title": "short name", "parts": [{"name": "...", "shape": "...", "size": [w, h, d], "at": [x, y, z], '
    '"turn": [x, y, z], "color": "#rrggbb"}]}\n'
    "Units are centimetres. Y is up and the model stands on the ground at y = 0. \"at\" is the CENTRE of the "
    "part's box; \"size\" is how wide (x), tall (y) and deep (z) the part's box is. Every shape fills its box.\n"
    "Shapes: box; sphere (a ball when w = h = d); cylinder; cone (\"top\": 0.5 makes a cut-off cone); capsule (a "
    "pill); torus (a ring; \"hole\": 0.5 is how much of it is hole); pyramid (square base, point); dome (half a "
    "ball, flat side down); wedge (a ramp: tall at -x, nothing at +x).\n"
    "\"axis\" says which way a cylinder, cone, capsule, pyramid or dome points, or which way a torus's hole goes: "
    "\"y\" (up, the default), \"-y\" (down), \"x\", \"-x\", \"z\" or \"-z\". The size stays the final box: a log "
    "lying along z is {\"shape\": \"cylinder\", \"axis\": \"z\", \"size\": [10, 10, 80]}; a wheel facing sideways "
    "is {\"shape\": \"cylinder\", \"axis\": \"x\", \"size\": [8, 30, 30]}. \"turn\" (degrees about x, y and z) "
    "is only for slants; leave it out otherwise.\n"
    "Rules: 4 to 40 parts. Every part touches or overlaps another: nothing floats. Real-world proportions. Name "
    "every part. A few colours that suit the thing.\n"
    "Tips: fins, wings and blades are thin boxes or wedges sunk a little into the body they hang from (a wedge's "
    "tall side is at -x: turn it about y by 0, 90, 180 or 270 so that side faces the body). Windows, buttons "
    "and eyes are thin parts half sunk into the surface they sit on. Long bodies (a plane, a fish, a car) lie "
    "along z, nose at +z. Tall things (swords, towers) stand along y.\n"
    'Example, a small table: {"title": "Table", "parts": ['
    '{"name": "top", "shape": "box", "size": [80, 4, 50], "at": [0, 72, 0], "color": "#8b5a2b"}, '
    '{"name": "front left leg", "shape": "cylinder", "size": [5, 70, 5], "at": [-35, 35, -20], "color": "#6b4423"}, '
    '{"name": "front right leg", "shape": "cylinder", "size": [5, 70, 5], "at": [35, 35, -20], "color": "#6b4423"}, '
    '{"name": "back left leg", "shape": "cylinder", "size": [5, 70, 5], "at": [-35, 35, 20], "color": "#6b4423"}, '
    '{"name": "back right leg", "shape": "cylinder", "size": [5, 70, 5], "at": [35, 35, 20], "color": "#6b4423"}]}'
)

CHANGE_SYSTEM = (
    "You change simple 3D models made of basic shapes. You get the model as JSON and a change to make. Reply with "
    "the WHOLE changed model as ONE JSON object in the same form, and nothing else. Keep every part the change "
    "doesn't touch exactly as it is. Units are centimetres, Y is up, \"at\" is the centre of a part's box, "
    "\"size\" its final width, height and depth, \"axis\" which way a round part points (y, -y, x, -x, z, -z), "
    "\"turn\" degrees about x, y and z for slants. Shapes: " + ", ".join(SHAPES) + ". "
    "Parts must touch or overlap: nothing floats."
)

Ask = Callable[..., Awaitable[str]]


def parse_design(reply: str) -> Dict[str, Any]:
    text = (reply or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ModelError("The design came back without a model in it.")
    try:
        raw = json.loads(text[start:end + 1])
    except ValueError:
        # Small models sometimes leave a trailing comma.
        try:
            raw = json.loads(re.sub(r",\s*([}\]])", r"\1", text[start:end + 1]))
        except ValueError:
            raise ModelError("The design came back garbled.")
    return clean_spec(raw)


async def _ask(ask: Ask, prompt: str, system: str) -> str:
    # A new design may wander a little; a change (or a fix) should leave everything else alone.
    temperature = 0.3 if system == DESIGN_SYSTEM else 0.1
    try:
        return await ask(prompt, system=system, purpose="fast", temperature=temperature, max_tokens=4000)
    except Exception as exc:
        raise ModelError(f"No AI model could design it just now ({str(exc)[:160]}). Try again once one is running.") \
            from exc


async def _settle(ask: Ask, first_prompt: str, system: str) -> Tuple[Dict[str, Any], List[str]]:
    """Ask; if the reply can't be used, ask again saying why; then fix floating parts once."""
    last, spec = "", None
    for _ in range(2):
        prompt = first_prompt + (f"\nYour last reply couldn't be used ({last}). Reply with the JSON object only."
                                 if last else "")
        try:
            spec = parse_design(await _ask(ask, prompt, system))
            break
        except ModelError as exc:
            if "No AI model" in str(exc):
                raise
            last = str(exc)
    if spec is None:
        raise ModelError(f"I couldn't design that ({last}).")
    spec = ground(spec)
    loose = floating(spec)
    whole = turned_whole(spec) if loose else None
    if whole is not None and len(floating(whole)) < len(loose):
        spec, loose = whole, floating(whole)
    if loose:
        fix = (f"Here is the model:\n{json.dumps(spec)}\nThese parts float, touching nothing: {', '.join(loose[:12])}. "
               "Move them so every part touches or overlaps another (a turn spins a part about its own centre; it "
               "doesn't move it). Reply with the whole model as JSON only.")
        try:
            fixed = ground(parse_design(await _ask(ask, fix, CHANGE_SYSTEM)))
            if len(floating(fixed)) < len(loose) and fixed["parts"]:
                spec, loose = fixed, floating(fixed)
        except ModelError:
            logger.info("fixing the floating parts didn't work; keeping the first design")
    return spec, loose


async def design(ask: Ask, description: str) -> Tuple[Dict[str, Any], List[str]]:
    wanted = re.sub(r"\s+", " ", (description or "").strip())[:500]
    if len(wanted) < 2:
        raise ModelError("Say what to make, e.g. “a 3D model of a rocket”.")
    return await _settle(ask, f"Design a 3D model of: {wanted}", DESIGN_SYSTEM)


async def redesign(ask: Ask, spec: Dict[str, Any], change: str) -> Tuple[Dict[str, Any], List[str]]:
    wanted = re.sub(r"\s+", " ", (change or "").strip())[:500]
    if len(wanted) < 2:
        raise ModelError("Say what to change, e.g. “make the fins red”.")
    current = {"title": spec["title"], "parts": spec["parts"]}
    return await _settle(ask, f"The model:\n{json.dumps(current)}\nThe change: {wanted}", CHANGE_SYSTEM)


# ======================================================================================
# files
# ======================================================================================

def _rgb(colour: str) -> Tuple[float, float, float]:
    return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))   # type: ignore[return-value]


def _linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _flat(meshes) -> Tuple[np.ndarray, np.ndarray]:
    """All triangles as (n, 3, 3) corners and (n, 3) unit normals."""
    tris = np.concatenate([v[f] for v, f, _ in meshes]) if meshes else np.zeros((0, 3, 3))
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    return tris, normal / np.where(length == 0, 1, length)


def to_stl(spec: Dict[str, Any]) -> bytes:
    """Binary STL in millimetres with Z up, the way 3D printer slicers read it."""
    tris, _ = _flat(build(spec))
    tris = tris * 10.0
    tris = np.stack([tris[..., 0], -tris[..., 2], tris[..., 1]], axis=-1)   # Y up -> Z up (a proper turn)
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    normal /= np.where(np.linalg.norm(normal, axis=1, keepdims=True) == 0, 1,
                       np.linalg.norm(normal, axis=1, keepdims=True))
    header = f"JARVIS 3D model: {spec['title']}".encode("ascii", "replace")[:80].ljust(80, b" ")
    records = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    records["n"], records["v"] = normal, tris
    return header + struct.pack("<I", len(tris)) + records.tobytes()


def to_obj(spec: Dict[str, Any], mtl_name: str = "") -> Tuple[str, str]:
    """(OBJ text, MTL text): metres, Y up; each part its own object, coloured by material and by vertex."""
    lines = [f"# JARVIS 3D model: {spec['title']}", "# units: metres, Y up"]
    if mtl_name:
        lines.append(f"mtllib {mtl_name}")
    materials: Dict[str, str] = {}
    mtl = [f"# colours for {spec['title']}"]
    offset = 1
    for part, (v, f, colour) in zip(spec["parts"], build(spec)):
        r, g, b = _rgb(colour)
        if colour not in materials:
            materials[colour] = f"colour_{len(materials) + 1}"
            mtl += [f"newmtl {materials[colour]}", f"Kd {r:.4f} {g:.4f} {b:.4f}", "Ka 0 0 0", "Ks 0.1 0.1 0.1",
                    "Ns 20", "d 1"]
        name = materials[colour]
        lines.append(f"o {re.sub(r'[^A-Za-z0-9_-]+', '_', part['name']) or 'part'}")
        lines.append(f"usemtl {name}")
        lines += [f"v {x / 100:.5f} {y / 100:.5f} {z / 100:.5f} {r:.4f} {g:.4f} {b:.4f}" for x, y, z in v]
        lines += [f"f {a + offset} {b_ + offset} {c + offset}" for a, b_, c in f]
        offset += len(v)
    return "\n".join(lines) + "\n", "\n".join(mtl) + "\n"


def to_glb(spec: Dict[str, Any]) -> bytes:
    """glTF 2.0 binary, metres, Y up: one mesh, one flat-shaded primitive per colour."""
    by_colour: Dict[str, List] = {}
    for mesh in build(spec):
        by_colour.setdefault(mesh[2], []).append(mesh)
    blob = bytearray()
    views, accessors, primitives, materials = [], [], [], []
    for colour, meshes in by_colour.items():
        tris, normals = _flat(meshes)
        positions = (tris / 100.0).reshape(-1, 3).astype("<f4")
        per_vertex = np.repeat(normals, 3, axis=0).astype("<f4")
        index = len(materials)
        r, g, b = _rgb(colour)
        materials.append({"name": colour, "pbrMetallicRoughness": {
            "baseColorFactor": [_linear(r), _linear(g), _linear(b), 1.0], "metallicFactor": 0.0, "roughnessFactor": 0.8}})
        for array, extra in ((positions, {"min": positions.min(axis=0).tolist(), "max": positions.max(axis=0).tolist()}),
                             (per_vertex, {})):
            views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": array.nbytes, "target": 34962})
            blob += array.tobytes()
            while len(blob) % 4:
                blob += b"\0"
            accessors.append({"bufferView": len(views) - 1, "componentType": 5126, "count": len(array),
                              "type": "VEC3", **extra})
        primitives.append({"attributes": {"POSITION": len(accessors) - 2, "NORMAL": len(accessors) - 1},
                           "material": index, "mode": 4})
    document = {"asset": {"version": "2.0", "generator": "JARVIS"}, "scene": 0, "scenes": [{"nodes": [0]}],
                "nodes": [{"mesh": 0, "name": spec["title"]}], "meshes": [{"name": spec["title"], "primitives": primitives}],
                "materials": materials, "accessors": accessors, "bufferViews": views,
                "buffers": [{"byteLength": len(blob)}]}
    text = json.dumps(document, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(blob), 0x004E4942) + bytes(blob)
    return struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body


def preview_png(spec: Dict[str, Any], size: int = 480, yaw: float = 35.0, pitch: float = 22.0) -> bytes:
    """A picture of the model from three-quarters on (flat-shaded, transparent background) -- for the
    list, the chat and the phone. Drawn back to front, which is plenty for a thumbnail."""
    from io import BytesIO

    from PIL import Image

    meshes = build(spec)
    tris, normals = _flat(meshes)
    colours = np.concatenate([np.tile(np.array(_rgb(c)), (len(f), 1)) for _, f, c in meshes])
    a, b = math.radians(yaw), math.radians(pitch)
    turn_y = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    turn_x = np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]])
    view = turn_x @ turn_y
    seen = tris @ view.T
    facing = (normals @ view.T)[:, 2] > 0
    light = np.array([0.45, 0.85, 0.6])
    light /= np.linalg.norm(light)
    shade = 0.38 + 0.62 * np.clip(normals @ light, 0, 1)
    scale = 2                                                    # drawn twice the size, then smoothed down
    canvas = size * scale
    flat = seen[:, :, :2].reshape(-1, 2)
    low, high = flat.min(axis=0), flat.max(axis=0)
    span = float(max(high - low)) or 1.0
    fit = canvas * 0.86 / span
    middle = (low + high) / 2
    # A depth buffer, so overlapping parts hide each other properly (nearer = larger z).
    screen = np.empty_like(seen)
    screen[..., 0] = canvas / 2 + (seen[..., 0] - middle[0]) * fit
    screen[..., 1] = canvas / 2 - (seen[..., 1] - middle[1]) * fit
    screen[..., 2] = seen[..., 2]
    depth = np.full((canvas, canvas), -np.inf)
    pixels = np.zeros((canvas, canvas, 4), dtype=np.uint8)
    fills = (np.clip(colours * shade[:, None], 0, 1) * 255).astype(np.uint8)
    for index in np.nonzero(facing)[0]:
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = screen[index]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(area) < 1e-9:
            continue
        left, right = max(int(min(x0, x1, x2)), 0), min(int(max(x0, x1, x2)) + 1, canvas)
        top, bottom = max(int(min(y0, y1, y2)), 0), min(int(max(y0, y1, y2)) + 1, canvas)
        if left >= right or top >= bottom:
            continue
        px, py = np.meshgrid(np.arange(left, right) + 0.5, np.arange(top, bottom) + 0.5)
        w0 = ((x1 - px) * (y2 - py) - (x2 - px) * (y1 - py)) / area
        w1 = ((x2 - px) * (y0 - py) - (x0 - px) * (y2 - py)) / area
        w2 = 1 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        z = w0 * z0 + w1 * z1 + w2 * z2
        window = depth[top:bottom, left:right]
        nearer = inside & (z > window)
        window[nearer] = z[nearer]
        pixels[top:bottom, left:right][nearer] = (*fills[index], 255)
    image = Image.fromarray(pixels, "RGBA").resize((size, size), Image.LANCZOS)
    out = BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def _title(text: str) -> str:
    """A model's name as the owner gave it: one line, at most 80 characters."""
    return re.sub(r"\s+", " ", (text or "")).strip(" .!?\"'“”‘’")[:80].strip()


def _safe_name(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _-]+", "", title).strip()[:60] or "model"


# ======================================================================================
# the shelf of models
# ======================================================================================

class Models3D:
    def __init__(self, data_dir: Path, ask: Optional[Ask] = None, activity=None):
        self.root = Path(data_dir) / "models3d"
        self.ask = ask
        self.activity = activity
        self._lock_made: Optional[asyncio.Lock] = None   # made on first use, inside the loop (3.9)
        self.folder: Callable[[], Path] = default_folder
        self._pictures: Dict[str, bytes] = {}          # previews, until the model changes

    @property
    def _lock(self) -> asyncio.Lock:
        if self._lock_made is None:
            self._lock_made = asyncio.Lock()
        return self._lock_made

    # -- storage -----------------------------------------------------------------------
    def _path(self, model_id: str) -> Path:
        if not re.fullmatch(r"m3d_[A-Za-z0-9_-]{4,40}", model_id or ""):
            raise ModelError("There's no such model.")
        return self.root / f"{model_id}.json"

    def _read(self, model_id: str) -> Dict[str, Any]:
        try:
            return json.loads(self._path(model_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ModelError("There's no such model.")

    def _write(self, record: Dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(record["id"])
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(record, indent=1), encoding="utf-8")
        temp.replace(path)
        self._pictures.pop(record["id"], None)
        bus.publish("models3d.changed", {"id": record["id"]}, source="models3d")

    def _summary(self, record: Dict[str, Any]) -> Dict[str, Any]:
        spec = record["spec"]
        return {"id": record["id"], "title": spec["title"], "parts": len(spec["parts"]), "asked": record["asked"],
                "updated": record["updated"], "size_cm": dimensions(spec), "versions": len(record.get("history") or []),
                "floating": record.get("floating") or []}

    async def list(self) -> List[Dict[str, Any]]:
        if not self.root.exists():
            return []
        out = []
        for path in self.root.glob("m3d_*.json"):
            try:
                out.append(self._summary(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError):
                logger.warning("unreadable 3D model %s", path.name)
        return sorted(out, key=lambda m: m["updated"], reverse=True)

    async def get(self, model_id: str) -> Dict[str, Any]:
        record = self._read(model_id)
        return {**self._summary(record), "spec": record["spec"], "triangles": triangles(record["spec"])}

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        """By name ("the rocket"), or the latest for "it"/"that"/"the model"/nothing."""
        models = await self.list()
        if not models:
            return None
        said = re.sub(r"\b(?:the|my|a|an|that|this|3d|model|models|of|one)\b", " ", (words or "").lower())
        wanted = set(re.findall(r"[a-z0-9]+", said)) - {"it", "last", "latest", "new", "newest"}
        if not wanted:
            return models[0]
        best, score = None, 0.0
        for model in models:
            title = set(re.findall(r"[a-z0-9]+", model["title"].lower()))
            asked = set(re.findall(r"[a-z0-9]+", self._read(model["id"]).get("asked", "").lower()))
            found = len(wanted & (title | asked)) / len(wanted)
            if found >= 0.5:
                # "the rocket": the one called exactly that, and the original rather than its copy.
                found += (0.25 if title == wanted else 0.0) - (0.1 if "copy" in title and "copy" not in wanted else 0.0)
            if found > score:
                best, score = model, found
        return best if score >= 0.5 else None

    # -- making and changing -----------------------------------------------------------
    async def make(self, description: str) -> Dict[str, Any]:
        if self.ask is None:
            raise ModelError("There's no AI model here to design it.")
        if len(await self.list()) >= MAX_MODELS:
            raise ModelError(f"There are {MAX_MODELS} models already; delete some first.")
        spec, loose = await design(self.ask, description)
        record = {"id": new_id("m3d"), "asked": description.strip()[:500], "spec": spec, "history": [],
                  "floating": loose, "created": now_iso(), "updated": now_iso()}
        async with self._lock:
            self._write(record)
        if self.activity is not None:
            await self.activity.record(f"Made a 3D model: {spec['title']} ({len(spec['parts'])} parts)",
                                       source="models3d")
        return await self.get(record["id"])

    async def change(self, model_id: str, change: str) -> Dict[str, Any]:
        if self.ask is None:
            raise ModelError("There's no AI model here to change it.")
        record = self._read(model_id)
        spec, loose = await redesign(self.ask, record["spec"], change)
        async with self._lock:
            record = self._read(model_id)
            record["history"] = ([{"spec": record["spec"], "floating": record.get("floating") or [],
                                   "change": change.strip()[:300], "at": now_iso()}] + (record.get("history") or []))[
                                :KEEP_VERSIONS]
            record["spec"], record["floating"], record["updated"] = spec, loose, now_iso()
            self._write(record)
        return await self.get(model_id)

    async def resize(self, model_id: str, cm: float, measure: str = "longest") -> Dict[str, Any]:
        """An exact size, for printing: kept as a version like any change, so it can be undone."""
        async with self._lock:
            record = self._read(model_id)
            spec = resized(record["spec"], float(cm), measure)
            label = f"{cm:g} cm " + {"height": "tall", "width": "wide", "depth": "deep"}.get(measure, "on its longest side")
            record["history"] = ([{"spec": record["spec"], "floating": record.get("floating") or [],
                                   "change": "resized to " + label, "at": now_iso()}] + (record.get("history") or []))[
                                :KEEP_VERSIONS]
            record["spec"], record["updated"] = spec, now_iso()
            self._write(record)
        return await self.get(model_id)

    async def copy(self, model_id: str, title: str = "") -> Dict[str, Any]:
        """A separate copy to try changes on; the original stays as it is."""
        async with self._lock:
            if len(await self.list()) >= MAX_MODELS:
                raise ModelError(f"There are {MAX_MODELS} models already; delete some first.")
            record = self._read(model_id)
            name = _title(title) or f"{record['spec']['title']} (copy)"[:80]
            made = {"id": new_id("m3d"), "asked": record.get("asked", ""), "copied_from": record["id"],
                    "spec": {**json.loads(json.dumps(record["spec"])), "title": name}, "history": [],
                    "floating": list(record.get("floating") or []), "created": now_iso(), "updated": now_iso()}
            self._write(made)
        return await self.get(made["id"])

    async def rename(self, model_id: str, title: str) -> Dict[str, Any]:
        name = _title(title)
        if not name:
            raise ModelError("Say the new name, e.g. “rename the rocket model to Saturn V”.")
        async with self._lock:
            record = self._read(model_id)
            old = record["spec"]["title"]
            record["spec"]["title"], record["updated"] = name, now_iso()
            self._write(record)
        return {**await self.get(model_id), "was": old}

    async def undo(self, model_id: str) -> Dict[str, Any]:
        async with self._lock:
            record = self._read(model_id)
            history = record.get("history") or []
            if not history:
                raise ModelError(f"“{record['spec']['title']}” hasn't been changed, so there's nothing to undo.")
            last = history.pop(0)
            record["spec"], record["floating"], record["history"], record["updated"] = \
                last["spec"], last.get("floating") or [], history, now_iso()
            self._write(record)
        return {**await self.get(model_id), "undone": last.get("change", "")}

    async def delete(self, model_id: str) -> Dict[str, Any]:
        record = self._read(model_id)
        async with self._lock:
            self._path(model_id).unlink(missing_ok=True)
        self._pictures.pop(model_id, None)
        bus.publish("models3d.changed", {"id": model_id, "deleted": True}, source="models3d")
        return {"id": model_id, "title": record["spec"]["title"]}

    async def picture(self, model_id: str) -> bytes:
        """A PNG of the model (kept until it changes)."""
        if model_id not in self._pictures:
            spec = self._read(model_id)["spec"]
            if len(self._pictures) > 50:
                self._pictures.clear()
            self._pictures[model_id] = await asyncio.get_event_loop().run_in_executor(None, preview_png, spec)
        return self._pictures[model_id]

    # -- files ---------------------------------------------------------------------------
    async def export(self, model_id: str, fmt: str) -> Tuple[bytes, str, str]:
        """(bytes, file name, media type)."""
        fmt = (fmt or "").lower().lstrip(".")
        if fmt not in FORMATS:
            raise ModelError(f"I can save 3D models as {', '.join(f.upper() for f in FORMATS)}.")
        spec = self._read(model_id)["spec"]
        name = _safe_name(spec["title"])
        loop = asyncio.get_event_loop()
        if fmt == "stl":
            return await loop.run_in_executor(None, to_stl, spec), f"{name}.stl", "model/stl"
        if fmt == "glb":
            return await loop.run_in_executor(None, to_glb, spec), f"{name}.glb", "model/gltf-binary"
        obj, _ = await loop.run_in_executor(None, to_obj, spec, "")
        return obj.encode("utf-8"), f"{name}.obj", "model/obj"

    async def save(self, model_id: str, formats: Optional[List[str]] = None) -> Dict[str, Any]:
        """The files in Documents\\JARVIS 3D Models\\<title>, on this PC."""
        formats = [f.lower() for f in (formats or list(FORMATS)) if f.lower() in FORMATS] or list(FORMATS)
        spec = self._read(model_id)["spec"]
        name = _safe_name(spec["title"])
        folder = self.folder() / name
        written = []

        def write() -> None:
            folder.mkdir(parents=True, exist_ok=True)
            for fmt in formats:
                if fmt == "stl":
                    (folder / f"{name}.stl").write_bytes(to_stl(spec))
                    written.append(folder / f"{name}.stl")
                elif fmt == "glb":
                    (folder / f"{name}.glb").write_bytes(to_glb(spec))
                    written.append(folder / f"{name}.glb")
                else:
                    obj, mtl = to_obj(spec, f"{name}.mtl")
                    (folder / f"{name}.obj").write_text(obj, encoding="utf-8")
                    (folder / f"{name}.mtl").write_text(mtl, encoding="utf-8")
                    written.extend([folder / f"{name}.obj", folder / f"{name}.mtl"])

        try:
            await asyncio.get_event_loop().run_in_executor(None, write)
        except OSError as exc:
            raise ModelError(f"I couldn't save the files to {folder}: {exc.strerror or exc}.")
        return {"folder": str(folder), "files": [str(p) for p in written]}
