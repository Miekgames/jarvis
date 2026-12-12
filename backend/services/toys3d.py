"""Toys JARVIS already knows how to build (2.0.3).

Three ways to a toy, best first:

  * one JARVIS knows by heart -- "a toy dinosaur", "a blue dragon": no AI, at once;
  * a kit (toykits3d.py) with the choices picked by the AI -- "a dragon with a crown and butterfly wings";
  * a free design by the AI (models3d.py), shown the nearest design here because a small model copies good
    proportions far better than it invents them.

Centimetres, Y up, the front faces +z. "mirror" makes the part on the other side too.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import toykits3d

WHITE, BLACK, GREY = "#f4f4f2", "#23252b", "#8f959e"


def _p(name: str, shape: str, size: Optional[List[float]], at: Optional[List[float]], color: str, **more: Any) -> Dict[str, Any]:
    part: Dict[str, Any] = {"name": name, "shape": shape}
    if size is not None:
        part["size"] = size
    if at is not None:
        part["at"] = at
    return {**part, **more, "color": color}


def _eyes(x: float, y: float, z: float, big: float) -> List[Dict[str, Any]]:
    return [_p("eye", "sphere", [big, big, big * .7], [x, y, z], WHITE, mirror=True),
            _p("pupil", "sphere", [big * .5, big * .55, big * .4], [x, y, z + big * .28], BLACK, mirror=True)]


_RED, _YELLOW, _BLUE, _GREEN, _ORANGE = "#e2483d", "#f7c548", "#3b82d0", "#58b368", "#f08a3c"
_BROWN, _TAN, _PALE = "#8a5a3b", "#d9b68c", "#cfe9f5"

DESIGNS: Dict[str, Dict[str, Any]] = {
    "train": {"title": "Toy train", "parts": [
        _p("base", "roundbox", [5.6, 1.2, 14], [0, 2.3, 0], BLACK, round=.5),
        _p("boiler", "cylinder", [4.8, 4.8, 8.4], [0, 5, 2], _BLUE, axis="z"),
        _p("boiler front", "dome", [4.4, 4.4, 1.2], [0, 5, 6.7], _YELLOW, axis="z"),
        _p("boiler band", "torus", [5.2, 5.2, .6], [0, 5, 3.6], _YELLOW, axis="z", hole=.86),
        _p("cab", "roundbox", [5.8, 6.6, 4.6], [0, 6, -4], _RED, round=.2),
        _p("cab roof", "roundbox", [7, .9, 5.8], [0, 9.5, -4], _BLUE, round=.8),
        _p("side window", "roundbox", [.5, 2.2, 2.2], [2.85, 7.2, -4], _PALE, round=.5, mirror=True),
        _p("chimney", "turned", [2.4, 3.6, 2.4], [0, 8.6, 4.4], BLACK, profile=[[.6, 0], [.6, 1.8], [1.2, 2.6], [1, 3.2]]),
        _p("steam dome", "capsule", [1.8, 2.4, 1.8], [0, 7.6, 1], _YELLOW),
        _p("big wheel", "cylinder", [1, 3.8, 3.8], [2.8, 1.9, -3.8], _RED, axis="x", mirror=True),
        _p("wheel", "cylinder", [1, 3, 3], [2.8, 1.5, .4], _RED, axis="x", mirror=True),
        _p("front wheel", "cylinder", [1, 3, 3], [2.8, 1.5, 4.4], _RED, axis="x", mirror=True),
        _p("hub", "sphere", [.8, 1, 1], [3.2, 1.5, .4], _YELLOW, mirror=True),
        _p("front hub", "sphere", [.8, 1, 1], [3.2, 1.5, 4.4], _YELLOW, mirror=True),
        _p("big hub", "sphere", [.8, 1.2, 1.2], [3.2, 1.9, -3.8], _YELLOW, mirror=True),
        _p("cow catcher", "wedge", [2.2, 1.9, 5], [0, 1.2, 7.7], GREY, turn=[0, 270, 0])]},
    "plane": {"title": "Toy plane", "parts": [
        _p("body", "turned", [4, 4, 15], [0, 4.6, 0], _YELLOW, axis="z", profile=[[.35, 0], [1, 2.5], [1.8, 7], [2, 10.5], [1.6, 13.4], [.9, 14.6]]),
        _p("wings", "roundbox", [19, .9, 4], [0, 3.9, 1.8], _RED, round=.9),
        _p("tail wing", "roundbox", [7.4, .7, 2.4], [0, 4.9, -6.2], _RED, round=.9),
        _p("tail fin", "cutout", [3, 3.4, .7], [0, 6.6, -6.2], _RED, points=[[0, 0], [3, 0], [2.6, 3.2], [1.6, 3.2]], turn=[0, 90, 0]),
        _p("cockpit", "sphere", [2.7, 2.6, 4.4], [0, 6.2, 2], _PALE),
        _p("nose", "sphere", [1.8, 1.8, 1.8], [0, 4.6, 7.6], _RED),
        _p("propeller", "roundbox", [1.1, 7, .4], [0, 4.6, 8.3], BLACK, round=.9),
        _p("wheel leg", "capsule", [.6, 2.6, .6], [2, 2.6, 2.6], GREY, mirror=True),
        _p("wheel", "cylinder", [1, 2.2, 2.2], [2.2, 1.1, 2.6], BLACK, axis="x", mirror=True),
        _p("wing star", "star", [2.6, 2.6, .3], [6.6, 4.35, 1.8], WHITE, turn=[270, 0, 0], mirror=True),
        _p("tail wheel leg", "capsule", [.5, 3, .5], [0, 2.7, -5.4], GREY),
        _p("tail wheel", "cylinder", [.7, 1.4, 1.4], [0, .9, -5.4], BLACK, axis="x")]},
    "boat": {"title": "Toy boat", "parts": [
        _p("hull", "cutout", [15, 6, 3.4], [0, 1.7, 0], _RED, turn=[90, 270, 0],
           points=[[-7.5, -2.4], [-7, -3], [2, -3], [5, -2.2], [7.5, 0], [5, 2.2], [2, 3], [-7, 3], [-7.5, 2.4]]),
        _p("deck", "cutout", [13.8, 5.2, .7], [0, 3.5, 0], _TAN, turn=[90, 270, 0],
           points=[[-7.5, -2.4], [-7, -3], [2, -3], [5, -2.2], [7.5, 0], [5, 2.2], [2, 3], [-7, 3], [-7.5, 2.4]]),
        _p("cabin", "roundbox", [4, 3, 5], [0, 5.1, -1.6], WHITE, round=.3),
        _p("bridge", "roundbox", [3.2, 2.2, 2.6], [0, 7.4, -1], _BLUE, round=.3),
        _p("front window", "roundbox", [2.4, 1, .4], [0, 7.6, .3], _PALE, round=.6),
        _p("porthole", "cylinder", [.4, 1.2, 1.2], [2, 5.3, -.6], _BLUE, axis="x", mirror=True),
        _p("back porthole", "cylinder", [.4, 1.2, 1.2], [2, 5.3, -2.6], _BLUE, axis="x", mirror=True),
        _p("funnel", "cylinder", [1.7, 3, 1.7], [0, 7.8, -3.2], _YELLOW),
        _p("funnel band", "cylinder", [1.8, .8, 1.8], [0, 8.7, -3.2], BLACK),
        _p("life ring", "torus", [1.9, 1.9, .5], [0, 5.2, 1], _ORANGE, axis="z", hole=.5),
        _p("rail", "bent", None, None, GREY, points=[[-1.9, 4.6, 2.6], [-1, 4.8, 4.6], [0, 4.9, 5.6], [1, 4.8, 4.6], [1.9, 4.6, 2.6]], thick=.35),
        _p("rail post", "cylinder", [.35, 1.4, .35], [1.8, 4.2, 2.8], GREY, mirror=True),
        _p("front rail post", "cylinder", [.35, 1.5, .35], [0, 4.2, 5.5], GREY)]},
    "rocket": {"title": "Toy rocket", "parts": [
        _p("body", "turned", [6, 14, 6], [0, 9, 0], WHITE, profile=[[1.9, 0], [2.5, 2], [3, 6], [2.8, 9.6], [2, 12.4], [1.5, 14]]),
        _p("nose cone", "turned", [3.7, 4, 3.7], [0, 17.2, 0], _RED, profile=[[1.85, 0], [1.5, 1.4], [.8, 3], [0, 4]]),
        _p("tip", "sphere", [.9, .9, .9], [0, 19.2, 0], _YELLOW),
        _p("window frame", "torus", [3, 3, 1], [0, 11, 2.75], _RED, axis="z", hole=.6),
        _p("window", "sphere", [2.2, 2.2, .9], [0, 11, 2.65], _BLUE),
        _p("side fin", "cutout", [3.6, 6, .8], [3.4, 3, 0], _RED, points=[[0, 2], [0, 6], [2, 4.6], [3.6, 0], [2.4, 0], [1.4, 1.6]], mirror=True),
        _p("front fin", "cutout", [3.6, 6, .8], [0, 3, 3.4], _RED, points=[[0, 2], [0, 6], [2, 4.6], [3.6, 0], [2.4, 0], [1.4, 1.6]], turn=[0, 270, 0]),
        _p("back fin", "cutout", [3.6, 6, .8], [0, 3, -3.4], _RED, points=[[0, 2], [0, 6], [2, 4.6], [3.6, 0], [2.4, 0], [1.4, 1.6]], turn=[0, 90, 0]),
        _p("engine", "cone", [3.2, 1.6, 3.2], [0, 1.6, 0], GREY, top=.7),
        _p("stripe", "cylinder", [5.6, .7, 5.6], [0, 5, 0], _BLUE)]},
    "robot": {"title": "Toy robot", "parts": [
        _p("body", "roundbox", [6.4, 6.4, 4.4], [0, 7.6, 0], _BLUE, round=.35),
        _p("chest plate", "roundbox", [4.4, 3.2, .8], [0, 8, 2.1], WHITE, round=.3),
        _p("red button", "dome", [.9, .9, .5], [-1.2, 8.5, 2.65], _RED, axis="z"),
        _p("yellow button", "dome", [.9, .9, .5], [0, 8.5, 2.65], _YELLOW, axis="z"),
        _p("green button", "dome", [.9, .9, .5], [1.2, 8.5, 2.65], _GREEN, axis="z"),
        _p("dial", "gear", [1.7, 1.7, .5], [0, 7.2, 2.6], _ORANGE, count=8),
        _p("neck", "cylinder", [2, 1.4, 2], [0, 11.2, 0], GREY),
        _p("head", "roundbox", [6, 4.6, 4.6], [0, 13.6, 0], _BLUE, round=.45),
        _p("face", "roundbox", [4.8, 3, .8], [0, 13.7, 2.1], BLACK, round=.5),
        _p("eye", "sphere", [1.3, 1.3, .7], [1.15, 14.1, 2.5], "#7fe7ff", mirror=True),
        _p("smile", "bent", None, None, "#7fe7ff", points=[[-.9, 13, 2.55], [0, 12.65, 2.6], [.9, 13, 2.55]], thick=.35),
        _p("ear", "cylinder", [1, 2, 2], [3.2, 13.6, 0], _ORANGE, axis="x", mirror=True),
        _p("antenna", "cylinder", [.5, 2.2, .5], [0, 16.6, 0], GREY),
        _p("antenna ball", "sphere", [1.3, 1.3, 1.3], [0, 18, 0], _RED),
        _p("shoulder", "sphere", [2.2, 2.2, 2.2], [3.6, 9.8, 0], _ORANGE, mirror=True),
        _p("arm", "capsule", [1.5, 4.6, 1.5], [4.1, 7.6, 0], GREY, mirror=True),
        _p("hand", "torus", [2, 2, 1.2], [4.1, 4.9, 0], _ORANGE, axis="z", hole=.4, mirror=True),
        _p("leg", "cylinder", [2, 3.6, 2], [1.7, 3.2, 0], GREY, mirror=True),
        _p("foot", "roundbox", [2.8, 1.8, 4], [1.7, .9, .5], _ORANGE, round=.6, mirror=True)]},
    "dinosaur": {"title": "Toy dinosaur", "parts": [
        _p("body", "sphere", [6.4, 7, 9.4], [0, 6.4, -.6], _GREEN, turn=[335, 0, 0]),
        _p("belly", "sphere", [4.8, 5.6, 7], [0, 5.6, .8], "#e9e3a6", turn=[330, 0, 0]),
        _p("tail", "bent", None, None, _GREEN, points=[[0, 5.2, -3.4], [0, 3.6, -7], [.6, 2.4, -10], [1.8, 2.6, -12.6]], thick=4.2, end=.7),
        _p("neck", "bent", None, None, _GREEN, points=[[0, 7.6, 1.6], [0, 10, 3], [0, 12, 3.4]], thick=4.2, end=3.4),
        _p("head", "roundbox", [4.8, 4.4, 5.6], [0, 13.2, 4.4], _GREEN, round=.8),
        _p("snout", "roundbox", [4, 2.8, 3.6], [0, 12.4, 7.4], _GREEN, round=.8),
        _p("smile", "bent", None, None, "#2f6b3c", points=[[-1.9, 12.2, 7], [-1.5, 11.8, 8.8], [0, 11.7, 9.25], [1.5, 11.8, 8.8], [1.9, 12.2, 7]], thick=.35),
        _p("nostril", "sphere", [.45, .45, .4], [.8, 13.1, 9], "#2f6b3c", mirror=True),
        *_eyes(1.75, 14.6, 5.9, 1.9),
        _p("leg", "sphere", [2.8, 5, 4], [2.5, 3.8, -.8], _GREEN, mirror=True),
        _p("foot", "roundbox", [2.5, 1.6, 4], [2.6, .8, .6], _GREEN, round=.8, mirror=True),
        _p("toe", "sphere", [.7, .7, .9], [2, .5, 2.5], "#f3efcf", mirror=True),
        _p("outer toe", "sphere", [.7, .7, .9], [3.2, .5, 2.5], "#f3efcf", mirror=True),
        _p("arm", "bent", None, None, _GREEN, points=[[2.4, 8.4, 2.4], [3, 7.4, 3.8], [2.6, 7.2, 5]], thick=1.2, end=.9, mirror=True),
        _p("head spike", "cone", [1.3, 1.8, 1.8], [0, 15.6, 3], _ORANGE, turn=[335, 0, 0]),
        _p("neck spike", "cone", [1.4, 2.2, 2.2], [0, 11.6, .8], _ORANGE, turn=[300, 0, 0]),
        _p("back spike", "cone", [1.5, 2.6, 2.6], [0, 9.8, -2], _ORANGE, turn=[325, 0, 0]),
        _p("hip spike", "cone", [1.4, 2.2, 2.2], [0, 7.6, -4.9], _ORANGE, turn=[315, 0, 0]),
        _p("tail spike", "cone", [1.1, 1.6, 1.6], [0, 4.8, -8], _ORANGE, turn=[330, 0, 0])]},
    "duck": {"title": "Toy duck", "parts": [
        _p("body", "sphere", [7.6, 6, 10], [0, 3, -.4], _YELLOW),
        _p("flat bottom", "cylinder", [4.4, .6, 6], [0, .3, -.4], _YELLOW),
        _p("tail", "cone", [3, 3.6, 3], [0, 5, -4.9], _YELLOW, turn=[325, 0, 0]),
        _p("wing", "sphere", [1.6, 3.2, 5.4], [3.5, 3.6, -1], "#eeae2c", turn=[15, 0, 0], mirror=True),
        _p("neck", "cylinder", [3.4, 2.6, 3.4], [0, 6, 2.6], _YELLOW),
        _p("head", "sphere", [5.4, 5.2, 5.2], [0, 8.4, 3], _YELLOW),
        _p("beak", "sphere", [2.8, 1, 3], [0, 7.9, 5.8], _ORANGE),
        _p("lower beak", "sphere", [2.2, .8, 2.2], [0, 7.4, 5.5], "#d9702a"),
        *_eyes(1.35, 9.2, 5, 1.2),
        _p("tuft", "bent", None, None, _YELLOW, points=[[0, 10.7, 3], [0, 11.6, 2.8], [0, 12, 2]], thick=.8, end=.4)]},
    "spinning top": {"title": "Spinning top", "parts": [
        _p("body", "turned", [8, 5, 8], [0, 3.1, 0], _RED, profile=[[.3, 0], [1.2, .8], [3, 2.2], [4, 3.4], [3.6, 4.2], [1.6, 5]]),
        _p("point", "cone", [1, 1.4, 1], [0, .7, 0], GREY, axis="-y"),
        _p("band", "torus", [8.3, .8, 8.3], [0, 4, 0], _YELLOW, hole=.86),
        _p("upper band", "torus", [5.6, .7, 5.6], [0, 5.2, 0], _BLUE, hole=.8),
        _p("stem", "turned", [1.8, 4, 1.8], [0, 7.3, 0], _TAN, profile=[[.7, 0], [.4, 1], [.4, 2.8], [.9, 3.5], [.6, 4]])]},
    "helicopter": {"title": "Toy helicopter", "parts": [
        _p("cabin", "sphere", [6, 6, 8.4], [0, 5.4, 1.6], _BLUE),
        _p("window", "sphere", [5.2, 4.6, 5], [0, 5.9, 3.7], _PALE),
        _p("tail boom", "bent", None, None, _BLUE, points=[[0, 6, -1.4], [0, 6.4, -5], [0, 7, -8.6]], thick=2.6, end=1.1),
        _p("tail fin", "cutout", [2.4, 3.2, .6], [0, 8.2, -9], _YELLOW, points=[[0, 0], [2, 0], [2.4, 3.2], [1.3, 3.2]], turn=[0, 90, 0]),
        _p("tail rotor", "roundbox", [.4, 3.6, .7], [.8, 7.4, -8.8], BLACK, round=.6),
        _p("tail rotor hub", "cylinder", [1, .8, .8], [.5, 7.4, -8.8], GREY, axis="x"),
        _p("mast", "cylinder", [1, 2, 1], [0, 8.9, .8], GREY),
        _p("rotor hub", "sphere", [1.8, 1, 1.8], [0, 9.9, .8], _YELLOW),
        _p("rotor blades", "roundbox", [18, .4, 1.5], [0, 9.9, .8], BLACK, round=.8),
        _p("crossing blades", "roundbox", [1.5, .4, 18], [0, 9.9, .8], BLACK, round=.8),
        _p("skid", "capsule", [.8, .8, 9], [2.4, .4, 1.4], GREY, axis="z", mirror=True),
        _p("front strut", "bent", None, None, GREY, points=[[1.3, 3.2, 3.2], [2.1, 1.8, 3.2], [2.4, .5, 3.2]], thick=.6, mirror=True),
        _p("back strut", "bent", None, None, GREY, points=[[1.3, 3.2, -.2], [2.1, 1.8, -.2], [2.4, .5, -.2]], thick=.6, mirror=True)]},
    "snowman": {"title": "Snowman", "parts": [
        _p("bottom snowball", "sphere", [8.4, 7.4, 8.4], [0, 3.6, 0], WHITE), _p("middle snowball", "sphere", [6.4, 5.8, 6.4], [0, 9, 0], WHITE), _p("head", "sphere", [4.8, 4.6, 4.8], [0, 13.2, 0], WHITE),
        _p("scarf", "torus", [5, 1.3, 5], [0, 11.4, 0], _RED, hole=.5), _p("scarf end", "roundbox", [1.3, 3.2, .8], [1.4, 9.9, 2.8], _RED, round=.5, turn=[350, 10, 0]),
        _p("carrot nose", "cone", [.9, .9, 2.4], [0, 13.2, 3.2], _ORANGE, axis="z"), _p("eye", "sphere", [.6, .7, .5], [.85, 14, 2.1], BLACK, mirror=True),
        _p("smile", "bent", None, None, BLACK, points=[[-1, 12.5, 2], [0, 12.1, 2.15], [1, 12.5, 2]], thick=.35),
        _p("top button", "sphere", [.8, .8, .6], [0, 10, 3], BLACK), _p("low button", "sphere", [.8, .8, .6], [0, 8.5, 3.15], BLACK),
        _p("hat brim", "cylinder", [5.8, .5, 5.8], [0, 15, 0], BLACK), _p("hat", "cylinder", [3.8, 3.2, 3.8], [0, 16.6, 0], BLACK), _p("hat band", "cylinder", [4, .8, 4], [0, 15.6, 0], _RED),
        _p("stick arm", "bent", None, None, _BROWN, points=[[2.6, 9.6, 0], [4.8, 10.6, .2], [6.4, 12.4, .3]], thick=.6, end=.4, mirror=True),
        _p("twig", "bent", None, None, _BROWN, points=[[5.4, 11.2, .2], [6.4, 11.4, .5], [7, 11.2, .6]], thick=.4, mirror=True)]},
    "octopus": {"title": "Toy octopus", "parts": [
        _p("head", "sphere", [8.4, 8.4, 8], [0, 7.4, 0], "#a65fc2"), _p("collar", "sphere", [7, 3.4, 7], [0, 3.4, 0], "#a65fc2"),
        *[_p(f"arm {i + 1}", "bent", None, None, "#a65fc2", points=[[2 * math.cos(a), 3.2, 2 * math.sin(a)], [4.6 * math.cos(a), 1.6, 4.6 * math.sin(a)], [7 * math.cos(a + .12), .9, 7 * math.sin(a + .12)],
                                                                     [8.4 * math.cos(a + .3), 2, 8.4 * math.sin(a + .3)]], thick=2.2, end=.9) for i, a in enumerate(math.pi * (2 * k + 1) / 8 for k in range(8))],
        *_eyes(1.7, 8, 3.5, 2), _p("smile", "bent", None, None, BLACK, points=[[-1.2, 6, 3.6], [0, 5.5, 3.7], [1.2, 6, 3.6]], thick=.4),
        _p("cheek", "sphere", [1.3, .9, .6], [2.5, 6.3, 3.2], "#f29ab8", mirror=True), _p("head spot", "sphere", [1.8, .7, 1.8], [1.5, 11.1, -.4], "#c98be0"), _p("small spot", "sphere", [1.2, .6, 1.2], [-1, 11.3, .6], "#c98be0")]},
    "snake": {"title": "Toy snake", "parts": [
        _p("body", "bent", None, None, _GREEN, points=[[-6, .8, -5], [-2, 1, -7], [2.6, 1.1, -5.4], [2.4, 1.2, -2], [-2.6, 1.3, -1], [-3.4, 1.4, 2], [0, 1.5, 3.8], [2.4, 2.6, 2.6], [1.6, 5.6, 1.6], [1, 7.2, 3]], thick=1.3, end=2.7),
        _p("head", "roundbox", [3.6, 2.6, 4.4], [1, 7.6, 4.4], _GREEN, round=.95), _p("eye", "sphere", [1.1, 1.1, .9], [2, 8.6, 5.2], WHITE), _p("other eye", "sphere", [1.1, 1.1, .9], [0, 8.6, 5.2], WHITE),
        _p("pupil", "sphere", [.5, .6, .5], [2.1, 8.7, 5.6], BLACK), _p("other pupil", "sphere", [.5, .6, .5], [-.1, 8.7, 5.6], BLACK),
        _p("tongue", "bent", None, None, _RED, points=[[1, 7, 6.2], [1, 6.9, 7.6], [1.5, 7, 8.4]], thick=.4), _p("tongue fork", "bent", None, None, _RED, points=[[1, 6.9, 7.4], [.8, 6.9, 7.9], [.4, 7, 8.4]], thick=.4),
        _p("rattle", "sphere", [1.5, 1.5, 1.8], [-6.5, .9, -4.8], _YELLOW)]},
    "castle": {"title": "Toy castle", "parts": [
        _p("ground", "cylinder", [20, 1, 20], [0, .5, 0], _GREEN), _p("keep", "box", [9, 9, 9], [0, 5, 0], "#b9bec7"),
        *[_p(f"tower {i + 1}", "cylinder", [4.4, 13, 4.4], [x, 7, z], "#a7adb8") for i, (x, z) in enumerate(((-5, 5), (5, 5), (-5, -5), (5, -5)))],
        *[_p(f"roof {i + 1}", "cone", [5.6, 5, 5.6], [x, 15.8, z], _BLUE) for i, (x, z) in enumerate(((-5, 5), (5, 5), (-5, -5), (5, -5)))],
        _p("middle tower", "cylinder", [4.6, 8, 4.6], [0, 13, 0], "#b9bec7"), _p("middle roof", "cone", [6, 6, 6], [0, 19.8, 0], _RED), _p("flag pole", "cylinder", [.4, 3.6, .4], [0, 24, 0], GREY),
        _p("flag", "cutout", [2.8, 1.8, .4], [1.4, 24.8, 0], _YELLOW, points=[[0, 0], [0, 1.8], [2.8, .9]]),
        *[_p(f"battlement {i + 1}", "box", [1.2, 1.4, 1.2], [x, 10, 4], "#b9bec7") for i, x in enumerate((-2, 0, 2))],
        _p("gate", "cutout", [3.6, 5, .6], [0, 3.4, 4.6], _BROWN, points=[[-1.8, 0], [1.8, 0], [1.8, 3.2], [1.3, 4.4], [0, 5], [-1.3, 4.4], [-1.8, 3.2]]), _p("drawbridge", "box", [3.4, .5, 5], [0, 1.1, 7], _BROWN),
        _p("tower window", "roundbox", [1, 2, .6], [5, 9.4, 7.1], BLACK, round=.9, mirror=True), _p("high window", "roundbox", [1, 1.8, .6], [0, 14.4, 2.2], BLACK, round=.9)]},
    "phone stand": {"title": "Phone stand", "parts": [
        _p("base", "roundbox", [8, 1, 10], [0, .5, 0], _BLUE, round=.5), _p("back rest", "roundbox", [7, 11, 1], [0, 5.6, -1.6], _BLUE, round=.5, turn=[340, 0, 0]),
        _p("lip", "roundbox", [7, 2, 1], [0, 1.6, 3.6], _BLUE, round=.6), _p("brace", "cutout", [5, 6, 1.4], [0, 3.6, -3], _BLUE, points=[[0, 0], [5, 0], [3.4, 6]], turn=[0, 90, 0]),
        _p("front stripe", "roundbox", [6.4, .5, .5], [0, 1.6, 4.1], WHITE, round=.6)]},
    "sword": {"title": "Toy sword", "flat": True, "parts": [
        _p("blade", "cutout", [3, 20, .8], [0, 18, 0], "#c9cdd4", points=[[-1.5, 0], [1.5, 0], [1.5, 17.6], [0, 20], [-1.5, 17.6]]), _p("blade ridge", "roundbox", [.8, 16, 1.1], [0, 16, 0], GREY, round=.6),
        _p("guard", "bent", None, None, "#d9ab34", points=[[-4, 9.2, 0], [0, 8.1, 0], [4, 9.2, 0]], thick=1.4), _p("grip", "cylinder", [1.5, 5.4, 1.5], [0, 5, 0], _BROWN),
        *[_p(f"grip ring {i + 1}", "torus", [1.9, .5, 1.9], [0, y, 0], "#d9ab34", hole=.7) for i, y in enumerate((3.4, 5, 6.6))], _p("pommel", "sphere", [2.6, 2.6, 2.6], [0, 1.6, 0], "#d9ab34"), _p("jewel", "sphere", [1.4, 1.4, 1], [0, 8.2, .8], _RED)]},
    "trophy": {"title": "Trophy", "parts": [
        _p("cup", "turned", [8, 8, 8], [0, 10, 0], "#d9ab34", profile=[[.8, 0], [1.6, .6], [3.2, 2.4], [3.9, 5.4], [4, 8]]), _p("stem", "turned", [3, 3.4, 3], [0, 4.8, 0], "#d9ab34", profile=[[1.5, 0], [.6, 1], [.9, 1.8], [.6, 2.6], [1, 3.4]]),
        _p("handle", "bent", None, None, "#d9ab34", points=[[3.5, 12.4, 0], [6, 12.4, 0], [6, 9.4, 0], [2.6, 7.8, 0]], thick=.9, mirror=True), _p("base", "roundbox", [6.4, 2.6, 6.4], [0, 1.9, 0], BLACK, round=.15),
        _p("foot", "roundbox", [7.4, .9, 7.4], [0, .45, 0], BLACK, round=.3), _p("plaque", "plate", [4.2, 1.4, .4], [0, 1.95, 3.2], "#d9ab34", round=.3), _p("star", "star", [3.4, 3.4, .8], [0, 10.6, 3.6], WHITE, turn=[350, 0, 0])]},
    "dice": {"title": "Dice", "parts": [
        _p("cube", "roundbox", [6, 6, 6], [0, 3, 0], WHITE, round=.3), _p("one", "sphere", [1.5, 1.5, .5], [0, 3, 3], _RED), *[_p(f"six {i + 1}", "sphere", [1, 1, .4], [x, y, -3], BLACK) for i, (x, y) in enumerate(((-1.5, 1.4), (-1.5, 3), (-1.5, 4.6), (1.5, 1.4), (1.5, 3), (1.5, 4.6)))],
        *[_p(f"two {i + 1}", "sphere", [1, .4, 1], [x, 6, x], BLACK) for i, x in enumerate((-1.5, 1.5))], *[_p(f"five {i + 1}", "sphere", [1, .4, 1], [x, 0, z], BLACK) for i, (x, z) in enumerate(((0, 0), (-1.6, -1.6), (1.6, 1.6), (-1.6, 1.6), (1.6, -1.6)))],
        *[_p(f"three {i + 1}", "sphere", [.4, 1, 1], [3, 3 + x, x], BLACK) for i, x in enumerate((-1.5, 0, 1.5))], *[_p(f"four {i + 1}", "sphere", [.4, 1, 1], [-3, 3 + x, z], BLACK) for i, (x, z) in enumerate(((-1.5, -1.5), (-1.5, 1.5), (1.5, -1.5), (1.5, 1.5)))]]},
    "pawn": {"title": "Chess pawn", "parts": [
        _p("body", "turned", [4, 5.4, 4], [0, 2.7, 0], _TAN, profile=[[2, 0], [2, .7], [1.5, 1.2], [1.1, 1.8], [.7, 3.6], [.75, 4.6], [1.2, 5], [.9, 5.4]]), _p("head", "sphere", [2.4, 2.4, 2.4], [0, 6.3, 0], _TAN)]},
    "rook": {"title": "Chess rook", "parts": [
        _p("body", "turned", [4.6, 7, 4.6], [0, 3.5, 0], _TAN, profile=[[2.3, 0], [2.3, .8], [1.7, 1.5], [1.3, 2.4], [1.2, 5.2], [1.8, 5.9], [1.8, 7]]),
        *[_p(f"battlement {i + 1}", "box", [1, 1.2, .8], [1.35 * math.sin(a), 7.4, 1.35 * math.cos(a)], _TAN, turn=[0, math.degrees(a), 0]) for i, a in enumerate(math.pi * k / 3 for k in range(6))]]},
    "bishop": {"title": "Chess bishop", "parts": [
        _p("body", "turned", [4.6, 7.4, 4.6], [0, 3.7, 0], _TAN, profile=[[2.3, 0], [2.3, .8], [1.6, 1.5], [1.1, 2.4], [.7, 5.4], [1.4, 6.4], [.9, 7], [.9, 7.4]]), _p("mitre", "turned", [2.6, 3.6, 2.6], [0, 8.9, 0], _TAN, profile=[[.7, 0], [1.3, 1.2], [1, 2.4], [.3, 3.4], [0, 3.6]]),
        _p("notch", "box", [.35, 1.5, 1.9], [.72, 9.5, .3], _BROWN, turn=[0, 0, 330]), _p("top ball", "sphere", [.9, .9, .9], [0, 10.9, 0], _TAN)]},
    "queen": {"title": "Chess queen", "parts": [
        _p("body", "turned", [5, 10.4, 5], [0, 5.2, 0], _TAN, profile=[[2.5, 0], [2.5, .9], [1.8, 1.7], [1.2, 2.8], [.8, 6.6], [1.5, 7.6], [.9, 8.2], [1.2, 9], [1.8, 10.4]]),
        *[_p(f"crown point {i + 1}", "sphere", [.8, 1, .8], [1.5 * math.sin(a), 10.5, 1.5 * math.cos(a)], _TAN) for i, a in enumerate(math.pi * k / 4 for k in range(8))], _p("top ball", "sphere", [1.5, 1.5, 1.5], [0, 10.9, 0], _TAN)]},
    "king": {"title": "Chess king", "parts": [
        _p("body", "turned", [5, 11, 5], [0, 5.5, 0], _TAN, profile=[[2.5, 0], [2.5, .9], [1.8, 1.7], [1.2, 2.8], [.8, 7], [1.6, 8], [.9, 8.6], [1.3, 9.6], [1.7, 10.6], [.6, 11]]), _p("cross", "cross", [1.8, 2.2, .8], [0, 11.9, 0], _TAN)]},
}


def _a(**o: Any) -> Dict[str, Any]:
    return {"kit": "animal", **o}


def _c(**o: Any) -> Dict[str, Any]:
    return {"kit": "creature", **o}


def _h(**o: Any) -> Dict[str, Any]:
    return {"kit": "person", **o}


def _v(**o: Any) -> Dict[str, Any]:
    return {"kit": "vehicle", **o}


def _s(**o: Any) -> Dict[str, Any]:
    return {"kit": "swimmer", **o}


# What people call it (a pattern) -> the kit's choices (toykits3d.py). The first that fits wins.
KNOWN: Tuple[Tuple[str, str, Dict[str, Any]], ...] = (
    ("Dragon", r"dragon", _a(body="stocky", neck="long", snout="long", ears="none", horns="dragon", tail="thick", extras=["bat wings", "spikes"], main="green", second="cream", accent="orange")),
    ("Cat", r"cat|kitty|kitten", _a(body="slim", neck="none", snout="short", ears="pointy", tail="long", extras=["stripes", "collar"], main="orange", second="white", accent="#c9692a")),
    ("Lion", r"lion", _a(neck="none", snout="short", ears="round", tail="thin", extras=["lion mane"], main="#e0a94a", second="cream", accent="#9a5a24")),
    ("Tiger", r"tiger", _a(neck="none", snout="short", ears="round", tail="long", extras=["stripes"], main="orange", second="white", accent="black")),
    ("Leopard", r"leopard|cheetah|jaguar", _a(body="slim", neck="none", snout="short", ears="round", tail="long", extras=["spots"], main="#e8b95a", second="cream", accent="#5a3a1e")),
    ("Wolf", r"wolf|husky", _a(neck="short", snout="short", ears="pointy", tail="bushy", main="grey", second="white", accent="dark grey")),
    ("Fox", r"fox", _a(body="slim", neck="none", snout="short", ears="pointy", tail="bushy", main="#e4702b", second="white", accent="black")),
    ("Puppy", r"dog|puppy|doggy", _a(neck="short", snout="short", ears="floppy", tail="long", extras=["collar", "patches"], main="tan", second="white", accent="brown")),
    ("Unicorn", r"unicorn", _a(body="slim", legs="long", neck="long", feet="hooves", snout="long", ears="pointy", horns="unicorn", tail="hair", extras=["mane"], main="white", second="pink", accent="purple")),
    ("Pegasus", r"pegasus|flying horse", _a(body="slim", legs="long", neck="long", feet="hooves", snout="long", ears="pointy", tail="hair", extras=["mane", "feather wings"], main="white", second="light blue", accent="blue")),
    ("Horse", r"horse|pony|stallion", _a(body="slim", legs="long", neck="long", feet="hooves", snout="long", ears="pointy", tail="hair", extras=["mane", "saddle"], main="#a8703f", second="cream", accent="#4a2f1c")),
    ("Zebra", r"zebra", _a(body="slim", legs="long", neck="long", feet="hooves", snout="long", ears="pointy", tail="hair", extras=["mane", "stripes"], main="white", second="white", accent="black")),
    ("Donkey", r"donkey|mule", _a(legs="normal", neck="long", feet="hooves", snout="long", ears="long", tail="thin", extras=["mane"], main="grey", second="light grey", accent="dark grey")),
    ("Elephant", r"elephant", _a(body="stocky", neck="none", snout="trunk", ears="big", tail="thin", extras=["tusks"], main="#98a3b3", second="#98a3b3", accent="pink")),
    ("Mammoth", r"mammoth", _a(body="stocky", neck="none", snout="trunk", ears="round", tail="thin", extras=["tusks", "sheep wool"], main="brown", second="#6f4529", accent="#6f4529")),
    ("Giraffe", r"giraffe", _a(body="slim", legs="long", neck="very long", feet="hooves", snout="long", ears="sideways", horns="antennae", tail="thin", extras=["spots"], main="#f0c05a", second="cream", accent="#a8662e")),
    ("Cow", r"cow|bull", _a(body="stocky", neck="none", feet="hooves", snout="wide", ears="sideways", horns="small", tail="thin", extras=["patches"], main="white", second="pink", accent="black")),
    ("Pig", r"pig|piglet|piggy", _a(body="round", legs="short", neck="none", feet="hooves", snout="flat", ears="pointy", tail="curl", main="#f4a9b8", second="#ee8ea3", accent="#d9758c")),
    ("Sheep", r"sheep|lamb", _a(body="normal", neck="none", feet="hooves", snout="short", ears="sideways", tail="stub", extras=["sheep wool"], main="#4a4550", second="white", accent="black")),
    ("Goat", r"goat|ram", _a(neck="short", feet="hooves", snout="long", ears="sideways", horns="curved", tail="stub", main="light grey", second="white", accent="dark grey")),
    ("Reindeer", r"reindeer|rudolph", _a(body="slim", legs="long", neck="long", feet="hooves", snout="long", ears="sideways", horns="antlers", tail="stub", extras=["scarf"], main="#a8703f", second="cream", accent="red")),
    ("Deer", r"deer|stag|moose|elk|bambi", _a(body="slim", legs="long", neck="long", feet="hooves", snout="long", ears="sideways", horns="antlers", tail="stub", extras=["spots"], main="#b57a45", second="cream", accent="#f3e6c8")),
    ("Rhino", r"rhino(?:ceros)?", _a(body="stocky", legs="short", neck="none", snout="wide", ears="pointy", horns="rhino", tail="thin", main="grey", second="light grey", accent="dark grey")),
    ("Hippo", r"hippo(?:potamus)?", _a(body="round", legs="short", neck="none", snout="wide", ears="round", tail="stub", main="#8d86a8", second="#b9a9c9", accent="pink")),
    ("Camel", r"camel", _a(legs="long", neck="long", snout="long", ears="round", tail="thin", extras=["hump"], main="#d9a866", second="cream", accent="brown")),
    ("Turtle", r"turtle|tortoise", _a(body="low", legs="short", neck="short", snout="short", ears="none", tail="stub", extras=["shell"], main="#7cc46a", second="#e6dca0", accent="#3f7d4a")),
    ("Crocodile", r"crocodile|croc|alligator|gator", _a(body="low", legs="short", neck="none", snout="jaws", ears="none", tail="thick", extras=["spikes"], main="#4f9a55", second="#d8dc9a", accent="#2f6b3c")),
    ("Triceratops", r"triceratops", _a(body="stocky", neck="none", snout="long", ears="none", horns="three", tail="thick", main="#5aa3a8", second="cream", accent="orange")),
    ("Stegosaurus", r"stegosaurus|stego", _a(body="stocky", neck="none", snout="long", ears="none", tail="thick", extras=["plates"], main="#8fb85a", second="cream", accent="orange")),
    ("Brontosaurus", r"brontosaurus|brachiosaurus|diplodocus|long neck dinosaur|apatosaurus", _a(body="stocky", legs="normal", neck="very long", snout="short", ears="none", tail="thick", main="#6fa8d0", second="cream", accent="navy")),
    ("Mouse", r"mouse|rat|hamster", _c(body="round", head="big", snout="buck teeth", ears="round", arms="tiny", tail="long", main="light grey", second="pink", accent="grey")),
    ("Teddy bear", r"teddy(?: bear)?|bear|bear cub", _c(pose="sitting", snout="muzzle", ears="round", tail="stub", extras=["bow tie"], main="#b07a4a", second="#e6c79c", accent="brown")),
    ("Polar bear", r"polar bear", _c(pose="sitting", snout="muzzle", ears="round", tail="stub", extras=["scarf"], main="white", second="#e3eef5", accent="blue")),
    ("Panda", r"panda(?: bear)?", _c(pose="sitting", snout="muzzle", ears="round", eyes="patches", tail="stub", extras=["dark limbs"], main="white", second="white", accent="black")),
    ("Koala", r"koala(?: bear)?", _c(pose="sitting", head="big", snout="muzzle", ears="round", main="grey", second="white", accent="dark grey")),
    ("Bunny", r"bunny|rabbit|easter bunny|hare", _c(head="normal", snout="buck teeth", ears="long", feet="flat", tail="stub", main="#e9e4df", second="pink", accent="pink")),
    ("Monkey", r"monkey|chimp|ape|gorilla", _c(body="slim", snout="muzzle", ears="round", tail="long", main="brown", second="#e6c79c", accent="brown")),
    ("Kangaroo", r"kangaroo", _c(body="normal", head="small", snout="muzzle", ears="long", arms="tiny", feet="flat", tail="thick", main="#b98050", second="cream", accent="brown")),
    ("Penguin", r"penguin", _c(body="egg", head="normal", snout="beak", arms="wings", feet="bird", tail="feathers", extras=["scarf"], main="#2f3a4d", second="white", accent="orange")),
    ("Owl", r"owl", _c(body="egg", head="normal", snout="beak", ears="pointy", eyes="big", arms="wings", feet="bird", tail="feathers", main="brown", second="cream", accent="orange")),
    ("Chick", r"chick|baby chicken|chicken|bird|parrot|robin", _c(body="round", head="normal", snout="beak", arms="wings", feet="bird", tail="feathers", main="yellow", second="#fbe08a", accent="orange")),
    ("Frog", r"frog|toad", _c(pose="sitting", body="round", head="big", snout="wide smile", eyes="on top", main="#6cc04a", second="#dff0a8", accent="dark green")),
    ("Alien", r"alien|martian", _c(body="slim", head="big", snout="wide smile", eyes="three", horns="antennae", arms="up", main="lime", second="#d9f09a", accent="purple")),
    ("Monster", r"monster|beast|cookie monster|yeti|bigfoot", _c(body="round", head="big", snout="fangs", horns="devil", eyes="one", arms="up", tail="thick", extras=["spots"], main="purple", second="#c9b0ee", accent="#f2a33c")),
    ("Godzilla", r"godzilla|kaiju", _c(body="normal", head="small", snout="fangs", arms="tiny", tail="thick", extras=["spikes"], main="#4c5a52", second="#7d8d80", accent="light blue")),
    ("Knight", r"knight", _h(outfit="armour", hat="knight helmet", holding="sword", shield=True, badge="none", bottom="dark grey", top="silver", accent="red")),
    ("Wizard", r"wizard|sorcerer|merlin|gandalf", _h(outfit="robe", face="long beard", hat="wizard hat", holding="staff", **{"hair colour": "white"}, top="purple", bottom="purple", accent="navy")),
    ("Witch", r"witch", _h(outfit="dress", hair="long", hat="witch hat", holding="wand", **{"hair colour": "orange"}, top="black", bottom="purple", accent="purple")),
    ("Princess", r"princess|queen", _h(outfit="dress", hair="long", hat="crown", holding="flower", badge="heart", **{"hair colour": "yellow"}, top="pink", bottom="pink", accent="white")),
    ("King", r"king|prince", _h(outfit="long sleeves", face="beard", hat="crown", holding="staff", back="cape", badge="buttons", top="navy", bottom="white", accent="red")),
    ("Pirate", r"pirate|captain hook", _h(outfit="long sleeves", face="eye patch", hat="pirate hat", holding="sword", badge="buttons", **{"hair colour": "black"}, top="red", bottom="black", accent="brown")),
    ("Superhero", r"super ?hero|hero|super ?man|super ?girl", _h(outfit="long sleeves", hair="short", back="cape", badge="lightning", **{"hair colour": "black"}, top="blue", bottom="blue", accent="red")),
    ("Astronaut", r"astronaut|spaceman|space man|cosmonaut", _h(outfit="space suit", hat="space helmet", top="white", bottom="white", accent="orange")),
    ("Ninja", r"ninja", _h(outfit="long sleeves", face="mask", hat="headband", holding="sword", top="black", bottom="black", accent="red", **{"hair colour": "black"})),
    ("Viking", r"viking", _h(outfit="long sleeves", face="beard", hat="viking helmet", holding="axe", shield=True, **{"hair colour": "orange"}, top="brown", bottom="dark grey", accent="blue")),
    ("Cowboy", r"cowboy|cowgirl|sheriff", _h(outfit="long sleeves", hat="cowboy hat", badge="star", top="red", bottom="navy", accent="yellow")),
    ("Firefighter", r"fire ?fighter|fireman", _h(outfit="long sleeves", hat="fire helmet", holding="axe", badge="buttons", top="#f0b429", bottom="#f0b429", accent="red")),
    ("Police officer", r"police(?: ?man| officer| ?woman)?|cop|policeman", _h(outfit="long sleeves", hat="police hat", badge="star", top="navy", bottom="black", accent="yellow")),
    ("Builder", r"builder|construction worker", _h(outfit="shirt", hat="hard hat", holding="hammer", badge="none", top="orange", bottom="navy", accent="brown")),
    ("Chef", r"chef|cook|baker", _h(outfit="long sleeves", face="moustache", hat="chef hat", badge="buttons", top="white", bottom="dark grey", accent="red")),
    ("Santa", r"santa(?: claus)?|father christmas", _h(outfit="long sleeves", face="long beard", hat="santa hat", back="backpack", badge="buttons", **{"hair colour": "white"}, top="red", bottom="red", accent="brown")),
    ("Fairy", r"fairy|tinker ?bell", _h(outfit="dress", hair="bun", holding="wand", back="butterfly wings", hat="flower", **{"hair colour": "yellow"}, top="lime", bottom="green", accent="pink")),
    ("Angel", r"angel", _h(outfit="robe", hair="long", hat="halo", back="feather wings", **{"hair colour": "yellow"}, top="white", bottom="white", accent="gold")),
    ("Mermaid", r"mermaid", _h(outfit="mermaid", hair="long", hat="flower", **{"hair colour": "red"}, top="purple", bottom="turquoise", accent="pink")),
    ("Rock star", r"rock ?star|guitarist|musician", _h(outfit="long sleeves", hair="spiky", face="glasses", holding="guitar", badge="lightning", **{"hair colour": "pink"}, top="black", bottom="dark grey", accent="yellow")),
    ("Basketball player", r"(?:basketball |sports )?player|athlete", _h(outfit="shirt", hat="headband", holding="ball", top="orange", bottom="orange", accent="white")),
    ("Little girl", r"girl|doll|woman|lady", _h(outfit="dress", hair="pigtails", hat="bow", badge="heart", top="light blue", bottom="light blue", accent="pink")),
    ("Little figure", r"(?:action )?figure|figurine|person|boy|man|kid|guy|dude", _h(outfit="shirt", hair="short", badge="star", top="yellow", bottom="navy", accent="red")),
    ("Fire truck", r"fire ?(?:truck|engine)", _v(body="truck", words="FIRE", **{"on top": "ladder"}, main="red", second="white", accent="yellow")),
    ("Police car", r"(?:police|cop) ?car", _v(body="car", words="POLICE", **{"on top": "siren"}, extras=["stripe"], main="navy", second="white", accent="yellow")),
    ("Ambulance", r"ambulance", _v(body="van", words="AMBULANCE", **{"on top": "siren"}, extras=["stripe"], main="white", second="red", accent="red")),
    ("Taxi", r"taxi|cab", _v(body="car", **{"on top": "taxi sign"}, extras=["stripe"], main="yellow", second="black", accent="white")),
    ("School bus", r"school bus", _v(body="bus", words="SCHOOL BUS", main="#f5b52e", second="black", accent="red")),
    ("Bus", r"bus", _v(body="bus", words="CITY BUS", main="blue", second="white", accent="yellow")),
    ("Dump truck", r"dump ?truck|tipper(?: truck)?|construction truck", _v(body="truck", **{"on top": "tipper"}, main="#f5b52e", second="grey", accent="#f5b52e", wheels="big")),
    ("Cement mixer", r"(?:cement|concrete) ?(?:mixer|truck)(?: truck)?", _v(body="truck", **{"on top": "mixer"}, main="orange", second="white", accent="orange")),
    ("Tanker truck", r"(?:tanker|oil|milk|water|gas) ?(?:truck)?", _v(body="truck", **{"on top": "tank"}, main="blue", second="silver", accent="blue")),
    ("Crane truck", r"crane(?: truck)?|tow ?truck", _v(body="pickup", **{"on top": "crane"}, main="yellow", second="grey", accent="orange")),
    ("Digger", r"digger|excavator|bulldozer|backhoe|front loader|loader", _v(body="tractor", **{"on top": "digger arm"}, main="#f5b52e", second="grey", accent="orange")),
    ("Tractor", r"tractor", _v(body="tractor", main="green", second="white", accent="yellow")),
    ("Monster truck", r"monster ?truck", _v(body="pickup", wheels="big", main="purple", second="lime", accent="lime", words="BOOM")),
    ("Pickup truck", r"pick ?up(?: truck)?|jeep", _v(body="pickup", main="red", second="white", accent="yellow")),
    ("Truck", r"truck|lorry|semi", _v(body="truck", main="blue", second="white", accent="yellow")),
    ("Ice cream van", r"ice ?cream (?:van|truck)", _v(body="van", words="ICE CREAM", main="pink", second="white", accent="light blue")),
    ("Van", r"van|camper(?: van)?", _v(body="van", extras=["stripe"], **{"on top": "surfboard"}, main="turquoise", second="white", accent="orange")),
    ("Race car", r"(?:rac(?:e|ing)|sports?|fast) ?car|racer|ferrari|lamborghini", _v(body="sports car", extras=["racing stripe"], main="red", second="white", accent="yellow")),
    ("Toy car", r"car|auto(?:mobile)?", _v(body="car", extras=["racing stripe"], main="red", second="white", accent="yellow")),
    ("Shark", r"shark|great white|megalodon", _s(body="long", tail="upright", teeth=True, main="#6f8296", second="white", accent="#6f8296", **{"back fin": "tall"})),
    ("Dolphin", r"dolphin|porpoise", _s(body="long", tail="flat", main="#5f9ccc", second="#dcecf5", accent="blue", **{"back fin": "tall"})),
    ("Whale", r"whale", _s(body="whale", tail="flat", extras=["water spout"], main="blue", second="white", accent="navy", **{"back fin": "none"})),
    ("Orca", r"orca|killer whale", _s(body="whale", tail="flat", main="black", second="white", accent="white", **{"back fin": "tall"})),
    ("Clownfish", r"clown ?fish|nemo", _s(body="fish", extras=["stripes"], main="orange", second="white", accent="orange")),
    ("Fish", r"fish|gold ?fish", _s(body="fish", main="orange", second="yellow", accent="#e4702b")),
)

# The designs above by name, for what no kit makes.
_SAME: Dict[str, str] = {
    "train": r"(?:steam\s+)?(?:train|locomotive)", "plane": r"(?:aero|air)?plane|biplane", "boat": r"(?:tug)?boat|ship",
    "rocket": r"(?:space\s*)?rocket|space\s?ship", "robot": r"robot", "dinosaur": r"dino(?:saur)?|t[\s-]?rex|tyrannosaurus(?:\s+rex)?",
    "duck": r"(?:rubber\s+)?(?:duck|ducky|duckie)", "spinning top": r"(?:spinning\s+)?top",
    "helicopter": r"helicopter|chopper", "snowman": r"snow\s?man", "octopus": r"octopus|squid|kraken", "snake": r"(?:rattle)?snake|cobra", "castle": r"castle|fort(?:ress)?",
    "phone stand": r"(?:phone|tablet|ipad|iphone)\s+(?:stand|holder|dock)", "sword": r"sword", "trophy": r"trophy|award", "dice": r"dice|die", "pawn": r"(?:chess\s+)?pawn(?:\s+chess\s+piece)?|chess\s+piece",
    "rook": r"(?:chess\s+)?rook|chess\s+castle", "bishop": r"(?:chess\s+)?bishop", "queen": r"chess\s+queen|queen\s+chess\s+piece", "king": r"chess\s+king|king\s+chess\s+piece",
}
_NEAR: Tuple[Tuple[str, str], ...] = (
    ("plane", r"jet|glider|fighter|blimp|airship"), ("boat", r"submarine|yacht|sailboat|canoe|raft|ferry"),
    ("rocket", r"missile|satellite|ufo|shuttle|space\s*station|lighthouse"), ("castle", r"tower|palace|fortress|dungeon|house|temple"), ("train", r"tram|engine|wagon|carriage|trolley"),
    ("sword", r"dagger|knife|axe|lightsaber|spear|shield"), ("robot", r"mech|android|cyborg|transformer|drone"),
    ("spinning top", r"vase|bottle|goblet|cup|bell|lamp|yo-?yo|bowling\s+pin|candle(?:stick)?"),
)
_LITTLE = ("little", "small", "cute", "simple", "big", "nice", "cool", "tiny", "baby", "funny", "happy", "great", "awesome", "beautiful", "adorable", "plain")


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 -]+", " ", (text or "").lower()).split())


def _subject(text: str) -> Tuple[str, bool]:
    """("red race car", is that all they said?) from "a red toy race car for my nephew"."""
    said = _words(text)
    said = re.sub(r"\s+for\s+(?:me|my|our|his|her|their|the)\b.*$", "", said)
    said = re.sub(r"^(?:an?\s+)?(?:toy|action\s+figure|figurine|model|statue|3d\s+model|toy\s+figure)\s+of\s+", "", said)
    front = re.split(r"\s+(?:that|which|with|in|on|riding|holding|wearing|from|who|and|without|eating|playing|driving|made)\b", said)[0]
    words = [w for w in front.split() if w not in ("a", "an", "the", "my", "toy", "toys", "some", "me", "new", "of", "model", "3d", "another")]
    return " ".join(words), front == said


def _recoloured(design: Dict[str, Any], name: str) -> Dict[str, Any]:
    """One of the designs in another colour: its first part's colour, everywhere."""
    old = design["parts"][0]["color"]
    for piece in design["parts"]:
        if piece["color"] == old:
            piece["color"] = toykits3d.COLOURS[name]
    return design


