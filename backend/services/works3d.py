"""Things that work when they come off a 3D printer (2.0.3): fidget boards, spinners, gyros, flexi animals.

Nothing here is glued or screwed together. Each moving part is printed in its place, standing on the bed next to
what holds it, with a thin gap all round; it's wider in the middle than the hole is at its ends, so it turns or
slides but can't fall out. Slopes stay steep enough to print without supports. All plain code: an AI that moved a
wall by half a millimetre would weld a gear to its board.

Millimetres, seen from above: x to the right, y away, z up from the printer's bed.
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from . import shapes3d
from .toykits3d import COLOURS

Point = Tuple[float, float]
Ring = List[Point]
Wall = List[Tuple[float, Ring]]                 # the same outline at rising heights, point for point
Profile = List[Tuple[float, float]]             # (height, radius)

GAP = 0.4                                       # between things that move; most home printers manage this
GAP_MIN, GAP_MAX = 0.15, 0.6
GAP_HOLDS = 0.7                                 # at its usual size: any wider and the parts could come out
FOOT = 0.3                                      # the first layer squashes out: start that much narrower
SCALE_MIN, SCALE_MAX = 0.6, 2.5


class WorksError(Exception):
    """Said to the owner as it is."""


class Solid(NamedTuple):
    outer: Wall
    holes: List[Wall] = []                      # right through, bottom to top
    pits: List[Wall] = []                       # from a floor inside, up to the top


class Piece(NamedTuple):
    name: str
    color: str
    solids: List[Solid]
    moves: str = ""                             # "turns", "slides"…: not joined to the rest. "" = part of `on`
    on: str = ""                                # the piece it's part of ("" = the main one)


# ======================================================================================
# solids
# ======================================================================================
def _ccw(ring: Sequence[Point], yes: bool = True) -> Ring:
    ring = [(float(x), float(y)) for x, y in ring]
    return ring if (shapes3d.area(ring) > 0) == yes else ring[::-1]


def _wall(wall: Wall, yes: bool) -> Wall:
    """All its rings the same way round (decided once, so the points still match)."""
    flip = (shapes3d.area(wall[0][1]) > 0) != yes
    return [(z, list(r)[::-1] if flip else list(r)) for z, r in wall]


def mesh(solid: Solid) -> shapes3d.Mesh:
    """A closed mesh, in millimetres with z up."""
    outer, holes, pits = _wall(solid.outer, True), [_wall(h, False) for h in solid.holes], [_wall(p, False) for p in solid.pits]
    verts: List[Tuple[float, float, float]] = []
    faces: List[Tuple[int, int, int]] = []

    def stand(wall: Wall) -> Tuple[int, int]:
        """The wall's triangles; where its first and last rings' points start."""
        count, starts = len(wall[0][1]), []
        for z, ring in wall:
            starts.append(len(verts))
            verts.extend((x, y, z) for x, y in ring)
        for low, high in zip(starts, starts[1:]):
            for i in range(count):
                j = (i + 1) % count
                faces.extend(((low + i, low + j, high + i), (low + j, high + j, high + i)))
        return starts[0], starts[-1]

    walls = [stand(w) for w in (outer, *holes)]
    sunk = [stand(w) for w in pits]

    def cap(rings: List[Ring], starts: List[int], up: bool) -> None:
        _, triangles = shapes3d.triangulate(rings[0], rings[1:])
        index = [start + i for start, ring in zip(starts, rings) for i in range(len(ring))]
        faces.extend((index[a], index[b], index[c]) if up else (index[a], index[c], index[b]) for a, b, c in triangles)

    cap([outer[0][1], *(h[0][1] for h in holes)], [w[0] for w in walls], False)
    cap([outer[-1][1], *(h[-1][1] for h in holes), *(p[-1][1] for p in pits)], [w[1] for w in (*walls, *sunk)], True)
    for pit, (start, _) in zip(pits, sunk):
        # The floor faces up; the pit's ring runs clockwise, so its triangles are made from it turned round.
        count = len(pit[0][1])
        _, triangles = shapes3d.triangulate(pit[0][1][::-1])
        faces.extend((start + count - 1 - a, start + count - 1 - b, start + count - 1 - c) for a, b, c in triangles)
    return np.array(verts, dtype=float), np.array(faces, dtype=int)


def ring_at(wall: Wall, z: float) -> Optional[Ring]:
    """The wall's outline at a height, as a printer would slice it; None above or below it."""
    if not wall[0][0] - 1e-9 <= z <= wall[-1][0] + 1e-9:
        return None
    for (z0, a), (z1, b) in zip(wall, wall[1:]):
        if z <= z1 + 1e-9:
            t = 0.0 if z1 == z0 else min(max((z - z0) / (z1 - z0), 0.0), 1.0)
            return [(p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t) for p, q in zip(a, b)]
    return wall[-1][1]


def circle(r: float, at: Point = (0.0, 0.0), steps: int = 48, turn: float = 0.0) -> Ring:
    return [(at[0] + r * math.cos(2 * math.pi * i / steps + turn), at[1] + r * math.sin(2 * math.pi * i / steps + turn)) for i in range(steps)]


def round_wall(profile: Profile, at: Point = (0.0, 0.0), steps: int = 48) -> Wall:
    return [(z, circle(max(r, 0.05), at, steps)) for z, r in profile]


def _pill(r: float, long: float, at: Point, steps: int = 12) -> Ring:
    """Two half circles `long` apart along x."""
    right = [(at[0] + long / 2 + r * math.cos(t), at[1] + r * math.sin(t)) for t in (math.pi * (i / steps - 0.5) for i in range(steps + 1))]
    return right + [(2 * at[0] - x, 2 * at[1] - y) for x, y in right]


def _moved(solid: Solid, dx: float, dy: float, dz: float = 0.0, turn: float = 0.0, flip: bool = False) -> Solid:
    c, s = math.cos(turn), math.sin(turn)

    def wall(w: Wall) -> Wall:
        return [(z + dz, [((-x if flip else x) * c - y * s + dx, (-x if flip else x) * s + y * c + dy) for x, y in r]) for z, r in w]
    return Solid(wall(solid.outer), [wall(h) for h in solid.holes], [wall(p) for p in solid.pits])


def captive(r: float, tall: float, gap: float, bulge: float = 1.9) -> Tuple[Profile, Profile]:
    """(what turns, the hole it turns in): `r` at the top and bottom, `bulge` wider half way up."""
    mid = tall / 2
    side = gap * math.hypot(1.0, bulge / mid)                        # the gap is measured square to the slope
    low = r + bulge * 0.4 / mid
    return ([(0.0, r - FOOT), (0.4, low), (mid, r + bulge), (tall, r)],
            [(0.0, r + side + FOOT), (0.4, low + side), (mid, r + bulge + side), (tall, r + side)])


def _ball(r: float, middle: float, low: float, high: float, steps: int = 8) -> Profile:
    return [(z, math.sqrt(max(r * r - (z - middle) ** 2, 0.01))) for z in (low + (high - low) * i / steps for i in range(steps + 1))]


# ======================================================================================
# the fidget board: one cell each, 34 mm square, the board 8 mm thick
# ======================================================================================
CELL, TALL = 34.0, 8.0


class Cell(NamedTuple):
    holes: List[Wall] = []
    pits: List[Wall] = []
    pieces: List[Piece] = []


def _dial(gap: float, paint: Callable[[], str]) -> Cell:
    turns, hole = captive(11.0, TALL, gap)
    steps = 96
    outer = round_wall(turns, steps=steps)
    for z, r in ((TALL + 0.6, 11.0), (TALL + 4.2, 11.0), (TALL + 5.0, 10.2)):       # knurled: something for a fingertip
        outer.append((z, [((r - 0.45 + 0.45 * math.cos(16 * t)) * math.cos(t), (r - 0.45 + 0.45 * math.cos(16 * t)) * math.sin(t))
                          for t in (2 * math.pi * i / steps for i in range(steps))]))
    top = TALL + 5.0
    dent = round_wall([(top - 2.6, 1.4), (top - 2.2, 2.9), (top - 1.2, 4.0), (top, 4.6)], (4.6, 0.0), 32)
    return Cell([round_wall(hole, steps=steps)], [], [Piece("dial", paint(), [Solid(outer, [], [dent])], "turns")])


def gear_ring(teeth: int = 14, module: float = 1.5, slack: float = 0.3, press: float = 25.0) -> Ring:
    """Real (involute) teeth, so one gear drives the next smoothly; thinned by `slack` so they never jam."""
    pitch, angle = teeth * module / 2, math.radians(press)
    base, tip, root = pitch * math.cos(angle), pitch + 0.8 * module, pitch - 1.15 * module
    half = math.pi / (2 * teeth) - slack / 2 / pitch + (math.tan(angle) - angle)        # half a tooth, at the base circle
    flank = []
    for i in range(6):
        r = base + (tip - base) * i / 5
        a = math.acos(base / r)
        flank.append((r, half - (math.tan(a) - a)))
    side = [(root, min(flank[0][1] + 0.04, math.pi / teeth - 0.01)), *flank]
    out = []
    for k in range(teeth):
        at = 2 * math.pi * k / teeth
        for r, a in [(r, -a) for r, a in side] + [(r, a) for r, a in reversed(side)]:
            out.append((r * math.cos(at + a), r * math.sin(at + a)))
    return out


