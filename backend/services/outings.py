"""The outing planner (3.0, the owner's list 68): "plan a night out in Leeds", "find somewhere for dinner near York".

Everything comes from open sources that allow this use, with no account and no key:

- **Where**: the place said, found by the same careful OpenStreetMap place search as directions (services/directions.py:
  one request a second, cached, nothing about the owner). With no place said, the city the weather is for.
- **What's there**: one OpenStreetMap Overpass query for named restaurants, bars, pubs, cafés, cinemas and theatres
  around it. What OpenStreetMap knows is shown as it is: the opening hours as mapped ("OpenStreetMap says: Mo-Su
  12:00-23:00"), the cuisine, the street, the website. There are no ratings or reviews: OpenStreetMap has none, and
  JARVIS doesn't make them up.
- **Photos**: Wikimedia Commons pictures taken near the first stop, each with its author and licence. They're photos of
  the area, and the card says so: they may not show the place itself.
- **The plan**: dinner, then the nearest bar or pub, then a film or a show if there's one close by -- with the walk
  between them worked out from the map, and suggested times. Nothing is booked.

What leaves the PC: the place name asked for (to OpenStreetMap) and that spot, to about 100 metres, to Overpass and
Wikimedia Commons. Nothing that names the owner; nothing written to disk. Each source can be switched off in .env:
JARVIS_OVERPASS_URL or JARVIS_COMMONS_URL = off.
"""
from __future__ import annotations

import asyncio
import html
import logging
import math
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.outings")

USER_AGENT = "JARVIS-outings/3.0"


def _server(name: str, default: str) -> str:
    value = (os.environ.get(name) or default).strip()
    return "" if value.lower() in ("off", "none", "disabled", "0", "false") else value.rstrip("/")


OVERPASS_URL = _server("JARVIS_OVERPASS_URL", "https://overpass-api.de/api/interpreter")
COMMONS_URL = _server("JARVIS_COMMONS_URL", "https://commons.wikimedia.org/w/api.php")
RADIUS_M = 1500
WALK_M_PER_MIN = 80
CREDITS = ("Places © OpenStreetMap contributors (openstreetmap.org/copyright), found with Overpass. "
           "Photos from Wikimedia Commons, by the people named on each.")

KINDS = {
    "restaurant": "Dinner", "bar": "Drinks", "pub": "Drinks", "cafe": "Coffee", "cinema": "A film",
    "theatre": "A show", "nightclub": "Dancing", "ice_cream": "Dessert",
}
WANTED = [
    (re.compile(r"dinner|eat|food|restaurant|lunch|supper|tea\b", re.I), ("restaurant",), "Somewhere to eat"),
    (re.compile(r"drink|bar\b|bars\b|pub|beer|cocktail", re.I), ("bar", "pub"), "Somewhere for drinks"),
    (re.compile(r"coffee|caf[eé]|brunch", re.I), ("cafe",), "Somewhere for coffee"),
    (re.compile(r"film|movie|cinema|pictures", re.I), ("cinema",), "A film"),
    (re.compile(r"show|theat(?:re|er)|play\b|musical", re.I), ("theatre",), "A show"),
    (re.compile(r"danc|club", re.I), ("nightclub",), "Dancing"),
    (re.compile(r"dessert|ice\s*cream|gelato", re.I), ("ice_cream",), "Dessert"),
]
NIGHT_OUT = ("restaurant", "bar", "pub", "cinema", "theatre", "ice_cream")


class OutingError(Exception):
    pass