def _known(subject: str) -> Optional[Tuple[str, Dict[str, Any], str]]:
    """(title, choices, the words in front) when the kit name ends what they said: "spotty blue dragon"."""
    for title, pattern, choices in KNOWN:
        hit = re.fullmatch(rf"(?P<before>.*?)\b(?:{pattern})s?", subject)
        if hit:
            return title, {**json.loads(json.dumps(choices))}, hit.group("before").strip()
    return None


def _painted(before: str) -> Optional[str]:
    """"" for nothing to add, a colour name for "little blue", None when the words mean more than a colour."""
    words = [w for w in before.split() if w not in _LITTLE]
    said = " ".join(words)
    return said if said in toykits3d.COLOURS or not said else None


def ready_made(text: str) -> Optional[Dict[str, Any]]:
    """A whole design, with no AI, when one here IS what they asked for: "a toy car", "a blue dragon". None for "a dragon
    with a crown" (that takes the AI to pick from the kit) and for things nothing here makes."""
    subject, all_of_it = _subject(text)
    if not subject or not all_of_it:
        return None
    for key, pattern in _SAME.items():
        hit = re.fullmatch(rf"(?P<before>.*?)\b(?:{pattern})s?", subject)
        if hit:
            paint = _painted(hit.group("before").strip())
            if paint is None:
                return None
            design = json.loads(json.dumps(DESIGNS[key]))
            return _recoloured(design, paint) if paint else design
    found = _known(subject)
    if found is None or _painted(found[2]) is None:
        return None
    paint = _painted(found[2])
    return from_kit(_paint(found[1], paint) if paint else found[1], f"{paint} {found[0]}".strip().capitalize() if paint else found[0])