def _gears(gap: float, paint: Callable[[], str]) -> Cell:
    """Three in a row, two cells wide: turn one and they all go."""
    teeth, module = 14, 1.5
    apart = teeth * module + 0.15
    turns, hole = captive(7.0, TALL, gap, 1.6)
    ring = gear_ring(teeth, module, max(gap, 0.3))
    polar = [(math.hypot(x, y), math.atan2(y, x)) for x, y in ring]

    def cut(limit: float, less: float = 0.0) -> Ring:
        return [((min(r, limit) - less) * math.cos(a), (min(r, limit) - less) * math.sin(a)) for r, a in polar]

    outer: Wall = [(z, cut(r)) for z, r in turns]
    start = TALL + 0.3                                               # it spreads at 45 degrees, clear of the board
    outer.append((start, cut(7.0)))
    outer += [(start + i, cut(7.0 + i)) for i in range(1, 6)]
    top = TALL + 9.0
    outer += [(top - 0.6, cut(99.0)), (top, cut(99.0, 0.6))]
    dent = round_wall([(top - 2.4, 1.0), (top - 1.6, 2.0), (top, 2.6)], (4.4, 0.0), 24)
    holes, pieces = [], []
    for i in (-1, 0, 1):
        x = i * apart
        holes.append(round_wall(hole, (x, 0.0)))
        turned = math.pi / teeth if i == 0 else 0.0                  # its teeth in the others' gaps
        pieces.append(Piece(f"gear {i + 2}", paint(), [_moved(Solid(outer, [], [dent]), x, 0.0, 0.0, turned)], "turns"))
    return Cell(holes, [], pieces)


def _slider(gap: float, paint: Callable[[], str]) -> Cell:
    turns, hole = captive(4.7, TALL, gap, 1.7)
    holes, pieces = [], []
    for i, y in enumerate((-8.3, 8.3)):
        holes.append([(z, _pill(r, 15.0, (0.0, y))) for z, r in hole])
        knob = turns + [(TALL + 0.5, 4.7), (TALL + 2.2, 6.2), (TALL + 4.2, 6.2), (TALL + 5.0, 5.4)]
        top = TALL + 5.0
        dent = round_wall([(top - 1.0, 1.6), (top - 0.6, 3.2), (top, 4.2)], (0.0, 0.0), 24)
        pieces.append(Piece(f"slider {i + 1}", paint(), [_moved(Solid(round_wall(knob), [], [dent]), -7.5 + 15.0 * i, y)], "slides"))
    return Cell(holes, [], pieces)


def _joystick(gap: float, paint: Callable[[], str]) -> Cell:
    r, mid, neck = 5.9, TALL / 2 + 0.2, 2.7                          # as small as still prints: it's what holds the ball in
    ball = _ball(r, mid, 0.0, mid + math.sqrt(r * r - neck * neck), 12)
    ball[0] = (0.0, ball[0][1] - FOOT)
    stick = ball + [(17.0, neck), (19.2, 5.0), (21.0, 5.2), (22.6, 4.4), (23.6, 2.8)]
    hole = _ball(r + gap, mid, 0.4, TALL, 8)
    hole.insert(0, (0.0, hole[0][1] + FOOT))
    return Cell([round_wall(hole)], [], [Piece("joystick", paint(), [Solid(round_wall(stick))], "tilts")])


def _buttons(gap: float, paint: Callable[[], str]) -> Cell:
    """They push through: down with a thumb, back up from below."""
    r, b, low, high = 5.4, 1.5, 1.2, TALL - 1.2
    hole = [(0.0, r + gap + FOOT), (0.4, r + gap), (low, r + gap), (low + b, r + gap + b), (high - b, r + gap + b), (high, r + gap), (TALL, r + gap)]
    peak = high - b - gap * (math.sqrt(2) - 1)                       # the same gap, square to a 45 degree slope
    push = [(0.0, r - FOOT), (0.4, r), (peak - b, r), (peak, r + b), (peak + b, r), (TALL + 2.6, r), (TALL + 3.4, r - 0.8)]
    places = ((-8.6, -7.6), (8.6, -7.6), (0.0, 8.0))
    return Cell([round_wall(hole, at, 40) for at in places], [], [
        Piece(f"button {i + 1}", paint(), [Solid(round_wall(push, at, 40))], "pushes through") for i, at in enumerate(places)])


def _dish(gap: float, paint: Callable[[], str]) -> Cell:
    deep = 3.4
    return Cell([], [round_wall([(TALL - deep + deep * t, 13.5 * math.sqrt(1 - (1 - t) ** 2)) for t in (0.03, 0.12, 0.28, 0.48, 0.7, 0.88, 1.0)])], [])


def _bumps(gap: float, paint: Callable[[], str]) -> Cell:
    dome = [(TALL - 0.6, 2.1), (TALL, 2.1), (TALL + 0.8, 1.9), (TALL + 1.5, 1.3), (TALL + 1.9, 0.5)]
    return Cell([], [], [Piece("bumps", paint(), [Solid(round_wall(dome, (5.8 * i, 5.8 * j), 16)) for i in range(-2, 3) for j in range(-2, 3)
                                                  if abs(i) + abs(j) < 4])])


def _ridges(gap: float, paint: Callable[[], str]) -> Cell:
    return Cell([], [], [Piece("ridges", paint(), [Solid([(z, _pill(r, 23.0, (0.0, 4.6 * i), 6)) for z, r in (
        (TALL - 0.6, 1.5), (TALL, 1.5), (TALL + 0.9, 1.2), (TALL + 1.5, 0.5))]) for i in range(-3, 4)])])


def _spiral(gap: float, paint: Callable[[], str]) -> Cell:
    """A groove to run a fingertip round."""
    steps, turns, wide = 72, 2.1, 1.9
    line = [((2.0 + 11.6 * i / steps) * math.cos(2 * math.pi * turns * i / steps), (2.0 + 11.6 * i / steps) * math.sin(2 * math.pi * turns * i / steps))
            for i in range(steps + 1)]
    sides: Tuple[Ring, Ring] = ([], [])
    for i, (x, y) in enumerate(line):
        a, b = line[max(i - 1, 0)], line[min(i + 1, steps)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy)
        sides[0].append((x - dy / d * wide, y + dx / d * wide))
        sides[1].append((x + dy / d * wide, y - dx / d * wide))
    ring = sides[0] + sides[1][::-1]
    return Cell([], [[(TALL - 2.4, ring), (TALL, ring)]], [])


FIDGETS: Dict[str, Tuple[Callable[[float, Callable[[], str]], Cell], int, str, str]] = {
    # name: (builder, cells wide, the words for it, what it does)
    "gears": (_gears, 2, r"(?:gear|cog)s?(?:\s+wheels?)?", "three gears that turn each other"),
    "dial": (_dial, 1, r"dials?|knobs?|spinn(?:ers?|ing\s+(?:dials?|wheels?|knobs?|thing))|wheels?", "a dial to spin"),
    "sliders": (_slider, 1, r"slid(?:er|ing\s+\w+|e)s?", "two sliders"),
    "joystick": (_joystick, 1, r"joy\s?sticks?|thumb\s?sticks?|sticks?", "a joystick"),
    "buttons": (_buttons, 1, r"(?:push(?:ing)?\s+|press\s+|pop\s+|click(?:y|ing|er)?\s+)?buttons?|clickers?|pop\s?its?", "three push-through buttons"),
    "bumps": (_bumps, 1, r"bump(?:s|y\s+(?:bit|part|patch)s?)?|dots?|studs?", "bumps"),
    "dish": (_dish, 1, r"(?:worry\s+)?(?:dish(?:es)?|dips?|dents?|stones?)", "a smooth dip for a thumb"),
    "spiral": (_spiral, 1, r"spirals?|maze|swirls?|trac(?:k|ing\s+\w+)s?", "a spiral groove to trace"),
    "ridges": (_ridges, 1, r"ridg(?:e|y\s+bit)s?|wash\s?boards?|lines", "ridges"),
    "plain": (lambda gap, paint: Cell(), 1, r"(?:plain|empty|blank)(?:\s+(?:square|space|spot)s?)?", "a plain square"),
}
BOARDS = {"small": ["gears", "sliders", "joystick"], "normal": ["gears", "dial", "sliders", "joystick", "buttons", "bumps", "dish", "spiral"],
          "big": ["gears", "dial", "dial", "sliders", "joystick", "buttons", "bumps", "spiral", "dish", "ridges", "joystick"]}
MOST_CELLS = 12
PAINTS = ["red", "yellow", "light blue", "orange", "lime", "pink", "purple", "turquoise"]


