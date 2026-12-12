"""3D models from a sentence (2.0.2): "make me a 3D model of a rocket".

JARVIS's own AI designs the model out of simple shapes -- boxes, spheres, cylinders, cones,
rings, capsules, wedges, pyramids, domes, and since 2.0.3 rounded boxes, turned shapes, bent tubes,
flat cut-outs (star, heart, gear...) and real letters (shapes3d.py) -- each with a size, a place, a turn
and a colour. Words, name plates and keychains need no AI at all: words3d.py.
Everything after that is plain code, not the model's say-so:

  * the design is checked (known shapes, sane sizes, at most MAX_PARTS parts) and stood on
    the ground, centred;
  * parts left floating (touching nothing) are named back to the model once to fix;
  * the mesh is built here (numpy), and written as STL (millimetres, Z up -- what 3D printer
    slicers expect), OBJ with colours (metres, Y up) and GLB (glTF 2.0 binary, metres, Y up --
    games, Blender, the viewer in the app).

The look is a toy's: good for toys, game props and printable things; not realistic faces or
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
import zipfile
from io import BytesIO
from xml.sax.saxutils import escape, quoteattr
from functools import lru_cache
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..core.events import bus
from ..core.util import new_id, now_iso
from . import shapes3d, toys3d, words3d, works3d

logger = logging.getLogger("jarvis.models3d")

MAX_PARTS = 80
MAX_MODELS = 200
KEEP_VERSIONS = 10
SIZE_MIN, SIZE_MAX = 0.05, 500.0          # centimetres, per side of a part
PLACE_MAX = 1000.0
SEGMENTS, RINGS = 32, 16                  # round shapes
FORMATS = ("stl", "3mf", "obj", "glb")

SHAPES = ("box", "sphere", "cylinder", "cone", "torus", "capsule", "wedge", "pyramid", "dome", "roundbox", "plate",
          "turned", "bent", "cutout", "text", "star", "heart", "gear", "crescent", "arrow", "lightning", "cross", "leaf",
          "polygon")
MAX_TEXT = 60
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
    "rounded box": "roundbox", "rounded_box": "roundbox", "round box": "roundbox", "roundedbox": "roundbox",
    "rounded cube": "roundbox", "lathe": "turned", "lathed": "turned", "revolve": "turned", "vase": "turned",
    "egg": "sphere", "bent tube": "bent", "curve": "bent", "curved tube": "bent", "path": "bent", "hook": "bent",
    "outline": "cutout", "extrusion": "cutout", "extrude": "cutout", "letters": "text", "letter": "text", "word": "text",
    "moon": "crescent", "bolt": "lightning", "cog": "gear", "plus": "cross", "hexagon": "polygon", "rounded plate": "plate",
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


_TURNED = [[1.0, 0.0], [1.4, 1.5], [0.6, 3.0], [1.0, 4.0]]             # what "turned" is without a profile: a vase


@lru_cache(maxsize=96)
def _fitted(solids: str) -> Tuple[np.ndarray, np.ndarray]:
    """A part that works3d.py drew: its own outlines, filling the unit box."""
    v, f = works3d.part_mesh(json.loads(solids))
    return shapes3d.to_unit(v), f


def _made_to_size(part: Dict[str, Any]):
    """The shapes that need to know more than top and hole, filling the unit box; None for the plain ones."""
    shape, size = part["shape"], np.array(part["size"], dtype=float)
    if shape == "fitted":
        return _fitted(json.dumps(part["solids"]))
    if shape == "roundbox":
        v, f = shapes3d.rounded_box(size, part.get("round", 0.35))
        return v / size, f
    if shape == "plate":
        short = float(min(size[0], size[1]))
        outer = shapes3d.rounded_plate(size[0], size[1], short / 2 * min(part.get("round", 0.5), 0.98))
        holes = []
        if part.get("ring"):                             # a round hole for a key ring, a fixed share of the plate
            off = {"left": (-size[0] / 2 + short * 0.24, 0.0), "right": (size[0] / 2 - short * 0.24, 0.0),
                   "top": (0.0, size[1] / 2 - short * 0.24)}[part["ring"]]
            holes = [shapes3d.circle(short * 0.12, 28, off)]
        v, f = shapes3d.extrude(outer, holes)
        return v / np.array([size[0], size[1], 1.0]), f
    if shape == "turned":
        profile = [tuple(p) for p in part.get("profile") or _TURNED]
        v, f = shapes3d.lathe(shapes3d.smooth_profile(profile) if part.get("smooth", True) else profile)
        return shapes3d.to_unit(v), f
    if shape == "bent":
        v, f = shapes3d.bent_tube(part.get("points") or [[0, 0, 0], [0, 4, 0], [3, 6, 0]], part.get("thick", 1.0), part.get("end"))
        return shapes3d.to_unit(v), f
    if shape == "cutout":
        return shapes3d.custom_outline([tuple(p) for p in part.get("points") or [[0, 0], [2, 0], [1, 2]]])
    if shape == "text":
        v, f = shapes3d.text_mesh(part.get("text") or "JARVIS", part.get("font") or "bold")
        return shapes3d.to_unit(v), f
    if shape in shapes3d.OUTLINES:
        return shapes3d.outline_mesh(shape, part.get("count", 0), part.get("hole"), bool(part.get("ring")))
    return None


def unit_shape(shape: str, top: float = 1.0, hole: float = 0.4):
    made = _made_to_size({"shape": shape, "size": [1.0, 1.0, 1.0]})
    if made is not None:
        return made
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
POINTED = ("cylinder", "cone", "capsule", "torus", "pyramid", "dome", "turned")


def part_mesh(part: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    """(vertices in cm, faces) of one part, in place."""
    made = _made_to_size(part)
    v, f = made if made is not None else unit_shape(
        part["shape"], part.get("top", 1.0 if part["shape"] != "cone" else 0.0), part.get("hole", 0.4))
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


def nearest(colour: str, palette: Sequence[str]) -> str:
    """The palette colour (hex) that looks closest ("redmean" distance: close enough to the eye, no colour library)."""
    def rgb(hexed: str) -> Tuple[int, int, int]:
        return int(hexed[1:3], 16), int(hexed[3:5], 16), int(hexed[5:7], 16)
    r1, g1, b1 = rgb(_colour(colour))

    def far(other: str) -> float:
        r2, g2, b2 = rgb(other)
        mean = (r1 + r2) / 2
        return (2 + mean / 256) * (r1 - r2) ** 2 + 4 * (g1 - g2) ** 2 + (2 + (255 - mean) / 256) * (b1 - b2) ** 2
    return min((_colour(p) for p in palette), key=far)


def painted(spec: Dict[str, Any], palette: Optional[Sequence[str]]) -> Dict[str, Any]:
    """The model in only these colours ("make it in my colours"); its own colours are kept, to go back to."""
    if not palette:
        return spec
    return {**spec, "parts": [{**p, "color": nearest(p.get("color"), palette)} for p in spec["parts"]]}


def _points(value: Any, what: str, each: int, least: int, most: int) -> List[List[float]]:
    if not isinstance(value, (list, tuple)) or not least <= len(value) <= most:
        raise ModelError(f"{what} should be {least} to {most} points.")
    out = []
    for point in value:
        if not isinstance(point, (list, tuple)) or len(point) != each:
            raise ModelError(f"{what} should be points of {each} numbers.")
        numbers = [round(_number(n, what), 4) for n in point]
        if any(abs(n) > PLACE_MAX for n in numbers):
            raise ModelError(f"{what} go too far out.")
        out.append(numbers)
    return out


def _extras(shape: str, item: Dict[str, Any], what: str) -> Dict[str, Any]:
    """What the shapes of 2.0.3 need besides a size and a place."""
    out: Dict[str, Any] = {}
    if shape in ("roundbox", "plate") and item.get("round") is not None:
        out["round"] = round(min(max(_number(item["round"], f"{what} round"), 0.0), 1.0), 3)
    if shape in ("plate", "heart") and str(item.get("ring") or "").lower() in ("left", "right", "top"):
        out["ring"] = "top" if shape == "heart" else str(item["ring"]).lower()
    if shape in ("star", "gear", "polygon") and item.get("count") is not None:
        out["count"] = int(min(max(_number(item["count"], f"{what} count"), 3), 40))
    if shape == "gear" and item.get("hole") is not None:
        out["hole"] = round(min(max(_number(item["hole"], f"{what} hole"), 0.0), 0.7), 3)
    if shape == "turned":
        profile = _points(item.get("profile", item.get("points")), f"{what} profile", 2, 2, 24)
        if profile[0][1] > profile[-1][1]:
            profile.reverse()
        height = profile[0][1]
        for point in profile:                            # bottom to top, never back down
            height = point[1] = max(height, point[1])
            point[0] = abs(point[0])
        if max(p[0] for p in profile) < 0.01 or profile[-1][1] - profile[0][1] < 0.01:
            raise ModelError(f"{what} profile is flat; it goes [radius, height] from the bottom to the top.")
        out["profile"] = profile
        if item.get("smooth") is False:
            out["smooth"] = False
    if shape == "cutout":
        out["points"] = _points(item.get("points", item.get("outline")), f"{what} outline", 2, 3, 80)
    if shape == "bent":
        out["points"] = _points(item.get("points", item.get("path")), f"{what} path", 3, 2, 16)
        out["thick"] = round(min(max(_number(item.get("thick", item.get("thickness", 1)), f"{what} thickness"), 0.05), 200), 3)
        if item.get("end") is not None:
            out["end"] = round(min(max(_number(item["end"], f"{what} end"), 0.02), 200), 3)
    if shape == "text":
        font = str(item.get("font") or "bold").strip().lower()
        font = font if font in shapes3d.FONTS else "bold"
        words, _ = shapes3d.can_write(re.sub(r"\s+", " ", str(item.get("text") or "")).strip()[:MAX_TEXT], font)
        if not words:
            raise ModelError(f"{what} text has no letters I can make.")
        out.update(text=words, font=font)
    return out


def _other_side(part: Dict[str, Any]) -> Dict[str, Any]:
    """The same part on the other side of the middle (x = 0): the right arm for a left one."""
    twin = json.loads(json.dumps(part))
    twin["at"] = [-part["at"][0], part["at"][1], part["at"][2]]
    x, y, z = part["turn"]
    if part["shape"] == "text":                          # letters stay readable
        twin["turn"] = [x, -y % 360, -z % 360]
    elif part["shape"] in ("wedge", "cutout", *shapes3d.OUTLINES):
        # These are the same front and back, so their mirror image is them turned half round.
        twin["turn"] = [-x % 360, (180 - y) % 360, -z % 360]
    else:
        twin["turn"] = [x, -y % 360, -z % 360]
        if part["shape"] == "bent":
            twin["points"] = [[-p[0], p[1], p[2]] for p in part["points"]]
        if part.get("ring") in ("left", "right"):
            twin["ring"] = "right" if part["ring"] == "left" else "left"
        axis = {"x": "-x", "-x": "x"}.get(part.get("axis", "y"))
        if axis:
            twin["axis"] = axis
    if re.search(r"\b(?:left|right)\b", part["name"], re.I):
        swap = {"left": "right", "right": "left", "Left": "Right", "Right": "Left"}
        twin["name"] = re.sub(r"\b(?:left|right)\b", lambda m: swap.get(m.group(0), m.group(0)), part["name"], flags=re.I)
    else:
        part["name"], twin["name"] = f"left {part['name']}"[:40], f"right {part['name']}"[:40]
    return twin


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
        extras = _extras(shape, item, f"Part {index}'s")
        sized, placed = item.get("size", item.get("dimensions", item.get("scale"))), \
            item.get("at", item.get("position", item.get("center", item.get("pos"))))
        if shape == "bent" and not (sized and placed):       # its path says where it is and how big
            try:
                path, _ = shapes3d.bent_tube(extras["points"], extras["thick"], extras.get("end"))
            except shapes3d.ShapeError as exc:
                raise ModelError(f"Part {index}: {exc}")
            low, high = path.min(axis=0), path.max(axis=0)
            sized, placed = (high - low).tolist(), ((low + high) / 2).tolist()
        size = _triple(sized, f"Part {index}'s size")
        size = [min(max(abs(s), SIZE_MIN), SIZE_MAX) for s in size]
        if shape == "text":                                  # letters fit in the box; they aren't stretched to it
            letters, _ = shapes3d.text_mesh(extras["text"], extras["font"])
            wide, high_ = (float(n) for n in np.ptp(letters, axis=0)[:2])
            fit = min(size[0] / wide, size[1] / high_)
            size = [max(wide * fit, SIZE_MIN), max(high_ * fit, SIZE_MIN), size[2]]
        at = _triple(placed, f"Part {index}'s place", [0, 0, 0])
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
        part.update(extras)
        try:
            _made_to_size(part)
        except shapes3d.ShapeError as exc:
            raise ModelError(f"Part {index}: {exc}")
        parts.append(part)
        if item.get("mirror") in (True, "true", "x", "yes", 1) and abs(part["at"][0]) > 0.01:
            parts.append(_other_side(part))
    if len(parts) > MAX_PARTS:
        raise ModelError(f"The design has {len(parts)} parts with the mirrored ones; at most {MAX_PARTS}.")
    title = re.sub(r"\s+", " ", str(raw.get("title") or "3D model")).strip()[:80] or "3D model"
    return {"title": title, "units": "cm", "parts": parts, **({"flat": True} if raw.get("flat") is True else {})}


def _boxes(spec: Dict[str, Any]) -> List[Tuple[np.ndarray, np.ndarray]]:
    out = []
    for part in spec["parts"]:
        if part["shape"] == "fitted" and not any(part["turn"]):      # known without building it
            at, half = np.array(part["at"], dtype=float), np.array(part["size"], dtype=float) / 2
            out.append((at - half, at + half))
            continue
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
SCALE_MIN, SCALE_MAX = 0.05, 20.0          # "twice as big", "half the size": by how much at most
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


def _near_triangles(points: np.ndarray, tri: np.ndarray, within: float) -> bool:
    """Whether any point is within `within` of any of the triangles (T, 3, 3)."""
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    ab, ac = b - a, c - a
    n = np.cross(ab, ac)
    nn = np.einsum("ij,ij->i", n, n)
    flat = nn > 1e-18
    d00, d01, d11 = np.einsum("ij,ij->i", ab, ab), np.einsum("ij,ij->i", ab, ac), np.einsum("ij,ij->i", ac, ac)
    det = np.where(np.abs(d00 * d11 - d01 * d01) > 1e-18, d00 * d11 - d01 * d01, 1.0)

    def segment(p, s, e):
        se = e - s
        t = np.clip(np.einsum("pti,ti->pt", p[:, None, :] - s, se) / np.maximum(np.einsum("ij,ij->i", se, se), 1e-18), 0, 1)
        return np.linalg.norm(p[:, None, :] - (s + t[..., None] * se), axis=2)

    for start in range(0, len(points), 256):
        p = points[start:start + 256]
        ap = p[:, None, :] - a                                          # (P, T, 3)
        height = np.einsum("pti,ti->pt", ap, n) / np.sqrt(np.where(flat, nn, 1.0))
        d20, d21 = np.einsum("pti,ti->pt", ap, ab), np.einsum("pti,ti->pt", ap, ac)
        v, w = (d11 * d20 - d01 * d21) / det, (d00 * d21 - d01 * d20) / det
        over = flat & (v >= 0) & (w >= 0) & (v + w <= 1)                 # straight above or below the face
        near = np.where(over, np.abs(height), np.minimum(np.minimum(segment(p, a, b), segment(p, b, c)), segment(p, c, a)))
        if (near <= within).any():
            return True
    return False


def _inside_any(mesh: Tuple[np.ndarray, np.ndarray], points: np.ndarray) -> bool:
    if not len(points):
        return False
    return bool(_inside(mesh, points).any())


def _touch(one: Tuple[np.ndarray, np.ndarray], other: Tuple[np.ndarray, np.ndarray], slack: float) -> bool:
    """Whether two closed shapes overlap or come within `slack` of each other: points along the edges of each,
    where the two could meet, inside the other or near its faces."""
    meet_low = np.maximum(one[0].min(axis=0), other[0].min(axis=0)) - slack
    meet_high = np.minimum(one[0].max(axis=0), other[0].max(axis=0)) + slack
    step = slack / 2
    found = []
    for (v, f), (ov, of) in ((one, other), (other, one)):
        tri = v[f]
        here = np.all((tri.max(axis=1) >= meet_low) & (tri.min(axis=1) <= meet_high), axis=1)
        points = [v[np.all((v >= meet_low) & (v <= meet_high), axis=1)]]
        for s, e in ((0, 1), (1, 2), (2, 0)):                          # along the long edges, `step` apart
            start, end = tri[here][:, s], tri[here][:, e]
            many = np.ceil(np.linalg.norm(end - start, axis=1) / step).astype(int)
            if len(many) and many.max() > 1:
                cut = np.concatenate([np.arange(1, k) / k for k in many if k > 1])
                which = np.repeat(np.arange(len(many)), np.maximum(many - 1, 0))
                points.append(start[which] + cut[:, None] * (end[which] - start[which]))
        points = np.unique(np.round(np.concatenate(points), 5), axis=0)
        points = points[np.all((points >= meet_low) & (points <= meet_high), axis=1)]
        if len(points):
            found.append((points, (ov, of)))
            if _inside_any((ov, of), points[:: max(1, len(points) // 48)]):      # overlapping: the usual case
                return True
    for points, (ov, of) in found:
        otri = ov[of]
        theirs = np.all((otri.max(axis=1) >= meet_low - slack) & (otri.min(axis=1) <= meet_high + slack), axis=1)
        if theirs.any() and _near_triangles(points, otri[theirs], slack):
            return True
        if _inside_any((ov, of), points[:: max(1, len(points) // 400)]):
            return True
    return False


def floating(spec: Dict[str, Any]) -> List[str]:
    """Names of parts that touch nothing joined to the biggest piece: their boxes first, then their real shapes."""
    boxes = _boxes(spec)
    if len(boxes) < 2:
        return []
    span = max(dimensions(spec)) or 1.0
    slack = max(span * 0.02, 0.2)
    count = len(boxes)
    links = [[] for _ in range(count)]
    meshes: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}

    def mesh(i: int) -> Tuple[np.ndarray, np.ndarray]:
        if i not in meshes:
            meshes[i] = part_mesh(spec["parts"][i])
        return meshes[i]

    for i in range(count):
        for j in range(i + 1, count):
            (lo1, hi1), (lo2, hi2) = boxes[i], boxes[j]
            if not (np.all(lo1 <= hi2 + slack) and np.all(lo2 <= hi1 + slack)):
                continue
            # Print-in-place pieces are apart on purpose (they move): for them the boxes say enough.
            if spec["parts"][i]["shape"] == "fitted" or spec["parts"][j]["shape"] == "fitted" \
                    or _touch(mesh(i), mesh(j), slack):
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
    "You design 3D models out of shapes: toys, props and things to 3D print, with the charm of a good wooden or "
    "vinyl toy.\n"
    "Reply with ONE JSON object and nothing else:\n"
    '{"title": "short name", "parts": [{"name": "...", "shape": "...", "size": [w, h, d], "at": [x, y, z], '
    '"color": "#rrggbb"}]}\n'
    "Units are centimetres. Y is up, the front faces +z, and the model stands on the ground at y = 0. \"at\" is the "
    "CENTRE of the part's box; \"size\" is how wide (x), tall (y) and deep (z) the part's box is. Every shape fills "
    "its box.\n"
    "Shapes: sphere (a ball, or an egg when stretched); roundbox (a box with soft edges, \"round\": 0.1 a little to "
    "1 very); box; cylinder; cone (\"top\": 0.5 makes a cut-off cone); capsule (a pill); torus (a ring; \"hole\": "
    "0.5 is how much of it is hole); dome (half a ball, flat side down); pyramid; wedge (a ramp: tall at -x, nothing "
    "at +x).\n"
    "turned: round like a vase, bottle or chess piece, from \"profile\": [[radius, height], ...] bottom to top.\n"
    "bent: a round tube along a curve, for tails, trunks, necks, handles, arms and smiles: \"points\": [[x, y, z], "
    "...] where it goes, \"thick\": cm, \"end\": cm at the far end (a tail's thin tip). It has no size or at.\n"
    "Flat ones, facing +z, d is how thick: star, heart, gear, polygon (\"count\" points, teeth or sides), crescent, "
    "arrow, lightning, cross, leaf; cutout (your own: \"points\": [[x, y], ...] in order round the edge); text "
    "(\"text\": \"HI\", real letters, \"font\": bold, block, round, fun, serif, script or typewriter).\n"
    "\"axis\" says which way a cylinder, cone, capsule, turned shape, pyramid or dome points, or which way a torus's "
    "hole goes: \"y\" (up, the default), \"-y\" (down), \"x\", \"-x\", \"z\" or \"-z\". The size stays the final "
    "box: a wheel facing sideways is {\"shape\": \"cylinder\", \"axis\": \"x\", \"size\": [2, 6, 6]}. \"turn\" "
    "(degrees about x, y and z) is only for slants and for facing a flat shape another way ([0, 90, 0] faces it "
    "sideways).\n"
    "\"mirror\": true makes the same part on the other side too (x becomes -x): give an arm, a leg, an eye, an ear, "
    "a wing or a wheel once, at a positive x.\n"
    "Rules: 8 to 40 parts, the more it needs the more it gets. Every part overlaps another a little: nothing floats, "
    "and nothing only just touches. Name every part. Three to five colours that go together.\n"
    "What makes a toy look right: a clear silhouette; a head a bit too big; soft shapes (sphere, roundbox, capsule, "
    "turned) for living things; eyes as a white sphere with a smaller black one in front of it, both half sunk into "
    "the face; small details in a second colour (a belly, a stripe, hubcaps, buttons, a door); feet or wheels flat on "
    "the ground. Long things (a plane, a fish, a car, an animal on four legs) lie along z, nose at +z. Tall things "
    "stand along y."
)

CHANGE_SYSTEM = (
    "You change 3D models made of shapes. You get the model as JSON and a change to make. Reply with ONE JSON object "
    "and nothing else, with ONLY what is different: {\"change\": [{\"name\": \"a part that's there\", ...the fields that "
    "change}], \"add\": [new parts, whole], \"remove\": [\"names of parts\"]}. Leave out every part that stays as it is. "
    "Work out where new parts go from the parts around them. Units are centimetres, Y is up, the front faces +z, \"at\" is the centre of a "
    "part's box, \"size\" its final width, height and depth, \"axis\" which way a round part points (y, -y, x, -x, z, "
    "-z), \"turn\" degrees about x, y and z for slants. Shapes: " + ", ".join(SHAPES) + ". A bent tube has \"points\" "
    "[[x, y, z], ...] and \"thick\" instead of size and at; text has \"text\" and \"font\". \"mirror\": true on a new "
    "part makes it on the other side too. Parts must touch or overlap: nothing floats."
)


def for_the_ai(spec: Dict[str, Any]) -> Dict[str, Any]:
    """The design as the AI writes them: a bent tube by where it goes."""
    parts = []
    for part in spec["parts"]:
        part = json.loads(json.dumps(part))
        if part["shape"] == "bent":
            raw, _ = shapes3d.bent_tube(part["points"], part["thick"], part.get("end"))
            low, high = raw.min(axis=0), raw.max(axis=0)
            grow = np.array(part["size"]) / np.where(high - low < 1e-9, 1.0, high - low)
            turn = _rotation(part["turn"])
            part["points"] = [[round(float(n), 2) for n in turn @ ((np.array(p) - (low + high) / 2) * grow) + np.array(part["at"])]
                              for p in part["points"]]
            by = float(np.median(grow))
            part["thick"] = round(part["thick"] * by, 3)
            if part.get("end") is not None:
                part["end"] = round(part["end"] * by, 3)
            for gone in ("size", "at"):
                part.pop(gone)
            part["turn"] = [0, 0, 0]
        if not any(part["turn"]):
            part.pop("turn")
        parts.append(part)
    return {"title": spec["title"], "parts": parts}


Ask = Callable[..., Awaitable[str]]


def edited(spec: Dict[str, Any], raw: Dict[str, Any]) -> Dict[str, Any]:
    """The model with the AI's changes put in (or the whole model, when that's what it sent)."""
    if isinstance(raw.get("parts"), list):
        return clean_spec({"title": spec["title"], **raw})
    parts = for_the_ai(spec)["parts"]

    def listed(key: str) -> List[Any]:
        value = raw.get(key) or []
        return value if isinstance(value, list) else [value]

    def called(name: Any) -> List[Dict[str, Any]]:
        wanted = str(name.get("name") if isinstance(name, dict) else name or "").strip().lower()
        found = [p for p in parts if p["name"].lower() == wanted]
        if not found:
            raise ModelError(f"there's no part called “{wanted[:40]}”")
        return found

    if not any(listed(key) for key in ("change", "add", "remove")):
        raise ModelError("nothing was changed")
    for change in listed("change"):
        if not isinstance(change, dict):
            raise ModelError("a change should be an object with the part's name")
        same = called(change)
        for part in same if set(change) <= {"name", "color", "colour"} else same[:1]:
            part.update({k: v for k, v in change.items() if k not in ("name", "new_name")})
    gone = [part for name in listed("remove") for part in called(name)]
    parts = [p for p in parts if not any(p is g for g in gone)] + listed("add")
    return clean_spec({"title": raw.get("title") or spec["title"], "parts": parts})


def _json(reply: str) -> Dict[str, Any]:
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
    return raw


def parse_design(reply: str) -> Dict[str, Any]:
    return clean_spec(_json(reply))


async def _ask(ask: Ask, prompt: str, system: str) -> str:
    # A new design may wander a little; a change (or a fix) should leave everything else alone.
    temperature = 0.3 if system == DESIGN_SYSTEM else 0.1
    try:
        if ask is None:
            raise ModelError("none is set up")
        return await ask(prompt, system=system, purpose="fast", temperature=temperature, max_tokens=5000)
    except Exception as exc:
        raise ModelError(f"No AI model could design it just now ({str(exc)[:160]}). Try again once one is running.") \
            from exc


async def _settle(ask: Ask, first_prompt: str, system: str, of: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], List[str]]:
    """Ask; if the reply can't be used, ask again saying why; then fix floating parts once."""
    last, spec = "", None
    for _ in range(2):
        prompt = first_prompt + (f"\nYour last reply couldn't be used ({last}). Reply with the JSON object only."
                                 if last else "")
        try:
            reply = await _ask(ask, prompt, system)
            spec = edited(of, _json(reply)) if of is not None else parse_design(reply)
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
        fix = (f"Here is the model:\n{json.dumps(for_the_ai(spec))}\nThese parts float, touching nothing: {', '.join(loose[:12])}. "
               "Move them so every part touches or overlaps another (a turn spins a part about its own centre; it "
               "doesn't move it).")
        try:
            fixed = ground(edited(spec, _json(await _ask(ask, fix, CHANGE_SYSTEM))))
            if len(floating(fixed)) < len(loose) and fixed["parts"]:
                spec, loose = fixed, floating(fixed)
        except ModelError:
            logger.info("fixing the floating parts didn't work; keeping the first design")
    return spec, loose