# Where a hat and glasses go on the designs with a face: the head's middle and how wide it is, then the eyes (x, y, z, size).
_HEADS = {"dinosaur": ((0, 13.2, 4.2), 4.7, (1.75, 14.6, 6.75, 2.1)), "duck": ((0, 9, 2.6), 5.6, (1.35, 9.2, 5.45, 1.8)), "octopus": ((0, 7.4, 0), 8.2, (1.7, 8, 4.5, 2.4))}
_WEARS = re.compile(r"(?:with|wearing|in|and|has|that has|that is wearing|a|an|some|on|his|her|its|their|head)\b|(?P<what>" + "|".join(
    sorted((re.escape(x) for x in (*toykits3d.HATS[1:], "sunglasses", "glasses", "hat", "scarf", "cape", "bow tie")), key=len, reverse=True)) + r")\b")


def _worn(text: str) -> Optional[List[str]]:
    """["top hat", "sunglasses"] when that's all "with …" says; None when it says more than these."""
    rest = re.sub(r"\s+for\s+(?:me|my|our|his|her|their|the)\b.*$", "", _words(text))
    start = re.search(r"\b(?:with|wearing|in|that has)\b", rest)
    found: List[str] = []
    left = rest[start.start():] if start else ""
    while left:
        hit = _WEARS.match(left)
        if hit is None:
            return None
        found += [hit.group("what")] if hit.group("what") else []
        left = left[hit.end():].strip()
    return ["party hat" if x == "hat" else x for x in found] or None


