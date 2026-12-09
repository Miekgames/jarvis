"""Saved places for directions (2.0.2): "save home as 12 High Street, Leeds", then "directions home".

Directions never sends what JARVIS remembers about the owner to the map servers
(services/directions.py), so on its own "home" is refused. A saved place is different: the owner
typed the address for exactly this, so "directions home" looks it up on OpenStreetMap as if they'd
typed it again -- that address, and nothing else JARVIS knows. Kept encrypted on disk like their
notes; at most MAX_PLACES.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..core.events import bus
from ..security.vault import protect, reveal

KEY = "directions_places"
MAX_PLACES = 30
NAME_MAX = 40
ADDRESS_MAX = 200

# The ways of saying the same two places.
_SAME = {
    "home": {"home", "my home", "my house", "my place", "the house", "our house", "our place", "my flat",
             "my apartment"},
    "work": {"work", "my work", "the office", "my office", "my job", "my workplace", "the workplace"},
}


class PlaceError(Exception):
    """Something the owner should be told plainly."""


def place_key(name: str) -> str:
    """'My House' -> 'home', 'the office' -> 'work', 'the gym' -> 'gym'."""
    said = " ".join((name or "").lower().replace("’", "'").split()).strip(" .,!?:;\"'")
    for key, words in _SAME.items():
        if said in words:
            return key
    return re.sub(r"^(?:my|the|our)\s+", "", said)[:NAME_MAX].strip()


class SavedPlaces:
    def __init__(self, store):
        self.store = store

    async def all(self) -> Dict[str, str]:
        raw = await self.store.get(KEY, {}) or {}
        return {name: reveal(address) for name, address in raw.items() if isinstance(address, str)}

    async def listed(self) -> List[Dict[str, str]]:
        return [{"name": name, "address": address} for name, address in sorted((await self.all()).items())]

    async def _put(self, places: Dict[str, str]) -> None:
        await self.store.set(KEY, {name: protect(address) for name, address in places.items()}, actor="user")
        bus.publish("directions.places", {"count": len(places)}, source="directions")

    async def save(self, name: str, address: str) -> Tuple[str, str]:
        key = place_key(name)
        address = " ".join((address or "").split()).strip(" .,;:\"'“”")
        if not key or len(key) < 2:
            raise PlaceError("Say what to call it, e.g. “save home as 12 High Street, Leeds”.")
        if key in ("here", "gps", "me", "my location"):
            raise PlaceError("“Here” is always this device's GPS, so it can't be saved as a place.")
        if len(address) < 3 or not re.search(r"[A-Za-z0-9]", address):
            raise PlaceError(f"Say the address for {key}, e.g. “save {key} as 12 High Street, Leeds”.")
        if len(address) > ADDRESS_MAX:
            raise PlaceError(f"That address is too long (at most {ADDRESS_MAX} characters).")
        places = await self.all()
        if key not in places and len(places) >= MAX_PLACES:
            raise PlaceError(f"There are {MAX_PLACES} saved places already. Forget one first.")
        places[key] = address
        await self._put(places)
        return key, address

    async def forget(self, name: str) -> Tuple[str, str]:
        key = place_key(name)
        places = await self.all()
        if key not in places:
            raise PlaceError(f"There's no saved place called “{key or name}”."
                             + (f" Saved: {', '.join(sorted(places))}." if places else ""))
        address = places.pop(key)
        await self._put(places)
        return key, address

    async def lookup(self, text: str) -> Optional[Tuple[str, str]]:
        """(name, address) when `text` is a saved place's name, else None."""
        key = place_key(text)
        if not key:
            return None
        address = (await self.all()).get(key)
        return (key, address) if address else None