def _arranged(items: Sequence[str]) -> Tuple[int, int, List[Tuple[str, float, float]]]:
    """(columns, rows, [(what, middle x, middle y)]): two-wide ones first, spare cells get a texture."""
    need = sum(FIDGETS[i][1] for i in items)
    if need > MOST_CELLS:
        raise WorksError(f"That's too much for one board: it has room for {MOST_CELLS} squares and that needs {need}. (The gears take two.)")
    cols = 1 if need == 1 else 2 if need in (2, 4) else 3 if need <= 9 else 4
    cols = max(cols, max(FIDGETS[i][1] for i in items))
    wide, single = [i for i in items if FIDGETS[i][1] == 2], [i for i in items if FIDGETS[i][1] == 1]
    rows = max(-(-need // cols), -(-len(wide) // (cols // 2)) if wide else 1)
    grid: List[List[str]] = [["" for _ in range(cols)] for _ in range(rows)]
    places = []
    for n, item in enumerate(wide):                                  # left, then right, down the board
        row, left = n // (cols // 2), (n % (cols // 2)) * 2 + (cols % 2 if n % 2 and cols == 3 else 0)
        grid[row][left] = grid[row][left + 1] = item
        places.append((item, left + 0.5, float(row)))
    spare = [x for x in ("bumps", "dish", "ridges", "spiral") if x not in items] or ["bumps"]
    for row in range(rows):
        for col in range(cols):
            if not grid[row][col]:
                item = single.pop(0) if single else spare[(row + col) % len(spare)]
                grid[row][col] = item
                places.append((item, float(col), float(row)))
    return cols, rows, [(i, (x - (cols - 1) / 2) * CELL, ((rows - 1) / 2 - y) * CELL) for i, x, y in places]


def _letters(text: str, wide: float, high: float, at: Point, z: float, up: float, color: str, font: str = "bold") -> Piece:
    found = shapes3d.letters(text, font)
    if not found:
        raise WorksError("I can't write that.")
    points = np.array([p for letter in found for outer, _ in letter.islands for p in outer])
    low, size = points.min(axis=0), np.ptp(points, axis=0)
    by = min(wide / size[0], high / size[1])
    shift = (at[0] - (low[0] + size[0] / 2) * by, at[1] - (low[1] + size[1] / 2) * by)

    def put(ring: Ring) -> Ring:
        return [(x * by + shift[0], y * by + shift[1]) for x, y in ring]
    return Piece("words", color, [Solid([(z - 0.5, put(outer)), (z + up, put(outer))], [[(z - 0.5, put(h)), (z + up, put(h))] for h in holes])
                                  for letter in found for outer, holes in letter.islands])


def _ink(color: str) -> str:
    return "#23252b" if sum(int(color[i:i + 2], 16) * w for i, w in ((1, 3), (3, 6), (5, 1))) > 1500 else COLOURS["white"]


def board(o: Dict[str, Any], gap: float) -> List[Piece]:
    cols, rows, places = _arranged(o["items"])
    base = COLOURS[o["color"]]
    paints = [p for p in PAINTS if COLOURS[p] != base]
    count = {"n": 0}

    def paint() -> str:
        count["n"] += 1
        return COLOURS[paints[(count["n"] - 1) % len(paints)]]

    strip = 15.0 if o["words"] else 0.0
    wide, high = cols * CELL + 8.0, rows * CELL + 8.0 + strip
    holes, pits, pieces = [], [], []
    for item, x, y in places:
        cell = FIDGETS[item][0](gap, paint)
        y -= strip / 2
        holes += [_moved(Solid(h), x, y).outer for h in cell.holes]
        pits += [_moved(Solid(p), x, y).outer for p in cell.pits]
        pieces += [p._replace(solids=[_moved(s, x, y) for s in p.solids]) for p in cell.pieces]
    corner = 9.0
    outer = [(z, shapes3d.rounded_plate(wide - 2 * i, high - 2 * i, corner - i)) for z, i in ((0.0, 0.5), (0.5, 0.0), (TALL - 1.0, 0.0), (TALL, 1.0))]
    out = [Piece("board", base, [Solid(outer, holes, pits)]), *pieces]
    if o["words"]:
        out.append(_letters(o["words"], wide - 18.0, 9.5, (0.0, high / 2 - 4.0 - strip / 2 + 0.5), TALL, 1.4, _ink(base)))
    return out


# ======================================================================================
# a spinner, a gyro, and the test to print first
# ======================================================================================
def spinner(o: Dict[str, Any], gap: float) -> List[Piece]:
    arms, tall = o["arms"], 7.0 if o["bearing"] else TALL
    color = COLOURS[o["color"]]
    steps = 144

    def body(less: float) -> Ring:
        out = []
        for i in range(steps):
            t = 2 * math.pi * i / steps
            lobe = (1 + math.cos(arms * t)) / 2
            r = 16.5 + 17.5 * lobe ** (1.3 if arms > 2 else 2.6) - less
            out.append((r * math.cos(t), r * math.sin(t)))
        return out

    outer = [(0.0, body(0.8)), (0.8, body(0.0)), (tall - 1.0, body(0.0)), (tall, body(1.0))]
    dents = [round_wall([(tall - 1.6, 1.6), (tall - 1.2, 3.4), (tall, 4.6)], (26.5 * math.cos(2 * math.pi * k / arms), 26.5 * math.sin(2 * math.pi * k / arms)), 28)
             for k in range(arms)] if arms <= 4 else []
    if not o["bearing"]:
        turns, hole = captive(9.5, tall, gap, 1.8)
        hub = turns + [(tall + 0.8, 9.5), (tall + 1.6, 8.7)]
        dent = round_wall([(tall, 2.0), (tall + 0.5, 5.0), (tall + 1.6, 7.4)], steps=36)
        return [Piece("spinner", color, [Solid(outer, [round_wall(hole)], dents)]),
                Piece("hub", _ink(color), [Solid(round_wall(hub), [], [dent])], "turns")]
    # For a 608 bearing (22 mm across, 7 thick, an 8 mm hole): the skate bearing. Two caps go in from either side.
    tight = 0.05
    seat = round_wall([(0.0, 11.0 + tight + FOOT), (0.5, 11.0 + tight), (tall, 11.0 + tight)], steps=72)
    cap = round_wall([(0.0, 10.2), (0.6, 10.8), (2.4, 10.8), (2.41, 5.4), (3.1, 5.4), (3.11, 3.92), (6.0, 3.92), (6.4, 3.5)], steps=60)
    far = 34.0 + 14.0
    return [Piece("spinner", color, [Solid(outer, [seat], dents)]),
            Piece("cap 1", _ink(color), [_moved(Solid(cap), far, 12.0)], "presses in"), Piece("cap 2", _ink(color), [_moved(Solid(cap), far, -12.0)], "presses in")]


def gyro(o: Dict[str, Any], gap: float) -> List[Piece]:
    """Rings inside rings, each a slice of a ball, so every one turns every way."""
    tall, mid = 14.0, 7.0
    color = COLOURS[o["color"]]
    balls = (10.2, 14.8, 19.4)

    def slice_of(r: float, more: float) -> Profile:
        found = _ball(r, mid, 0.0, tall, 10)
        found[0] = (0.0, found[0][1] + more)
        return found

    paints = [p for p in PAINTS if COLOURS[p] != color]
    out: List[Piece] = []
    reach = balls[-1] + gap + 3.2

    def frame(less: float) -> Ring:
        """A circle with a tab on top for the key ring."""
        ring, r, tab, up = [], reach - less, 5.4 - less, reach + 2.6
        meet = math.acos(min(max((r * r + up * up - tab * tab) / (2 * r * up), -1.0), 1.0))
        for i in range(73):
            t = math.pi / 2 + meet + (2 * math.pi - 2 * meet) * i / 72
            ring.append((r * math.cos(t), r * math.sin(t)))
        x, y = ring[-1]
        begin = math.atan2(y - up, x)
        for i in range(1, 24):
            t = begin + (math.pi - 2 * begin) * i / 24
            ring.append((tab * math.cos(t), up + tab * math.sin(t)))
        return ring

    key = round_wall([(0.0, 2.6 + FOOT), (0.5, 2.6), (tall, 2.6)], (0.0, reach + 2.6), 28) if o["key ring"] else None
    walls = [(0.0, 0.5), (0.5, 0.0), (tall - 0.9, 0.0), (tall, 0.9)]
    outer = [(z, frame(i) if o["key ring"] else circle(reach - i, steps=96)) for z, i in walls]
    out.append(Piece("frame", color, [Solid(outer, [round_wall(slice_of(balls[2] + gap, FOOT), steps=72), *([key] if key else [])])]))
    out.append(Piece("outer ring", COLOURS[paints[0]], [Solid(round_wall(slice_of(balls[2], -FOOT), steps=72), [round_wall(slice_of(balls[1] + gap, FOOT), steps=64)])], "turns"))
    out.append(Piece("inner ring", COLOURS[paints[1]], [Solid(round_wall(slice_of(balls[1], -FOOT), steps=64), [round_wall(slice_of(balls[0] + gap, FOOT), steps=56)])], "turns"))
    star = [(x * 4.2, y * 4.2) for x, y in shapes3d.star(5, 0.5)]
    out.append(Piece("middle", COLOURS[paints[2]], [Solid(round_wall(slice_of(balls[0], -FOOT), steps=56), [[(0.0, star), (tall, star)]])], "turns"))
    return out


FIT_GAPS = (0.2, 0.3, 0.4, 0.5)


def fit_test(o: Dict[str, Any], gap: float) -> List[Piece]:
    """The same little dial four times, each with its own gap, to see which a printer can do."""
    apart = 21.0
    holes, pieces = [], []
    for i, each in enumerate(FIT_GAPS):
        x = (i - 1.5) * apart
        turns, hole = captive(6.5, TALL, each)
        slot = [(x - 4.6, -0.9), (x + 4.6, -0.9), (x + 4.6, 0.9), (x - 4.6, 0.9)]
        top = TALL + 2.6
        holes.append(round_wall(hole, (x, 5.0)))
        pieces.append(Piece(f"{each:g} mm dial", COLOURS[PAINTS[i]], [Solid(round_wall(turns + [(TALL + 2.0, 6.5), (top, 5.9)], (x, 5.0)), [],
                                                                            [[(top - 3.0, [(a, b + 5.0) for a, b in slot]), (top, [(a, b + 5.0) for a, b in slot])]])], "turns"))
        pieces.append(_letters(f"{each:g}"[1:], 11.0, 5.4, (x, -8.2), TALL, 1.0, COLOURS["white"])._replace(name=f"label {each:g}"))
    base = [(z, shapes3d.rounded_plate(4 * apart + 2 - 2 * i, 30 - 2 * i, 4 - i)) for z, i in ((0.0, 0.5), (0.5, 0.0), (TALL - 0.6, 0.0), (TALL, 0.6))]
    return [Piece("plate", COLOURS[o["color"]], [Solid(base, holes)]), *pieces]


# ======================================================================================
# flexi animals: each link holds the next one's ball
# ======================================================================================
HIGH = 10.0                                     # how thick the body is
BALL, BULGE, OPEN, NECK = 3.9, 1.5, math.radians(50), 2.2
LEVELS = (0.0, 0.4, 2.6, HIGH / 2, 7.4, 9.0, HIGH)


def _ball_at(z: float) -> float:
    return BALL + BULGE * (1 - abs(z - HIGH / 2) / (HIGH / 2))


def _inset(z: float) -> float:
    """How much narrower than its widest: a little at the bed, rounded over at the back."""
    return {0.0: 0.5, 0.4: 0.15, 2.6: 0.0, HIGH / 2: 0.0, 7.4: 0.45, 9.0: 1.1, HIGH: 2.0}[z]


def _arc(at: Point, r: float, begin: float, end: float, steps: int) -> Ring:
    return [(at[0] + r * math.cos(begin + (end - begin) * i / steps), at[1] + r * math.sin(begin + (end - begin) * i / steps)) for i in range(steps + 1)]


def _link_length(front: float, gap: float) -> float:
    """From one joint to the next: room for the joint in front's round end, the wall, and this one's socket."""
    return front + gap + 0.5 + BALL + BULGE + gap + 4.4


def _link(front: Optional[float], back: Optional[float], long: float, gap: float, shape: Optional[Callable[[float], Ring]] = None) -> Solid:
    """One link, its front joint at (0, 0) and its back joint at (0, -long).

    `front`/`back`: half the body's width at each joint. No front = the head (`shape(inset)` is its outline from the
    socket's right side round to its left); no back = the tail (`shape` from the neck's right round to its left)."""
    wall: Wall = []
    down = -math.pi / 2
    for z in LEVELS:
        inset, foot = _inset(z), FOOT if z == 0 else 0.0
        ring: Ring = []
        if front is not None:                                        # the ball and its neck, then the hollow front
            r = _ball_at(z) - foot
            off = math.asin(NECK / 2 / r)
            ring += _arc((0.0, 0.0), r, down + off, down + 2 * math.pi - off, 28)              # round the ball, right to left over the top
            hollow = front + gap + 0.5 + foot
            side = math.radians(52)
            turn = math.asin(NECK / 2 / hollow)
            left = _arc((0.0, 0.0), hollow, down - turn, down - side, 8)
            right = _arc((0.0, 0.0), hollow, down + side, down + turn, 8)
        else:
            left = right = []
        if back is not None:
            hold = _ball_at(z) + gap * 1.05 + 0.06 + foot                 # (0.06: both circles are drawn with straight sides)
            at = (0.0, -long)
            r = back - inset
            around = _arc(at, r, math.pi - 0.15, 3 * math.pi / 2 - OPEN, 14)
            inner = _arc(at, hold, 3 * math.pi / 2 - OPEN, -math.pi / 2 + OPEN, 28)
            other = _arc(at, r, -math.pi / 2 + OPEN, 0.15, 14)
            end = around + inner + other
        else:
            end = []
        if front is not None and back is not None:
            ring = ring + left + end + right
        elif back is not None:
            ring = end + shape(inset + foot)                         # type: ignore[misc]
        else:
            ring = ring + left + shape(inset + foot) + right         # type: ignore[misc]
        wall.append((z, ring))
    return Solid(wall)


def _blob(points: Sequence[Point], z0: float, z1: float, edge: float = 0.6) -> Solid:
    """A flat shape (a leg, a fin) with its top edge eased."""
    ring = _ccw(points)

    def smaller(by: float) -> Ring:
        out = []
        for i, p in enumerate(ring):
            a, b = np.array(ring[i - 1]), np.array(ring[(i + 1) % len(ring)])
            d = b - a
            n = np.array([-d[1], d[0]]) / (np.hypot(*d) or 1.0)
            out.append((float(p[0] + n[0] * by), float(p[1] + n[1] * by)))
        return out
    return Solid([(z0, smaller(0.35 if z0 == 0 else 0.0)), (z0 + 0.4, ring), (z1 - edge, ring), (z1, smaller(edge))])


def _both(solid: Solid) -> List[Solid]:
    return [solid, Solid([(z, [(-x, y) for x, y in r][::-1]) for z, r in solid.outer])]


def _smooth(points: Sequence[Point], steps: int = 4) -> Ring:
    """A closed curve through the points."""
    out, n = [], len(points)
    for i in range(n):
        p0, p1, p2, p3 = (np.array(points[(i + k) % n], dtype=float) for k in (-1, 0, 1, 2))
        for s in range(steps):
            t = s / steps
            q = 0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3)
            out.append((float(q[0]), float(q[1])))
    return out


class Flexi(NamedTuple):
    title: str
    words: str
    widths: Tuple[float, ...]                    # half the width at each joint, head to tail
    head: Tuple[Point, ...]                      # its right side, from the socket to the nose (mirrored)
    tail: float                                  # how long
    main: str
    second: str
    extras: Tuple[str, ...] = ()


_PLAIN_HEAD = ((10.5, 5.0), (11.0, 11.0), (8.5, 17.5), (4.0, 20.5))
FLEXIS: Dict[str, Flexi] = {
    "snake": Flexi("Flexi snake", r"snake|cobra|python|serpent", (8.6, 8.8, 8.8, 8.7, 8.6, 8.4, 8.2), ((9.6, 5.0), (10.6, 10.5), (8.0, 17.0), (3.4, 20.0)), 30.0, "green", "yellow",
                   ("diamonds", "tongue")),
    "caterpillar": Flexi("Flexi caterpillar", r"caterpillar|worm|centipede|bug", (9.6, 9.8, 9.8, 9.6, 9.4, 9.0), ((11.5, 5.0), (12.2, 11.0), (9.5, 17.5), (4.2, 20.5)), 11.0, "lime", "orange",
                         ("dots", "antennae", "feet")),
    "lizard": Flexi("Flexi lizard", r"lizard|gecko|salamander|newt|iguana|chameleon", (8.6, 10.6, 11.0, 10.2, 8.8, 8.3), _PLAIN_HEAD, 34.0, "turquoise", "orange", ("dots", "legs")),
    "dragon": Flexi("Flexi dragon", r"dragon|wyvern", (9.2, 11.4, 11.8, 10.6, 9.2, 8.4), ((10.5, 4.6), (12.0, 9.5), (8.6, 16.0), (7.6, 21.0), (3.6, 24.0)), 36.0, "red", "yellow",
                    ("spikes", "legs", "wings", "horns", "arrow tail")),
    "crocodile": Flexi("Flexi crocodile", r"crocodile|croc|alligator|gator", (9.6, 12.0, 12.4, 11.0, 9.6, 8.6), ((10.8, 4.6), (11.0, 10.0), (7.2, 17.0), (6.4, 28.0), (3.4, 32.0)), 34.0, "dark green", "lime",
                       ("plates", "legs")),
    "axolotl": Flexi("Flexi axolotl", r"axolotl", (8.8, 10.4, 10.4, 9.4, 8.6), ((11.5, 4.6), (14.0, 10.5), (12.0, 17.0), (5.0, 20.5)), 34.0, "pink", "purple", ("gills", "legs", "paddle")),
    "shark": Flexi("Flexi shark", r"shark", (12.4, 13.0, 11.4, 9.6, 8.4), ((13.2, 5.0), (13.0, 12.0), (9.6, 21.0), (3.6, 27.5)), 20.0, "grey", "light grey", ("fins", "back fin", "fish tail")),
    "fish": Flexi("Flexi fish", r"fish|goldfish|koi|salmon|trout", (12.0, 12.0, 10.4, 8.8), ((12.6, 5.0), (12.2, 11.0), (8.4, 18.0), (3.4, 21.0)), 18.0, "orange", "white", ("fins", "stripes", "fish tail")),
    "dinosaur": Flexi("Flexi dinosaur", r"dinosaur|dino|stegosaurus|t[\s-]?rex|long\s?neck|brachiosaurus", (8.6, 9.8, 12.2, 12.4, 10.4, 8.8, 8.3), _PLAIN_HEAD, 32.0, "green", "orange", ("plates up", "late legs")),
}


def flexi(o: Dict[str, Any], gap: float) -> List[Piece]:
    kind = FLEXIS[o["animal"]]
    main, second = COLOURS[o["color"]], COLOURS[o["second"]]
    widths = kind.widths
    pieces: List[Piece] = []
    eyes: List[Solid] = []
    extras: List[Solid] = []
    has = set(kind.extras)

    # The head: its socket's middle is the first joint, at (0, 0).
    side = _smooth_side(kind.head)

    def head(inset: float) -> Ring:
        right = [(x * (1 - inset / 12.0), 2.0 + (y - 2.0) * (1 - inset / 16.0)) for x, y in side]
        return right + [(-x, y) for x, y in right[::-1]]

    top = HIGH
    solids = [_link(None, widths[0], 0.0, gap, head)]
    hx, hy = max(x for x, _ in kind.head), min(kind.head[-2][1] * 0.66, 14.0)       # (not out on a long snout)
    for s in (-1, 1):
        ex = s * hx * 0.48
        eyes.append(Solid(round_wall([(top - 1.6, 2.6), (top, 2.6), (top + 1.2, 2.2), (top + 1.9, 1.3)], (ex, hy), 24)))
    pupils = [Solid(round_wall([(top + 0.5, 1.4), (top + 2.0, 1.4), (top + 2.4, 0.9)], (s * hx * 0.48 * 0.97, hy + 0.5), 18)) for s in (-1, 1)]
    if "tongue" in has:
        extras += [_blob([(-0.9, 17.5), (0.9, 17.5), (0.9, 25.0), (3.2, 29.0), (1.9, 29.7), (0.0, 26.8), (-1.9, 29.7), (-3.2, 29.0), (-0.9, 25.0)], 0.0, 2.2, 0.3)]
    if "antennae" in has:
        extras += _both(_blob(_smooth([(3.6, 17.0), (6.0, 17.0), (8.8, 23.5), (12.4, 25.4), (12.0, 28.6), (8.0, 28.4), (5.8, 24.6)]), 0.0, 4.0))
    if "horns" in has:
        extras += _both(_blob(_smooth([(8.0, 6.0), (10.6, 8.6), (16.0, 5.6), (18.4, 0.6), (13.4, 3.0)]), 0.0, 5.0))
    if "gills" in has:
        extras += [g for a, b in ((12.8, 10.0), (12.6, 13.6), (11.4, 6.6)) for g in _both(_blob(_smooth([(a - 4, b - 1.5), (a + 4.5, b - 1.9 + (b - 10) * .5), (a + 7.5, b + (b - 10) * .8), (a + 4.5, b + 1.9 + (b - 10) * .5), (a - 4, b + 1.5)]), 0.0, 4.0))]
    pieces.append(Piece("head", main, solids, "wiggles"))
    pieces += [Piece("eyes", COLOURS["white"], eyes, on="head"), Piece("pupils", "#23252b", pupils, on="head")]
    if extras:
        pieces.append(Piece("head extras", second, extras, on="head"))

    y = 0.0
    legs = {1, 4} if "late legs" not in has else {2, 4}
    for k in range(len(widths) - 1):
        long = _link_length(widths[k], gap)
        name = f"link {k + 1}"
        pieces.append(Piece(name, main, [_moved(_link(widths[k], widths[k + 1], long, gap), 0.0, y)], "wiggles"))
        wide = min(widths[k], widths[k + 1])
        mid = -(widths[k] + gap + 0.5) - 2.6                         # the solid strip between the hollow front and the socket
        deco: List[Solid] = []
        if has & {"spikes", "plates up"}:
            r = 2.3 if "spikes" in has else 2.7
            tall = 6.5 if "spikes" in has else 8.0 + 2.0 * (wide - 8) / 3
            deco.append(Solid([(top - 0.8, _oval(r * 0.75, r, mid)), (top, _oval(r * 0.75, r, mid)), (top + tall * 0.55, _oval(r * 0.5, r * 0.75, mid - 0.3)), (top + tall, _oval(0.35, 0.5, mid - 0.9))]))
        if "diamonds" in has:
            deco.append(Solid([(top - 0.6, [(0, mid + 2.2), (-4.6, mid), (0, mid - 2.2), (4.6, mid)]), (top + 0.8, [(0, mid + 2.0), (-4.2, mid), (0, mid - 2.0), (4.2, mid)])]))
        if "dots" in has:
            deco += [Solid(round_wall([(top - 1.8, 1.6), (top + 0.3, 1.6), (top + 1.0, 1.0)], (x, mid - abs(x) * 0.1), 18)) for x in (-wide * 0.46, 0.0, wide * 0.46)]
        if "plates" in has:
            deco += [Solid([(top - 1.6, _oval(1.2, 1.9, mid - 0.2, x)), (top + 0.4, _oval(1.2, 1.9, mid - 0.2, x)), (top + 2.0, _oval(0.4, 0.8, mid - 0.6, x))]) for x in (-wide * 0.46, 0.0, wide * 0.46)]
        if "stripes" in has:
            deco.append(Solid([(top - 1.4, _pill(1.3, wide, (0.0, mid), 6)), (top + 0.7, _pill(0.9, wide, (0.0, mid), 6))]))
        if "back fin" in has and k == 1:
            deco.append(Solid([(top - 1.0, _oval(1.4, 2.1, mid)), (top, _oval(1.4, 2.1, mid)), (top + 2.2, _oval(1.3, 3.6, mid - 0.4)), (top + 6.0, _oval(1.0, 2.7, mid - 1.6)), (top + 11.0, _oval(0.5, 0.9, mid - 3.4))]))
        limbs: List[Solid] = []
        edge = wide * 0.72
        if ("legs" in has or "late legs" in has) and k in legs:
            limbs += _both(_blob(_smooth([(edge - 2.5, mid + 2.4), (edge + 5, mid + 4.4), (edge + 9, mid + 8.6), (edge + 14.0, mid + 8.8), (edge + 13.4, mid + 4.6), (edge + 9.0, mid + 0.4), (edge + 4.0, mid - 2.2), (edge - 2.5, mid - 2.2)]), 0.0, 6.0))
        if "feet" in has:
            limbs += _both(Solid(round_wall([(0.0, 2.2), (0.5, 2.7), (3.0, 2.7), (4.0, 1.8)], (wide * 0.94, mid + 0.4), 20)))
        if "fins" in has and k == 0:
            limbs += _both(_blob(_smooth([(edge - 3, mid + 2.6), (edge + 5, mid + 1.0), (edge + 15, mid - 7.5), (edge + 13.0, mid - 9.0), (edge + 4, mid - 3.6), (edge - 3, mid - 2.0)]), 0.0, 4.0))
        if "wings" in has and k == 2:                               # swept back, clear of the legs in front
            limbs += _both(_blob([(edge - 3, mid + 2.2), (edge + 8, mid + 4.2), (edge + 22, mid + 1.5), (edge + 29, mid - 7.0), (edge + 23.0, mid - 7.0), (edge + 17.5, mid - 3.6),
                                  (edge + 13.5, mid - 8.6), (edge + 8.0, mid - 4.2), (edge - 3, mid - 2.2)], 0.0, 3.2))
        if deco:
            pieces.append(Piece(f"markings {k + 1}", second, [_moved(s, 0.0, y) for s in deco], on=name))
        if limbs:
            pieces.append(Piece(f"sides {k + 1}", second if "wings" in has and k == 2 or "fins" in has and k == 0 else main, [_moved(s, 0.0, y) for s in limbs], on=name))
        y -= long

    last = widths[-1]

    def tail(inset: float) -> Ring:
        turn = math.radians(52)
        x0, y0 = (last + gap + 0.5) * math.sin(turn), -(last + gap + 0.5) * math.cos(turn)
        left = []
        for i in range(1, 13):
            t = i / 13
            wide = (x0 * (1 - t) ** 0.8 + 1.9 * t) - inset * 0.7 * (1 - 0.6 * t)
            left.append((-max(wide, 0.8), y0 - (kind.tail - abs(y0) + last) * t))
        low = left[-1][1] - 1.2 + inset * 0.4
        return left + [(-0.6, low), (0.6, low)] + [(-x, yy) for x, yy in left[::-1]]

    pieces.append(Piece("tail", main, [_moved(_link(last, None, 0.0, gap, tail), 0.0, y)], "wiggles"))
    end = y - kind.tail - last + 3.0
    fins: List[Solid] = []
    if "fish tail" in has:
        fins.append(_blob([(0, end + 8), (3.0, end + 4), (13.5, end - 8.5), (11.0, end - 10.5), (0, end - 3.5), (-11.0, end - 10.5), (-13.5, end - 8.5), (-3.0, end + 4)], 0.0, 4.5))
    if "arrow tail" in has:
        fins.append(_blob([(0, end - 9.5), (-6.5, end + 0.5), (-1.6, end - 0.6), (-1.6, end + 5), (1.6, end + 5), (1.6, end - 0.6), (6.5, end + 0.5)], 0.0, 4.5))
    if "paddle" in has:
        fins.append(_blob(_smooth([(0, end + 18), (4.6, end + 10), (5.6, end), (0, end - 7), (-5.6, end), (-4.6, end + 10)]), 0.0, 4.0))
    if fins:
        pieces.append(Piece("tail end", second, fins, on="tail"))
    return pieces


def _oval(rx: float, ry: float, y: float, x: float = 0.0) -> Ring:
    return [(x + rx * math.cos(2 * math.pi * i / 20), y + ry * math.sin(2 * math.pi * i / 20)) for i in range(20)]


def _smooth_side(points: Sequence[Point], steps: int = 5) -> Ring:
    """The head's right side as a curve, socket to nose."""
    path = [(points[0][0] * 0.9, 1.6), *points, (0.0, points[-1][1] + 0.6)]
    out: Ring = []
    for i in range(len(path) - 1):
        p0, p1, p2, p3 = (np.array(path[min(max(i + k, 0), len(path) - 1)], dtype=float) for k in (-1, 0, 1, 2))
        if i == len(path) - 2:
            p3 = np.array((-path[-2][0], path[-2][1]))               # over the nose to the other side
        for s in range(steps):
            t = s / steps
            q = 0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3)
            out.append((float(q[0]), float(q[1])))
    return out