def finished(made: Dict[str, Any]) -> Dict[str, Any]:
    """A design from toys3d.py, checked like any other, with the kit's choices kept for changes."""
    spec = ground(clean_spec(made))
    return {**spec, **{key: made[key] for key in ("kit", "missing") if made.get(key)}}


def _remembered(spec: Dict[str, Any]) -> Dict[str, Any]:
    """An earlier version: one that works3d.py builds is its choices (its outlines are big, and they build the same)."""
    return {"title": spec["title"], "works": spec["works"]} if spec.get("works") else spec


# Print beds people say by name: width, depth, height in millimetres (the makers' own figures).
PRINTERS: Dict[str, Tuple[str, Tuple[int, int, int]]] = {
    r"(?:bambu(?:\s*lab)?\s+)?a1\s*mini": ("Bambu Lab A1 mini", (180, 180, 180)),
    r"(?:bambu(?:\s*lab)?\s+)?a1(?!\s*mini)": ("Bambu Lab A1", (256, 256, 256)),
    r"(?:bambu(?:\s*lab)?\s+)?(?:p1s|p1p|x1c|x1\s*carbon|x1e?)": ("Bambu Lab P1/X1", (256, 256, 256)),
    r"(?:prusa\s+)?(?:mk4s?|mk3s?\+?|i3\s*mk3s?)": ("Prusa MK3/MK4", (250, 210, 210)),
    r"prusa\s+mini\+?": ("Prusa MINI", (180, 180, 180)),
    r"(?:creality\s+)?ender[\s-]*3(?:\s*(?:v2|v3\s*se|pro|s1))?": ("Creality Ender 3", (220, 220, 250)),
    r"(?:creality\s+)?k1(?!\s*max)": ("Creality K1", (220, 220, 250)),
}
_BED = re.compile(r"(?P<w>\d{2,3})\s*(?:mm)?\s*(?:x|by|×|\*)\s*(?P<d>\d{2,3})(?:\s*(?:mm)?\s*(?:x|by|×|\*)\s*(?P<h>\d{2,3}))?\s*(?:mm)?", re.I)


