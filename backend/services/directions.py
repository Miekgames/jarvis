"""Driving directions on OpenStreetMap, for the phone's live navigation.

The owner chose the public OpenStreetMap servers (2026-12-04): no account and
no key. Places come from Nominatim, routes from the FOSSGIS OSRM car server,
and the phone draws OpenStreetMap tiles itself. Each server's usage policy is
kept here:

- A User-Agent naming the app and nothing else: no name, no email, no account.
- At most one request a second to each server, from this one PC (all screens
  share it), and repeated questions answered from a small in-memory cache.
- Places are searched only when asked, never while typing (Nominatim forbids
  autocomplete), and only one at a time.
- Attribution goes with every map: see ATTRIBUTION.
- Each server can be switched off without an update: set JARVIS_NOMINATIM_URL,
  JARVIS_OSRM_URL or JARVIS_TILE_URL to "off" (or to another server) in .env.

What leaves the PC: the place names asked for, a rough area box (about 100 km
across, to two decimals) to find the right "Tesco", and the start and end
points of a route -- a route can't be worked out without them. Nothing that
names the owner. Nothing about a route is written to disk, and nothing here
logs a place or a position: errors are logged by status code only.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.directions")

USER_AGENT = "JARVIS-directions/2.0"


def _server(name: str, default: str) -> str:
    """A server's base address; "" when switched off in .env."""
    value = (os.environ.get(name) or default).strip()
    return "" if value.lower() in ("off", "none", "disabled", "0", "false") else value.rstrip("/")


NOMINATIM_URL = _server("JARVIS_NOMINATIM_URL", "https://nominatim.openstreetmap.org")
ROUTER_URL = _server("JARVIS_OSRM_URL", "https://routing.openstreetmap.de/routed-car")
TILE_URL = (os.environ.get("JARVIS_TILE_URL") or "https://tile.openstreetmap.org/{z}/{x}/{y}.png").strip()
if TILE_URL.lower() in ("off", "none", "disabled", "0", "false"):
    TILE_URL = ""

ATTRIBUTION = (
    '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> '
    'contributors · routes by <a href="https://routing.openstreetmap.de/about.html" target="_blank" '
    'rel="noopener">FOSSGIS OSRM</a> · <a href="https://www.openstreetmap.org/fixthemap" target="_blank" '
    'rel="noopener">Report a map issue</a>'
)

# "From here": the phone's own GPS, not a place to look up.
HERE_WORDS = {
    "here", "from here", "my location", "from my location", "my current location", "from my current location",
    "current location", "from current location", "where i am", "from where i am", "where i am now",
    "from where i am now", "my position", "my current position", "gps", "my gps", "use gps", "use my gps",
    "use my location", "me", "this phone", "my phone", "this device", "here please", "right here",
    "from right here", "where i'm standing", "from where i'm standing",
}


# Places only the owner's memory could pin down. JARVIS never sends what it
# remembers about them to the map servers, so these are asked for in words.
_PERSONAL = {"home", "my home", "my house", "my place", "our house", "our place", "the house", "work", "my work",
             "the office", "my office", "my job", "my workplace", "my school", "school", "my parents",
             "my parents' house", "my mum's", "my mom's", "my dad's", "my mom's house", "my mum's house",
             "my dad's house", "my gym", "the gym", "my girlfriend's", "my boyfriend's", "my friend's house"}


def personal_place(place: str) -> bool:
    said = " ".join((place or "").lower().replace("’", "'").split()).strip(" .!?")
    return said in _PERSONAL


class DirectionsError(Exception):
    """Something the owner should be told plainly."""