# ======================================================================================
# what they asked for
# ======================================================================================
THINGS = ("fidget board", "fidget spinner", "gyro", "flexi", "fit test", "phone stand", "cable clip", "nut and bolt", "box")
STILL = ("phone stand", "cable clip")            # nothing on these moves: no gap to change
BEARING_SIZE = "It's made to fit a 608 bearing, so it has to stay this size. Say “without the bearing” for one that can be any size."


def fixed_size(o: Dict[str, Any]) -> str:
    """Why it can't be made bigger or smaller ("" when it can)."""
    if o.get("bearing"):
        return BEARING_SIZE
    if o["thing"] == "phone stand":
        return ("It's made to fit a " + ("tablet up to 16" if o.get("tablet") else "phone up to 12") + " mm thick in its case, so it stays "
                "this size." + ("" if o.get("tablet") else " Say “for a tablet” for the bigger one."))
    if o["thing"] == "cable clip":
        return "It's made to fit the cables, so it stays this size: say how thick they are (“for 8 mm cables”) or how many (“for 5 cables”)."
    return ""


_CABLES = re.compile(r"\b(?:for\s+)?(?P<n>one|two|three|four|five|six|seven|eight|[1-8])\s+(?:(?:thick|thin|fat|big|small|usb|power|charging|phone|"
                     r"laptop|hdmi|network|ethernet)\s+)?(?:cables?|cords?|wires?|leads?)\b")