def dressed(text: str) -> Optional[Dict[str, Any]]:
    """"A cat in a top hat", "a dinosaur with sunglasses": a toy known here, wearing it, with no AI."""
    worn = _worn(text)
    plain = ready_made(_subject(text)[0]) if worn else None
    if plain is None or not worn:
        return None
    title = f"{plain['title']} with {' and '.join(x if x.endswith('glasses') else 'a ' + x for x in worn)}"[:80]
    if plain.get("kit"):
        choices, fields = plain["kit"], toykits3d.KITS[plain["kit"]["kit"]][2]
        for item in worn:
            if item.endswith("glasses"):
                key = "glasses" if "glasses" in fields else "face" if "face" in fields else ""
            else:
                key = "hat" if item in toykits3d.HATS else "back" if item == "cape" and "back" in fields else "extras"
            if key == "extras" and item in fields.get("extras", []):
                choices["extras"] = [*choices["extras"], item]
            elif key and key != "extras" and key in fields:
                choices[key] = item
            else:
                return None
        return from_kit(choices, title)
    key = next((k for k, design in DESIGNS.items() if design["title"] == plain["title"]), "")
    if key not in _HEADS or any(x not in toykits3d.HATS and not x.endswith("glasses") for x in worn):
        return None
    middle, wide, (x, y, z, size) = _HEADS[key]
    for item in worn:
        plain["parts"] += (toykits3d._glasses(item, x, y, z, size, size) if item.endswith("glasses") else toykits3d._hat(item, middle, wide, _RED))
    return {**plain, "title": title}


