"""Widgets: optional cards on the main screen, round the core (2.4).

None are there until the owner asks for one, so a fresh JARVIS is the core, the clock and nothing else. Each is a
known kind -- a clock, the running timers, the weather -- or one of the owner's own pages (services/custom_pages.py),
which is how "make me a widget that counts my pushups today" works: the model only ever chooses from fixed,
checked parts, and no code it wrote runs.

The layout is a grid of 12 columns and rows of a fixed height. The middle four columns are the core's. What's kept is
where the owner put each card; a window too small for that shows it in the nearest free spot (frontend/src/lib/
widgets.ts) without changing what's kept. A phone has its own places (`small`), so arranging them there doesn't move
them on the computer. Removing a widget hides it: "bring back my pushup widget" has everything it had.

Titles and settings are encrypted in the database, like the pages. Every change is announced as "widgets.changed".
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ..core.events import bus
from ..core.util import new_id, now_iso
from . import last_action, mood

logger = logging.getLogger("jarvis.widgets")

COLUMNS, ROWS = 12, 8
CORE = (4, 8)                           # the core's columns: from the 5th up to and including the 8th
MOST_ROWS = 24                          # a very tall window has more rows than ROWS
MAX_W, MAX_H, MAX_CELLS = 6, 8, 32      # up to about a third of the screen
MOST = 24
MOST_HIDDEN = 60
SMALL_COLUMNS = 4                       # a phone's grid


@dataclass(frozen=True)
class Kind:
    label: str
    w: int
    h: int
    min_w: int
    min_h: int
    about: str
    words: str                          # other names people use for it
    many: bool = False                  # more than one makes sense


KINDS: Dict[str, Kind] = {
    "clock": Kind("Clock", 3, 2, 2, 1, "the time and date", "clock|time|date|digital clock"),
    "timers": Kind("Timers", 3, 2, 2, 1, "timers and stopwatches that are running", "timers?|stop\\s*watch(?:es)?|running timers"),
    "countdowns": Kind("Countdowns", 3, 2, 2, 1, "days until something", "count\\s*downs?|days (?:till|until|to)", many=True),
    "weather": Kind("Weather", 3, 2, 2, 1, "the weather now", "weather|temperature|forecast", many=True),
    "event": Kind("Next event", 3, 2, 2, 1, "what's next on your calendar",
                  "(?:next )?(?:event|appointment|meeting)s?|calendar|agenda|schedule|what's next"),
    "due": Kind("Due soon", 3, 3, 2, 2, "school work that's due, from your email",
                "due(?: soon| this week| dates?)?|(?:school ?|home ?|class ?)work(?: due)?|assignments?(?: due)?|deadlines?"),
    "music": Kind("Now playing", 3, 2, 3, 1, "what's on Spotify", "now playing|music|spotify|song|player"),
    "note": Kind("Note", 3, 3, 2, 2, "a note you can type in", "(?:sticky )?notes?|scratch\\s*pad|memo", many=True),
    "checklist": Kind("Checklist", 3, 4, 2, 2, "one of your checklists, to tick off", "check\\s*lists?|to\\s*-?\\s*do(?: list)?s?|list", many=True),
    "counter": Kind("Counter", 2, 2, 2, 2, "a number you tap to add to", "(?:tally )?counters?|tally", many=True),
    # 3.0 (90): the followed teams' live scores and next games (services/sports.py, /api/sports).
    "scores": Kind("Scores", 3, 3, 2, 2, "live scores and game times for your teams",
                   "(?:live\\s+)?(?:sports\\s+)?scores?|scoreboard|sports|my\\s+teams?(?:'?\\s*scores?)?|games?\\s+scores?"),
    "plugs": Kind("Smart plugs", 3, 3, 2, 2, "your smart plugs, each with a switch",
                  "(?:smart\\s+)?plugs?|plug\\s+switch(?:es)?|outlets?|smart\\s+outlets?"),
    "stats": Kind("This PC", 3, 2, 2, 1, "how busy the processor and memory are",
                  "(?:system|pc|computer) ?(?:stats|status|monitor|usage)?|cpu|ram|memory|processor|stats"),
    # Only at Christmas (SEASONS below): Google's Santa Tracker, in a frame (frontend/src/components/Widgets/kinds/Santa.tsx).
    "santa": Kind("Santa tracker", 4, 6, 3, 3, "Google's Santa Tracker, at Christmas only",
                  "(?:google'?s?\\s+)?santa(?:'?s)?(?:\\s+claus)?(?:\\s+(?:tracker|tracking|map|village))?"
                  "|track(?:ing)?\\s+santa|where(?:'?s|\\s+is)\\s+santa(?:\\s+(?:right\\s+)?now)?|norad(?:\\s+santa)?(?:\\s+tracker)?"),
    "page": Kind("Your page", 3, 4, 2, 2, "one of your own pages", "pages?|tracker", many=True),
}
# Kinds drawn from one of the owner's pages.
PAGED = ("counter", "page")


# Kinds there only part of the year. Out of it one can't be added or brought back, and one on the screen comes off
# (kept, so it's back where it was next year). The owner, 2026-12-23: "a widget exclusive to christmas where it shows
# me googles santa tracker".
def _christmas() -> bool:
    from . import christmas

    return christmas.in_season()


SEASONS: Dict[str, Callable[[], bool]] = {"santa": _christmas}
OUT_OF_SEASON = {"santa": "The Santa tracker is only at Christmas, from 1 December to 6 January."}


def in_season(kind: str) -> bool:
    return kind not in SEASONS or SEASONS[kind]()


def offered() -> Dict[str, Kind]:
    """The kinds there are today: the Santa tracker only at Christmas."""
    return {name: kind for name, kind in KINDS.items() if in_season(name)}


class WidgetError(ValueError):
    pass


# ----------------------------------------------------------------------
# the grid (the page has the same rules in lib/widgets.ts)
# ----------------------------------------------------------------------
def fits(kind: str, w: Any, h: Any) -> Tuple[int, int]:
    """A size this kind can be: at least its smallest, at most about a third of the screen."""
    k = KINDS[kind]
    w = max(k.min_w, min(MAX_W, int(w)))
    h = max(k.min_h, min(MAX_H, int(h)))
    while w * h > MAX_CELLS:
        h -= 1
    return w, max(h, k.min_h)


def overlap(a: Dict[str, int], b: Dict[str, int]) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def on_core(x: int, w: int) -> bool:
    return x < CORE[1] and x + w > CORE[0]


def free_spot(taken: Iterable[Dict[str, int]], w: int, h: int, near: Optional[Tuple[float, float]] = None,
              rows: int = ROWS) -> Optional[Tuple[int, int]]:
    """The first free place down the right side then the left, or the one nearest `near` (x, y of its corner)."""
    taken = list(taken)
    spots = [(x, y) for x in range(COLUMNS - w + 1) for y in range(rows - h + 1)
             if not on_core(x, w) and not any(overlap({"x": x, "y": y, "w": w, "h": h}, t) for t in taken)]
    if not spots:
        return None
    if near is not None:
        return min(spots, key=lambda s: ((s[0] - near[0]) ** 2 + (s[1] - near[1]) ** 2, s[1], s[0]))
    outer = [s for s in spots if s[0] in (0, COLUMNS - w)] or spots
    return min(outer, key=lambda s: (s[0] < CORE[0], s[1], -s[0]))


def where_words(x: int, y: int, w: int, h: int, rows: int = ROWS) -> str:
    """"on the left, near the top" for a place on the grid."""
    side = "on the left" if x + w <= CORE[0] else "on the right" if x >= CORE[1] else "in the middle"
    middle = y + h / 2
    return side + (", near the top" if middle <= rows / 3 else ", near the bottom" if middle >= rows * 2 / 3 else "")


def corner(where: str, w: int, h: int, x: int = -1, y: int = -1, rows: int = ROWS) -> Optional[Tuple[float, float]]:
    """The place "top left" or "right" means, for a card of this size (keeping the other direction as it is)."""
    words = set(re.findall(r"[a-z]+", (where or "").lower()))
    to_x = 0 if "left" in words else COLUMNS - w if "right" in words else None
    to_y = 0 if words & {"top", "up", "upper"} else rows - h if words & {"bottom", "down", "lower"} else None
    if to_x is None and to_y is None:
        return None
    return (to_x if to_x is not None else (x if x >= 0 else COLUMNS - w), to_y if to_y is not None else (y if y >= 0 else 0))


# ----------------------------------------------------------------------
def _plain(words: str) -> str:
    text = re.sub(r"\b(?:my|the|a|an|widgets?|cards?|one|that|this|please)\b", " ", (words or "").lower().replace("’", "'"))
    return " ".join(re.sub(r"[^\w\s']", " ", text).split())


def kind_of(words: str) -> Optional[str]:
    """Which built-in kind these words name: "weather", "my timers", "system stats"."""
    wanted = _plain(words)
    if not wanted:
        return None
    for name, kind in KINDS.items():
        if name != "page" and re.fullmatch(kind.words, wanted, re.I):
            return name
    return None


class Widgets:
    def __init__(self, db: Any):
        self.db = db
        self.rows = ROWS                  # how many rows the computer's screen has room for (it says so itself)

    def screen(self, rows: int) -> None:
        self.rows = max(4, min(MOST_ROWS, int(rows)))

    def where(self, widget: Dict[str, Any]) -> str:
        return where_words(widget["x"], widget["y"], widget["w"], widget["h"], self.rows)

    # -- reading -------------------------------------------------------
    @staticmethod
    def _out(row: Dict[str, Any]) -> Dict[str, Any]:
        try:
            settings = json.loads(row["settings"] or "{}")
        except ValueError:
            settings = {}
        kind = KINDS[row["kind"]]
        small = settings.pop("small", None)
        return {"id": row["id"], "kind": row["kind"], "title": row["title"] or kind.label, "named": bool(row["title"]),
                "settings": settings, "x": row["x"], "y": row["y"], "w": row["w"], "h": row["h"],
                "min_w": kind.min_w, "min_h": kind.min_h, "small": small if isinstance(small, dict) else None,
                "hidden": bool(row["hidden"])}

    async def all(self, hidden: bool = False) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM widgets WHERE hidden = ? ORDER BY created_at, id", (1 if hidden else 0,))
        over = {r["id"] for r in rows if r["kind"] in KINDS and not in_season(r["kind"])}
        if not hidden:
            for widget_id in over:                               # Christmas is over: the Santa tracker comes off
                await self._save(widget_id, hidden=1)
        return [self._out(r) for r in rows if r["kind"] in KINDS and r["id"] not in over]

    async def get(self, widget_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM widgets WHERE id = ?", (widget_id,))
        if row is None or row["kind"] not in KINDS:
            raise KeyError("There's no such widget.")
        return self._out(row)

    async def find(self, words: str, hidden: bool = False) -> Optional[Dict[str, Any]]:
        """The widget these words name: by its own name, else by its kind ("the clock")."""
        wanted, best, score = _plain(words), None, 0.0
        if not wanted:
            return None
        kind = kind_of(wanted)
        for widget in (await self.all(hidden))[::-1]:             # of two alike, the newest
            name = _plain(widget["title"])
            ratio = (1.0 if name == wanted else 0.95 if widget["kind"] == kind and not widget["named"]
                     else 0.9 if wanted in name.split() or name in wanted.split() or wanted in name
                     else 0.85 if widget["kind"] == kind else SequenceMatcher(None, name, wanted).ratio())
            if ratio > score:
                best, score = widget, ratio
        return best if best is not None and score >= 0.75 else None

    # -- changing ------------------------------------------------------
    async def _save(self, widget_id: str, **columns: Any) -> None:
        columns["updated_at"] = now_iso()
        names = list(columns)
        await self.db.execute(f"UPDATE widgets SET {', '.join(n + ' = ?' for n in names)} WHERE id = ?",
                              tuple(columns[n] for n in names) + (widget_id,))

    def _changed(self, **data: Any) -> None:
        bus.publish("widgets.changed", data, source="widgets")

    async def add(self, kind: str, title: str = "", settings: Optional[Dict[str, Any]] = None, where: str = "",
                  w: Optional[int] = None, h: Optional[int] = None) -> Dict[str, Any]:
        if kind not in KINDS:
            raise WidgetError(f"There's no “{kind}” widget. There's " + ", ".join(k.label.lower() for k in offered().values()) + ".")
        if not in_season(kind):
            raise WidgetError(OUT_OF_SEASON[kind])
        shown = await self.all()
        if not KINDS[kind].many and any(s["kind"] == kind for s in shown):
            raise WidgetError(f"The {KINDS[kind].label.lower()} widget is already on your screen.")
        if len(shown) >= MOST:
            raise WidgetError(f"There are {MOST} widgets already; remove one first.")
        w, h = fits(kind, w or KINDS[kind].w, h or KINDS[kind].h)
        spot = free_spot(shown, w, h, corner(where, w, h, rows=self.rows), self.rows)
        if spot is None:                                         # no room at that size: the smallest it can be
            w, h = KINDS[kind].min_w, KINDS[kind].min_h
            spot = free_spot(shown, w, h, corner(where, w, h, rows=self.rows), self.rows)
        if spot is None:
            raise WidgetError("There's no room left for another widget. Remove one or make one smaller first.")
        widget_id, now = new_id("wdg"), now_iso()
        await self.db.execute("INSERT INTO widgets (id, kind, title, settings, x, y, w, h, hidden, created_at, updated_at)"
                              " VALUES (?,?,?,?,?,?,?,?,0,?,?)",
                              (widget_id, kind, " ".join((title or "").split())[:60], json.dumps(settings or {}),
                               spot[0], spot[1], w, h, now, now))
        self._changed(id=widget_id, added=True)
        return await self.get(widget_id)

    async def settle(self, widget_id: str, x: int, y: int, w: int, h: int, small: bool = False) -> Dict[str, Any]:
        """Put one widget somewhere (dragged, resized or asked for): what was there makes room for it."""
        widget = await self.get(widget_id)
        w, h = fits(widget["kind"], w, h)
        if small:
            await self._place_small(widget_id, {"x": x, "y": y, "w": w, "h": h})
            self._changed(id=widget_id)
            return await self.get(widget_id)
        x = max(0, min(COLUMNS - w, int(x)))
        y = max(0, min(MOST_ROWS - h, int(y)))
        await self._save(widget_id, x=x, y=y, w=w, h=h)
        mine = {"x": x, "y": y, "w": w, "h": h}
        settled = [mine]
        for other in await self.all():
            if other["id"] == widget_id:
                continue
            if any(overlap(other, s) for s in settled):
                spot = free_spot(settled + [o for o in await self.all() if o["id"] not in (widget_id, other["id"])],
                                 other["w"], other["h"], (other["x"], other["y"]), max(self.rows, y + h))
                if spot is not None:
                    await self._save(other["id"], x=spot[0], y=spot[1])
                    other = {**other, "x": spot[0], "y": spot[1]}
            settled.append(other)
        self._changed(id=widget_id)
        return await self.get(widget_id)

    async def _place_small(self, widget_id: str, place: Dict[str, Any]) -> None:
        row = await self.db.fetch_one("SELECT settings FROM widgets WHERE id = ?", (widget_id,))
        settings = json.loads((row or {}).get("settings") or "{}")
        w = max(1, min(SMALL_COLUMNS, int(place["w"])))
        settings["small"] = {"x": max(0, min(SMALL_COLUMNS - w, int(place["x"]))), "y": max(0, min(MOST_ROWS, int(place["y"]))),
                             "w": w, "h": max(1, min(MAX_H, int(place["h"])))}
        await self._save(widget_id, settings=json.dumps(settings))

    async def arrange(self, places: List[Dict[str, Any]], small: bool = False) -> None:
        """Several at once, as a screen has them after a drag."""
        known = {w["id"]: w for w in await self.all()}
        for place in places[:MOST]:
            widget = known.get(str(place.get("id")))
            if widget is None:
                continue
            if small:
                await self._place_small(widget["id"], place)
                continue
            w, h = fits(widget["kind"], place["w"], place["h"])
            await self._save(widget["id"], w=w, h=h, x=max(0, min(COLUMNS - w, int(place["x"]))),
                             y=max(0, min(MOST_ROWS - h, int(place["y"]))))
        self._changed()

    async def update(self, widget_id: str, title: Optional[str] = None, settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM widgets WHERE id = ?", (widget_id,))
        if row is None:
            raise KeyError("There's no such widget.")
        columns: Dict[str, Any] = {}
        if title is not None:
            columns["title"] = " ".join(title.split())[:60]
        if settings is not None:
            merged = {**json.loads(row["settings"] or "{}"), **settings}
            text = json.dumps({k: v for k, v in merged.items() if v is not None})
            if len(text) > 12000:
                raise WidgetError("That's too much for a widget; a document or a page holds more.")
            columns["settings"] = text
        if columns:
            await self._save(widget_id, **columns)
            self._changed(id=widget_id)
        return await self.get(widget_id)

    async def remove(self, widget_id: str) -> Dict[str, Any]:
        """Off the screen. It keeps everything, so it can come back."""
        widget = await self.get(widget_id)
        await self._save(widget_id, hidden=1)
        # Long-gone ones are let go of, except those a saved set still needs.
        kept = {p["id"] for preset in await self.presets() for p in preset["layout"]}
        for old in await self.db.fetch_all("SELECT id FROM widgets WHERE hidden = 1 ORDER BY updated_at DESC, id LIMIT -1 OFFSET ?",
                                           (MOST_HIDDEN,)):
            if old["id"] not in kept:
                await self.db.execute("DELETE FROM widgets WHERE id = ?", (old["id"],))
        self._changed(id=widget_id, removed=True)
        return widget

    async def bring_back(self, widget_id: str) -> Dict[str, Any]:
        widget = await self.get(widget_id)
        if not in_season(widget["kind"]):
            raise WidgetError(OUT_OF_SEASON[widget["kind"]])
        if not widget["hidden"]:
            return widget
        shown = await self.all()
        if not KINDS[widget["kind"]].many and any(s["kind"] == widget["kind"] for s in shown):
            raise WidgetError(f"The {KINDS[widget['kind']].label.lower()} widget is already on your screen.")
        if len(shown) >= MOST:
            raise WidgetError(f"There are {MOST} widgets already; remove one first.")
        place = {k: widget[k] for k in ("x", "y", "w", "h")}
        if any(overlap(place, s) for s in shown):                # its old spot is taken: the nearest free one
            spot = free_spot(shown, widget["w"], widget["h"], (widget["x"], widget["y"]), self.rows)
            if spot is None:
                place["w"], place["h"] = KINDS[widget["kind"]].min_w, KINDS[widget["kind"]].min_h
                spot = free_spot(shown, place["w"], place["h"], (widget["x"], widget["y"]), self.rows)
            if spot is None:
                raise WidgetError("There's no room left for it. Remove a widget or make one smaller first.")
            place["x"], place["y"] = spot
        await self._save(widget_id, hidden=0, **place)
        self._changed(id=widget_id, added=True)
        return await self.get(widget_id)

    async def reset(self) -> List[Dict[str, Any]]:
        """Every widget off the screen (they're kept, like a single one)."""
        gone = await self.all()
        if gone:
            await self.db.execute("UPDATE widgets SET hidden = 1, updated_at = ? WHERE hidden = 0", (now_iso(),))
            self._changed(reset=True)
        return gone

    # -- presets -------------------------------------------------------
    async def presets(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM widget_presets ORDER BY name")
        out = []
        for row in rows:
            try:
                layout = json.loads(row["layout"] or "[]")
            except ValueError:
                layout = []
            out.append({"name": row["name"], "widgets": len(layout), "moods": [m for m in (row["moods"] or "").split(",") if m],
                        "layout": layout})
        return out

    async def preset(self, words: str) -> Optional[Dict[str, Any]]:
        wanted = preset_name(words).lower()
        found = await self.presets()
        return next((p for p in found if p["name"].lower() == wanted), None) or next(
            (p for p in found if wanted and SequenceMatcher(None, p["name"].lower(), wanted).ratio() >= 0.8), None)

    async def save_preset(self, words: str, moods: Optional[List[str]] = None) -> Dict[str, Any]:
        name = preset_name(words)
        if not name:
            raise WidgetError("What should this set of widgets be called?")
        there = await self.preset(name)
        layout = [{"id": w["id"], "x": w["x"], "y": w["y"], "w": w["w"], "h": w["h"]} for w in await self.all()]
        if not layout:
            raise WidgetError("There are no widgets on the screen to save yet.")
        if there is None and len(await self.presets()) >= 12:
            raise WidgetError("There are 12 sets of widgets already; delete one first.")
        keep = moods if moods is not None else (there or {}).get("moods") or []
        await self._own_moods(keep, there["name"] if there else name)
        await self.db.execute("INSERT OR REPLACE INTO widget_presets (name, layout, moods, updated_at) VALUES (?,?,?,?)",
                              (there["name"] if there else name, json.dumps(layout), ",".join(keep), now_iso()))
        self._changed(preset=name)
        return await self.preset(name)

    async def _own_moods(self, moods: List[str], name: str) -> None:
        """A time of day has one set of widgets: giving it to this one takes it from another."""
        for other in await self.presets():
            left = [m for m in other["moods"] if m not in moods]
            if other["name"] != name and left != other["moods"]:
                await self.db.execute("UPDATE widget_presets SET moods = ? WHERE name = ?", (",".join(left), other["name"]))

    async def preset_moods(self, name: str, moods: List[str]) -> Dict[str, Any]:
        found = await self.preset(name)
        if found is None:
            raise KeyError(f"There's no set of widgets called “{preset_name(name)}”.")
        await self._own_moods(moods, found["name"])
        await self.db.execute("UPDATE widget_presets SET moods = ?, updated_at = ? WHERE name = ?",
                              (",".join(moods), now_iso(), found["name"]))
        self._changed(preset=found["name"])
        return await self.preset(found["name"])

    async def use_preset(self, words: str) -> Dict[str, Any]:
        """Show exactly the widgets in a set, where they were. The ones that go are kept, hidden."""
        found = await self.preset(words)
        if found is None:
            raise KeyError(f"There's no set of widgets called “{preset_name(words)}”.")
        shown = await self.show_exactly(found["layout"], preset=found["name"], used=True)
        return {"name": found["name"], "shown": shown}

    async def show_exactly(self, layout: List[Dict[str, Any]], **said: Any) -> int:
        """These widgets in these places and no others. How many of them there still are."""
        known = {w["id"] for w in await self.all() + await self.all(hidden=True)}
        now, shown = now_iso(), 0
        operations: List[Tuple[str, tuple]] = [("UPDATE widgets SET hidden = 1 WHERE hidden = 0", ())]
        for place in layout:
            if place.get("id") not in known:
                continue                                         # removed for good since
            operations.append(("UPDATE widgets SET hidden = 0, x = ?, y = ?, w = ?, h = ?, updated_at = ? WHERE id = ?",
                               (place["x"], place["y"], place["w"], place["h"], now, place["id"])))
            shown += 1
        await self.db.transaction(operations)
        self._changed(**said)
        return shown

    async def follow_mood(self, mood: Optional[str]) -> Optional[str]:
        """When the time of day changes, the set the owner gave that time comes up. The name of it, or None.

        Only on a change (it's remembered over a restart), so a set picked by hand in the evening stays all evening.
        """
        if mood is None:
            return None
        before = await self.db.fetch_value("SELECT value FROM saved_state WHERE key = ?", (_MOOD_SEEN,), default="")
        if before == mood:
            return None
        await self.db.execute("INSERT OR REPLACE INTO saved_state (key, value, updated_at) VALUES (?,?,?)", (_MOOD_SEEN, mood, now_iso()))
        mine = next((p for p in await self.presets() if mood in p["moods"]), None) if before else None
        if mine is None:
            return None
        was = await self.all()
        await self.use_preset(mine["name"])

        async def undo() -> str:
            await self.show_exactly(was)
            return ""
        last_action.note(last_action.Action("widget_preset", f"Switched to the {mine['name']} widgets", undo=undo))
        return mine["name"]

    async def delete_preset(self, words: str) -> Dict[str, Any]:
        found = await self.preset(words)
        if found is None:
            raise KeyError(f"There's no set of widgets called “{preset_name(words)}”.")
        await self.db.execute("DELETE FROM widget_presets WHERE name = ?", (found["name"],))
        self._changed(preset=found["name"])
        return found


_MOOD_SEEN = "widgets_mood"
MOOD_EVERY_S = 30


async def mood_loop(shelf: Widgets, settings_store: Any) -> None:
    """Keeps an eye on the time of day (services/mood.py) for the sets that come up by themselves."""
    while True:
        await asyncio.sleep(MOOD_EVERY_S)
        try:
            await shelf.follow_mood(mood.current(settings_store.get_cached(mood.SETTING, mood.DEFAULT)))
        except Exception:
            logger.exception("switching widgets with the time of day failed")


def preset_name(words: str) -> str:
    """"my school day widgets" -> "School day"."""
    text = " ".join(re.sub(r"\b(?:my|the|widgets?|sets?|presets?|layouts?|called|named)\b", " ", words or "", flags=re.I).split())
    text = text.strip(" .,!?“”\"'")[:40]
    return text[:1].upper() + text[1:]