_THICK = re.compile(r"\b(?P<mm>\d+(?:\.\d+)?)\s*(?:mm|millimet(?:er|re)s?)\b")
_FLEX = r"(?:flexi(?:ble|e)?|articulated|bendy|bending|jointed|wiggl(?:y|ing)|wriggly|floppy|fidget|moving|movable|posable|poseable|print[\s-]?in[\s-]?place)"
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "a pair of": 2, "three": 3, "four": 4, "five": 5, "six": 6, "some": 1, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
            **{str(n): n for n in range(1, 25)}}
_LOTS = r"lots\s+of|loads\s+of|many|more|extra"
_MANY = r"(?:(?P<n>" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + r")\s+|(?P<lots>" + _LOTS + r")\s+)?"
_SAYS = re.compile(r"\b(?:that\s+says?|which\s+says?|saying|says?|with\s+the\s+(?:name|words?|text|letters?)|(?:and\s+)?the\s+(?:name|words?)|named|called|write|engraved\s+with)\s+"
                   r"[\"“'‘]?(?P<words>.+?)[\"”'’]?(?=\s+(?:with|in|and|on\s+it|on\s+top|that|for)\b|[,.!?]|$)", re.I)
_PUT = re.compile(r"\b(?:put|add|with|write)\s+[\"“'‘]?(?P<words>[^,.]+?)[\"”'’]?\s+on\s+(?:it|top|the\s+(?:board|top|front))\b", re.I)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9. -]+", " ", (text or "").lower()).split()).rstrip(".")


