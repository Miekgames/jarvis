"""3.0 (the owner's list 81): room memory and the lost-item finder.

While camera mode is on, the screen sends one small still every few seconds and the vision model lists what's in
it, with a box round each thing (services/camera_mode.py). With room memory switched on, a still is also kept now
and then -- every few minutes, or sooner when something new comes into view -- with that list, so "where are my
keys?" can be answered later: "Last seen at 3:12 PM, bottom left", with the picture and the keys marked on it.

  * **The pictures stay on this PC** (the owner's rule): in data/room, never sent anywhere, and shown only on the
    PC's own screen. From the phone the answer is in words.
  * **Off until the owner turns it on** ("turn on room memory", or the switch beside the camera ones in
    Settings > Privacy). "Remember where my keys are" keeps the still in view right now, once, even with it off.
  * **Kept for a week** (`keep_days`), then deleted; "forget my room" deletes them all at once.
  * It never asks about what it sees (2.5.1): it only answers.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..core.util import clock

logger = logging.getLogger("jarvis.room")

SETTING = "room_memory"                 # {"on": False, "every_min": 5, "keep_days": 7}
EVERY_MIN = 5                           # one still kept this often while camera mode is on ...
NEW_THING_S = 45                        # ... or this soon after something new came into view
KEEP_DAYS = 7
MOST = 600                              # never more pictures than this, whatever the days say
_NAME = re.compile(r"^\d{8}-\d{6}(?:-\d)?\.(?:jpg|png)$")

# What a thing may be called by the owner and by the vision model.
_SAME = [
    {"key", "keys", "keychain", "key ring", "keyring", "car key", "car keys", "house keys"},
    {"phone", "cell phone", "cellphone", "mobile phone", "smartphone", "iphone", "android phone"},
    {"wallet", "purse", "billfold"},
    {"glasses", "eyeglasses", "spectacles", "sunglasses", "reading glasses"},
    {"headphones", "headphone", "headset", "earbuds", "earbud", "airpods", "earphones"},
    {"remote", "remote control", "tv remote", "controller", "game controller", "gamepad"},
    {"mug", "cup", "coffee mug", "coffee cup"},
    {"water bottle", "bottle", "flask"},
    {"charger", "charging cable", "cable", "phone charger", "usb cable"},
    {"backpack", "bag", "rucksack", "book bag"},
    {"watch", "wristwatch", "smartwatch", "apple watch"},
    {"pen", "pencil", "marker"},
    {"notebook", "notepad", "journal"},
    {"laptop", "notebook computer", "macbook"},
    {"mouse", "computer mouse"},
    {"book", "books"},
]
_DROP = {"a", "an", "the", "my", "some", "black", "white", "grey", "gray", "red", "blue", "green", "small",
         "large", "big", "little", "silver", "gold", "brown", "pink", "purple", "yellow", "orange", "pair", "of"}


def _words(name: str) -> List[str]:
    words = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if w not in _DROP]
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words]


def _kinds(name: str) -> set:
    """Every name `name` goes by: itself (tidied) and the names it shares a group with."""
    plain = " ".join(_words(name))
    found = {plain} if plain else set()
    for group in _SAME:
        tidy = {" ".join(_words(g)) for g in group}
        if plain in tidy or (plain and plain.split()[-1] in tidy):
            found |= tidy
    return found


def matches(item: str, thing: str) -> bool:
    """Is `thing` (what the vision model saw) the owner's `item`? "keys" / "a set of keys", "phone" / "black
    smartphone", "glasses" / "sunglasses". A word on its own doesn't match inside another ("cup" isn't "cupboard")."""
    wanted, seen = _kinds(item), _kinds(thing)
    if not wanted or not seen:
        return False
    if wanted & seen:
        return True
    seen_words = set(" ".join(seen).split())
    return any(set(w.split()) <= seen_words for w in wanted)