class _NoPlacesInLogs(logging.Filter):
    """httpx logs every request's full address at INFO. JARVIS keeps httpx at
    WARNING (core/logs.py), but a route's address holds both ends of the trip,
    so these requests are dropped from its log whatever the level."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:
            return True
        return not any(host and host in text for host in _hosts())


def _hosts() -> List[str]:
    from urllib.parse import urlsplit

    return [urlsplit(url).netloc for url in (NOMINATIM_URL, ROUTER_URL) if url]


logging.getLogger("httpx").addFilter(_NoPlacesInLogs())


# ---------------------------------------------------------------------------
# Small pieces
# ---------------------------------------------------------------------------
class _Pace:
    """At most one request per `gap` seconds to one server, however many callers."""

    def __init__(self, gap: float):
        self.gap = gap
        self._lock: Optional[asyncio.Lock] = None      # made inside the running loop (Python 3.9)
        self._last = 0.0

    async def __aenter__(self):
        if self._lock is None:
            self._lock = asyncio.Lock()
        await self._lock.acquire()
        try:
            wait = self._last + self.gap - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
        except BaseException:
            self._lock.release()
            raise
        return self

    async def __aexit__(self, *exc):
        self._last = time.monotonic()
        self._lock.release()
        return False


class _Cache:
    """A small time-limited cache in memory. Never written anywhere."""

    def __init__(self, size: int, seconds: float):
        self.size, self.seconds = size, seconds
        self._items: "OrderedDict[Any, Tuple[float, Any]]" = OrderedDict()

    def get(self, key: Any) -> Any:
        found = self._items.get(key)
        if found is None:
            return None
        at, value = found
        if time.monotonic() - at > self.seconds:
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return value

    def put(self, key: Any, value: Any) -> None:
        self._items[key] = (time.monotonic(), value)
        self._items.move_to_end(key)
        while len(self._items) > self.size:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()


def is_here(words: str) -> bool:
    said = " ".join(re.sub(r"[^a-z' ]", " ", (words or "").lower().replace("’", "'")).split())
    return said in HERE_WORDS


def point_of(value: Any) -> Optional[Tuple[float, float]]:
    """(lat, lon) from {"lat", "lon"}, or None when it isn't a real position."""
    if not isinstance(value, dict):
        return None
    try:
        lat, lon = float(value.get("lat")), float(value.get("lon"))
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def describe_distance(metres: float) -> str:
    """'12.4 km (7.7 miles)' -- both, since nothing says which the owner uses."""
    miles = metres / 1609.344
    if metres < 1000:
        metric = f"{int(round(metres / 10.0) * 10)} m"
    else:
        metric = f"{metres / 1000:.1f} km"
    imperial = f"{miles:.1f} miles" if miles >= 0.1 else f"{int(round(metres * 1.09361 / 10) * 10)} yards"
    return f"{metric} ({imperial})"


def describe_duration(seconds: float) -> str:
    minutes = max(1, int(round(seconds / 60.0)))
    if minutes < 60:
        return f"about {minutes} minute{'s' if minutes != 1 else ''}"
    hours, rest = divmod(minutes, 60)
    text = f"about {hours} hour{'s' if hours != 1 else ''}"
    return text + (f" {rest} minute{'s' if rest != 1 else ''}" if rest else "")


_COMPASS = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]
_ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"]


def _road(step: Dict[str, Any]) -> str:
    name, ref = (step.get("name") or "").strip(), (step.get("ref") or "").strip()
    if name and ref and ref not in name:
        return f"{name} ({ref})"
    return name or ref