def _colour_in(said: str) -> str:
    hit = re.search(r"\b(" + "|".join(sorted((c for c in COLOURS if c not in ("skin", "dark skin")), key=len, reverse=True)) + r")\b", said)
    return hit.group(1) if hit else ""


def _items_in(said: str) -> Tuple[List[str], str]:
    """(["gears", "sliders"], what's left of the words) -- "six buttons" is two squares of three."""
    found: List[Tuple[int, str]] = []
    for name, (_, _, pattern, _) in FIDGETS.items():
        each = {"gears": 3, "buttons": 3, "sliders": 2}.get(name, 1)

        def take(hit: "re.Match[str]") -> str:
            many = -(-_NUMBERS.get(hit.group("n") or "", 1) // each)
            if hit.group("lots") and "more" not in hit.group("lots") and "extra" not in hit.group("lots"):
                many = 2
            found.extend([(hit.start(), name)] * many)
            return " " * (hit.end() - hit.start())
        said = re.sub(r"\b" + _MANY + r"(?:" + "|".join(COLOURS) + r"\s+|little\s+|small\s+|big\s+|spinning\s+(?=gear))?(?:" + pattern + r")\b", take, said)
    return [name for _, name in sorted(found)], said


def _not_there(left: str) -> str:
    """What they asked for that a board can't have ("a lever")."""
    plain = re.sub(r"\b(?:and|a|an|the|some|any|all|with|of|on|it|in|for|my|me|that|has|have|lots|things?|stuff|parts?|to|bits?|different|moving|fidgets?|please|also|names?|words?|"
                   r"cool|fun|nice|small|big|little|too|more|another|one|couple|kinds?|sorts?|every\w*|" + "|".join(COLOURS) + r")\b", " ", left)
    return " ".join(w for w in plain.split() if not w.isdigit())[:40]


def _words_in(text: str) -> Tuple[str, str]:
    """(what it should say, the text without that)."""
    for pattern in (_SAYS, _PUT):
        hit = pattern.search(text)
        if hit and not (pattern is _PUT and _items_in(_plain(hit.group("words")))[0]):
            return hit.group("words").strip(" \"'“”‘’")[:20], (text[:hit.start()] + " " + text[hit.end():]).strip()
    return "", text


def wanted(text: str) -> Optional[Tuple[Dict[str, Any], str]]:
    """(the choices, something to say about them) when it's one of these; None for anything else."""
    words, rest = _words_in(" ".join((text or "").split()))
    said = _plain(rest)
    note = ""
    if re.search(r"\b(?:fit|gap|tolerance|clearance|printer|print)\s+(?:test|check|calibration)\b|\btest\s+(?:piece|print)\b", said):
        return clean({"thing": "fit test"}), ""
    if re.search(r"\bfidget\s+(?:board|pad|panel|plate|toy|thing|gadget|kit|cube|block|tile)s?\b|\b(?:sensory|busy)\s+board\b|\bsomething\s+to\s+fidget\s+with\b|^(?:an?\s+)?fidget$", said):
        size = "small" if re.search(r"\b(?:small|mini|tiny|little|pocket)\b", said) else "big" if re.search(r"\b(?:big|large|huge|giant|xl)\b", said) else "normal"
        head, _, tail = said.partition(" with ")
        items, left = _items_in(tail)
        if re.search(r"\bcubes?\b", said):
            note = "A cube can't be printed with its moving parts already in it, so it's a board. "
        if tail and _not_there(left):
            note += f"I don't have “{_not_there(left)}” for a board; there's {choices_said()}."
        return clean({"thing": "fidget board", "items": items or BOARDS[size], "words": words, "color": _colour_in(head if tail else said)}), note.strip()
    if re.search(r"\b(?:fidget|hand|finger)\s+spinners?\b", said):
        arms = re.search(r"\b(?P<n>two|three|four|five|six|[2-6])[\s-]*(?:arm|side|point|blade|prong|wing|lobe|leg)(?:s|ed)?\b", said)
        return clean({"thing": "fidget spinner", "arms": _NUMBERS[arms.group("n")] if arms else 3, "bearing": bool(re.search(r"\bbearings?\b|\b608\b", said)), "color": _colour_in(said)}), ""
    if re.search(r"\bgyro(?:scope|scopic)?s?\b|\bgimbal\b", said):
        return clean({"thing": "gyro", "key ring": not re.search(r"\b(?:no|without)\b.*\b(?:loop|ring|chain)\b", said), "color": _colour_in(said)}), ""
    if re.search(r"\b(?:phone|tablet|ipad|mobile|cell\s*phone)\s+(?:stand|holder|dock|rest)s?\b|\bstands?\s+for\s+(?:my\s+|a\s+|the\s+)?(?:phone|tablet|ipad)\b", said) \
            and not re.search(r"\b(?:bendy|bending|flexi\w*|flexible|articulated|jointed|wiggl\w*|pos[e]?able|adjustable|fold(?:ing|able|s)?|tripod)\b", said):
        return clean({"thing": "phone stand", "tablet": bool(re.search(r"\b(?:tablet|ipad)\b", said)), "color": _colour_in(said)}), ""
    if re.search(r"\b(?:cable|cord|wire|charger|lead)\s+(?:clips?|holders?|organi[sz]ers?|tid(?:y|ies)|keepers?|guides?|management)\b", said):
        many, mm = _CABLES.search(said), _THICK.search(said)
        thick = float(mm.group("mm")) if mm else 8.0 if re.search(r"\b(?:thick|fat|big|power|laptop)\b", said) else \
            3.5 if re.search(r"\b(?:thin|small|tiny|earphone|headphone)\b", said) else 5.0
        return clean({"thing": "cable clip", "cables": _NUMBERS[many.group("n")] if many else 3, "thick": thick, "color": _colour_in(said)}), ""
    if re.search(r"\b(?:nut\s+and\s+(?:a\s+)?(?:bolt|screw)|(?:bolt|screw)\s+and\s+(?:a\s+)?nut)s?\b", said):
        return clean({"thing": "nut and bolt", "color": _colour_in(said)}), ""
    if re.search(r"\b(?:box|case|container|tin)\s+with\s+(?:a\s+)?(?:sliding\s+|slide[\s-]+on\s+|hinged?\s+)?lid\b|\bslid(?:ing|e)[\s-]+lid\b|"
                 r"\b(?:hinged?|trinket|storage|pill|jewel(?:le)?ry|keepsake|treasure)\s+box(?:es)?\b|\bbox\s+with\s+(?:a\s+)?hinges?\b", said):
        if re.search(r"\bhinge", said):
            note = ("A printed hinge needs pins lying on their side, which I can't make yet, so this one has a lid that slides in "
                    "instead: both print flat, without supports.")
        return clean({"thing": "box", "color": _colour_in(said)}), note
    if re.search(r"\b" + _FLEX + r"\b", said) and not re.search(r"\b(?:phone|stand|arm|lamp|holder|robot|car|truck|train|stor(?:y|ies)|schedule|plan)\b", said):
        animal = animal_in(said)
        if animal:
            front = said.split(" with ")[0]
            return clean({"thing": "flexi", "animal": animal, "color": _colour_in(front), "second": _colour_in(said[len(front):])}), ""
        if re.search(r"\b(?:flexi\w*|articulated|wiggly|print[\s-]?in[\s-]?place)\b", said):
            raise WorksError(f"The wiggly animals I can make are a {', '.join(list(FLEXIS)[:-1])} or {list(FLEXIS)[-1]}.".replace("a axolotl", "axolotl"))
    return None


def animal_in(said: str) -> str:
    return next((name for name, kind in FLEXIS.items() if re.search(rf"\b(?:{kind.words})s?\b", said)), "")


def choices_said() -> str:
    return "gears, dials, sliders, joysticks, buttons, bumps, ridges, a thumb dip and a spiral"


def extras(items: Sequence[str]) -> List[str]:
    """The textures in squares nobody asked anything for."""
    left = [i for i, _, _ in _arranged(items)[2]]
    for item in items:
        left.remove(item)
    return left


def on_it(items: Sequence[str]) -> str:
    """"Three gears that turn each other, two sliders and a joystick"."""
    said = []
    for item in dict.fromkeys(items):
        many, about = list(items).count(item), FIDGETS[item][3]
        each = {"gears": 3, "sliders": 2, "buttons": 3}.get(item)
        if many > 1 and each:
            about = re.sub(r"^\w+", str(many * each), about)
        elif many > 1 and about.startswith("a "):
            about = {"dial": "{} dials to spin", "joystick": "{} joysticks", "dish": "{} smooth dips for a thumb", "spiral": "{} spiral grooves to trace",
                     "plain": "{} plain squares"}[item].format(many)
        said.append(about)
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]


