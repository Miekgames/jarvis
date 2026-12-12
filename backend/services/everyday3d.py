"""Everyday things for a 3D printer (2.0.3): a phone or tablet stand, a cable clip, a nut and bolt, and a box with
a sliding lid.

The same rules as works3d.py: plain code, millimetres seen from above (x to the right, y away, z up from the bed),
and every piece prints as it lies, without supports. The sizes that matter (a phone's slot, a cable's channel, a
thread) are measured here, not guessed by an AI.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

from .toykits3d import COLOURS
from .works3d import FOOT, Piece, Ring, Solid, Wall, _ink, _moved

LEAN = 65.0                    # degrees up from the table: how far back a phone leans on the stand


def _corner(cx: float, cy: float, r: float, begin: float, steps: int = 6) -> Ring:
    return [(cx + r * math.cos(math.radians(begin + 90 * i / steps)), cy + r * math.sin(math.radians(begin + 90 * i / steps)))
            for i in range(steps + 1)]


def _box_ring(x0: float, x1: float, y0: float, y1: float, r: float = 2.0, steps: int = 6) -> Ring:
    """A rectangle with rounded corners, anticlockwise; always the same number of points."""
    r = max(min(r, (x1 - x0) / 2 - 1e-3, (y1 - y0) / 2 - 1e-3), 1e-3)
    return (_corner(x1 - r, y1 - r, r, 0, steps) + _corner(x0 + r, y1 - r, r, 90, steps)
            + _corner(x0 + r, y0 + r, r, 180, steps) + _corner(x1 - r, y0 + r, r, 270, steps))


# ======================================================================================
# a phone (or tablet) stand: printed standing, as it's used
# ======================================================================================
# wide: across; slot: front to back where the phone stands (a phone 12 mm thick in its case, leaning back, needs
# 12 / sin(65°) = 13.2 mm); seat: how high the ledge is, so a charging plug fits under the phone; lip: what stops
# it sliding off; back: the back rest's height above the ledge; behind: how far the base reaches back.
STANDS = {
    "phone": {"wide": 70.0, "slot": 14.0, "seat": 28.0, "lip": 8.0, "back": 80.0, "behind": 50.0, "notch": 14.0, "top": 8.0, "fits": 12},
    "tablet": {"wide": 120.0, "slot": 18.0, "seat": 30.0, "lip": 10.0, "back": 110.0, "behind": 70.0, "notch": 16.0, "top": 9.0, "fits": 16},
}


def stand_sizes(o: Dict[str, Any]) -> Dict[str, float]:
    return STANDS["tablet" if o.get("tablet") else "phone"]


def phone_stand(o: Dict[str, Any], gap: float) -> List[Piece]:
    s = stand_sizes(o)
    half, front, lip_in, behind, seat = s["wide"] / 2, -(s["slot"] + 6.0), -s["slot"], s["behind"], s["seat"]
    notch, r = s["notch"] / 2, 2.5
    lean = 1 / math.tan(math.radians(LEAN))                  # how far back the rest goes for each mm up
    # The block under the ledge, with a slot in the front: the plug goes down it and the cable comes out the front.
    block = (_corner(half - r, behind - r, r, 0) + _corner(-half + r, behind - r, r, 90) + _corner(-half + r, front + r, r, 180)
             + [(-notch, front), (-notch, -1.0), (notch, -1.0), (notch, front)] + _corner(half - r, front + r, r, 270))
    top = seat + s["back"]
    front_top = s["back"] * lean
    back_top = front_top + s["top"]

    def rest(z: float, less: float = 0.0) -> Ring:
        face = (z - seat) * lean
        back = behind + (back_top - behind) * (z - seat) / s["back"]
        return _box_ring(-half + less, half - less, face + less, back - less, 3.0)
    back_rest = Solid([(seat, rest(seat)), (top - 1.5, rest(top - 1.5)), (top, rest(top, 1.2))])
    lips = [Solid([(seat, _box_ring(x0, x1, front, lip_in, r)), (seat + s["lip"] - 1.0, _box_ring(x0, x1, front, lip_in, r)),
                   (seat + s["lip"], _box_ring(x0 + 0.8, x1 - 0.8, front + 0.8, lip_in - 0.8, r - 0.8))])
            for x0, x1 in ((-half, -notch), (notch, half))]
    return [Piece("stand", COLOURS[o["color"]], [Solid([(0.0, block), (seat, block)]), back_rest, *lips])]


# ======================================================================================
# a cable clip: cables click in from the front; the flat back sticks to a desk or a wall
# ======================================================================================
CLIP_TALL = 12.0


def clip_sizes(o: Dict[str, Any]) -> Dict[str, float]:
    d = float(o["thick"])
    room = (d + 0.6) / 2                                     # each channel's radius: a little room round the cable
    opening = max(0.85 * d, d - 1.0)                         # narrower than the cable, so it clicks in and stays
    centre = 3.0 + room                                      # 3 mm behind each channel
    return {"thick": d, "room": room, "opening": opening, "centre": centre, "pitch": d + 5.0,
            "deep": centre + math.sqrt(room * room - (opening / 2) ** 2), "wide": o["cables"] * (d + 5.0) + 3.0}


def cable_clip(o: Dict[str, Any], gap: float) -> List[Piece]:
    s = clip_sizes(o)
    half, deep, r = s["wide"] / 2, s["deep"], 1.5
    ring = _corner(-half + r, r, r, 180) + _corner(half - r, r, r, 270) + _corner(half - r, deep - r, r, 0)
    start = math.atan2(deep - s["centre"], s["opening"] / 2)
    for i in reversed(range(o["cables"])):                   # along the front, right to left, round the back of each channel
        x = -half + 1.5 + (i + 0.5) * s["pitch"]
        ring.append((x + s["opening"] / 2, deep))
        ring += [(x + s["room"] * math.cos(t), s["centre"] + s["room"] * math.sin(t))
                 for t in (start - (math.pi + 2 * start) * k / 28 for k in range(1, 28))]
        ring.append((x - s["opening"] / 2, deep))
    ring += _corner(-half + r, deep - r, r, 90)
    return [Piece("clip", COLOURS[o["color"]], [Solid([(0.0, ring), (CLIP_TALL, ring)])])]


# ======================================================================================
# a nut and bolt: a coarse thread with 45° sides, so both print without supports
# ======================================================================================
THREAD = {"major": 16.0, "pitch": 3.0, "deep": 1.2, "shaft": 30.0, "head": 8.0, "nut": 12.0, "across": 24.0}
_AROUND = 64                                                 # points round each ring
_STEP = THREAD["pitch"] / 20                                 # mm between rings


def _thread(phase: float) -> float:
    """0 at the root, 1 at the crest: flat 0.1, up 0.4, flat 0.1, down 0.4 of a turn (1.2 mm up and 1.2 out: 45°)."""
    f = phase % 1.0
    return 0.0 if f < 0.1 else (f - 0.1) / 0.4 if f < 0.5 else 1.0 if f < 0.6 else (1.0 - f) / 0.4


def thread_radius(z: float, turn: float, play: float = 0.0) -> float:
    """The bolt's radius at height `z` (from where the thread starts), `turn` of the way round (0 to 1)."""
    t = THREAD
    return t["major"] / 2 - t["deep"] + play + t["deep"] * _thread(z / t["pitch"] - turn)


