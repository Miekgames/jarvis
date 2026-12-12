"""3D printing day to day (2.0.3): what was printed and how it came out, the filament on the shelf, and a
model in only the colours there are. Plain code, no AI: the owner's words and a model's own parts say it all.

  "I printed the dragon, it came out a bit stuck"    -> logged, and the gap to try next
  "what have I printed this month?"
  "I have black, white and red PLA", "I'm out of white PLA" (onto the shopping list)
  "which filaments do I need for the dragon?", "make the dragon only black and white", "make it in my colours"

The storage is in models3d.py (printer.json and each model's record); the words are here.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from . import works3d
from .models3d import _COLOURS, _boxes, _colour, nearest

# The colours a model or a spool can be, by the names models use ("gray" is "grey").
NAMES = [name for name in _COLOURS if name != "gray"]
_COLOUR_WORD = re.compile(r"\b(" + "|".join(sorted(NAMES + ["gray"], key=len, reverse=True)) + r")\b", re.I)
MATERIALS = {"pla": "PLA", "pla+": "PLA+", "petg": "PETG", "abs": "ABS", "asa": "ASA", "tpu": "TPU", "nylon": "nylon"}
_MATERIAL = re.compile(r"(?<![\w+])(pla\+|pla|petg|abs|asa|tpu|nylon)(?![\w+])", re.I)
FILAMENT = re.compile(r"\b(?:filaments?|spools?|pla\+?|petg|abs|asa|tpu)\b", re.I)


def colours_in(text: str) -> List[str]:
    """Colour names in the order said, once each: "black, white and gray PLA" -> black, white, grey."""
    out: List[str] = []
    for found in _COLOUR_WORD.finditer(text or ""):
        name = found.group(1).lower()
        name = "grey" if name == "gray" else name
        if name not in out:
            out.append(name)
    return out


def only_colours(text: str) -> bool:
    """Every word is a colour (or "and", "or", commas): "black and white", not "two pages"."""
    words = re.findall(r"[a-z]+", (text or "").lower())
    return bool(words) and all(w in _COLOURS or w in ("and", "or", "plus") for w in words) and bool(colours_in(text))


def material_in(text: str) -> str:
    found = _MATERIAL.search(text or "")
    return MATERIALS[found.group(1).lower()] if found else ""


def name_of(colour: str) -> str:
    """The nearest colour name for a hex colour."""
    hexed = _colour(colour)
    for name in NAMES:
        if _COLOURS[name] == hexed:
            return name
    return next(name for name in NAMES if _COLOURS[name] == nearest(hexed, [_COLOURS[n] for n in NAMES]))


def used(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The colours a model is made of, most first: [{"colour": hex, "name", "share": 0..1}]."""
    weights: Dict[str, float] = {}
    for part, (low, high) in zip(spec["parts"], _boxes(spec)):
        size = [max(float(h - l), 0.05) for l, h in zip(low, high)]
        hexed = _colour(part.get("color"))
        weights[hexed] = weights.get(hexed, 0.0) + size[0] * size[1] * size[2]
    total = sum(weights.values()) or 1.0
    return [{"colour": c, "name": name_of(c), "share": round(w / total, 3)}
            for c, w in sorted(weights.items(), key=lambda kv: -kv[1])]


def mapping(spec: Dict[str, Any], palette: Sequence[str]) -> List[str]:
    """"green → black" for each colour that changes when only `palette` (hex) is used."""
    out = []
    for colour in used(spec):
        to = nearest(colour["colour"], palette)
        if to != colour["colour"]:
            out.append(f"{colour['name']} → {name_of(to)}")
    return out


# -- how a print came out ------------------------------------------------------------------------------
_STUCK = re.compile(r"\b(?:stuck|fused|welded|seized|jammed|too\s+tight|tight|won'?t\s+(?:move|turn|spin|bend|budge|come\s+apart)|"
                    r"(?:doesn'?t|didn'?t|wouldn'?t|can'?t|does\s+not|did\s+not)\s+(?:move|turn|spin|bend|budge))\b", re.I)