def start_from(text: str) -> Optional[Dict[str, Any]]:
    """The design to change into what they asked for: the dinosaur, for "a dinosaur with sunglasses"."""
    subject, _ = _subject(text)
    for key, pattern in _SAME.items():
        hit = re.fullmatch(rf"(?P<before>.*?)\b(?:{pattern})s?", subject)
        if hit:
            design = json.loads(json.dumps(DESIGNS[key]))
            paint = _painted(hit.group("before").strip())
            return _recoloured(design, paint) if paint else design
    return None


def _paint(choices: Dict[str, Any], name: str) -> Dict[str, Any]:
    """The main colour changed; a second colour that would vanish into it changed too."""
    key = "top" if choices["kit"] == "person" else "main"
    if key == "top" and choices.get("bottom") == choices.get("top"):
        choices["bottom"] = name
    choices[key] = name
    for other in ("second", "accent"):
        if toykits3d.COLOURS.get(name) == toykits3d.colour(choices.get(other), ""):
            choices[other] = "white" if name != "white" else "light blue"
    return choices


_PAINT_IT = re.compile(r"(?:(?:make|paint|turn|colou?r|change)\s+(?:it|him|her|them|this|that|the\s+\w+(?:\s+\w+)?)\s+(?:to\s+|in\s+)?|in\s+|it's\s+|it\s+is\s+)?(?P<colour>[a-z]+(?:\s[a-z]+)?)", re.I)