def _threaded(z: float, along: float, play: float, limit) -> Ring:
    out = []
    for i in range(_AROUND):
        r = limit(z, thread_radius(along, i / _AROUND, play))
        a = 2 * math.pi * i / _AROUND
        out.append((r * math.cos(a), r * math.sin(a)))
    return out


def _hexagon(across: float, less: float = 0.0) -> Ring:
    r = (across - 2 * less) / math.sqrt(3)
    return [(r * math.cos(math.radians(30 + 60 * i)), r * math.sin(math.radians(30 + 60 * i))) for i in range(6)]


def _hex_wall(across: float, tall: float) -> Wall:
    return [(0.0, _hexagon(across, FOOT)), (0.5, _hexagon(across)), (tall - 1.0, _hexagon(across)), (tall, _hexagon(across, 1.0))]


def nut_apart() -> float:
    return THREAD["across"] * 2 / math.sqrt(3) + 6.0


def nut_and_bolt(o: Dict[str, Any], gap: float) -> List[Piece]:
    t, color = THREAD, COLOURS[o["color"]]
    play = gap * math.sqrt(2)                                # sideways, so the 45° sides are `gap` apart
    head, top = t["head"], t["head"] + t["shaft"]
    tip = t["major"] / 2 - t["deep"] - 0.6
    shaft = [(z, _threaded(z, z - head, 0.0, lambda zz, r: min(r, tip + (top - zz))))
             for z in (head + k * _STEP for k in range(int(round(t["shaft"] / _STEP)) + 1))]
    tall, wide = t["nut"], t["major"] / 2 + play + 0.8
    hole = [(z, _threaded(z, z, play, lambda zz, r: max(r, wide - zz, wide - (tall - zz))))
            for z in (k * _STEP for k in range(int(round(tall / _STEP)) + 1))]
    return [Piece("bolt", color, [Solid(_hex_wall(t["across"], head)), Solid(shaft)]),
            Piece("nut", _ink(color), [_moved(Solid(_hex_wall(t["across"], tall), [hole]), nut_apart(), 0.0)],
                  "screws on")]