def printer_said(text: str) -> Optional[Dict[str, Any]]:
    """{"name", "bed_mm"} from "my printer is a Bambu A1 mini" or "my print bed is 220 by 220"; None if neither."""
    said = " ".join((text or "").lower().split())
    for pattern, (name, bed) in PRINTERS.items():
        if re.search(rf"(?<![\w-]){pattern}(?![\w-])", said):
            return {"name": name, "bed_mm": list(bed)}
    hit = _BED.search(said)
    if hit:
        w, d = int(hit.group("w")), int(hit.group("d"))
        h = int(hit.group("h")) if hit.group("h") else 0
        if 60 <= w <= 1000 and 60 <= d <= 1000 and (not h or 60 <= h <= 1000):
            return {"name": "", "bed_mm": [w, d, h]}
    return None


def on_the_bed_mm(spec: Dict[str, Any]) -> Tuple[float, float, float]:
    """(width, depth, height) in millimetres, lying as the STL does."""
    w, h, d = dimensions(spec)
    return (w * 10, h * 10, d * 10) if spec.get("flat") else (w * 10, d * 10, h * 10)


def _fits(size: Tuple[float, float, float], bed: Sequence[float]) -> str:
    """"straight", "corner" (turned to lie across it), or "" (it doesn't)."""
    a, b, tall = size
    width, depth, height = (float(x) for x in bed)
    if height and tall > height:
        return ""
    if a <= width and b <= depth or a <= depth and b <= width:
        return "straight"
    for degrees in range(1, 90):
        t = math.radians(degrees)
        if a * math.cos(t) + b * math.sin(t) <= width and a * math.sin(t) + b * math.cos(t) <= depth:
            return "corner"
    return ""