_LOOSE = re.compile(r"\b(?:loose|wobbl\w*|rattl\w*|floppy|sloppy|(?:fell|falls|fall)\s+(?:apart|out|off)|(?:came|comes)\s+apart)\b", re.I)
_FAILED = re.compile(r"\b(?:fail\w*|spaghetti|didn'?t\s+stick|came\s+off\s+the\s+bed|warp\w*|broke|broken|snapped|messed\s+up|"
                     r"ruined|a\s+mess|string\w*|blob\w*)\b", re.I)
_GOOD = re.compile(r"\b(?:great|perfect\w*|fine|good|awesome|amazing|well|nice|worked|works|working|brilliant|cool|lovely|"
                   r"spot\s+on|first\s+try|no\s+problems?)\b", re.I)


def how_it_went(text: str) -> str:
    """"stuck", "loose", "failed", "good", or "" when it wasn't said."""
    for name, pattern in (("stuck", _STUCK), ("loose", _LOOSE), ("failed", _FAILED), ("good", _GOOD)):
        if pattern.search(text or ""):
            return name
    return ""


def since(when: str, now: Optional[datetime] = None) -> str:
    """The ISO time a "today" / "this week" / "this month" / "this year" starts; "" for all of it."""
    now = now or datetime.now()
    said = (when or "").lower()
    start = None
    if "today" in said:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif "week" in said:
        start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    elif "month" in said:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elif "year" in said:
        start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    elif re.search(r"\b(?:lately|recently)\b", said):
        start = now - timedelta(days=30)
    return start.astimezone().astimezone(timezone.utc).isoformat() if start else ""      # stored times are UTC


def palette_for(wanted: Sequence[str], filaments: Sequence[Dict[str, Any]]) -> List[str]:
    """The colours to use: the ones named, else the filaments they have (not the ones running out, if that leaves some)."""
    if wanted:
        return colours_in(" ".join(str(w) for w in wanted))
    return [f["colour"] for f in filaments if not f.get("low")] or [f["colour"] for f in filaments]


def after_print(spec: Dict[str, Any], went: str, gap_now: float) -> str:
    """What to do next, from how it came out. It only ever suggests: the gap changes when they say so."""
    works = spec.get("works")
    gap = float((works or {}).get("gap") or gap_now)
    if went == "stuck":
        if not works:
            return "Nothing on it is meant to move, so being one solid piece is right."
        looser = round(gap + 0.1, 2)
        if looser > works3d.GAP_MAX + 1e-9:
            return (f"It already has the loosest gap I make ({gap:g} mm). A squashed first layer (elephant's foot) or too much "
                    "flow welds parts too: check those in your printer's app, and print the fit test to see which gap turns.")
        return (f"Twist each part firmly to crack it free, while it's still a little warm. If it won't go, the {gap:g} mm gap is too "
                f"tight for your printer: say “my printer's gap is {looser:g}” and the next ones will be looser, then “make it looser” on this one.")
    if went == "loose":
        if not works:
            return "Nothing on it moves; if a piece came off, a drop of superglue holds PLA."
        tighter = round(gap - 0.1, 2)
        if tighter < works3d.GAP_MIN - 1e-9:
            return f"It already has the tightest gap I make ({gap:g} mm)."
        return f"If parts fall out, the {gap:g} mm gap is more than your printer needs: say “my printer's gap is {tighter:g}” for the next ones."
    if went == "failed":
        return ("What fixes most failed prints: a clean bed (wash it with dish soap; a glue stick helps PLA stick), a slower first "
                "layer, and a brim for tall or narrow ones." + ("" if works or spec.get("flat") else
                                                                 " And supports on for the parts that stick out."))
    return "Nice." if went == "good" else ""