def clean(raw: Dict[str, Any]) -> Dict[str, Any]:
    """The choices, every one there and allowed."""
    thing = raw.get("thing")
    if thing not in THINGS:
        raise WorksError("I don't know how to make that so it works.")
    out: Dict[str, Any] = {"thing": thing, "gap": None if raw.get("gap") is None else round(min(max(float(raw["gap"]), GAP_MIN), GAP_MAX), 2),
                           "scale": round(min(max(float(raw.get("scale") or 1.0), SCALE_MIN), SCALE_MAX), 4)}
    usual = {"fidget board": "navy", "fidget spinner": "blue", "gyro": "navy", "fit test": "navy", "phone stand": "white", "cable clip": "black",
             "nut and bolt": "orange", "box": "teal"}.get(thing, "green")
    if thing == "fidget board":
        out["items"] = [i for i in raw.get("items") or BOARDS["normal"] if i in FIDGETS]
        if all(i == "plain" for i in out["items"]):
            raise WorksError("That would leave nothing on it.")
        out["words"] = " ".join(str(raw.get("words") or "").split())[:20]
        _arranged(out["items"])
    elif thing == "fidget spinner":
        out.update(arms=min(max(int(raw.get("arms") or 3), 2), 6), bearing=bool(raw.get("bearing")))
        if out["bearing"]:
            out["scale"] = 1.0                       # a bearing only comes in its own size
    elif thing == "gyro":
        out["key ring"] = raw.get("key ring", True) is not False
    elif thing == "phone stand":
        out["tablet"] = bool(raw.get("tablet"))
        out["scale"] = 1.0                           # its slot is measured for a phone
    elif thing == "cable clip":
        out["cables"] = min(max(int(raw.get("cables") or 3), 1), 8)
        out["thick"] = round(min(max(float(raw.get("thick") or 5.0), 2.5), 12.0), 1)
        out["scale"] = 1.0                           # its channels are measured for the cables
    elif thing == "flexi":
        out["animal"] = raw.get("animal") if raw.get("animal") in FLEXIS else "dragon"
        kind = FLEXIS[out["animal"]]
        usual = kind.main
        out["second"] = raw.get("second") if raw.get("second") in COLOURS else kind.second
    out["color"] = raw.get("color") if raw.get("color") in COLOURS else usual
    if thing == "flexi" and COLOURS[out["second"]] == COLOURS[out["color"]]:
        out["second"] = "white" if out["color"] != "white" else "orange"
    return out


_ADD = re.compile(r"^(?:add|put\s+(?:on|in)|include|give\s+it|and|with|(?:it\s+)?(?:has|needs))\s+(?P<what>.+)$")
_DROP = re.compile(r"^(?:remove|take\s+(?:off|out|away)|get\s+rid\s+of|drop|delete|no|without|lose)\s+(?P<what>.+)$")
_SWAP = re.compile(r"^(?:swap|replace|change|switch)\s+(?P<old>.+?)\s+(?:with|for|to|into)\s+(?P<new>.+)$")


def changed(now: Dict[str, Any], change: str, usual_gap: float = GAP) -> Optional[Dict[str, Any]]:
    """The choices with the change made; None when it isn't one of the changes these can have."""
    text = " ".join((change or "").replace("’", "'").split()).strip(" .!?")
    said = re.sub(r"^(?:please\s+|and\s+|so\s+(?:that\s+)?)", "", _plain(text))
    said = re.sub(r"\s+(?:please|instead)$", "", said)
    gap = now["gap"] if now["gap"] is not None else usual_gap
    new = dict(now)
    thing = now["thing"]
    if thing == "cable clip":
        many, mm = _CABLES.search(said), _THICK.search(said)
        if many or mm:
            return clean({**new, **({"cables": _NUMBERS[many.group("n")]} if many else {}), **({"thick": float(mm.group("mm"))} if mm else {})})
        more = re.fullmatch(r"(?:add|one\s+more|another)\s+(?:a\s+|one\s+)?(?:cable|cord|wire|lead|channel|slot)|(?:make\s+it\s+)?(?:wider|longer)", said)
        fewer = re.fullmatch(r"(?:remove|take\s+away|drop|one\s+less|one\s+fewer)\s+(?:a\s+|one\s+)?(?:cable|cord|wire|lead|channel|slot)|(?:make\s+it\s+)?(?:narrower|shorter)", said)
        if more or fewer:
            return clean({**new, "cables": now["cables"] + (1 if more else -1)})
        if re.search(r"\b(?:thicker|fatter|bigger|wider)\s+(?:cables?|cords?|wires?|channels?|holes?|slots?)\b|\b(?:loose[rn]?|too\s+tight|doesn't\s+fit|won't\s+fit|don't\s+fit)\b", said):
            return clean({**new, "thick": now["thick"] + (1.5 if re.search(r"thick|fat|bigger|wider", said) else 0.5)})
        if re.search(r"\b(?:thinner|smaller|narrower)\s+(?:cables?|cords?|wires?|channels?|holes?|slots?)\b|\b(?:tighter|too\s+loose|falls?\s+out)\b", said):
            return clean({**new, "thick": now["thick"] - (1.5 if re.search(r"thin|smaller|narrower", said) else 0.5)})
    if thing == "phone stand":
        if re.search(r"\b(?:tablet|ipad|bigger\s+(?:one|stand|slot)|wider\s+slot)\b", said):
            return clean({**new, "tablet": True})
        if re.search(r"\b(?:phone|mobile|smaller\s+(?:one|stand))\b", said):
            return clean({**new, "tablet": False})
        if re.search(r"\b(?:loose[rn]?|tighter|too\s+(?:tight|loose)|gaps?|stuck)\b", said):
            raise WorksError("Nothing on it moves, so it has no gap. " + fixed_size(now))
    number = re.search(r"\bgaps?\b.*?(?P<a>\d*\.\d+|\d)|(?P<b>\d*\.\d+)\s*(?:mm)?\s+gaps?\b", said)
    if number:
        return clean({**new, "gap": float(number.group("a") or number.group("b"))})
    if re.search(r"\b(?:loose[rn]?|too\s+tight|stuck|fused|more\s+(?:room|gap|space|play)|bigger\s+gaps?)\b", said):
        if gap >= GAP_MAX:
            raise WorksError(f"{GAP_MAX:g} mm is as loose as it can be: any more and the parts could come out.")
        return clean({**new, "gap": gap + 0.1})
    if re.search(r"\b(?:tighter|too\s+loose|wobbly|rattles?|rattly|less\s+(?:gap|play|room)|smaller\s+gaps?)\b", said):
        if gap <= GAP_MIN:
            raise WorksError(f"{GAP_MIN:g} mm is as tight as it can be: any less and the parts print as one lump.")
        return clean({**new, "gap": gap - 0.1})
    if fixed_size(now) and re.search(r"\b(?:bigger|larger|smaller)\b", said):
        raise WorksError(fixed_size(now))
    if re.fullmatch(r"(?:make\s+it\s+|it's\s+|its\s+)?(?:a\s+(?:bit|little)\s+)?(?P<way>bigger|larger|smaller)", said):
        return clean({**new, "scale": now["scale"] * (0.8 if said.endswith("smaller") else 1.25)})
    if thing == "fidget board":
        if re.search(r"\b(?:remove|no|without|take\s+off|delete)\s+(?:the\s+)?(?:name|words?|text|letters?|writing)\b", said):
            return clean({**new, "words": ""})
        hit = re.match(r"(?:make\s+it\s+say|it\s+says|change\s+the\s+(?:name|words?|text)\s+to)\s+(?P<words>.+)$", text, re.I)
        words = hit.group("words").strip("\"'“”") if hit else _words_in(text)[0]
        if words:
            return clean({**new, "words": words})
        swap, add, drop = _SWAP.match(said), _ADD.match(said), _DROP.match(said)
        items, spare = list(now["items"]), extras(now["items"])
        if swap and _items_in(swap.group("old"))[0] and _items_in(swap.group("new"))[0]:
            old, coming = _items_in(swap.group("old"))[0][0], _items_in(swap.group("new"))[0]
            if old in spare and old not in items:                    # what's asked for goes where the spare texture was
                return clean({**new, "items": items + coming})
            if old not in items:
                raise WorksError(f"There's no {old} on it. It has {on_it(items + spare)}.")
            at = items.index(old)
            return clean({**new, "items": items[:at] + coming + items[at + 1:]})
        if drop and _items_in(drop.group("what"))[0]:
            for item in _items_in(drop.group("what"))[0]:
                if item in spare and item not in items:
                    items.append("plain")
                elif item not in items:
                    raise WorksError(f"There's no {item} on it. It has {on_it(items + spare)}.")
                else:
                    items.remove(item)
            if not items:
                raise WorksError("That would leave nothing on it.")
            return clean({**new, "items": items})
        if add and _items_in(add.group("what"))[0]:
            return clean({**new, "items": items + _items_in(add.group("what"))[0]})
        if add and _not_there(add.group("what")):
            raise WorksError(f"I don't have “{_not_there(add.group('what'))}” for a board; there's {choices_said()}.")
    if thing == "fidget spinner":
        arms = re.search(r"\b(?P<n>two|three|four|five|six|[2-6])[\s-]*(?:arm|side|point|blade|prong|lobe|leg)(?:s|ed)?\b", said)
        if arms:
            return clean({**new, "arms": _NUMBERS[arms.group("n")]})
        if re.search(r"\bbearings?\b|\b608\b", said):
            return clean({**new, "bearing": not re.search(r"\b(?:no|without|remove)\b", said)})
    if thing == "gyro" and re.search(r"\b(?:loop|ring|key\s?(?:chain|ring))\b", said) and not _colour_in(said):
        return clean({**new, "key ring": not re.search(r"\b(?:no|without|remove|take)\b", said)})
    if thing == "flexi" and animal_in(said) and animal_in(said) != now["animal"]:
        return clean({"thing": "flexi", "animal": animal_in(said), "gap": now["gap"], "scale": now["scale"], "color": _colour_in(said)})
    color = _colour_in(said)
    paint = re.fullmatch(r"(?:(?:make|paint|turn|colou?r|change)\s+)?(?P<what>it|them|the\s+[a-z ]+?|its\s+[a-z ]+?|everything)?\s*(?:to\s+|in\s+|is\s+|are\s+)?" + re.escape(color), said) if color else None
    if paint:
        what = re.sub(r"^(?:the|its)\s+", "", paint.group("what") or "it")
        if thing == "flexi" and re.search(r"\b(?:spikes?|dots?|spots?|markings?|stripes?|plates?|wings?|horns?|gills?|fins?|tongue|antennae?|diamonds?)\b", what):
            return clean({**new, "second": color})
        if what in ("it", "everything", "board", "plate", "body", "frame", "spinner", "gyro", "stand", "clip", "box", "bolt", "nut", "them",
                    "nut and bolt", now.get("animal", "")):
            return clean({**new, "color": color})
    return None