def filament_grams(spec: Dict[str, Any]) -> float:
    """Roughly what PLA it takes with usual settings (3 walls, 15% infill): from its volume and surface, not a slicer."""
    volume = area = 0.0
    for v, f, _ in build(spec):
        t = v[f] * 10.0
        cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        volume += abs(float(np.einsum("ij,ij->i", t[:, 0], cross).sum()) / 6)
        area += float(np.linalg.norm(cross, axis=1).sum()) / 2
    shell = min(area * 1.2, volume)
    return (shell + (volume - shell) * 0.15) * 1.24 / 1000


def bed_fit(spec: Dict[str, Any], printer: Dict[str, Any]) -> Dict[str, Any]:
    """{"fits": "straight" / "corner" / "no", "fit_cm": the longest side it can have}; {} with no bed known."""
    bed = printer.get("bed_mm")
    if not bed:
        return {}
    size = on_the_bed_mm(spec)
    fit = _fits(size, bed)
    if fit:
        return {"fits": fit}
    low, high = 0.05, 1.0
    for _ in range(30):
        middle = (low + high) / 2
        if _fits(tuple(x * middle for x in size), bed):
            low = middle
        else:
            high = middle
    return {"fits": "no", "fit_cm": math.floor(max(dimensions(spec)) * low * 10) / 10}


def print_check(spec: Dict[str, Any], printer: Dict[str, Any]) -> str:
    """Whether it fits the owner's printer, and roughly how much filament it takes."""
    size = on_the_bed_mm(spec)
    # Toys are shapes pushed into each other, so their volumes overlap and a sum could be twice the real thing.
    use = f"Roughly {max(1, int(round(filament_grams(spec)))):d} g of filament." if spec.get("works") or spec.get("words") else ""
    bed = printer.get("bed_mm")
    if not bed:
        if max(size[:2]) > 175 or size[2] > 175:               # the smallest usual beds are 180 mm
            return (f"It's {max(size) / 10:g} cm long, too big for some printers: tell me yours (“my printer is a Bambu A1 mini”, "
                    f"“my print bed is 220 by 220”) and I'll check it fits. {use}").strip()
        return use
    use = " " + use if use else ""
    called = printer.get("name") or "your printer"
    found = bed_fit(spec, printer)
    fit = found["fits"]
    if fit == "straight":
        return f"It fits {called}'s bed.{use}"
    if fit == "corner":
        return f"It fits {called}'s bed turned corner to corner (your printer's app can turn it).{use}"
    return (f"It's too big for {called} ({size[0]:.0f} × {size[1]:.0f} × {size[2]:.0f} mm on a {' × '.join(str(int(x)) for x in bed if x)} mm bed). "
            f"Make it {found['fit_cm']:g} cm or smaller on its longest side, e.g. “make it {found['fit_cm']:g} cm long”.{use}")


OVERHANG = math.cos(math.radians(45))      # an underside steeper than 45° from upright prints over air
HANGS_CM2 = 0.3                            # less than this (30 mm²) bridges or droops a little: no supports for that


def hanging(spec: Dict[str, Any]) -> List[str]:
    """The parts with an underside that faces the bed steeply, off the bed and not inside another part: where
    supports go. Standing as the file stands."""
    return list(_hanging(json.dumps(spec["parts"], sort_keys=True)))


