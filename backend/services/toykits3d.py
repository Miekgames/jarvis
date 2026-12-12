"""Kits for toys (2.0.3): animals, creatures, people, vehicles and things that swim.

A small AI on this PC is good at knowing that a dragon has horns, bat wings and a thick tail, and bad at working out
where in space a wing goes. So it only picks from lists -- {"kit": "animal", "horns": "dragon", "extras": ["bat
wings"]} -- and the code here puts every part in the right place, whatever the mix. A kit's result is an ordinary
design (models3d.py checks it like any other).

Centimetres, Y up, the front faces +z; "mirror" makes the part on the other side too.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Tuple

Parts = List[Dict[str, Any]]
Vec = Tuple[float, float, float]

COLOURS = {
    "red": "#e2483d", "orange": "#f08a3c", "yellow": "#f7c548", "green": "#58b368", "blue": "#3b82d0", "purple": "#8a5fd0", "pink": "#f29ab8",
    "white": "#f4f4f2", "black": "#2b2d33", "grey": "#8f959e", "gray": "#8f959e", "silver": "#c0c4cc", "gold": "#d9ab34", "golden": "#d9ab34",
    "brown": "#8a5a3b", "tan": "#d9b68c", "cream": "#f3e6c8", "teal": "#2a9d8f", "turquoise": "#3cc8b4", "navy": "#2f4a78", "lime": "#9bd13c",
    "maroon": "#8c2b3a", "light blue": "#9fd3ee", "dark blue": "#2f4a78", "dark green": "#2f6b3c", "light green": "#a5d88b",
    "dark grey": "#555b66", "light grey": "#c9cdd4", "skin": "#e8b48c", "dark skin": "#8d5a3a", "violet": "#8a5fd0", "cyan": "#38c6d9",
}
WHITE, BLACK, CREAM, GOLD, SILVER = COLOURS["white"], "#23252b", COLOURS["cream"], COLOURS["gold"], COLOURS["silver"]


def colour(value: Any, usual: str) -> str:
    text = str(value or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", text):
        return text
    return COLOURS.get(text, COLOURS.get(text.split()[-1] if text else "", usual))


def part(name: str, shape: str, size: Any, at: Any, color: str, **more: Any) -> Dict[str, Any]:
    made: Dict[str, Any] = {"name": name, "shape": shape, "color": color}
    if size is not None:
        made["size"] = [round(float(s), 3) for s in size]
    if at is not None:
        made["at"] = [round(float(a), 3) for a in at]
    if "points" in more:
        more["points"] = [[round(float(n), 3) for n in p] for p in more["points"]]
    return {**made, **more}


def _from(c: Vec, unit: float) -> Callable[..., Vec]:
    """Places on a head: (x, y, z) in heads from its middle."""
    return lambda x, y, z: (c[0] + x * unit, c[1] + y * unit, c[2] + z * unit)


# ======================================================================================
# heads: the same ears, horns, eyes and hats for everyone
# ======================================================================================
def _eyes(c: Vec, d: float, how: str = "two", big: float = 0.25) -> Parts:
    at = _from(c, d)
    if how == "one":
        return [part("eye", "sphere", [.42 * d, .42 * d, .26 * d], at(0, .12, .41), WHITE),
                part("pupil", "sphere", [.2 * d, .22 * d, .12 * d], at(0, .12, .53), BLACK)]
    out = [part("eye", "sphere", [big * d, big * 1.08 * d, big * .72 * d], at(.2, .13, .41), WHITE, mirror=True),
           part("pupil", "sphere", [big * .5 * d, big * .56 * d, big * .4 * d], at(.19, .13, .41 + big * .28), BLACK, mirror=True)]
    if how == "three":
        out += [part("third eye", "sphere", [big * d, big * d, big * .72 * d], at(0, .34, .35), WHITE),
                part("third pupil", "sphere", [big * .5 * d, big * .56 * d, big * .4 * d], at(0, .35, .35 + big * .27), BLACK)]
    if how == "sleepy":
        out = [part("closed eye", "bent", None, None, BLACK, points=[at(.1, .14, .46), at(.2, .09, .44), at(.29, .14, .39)], thick=.05 * d, mirror=True)]
    return out


GLASSES = ("none", "glasses", "sunglasses")


def _glasses(kind: str, x: float, y: float, z: float, size: float, back: float) -> Parts:
    """In front of eyes at (±x, y, z); each glass `size` across, with arms going `back`."""
    if kind not in ("glasses", "sunglasses"):
        return []
    glass = (part("dark glass", "sphere", [size * .94, size * .86, size * .3], [x, y, z], BLACK, mirror=True) if kind == "sunglasses"
             else part("rim", "torus", [size, size, size * .22], [x, y, z], BLACK, axis="z", hole=.76, mirror=True))
    return [glass, part("glasses bridge", "bent", None, None, BLACK, points=[[-x * .62, y + size * .22, z], [0, y + size * .3, z + size * .06], [x * .62, y + size * .22, z]], thick=size * .17),
            part("glasses arm", "bent", None, None, BLACK, points=[[x + size * .36, y + size * .2, z - size * .02], [x + size * .52, y + size * .22, z - size * .2], [x + size * .62, y + size * .2, z - back]],
                 thick=size * .15, mirror=True)]


def _ears(kind: str, c: Vec, d: float, main: str, inner: str) -> Parts:
    at = _from(c, d)
    if kind == "pointy":
        return [part("ear", "cone", [.34 * d, .46 * d, .2 * d], at(.27, .5, -.02), main, turn=[0, 0, 340], mirror=True),
                part("inner ear", "cone", [.18 * d, .28 * d, .12 * d], at(.27, .48, .06), inner, turn=[0, 0, 340], mirror=True)]
    if kind == "floppy":
        return [part("ear", "bent", None, None, inner, points=[at(.34, .34, -.05), at(.54, .22, -.03), at(.57, -.16, .02)], thick=.26 * d, end=.34 * d, mirror=True)]
    if kind == "round":
        return [part("ear", "sphere", [.4 * d, .4 * d, .22 * d], at(.36, .4, -.04), main, mirror=True),
                part("inner ear", "sphere", [.25 * d, .25 * d, .12 * d], at(.36, .4, .05), inner, mirror=True)]
    if kind == "big":
        return [part("ear", "sphere", [.86 * d, .95 * d, .17 * d], at(.74, .06, -.12), main, turn=[0, 335, 0], mirror=True),
                part("inner ear", "sphere", [.62 * d, .7 * d, .1 * d], at(.73, .06, -.05), inner, turn=[0, 335, 0], mirror=True)]
    if kind == "long":
        return [part("ear", "sphere", [.25 * d, .95 * d, .18 * d], at(.22, .8, -.06), main, turn=[0, 0, 350], mirror=True),
                part("inner ear", "sphere", [.14 * d, .7 * d, .1 * d], at(.22, .8, .02), inner, turn=[0, 0, 350], mirror=True)]
    if kind == "sideways":
        return [part("ear", "sphere", [.5 * d, .24 * d, .16 * d], at(.6, .2, -.08), main, turn=[0, 0, 350], mirror=True),
                part("inner ear", "sphere", [.34 * d, .14 * d, .1 * d], at(.62, .2, -.02), inner, turn=[0, 0, 350], mirror=True)]
    return []


def _horns(kind: str, c: Vec, d: float, accent: str, face: float = 0.0) -> Parts:
    """`face`: how much further forward (in head sizes) the nose is than a four-legged animal's: an upright creature's
    short face is about -.3, and horns that sit on the nose move with it."""
    at = _from(c, d)
    if kind == "small":
        return [part("horn", "bent", None, None, CREAM, points=[at(.2, .42, 0), at(.4, .54, .02), at(.46, .76, .05)], thick=.15 * d, end=.05 * d, mirror=True)]
    if kind == "curved":
        return [part("horn", "bent", None, None, CREAM, points=[at(.18, .4, .05), at(.3, .7, -.15), at(.46, .55, -.48), at(.58, .22, -.4)], thick=.2 * d, end=.07 * d, mirror=True)]
    if kind == "antlers":
        wood = COLOURS["brown"]
        return [part("antler", "bent", None, None, wood, points=[at(.16, .42, -.05), at(.3, .75, -.12), at(.56, 1.0, -.1), at(.6, 1.35, -.02)], thick=.11 * d, end=.07 * d, mirror=True),
                part("antler branch", "bent", None, None, wood, points=[at(.3, .74, -.12), at(.22, 1.0, 0), at(.26, 1.2, .06)], thick=.09 * d, end=.06 * d, mirror=True),
                part("antler tip", "bent", None, None, wood, points=[at(.55, 1.0, -.1), at(.8, 1.08, -.05), at(.86, 1.26, 0)], thick=.09 * d, end=.06 * d, mirror=True)]
    if kind == "unicorn":
        return [part("horn", "cone", [.18 * d, .8 * d, .18 * d], at(0, .78, .25), GOLD, turn=[20, 0, 0]),
                part("horn ring", "torus", [.2 * d, .08 * d, .2 * d], at(0, .6, .19), WHITE, hole=.5, turn=[20, 0, 0])]
    if kind == "rhino":
        return [part("horn", "bent", None, None, CREAM, points=[at(0, -.08, .86 + face), at(0, .2, 1.02 + face), at(0, .46, 1.0 + face)], thick=.26 * d, end=.05 * d),
                part("little horn", "cone", [.15 * d, .24 * d, .15 * d], at(0, .17, .66 + face), CREAM, turn=[15, 0, 0])]
    if kind == "three":
        return [part("frill", "sphere", [1.5 * d, 1.35 * d, .22 * d], at(0, .28, -.3), accent, turn=[340, 0, 0]),
                part("brow horn", "bent", None, None, CREAM, points=[at(.22, .36, .26), at(.28, .6, .5), at(.3, .72, .86)], thick=.17 * d, end=.04 * d, mirror=True),
                part("nose horn", "cone", [.15 * d, .26 * d, .15 * d], at(0, .12, .8 + face), CREAM, turn=[20, 0, 0])]
    if kind == "dragon":
        return [part("horn", "bent", None, None, CREAM, points=[at(.2, .4, -.05), at(.28, .68, -.22), at(.32, .86, -.55)], thick=.17 * d, end=.04 * d, mirror=True)]
    if kind == "devil":
        return [part("horn", "bent", None, None, accent, points=[at(.22, .4, .08), at(.34, .6, .1), at(.3, .8, .14)], thick=.17 * d, end=.04 * d, mirror=True)]
    if kind == "antennae":
        return [part("antenna", "bent", None, None, accent, points=[at(.14, .42, .05), at(.24, .74, .08), at(.36, .95, .12)], thick=.07 * d, mirror=True),
                part("antenna ball", "sphere", [.17 * d] * 3, at(.37, .98, .13), accent, mirror=True)]
    return []


HATS = ("none", "cap", "crown", "party hat", "wizard hat", "witch hat", "top hat", "cowboy hat", "pirate hat", "santa hat", "chef hat", "hard hat",
        "fire helmet", "police hat", "knight helmet", "viking helmet", "space helmet", "bow", "headband", "halo", "flower", "beanie")


def _hat(kind: str, c: Vec, d: float, accent: str) -> Parts:
    """On a round head `d` across with its middle at `c`."""
    at = _from(c, d)
    if kind == "cap":
        return [part("cap", "dome", [1.06 * d, .5 * d, 1.06 * d], at(0, .34, -.02), accent),
                part("cap peak", "roundbox", [.7 * d, .09 * d, .5 * d], at(0, .15, .58), accent, round=1)]
    if kind == "crown":
        spikes = [part(f"crown point {i + 1}", "cone", [.16 * d, .24 * d, .16 * d], at(x, .68, z), GOLD) for i, (x, z) in
                  enumerate(((0, .3), (.285, .093), (.176, -.243), (-.176, -.243), (-.285, .093)))]
        return [part("crown band", "cylinder", [.76 * d, .24 * d, .76 * d], at(0, .47, 0), GOLD), *spikes,
                part("crown jewel", "sphere", [.14 * d, .14 * d, .1 * d], at(0, .48, .38), COLOURS["red"])]
    if kind == "party hat":
        return [part("party hat", "cone", [.6 * d, .8 * d, .6 * d], at(0, .78, 0), accent), part("pompom", "sphere", [.2 * d] * 3, at(0, 1.18, 0), WHITE)]
    if kind in ("wizard hat", "witch hat"):
        felt, band = (accent, GOLD) if kind == "wizard hat" else (BLACK, accent)
        out = [part("hat brim", "cylinder", [1.5 * d, .08 * d, 1.5 * d], at(0, .3, 0), felt),
               part("hat point", "bent", None, None, felt, points=[at(0, .34, 0), at(0, .85, -.03), at(.05, 1.28, -.16), at(.16, 1.52, -.2)], thick=.92 * d, end=.1 * d),
               part("hat band", "cylinder", [.97 * d, .13 * d, .97 * d], at(0, .4, 0), band)]
        return out + ([part("hat star", "star", [.28 * d, .28 * d, .1 * d], at(0, .7, .37), GOLD, turn=[340, 0, 0])] if kind == "wizard hat" else [])
    if kind == "top hat":
        return [part("hat brim", "cylinder", [1.3 * d, .08 * d, 1.3 * d], at(0, .34, 0), BLACK), part("hat", "cylinder", [.84 * d, .78 * d, .84 * d], at(0, .72, 0), BLACK),
                part("hat band", "cylinder", [.87 * d, .14 * d, .87 * d], at(0, .44, 0), accent)]
    if kind == "cowboy hat":
        return [part("hat brim", "sphere", [1.75 * d, .16 * d, 1.3 * d], at(0, .34, 0), COLOURS["brown"]),
                part("hat", "roundbox", [.8 * d, .58 * d, .9 * d], at(0, .6, 0), COLOURS["brown"], round=.8), part("hat band", "cylinder", [.84 * d, .11 * d, .93 * d], at(0, .42, 0), accent)]
    if kind == "pirate hat":
        return [part("hat", "cutout", [1.5 * d, .72 * d, .5 * d], at(0, .6, .12), BLACK, points=[[0, 0], [1.5, 0], [1.7, .35], [1.15, .5], [.75, .95], [.35, .5], [-.2, .35]]),
                part("hat back", "dome", [1.02 * d, .42 * d, 1.0 * d], at(0, .38, -.04), BLACK),
                part("hat badge", "sphere", [.22 * d, .22 * d, .1 * d], at(0, .6, .37), WHITE), part("hat badge bones", "cross", [.36 * d, .36 * d, .06 * d], at(0, .57, .36), WHITE, turn=[0, 0, 45])]
    if kind == "santa hat":
        return [part("hat", "bent", None, None, COLOURS["red"], points=[at(0, .35, 0), at(0, .75, -.03), at(.2, 1.0, -.1), at(.52, .92, -.1)], thick=.92 * d, end=.2 * d),
                part("hat fur", "torus", [1.12 * d, .24 * d, 1.12 * d], at(0, .3, 0), WHITE, hole=.6), part("hat pompom", "sphere", [.27 * d] * 3, at(.56, .9, -.1), WHITE)]
    if kind == "chef hat":
        return [part("hat band", "cylinder", [.82 * d, .42 * d, .82 * d], at(0, .55, 0), WHITE), part("hat top", "sphere", [1.14 * d, .62 * d, 1.1 * d], at(0, .86, 0), WHITE)]
    if kind in ("hard hat", "fire helmet"):
        shell = COLOURS["yellow"] if kind == "hard hat" else COLOURS["red"]
        out = [part("helmet", "dome", [1.12 * d, .56 * d, 1.16 * d], at(0, .38, 0), shell), part("helmet brim", "cylinder", [1.32 * d, .07 * d, 1.44 * d], at(0, .14, .02), shell),
               part("helmet ridge", "capsule", [.13 * d, .13 * d, 1.0 * d], at(0, .64, 0), shell, axis="z")]
        return out + ([part("helmet badge", "plate", [.36 * d, .34 * d, .1 * d], at(0, .42, .5), GOLD, round=.6, turn=[340, 0, 0])] if kind == "fire helmet" else [])
    if kind == "police hat":
        return [part("hat band", "cylinder", [1.0 * d, .22 * d, 1.0 * d], at(0, .36, 0), BLACK), part("hat top", "cylinder", [1.3 * d, .18 * d, 1.3 * d], at(0, .53, .02), COLOURS["navy"]),
                part("hat peak", "roundbox", [.66 * d, .07 * d, .36 * d], at(0, .28, .56), BLACK, round=1), part("hat badge", "star", [.26 * d, .26 * d, .1 * d], at(0, .44, .54), GOLD)]
    if kind in ("knight helmet", "viking helmet"):
        metal = SILVER
        if kind == "viking helmet":
            return [part("helmet", "dome", [1.12 * d, .6 * d, 1.12 * d], at(0, .38, 0), metal), part("helmet band", "torus", [1.18 * d, .15 * d, 1.18 * d], at(0, .12, 0), GOLD, hole=.8),
                    part("helmet horn", "bent", None, None, CREAM, points=[at(.48, .35, 0), at(.8, .42, 0), at(.88, .8, 0)], thick=.24 * d, end=.05 * d, mirror=True)]
        return [part("helmet", "turned", [1.16 * d, 1.3 * d, 1.2 * d], at(0, .1, 0), metal, profile=[[.8, 0], [.95, .3], [1, 1.2], [.85, 1.9], [.4, 2.3], [0, 2.4]]),
                part("eye slit", "roundbox", [.78 * d, .12 * d, .2 * d], at(0, .13, .53), BLACK, round=.6),
                part("visor ridge", "roundbox", [.1 * d, .62 * d, .16 * d], at(0, -.18, .55), GOLD, round=.6),
                part("breathing hole", "sphere", [.08 * d, .08 * d, .08 * d], at(.2, -.18, .55), BLACK, mirror=True),
                part("plume", "bent", None, None, accent, points=[at(0, .7, .05), at(0, 1.05, -.1), at(0, .95, -.5), at(0, .5, -.75)], thick=.24 * d, end=.14 * d)]
    if kind == "space helmet":
        return [part("helmet", "sphere", [1.5 * d, 1.45 * d, 1.4 * d], at(0, .02, -.16), WHITE), part("visor", "sphere", [1.12 * d, .95 * d, .7 * d], at(0, .04, .25), "#f0b64a"),
                part("helmet ear", "cylinder", [.18 * d, .4 * d, .4 * d], at(.75, .02, -.12), COLOURS["grey"], axis="x", mirror=True)]
    if kind == "bow":
        return [part("bow", "heart", [.32 * d, .36 * d, .16 * d], at(.17, .55, .2), accent, turn=[0, 0, 270], mirror=True), part("bow knot", "sphere", [.17 * d] * 3, at(0, .55, .21), accent)]
    if kind == "headband":
        return [part("headband", "cylinder", [1.04 * d, .17 * d, 1.02 * d], at(0, .26, 0), accent), part("headband tail", "bent", None, None, accent, points=[at(.05, .26, -.5), at(.2, .12, -.7), at(.26, -.12, -.74)], thick=.1 * d)]
    if kind == "halo":
        return [part("halo", "torus", [.8 * d, .1 * d, .8 * d], at(0, .86, 0), GOLD, hole=.76), part("halo post", "cylinder", [.06 * d, .5 * d, .06 * d], at(0, .65, -.34), GOLD)]
    if kind == "flower":
        petals = [part(f"petal {i + 1}", "sphere", [.2 * d, .2 * d, .1 * d], at(.3 + x * .14, .46 + y * .14, .2), accent) for i, (x, y) in
                  enumerate(((0, 1), (.95, .31), (.59, -.81), (-.59, -.81), (-.95, .31)))]
        return [*petals, part("flower middle", "sphere", [.16 * d] * 3, at(.3, .46, .22), COLOURS["yellow"])]
    if kind == "beanie":
        return [part("beanie", "dome", [1.08 * d, .56 * d, 1.08 * d], at(0, .36, 0), accent), part("beanie fold", "torus", [1.14 * d, .22 * d, 1.14 * d], at(0, .14, 0), WHITE, hole=.7),
                part("beanie pompom", "sphere", [.26 * d] * 3, at(0, .7, 0), WHITE)]
    return []


def _smile(at: Callable[..., Vec], y: float, z: float, wide: float, color: str, thick: float, d: float) -> Dict[str, Any]:
    return part("smile", "bent", None, None, color, points=[at(-wide, y + .05, z - .03), at(0, y - .03, z), at(wide, y + .05, z - .03)], thick=thick * d)


def _wings(kind: str, root: Vec, span: float, color: str, second: str) -> Parts:
    """A pair: `root` is where the right one joins the body."""
    x, y, z = root
    if kind == "bat wings":
        edge = [[0, 0], [.9, 3.4], [2.4, 5], [7.4, 4], [6.2, 2.8], [5.7, 1.3], [4.4, 2], [3.2, .5], [2, 1.2]]
        w, h = span, span * .68
        return [part("wing", "cutout", [w, h, .07 * span], [x + w * .44, y + h * .38, z - w * .17], color, points=edge, turn=[0, 20, 0], mirror=True),
                part("wing arm", "bent", None, None, second, points=[[x - .02 * span, y, z], [x + .1 * span, y + .44 * span, z - .03 * span], [x + .3 * span, y + .66 * span, z - .1 * span],
                                                                    [x + .92 * span, y + .52 * span, z - .3 * span]], thick=.085 * span, end=.04 * span, mirror=True)]
    if kind == "feather wings":
        return [part(f"{name} feathers", "sphere", [w * span, .2 * span, .09 * span], [x + dx * span, y + dy * span, z - .02 * span], c, turn=[0, 12, a], mirror=True)
                for name, w, dx, dy, a, c in (("top", 1.0, .42, .34, 40, color), ("middle", .86, .42, .18, 24, color), ("low", .66, .34, .04, 8, second))]
    if kind == "butterfly wings":
        return [part("upper wing", "sphere", [.62 * span, .78 * span, .08 * span], [x + .3 * span, y + .28 * span, z], color, turn=[0, 15, 325], mirror=True),
                part("lower wing", "sphere", [.46 * span, .5 * span, .08 * span], [x + .25 * span, y - .2 * span, z], second, turn=[0, 15, 35], mirror=True),
                part("wing spot", "sphere", [.24 * span, .28 * span, .12 * span], [x + .36 * span, y + .34 * span, z - .01 * span], second, mirror=True)]
    return []


HELD = ("none", "sword", "wand", "staff", "axe", "hammer", "ball", "flower", "guitar", "balloon", "carrot", "fish", "heart")


def _held(held: str, hx: float, hy: float, hz: float) -> Parts:
    """In a hand at (hx, hy, hz)."""
    if held == "sword":
        return [part("sword grip", "cylinder", [.6, 1.9, .6], [hx, hy, hz], COLOURS["brown"]), part("sword guard", "roundbox", [2.6, .6, .8], [hx, hy + 1.1, hz], GOLD, round=.6),
                part("sword blade", "cutout", [1.2, 7, .4], [hx, hy + 4.8, hz], COLOURS["light grey"], points=[[-.6, 0], [.6, 0], [.6, 6], [0, 7], [-.6, 6]]), part("sword pommel", "sphere", [.9, .9, .9], [hx, hy - 1, hz], GOLD)]
    if held == "wand":
        return [part("wand", "cylinder", [.45, 4, .45], [hx, hy + 1.4, hz], BLACK), part("wand star", "star", [1.8, 1.8, .6], [hx, hy + 3.9, hz], GOLD)]
    if held == "staff":
        return [part("staff", "cylinder", [.7, 14, .7], [hx, 7, hz], COLOURS["brown"]), part("staff orb", "sphere", [1.9, 1.9, 1.9], [hx, 14.4, hz], COLOURS["light blue"]), part("staff claw", "torus", [1.8, .6, 1.8], [hx, 13.8, hz], GOLD, hole=.45)]
    if held == "axe":
        return [part("axe handle", "cylinder", [.6, 8, .6], [hx, hy + 1.6, hz], COLOURS["brown"]), part("axe head", "cutout", [2.8, 3, .6], [hx + 1.1, hy + 4.6, hz], SILVER, points=[[0, .9], [0, 2.1], [2, 3], [2.8, 1.5], [2, 0]])]
    if held == "hammer":
        return [part("hammer handle", "cylinder", [.6, 6, .6], [hx, hy + 1.2, hz], COLOURS["brown"]), part("hammer head", "roundbox", [3.2, 1.7, 1.7], [hx, hy + 4.4, hz], COLOURS["grey"], round=.3)]
    if held == "ball":
        return [part("ball", "sphere", [3, 3, 3], [hx + .2, hy + 1.6, hz + .6], COLOURS["orange"])]
    if held == "flower":
        return [part("stem", "cylinder", [.4, 3.6, .4], [hx, hy + 1.2, hz], COLOURS["green"]), *(part(f"petal {i + 1}", "sphere", [1.1, 1.1, .6], [hx + x * .85, hy + 3.4 + y * .85, hz], COLOURS["pink"]) for i, (x, y) in
                enumerate(((0, 1), (.95, .31), (.59, -.81), (-.59, -.81), (-.95, .31)))), part("flower middle", "sphere", [1, 1, .9], [hx, hy + 3.4, hz + .1], COLOURS["yellow"])]
    if held == "guitar":
        return [part("guitar body", "sphere", [3.6, 3.2, 1], [.6, 7, 2.1], COLOURS["orange"]), part("guitar top", "sphere", [2.5, 2.5, 1], [-.9, 7.9, 2.1], COLOURS["orange"]), part("guitar hole", "sphere", [1, 1, .4], [.1, 7.4, 2.6], BLACK),
                part("guitar neck", "roundbox", [5.4, .7, .5], [-3.2, 9.1, 2.2], COLOURS["brown"], round=.3, turn=[0, 0, 330])]
    if held == "balloon":
        return [part("balloon string", "cylinder", [.35, 8, .35], [hx, hy + 3.6, hz], COLOURS["grey"]), part("balloon", "sphere", [4, 4.6, 4], [hx, hy + 9.4, hz], COLOURS["red"]), part("balloon knot", "cone", [.9, .8, .9], [hx, hy + 7.1, hz], COLOURS["red"])]
    if held == "carrot":
        return [part("carrot", "cone", [1.4, 4.4, 1.4], [hx, hy + .4, hz + .2], COLOURS["orange"], axis="-y"), part("carrot top", "leaf", [1.4, 2, .6], [hx, hy + 3.4, hz + .2], COLOURS["green"])]
    if held == "fish":
        return [part("held fish", "sphere", [1.3, 3.6, 1.8], [hx, hy + .6, hz + .3], COLOURS["light blue"]), part("held fish tail", "cone", [.6, 1.4, 1.8], [hx, hy - 1.4, hz + .3], COLOURS["light blue"])]
    if held == "heart":
        return [part("held heart", "heart", [3.4, 3.2, 1.2], [hx, hy + 1.8, hz + .4], COLOURS["red"])]
    return []


# ======================================================================================
# the kits
# ======================================================================================
def animal(o: Dict[str, Any]) -> Parts:
    """On four legs, nose to the front."""
    main, second, accent = colour(o["main"], COLOURS["tan"]), colour(o["second"], WHITE), colour(o["accent"], COLOURS["brown"])
    extras = o["extras"]
    wide, high, long = {"normal": (4.8, 4.8, 9), "stocky": (6.4, 6.2, 9.4), "slim": (3.9, 4.2, 9.4), "round": (6.8, 6.4, 8.4), "low": (5.2, 3.2, 10.5)}[o["body"]]
    leg = {"short": 2.2, "normal": 3.8, "long": 6.2}[o["legs"]]
    neck = {"none": 0.0, "short": 1.6, "long": 4.6, "very long": 10.0}[o["neck"]]
    d = {"none": 5.6, "short": 5.2, "long": 4.6, "very long": 4.2}[o["neck"]] * (1.15 if o["body"] in ("stocky", "round") and neck < 2 else 1.0) * (.82 if o["body"] == "low" else 1)
    cy, thick = leg + high * .4, {"slim": 1.3, "stocky": 2.3, "round": 2.1}.get(o["body"], 1.7)
    front, top = long / 2, cy + high / 2
    out = [part("body", "roundbox", [wide, high, long], [0, cy, 0], main, round=.9)]
    if "sheep wool" in extras:
        out += [part(f"wool {i + 1}", "sphere", [wide * .62] * 3, [x * wide * .36, cy + y * high * .36, z * long * .36], second, **({"mirror": True} if x else {}))
                for i, (x, y, z) in enumerate(((1, .5, -.9), (1, .5, 0), (1, .5, .9), (1, -.5, -.8), (1, -.5, .4), (0, 1, -.8), (0, 1, 0), (0, 1, .8), (0, .2, -1.2)))]
    elif second != main:
        out.append(part("belly", "roundbox", [wide * .8, high * .4, long * .84], [0, cy - high * .32, .1], second, round=.95))
    for where, z in (("front", front * .62), ("back", -front * .66)):
        tall = leg + high * .25
        out += [part(f"{where} leg", "cylinder", [thick, tall, thick], [wide * .29, tall / 2, z], main, mirror=True),
                part(f"{where} foot", "roundbox", [thick * 1.2, thick * .72, thick * 1.45], [wide * .29, thick * .36, z + thick * .14], accent if o["feet"] == "hooves" else second, round=.8, mirror=True)]
    # head and neck
    base: Vec = (0, cy + high * .18, front - wide * .3)
    c: Vec = (0, base[1] + neck * .95 + d * .5, base[2] + neck * .32 + d * .5)
    if o["body"] == "low":
        c = (0, cy + high * .3 + neck, front + d * .42)
    at = _from(c, d)
    girth = min(wide * .66, d * .72)
    out.append(part("neck", "bent", None, None, main, points=[[0, base[1] - .3, base[2] - .6], [0, (base[1] + c[1]) / 2, (base[2] + c[2]) / 2 - .05 * d], [0, c[1] - .1 * d, c[2] - .12 * d]], thick=girth, end=min(girth, d * .58)))
    out.append(part("head", "sphere", [d, d * .94, d * .96], c, main))
    snout = o["snout"]
    if snout == "short":
        out += [part("snout", "roundbox", [.52 * d, .4 * d, .5 * d], at(0, -.18, .45), second, round=.95), part("nose", "sphere", [.22 * d, .16 * d, .15 * d], at(0, -.06, .7), BLACK)]
    elif snout == "long":
        out += [part("snout", "roundbox", [.54 * d, .5 * d, .9 * d], at(0, -.16, .58), main, round=.9), part("muzzle", "roundbox", [.57 * d, .52 * d, .36 * d], at(0, -.17, .9), second, round=.9),
                part("nostril", "sphere", [.08 * d, .08 * d, .08 * d], at(.12, -.08, 1.06), BLACK, mirror=True)]
    elif snout == "flat":
        out += [part("snout", "cylinder", [.46 * d, .38 * d, .36 * d], at(0, -.08, .5), second, axis="z"), part("nostril", "sphere", [.09 * d, .13 * d, .08 * d], at(.1, -.08, .68), BLACK, mirror=True)]
    elif snout == "wide":
        out += [part("snout", "roundbox", [.82 * d, .46 * d, .56 * d], at(0, -.2, .44), second, round=.9), part("nostril", "sphere", [.12 * d, .1 * d, .08 * d], at(.2, -.12, .7), BLACK, mirror=True)]
    elif snout == "trunk":
        out.append(part("trunk", "bent", None, None, main, points=[at(0, -.05, .36), at(0, -.28, .72), at(0, -.78, .84), at(0, -1.02, 1.1), at(0, -.94, 1.3)], thick=.36 * d, end=.18 * d))
    elif snout == "beak":
        out.append(part("beak", "bent", None, None, accent, points=[at(0, -.04, .4), at(0, -.1, .66), at(0, -.26, .76)], thick=.36 * d, end=.1 * d))
    elif snout == "jaws":
        out += [part("jaws", "roundbox", [.6 * d, .34 * d, 1.5 * d], at(0, -.16, .95), main, round=.7),
                *(part(f"tooth {i + 1}", "cone", [.1 * d, .17 * d, .1 * d], at(.24, -.33, z), WHITE, axis="-y", mirror=True) for i, z in enumerate((.7, 1.0, 1.3, 1.55))),
                part("nostril", "sphere", [.13 * d, .13 * d, .13 * d], at(.13, .02, 1.6), main, mirror=True)]
    if snout not in ("trunk", "jaws", "beak", "flat"):
        low = {"short": (-.31, .68), "long": (-.28, 1.06), "wide": (-.33, .7)}.get(snout)
        if low:
            out.append(_smile(at, low[0], low[1], .11 if snout != "wide" else .22, BLACK, .045, d))
    out += _eyes(c, d, o["eyes"], .23) + _glasses(o["glasses"], c[0] + .22 * d, c[1] + .13 * d, c[2] + .56 * d, .36 * d, .5 * d)
    out += _ears(o["ears"], c, d, main, accent if o["ears"] in ("floppy", "long", "round", "pointy", "big", "sideways") else second) + _horns(o["horns"], c, d, accent) + _hat(o["hat"], c, d, accent)
    if "sheep wool" in extras and o["hat"] == "none":
        out.append(part("wool tuft", "sphere", [.62 * d, .4 * d, .6 * d], at(0, .42, .02), second))
    # tail
    ty, tz = cy + high * .24, -front + .5
    tail = o["tail"]
    if tail == "long":
        out.append(part("tail", "bent", None, None, main, points=[[0, ty, tz], [0, ty + 1, tz - 2.2], [0, ty + 3.6, tz - 2.8], [.5, ty + 5.4, tz - 1.9]], thick=1.1, end=.8))
    elif tail == "thin":
        out += [part("tail", "bent", None, None, main, points=[[0, ty, tz], [0, ty - .6, tz - 1.5], [0, ty - 2.6, tz - 1.9]], thick=.7, end=.5), part("tail tuft", "sphere", [1.1, 1.7, 1.1], [0, ty - 3.1, tz - 1.9], accent)]
    elif tail == "bushy":
        out += [part("tail", "bent", None, None, main, points=[[0, ty, tz], [0, ty + .4, tz - 2], [0, ty + 1.6, tz - 4]], thick=1.4, end=2.4), part("tail tip", "sphere", [2, 2, 2.2], [0, ty + 2.1, tz - 4.9], second)]
    elif tail == "hair":
        out.append(part("tail", "bent", None, None, accent, points=[[0, ty, tz], [0, ty + .3, tz - 1.4], [0, ty - 2.2, tz - 2.3], [0, max(ty - 4.6, .8), tz - 2.2]], thick=1.0, end=1.5))
    elif tail == "curl":
        out.append(part("tail", "bent", None, None, main, points=[[0, ty, tz], [.1, ty + .3, tz - .9], [.8, ty + .9, tz - 1.1], [.2, ty + 1.5, tz - 1.2], [-.3, ty + .9, tz - 1.5]], thick=.5, end=.35))
    elif tail == "stub":
        out.append(part("tail", "sphere", [1.6, 1.6, 1.6], [0, ty, tz - .3], second if "sheep wool" not in extras else main))
    elif tail == "thick":
        out.append(part("tail", "bent", None, None, main, points=[[0, cy, -front + 2], [0, cy - .15 * high, -front - 2.2], [.5, leg * .5 + .9, -front - 5.6], [1.7, 1.1, -front - 8.4]], thick=high * .72, end=.7))
        if o["horns"] == "dragon":
            out.append(part("tail point", "cone", [1.7, 2.1, .9], [2.2, 1.2, -front - 9.3], accent, turn=[280, 335, 0]))
    # extras
    if "mane" in extras:
        out.append(part("mane", "bent", None, None, accent, points=[at(0, .5, .12), at(0, .46, -.3), [0, (c[1] + base[1]) / 2 + .3, (c[2] + base[2]) / 2 - .44 * d], [0, top + .1, front - wide * .62]], thick=.28 * d, end=.2 * d))
    if "lion mane" in extras:
        out.append(part("mane", "sphere", [1.62 * d, 1.6 * d, .84 * d], at(0, .02, -.22), accent))
    for wing in ("bat wings", "feather wings", "butterfly wings"):
        if wing in extras:
            out += _wings(wing, (wide * .3, top - .5, .6), 7.2, accent if wing == "bat wings" else second, main if wing == "bat wings" else accent)
    if "spikes" in extras:
        out += [part(f"spike {i + 1}", "cone", [1, s, 1.3], [0, top + s * .34, z], accent, turn=[345, 0, 0]) for i, (z, s) in enumerate(((front * .5, 1.7), (front * .1, 2), (-front * .3, 1.9), (-front * .7, 1.5)))]
    if "plates" in extras:
        out += [part(f"back plate {i + 1}", "leaf", [s * .9, s * 1.3, .6], [0, top + s * .42, z], accent, turn=[0, 90, 0]) for i, (z, s) in
                enumerate(((front * .72, 1.8), (front * .34, 2.5), (-front * .06, 2.9), (-front * .46, 2.5), (-front * .84, 1.8)))]
    if "shell" in extras:
        out += [part("shell", "dome", [wide * 1.5, high * 1.5, long * 1.0], [0, cy + high * .62, -.2], accent), part("shell rim", "cylinder", [wide * 1.56, .7, long * 1.05], [0, cy - high * .06, -.2], second),
                *(part(f"shell spot {i + 1}", "sphere", [1.9, .7, 1.9], [x, y + cy + high * .62, z], main, **({"mirror": True} if x else {})) for i, (x, y, z) in
                  enumerate(((0, high * .73, -.2), (wide * .42, high * .42, 1.5), (wide * .42, high * .42, -1.9))))]
    if "tusks" in extras:
        out.append(part("tusk", "bent", None, None, WHITE, points=[at(.22, -.24, .36), at(.28, -.42, .66), at(.26, -.34, .94)], thick=.13 * d, end=.05 * d, mirror=True))
    if "hump" in extras:
        out.append(part("hump", "sphere", [wide * .72, high * .9, long * .42], [0, top + .2, -.3], main))
    band = [part(f"stripe {i + 1}", "plate", [wide + .18, high + .18, .7], [0, cy, z * long], accent, round=.9) for i, z in enumerate((-.3, -.12, .06, .24))]
    if "stripes" in extras and "shell" not in extras and "sheep wool" not in extras:
        out += band
    if "spots" in extras or "patches" in extras:
        few = "patches" in extras
        out += [part(f"spot {i + 1}", "sphere", [.5, s, s], [wide / 2 - .06, cy + y, z], accent, mirror=True) for i, (y, z, s) in
                enumerate((((.5, 1.4, 2.6), (.1, -2.2, 2.9)) if few else ((1, 2.2, 1.3), (-.5, 1, 1.1), (.9, -.3, 1.4), (-.4, -1.7, 1.2), (1, -2.9, 1.2))))]
        out += [part(f"back spot {i + 1}", "sphere", [s, .5, s], [x, top - .06, z], accent) for i, (x, z, s) in enumerate(((.6, 1.1, 1.5), (-.7, -1.2, 1.7)) if not few else ((.2, -.5, 2.8),))]
    if "collar" in extras or "scarf" in extras:
        fat = "scarf" in extras
        middle = [0, base[1] + (c[1] - base[1]) * .45, base[2] + (c[2] - base[2]) * .45]
        out.append(part("scarf" if fat else "collar", "torus", [girth * 1.28, 1.5 if fat else .9, girth * 1.28], middle, accent if fat else COLOURS["red"], hole=.62 if fat else .72, turn=[35, 0, 0]))
    if "saddle" in extras:
        out += [part("saddle", "roundbox", [wide + .5, high * .5, 2.6], [0, top - high * .2, -.2], COLOURS["brown"], round=.7), part("saddle seat", "sphere", [wide * .6, 1.2, 2.6], [0, top + .1, -.2], COLOURS["red"])]
    return out


def creature(o: Dict[str, Any]) -> Parts:
    """Upright, facing front: bears, birds, bunnies, monsters."""
    main, second, accent = colour(o["main"], COLOURS["brown"]), colour(o["second"], CREAM), colour(o["accent"], COLOURS["orange"])
    extras, sitting = o["extras"], o["pose"] == "sitting"
    wide, high, deep = {"normal": (6.8, 7.6, 6.2), "round": (8.4, 8, 7.6), "slim": (5.4, 8, 5), "egg": (7.6, 9.4, 7)}[o["body"]]
    d = {"small": 4.6, "normal": 6.2, "big": 7.6}[o["head"]]
    up = 0.0 if sitting else 1.9
    cy = up + high * .5
    c: Vec = (0, cy + high * .42 + d * .42, .2)
    at = _from(c, d)
    out = [part("body", "sphere", [wide, high, deep], [0, cy, 0], main), part("tummy", "sphere", [wide * .7, high * .72, deep * .5], [0, cy - .05 * high, deep * .3], second),
           part("head", "sphere", [d * 1.06, d * .97, d * .95], c, main)]
    snout = o["snout"]
    if snout == "muzzle":
        out += [part("muzzle", "sphere", [.5 * d, .38 * d, .38 * d], at(0, -.16, .42), second), part("nose", "sphere", [.2 * d, .15 * d, .13 * d], at(0, -.07, .6), BLACK), _smile(at, -.24, .6, .1, BLACK, .045, d)]
    elif snout == "beak":
        out.append(part("beak", "cone", [.32 * d, .26 * d, .4 * d], at(0, -.06, .56), accent, axis="z"))
    elif snout == "duck bill":
        out += [part("bill", "sphere", [.52 * d, .18 * d, .6 * d], at(0, -.1, .54), accent), part("lower bill", "sphere", [.42 * d, .14 * d, .44 * d], at(0, -.2, .48), accent)]
    elif snout == "wide smile":
        out.append(_smile(at, -.16, .5, .28, BLACK, .06, d))
    elif snout == "fangs":
        out += [part("mouth", "sphere", [.56 * d, .24 * d, .2 * d], at(0, -.2, .42), BLACK), part("fang", "cone", [.11 * d, .17 * d, .1 * d], at(.15, -.15, .5), WHITE, axis="-y", mirror=True),
                part("tongue", "sphere", [.24 * d, .1 * d, .16 * d], at(0, -.27, .46), COLOURS["pink"])]
    elif snout == "buck teeth":
        out += [part("muzzle", "sphere", [.46 * d, .32 * d, .32 * d], at(0, -.16, .42), second), part("nose", "sphere", [.14 * d, .1 * d, .1 * d], at(0, -.08, .58), COLOURS["pink"]),
                part("teeth", "roundbox", [.17 * d, .18 * d, .1 * d], at(0, -.29, .51), WHITE, round=.4)]
    if o["eyes"] == "big":
        out += [part("eye ring", "sphere", [.48 * d, .48 * d, .24 * d], at(.22, .13, .36), second, mirror=True), part("eye", "sphere", [.32 * d, .34 * d, .2 * d], at(.21, .13, .44), WHITE, mirror=True),
                part("pupil", "sphere", [.18 * d, .2 * d, .12 * d], at(.2, .13, .53), BLACK, mirror=True)]
    elif o["eyes"] == "on top":
        out += [part("eye bump", "sphere", [.38 * d, .38 * d, .36 * d], at(.27, .42, .16), main, mirror=True), part("eye", "sphere", [.28 * d, .28 * d, .2 * d], at(.27, .43, .28), WHITE, mirror=True),
                part("pupil", "sphere", [.14 * d, .16 * d, .12 * d], at(.27, .43, .37), BLACK, mirror=True)]
    elif o["eyes"] == "patches":
        out += [part("eye patch", "sphere", [.34 * d, .4 * d, .2 * d], at(.23, .1, .38), BLACK, mirror=True), part("eye", "sphere", [.17 * d, .18 * d, .14 * d], at(.21, .13, .46), WHITE, mirror=True),
                part("pupil", "sphere", [.09 * d, .1 * d, .08 * d], at(.2, .13, .52), BLACK, mirror=True)]
    else:
        out += _eyes(c, d, o["eyes"], .22)
    out += _glasses(o["glasses"], c[0] + .22 * d, c[1] + (.43 if o["eyes"] == "on top" else .13) * d, c[2] + (.44 if o["eyes"] == "on top" else .57) * d, .37 * d, .5 * d)
    out += _ears(o["ears"], c, d, main, accent if o["ears"] == "floppy" else second) + _horns(o["horns"], c, d, accent, face=-.3) + _hat(o["hat"], c, d, accent)
    limb = accent if "dark limbs" in extras else main
    sx, sy = wide * .43, cy + high * .2
    if o["arms"] == "arms":
        out += [part("arm", "bent", None, None, limb, points=[[sx - .3, sy, .3], [sx + 1.3, sy - 1.4, 1.2], [sx + .9, sy - 3, 2.6]], thick=2, end=1.8, mirror=True)]
    elif o["arms"] == "up":
        out += [part("arm", "bent", None, None, limb, points=[[sx - .5, sy, 0], [sx + 1.7, sy + .8, .4], [sx + 2.5, sy + 3, .6]], thick=1.9, end=1.7, mirror=True)]
    elif o["arms"] == "wings":
        out += [part("wing", "sphere", [1.5, high * .62, deep * .62], [wide * .47, cy + high * .02, -.1], accent if "dark limbs" in extras else main, turn=[0, 0, 12], mirror=True)]
    elif o["arms"] == "tiny":
        out += [part("arm", "bent", None, None, limb, points=[[sx - .6, sy - .4, deep * .24], [sx - .1, sy - 1, deep * .42], [sx - .5, sy - 1.1, deep * .62]], thick=1.1, end=.8, mirror=True)]
    if o["holding"] != "none":
        hand = {"arms": (sx + .9, sy - 2.9, 3.3), "up": (sx + 2.6, sy + 3.2, .9), "tiny": (sx - .5, sy - 1, deep * .62 + .4), "wings": (wide * .5 + .3, cy - high * .2, deep * .3 + .6)}.get(o["arms"])
        out += _held(o["holding"], *hand) if hand else []
    feet = accent if o["feet"] == "bird" else limb
    if sitting:
        out += [part("leg", "capsule", [2.6, 2.6, 5.2], [wide * .34, 1.3, deep * .42], feet if o["feet"] == "bird" else limb, axis="z", turn=[0, 14, 0], mirror=True),
                part("foot pad", "sphere", [1.8, 1.8, .7], [wide * .34 + .6, 1.4, deep * .42 + 2.5], second, turn=[0, 14, 0], mirror=True)]
    elif o["feet"] == "bird":
        out += [part("leg", "cylinder", [1, 2.6, 1], [wide * .2, 1.5, .2], accent, mirror=True), part("foot", "sphere", [2.5, 1.0, 3.6], [wide * .21, .5, 1.1], accent, mirror=True)]
    elif o["feet"] == "flat":
        out += [part("leg", "cylinder", [1.8, 2.6, 1.8], [wide * .23, 1.4, 0], limb, mirror=True), part("foot", "sphere", [3, 1.4, 5], [wide * .27, .7, 1.4], limb, mirror=True)]
    else:
        out += [part("leg", "cylinder", [2.2, 2.8, 2.2], [wide * .23, 1.6, 0], limb, mirror=True), part("foot", "roundbox", [2.5, 1.5, 3.6], [wide * .24, .75, .7], limb, round=.9, mirror=True)]
    low = up + high * .22
    if o["tail"] == "stub":
        out.append(part("tail", "sphere", [2, 2, 2], [0, low, -deep * .48], second))
    elif o["tail"] == "long":
        out.append(part("tail", "bent", None, None, main, points=[[0, low, -deep * .4], [.4, low - .4, -deep * .5 - 2.2], [1.6, low + 2.6, -deep * .5 - 3.4], [.8, low + 4.6, -deep * .5 - 2.4]], thick=1, end=.7))
    elif o["tail"] == "thick":
        out.append(part("tail", "bent", None, None, main, points=[[0, low + .4, -deep * .25], [0, 1.7, -deep * .5 - 2], [1.2, 1.1, -deep * .5 - 5.4]], thick=3.4, end=.7))
    elif o["tail"] == "feathers":
        out.append(part("tail", "sphere", [wide * .46, .9, 3.4], [0, low + .2, -deep * .56], main, turn=[25, 0, 0]))
    back = (wide * .2, cy + high * .2, -deep * .42)
    for wing in ("bat wings", "feather wings", "butterfly wings"):
        if wing in extras:
            out += _wings(wing, back, 7, accent if wing == "bat wings" else second, main if wing == "bat wings" else accent)
    if "spikes" in extras:
        out += [part("head spike", "cone", [1, 1.7, 1.2], at(0, .52, -.12), accent, turn=[340, 0, 0]),
                *(part(f"back spike {i + 1}", "cone", [1.1, 1.8, 1.3], [0, y, z], accent, turn=[t, 0, 0]) for i, (y, z, t) in enumerate(((cy + high * .4, -deep * .34, 315), (cy + .1 * high, -deep * .52, 285), (cy - .2 * high, -deep * .5, 260))))]
    if "spots" in extras:
        out += [part(f"spot {i + 1}", "sphere", [s, s, .7], at(x, y, z), accent, **({"mirror": True} if x else {})) for i, (x, y, z, s) in enumerate(((.36, .3, -.28, 1.4), (0, .34, -.36, 1.5), (.2, -.05, -.46, 1.2)))]
        out += [part(f"body spot {i + 1}", "sphere", [.8, s, s], [wide * .44, cy + y, z], accent, mirror=True) for i, (y, z, s) in enumerate(((-.8, -1.2, 1.7), (-2, .4, 1.2)))]
    if "stripes" in extras:
        out += [part(f"stripe {i + 1}", "cylinder", [w * wide, .6, w * deep], [0, cy + y * high, -.12], accent) for i, (y, w) in enumerate(((.24, .9), (.04, 1.02), (-.16, .97)))]
    neck_y = c[1] - d * .42
    if "scarf" in extras:
        out += [part("scarf", "torus", [d * .96, 1.5, d * .9], [0, neck_y, .1], accent, hole=.5), part("scarf end", "roundbox", [1.5, 3.2, .7], [1.3, neck_y - 1.7, deep * .46], accent, round=.5, turn=[345, 0, 10])]
    if "bow tie" in extras:
        out += [part("bow tie", "heart", [1.6, 1.8, .9], [.9, neck_y - .5, deep * .44], COLOURS["red"], turn=[0, 0, 270], mirror=True), part("bow knot", "sphere", [.9, .9, .9], [0, neck_y - .5, deep * .46], COLOURS["red"])]
    if "heart" in extras:
        out.append(part("heart", "heart", [2.4, 2.4, .7], [0, cy + .1 * high, deep * .53], COLOURS["red"], turn=[350, 0, 0]))
    if "cape" in extras:
        out.append(part("cape", "cutout", [wide * 1.1, high * 1.0, .5], [0, cy - .06 * high, -deep * .53], COLOURS["red"], points=[[-1, 2], [1, 2], [1.9, -2], [0, -2.3], [-1.9, -2]], turn=[8, 0, 0]))
    return out


def person(o: Dict[str, Any]) -> Parts:
    skin, hair = colour(o["skin"], COLOURS["skin"]), colour(o["hair colour"], COLOURS["brown"])
    top, bottom, accent = colour(o["top"], COLOURS["yellow"]), colour(o["bottom"], COLOURS["navy"]), colour(o["accent"], COLOURS["red"])
    outfit, hat = o["outfit"], o["hat"]
    d, c = 5.0, (0.0, 13.9, 0.0)
    at = _from(c, d)
    out: Parts = []
    if outfit in ("dress", "robe", "mermaid"):
        if outfit == "mermaid":
            out += [part("tail", "bent", None, None, bottom, points=[[0, 5.6, 0], [0, 3.6, 0], [0, 1.9, -.4], [0, 1.2, -2.6]], thick=4, end=1.5),
                    part("tail fin", "sphere", [4.4, .9, 2.3], [1.7, 1, -3.9], bottom, turn=[0, 40, 0], mirror=True), part("tail top", "roundbox", [4.5, 2, 3.2], [0, 5.8, 0], bottom, round=.9)]
        else:
            out += [part("shoe", "sphere", [1.7, 1.2, 2.6], [1.1, .6, 1.4], accent, mirror=True),
                    part("skirt" if outfit == "dress" else "robe", "turned", [7.4 if outfit == "dress" else 6.4, 7, 6.4 if outfit == "dress" else 5.4], [0, 3.8, 0], bottom if outfit == "dress" else top,
                         profile=[[3.6, 0], [3.5, .5], [2.7, 3], [1.9, 5.6], [1.8, 7]]),
                    part("hem", "torus", [7.5 if outfit == "dress" else 6.5, .7, 6.5 if outfit == "dress" else 5.5], [0, .75, 0], accent, hole=.84)]
    else:
        armour = outfit == "armour"
        out += [part("boot" if armour else "shoe", "roundbox", [1.9, 1.3, 3], [1.2, .65, .4], accent if not armour else SILVER, round=.8, mirror=True),
                part("leg", "capsule", [2.1 if outfit == "space suit" else 1.9, 5, 2.1 if outfit == "space suit" else 1.9], [1.2, 3.2, 0], SILVER if armour else bottom, mirror=True),
                part("hips", "roundbox", [4.4, 2, 2.6], [0, 5.6, 0], bottom, round=.7)]
        if armour:
            out.append(part("knee guard", "sphere", [1.5, 1.5, 1.2], [1.2, 3.5, .7], COLOURS["light grey"], mirror=True))
    body = SILVER if outfit == "armour" else top
    out += [part("chest", "roundbox", [4.8, 5, 3.1], [0, 8.4, 0], body, round=.6), part("belt", "roundbox", [4.75, .75, 3], [0, 6.25, 0], COLOURS["brown"] if outfit != "dress" else accent, round=.5),
            part("buckle", "roundbox", [1, .9, .5], [0, 6.25, 1.5], GOLD, round=.3)]
    sleeve = {"armour": SILVER, "swimsuit": skin, "mermaid": skin}.get(outfit, top)
    right = {"none": [3.6, 6.2, 1.2]}.get(o["holding"], [3.7, 7.0, 2.3])
    out += [part("shoulder", "sphere", [2.4 if outfit == "armour" else 2, 2.3, 2.3 if outfit == "armour" else 2], [2.6, 10, 0], sleeve, mirror=True),
            part("left arm", "bent", None, None, skin if outfit in ("shirt", "dress", "mermaid", "swimsuit") else sleeve, points=[[-2.8, 9.6, 0], [-3.7, 8.1, .3], [-3.6, 6.5, 1.1]], thick=1.25),
            part("left hand", "sphere", [1.5, 1.5, 1.5], [-3.6, 6.1, 1.3], skin if outfit not in ("armour", "space suit") else accent),
            part("right arm", "bent", None, None, skin if outfit in ("shirt", "dress", "mermaid", "swimsuit") else sleeve, points=[[2.8, 9.6, 0], [3.8, 8.1, .5], right], thick=1.25),
            part("right hand", "sphere", [1.6, 1.6, 1.6], [right[0], right[1] - .1, right[2] + .2], skin if outfit not in ("armour", "space suit") else accent)]
    badge = o["badge"]
    if badge in ("star", "heart", "lightning", "cross"):
        out.append(part(f"{badge} badge", badge, [1.8, 1.8, .5], [0, 8.9, 1.55], accent if accent != body else GOLD))
    elif badge == "buttons":
        out += [part(f"button {i + 1}", "sphere", [.6, .6, .4], [0, y, 1.55], GOLD) for i, y in enumerate((9.9, 8.7, 7.5))]
    if outfit == "space suit":
        out += [part("control box", "roundbox", [2.6, 1.7, .7], [0, 8.6, 1.5], COLOURS["grey"], round=.3), part("red light", "sphere", [.5, .5, .4], [-.6, 8.8, 1.85], COLOURS["red"]), part("blue light", "sphere", [.5, .5, .4], [.6, 8.8, 1.85], COLOURS["blue"]),
                part("air tank", "capsule", [1.9, 4.8, 1.9], [1, 8.6, -2], COLOURS["grey"], mirror=True)]
    # head
    out += [part("neck", "cylinder", [1.6, 1.6, 1.6], [0, 11.2, 0], skin), part("head", "sphere", [d, d * 1.04, d * .96], c, skin)]
    covered = hat in ("knight helmet", "space helmet")
    if not covered:
        out += [part("ear", "sphere", [.16 * d, .24 * d, .18 * d], at(.5, -.02, 0), skin, mirror=True), part("nose", "sphere", [.13 * d] * 3, at(0, -.1, .48), skin)]
        if o["face"] == "mask":
            out += [part("mask", "sphere", [1.03 * d, .5 * d, .99 * d], at(0, -.26, 0), accent)]
        if o["face"] == "eye patch":
            out += [part("eye patch", "sphere", [.28 * d, .28 * d, .14 * d], at(-.19, .03, .43), BLACK), part("patch strap", "torus", [1.04 * d, .08 * d, 1.0 * d], at(0, .14, 0), BLACK, hole=.9, turn=[0, 0, 12]),
                    part("eye", "sphere", [.13 * d, .17 * d, .09 * d], at(.19, .03, .46), BLACK)]
        else:
            out.append(part("eye", "sphere", [.13 * d, .17 * d, .09 * d], at(.19, .03, .46), BLACK, mirror=True))
        if o["face"] == "glasses":
            out += [part("glasses", "torus", [.34 * d, .34 * d, .07 * d], at(.2, .03, .5), BLACK, axis="z", hole=.74, mirror=True), part("glasses bridge", "cylinder", [.12 * d, .05 * d, .05 * d], at(0, .05, .51), BLACK, axis="x")]
        out += _glasses("sunglasses" if o["face"] == "sunglasses" else "none", c[0] + .2 * d, c[1] + .04 * d, c[2] + .51 * d, .33 * d, .42 * d)
        if o["face"] in ("beard", "long beard"):
            long = o["face"] == "long beard"
            out += [part("beard", "bent", None, None, hair, points=[at(0, -.3, .24), at(0, -.62 if long else -.42, .4), at(0, -1.15 if long else -.52, .42)], thick=.72 * d, end=(.2 if long else .5) * d),
                    part("moustache", "bent", None, None, hair, points=[at(-.2, -.24, .44), at(0, -.18, .5), at(.2, -.24, .44)], thick=.12 * d)]
        elif o["face"] == "moustache":
            out.append(part("moustache", "bent", None, None, hair, points=[at(-.24, -.24, .42), at(0, -.18, .5), at(.24, -.24, .42)], thick=.13 * d))
        elif o["face"] != "mask":
            out.append(_smile(at, -.25, .45, .15, "#a8433a", .055, d))
        style, hatted = o["hair"], hat not in ("none", "bow", "headband", "halo", "flower", "crown")
        if style != "bald":
            if not hatted:
                out += [part("hair", "sphere", [1.09 * d, .84 * d, 1.04 * d], at(0, .22, -.1), hair), part("fringe", "bent", None, None, hair, points=[at(-.38, .33, .3), at(-.05, .4, .4), at(.38, .3, .3)], thick=.24 * d, end=.15 * d)]
            else:
                out.append(part("hair", "sphere", [1.05 * d, .7 * d, .8 * d], at(0, .06, -.14), hair))
            if style == "long":
                out += [part("long hair", "roundbox", [1.0 * d, 1.25 * d, .44 * d], at(0, -.32, -.34), hair, round=.95)]
            elif style == "ponytail":
                out += [part("ponytail", "bent", None, None, hair, points=[at(0, .28, -.46), at(0, .2, -.82), at(0, -.4, -.86)], thick=.34 * d, end=.18 * d), part("hair tie", "torus", [.34 * d, .34 * d, .14 * d], at(0, .26, -.62), accent, axis="z", hole=.4)]
            elif style == "pigtails":
                out += [part("pigtail", "bent", None, None, hair, points=[at(.44, .1, -.1), at(.74, .06, -.12), at(.78, -.46, -.08)], thick=.3 * d, end=.16 * d, mirror=True)]
            elif style == "bun" and not hatted:
                out.append(part("bun", "sphere", [.46 * d] * 3, at(0, .68, -.18), hair))
            elif style == "spiky" and not hatted:
                out += [part(f"hair spike {i + 1}", "cone", [.34 * d, .46 * d, .34 * d], at(x, .62 - abs(x) * .35, z), hair, turn=[t, 0, (-x * 90) % 360]) for i, (x, z, t) in
                        enumerate(((0, .1, 15), (.28, .04, 5), (-.28, .04, 5), (.14, -.24, 335), (-.14, -.24, 335)))]
    out += _hat(hat, c, d * 1.02, accent if hat not in ("cap", "beanie", "wizard hat", "party hat") else (accent if accent != hair else top))
    # in hand, and on the back
    out += _held(o["holding"], right[0], right[1], right[2] + .2)
    if o["shield"]:
        out += [part("shield", "cutout", [4.2, 5, .6], [-4, 6.6, 2.1], accent, points=[[-2.1, 2.5], [2.1, 2.5], [2.1, .3], [1.3, -1.4], [0, -2.5], [-1.3, -1.4], [-2.1, .3]]), part("shield badge", "cross", [2.2, 2.2, .4], [-4, 7, 2.45], GOLD)]
    if o["back"] == "cape":
        out.append(part("cape", "cutout", [6.6, 9.4, .45], [0, 6.3, -1.95], accent, points=[[-1, 2], [1, 2], [1.8, -2], [0, -2.2], [-1.8, -2]], turn=[6, 0, 0]))
    elif o["back"] in ("feather wings", "butterfly wings", "bat wings"):
        out += _wings(o["back"], (.8, 9.2, -1.6), 6.6, WHITE if o["back"] == "feather wings" else accent, COLOURS["light blue"] if o["back"] != "bat wings" else BLACK)
    elif o["back"] == "backpack":
        out.append(part("backpack", "roundbox", [3.8, 4.4, 2], [0, 8.6, -2.2], accent, round=.6))
    return out


def vehicle(o: Dict[str, Any]) -> Parts:
    """On wheels, nose to the front."""
    main, second, accent = colour(o["main"], COLOURS["red"]), colour(o["second"], WHITE), colour(o["accent"], COLOURS["yellow"])
    glass, tyre = "#cfe9f5", BLACK
    kind, load = o["body"], o["on top"]
    r = {"small": 1.35, "normal": 1.75, "big": 2.7}[o["wheels"]]
    floor = r * 1.05
    out: Parts = []
    ends = (4.2, -4.2)
    roof, deck = 0.0, 0.0                                   # top of the cabin; top of what's behind it
    if kind in ("car", "sports car"):
        low = kind == "sports car"
        h = 2.2 if low else 2.7
        y = floor + h / 2
        cab = 1.9 if low else 2.7
        out += [part("body", "roundbox", [7.2, h, 14], [0, y, 0], main, round=.75), part("windows", "roundbox", [5.8, cab, 6.2 if not low else 5], [0, y + h / 2 + cab * .3, -.8], glass, round=.6),
                part("roof", "roundbox", [5.9, .75, 5.2 if not low else 3.8], [0, y + h / 2 + cab * .78, -.8], main, round=.9)]
        roof = y + h / 2 + cab * .78 + .36
        deck = roof
        if low:
            out += [part("spoiler", "roundbox", [6.8, .5, 1.8], [0, y + h / 2 + 1.5, -6], second, round=.7), part("spoiler post", "roundbox", [.5, 1.8, .9], [2.2, y + h / 2 + .7, -6], second, round=.3, mirror=True)]
    elif kind in ("van", "bus"):
        h, length = (6, 13) if kind == "van" else (6.6, 18)
        y = floor + h / 2
        out += [part("body", "roundbox", [7.2, h, length], [0, y, 0], main, round=.4), part("windscreen", "roundbox", [5.9, 2.4, .6], [0, y + h * .2, length / 2 - .12], glass, round=.5)]
        count = 2 if kind == "van" else 4
        for i in range(count):
            out.append(part(f"window {i + 1}", "roundbox", [.5, 2.1, length / (count + 2.4)], [3.5, y + h * .2, length * (.32 - i * .72 / count)], glass, round=.5, mirror=True))
        out.append(part("bumper", "roundbox", [7, .9, .9], [0, floor + .3, length / 2], COLOURS["grey"], round=.8))
        roof = deck = y + h / 2
        ends = (length * .31, -length * .31)
    elif kind == "tractor":
        out += [part("bonnet", "roundbox", [3.8, 3.6, 6.6], [0, 4.8, 3], main, round=.4), part("grille", "roundbox", [2.8, 2.6, .5], [0, 4.7, 6.3], BLACK, round=.3), part("cab", "roundbox", [5, 4.4, 4.6], [0, 7.6, -2], glass, round=.25),
                part("cab bottom", "roundbox", [5.2, 2.6, 5], [0, 4.9, -2], main, round=.3), part("cab roof", "roundbox", [6, .8, 5.6], [0, 10, -2], main, round=.8), part("exhaust", "cylinder", [.7, 3.6, .7], [1, 8, 4], COLOURS["grey"]),
                part("back wheel", "cylinder", [2, 7, 7], [3.6, 3.5, -2.4], tyre, axis="x", mirror=True), part("back hub", "dome", [.7, 3.6, 3.6], [4.8, 3.5, -2.4], accent, axis="x", mirror=True),
                part("front wheel", "cylinder", [1.5, 3.8, 3.8], [2.7, 1.9, 4.4], tyre, axis="x", mirror=True), part("front hub", "dome", [.6, 1.9, 1.9], [3.6, 1.9, 4.4], accent, axis="x", mirror=True),
                part("headlight", "sphere", [1, 1, .7], [1.2, 5.6, 6.3], accent, mirror=True), part("axle", "cylinder", [7, 1.2, 1.2], [0, 2.6, 4.2], COLOURS["grey"], axis="x"), part("axle mount", "roundbox", [1.6, 2.6, 1.6], [0, 3.4, 4.2], COLOURS["grey"], round=.3)]
        roof, deck = 10.4, 6.2
    else:                                                    # truck, pickup
        y = floor + 1.2
        out += [part("chassis", "roundbox", [5.6, 1.3, 16], [0, y, 0], COLOURS["dark grey"], round=.3), part("cab", "roundbox", [7, 5.6, 5], [0, floor + 3.6, 5.2], main, round=.4),
                part("windscreen", "roundbox", [5.8, 2, .6], [0, floor + 4.8, 7.6], glass, round=.4), part("side window", "roundbox", [.5, 1.8, 2.4], [3.4, floor + 4.8, 5.4], glass, round=.4, mirror=True),
                part("bumper", "roundbox", [7, 1, .9], [0, floor + 1, 7.8], COLOURS["grey"], round=.6), part("grille", "roundbox", [3.4, 1.2, .5], [0, floor + 2.4, 7.6], COLOURS["grey"], round=.3)]
        roof = floor + 6.4
        ends = (5.2, -5.2)
        if kind == "pickup":
            out += [part("bed", "roundbox", [7, 1.2, 10], [0, floor + 2, -2.4], main, round=.2), part("bed side", "roundbox", [.8, 2, 10], [3.1, floor + 3.2, -2.4], main, round=.4, mirror=True), part("tailgate", "roundbox", [7, 2, .8], [0, floor + 3.2, -7], main, round=.4)]
            deck = floor + 2.6
        elif load == "tipper":
            out += [part("tipper", "cutout", [10.4, 4.6, 7], [0, floor + 4.5, -2.8], accent, points=[[-5.2, 2.6], [5.2, 2.6], [4.2, -2], [-4, -2]], turn=[0, 90, 0]), part("load", "sphere", [5.6, 3, 8.6], [0, floor + 6.7, -2.8], COLOURS["brown"])]
            deck = floor + 6.8
        elif load == "mixer":
            out += [part("mixer drum", "turned", [6, 6, 10], [0, floor + 5.6, -2.8], second, axis="-z", profile=[[1.6, 0], [2.8, 2.6], [3, 5], [1.8, 8.6], [1.4, 10]]),
                    part("drum stripe", "torus", [6.3, 6.3, .8], [0, floor + 5.6, -2.3], accent, axis="z", hole=.88), part("drum stand", "roundbox", [3, 3, 8], [0, floor + 2.8, -2.8], COLOURS["grey"], round=.3)]
            deck = floor + 8.6
        elif load == "tank":
            out += [part("tank", "capsule", [5.8, 5.8, 11], [0, floor + 4.4, -2.8], second, axis="z"), part("tank band", "torus", [6.1, 6.1, .8], [0, floor + 4.4, -2.8], accent, axis="z", hole=.88)]
            deck = floor + 7.3
        else:
            out.append(part("box", "roundbox", [7.2, 5 if load == "ladder" else 6.4, 10.6], [0, floor + (4.1 if load == "ladder" else 4.8), -2.8], main if load == "ladder" else second, round=.15))
            deck = floor + (6.6 if load == "ladder" else 8)
            if load == "ladder":
                out += [part("locker", "roundbox", [.5, 2.2, 2.6], [3.6, floor + 3.4, -.4 - 3.1 * i], COLOURS["light grey"], round=.2, mirror=True) for i in range(3)]
    if kind != "tractor":
        for where, z in zip(("front", "back"), ends):
            out += [part(f"{where} wheel", "cylinder", [1.7, 2 * r, 2 * r], [3.1, r, z], tyre, axis="x", mirror=True), part(f"{where} hubcap", "dome", [.5, r * 1.1, r * 1.1], [4.1, r, z], COLOURS["light grey"], axis="x", mirror=True)]
        nose = {"car": 7, "sports car": 7, "van": 6.5, "bus": 9}.get(kind, 7.7)
        height = floor + {"car": 1.6, "sports car": 1.3}.get(kind, 1.9)
        out += [part("headlight", "sphere", [1.3, 1.3, .8], [2.4, height, nose - .12], "#ffe28a", mirror=True), part("tail light", "roundbox", [1.1, .8, .5], [2.5, height, {"car": -6.95, "sports car": -6.95, "van": -6.45, "bus": -8.95}.get(kind, -8 if kind != "pickup" else -7.35)], "#ff6e62", round=.6, mirror=True)]
    cab_z = {"car": -.8, "sports car": -.8, "van": 1, "bus": 5, "tractor": -2}.get(kind, 5.2)
    if load in ("siren", "ladder") or "siren" in o["extras"]:
        out += [part("siren base", "roundbox", [3.6, .5, 1.2], [0, roof + .1, cab_z], COLOURS["grey"], round=.4), part("red light", "dome", [1.3, 1, 1.1], [1, roof + .7, cab_z], COLOURS["red"]), part("blue light", "dome", [1.3, 1, 1.1], [-1, roof + .7, cab_z], COLOURS["blue"])]
    if load == "ladder":
        z0, long = -2.8, 12.0
        out += [part("ladder rail", "roundbox", [.5, .6, long], [1.1, deck + 1.3, z0], COLOURS["light grey"], round=.3, turn=[355, 0, 0], mirror=True),
                *(part(f"rung {i + 1}", "cylinder", [2.4, .4, .4], [0, deck + 1.3 + (z - z0) * .087, z], COLOURS["light grey"], axis="x") for i, z in enumerate((-7.8, -5.8, -3.8, -1.8, .2, 2.2))),
                part("ladder turntable", "cylinder", [3, 1.6, 3], [0, deck + .4, -4.6], COLOURS["grey"])]
    elif load == "taxi sign":
        out.append(part("taxi sign", "roundbox", [3.2, 1.2, 1.2], [0, roof + .4, cab_z], accent, round=.3))
        out.append(part("taxi letters", "text", [2.6, .8, .3], [0, roof + .45, cab_z + .62], BLACK, text="TAXI", font="bold"))
    elif load == "surfboard":
        out += [part("surfboard", "sphere", [2.6, .6, 11], [0, deck + .8, -.6], accent), part("roof rack", "cylinder", [5, .5, .5], [0, deck + .3, .8], COLOURS["grey"], axis="x"), part("back rack", "cylinder", [5, .5, .5], [0, deck + .3, -2], COLOURS["grey"], axis="x")]
    elif load == "crane":
        z0 = -4.6 if kind in ("truck", "pickup") else cab_z
        out += [part("crane base", "cylinder", [3.6, 1.2, 3.6], [0, deck + .5, z0], COLOURS["grey"]), part("crane arm", "roundbox", [1.3, 1.3, 12], [0, deck + 4.6, z0 + 4], accent, round=.2, turn=[325, 0, 0]),
                part("crane rope", "cylinder", [.4, 4, .4], [0, deck + 6, z0 + 8.6], BLACK), part("crane hook", "bent", None, None, COLOURS["grey"], points=[[0, deck + 4.1, z0 + 8.6], [0, deck + 3.2, z0 + 8.7], [0, deck + 2.7, z0 + 8], [0, deck + 3.2, z0 + 7.4]], thick=.5)]
    elif load == "digger arm":
        fz = {"tractor": 6.2}.get(kind, 7.6)
        out += [part("lift arm", "bent", None, None, accent, points=[[2.4, 4.8 if kind == "tractor" else floor + 2.4, fz - 2.6], [2.4, 5, fz + 1], [2.2, 2.6, fz + 3]], thick=.9, mirror=True),
                part("scoop", "cutout", [3.4, 3, 7], [0, 1.6, fz + 4], COLOURS["grey"], points=[[0, 0], [3.2, 0], [3.4, .4], [1.2, .9], [.8, 3], [0, 3]], turn=[0, 270, 0])]
    if "stripe" in o["extras"]:
        span = {"car": (7.36, 1.1 if o["words"] else .6, 12.6), "sports car": (7.36, .6, 12.6), "van": (7.36, 1.5 if o["words"] else .9, 12.2), "bus": (7.36, 1.4, 17.2)}.get(kind)
        if span:
            out.append(part("side stripe", "roundbox", span, [0, floor + (1.5 if "car" in kind else 2.45), 0], second, round=.5))
    if "racing stripe" in o["extras"] and "car" in kind:
        h = 2.2 if kind == "sports car" else 2.7
        out += [part("racing stripe", "roundbox", [1.7, .4, 13.2], [0, floor + h - .06, 0], second, round=.4), part("roof stripe", "roundbox", [1.7, .3, 4.6 if kind == "car" else 3.4], [0, roof - .05, -.8], second, round=.4)]
    words = o["words"][:14]
    if words:
        y, z, w, h = {"van": (floor + 2.45, 0, 8, 1.15), "bus": (floor + 2.6, 0, 11, 1.25), "tractor": (4.8, 3.4, 5, 1.4), "pickup": (floor + 3.2, -2.4, 7, 1.3)}.get(
            kind, (floor + 1.5, 0, 4.6, .9) if "car" in kind else (floor + (5.3 if load == "ladder" else 5), -2.8, 8.4, 1.3 if load == "ladder" else 2.4))
        x = {"tractor": 1.95, "pickup": 3.55}.get(kind, 3.64)
        ink = second if second not in (main, WHITE) or main != WHITE and second != main else BLACK
        if kind == "truck" and load != "ladder" or "stripe" in o["extras"] and kind in ("car", "sports car", "van", "bus"):
            ink = main if main != second else BLACK                  # on the box or the stripe, which are the second colour
        if not (kind == "truck" and load in ("tipper", "mixer", "tank")):
            out += [part("letters right side", "text", [w, h, .34], [x, y, z], ink, text=words, font="bold", turn=[0, 90, 0]), part("letters left side", "text", [w, h, .34], [-x, y, z], ink, text=words, font="bold", turn=[0, 270, 0])]
    return out


def swimmer(o: Dict[str, Any]) -> Parts:
    """A fish, a shark, a whale, a dolphin, on a little stand so it stays up."""
    main, second, accent = colour(o["main"], COLOURS["blue"]), colour(o["second"], WHITE), colour(o["accent"], COLOURS["orange"])
    wide, high, long = {"fish": (4, 6.4, 9), "round": (6.4, 7, 8), "long": (5, 5.4, 15), "whale": (8, 7.4, 14)}[o["body"]]
    cy = high / 2 + 2.4
    front, back = long / 2, -long / 2
    stretch = [[.25, 0], [.62, .18], [.95, .48], [1, .7], [.78, .9], [.42, 1]] if o["body"] != "whale" else [[.16, 0], [.55, .22], [.95, .5], [1, .74], [.86, .92], [.5, 1]]
    out = [part("body", "turned", [wide, high, long], [0, cy, 0], main, axis="z", profile=[[a, b * 2] for a, b in stretch]),
           part("belly", "sphere", [wide * .95, high * .66, long * .8], [0, cy - high * .205, long * .09], second)]
    if o["tail"] == "upright":
        out.append(part("tail fin", "cutout", [4.4, high * .95, .9], [0, cy, back - 1.3], accent, points=[[0, .5], [2.6, 2.6], [2, 0], [2.6, -2.6], [0, -.5]], turn=[0, 90, 0]))
    else:
        out += [part("tail stem", "bent", None, None, main, points=[[0, cy, back + 1.6], [0, cy + .4, back - .6], [0, cy + 1.4, back - 2.2]], thick=high * .34, end=1.1),
                part("tail fluke", "sphere", [4.2, .8, 2.3], [1.8, cy + 1.7, back - 2.9], main, turn=[0, 25, 10], mirror=True)]
    fin = o["back fin"]
    if fin == "tall":
        out.append(part("back fin", "cutout", [3.4, 3.6, .9], [0, cy + high / 2 + 1.1, long * .06], main if o["tail"] == "flat" or o["teeth"] else accent, points=[[0, 0], [3.4, 0], [.7, 3.6], [.3, 3.2]], turn=[0, 90, 0]))
    elif fin == "long":
        out.append(part("back fin", "cutout", [long * .56, 2.2, .7], [0, cy + high / 2 + .4, 0], accent, points=[[0, 0], [5, 0], [4.4, 1.6], [2.6, 2.1], [.4, 1.2]], turn=[0, 270, 0]))
    out.append(part("side fin", "sphere", [3.8, .7, 2], [wide * .5 + .9, cy - high * .18, long * .12], main if o["tail"] == "flat" or o["teeth"] else accent, turn=[0, 30, 340], mirror=True))
    ex, ez = wide * (.455 if o["body"] == "whale" else .36), front * (.5 if o["body"] == "whale" else .62)
    if o["body"] == "whale" and o["main"] == "black":                # an orca's white patch
        out.append(part("eye patch", "sphere", [.9, 1.7, 3], [wide * .44, cy + high * .24, front * .3], second, turn=[0, 12, 0], mirror=True))
    out += [part("eye", "sphere", [.9, 1.5, 1.5], [ex + .06, cy + high * .14, ez], WHITE, mirror=True), part("pupil", "sphere", [.5, .8, .8], [ex + .36, cy + high * .14, ez + .12], BLACK, mirror=True)]
    if o["teeth"]:
        out += [part("mouth", "sphere", [wide * .62, high * .24, 2.4], [0, cy - high * .16, front * .86], "#7d2330"), *(part(f"tooth {i + 1}", "cone", [.6, .9, .5], [x, cy - high * .07, front * .86 + 1.02 - abs(x) * .22], WHITE, axis="-y", **({"mirror": True} if x else {})) for i, x in enumerate((0, .65, 1.25)))]
    elif o["body"] == "long" and o["tail"] == "flat":
        out.append(part("beak", "capsule", [1.7, 1.4, 4], [0, cy - high * .1, front + .9], main, axis="z"))
    elif o["body"] == "whale":
        out.append(part("smile", "bent", None, None, BLACK if main != BLACK and o["main"] != "black" else WHITE, thick=.36, points=[[-wide * .33, cy - .01 * high, front * .8], [-wide * .2, cy - high * .1, front - .12], [0, cy - high * .13, front + .04],
                                                                                           [wide * .2, cy - high * .1, front - .12], [wide * .33, cy - .01 * high, front * .8]]))
    else:
        out.append(part("lips", "torus", [wide * .34, high * .2, .9], [0, cy - high * .05, front - .05], accent if o["body"] != "whale" else second, axis="z", hole=.3))
    if "stripes" in o["extras"]:
        out += [part(f"stripe {i + 1}", "sphere", [wide * w, high * w, .9], [0, cy, z * long], second) for i, (z, w) in enumerate(((.2, 1.03), (-.04, .99), (-.26, .68)))]
    if "spots" in o["extras"]:
        out += [part(f"spot {i + 1}", "sphere", [.7, s, s], [wide * .46, cy + y, z], accent, mirror=True) for i, (y, z, s) in enumerate(((1, .6, 1.2), (.1, -1, 1), (1.2, -1.8, .9)))]
    if "water spout" in o["extras"]:
        out += [part("spout", "cylinder", [.8, 3, .8], [0, cy + high / 2 + 1, long * .1], COLOURS["light blue"]), part("spray", "bent", None, None, COLOURS["light blue"], points=[[0, cy + high / 2 + 2.2, long * .1], [1.2, cy + high / 2 + 3.5, long * .1], [2.3, cy + high / 2 + 2.4, long * .1]], thick=.8, end=.6, mirror=False),
                part("other spray", "bent", None, None, COLOURS["light blue"], points=[[0, cy + high / 2 + 2.2, long * .1], [-1.2, cy + high / 2 + 3.5, long * .1], [-2.3, cy + high / 2 + 2.4, long * .1]], thick=.8, end=.6)]
    if o["hat"] != "none":
        out += _hat(o["hat"], (0, cy + high * .5 - 1.7, front * .3), 3.6, accent)
    return out + [part("stand", "cylinder", [6.4, .9, 6.4], [0, .45, 0], COLOURS["light blue"]), part("stand post", "cone", [2.2, 3.4, 2.2], [0, 2, 0], COLOURS["light blue"], top=.6)]


# ======================================================================================
# what each kit can be told
# ======================================================================================
_EARS = ("none", "pointy", "floppy", "round", "big", "long", "sideways")
_HORNS = ("none", "small", "curved", "antlers", "unicorn", "rhino", "three", "dragon", "devil", "antennae")
_WINGS = ("bat wings", "feather wings", "butterfly wings")
KITS: Dict[str, Tuple[Callable[[Dict[str, Any]], Parts], str, Dict[str, Any]]] = {
    "animal": (animal, "any animal or beast on four legs", {
        "body": ("normal", "stocky", "slim", "round", "low"), "legs": ("normal", "short", "long"), "neck": ("short", "none", "long", "very long"), "feet": ("paws", "hooves"),
        "snout": ("short", "long", "flat", "wide", "trunk", "beak", "jaws"), "ears": _EARS, "horns": _HORNS, "tail": ("long", "thin", "bushy", "hair", "curl", "stub", "thick", "none"), "eyes": ("two", "one", "three", "sleepy"),
        "glasses": GLASSES, "hat": HATS, "extras": ["mane", "lion mane", "spikes", "plates", "shell", "tusks", "hump", "stripes", "spots", "patches", "sheep wool", "collar", "scarf", "saddle", *_WINGS], "main": "", "second": "", "accent": ""}),
    "creature": (creature, "an animal or monster standing or sitting upright: bears, birds, bunnies, frogs, aliens", {
        "pose": ("standing", "sitting"), "body": ("normal", "round", "slim", "egg"), "head": ("normal", "small", "big"), "snout": ("muzzle", "beak", "duck bill", "wide smile", "fangs", "buck teeth", "none"), "ears": _EARS, "horns": _HORNS,
        "eyes": ("two", "big", "on top", "patches", "one", "three", "sleepy"), "glasses": GLASSES, "arms": ("arms", "up", "wings", "tiny", "none"), "holding": HELD, "feet": ("paws", "bird", "flat"), "tail": ("none", "stub", "long", "thick", "feathers"), "hat": HATS,
        "extras": ["dark limbs", "spikes", "spots", "stripes", "scarf", "bow tie", "heart", "cape", *_WINGS], "main": "", "second": "", "accent": ""}),
    "person": (person, "a person, a hero, a knight, a princess, an astronaut", {
        "outfit": ("shirt", "long sleeves", "dress", "robe", "armour", "space suit", "swimsuit", "mermaid"), "hair": ("short", "long", "ponytail", "pigtails", "bun", "spiky", "bald"),
        "face": ("plain", "beard", "long beard", "moustache", "glasses", "sunglasses", "eye patch", "mask"), "hat": HATS, "holding": HELD, "shield": False,
        "back": ("none", "cape", "backpack", *_WINGS), "badge": ("none", "star", "heart", "lightning", "cross", "buttons"), "skin": "", "hair colour": "", "top": "", "bottom": "", "accent": ""}),
    "vehicle": (vehicle, "anything that drives on wheels", {
        "body": ("car", "sports car", "van", "bus", "truck", "pickup", "tractor"), "wheels": ("normal", "small", "big"), "on top": ("none", "siren", "ladder", "taxi sign", "surfboard", "crane", "digger arm", "tipper", "mixer", "tank"),
        "extras": ["stripe", "racing stripe", "siren"], "words": "", "main": "", "second": "", "accent": ""}),
    "swimmer": (swimmer, "a fish, shark, whale or dolphin", {
        "body": ("fish", "round", "long", "whale"), "tail": ("upright", "flat"), "back fin": ("long", "tall", "none"), "teeth": False, "hat": HATS, "extras": ["stripes", "spots", "water spout"], "main": "", "second": "", "accent": ""}),
}


def clean(raw: Any) -> Dict[str, Any]:
    """The choices, with anything a kit doesn't know left at its usual. Raises KeyError for no such kit."""
    kit = str((raw or {}).get("kit") or "").strip().lower()
    fields = KITS[kit][2]
    flat = {**raw, **{k: v for group in raw.values() if isinstance(group, dict) for k, v in group.items()}}      # "colours": {"main": ...}
    given = {re.sub(r"^(?P<which>main|second|accent|top|bottom|skin) colour$", r"\g<which>", str(k).strip().lower().replace("_", " ").replace("color", "colour")): v
             for k, v in flat.items()}
    out: Dict[str, Any] = {"kit": kit}
    for key, allowed in fields.items():
        value = given.get(key)
        if isinstance(allowed, tuple):
            said = str(value or "").strip().lower()
            out[key] = said if said in allowed else allowed[0]
        elif isinstance(allowed, list):
            listed = value if isinstance(value, (list, tuple)) else [value] if value else []
            out[key] = [x for x in allowed if x in {str(v).strip().lower() for v in listed}]
        elif allowed is False:
            out[key] = value is True or str(value).strip().lower() in ("true", "yes")
        else:
            out[key] = re.sub(r"\s+", " ", str(value or "")).strip()[:20]
            if key != "words":
                out[key] = out[key].lower()
    return out


def build(choices: Dict[str, Any]) -> Parts:
    choices = clean(choices)
    return KITS[choices["kit"]][0](choices)


def menu() -> str:
    """The kits and what they can be told, for the AI."""
    lines = []
    for name, (_, what, fields) in KITS.items():
        lines.append(f'"{name}" ({what}):')
        for key, allowed in fields.items():
            if isinstance(allowed, tuple):
                about = {"holding": " (the ball is orange, the balloon and heart red)"}.get(key, "")
                lines.append(f"  {key}: one of {', '.join(allowed)}{about}")
            elif isinstance(allowed, list):
                lines.append(f"  {key}: a list of any of {', '.join(allowed)}")
            elif allowed is False:
                lines.append(f"  {key}: true or false")
            elif key == "words":
                lines.append("  words: letters on its sides, e.g. FIRE (or leave it empty)")
        lines += [f"  {key}: a colour" + {"second": " (belly, paws, details)", "accent": " (ears, wings, horns, hats, spots)", "hair colour": " (the beard's too)"}.get(key, "") for key, v in fields.items() if v == "" and key != "words"]
    return "\n".join(lines)