def painted(spec: Dict[str, Any], change: str) -> Optional[Dict[str, Any]]:
    """"Make it blue" on a toy from a kit, with no AI; None for any other change ("make the wings blue" isn't all of it)."""
    said = re.sub(r"\s+(?:please|instead)$", "", " ".join((change or "").lower().replace("’", "'").split()).rstrip(".!?"))
    hit, title = _PAINT_IT.fullmatch(said), spec["title"]
    whole = re.search(r"\bthe\s+(.+?)\s+(?:to\s+|in\s+)?" + re.escape(hit.group("colour")) + "$", said) if hit else None
    if not hit or hit.group("colour") not in toykits3d.COLOURS or whole and whole.group(1) not in title.lower():
        return None
    first = title.split(" ")[0].lower()
    if first in toykits3d.COLOURS and " " in title:              # "Blue dragon", painted red
        title = f"{hit.group('colour').capitalize()} {title.split(' ', 1)[1]}"
    return from_kit(_paint(dict(spec["kit"]), hit.group("colour")), title)


def from_kit(choices: Dict[str, Any], title: str) -> Dict[str, Any]:
    missing = re.sub(r"\s+", " ", str(choices.get("missing") or "")).strip(" .")[:80]
    choices = toykits3d.clean(choices)
    return {"title": title, "parts": toykits3d.build(choices), "kit": choices, **({"missing": missing} if missing.lower() not in ("", "none", "nothing", "n/a", "no") else {})}