@lru_cache(maxsize=64)
def _hanging(parts_json: str) -> Tuple[str, ...]:
    parts = json.loads(parts_json)
    meshes = [part_mesh(p) for p in parts]
    boxes = [(v.min(axis=0), v.max(axis=0)) for v, _ in meshes]
    floor = min(low[1] for low, _ in boxes)
    out: List[str] = []
    for i, (part, (v, f)) in enumerate(zip(parts, meshes)):
        t = v[f]
        cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        length = np.linalg.norm(cross, axis=1)
        centre = t.mean(axis=1)
        down = (cross[:, 1] < -OVERHANG * np.maximum(length, 1e-12)) & (centre[:, 1] > floor + 0.05)
        if not down.any():
            continue
        # Held up: another part is right under it (1.5 mm down is inside that part), so it's inside or resting on it.
        below = centre[down] - np.array([0.0, 0.15, 0.0])
        held = np.zeros(len(below), dtype=bool)
        for j, (low, high) in enumerate(boxes):
            if j == i or held.all():
                continue
            near = ~held & np.all((below >= low - 1e-6) & (below <= high + 1e-6), axis=1)
            if near.any():
                held[near] = _inside(meshes[j], below[near])
        if float(length[down][~held].sum()) / 2 > HANGS_CM2:
            name = str(part.get("name") or part["shape"])
            if name not in out:
                out.append(name)
    return tuple(out)


def _inside(mesh: Tuple[np.ndarray, np.ndarray], points: np.ndarray) -> np.ndarray:
    """Which points are inside a closed mesh: an upward ray from each crosses its surface an odd number of times."""
    v, f = mesh
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    n = np.cross(b - a, c - a)
    upright = np.abs(n[:, 1]) > 1e-12                    # faces seen edge-on from below can't be crossed
    a, b, c, n = a[upright], b[upright], c[upright], n[upright]
    out = np.zeros(len(points), dtype=bool)
    points = points + np.array([1.37e-5, 0.0, 2.91e-5])  # off the edges shapes are cut along
    for start in range(0, len(points), 64):
        p = points[start:start + 64, None, :]            # (P, 1, 3) against (T, 3)
        # Only triangles whose x-z shadow holds the point can be crossed by a vertical ray.
        d1 = (b[:, 0] - a[:, 0]) * (p[..., 2] - a[:, 2]) - (b[:, 2] - a[:, 2]) * (p[..., 0] - a[:, 0])
        d2 = (c[:, 0] - b[:, 0]) * (p[..., 2] - b[:, 2]) - (c[:, 2] - b[:, 2]) * (p[..., 0] - b[:, 0])
        d3 = (a[:, 0] - c[:, 0]) * (p[..., 2] - c[:, 2]) - (a[:, 2] - c[:, 2]) * (p[..., 0] - c[:, 0])
        over = ((d1 > 0) & (d2 > 0) & (d3 > 0)) | ((d1 < 0) & (d2 < 0) & (d3 < 0))
        # Where the ray meets each of those triangles' planes: above the point counts.
        y = a[:, 1] - (n[:, 0] * (p[..., 0] - a[:, 0]) + n[:, 2] * (p[..., 2] - a[:, 2])) / n[:, 1]
        out[start:start + 64] = ((over & (y > p[..., 1])).sum(axis=1) % 2) == 1
    return out


def how_to_print(spec: Dict[str, Any], printer: Optional[Dict[str, Any]] = None) -> str:
    check = print_check(spec, printer or {})
    check = " " + check if check else ""
    if spec.get("works"):
        return works3d.how_to_print(spec["works"]) + check
    if spec.get("flat"):
        return "It's one solid piece and the file lies flat, so it needs no supports." + check
    over = hanging(spec)
    if not over:
        return ("It's one solid piece: nothing on it moves, and nothing hangs out over air steeply, so it should print "
                "standing as it is, without supports." + check)
    named = ", ".join(over[:4]) + (f" and {len(over) - 4} more" if len(over) > 4 else "")
    return (f"It's one solid piece: nothing on it moves. Turn supports on in your printer's app: {named} "
            f"{'hangs' if len(over) == 1 else 'hang'} out over air." + check)


def _left_out(spec: Dict[str, Any]) -> str:
    """Said once, when it's made; not kept."""
    missing = spec.pop("missing", "")
    return f"I couldn't show {missing}." if missing else ""