def left_over(o: Dict[str, Any]) -> str:
    """Said when a board has squares that nothing was asked for."""
    spare = extras(o["items"]) if o["thing"] == "fidget board" else []
    if not spare:
        return ""
    return f"The {'space' if len(spare) == 1 else f'{len(spare)} spaces'} left over {'has' if len(spare) == 1 else 'have'} {on_it(spare)}. "


def can_change(now: Dict[str, Any]) -> str:
    """What to suggest when a change isn't one of these."""
    if now["thing"] == "phone stand":
        return "whether it's for a phone or a tablet (“for a tablet”), and its colour"
    if now["thing"] == "cable clip":
        return "how many cables (“for 5 cables”), how thick they are (“for 8 mm cables”), and its colour"
    return {"fidget board": "what's on it (“add a joystick”, “swap the dish for buttons”), its name (“make it say LEO”), its colour",
            "fidget spinner": "its arms (“give it 4 arms”), whether it's for a 608 bearing, its colour", "gyro": "its colour, or the loop for a key ring",
            "flexi": "its colours (“make the spikes yellow”), or which animal", "fit test": "its colour", "nut and bolt": "its colour",
            "box": "its colour"}[now["thing"]] + ", its size, and the gap (“looser”, “tighter”)"


def title(o: Dict[str, Any]) -> str:
    if o["thing"] == "flexi":
        return FLEXIS[o["animal"]].title
    if o["thing"] == "fidget board":
        return f"{o['words']} fidget board" if o["words"] else "Fidget board"
    if o["thing"] == "cable clip":
        return f"Cable clip for {o['cables']} cable{'s' if o['cables'] != 1 else ''}"
    return {"gyro": "Gyro keychain" if o.get("key ring") else "Gyro", "fit test": "Fit test", "phone stand": "Tablet stand" if o.get("tablet") else "Phone stand",
            "nut and bolt": "Nut and bolt", "box": "Box with a sliding lid"}.get(o["thing"], "Fidget spinner")


def pieces(o: Dict[str, Any], usual_gap: float = GAP) -> List[Piece]:
    """In millimetres. Scaled things keep the same gap: a smaller one mustn't weld itself together."""
    gap = o["gap"] if o["gap"] is not None else usual_gap
    from . import everyday3d

    make = {"fidget board": board, "fidget spinner": spinner, "gyro": gyro, "flexi": flexi, "fit test": fit_test, "phone stand": everyday3d.phone_stand,
            "cable clip": everyday3d.cable_clip, "nut and bolt": everyday3d.nut_and_bolt, "box": everyday3d.box}[o["thing"]]
    by = o["scale"]
    made = make(o, gap / by)
    if by == 1.0:
        return made

    def wall(w: Wall) -> Wall:
        return [(z * by, [(x * by, y * by) for x, y in r]) for z, r in w]
    return [p._replace(solids=[Solid(wall(s.outer), [wall(h) for h in s.holes], [wall(q) for q in s.pits]) for s in p.solids]) for p in made]


def spec(o: Dict[str, Any], usual_gap: float = GAP) -> Dict[str, Any]:
    """An ordinary model (models3d.py: centimetres, y up), whose parts carry their own outlines."""
    o = clean(o)
    o["gap"] = o["gap"] if o["gap"] is not None else usual_gap
    if o["thing"] not in ("fit test", *STILL) and o["gap"] / o["scale"] > GAP_HOLDS:
        raise WorksError(f"At that size a {o['gap']:g} mm gap is so wide that the parts could come out. Make it at least {o['gap'] / GAP_HOLDS:.2g} times its usual size, or tighter.")
    parts = []
    for piece in pieces(o):
        points = np.array([(x, y) for s in piece.solids for _, ring in s.outer for x, y in ring])
        zs = [z for s in piece.solids for z, _ in s.outer]
        low, high = points.min(axis=0), points.max(axis=0)

        def wall(w: Wall) -> List[Any]:
            return [[round(z, 3), [[round(x, 3), round(y, 3)] for x, y in r]] for z, r in w]
        parts.append({"name": piece.name, "shape": "fitted", "color": piece.color, "turn": [0.0, 0.0, 0.0],
                      "size": [round(float(high[0] - low[0]) / 10, 4), round((max(zs) - min(zs)) / 10, 4), round(float(high[1] - low[1]) / 10, 4)],
                      "at": [round(float(low[0] + high[0]) / 20, 4), round((max(zs) + min(zs)) / 20, 4), round(-float(low[1] + high[1]) / 20, 4)],
                      **({"moves": piece.moves} if piece.moves else {}),
                      "solids": [{"outer": wall(s.outer), **({"holes": [wall(h) for h in s.holes]} if s.holes else {}), **({"pits": [wall(p) for p in s.pits]} if s.pits else {})}
                                 for s in piece.solids]})
    return {"title": title(o), "units": "cm", "parts": parts, "works": o}


def part_mesh(solids: Sequence[Dict[str, Any]]) -> shapes3d.Mesh:
    """A "fitted" part's mesh in centimetres, y up, in place."""
    found = [mesh(Solid(s["outer"], s.get("holes") or [], s.get("pits") or [])) for s in solids]
    v, f = shapes3d.joined(found)
    return np.column_stack([v[:, 0], v[:, 2], -v[:, 1]]) / 10.0, f


def how_to_print(o: Dict[str, Any]) -> str:
    gap = f"{o['gap']:g} mm"
    if o["thing"] == "fit test":
        return ("Print it flat as it is, no supports, 0.2 mm layers. When it's cool, turn each dial with a coin. The smallest number that turns freely is your "
                "printer's gap: tell me, e.g. “my printer's gap is 0.3”, and everything I make from then on uses it.")
    if o["thing"] == "phone stand":
        sizes = {"tablet": "a tablet up to 16 mm thick", "phone": "a phone up to 12 mm thick"}["tablet" if o.get("tablet") else "phone"]
        return ("Print it standing as it is: no supports, 0.2 mm layers, 3 walls, 15% infill. It holds " + sizes + ", case and all, leaning "
                "back on the ledge; the charging cable goes down the slot in the front.")
    if o["thing"] == "cable clip":
        return (f"Print it standing as it is: no supports, 0.2 mm layers, 3 walls. Push each cable in from the front: the openings are a little "
                f"narrower than a {o['thick']:g} mm cable, so it clicks in and stays. Stick the flat back to a desk or wall with double-sided tape.")
    if o["thing"] == "nut and bolt":
        return (f"Print them as they lie, the bolt standing on its head and the nut flat: no supports, 0.2 mm layers, 3 walls, 20% infill. The thread "
                f"has a {gap} gap. If the nut is stiff, run it up and down a few times; if it won't go on, make it looser.")
    if o["thing"] == "box":
        return (f"Print both as they lie, the box open side up and the lid flat: no supports, 0.2 mm layers, 3 walls, 15% infill. The lid slides in "
                f"from the low end and sits flush with the top, with a {gap} gap. If it's stiff, make it looser.")
    if o["thing"] == "fidget spinner" and o["bearing"]:
        return ("Print it flat as it is, no supports, 0.2 mm layers, 4 walls. Then press a 608 bearing (the skate kind: 22 mm across, 8 mm hole) into the middle, "
                "and the two caps into the bearing, one from each side.")
    free = {"fidget board": "turn and push each one to crack it loose", "fidget spinner": "hold the middle and twist to crack it loose",
            "gyro": "press the middle and work outwards to crack the rings loose", "flexi": "bend each joint gently to crack it loose"}[o["thing"]]
    return (f"Print it flat as it is: no supports, 0.2 mm layers, 3 walls, 15% infill. Nothing to put together: the moving parts print in place with a {gap} gap. "
            f"When it's cool, {free}. If they're stuck, make it looser; “make me a fit test” finds the right gap for your printer.")