def like(text: str) -> Optional[Dict[str, Any]]:
    """The design to show the AI when it has to make one up; None when nothing here is anything like it (a table)."""
    subject, _ = _subject(text)
    for said in (subject, _words(text)):
        hits = [(m.end(), key) for key, pattern in (*_SAME.items(), *_NEAR) for m in re.finditer(rf"\b(?:{pattern})s?\b", said)]
        if hits:
            return json.loads(json.dumps(DESIGNS[max(hits)[1]]))
    return json.loads(json.dumps(DESIGNS["robot"])) if re.search(r"\btoy\b", _words(text)) else None


# ======================================================================================
# the AI picks, the kit builds
# ======================================================================================
PICK_SYSTEM = (
    "You pick options for a toy maker. It has kits that build a toy from a few choices, so you never work out sizes or places. "
    "Reply with ONE JSON object and nothing else: {\"kit\": \"...\", \"title\": \"short name\", ...the kit's options}.\n"
    "Colours are " + ", ".join(k for k in toykits3d.COLOURS if k not in ("gray", "golden", "violet")) + ", or #rrggbb.\n"
    "The kits:\n" + toykits3d.menu() + "\n"
    "Every colour goes straight in the object, like \"main\": \"green\". Give all of them. Choose what makes it look like the thing asked for, and everything they mention. If no kit can make it, or it "
    "needs something important the kits don't have, reply {\"kit\": \"none\"}. Also give \"missing\": anything they asked for that "
    "these options can't show, in a few words (\"a second head\"), or \"\"."
)