def instruction(step: Dict[str, Any]) -> str:
    """One OSRM step in plain English: 'Turn left onto Main Street'."""
    maneuver = step.get("maneuver") or {}
    kind = maneuver.get("type") or "turn"
    modifier = (maneuver.get("modifier") or "").strip()
    road = _road(step)
    onto = f" onto {road}" if road else ""
    toward = ""
    destinations = (step.get("destinations") or "").strip()
    if destinations:
        toward = " towards " + destinations.split(":")[-1].split(",")[0].strip()

    if kind == "depart":
        bearing = maneuver.get("bearing_after")
        heading = _COMPASS[int(((float(bearing) + 22.5) % 360) // 45)] if isinstance(bearing, (int, float)) else ""
        return ("Head " + heading if heading else "Start") + (f" on {road}" if road else "")
    if kind == "arrive":
        side = f", on the {modifier}" if modifier in ("left", "right") else ""
        return f"You have arrived{side}"
    if kind in ("roundabout", "rotary"):
        exit_no = maneuver.get("exit")
        which = _ORDINALS[exit_no - 1] if isinstance(exit_no, int) and 1 <= exit_no <= len(_ORDINALS) else ""
        name = (step.get("rotary_name") or "").strip() if kind == "rotary" else ""
        place = f"At {name}" if name else "At the roundabout"
        return f"{place}, take the {which} exit{onto}" if which else f"{place}, take the exit{onto}"
    if kind == "roundabout turn":
        return f"At the roundabout, turn {modifier}{onto}" if modifier else f"At the roundabout, continue{onto}"
    if kind in ("exit roundabout", "exit rotary"):
        return f"Exit the roundabout{onto}"
    if modifier == "uturn":
        return f"Make a U-turn{onto}"
    if kind == "new name" or kind == "notification":
        return f"Continue{onto}" if road else "Continue"
    if kind == "continue":
        if modifier in ("", "straight"):
            return f"Continue straight{onto}"
        return f"Continue {modifier}{onto}"
    if kind == "merge":
        return f"Merge {modifier}{onto}".replace("  ", " ") if modifier else f"Merge{onto}"
    if kind == "on ramp":
        side = f" on the {modifier.replace('slight ', '').replace('sharp ', '')}" if modifier and modifier != "straight" else ""
        return f"Take the ramp{side}{onto}{toward}"
    if kind == "off ramp":
        side = f" on the {modifier.replace('slight ', '').replace('sharp ', '')}" if modifier and modifier != "straight" else ""
        return f"Take the exit{side}{onto}{toward}"
    if kind == "fork":
        side = modifier.replace("slight ", "").replace("sharp ", "") or "straight"
        return f"Keep {side} at the fork{onto}{toward}"
    if kind == "end of road":
        return f"At the end of the road, turn {modifier}{onto}" if modifier else f"At the end of the road, turn{onto}"
    if kind == "use lane":
        return f"Use the lane to go {modifier or 'straight'}{onto}"
    # turn, and anything newer than this list
    if modifier in ("", "straight"):
        return f"Go straight{onto}"
    return f"Turn {modifier}{onto}"


# ---------------------------------------------------------------------------
# The service
# ---------------------------------------------------------------------------
class DirectionsService:
    """Place search, driving routes, and the "where from?" a chat request waits on."""

    PENDING_SECONDS = 600

    def __init__(self, transport: Any = None):
        self._transport = transport
        self._client = None
        self._nominatim_pace = _Pace(1.05)
        self._router_pace = _Pace(1.05)
        self._places = _Cache(256, 7 * 24 * 3600)
        self._routes = _Cache(64, 300)
        self._pending: Dict[str, Tuple[float, str]] = {}
        self.saved = None          # services/saved_places.SavedPlaces: "home" as the owner typed it

    def _http(self):
        if self._client is None:
            import httpx

            options: Dict[str, Any] = {"timeout": 20.0, "headers": {"User-Agent": USER_AGENT,
                                                                       "Accept-Language": "en"}}
            if self._transport is not None:
                options["transport"] = self._transport
            self._client = httpx.AsyncClient(**options)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def config() -> Dict[str, Any]:
        """What the phone needs to draw the map, and what is switched on."""
        return {"tiles": TILE_URL, "attribution": ATTRIBUTION, "max_zoom": 19,
                "search": bool(NOMINATIM_URL), "routing": bool(ROUTER_URL)}

    # -- "where from?" -------------------------------------------------------
    def ask_where_from(self, conversation_id: Optional[str], destination: str) -> None:
        self._pending[conversation_id or ""] = (time.monotonic(), destination)

    def pending(self, conversation_id: Optional[str]) -> Optional[str]:
        found = self._pending.get(conversation_id or "")
        if found is None:
            return None
        if time.monotonic() - found[0] > self.PENDING_SECONDS:
            self._pending.pop(conversation_id or "", None)
            return None
        return found[1]

    def drop_pending(self, conversation_id: Optional[str]) -> Optional[str]:
        found = self.pending(conversation_id)
        self._pending.pop(conversation_id or "", None)
        return found

    # -- places --------------------------------------------------------------
    async def search(self, query: str, near: Optional[Tuple[float, float]] = None,
                     limit: int = 5) -> List[Dict[str, Any]]:
        """Places matching what was typed or said, the best first."""
        wanted = " ".join((query or "").split())[:200]
        if not wanted:
            raise DirectionsError("Say which place.")
        if not NOMINATIM_URL:
            raise DirectionsError("Place search is switched off (JARVIS_NOMINATIM_URL is off in .env).")
        limit = max(1, min(int(limit or 5), 10))
        params: Dict[str, Any] = {"q": wanted, "format": "jsonv2", "limit": limit, "addressdetails": 0}
        box = None
        if near is not None:
            # Prefer places near the start, without ruling out ones further away.
            # Rounded: a rough area is enough to pick the right one.
            lat, lon = round(near[0], 2), round(near[1], 2)
            box = (round(lon - 0.5, 2), round(lat + 0.5, 2), round(lon + 0.5, 2), round(lat - 0.5, 2))
            params["viewbox"] = ",".join(f"{v:.2f}" for v in box)
            params["bounded"] = 0
        key = (wanted.lower(), box, limit)
        cached = self._places.get(key)
        if cached is not None:
            return [dict(p) for p in cached]

        async with self._nominatim_pace:
            try:
                response = await self._http().get(f"{NOMINATIM_URL}/search", params=params)
            except Exception as exc:
                logger.warning("place search unreachable: %s", type(exc).__name__)
                raise DirectionsError("The OpenStreetMap place search couldn't be reached. Is the internet up?")
        if response.status_code in (403, 429):
            logger.warning("place search refused: HTTP %s", response.status_code)
            raise DirectionsError("OpenStreetMap's place search is refusing requests right now "
                                  f"(HTTP {response.status_code}). Try again in a minute.")
        if response.status_code != 200:
            logger.warning("place search failed: HTTP %s", response.status_code)
            raise DirectionsError(f"OpenStreetMap's place search answered with an error (HTTP {response.status_code}).")
        try:
            rows = response.json()
        except ValueError:
            raise DirectionsError("OpenStreetMap's place search sent back something unreadable.")
        places: List[Dict[str, Any]] = []
        for row in rows if isinstance(rows, list) else []:
            spot = point_of({"lat": row.get("lat"), "lon": row.get("lon")})
            if spot is None:
                continue
            label = " ".join(str(row.get("display_name") or "").split())
            name = (row.get("name") or "").strip() or label.split(",")[0].strip()
            places.append({"name": name, "label": label, "lat": spot[0], "lon": spot[1],
                           "kind": str(row.get("type") or "")})
        self._places.put(key, places)
        return [dict(p) for p in places]

    async def place(self, query: str, near: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
        found = await self.search(query, near=near, limit=1)
        if not found:
            raise DirectionsError(f"I couldn't find “{' '.join(query.split())[:80]}” on OpenStreetMap. "
                                  "Try adding the town, or the full address.")
        return found[0]

    async def resolve(self, value: Any, near: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
        """A start or end point: a position as it is, a place name looked up."""
        spot = point_of(value)
        if spot is not None:
            label = (value.get("label") or "").strip() if isinstance(value, dict) else ""
            return {"name": label or "Your location", "label": label or "Your location",
                    "lat": spot[0], "lon": spot[1], "kind": "position"}
        query = value.get("query") if isinstance(value, dict) else value
        if not isinstance(query, str) or not query.strip():
            raise DirectionsError("Say where, as a place name or an address.")
        if is_here(query):
            raise DirectionsError("“Here” needs this device's GPS position.")
        if self.saved is not None:
            saved = await self.saved.lookup(query)
            if saved is not None:
                # The address the owner saved for this, sent as if they'd typed it: nothing else.
                name, address = saved
                found = await self.place(address, near=near)
                return {**found, "name": name[:1].upper() + name[1:], "saved": name}
        if personal_place(query):
            raise DirectionsError(f"I don't look up “{' '.join(query.split())}” from what I remember about you: "
                                  "that would send it to the map servers. Type the address or a nearby landmark, "
                                  f"or save it once: “save {' '.join(query.split())} as …”.")
        return await self.place(query, near=near)

    # -- routes ----------------------------------------------------------------
    async def route(self, start: Dict[str, Any], end: Dict[str, Any]) -> Dict[str, Any]:
        """The driving route between two resolved points, with every turn."""
        a, b = point_of(start), point_of(end)
        if a is None or b is None:
            raise DirectionsError("A route needs a real start and end.")
        if not ROUTER_URL:
            raise DirectionsError("Routing is switched off (JARVIS_OSRM_URL is off in .env).")
        a = (round(a[0], 5), round(a[1], 5))
        b = (round(b[0], 5), round(b[1], 5))
        if a == b:
            raise DirectionsError("The start and the destination are the same place.")
        key = (a, b)
        data = self._routes.get(key)
        if data is None:
            url = f"{ROUTER_URL}/route/v1/driving/{a[1]:.5f},{a[0]:.5f};{b[1]:.5f},{b[0]:.5f}"
            params = {"overview": "full", "geometries": "geojson", "steps": "true", "alternatives": "false"}
            async with self._router_pace:
                try:
                    response = await self._http().get(url, params=params)
                except Exception as exc:
                    logger.warning("routing unreachable: %s", type(exc).__name__)
                    raise DirectionsError("The OpenStreetMap routing server couldn't be reached. Is the internet up?")
            try:
                data = response.json()
            except ValueError:
                data = None
            code = (data or {}).get("code") if isinstance(data, dict) else None
            if response.status_code in (403, 429):
                logger.warning("routing refused: HTTP %s", response.status_code)
                raise DirectionsError("The OpenStreetMap routing server is refusing requests right now "
                                      f"(HTTP {response.status_code}). Try again in a minute.")
            if code in ("NoRoute", "NoSegment"):
                raise DirectionsError("There's no driving route between those two places"
                                      + (" (one of them is too far from a road)." if code == "NoSegment" else "."))
            if response.status_code != 200 or code != "Ok" or not (data.get("routes") or []):
                logger.warning("routing failed: HTTP %s, %s", response.status_code, code)
                raise DirectionsError("The routing server couldn't work out a route"
                                      + (f" ({code})." if code else f" (HTTP {response.status_code})."))
            self._routes.put(key, data)
        return self._shape(data["routes"][0], start, end)

    @staticmethod
    def _shape(found: Dict[str, Any], start: Dict[str, Any], end: Dict[str, Any]) -> Dict[str, Any]:
        coords = ((found.get("geometry") or {}).get("coordinates") or [])
        path = [[round(float(c[1]), 6), round(float(c[0]), 6)] for c in coords if len(c) >= 2]
        steps: List[Dict[str, Any]] = []
        for leg in found.get("legs") or []:
            for step in leg.get("steps") or []:
                maneuver = step.get("maneuver") or {}
                where = maneuver.get("location") or [None, None]
                if where[0] is None:
                    continue
                steps.append({
                    "instruction": instruction(step),
                    "type": maneuver.get("type") or "",
                    "modifier": maneuver.get("modifier") or "",
                    "road": _road(step),
                    "distance": float(step.get("distance") or 0.0),
                    "duration": float(step.get("duration") or 0.0),
                    "location": [round(float(where[1]), 6), round(float(where[0]), 6)],
                })
        distance, duration = float(found.get("distance") or 0.0), float(found.get("duration") or 0.0)
        return {
            "start": {k: start.get(k) for k in ("name", "label", "lat", "lon")},
            "end": {k: end.get(k) for k in ("name", "label", "lat", "lon")},
            "distance": distance,
            "duration": duration,
            "distance_text": describe_distance(distance),
            "duration_text": describe_duration(duration),
            "geometry": path,
            "steps": steps,
        }

    async def directions(self, start: Any, end: Any) -> Dict[str, Any]:
        """Start and end as positions or place names: the destination is looked
        up near the start, so "Tesco" is the nearby one."""
        origin = await self.resolve(start)
        target = await self.resolve(end, near=(origin["lat"], origin["lon"]))
        return await self.route(origin, target)


_shared: Optional[DirectionsService] = None


def shared() -> DirectionsService:
    """The one service every screen and chat shares, so the one-a-second pace
    and the cache cover all of them."""
    global _shared
    if _shared is None:
        _shared = DirectionsService()
    return _shared


def summary(route: Dict[str, Any], start_name: str = "") -> str:
    """'Driving to X: 12.4 km (7.7 miles), about 17 minutes. First, head north on Y.'"""
    end = route.get("end") or {}
    to = end.get("name") or "there"
    origin = f" from {start_name}" if start_name else ""
    first = ""
    steps = route.get("steps") or []
    if steps:
        first = f" First, {steps[0]['instruction'][0].lower()}{steps[0]['instruction'][1:]}."
    return (f"Driving to {to}{origin}: {route.get('distance_text')}, {route.get('duration_text')}."
            + first)