def when(at: float, now: float) -> str:
    """ "at 3:12 PM today", "yesterday at 9:40 AM", "on Monday at 6 PM", "on 14 December at 8 AM"."""
    then, today = datetime.fromtimestamp(at), datetime.fromtimestamp(now)
    days = (today.date() - then.date()).days
    if days <= 0:
        if 0 <= now - at < 90:
            return "just now"
        return f"at {clock(then)} today"                 # (later than now only if the clock was changed)
    if days == 1:
        return f"yesterday at {clock(then)}"
    if days < 7:
        return f"on {then.strftime('%A')} at {clock(then)}"
    return f"on {then.day} {then.strftime('%B')} at {clock(then)}"


def _place(where: str) -> str:
    return f", {where}" if where else ""


class RoomMemory:
    def __init__(self, settings_store: Any, folder: Path, clock_s: Callable[[], float] = time.time):
        self.store = settings_store
        self.folder = Path(folder)
        self.now = clock_s
        self.latest: Optional[Dict[str, Any]] = None        # the last still looked at, in memory only
        self._kept_at = 0.0
        self._keys: set = set()
        self._index: Optional[List[Dict[str, Any]]] = None

    # -- settings ----------------------------------------------------------------------------------------------
    def config(self) -> Dict[str, Any]:
        data = self.store.get_cached(SETTING, {}) if self.store is not None else {}
        data = data if isinstance(data, dict) else {}
        return {"on": bool(data.get("on", False)), "every_min": int(data.get("every_min") or EVERY_MIN),
                "keep_days": int(data.get("keep_days") or KEEP_DAYS)}

    async def set_on(self, on: bool) -> Dict[str, Any]:
        await self.store.set(SETTING, {**self.config(), "on": bool(on)}, actor="room_memory")
        return self.status()

    def status(self) -> Dict[str, Any]:
        index = self._read()
        return {**self.config(), "pictures": len(index), "newest": index[-1]["at"] if index else None}

    # -- the index (data/room/index.json) ------------------------------------------------------------------------
    def _read(self) -> List[Dict[str, Any]]:
        if self._index is None:
            try:
                data = json.loads((self.folder / "index.json").read_text(encoding="utf-8"))
                self._index = [e for e in data if isinstance(e, dict) and _NAME.match(str(e.get("file", "")))]
            except (OSError, ValueError, TypeError):
                self._index = []
        return self._index

    def _write(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        fresh = self.folder / "index.json.new"
        fresh.write_text(json.dumps(self._read()), encoding="utf-8")
        os.replace(fresh, self.folder / "index.json")

    # -- keeping stills -----------------------------------------------------------------------------------------
    def seen(self, frame: bytes, things: List[Dict[str, Any]]) -> Optional[str]:
        """Called by camera mode with each still it looked at. Kept in memory as the latest; written to the PC only
        with room memory on, every few minutes or when something new is in view. Returns the file kept, if one was."""
        now = self.now()
        self.latest = {"frame": frame, "things": list(things or []), "at": now}
        settings = self.config()
        if not settings["on"] or not things:
            return None
        keys = {str(t.get("key") or t.get("name") or "").lower() for t in things} - {""}
        new_thing = bool(keys - self._keys) and now - self._kept_at >= NEW_THING_S
        due = now - self._kept_at >= settings["every_min"] * 60
        if not (due or new_thing):
            return None
        self._keys |= keys
        return self._keep(frame, things, now)

    def remember_now(self) -> Dict[str, Any]:
        """"Remember where my keys are": the still in view right now, kept once (even with room memory off)."""
        latest = self.latest
        if not latest or self.now() - latest["at"] > 30:
            return {"ok": False, "why": "camera"}
        if not latest["things"]:
            return {"ok": False, "why": "nothing"}
        name = self._keep(latest["frame"], latest["things"], latest["at"])
        return {"ok": bool(name), "file": name, "things": [t.get("name", "") for t in latest["things"]]}

    def _keep(self, frame: bytes, things: List[Dict[str, Any]], at: float) -> Optional[str]:
        kind = "png" if frame[:4] == b"\x89PNG" else "jpg"
        stamp = datetime.fromtimestamp(at).strftime("%Y%m%d-%H%M%S")
        name = f"{stamp}.{kind}"
        if (self.folder / name).exists():
            name = f"{stamp}-1.{kind}"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / name).write_bytes(frame)
            self._read().append({"file": name, "at": at, "things": [
                {"name": str(t.get("name", ""))[:60], "where": str(t.get("where", ""))[:40],
                 "box": list(t.get("box") or [])[:4], "rough": bool(t.get("rough", True))} for t in things[:8]]})
            self._kept_at = at
            self.trim()
            self._write()
            return name
        except OSError as exc:
            logger.warning("couldn't keep a room picture: %s", exc)
            return None

    def trim(self) -> int:
        """Pictures older than keep_days (and past the most kept) are deleted. How many went."""
        index = self._read()
        oldest = self.now() - self.config()["keep_days"] * 86400
        keep = [e for e in index if float(e.get("at") or 0) >= oldest][-MOST:]
        gone = [e for e in index if e not in keep]
        for entry in gone:
            try:
                (self.folder / entry["file"]).unlink()
            except OSError:
                pass
        self._index = keep
        return len(gone)

    def forget(self) -> int:
        """Every kept picture deleted, and the list with them."""
        count = len(self._read())
        for entry in self._read():
            try:
                (self.folder / entry["file"]).unlink()
            except OSError:
                pass
        self._index, self._keys, self._kept_at = [], set(), 0.0
        self.latest = None
        self._write()
        return count

    def picture(self, name: str) -> Optional[Path]:
        """The kept picture called `name`, if it's one of ours; nothing outside data/room is ever given out."""
        if not _NAME.match(name or "") or not any(e["file"] == name for e in self._read()):
            return None
        path = self.folder / name
        return path if path.is_file() else None

    # -- finding -----------------------------------------------------------------------------------------------
    def find(self, item: str, in_view: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Where `item` was last seen: in view now (camera mode on), else the newest kept picture with it."""
        now = self.now()
        for thing in in_view or []:
            if matches(item, thing.get("name", "")):
                return {"found": True, "now": True, "name": thing.get("name", ""), "where": thing.get("where", ""),
                        "box": thing.get("box") or [], "rough": bool(thing.get("rough", True))}
        for entry in reversed(self._read()):
            for thing in entry.get("things") or []:
                if matches(item, thing.get("name", "")):
                    return {"found": True, "now": False, "name": thing.get("name", ""),
                            "where": thing.get("where", ""), "box": thing.get("box") or [],
                            "rough": bool(thing.get("rough", True)), "file": entry["file"],
                            "at": entry["at"], "when": when(float(entry["at"]), now)}
        return {"found": False, "pictures": len(self._read())}

    def say(self, item: str, found: Dict[str, Any], camera_on: bool) -> str:
        if found.get("found") and found.get("now"):
            return f"Your {item} {'are' if item.endswith('s') else 'is'} right there{_place(found.get('where', ''))}. " \
                   f"I've marked {'them' if item.endswith('s') else 'it'} on the camera."
        if found.get("found"):
            return (f"I last saw your {item} {found['when']}{_place(found.get('where', ''))}"
                    f" (I saw “{found['name']}”).")
        days = self.config()["keep_days"]
        if not found.get("pictures"):
            if camera_on:
                return f"I haven't seen your {item}, and there's nothing in view like it now."
            return (f"I haven't seen your {item}: I only remember what camera mode shows me, with room memory on. "
                    "Turn camera mode on and look around the room, and I'll check.")
        return (f"I haven't seen your {item} in the room pictures from the last {days} days"
                + (", and it isn't in view now." if camera_on else "."))


__all__ = ["RoomMemory", "matches", "when", "SETTING", "KEEP_DAYS", "EVERY_MIN"]