Ask = Callable[..., Awaitable[str]]


def _object(reply: str) -> Dict[str, Any]:
    text = (reply or "").strip()
    start, end = text.find("{"), text.rfind("}")
    try:
        found = json.loads(re.sub(r",\s*([}\]])", r"\1", text[start:end + 1]))
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


_THINGS = (r"tables?|chairs?|stands?|holders?|boxe?s?|shel(?:f|ves)|lamps?|hous(?:e|es)|beds?|stools?|desks?|mugs?|cups?|bowls?|vases?|planters?|hooks?|clips?|cases?|"
           r"racks?|trays?|brackets?|tanks?|stops?|garages?|cages?|trees?|flowers?|signs?|boards?|keys?|rings?|coins?|plates?|doors?|bridges?|towers?|chests?|bottles?")


def could_be_a_kit(text: str) -> bool:
    """Worth asking the AI to pick from the kits? Yes for anyone or anything alive or on wheels, known here or not ("a
    minotaur", "a golden retriever"); not for a phone stand, nor for what there's a design for."""
    subject, _ = _subject(text)
    return not any(re.search(rf"\b(?:{pattern})s?$", subject) for pattern in (*_SAME.values(), *(p for _, p in _NEAR), _THINGS))


KEYCHAIN = re.compile(r"(?:an?\s+)?(?:[a-z]+\s+)?key\s?-?(?:chain|ring)\s+(?:of|shaped\s+like|that\s+looks\s+like|that's|that\s+is)\s+(?P<a>.+)|(?P<b>.+?)(?:[\s-]+shaped)?\s+key\s?-?(?:chain|ring)", re.I)
VAGUE = re.compile(r"(?:(?:an?|some|new|cool|fun|nice|custom|little)\s+)*(?:toys?|figurines?|action\s+figures?|bobble\s?heads?|key\s?-?(?:chains?|rings?)|christmas\s+ornaments?|things?|something)"
                   r"(?:\s+for\s+.+)?", re.I)


def only_a_look(text: str) -> bool:
    """"A gold", "a cool": words about how, with no thing in them."""
    words = _words(text).split()
    return bool(words) and all(w in toykits3d.COLOURS or w in _LITTLE or w in ("a", "an", "the", "some", "me", "my", "custom", "new", "fun", "nice") for w in words)


async def pick(ask: Ask, text: str) -> Optional[Dict[str, Any]]:
    """A design from a kit, with the choices made by the AI; None when no kit fits."""
    subject, _ = _subject(text)
    known = _known(subject)
    said = [w for w in (known[2].split() if known else []) if w in toykits3d.COLOURS]
    if known and said:                                           # "a blue alien with one eye": blue to start with
        _paint(known[1], said[-1])
    start = f"\nOur usual {known[0].lower()} is {json.dumps(known[1])}: keep what suits and change what they ask for." if known else ""
    chosen = _object(await ask(f"The toy: {text}{start}", system=PICK_SYSTEM, purpose="fast", temperature=0.2, max_tokens=500))
    if str(chosen.get("kit") or "").lower() not in toykits3d.KITS:
        return None
    if known and chosen["kit"] == known[1]["kit"]:
        chosen = {**known[1], **{k: v for k, v in chosen.items() if v not in ("", None)}}
    name = re.sub(r"\s+", " ", str(chosen.get("title") or "")).strip()[:60] or (known[0] if known else subject.capitalize() or "Toy")
    return from_kit(chosen, name)


async def repick(ask: Ask, choices: Dict[str, Any], title: str, change: str) -> Optional[Dict[str, Any]]:
    """The same toy with the change made in its choices; None when the kit can't do that change."""
    prompt = (f"The toy now: {json.dumps({**choices, 'title': title})}\nThe change: {change}\nReply with the whole object with that change made and "
              "everything else the same. If these options can't make that change, reply {\"kit\": \"none\"}.")
    chosen = _object(await ask(prompt, system=PICK_SYSTEM, purpose="fast", temperature=0.0, max_tokens=500))
    if str(chosen.get("kit") or "").lower() not in toykits3d.KITS:
        return None
    new = toykits3d.clean({**choices, **chosen})
    return None if new == toykits3d.clean(choices) else from_kit({**new, "missing": chosen.get("missing")}, title)