def metres(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """Distance on the ground between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def walk(m: float) -> str:
    minutes = max(1, round(m / WALK_M_PER_MIN))
    return f"{minutes} min walk" if m < 3000 else f"{m / 1000:.1f} km away"


def kinds_for(what: str) -> Tuple[Tuple[str, ...], str]:
    for pattern, kinds, label in WANTED:
        if what and pattern.search(what):
            return kinds, label
    return NIGHT_OUT, "A night out"


def query(lat: float, lon: float, kinds: Tuple[str, ...]) -> str:
    return (f'[out:json][timeout:25];nwr["amenity"~"^({"|".join(kinds)})$"]["name"]'
            f"(around:{RADIUS_M},{lat:.3f},{lon:.3f});out tags center 120;")


def _link(value: Any) -> str:
    text = str(value or "").strip()
    return text if re.match(r"^https?://[^\s\"'<>]+$", text) else ""


def place_of(element: Dict[str, Any], centre: Tuple[float, float]) -> Optional[Dict[str, Any]]:
    tags = element.get("tags") or {}
    lat = element.get("lat", (element.get("center") or {}).get("lat"))
    lon = element.get("lon", (element.get("center") or {}).get("lon"))
    name = " ".join(str(tags.get("name") or "").split())[:80]
    kind = str(tags.get("amenity") or "")
    if lat is None or lon is None or not name or kind not in KINDS:
        return None
    street = " ".join(f"{tags.get('addr:housenumber', '')} {tags.get('addr:street', '')}".split())
    cuisine = ", ".join(c.strip().replace("_", " ") for c in str(tags.get("cuisine") or "").split(";") if c.strip())[:60]
    spot = (float(lat), float(lon))
    return {"id": f"{element.get('type', 'node')}/{element.get('id', '')}", "name": name, "kind": kind,
            "what": KINDS[kind], "lat": spot[0], "lon": spot[1], "cuisine": cuisine, "street": street,
            "hours": " ".join(str(tags.get("opening_hours") or "").split())[:120],
            "website": _link(tags.get("website") or tags.get("contact:website")),
            "from_centre_m": round(metres(centre, spot)),
            "osm": f"https://www.openstreetmap.org/{element.get('type', 'node')}/{element.get('id', '')}"}


def _score(place: Dict[str, Any]) -> float:
    """Near the middle first; a place with its hours or website mapped is likelier to be open and real."""
    return place["from_centre_m"] - (250 if place["hours"] else 0) - (150 if place["website"] else 0)


def plan_from(places: List[Dict[str, Any]], kinds: Tuple[str, ...]) -> List[Dict[str, Any]]:
    """The stops, in order, with the walk from the one before."""
    if not places:
        return []
    by_kind = lambda wanted: sorted((p for p in places if p["kind"] in wanted), key=_score)   # noqa: E731
    stops: List[Dict[str, Any]] = []
    if kinds == NIGHT_OUT:
        first = (by_kind(("restaurant",)) or by_kind(NIGHT_OUT))[0]
        stops.append({**first, "at": "7:00 pm"})
        drinks = [p for p in places if p["kind"] in ("bar", "pub") and p["id"] != first["id"]]
        if drinks:
            nearest = min(drinks, key=lambda p: metres((first["lat"], first["lon"]), (p["lat"], p["lon"])))
            stops.append({**nearest, "at": "8:45 pm"})
        last = stops[-1]
        later = [p for p in places if p["kind"] in ("cinema", "theatre") and
                 metres((last["lat"], last["lon"]), (p["lat"], p["lon"])) <= 1500]
        if later:
            nearest = min(later, key=lambda p: metres((last["lat"], last["lon"]), (p["lat"], p["lon"])))
            stops.append({**nearest, "at": "9:45 pm", "what": "A late film" if nearest["kind"] == "cinema" else "A late show"})
        elif len(stops) == 2:
            sweet = [p for p in places if p["kind"] == "ice_cream"]
            if sweet:
                nearest = min(sweet, key=lambda p: metres((last["lat"], last["lon"]), (p["lat"], p["lon"])))
                stops.append({**nearest, "at": "10:00 pm"})
    else:
        stops.append({**by_kind(kinds)[0], "at": ""})
    for before, stop in zip(stops, stops[1:]):
        m = metres((before["lat"], before["lon"]), (stop["lat"], stop["lon"]))
        stop["walk"] = walk(m)
        stop["walk_m"] = round(m)
    return stops


def _plain(value: Any) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    return " ".join(html.unescape(text).split())[:80]


class _Pace:
    def __init__(self, gap: float) -> None:
        self.gap, self._last = gap, 0.0
        self._lock: Optional[asyncio.Lock] = None          # made inside the running loop (Python 3.9)

    async def __aenter__(self):
        if self._lock is None:
            self._lock = asyncio.Lock()
        await self._lock.acquire()
        wait = self._last + self.gap - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        return self

    async def __aexit__(self, *exc):
        self._last = time.monotonic()
        self._lock.release()
        return False


class Outings:
    CACHE_S = 30 * 60

    def __init__(self, directions: Any = None, weather: Any = None, transport: Any = None) -> None:
        self.directions, self.weather = directions, weather
        self._transport = transport
        self._client = None
        self._overpass, self._commons = _Pace(1.1), _Pace(1.1)
        self._cache: Dict[Any, Tuple[float, Any]] = {}
        self.last: Optional[Tuple[float, Dict[str, Any]]] = None

    def _http(self):
        if self._client is None:
            import httpx

            options: Dict[str, Any] = {"timeout": 30.0, "headers": {"User-Agent": USER_AGENT}}
            if self._transport is not None:
                options["transport"] = self._transport
            self._client = httpx.AsyncClient(**options)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _cached(self, key: Any) -> Any:
        found = self._cache.get(key)
        if found and time.monotonic() - found[0] < self.CACHE_S:
            return found[1]
        return None

    def _keep(self, key: Any, value: Any) -> None:
        if len(self._cache) > 60:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (time.monotonic(), value)

    async def area(self, where: str) -> Dict[str, Any]:
        where = " ".join((where or "").split())[:120]
        if where:
            if self.directions is None:
                raise OutingError("Place search isn't available here.")
            from .directions import DirectionsError, personal_place

            if personal_place(where):
                raise OutingError("Say the town or area: JARVIS doesn't send where you live to the map.")
            try:
                found = await self.directions.place(where)
            except DirectionsError as exc:
                raise OutingError(str(exc))
            return {"name": found["name"], "label": found.get("label", ""), "lat": found["lat"], "lon": found["lon"]}
        home = None
        if self.weather is not None and getattr(self.weather, "settings_store", None) is not None:
            home = await self.weather.settings_store.get("weather_location", None)
        if isinstance(home, dict) and home.get("latitude") is not None:
            return {"name": home.get("name", "your city"), "label": "", "lat": float(home["latitude"]),
                    "lon": float(home["longitude"])}
        raise OutingError("Where? Say “plan a night out in Leeds”, or tell me your city: “my city is Leeds”.")

    async def places(self, lat: float, lon: float, kinds: Tuple[str, ...]) -> List[Dict[str, Any]]:
        if not OVERPASS_URL:
            raise OutingError("Finding places is switched off (JARVIS_OVERPASS_URL is off in .env).")
        key = ("places", round(lat, 3), round(lon, 3), kinds)
        cached = self._cached(key)
        if cached is not None:
            return [dict(p) for p in cached]
        async with self._overpass:
            try:
                response = await self._http().post(OVERPASS_URL, data={"data": query(lat, lon, kinds)})
            except Exception as exc:
                logger.warning("overpass unreachable: %s", type(exc).__name__)
                raise OutingError("OpenStreetMap's place finder (Overpass) couldn't be reached. Is the internet up?")
        if response.status_code in (429, 504):
            raise OutingError(f"OpenStreetMap's place finder is busy right now (HTTP {response.status_code}). "
                              "Try again in a minute.")
        if response.status_code != 200:
            raise OutingError(f"OpenStreetMap's place finder answered with an error (HTTP {response.status_code}).")
        try:
            elements = response.json().get("elements") or []
        except ValueError:
            raise OutingError("OpenStreetMap's place finder sent back something unreadable.")
        centre = (lat, lon)
        found, seen = [], set()
        for element in elements:
            place = place_of(element, centre)
            if place and (place["name"].lower(), place["kind"]) not in seen:
                seen.add((place["name"].lower(), place["kind"]))
                found.append(place)
        found.sort(key=_score)
        self._keep(key, found)
        return [dict(p) for p in found]

    async def photos(self, lat: float, lon: float, most: int = 12) -> List[Dict[str, Any]]:
        """Pictures on Wikimedia Commons taken near a spot. [] when there are none or Commons can't be reached."""
        if not COMMONS_URL:
            return []
        key = ("photos", round(lat, 3), round(lon, 3))
        cached = self._cached(key)
        if cached is not None:
            return list(cached)
        params = {"action": "query", "format": "json", "generator": "geosearch", "ggsnamespace": 6,
                  "ggscoord": f"{lat:.3f}|{lon:.3f}", "ggsradius": 400, "ggslimit": min(30, most * 2),
                  "prop": "imageinfo", "iiprop": "url|mime|extmetadata", "iiurlwidth": 640}
        async with self._commons:
            try:
                response = await self._http().get(COMMONS_URL, params=params)
                rows = (response.json().get("query") or {}).get("pages") or {} if response.status_code == 200 else {}
            except Exception as exc:
                logger.warning("commons unreachable: %s", type(exc).__name__)
                return []
        photos = []
        for page in sorted(rows.values(), key=lambda p: p.get("index", 0)):
            info = (page.get("imageinfo") or [{}])[0]
            if info.get("mime") not in ("image/jpeg", "image/png", "image/webp") or not _link(info.get("thumburl")):
                continue
            meta = info.get("extmetadata") or {}
            photos.append({"src": info["thumburl"], "page": _link(info.get("descriptionurl")),
                           "title": _plain(str(page.get("title", "")).replace("File:", "").rsplit(".", 1)[0]),
                           "by": _plain((meta.get("Artist") or {}).get("value")) or "Unknown",
                           "licence": _plain((meta.get("LicenseShortName") or {}).get("value"))})
            if len(photos) >= most:
                break
        self._keep(key, photos)
        return list(photos)

    async def plan(self, where: str = "", what: str = "") -> Dict[str, Any]:
        area = await self.area(where)
        kinds, label = kinds_for(what)
        found = await self.places(area["lat"], area["lon"], kinds)
        if not found:
            raise OutingError(f"OpenStreetMap doesn't have any {label.lower()} mapped within "
                              f"{RADIUS_M / 1000:.1f} km of {area['name']}. Try a bigger town or a different area.")
        stops = plan_from(found, kinds)
        first = stops[0]
        photos = await self.photos(first["lat"], first["lon"])
        used = {s["id"] for s in stops}
        plan = {"area": area, "what": label, "night_out": kinds == NIGHT_OUT, "stops": stops,
                "others": [p for p in found if p["id"] not in used][:8], "photos": photos, "credits": CREDITS,
                "count": len(found)}
        self.last = (time.monotonic(), plan)
        return plan

    def recent(self, seconds: float = 15 * 60) -> Optional[Dict[str, Any]]:
        if self.last and time.monotonic() - self.last[0] < seconds:
            return self.last[1]
        return None


def say(plan: Dict[str, Any]) -> str:
    stops = plan["stops"]
    if not plan["night_out"]:
        s = stops[0]
        extra = f" ({s['cuisine']})" if s["cuisine"] else ""
        hours = f" OpenStreetMap has its hours as {s['hours']}." if s["hours"] else " Its opening hours aren't mapped."
        return (f"{s['name']}{extra}, {round(s['from_centre_m'] / 100) / 10:g} km from the middle of {plan['area']['name']}."
                f"{hours} It's on the map, with {len(plan['others'])} more nearby.")
    parts = []
    for s in stops:
        lead = f"{s['at']}, {s['what'].lower()} at {s['name']}"
        parts.append(lead + (f" ({s['walk']})" if s.get("walk") else ""))
    return ("Here's a plan for " + plan["area"]["name"] + ": " + "; then ".join(parts) +
            ". The times are suggestions and nothing is booked: check their hours before you go.")


__all__ = ["Outings", "OutingError", "say", "plan_from", "kinds_for", "place_of", "query", "metres"]