def on_a_ring(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Small enough for a pocket, with a ring at the top of the middle to hang it by."""
    small = resized(spec, 5.0)
    points = np.concatenate([part_mesh(part)[0] for part in small["parts"]])
    low, high = points.min(axis=0), points.max(axis=0)
    near = np.abs(points - (low + high) / 2) <= np.maximum((high - low) * np.array([0.12, 1.0, 0.18]), 0.05)      # where it hangs level: not a tail
    middle = points[near[:, 0] & near[:, 2]]
    top = (middle if len(middle) else points)[np.argmax((middle if len(middle) else points)[:, 1])]
    small["parts"].append({"name": "key ring", "shape": "torus", "size": [1.3, 1.3, 0.4], "at": [round(float(top[0]), 3), round(float(top[1]) + 0.42, 3), round(float(top[2]), 3)],
                           "turn": [0, 0, 0], "color": "#c0c4cc", "hole": 0.55, "axis": "z"})
    small.pop("kit", None)                                       # a change must keep the ring, and a kit wouldn't
    return {**small, "title": f"{small['title']} keychain"[:80]}


async def _pick(asking: Awaitable[Optional[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """What the AI chose from a kit, built; None when no kit fits (or it chose something that can't be built)."""
    try:
        made = await asking
    except Exception as exc:
        raise ModelError(f"No AI model could design it just now ({str(exc)[:160]}). Try again once one is running.") from exc
    try:
        return finished(made) if made is not None else None
    except (ModelError, KeyError):
        logger.warning("a kit's choices couldn't be built: %s", (made or {}).get("kit"))
        return None


async def design(ask: Ask, description: str) -> Tuple[Dict[str, Any], List[str]]:
    wanted = re.sub(r"\s+", " ", (description or "").strip())[:500]
    if len(wanted) < 2:
        raise ModelError("Say what to make, e.g. “a 3D model of a rocket”.")
    example = toys3d.like(wanted)
    show = (f"\nHere is a good one of something else, for how much detail and how parts join. Make your own, don't copy it:\n"
            f"{json.dumps(example)}\n") if example else ""
    return await _settle(ask, f"{show}Design a 3D model of: {wanted}".lstrip(), DESIGN_SYSTEM)


async def redesign(ask: Ask, spec: Dict[str, Any], change: str) -> Tuple[Dict[str, Any], List[str]]:
    wanted = re.sub(r"\s+", " ", (change or "").strip())[:500]
    if len(wanted) < 2:
        raise ModelError("Say what to change, e.g. “make the fins red”.")
    return await _settle(ask, f"The model:\n{json.dumps(for_the_ai(spec))}\nThe change: {wanted}", CHANGE_SYSTEM, of=spec)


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


def corner_normals(v: np.ndarray, f: np.ndarray, crease: float = 40.0) -> np.ndarray:
    """(n, 3, 3): which way the surface faces at each corner of each triangle. Where neighbours meet at less than
    `crease` degrees they share one, so a ball looks round; a box's edges stay sharp."""
    tris = v[f]
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    normal = normal / np.where(length == 0, 1, length)
    ahead, behind = np.roll(tris, -1, axis=1) - tris, np.roll(tris, 1, axis=1) - tris
    reach = np.linalg.norm(ahead, axis=2) * np.linalg.norm(behind, axis=2)
    angle = np.arccos(np.clip(np.einsum("ijk,ijk->ij", ahead, behind) / np.where(reach == 0, 1, reach), -1, 1)).reshape(-1)
    scale = float(np.ptp(v, axis=0).max()) or 1.0
    spot = np.unique(np.round(v / scale, 6), axis=0, return_inverse=True)[1].reshape(-1)[f].reshape(-1)
    order = np.argsort(spot, kind="stable")
    ranked = spot[order]
    starts = np.flatnonzero(np.r_[True, ranked[1:] != ranked[:-1]])
    counts = np.diff(np.r_[starts, len(ranked)])
    partners = np.repeat(counts, counts)                 # every pair of corners in the same spot
    left = np.repeat(np.arange(len(ranked)), partners)
    right = np.repeat(np.repeat(starts, counts), partners) + np.arange(len(left)) - np.repeat(np.cumsum(partners) - partners, partners)
    one, other = order[left], order[right]
    near = np.einsum("ij,ij->i", normal[one // 3], normal[other // 3]) > math.cos(math.radians(crease))
    one, other = one[near], other[near]
    pull = normal[other // 3] * angle[other][:, None]
    out = np.stack([np.bincount(one, weights=pull[:, k], minlength=len(spot)) for k in range(3)], axis=1)
    length = np.linalg.norm(out, axis=1, keepdims=True)
    out = np.where(length > 1e-9, out / np.where(length == 0, 1, length), np.repeat(normal, 3, axis=0))
    return out.reshape(-1, 3, 3)


def _on_the_bed(spec: Dict[str, Any], v: np.ndarray) -> np.ndarray:
    """Centimetres, Y up -> millimetres, Z up, as a printer's app reads them. A flat thing (a keychain, a name plate)
    lies on its back, letters up, so it prints without supports."""
    v = v * 10.0
    return v if spec.get("flat") else np.column_stack([v[:, 0], -v[:, 2], v[:, 1]])     # Y up -> Z up (a proper turn)


_3MF_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
_3MF_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')


def to_3mf(spec: Dict[str, Any]) -> bytes:
    """3MF, millimetres, Z up, lying like the STL. Unlike an STL it keeps the colours, one part for each, so a
    multi-colour printer's app (Bambu Studio, PrusaSlicer, Orca, Cura) can give each part its own filament."""
    by_colour: Dict[str, List[Tuple[np.ndarray, np.ndarray]]] = {}
    names: Dict[str, List[str]] = {}
    for part, (v, f, colour) in zip(spec["parts"], build(spec)):
        by_colour.setdefault(colour, []).append((_on_the_bed(spec, v), f))
        names.setdefault(colour, []).append(part["name"])
    low = min(float(v[:, 2].min()) for meshes in by_colour.values() for v, _ in meshes)
    colours = list(by_colour)
    objects = []
    for index, colour in enumerate(colours):
        vertices, triangles, offset = [], [], 0
        for v, f in by_colour[colour]:
            vertices += [f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z - low:.4f}"/>' for x, y, z in v.tolist()]
            triangles += [f'<triangle v1="{a + offset}" v2="{b + offset}" v3="{c + offset}"/>' for a, b, c in f.tolist()]
            offset += len(v)
        listed = list(dict.fromkeys(names[colour]))
        name = ", ".join(listed[:4]) + (f" and {len(listed) - 4} more" if len(listed) > 4 else "")
        objects.append(f'<object id="{index + 2}" type="model" name={quoteattr(name)} pid="1" pindex="{index}"><mesh><vertices>'
                       + "".join(vertices) + "</vertices><triangles>" + "".join(triangles) + "</triangles></mesh></object>")
    whole = len(colours) + 2
    if len(colours) > 1:                     # one thing made of coloured parts, not loose things to arrange on the bed
        objects.append(f'<object id="{whole}" type="model" name={quoteattr(spec["title"])}><components>'
                       + "".join(f'<component objectid="{i + 2}"/>' for i in range(len(colours))) + "</components></object>")
    else:
        whole = 2
    r_g_b = ["#{:02X}{:02X}{:02X}FF".format(*(int(round(c * 255)) for c in _rgb(colour))) for colour in colours]
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<metadata name="Title">{escape(spec["title"])}</metadata><metadata name="Application">JARVIS</metadata><resources>'
             '<basematerials id="1">' + "".join(f'<base name={quoteattr(colour)} displaycolor="{rgb}"/>' for colour, rgb in zip(colours, r_g_b))
             + "</basematerials>" + "".join(objects) + f'</resources><build><item objectid="{whole}"/></build></model>')
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", _3MF_TYPES)
        package.writestr("_rels/.rels", _3MF_RELS)
        package.writestr("3D/3dmodel.model", model)
    return out.getvalue()


def to_stl(spec: Dict[str, Any]) -> bytes:
    """Binary STL in millimetres with Z up, the way 3D printer slicers read it. A flat thing (a keychain, a name
    plate) lies on its back, letters up, so it prints without supports."""
    tris, _ = _flat(build(spec))
    tris = tris * 10.0
    if spec.get("flat"):
        tris = tris - np.array([0.0, 0.0, tris[..., 2].min()])
    else:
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
    """glTF 2.0 binary, metres, Y up: one mesh, one primitive per colour, round parts shaded smooth."""
    by_colour: Dict[str, List] = {}
    for mesh in build(spec):
        by_colour.setdefault(mesh[2], []).append(mesh)
    blob = bytearray()
    views, accessors, primitives, materials = [], [], [], []
    for colour, meshes in by_colour.items():
        tris, _ = _flat(meshes)
        positions = (tris / 100.0).reshape(-1, 3).astype("<f4")
        per_vertex = np.concatenate([corner_normals(v, f) for v, f, _ in meshes]).reshape(-1, 3).astype("<f4")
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
    """A picture of the model from three-quarters on (transparent background) -- for the
    list, the chat and the phone."""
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
    smooth = np.concatenate([corner_normals(v, f) for v, f, _ in meshes])
    shade = 0.38 + 0.62 * np.clip(smooth @ light, 0, 1)                  # at each corner; blended across the triangle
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
        lit = (w0 * shade[index, 0] + w1 * shade[index, 1] + w2 * shade[index, 2])[nearer][:, None]
        patch = pixels[top:bottom, left:right]
        patch[nearer] = np.concatenate([np.clip(colours[index] * lit, 0, 1) * 255, np.full((len(lit), 1), 255)], axis=1).astype(np.uint8)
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
        temp.write_text(json.dumps(record, indent=None if record["spec"].get("works") else 1), encoding="utf-8")
        temp.replace(path)
        self._pictures.pop(record["id"], None)
        bus.publish("models3d.changed", {"id": record["id"]}, source="models3d")

    def _summary(self, record: Dict[str, Any]) -> Dict[str, Any]:
        spec = record["spec"]
        return {"id": record["id"], "title": spec["title"], "parts": len(spec["parts"]), "asked": record["asked"],
                "updated": record["updated"], "size_cm": dimensions(spec), "versions": len(record.get("history") or []),
                "floating": record.get("floating") or [], "printed": len(record.get("printed") or []),
                "palette": record.get("palette") or []}

    @staticmethod
    def _shown(record: Dict[str, Any]) -> Dict[str, Any]:
        """The spec as it's seen, saved and printed: in only the colours chosen, if some were."""
        return painted(record["spec"], record.get("palette"))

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
        spec, works = self._shown(record), record["spec"].get("works")
        shown = {**spec, "parts": [{k: v for k, v in p.items() if k != "solids"} for p in spec["parts"]]} if works else spec
        return {**self._summary(record), "spec": shown, "triangles": triangles(spec), "printing": how_to_print(spec, self.printer()),
                **bed_fit(spec, self.printer()),
                **({"can_change": works3d.can_change(works)} if works else {})}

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

    # -- things that work (works3d.py) -------------------------------------------------
    def printer(self) -> Dict[str, Any]:
        """What's known about the owner's printer: {"gap_mm", "name", "bed_mm"}, any of them."""
        try:
            found = json.loads((self.root / "printer.json").read_text(encoding="utf-8"))
            return found if isinstance(found, dict) else {}
        except (OSError, ValueError):
            return {}

    def _keep_printer(self, **changes: Any) -> Dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        now = {**self.printer(), **changes}
        (self.root / "printer.json").write_text(json.dumps(now), encoding="utf-8")
        bus.publish("models3d.changed", {"printer": True}, source="models3d")      # the screen's buttons follow
        return now

    def gap(self) -> float:
        """What to leave between moving parts: what this printer can do, or what most can."""
        try:
            return float(self.printer()["gap_mm"])
        except (KeyError, TypeError, ValueError):
            return works3d.GAP

    @property
    def knows_printer(self) -> bool:
        """Its gap has been found (with the fit test)."""
        return "gap_mm" in self.printer()

    def set_gap(self, mm: float) -> float:
        if not works3d.GAP_MIN <= mm <= works3d.GAP_MAX:
            raise ModelError(f"The gap can be {works3d.GAP_MIN:g} to {works3d.GAP_MAX:g} mm.")
        return self._keep_printer(gap_mm=round(float(mm), 2))["gap_mm"]

    # -- printing it: the filament on the shelf, what was printed (prints3d.py has the words) --------------
    def filaments(self) -> List[Dict[str, Any]]:
        """[{"colour": "white", "material": "PLA", "low": False}]: what the owner said they have."""
        return [f for f in self.printer().get("filaments") or [] if isinstance(f, dict) and f.get("colour") in _COLOURS]

    @staticmethod
    def _spool(have: List[Dict[str, Any]], colour: str, material: str) -> Optional[Dict[str, Any]]:
        return next((f for f in have if f["colour"] == colour and (not material or not f.get("material")
                                                                    or f["material"] == material)), None)

    def set_filaments(self, colours: Sequence[str], material: str = "", add: bool = False) -> List[Dict[str, Any]]:
        """What they have (`add`: as well as what they had, e.g. "I bought blue PETG"); a restock isn't low."""
        colours = [c for c in colours if c in _COLOURS]
        if not colours:
            raise ModelError("Which colours? E.g. “I have black, white and red PLA”.")
        have = self.filaments() if add else []
        for colour in colours:
            spool = self._spool(have, colour, material)
            if spool is None:
                have.append({"colour": colour, "material": material, "low": False})
            else:
                spool["low"] = False
                spool["material"] = material or spool.get("material", "")
        return self._keep_printer(filaments=have[:40])["filaments"]

    def mark_filament(self, colour: str, material: str = "", low: bool = True) -> Dict[str, Any]:
        if colour not in _COLOURS:
            raise ModelError("Which colour? E.g. “I'm out of white PLA”.")
        have = self.filaments()
        spool = self._spool(have, colour, material)
        if spool is None:                                    # one they hadn't mentioned: it's theirs all the same
            spool = {"colour": colour, "material": material, "low": low}
            have.append(spool)
        spool["low"] = low
        self._keep_printer(filaments=have[:40])
        return spool

    async def log_print(self, model_id: str, how: str, said: str = "") -> Dict[str, Any]:
        """They printed it: when, and how it came out ("good", "stuck", "loose", "failed" or "")."""
        async with self._lock:
            record = self._read(model_id)
            entry = {"at": now_iso(), "how": how, "said": " ".join((said or "").split())[:200]}
            record["printed"] = ([entry] + (record.get("printed") or []))[:50]
            self._write(record)
        return {**self._summary(record), "entry": entry}

    async def prints(self, since: str = "") -> List[Dict[str, Any]]:
        """Everything printed since then (UTC ISO; "" = ever), newest first."""
        out = []
        for model in await self.list():
            for entry in self._read(model["id"]).get("printed") or []:
                if entry["at"] >= since:
                    out.append({"id": model["id"], "title": model["title"], **entry})
        return sorted(out, key=lambda e: e["at"], reverse=True)

    async def set_palette(self, model_id: str, colours: Sequence[str]) -> Dict[str, Any]:
        """Only these colours (names or #hex) from now on; none = its own colours again. Not a new version:
        the model's colours stay underneath."""
        palette = []
        for colour in colours:
            if colour not in _COLOURS and not re.fullmatch(r"#[0-9a-fA-F]{6}", str(colour)):
                raise ModelError(f"I don't know the colour “{colour}”.")
            if _colour(colour) not in palette:
                palette.append(_colour(colour))
        async with self._lock:
            record = self._read(model_id)
            if palette:
                record["palette"] = palette
            else:
                record.pop("palette", None)
            record["updated"] = now_iso()                  # the screen draws it again, in these colours
            self._write(record)
        return await self.get(model_id)

    def set_bed_back(self, before: Dict[str, Any]) -> None:
        """Undo set_bed: the bed it had before, or none. The gap stays."""
        if before.get("bed_mm"):
            self.set_bed(before.get("name", ""), before["bed_mm"])
            return
        now = self.printer()
        now.pop("name", None)
        now.pop("bed_mm", None)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "printer.json").write_text(json.dumps(now), encoding="utf-8")

    def set_bed(self, name: str, bed_mm: Sequence[float]) -> Dict[str, Any]:
        width, depth, height = (list(bed_mm) + [0, 0, 0])[:3]
        if not (60 <= width <= 1000 and 60 <= depth <= 1000 and (not height or 60 <= height <= 1000)):
            raise ModelError("Say the bed in millimetres, e.g. “my print bed is 220 by 220”.")
        return self._keep_printer(name=str(name or "")[:40], bed_mm=[int(width), int(depth), int(height or 0)])

    async def make_works(self, choices: Dict[str, Any], asked: str = "", note: str = "") -> Dict[str, Any]:
        """A fidget board, a spinner, a flexi animal: parts that move, printed in place. Plain code, no AI."""
        if len(await self.list()) >= MAX_MODELS:
            raise ModelError(f"There are {MAX_MODELS} models already; delete some first.")
        spec = await self._working(choices)
        return {**await self._keep(asked or spec["title"], spec, []), "how": "works", **({"note": note} if note else {})}

    async def _working(self, choices: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return await asyncio.get_event_loop().run_in_executor(None, lambda: ground(works3d.spec(choices, self.gap())))
        except (works3d.WorksError, shapes3d.ShapeError) as exc:
            raise ModelError(str(exc))

    # -- making and changing -----------------------------------------------------------
    async def make(self, description: str) -> Dict[str, Any]:
        """Something that works when printed, or a toy JARVIS knows by heart, at once; or one from a kit with the AI
        picking; or the AI's own design."""
        try:
            works = works3d.wanted(description)
        except works3d.WorksError as exc:
            raise ModelError(str(exc))
        if works is not None:
            return await self.make_works(works[0], description, works[1])
        if toys3d.VAGUE.fullmatch(" ".join((description or "").split()).strip(" .!?")):
            raise ModelError("What should it be? Say something like “a toy dragon”, “a cat keychain” or “a keychain that says MOM”.")
        hung = toys3d.KEYCHAIN.fullmatch(" ".join((description or "").split()).strip(" .!?"))
        if hung and toys3d.only_a_look(hung.group("b") or ""):
            raise ModelError("A keychain of what? Say something like “a cat keychain” or “a keychain that says MOM”.")
        if hung and (hung.group("a") or hung.group("b")).lower() not in ("heart", "a heart", "star", "a star", "circle", "a circle"):
            (spec, loose), how = await self._one(hung.group("a") or hung.group("b"))
            note = _left_out(spec)
            return {**await self._keep(description, on_a_ring(spec), loose), "how": how, **({"note": note} if note else {})}
        (spec, loose), how = await self._one(description)
        note = _left_out(spec)
        return {**await self._keep(description, spec, loose), "how": how, **({"note": note} if note else {})}

    async def _one(self, description: str) -> Tuple[Tuple[Dict[str, Any], List[str]], str]:
        ready = toys3d.ready_made(description) or toys3d.dressed(description)
        if self.ask is None and ready is None:
            raise ModelError("There's no AI model here to design it.")
        if len(await self.list()) >= MAX_MODELS:
            raise ModelError(f"There are {MAX_MODELS} models already; delete some first.")
        if ready is not None:
            return (finished(ready), []), "by heart"
        if toys3d.could_be_a_kit(description):
            picked = await _pick(toys3d.pick(self.ask, description))
            if picked is not None:
                return (picked, []), "kit"
        near = toys3d.start_from(description)                 # "a dinosaur with sunglasses": our dinosaur, changed
        if near is not None:
            try:
                return await redesign(self.ask, finished(near), f"turn this into: {description.strip()[:400]}"), "changed"
            except ModelError as exc:
                if "No AI model" in str(exc):
                    raise
        return await design(self.ask, description), "designed"

    async def make_words(self, want: "words3d.Wanted", asked: str = "") -> Dict[str, Any]:
        """Letters to hold -- a standing word, a name plate, a keychain. Plain code, no AI."""
        if len(await self.list()) >= MAX_MODELS:
            raise ModelError(f"There are {MAX_MODELS} models already; delete some first.")

        spec, note = await self._letters(want)
        return {**await self._keep(asked or spec["title"], spec, []), "note": note}

    @staticmethod
    async def _letters(want: "words3d.Wanted") -> Tuple[Dict[str, Any], str]:
        def build_it() -> Tuple[Dict[str, Any], str]:
            design_, note = words3d.spec(want)
            made = ground(clean_spec(design_))
            made = resized(made, want.cm, want.measure or "longest") if want.cm else made
            return {**made, "words": dict(want._asdict())}, note.strip()      # kept, so "make it say DAD" needs no AI

        try:
            return await asyncio.get_event_loop().run_in_executor(None, build_it)
        except shapes3d.ShapeError as exc:
            raise ModelError(str(exc))

    async def _keep(self, asked: str, spec: Dict[str, Any], loose: List[str]) -> Dict[str, Any]:
        record = {"id": new_id("m3d"), "asked": asked.strip()[:500], "spec": spec, "history": [],
                  "floating": loose, "created": now_iso(), "updated": now_iso()}
        async with self._lock:
            self._write(record)
        if self.activity is not None:
            await self.activity.record(f"Made a 3D model: {spec['title']} ({len(spec['parts'])} parts)",
                                       source="models3d")
        return await self.get(record["id"])

    async def change(self, model_id: str, change: str) -> Dict[str, Any]:
        record = self._read(model_id)
        words, note = record["spec"].get("words"), ""
        other = words3d.changed(words3d.Wanted(**words), change) if words else None
        if other is not None:
            if other == words3d.Wanted(**words):
                raise ModelError("It's like that already.")
            spec, note = await self._letters(other)
            loose: List[str] = []
            if record["spec"]["title"] != words3d.title(words3d.Wanted(**words)):
                spec["title"] = record["spec"]["title"]              # they named it themselves
        elif record["spec"].get("works"):                            # never the AI: half a millimetre out and it's stuck
            now, loose = record["spec"]["works"], []
            try:
                new = works3d.changed(now, change, self.gap())
            except works3d.WorksError as exc:
                raise ModelError(str(exc))
            if new is None:
                raise ModelError(f"I can't make that change on this one. You can change {works3d.can_change(now)}.")
            if new == now:
                raise ModelError("It's like that already.")
            spec = await self._working(new)
            if record["spec"]["title"] != works3d.title(now):
                spec["title"] = record["spec"]["title"]
            if new["gap"] != now["gap"]:
                note = f"There's now a {new['gap']:g} mm gap around everything that moves."
            elif new.get("items") != now.get("items"):
                note = works3d.left_over(new).strip()
        else:
            kit, spec, loose = record["spec"].get("kit"), None, []
            painted = toys3d.painted(record["spec"], change) if kit else None
            if painted is not None and painted["kit"] == kit:
                raise ModelError("It's like that already.")
            if painted is not None:
                spec = finished(painted)
            elif self.ask is None:
                raise ModelError("There's no AI model here to change it.")
            elif kit:
                spec = await _pick(toys3d.repick(self.ask, kit, record["spec"]["title"], change))
            if spec is not None:
                note = _left_out(spec)
                before = max(dimensions(finished(toys3d.from_kit(kit, record["spec"]["title"]))))
                factor = max(dimensions(record["spec"])) / before            # they may have resized it
                if abs(factor - 1) > 0.02:
                    spec = resized(spec, max(dimensions(spec)) * factor)
            else:
                spec, loose = await redesign(self.ask, record["spec"], change)
                if record["spec"].get("flat"):
                    spec["flat"] = True
        async with self._lock:
            record = self._read(model_id)
            record["history"] = ([{"spec": _remembered(record["spec"]), "floating": record.get("floating") or [],
                                   "change": change.strip()[:300], "at": now_iso()}] + (record.get("history") or []))[
                                :KEEP_VERSIONS]
            record["spec"], record["floating"], record["updated"] = spec, loose, now_iso()
            self._write(record)
        return {**await self.get(model_id), **({"note": note} if note else {})}

    async def resize(self, model_id: str, cm: float, measure: str = "longest", factor: float = 0.0) -> Dict[str, Any]:
        """An exact size, for printing, or `factor` times the size it is ("twice as big"): kept as a
        version like any change, so it can be undone."""
        async with self._lock:
            record = self._read(model_id)
            if factor:
                if not SCALE_MIN <= factor <= SCALE_MAX:
                    raise ModelError(f"Scale it by between {SCALE_MIN:g} and {SCALE_MAX:g} times.")
                cm, measure = round(max(dimensions(record["spec"])) * factor, 2), "longest"
            spec = await self._resized_working(record["spec"], float(cm), measure) if record["spec"].get("works") else \
                resized(record["spec"], float(cm), measure)
            if spec.get("works") and measure == "height":
                measure = "longest"
            label = f"{cm:g} cm " + {"height": "tall", "width": "wide", "depth": "deep"}.get(measure, "on its longest side")
            change = f"scaled ×{factor:g} ({label})" if factor else "resized to " + label
            record["history"] = ([{"spec": _remembered(record["spec"]), "floating": record.get("floating") or [],
                                   "change": change, "at": now_iso()}] + (record.get("history") or []))[
                                :KEEP_VERSIONS]
            if spec.get("words"):                                    # new words keep this size
                spec["words"].update(cm=float(cm), measure=measure if measure in MEASURES else "")
            record["spec"], record["updated"] = spec, now_iso()
            self._write(record)
        return await self.get(model_id)

    async def _resized_working(self, spec: Dict[str, Any], cm: float, measure: str) -> Dict[str, Any]:
        """Built again at the new size, with the same gaps: scaling those too would weld it together, or make it rattle."""
        dims, now = dimensions(spec), spec["works"]
        measure = "longest" if measure == "height" else measure          # it's lying down: nobody means how thick it is
        side = dims[MEASURES.get(measure, max(range(3), key=lambda i: dims[i]))]
        scale = now["scale"] * cm / side
        if works3d.fixed_size(now):
            raise ModelError(works3d.fixed_size(now))
        if not works3d.SCALE_MIN <= scale <= works3d.SCALE_MAX:
            usual = side / now["scale"]
            raise ModelError(f"To still work once it's printed it can be {usual * works3d.SCALE_MIN:.3g} to {usual * works3d.SCALE_MAX:.3g} cm there.")
        return {**await self._working({**now, "scale": scale}), "title": spec["title"]}

    async def copy(self, model_id: str, title: str = "") -> Dict[str, Any]:
        """A separate copy to try changes on; the original stays as it is."""
        async with self._lock:
            if len(await self.list()) >= MAX_MODELS:
                raise ModelError(f"There are {MAX_MODELS} models already; delete some first.")
            record = self._read(model_id)
            name = _title(title) or f"{record['spec']['title']} (copy)"[:80]
            made = {"id": new_id("m3d"), "asked": record.get("asked", ""), "copied_from": record["id"],
                    "spec": {**json.loads(json.dumps(record["spec"])), "title": name}, "history": [],
                    "floating": list(record.get("floating") or []), "created": now_iso(), "updated": now_iso(),
                    **({"palette": record["palette"]} if record.get("palette") else {})}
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
            before = last["spec"]
            if before.get("works"):
                before = {**await self._working(before["works"]), "title": before["title"]}
            record["spec"], record["floating"], record["history"], record["updated"] = \
                before, last.get("floating") or [], history, now_iso()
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
            spec = self._shown(self._read(model_id))
            if len(self._pictures) > 50:
                self._pictures.clear()
            self._pictures[model_id] = await asyncio.get_event_loop().run_in_executor(
                None, lambda: preview_png(spec, pitch=48.0, yaw=20.0) if spec.get("works") else preview_png(spec))
        return self._pictures[model_id]

    # -- files ---------------------------------------------------------------------------
    async def pieces(self, model_id: str) -> List[Any]:
        """The model cut into pieces that each fit the owner's printer (split3d.py); one piece when it fits already."""
        from . import split3d

        spec = self._shown(self._read(model_id))
        if spec.get("works"):
            raise ModelError("Things with moving parts can't be cut up: they'd stop working. Make it smaller instead.")
        bed = self.printer().get("bed_mm")
        if not bed:
            raise ModelError("Tell me your printer first (“my printer is a Bambu A1 mini”), so I know how big the pieces can be.")

        def work() -> List[Any]:
            meshes = []
            for v, f, colour in build(spec):
                meshes.append((*shapes3d.welded(_on_the_bed(spec, v), f), colour))
            return split3d.pieces_for(meshes, bed)
        try:
            return await asyncio.get_event_loop().run_in_executor(None, work)
        except split3d.SplitError as exc:
            raise ModelError(str(exc))

    async def export(self, model_id: str, fmt: str, split: bool = False) -> Tuple[bytes, str, str]:
        """(bytes, file name, media type). `split`: in pieces that each fit the owner's printer (STL or 3MF)."""
        fmt = (fmt or "").lower().lstrip(".")
        if fmt not in FORMATS:
            raise ModelError(f"I can save 3D models as {', '.join(f.upper() for f in FORMATS)}.")
        spec = self._shown(self._read(model_id))
        name = _safe_name(spec["title"])
        loop = asyncio.get_event_loop()
        if split:
            from . import split3d

            if fmt not in ("stl", "3mf"):
                raise ModelError("Pieces to print come as STL or 3MF.")
            cut = await self.pieces(model_id)
            called = f"{name} in {len(cut)} pieces" if len(cut) > 1 else name
            if fmt == "stl":
                return await loop.run_in_executor(None, split3d.to_stl, spec["title"], cut), f"{called}.stl", "model/stl"
            return await loop.run_in_executor(None, split3d.to_3mf, spec["title"], cut, _rgb), f"{called}.3mf", "model/3mf"
        if fmt == "stl":
            return await loop.run_in_executor(None, to_stl, spec), f"{name}.stl", "model/stl"
        if fmt == "glb":
            return await loop.run_in_executor(None, to_glb, spec), f"{name}.glb", "model/gltf-binary"
        if fmt == "3mf":
            return await loop.run_in_executor(None, to_3mf, spec), f"{name}.3mf", "model/3mf"
        obj, _ = await loop.run_in_executor(None, to_obj, spec, "")
        return obj.encode("utf-8"), f"{name}.obj", "model/obj"

    async def save(self, model_id: str, formats: Optional[List[str]] = None) -> Dict[str, Any]:
        """The files in Documents\\JARVIS 3D Models\\<title>, on this PC."""
        formats = [f.lower() for f in (formats or list(FORMATS)) if f.lower() in FORMATS] or list(FORMATS)
        spec = self._shown(self._read(model_id))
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
                elif fmt == "3mf":
                    (folder / f"{name}.3mf").write_bytes(to_3mf(spec))
                    written.append(folder / f"{name}.3mf")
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