# ======================================================================================
# a box with a sliding lid: the lid's edges slope at 45° into grooves near the top of the walls
# ======================================================================================
BOX = {"wide": 80.0, "deep": 55.0, "tall": 35.0, "wall": 3.6, "floor": 2.0, "reach": 1.2, "flat": 1.2}


def box_sizes(gap: float) -> Dict[str, float]:
    b = BOX
    play = gap * math.sqrt(2)
    return {**b, "play": play, "cw": b["wide"] / 2 - b["wall"], "cd": b["deep"] / 2 - b["wall"], "lid": b["flat"] + b["reach"],
            "groove": b["tall"] - b["flat"] - b["reach"] - gap}


def box_apart() -> float:
    return BOX["wide"] + 8.0


def box(o: Dict[str, Any], gap: float) -> List[Piece]:
    s, color = box_sizes(gap), COLOURS[o["color"]]
    half_w, half_d, tall, r = s["wide"] / 2, s["deep"] / 2, s["tall"], 1.2
    cw, cd, play, reach = s["cw"], s["cd"], s["play"], s["reach"]
    outer = _box_ring(-half_w, half_w, -half_d, half_d, r)
    lower = Solid([(0.0, outer), (s["groove"], outer)], [], [[(s["floor"], _box_ring(-cw, cw, -cd, cd, 1.0)), (s["groove"], _box_ring(-cw, cw, -cd, cd, 1.0))]])

    def walls(into: float) -> Ring:
        """The walls above the groove's floor: open at the near end, where the lid slides in."""
        x, y = cw + into, cd + into
        return (_corner(-half_w + r, -half_d + r, r, 180) + [(-x, -half_d), (-x, y), (x, y), (x, -half_d)]
                + _corner(half_w - r, -half_d + r, r, 270) + _corner(half_w - r, half_d - r, r, 0) + _corner(-half_w + r, half_d - r, r, 90))
    sloped = tall - reach
    upper = Solid([(s["groove"], walls(reach + play)), (sloped, walls(reach + play)), (tall, walls(play))])

    def lid_ring(into: float, less: float = 0.0) -> Ring:
        return _box_ring(-cw - into + less, cw + into - less, -half_d + less, cd + into - less, 1.0)
    dip = _box_ring(-9.0, 9.0, -half_d + 4.0, -half_d + 10.0, 2.9)
    lid = Solid([(0.0, lid_ring(reach, FOOT)), (0.5, lid_ring(reach)), (s["flat"], lid_ring(reach)), (s["lid"], lid_ring(0.0))],
                [], [[(s["lid"] - 0.8, dip), (s["lid"], dip)]])
    return [Piece("box", color, [lower, upper]), Piece("lid", _ink(color), [_moved(lid, box_apart(), 0.0)], "slides in")]
