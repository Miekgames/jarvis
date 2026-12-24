"""God's eye view (3.0, idea 56): a live globe you can turn, with flights, satellites and ships on it; click one
for its details. Public tracking data only, from sources that allow it, and no military ones:

* **Flights**: adsb.lol's open API (no key; its data is ODbL) for the area in view, up to 250 nautical miles round
  its middle. Aircraft adsb.lol marks as military are left out, always.
* **Satellites**: CelesTrak's published orbits (GP data; no key) for the space stations and the brightest
  satellites, fetched at most once every two hours as CelesTrak asks. Where each one is right now is worked out
  here from its orbit -- about right (within some tens of kilometres), and said to be so. Military satellites (the
  "USA 123" and NROL kind and the like) are left out.
* **Ships**: AIS, only with the owner's own aisstream.io key (free; JARVIS never signs up for one). Without it ships
  are off and the globe says why. Ships that say they are military are left out.

What leaves the PC: the rough middle of the view (to one decimal) for flights and ships. Nothing about the owner.
The map under it is OpenStreetMap's own tiles, drawn by the screen (services/directions.py has their usage rules).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ..security.vault import protect, reveal

logger = logging.getLogger("jarvis.gods_eye")

FLIGHTS_URL = "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}"
SATELLITES_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=json"
SATELLITE_GROUPS = ("stations", "visual")
SHIPS_URL = "wss://stream.aisstream.io/v0/stream"
SHIP_KEY = "globe_ship_key"
AGENT = "JARVIS home assistant (a personal, non-commercial globe)"
MOST_RADIUS_NM = 250
FLIGHTS_EVERY_S = 10            # one ask for the same area at most this often
SATELLITES_EVERY_S = 2 * 3600   # CelesTrak: no more than once every two hours
RETRY_S = 300                   # CelesTrak down or the internet out: the saved orbits, and another try in 5 minutes
SHIPS_LISTEN_S = 6.0
MOST_SHIPS = 300
ATTRIBUTION = ("Map © OpenStreetMap contributors · flights: adsb.lol (ODbL) · satellites: CelesTrak · "
               "ships: aisstream.io (with your key)")

MU = 398600.4418                # km^3/s^2
EARTH_R = 6378.137              # km
J2 = 1.08262668e-3
MILITARY_SATELLITE = re.compile(r"^(?:USA[\s-]?\d|NROL|NRO\b|OPS\s?\d|MILSTAR|DMSP|DSP\b|SBIRS|WGS\b|AEHF|MUOS|"
                                r"NAVSTAR|GPS\s|KOSMOS|COSMOS|YAOGAN|SHIJIAN|OFEK|LACROSSE|SKYNET|SYRACUSE|SICRAL|"
                                r"CSO[-\s]?\d|HELIOS|SAR-LUPE|SARAH|IGS\b|ZUHAI|TJS)", re.I)

Fetch = Callable[[str], Awaitable[Any]]


class GodsEyeError(ValueError):
    pass


# -- where a satellite is, from its published orbit ----------------------------------------------------------------
def _gmst(when: datetime) -> float:
    jd = when.timestamp() / 86400.0 + 2440587.5
    return math.radians((280.46061837 + 360.98564736629 * (jd - 2451545.0)) % 360.0)


def satellite_at(gp: Dict[str, Any], when: datetime) -> Dict[str, float]:
    """Latitude, longitude, height (km) and speed (km/s) from CelesTrak's mean elements, with the Earth's
    flattening's slow turn of the orbit (J2). Not SGP4: about right, not exact."""
    epoch = datetime.fromisoformat(str(gp["EPOCH"]).replace("Z", "")).replace(tzinfo=timezone.utc)
    dt = (when - epoch).total_seconds()
    n = float(gp["MEAN_MOTION"]) * 2 * math.pi / 86400.0
    e = float(gp["ECCENTRICITY"])
    inc = math.radians(float(gp["INCLINATION"]))
    a = (MU / n ** 2) ** (1 / 3)
    p = a * (1 - e * e)
    k = 1.5 * J2 * (EARTH_R / p) ** 2 * n
    raan = math.radians(float(gp["RA_OF_ASC_NODE"])) - k * math.cos(inc) * dt
    argp = math.radians(float(gp["ARG_OF_PERICENTER"])) + k * (2 - 2.5 * math.sin(inc) ** 2) * dt
    mean = (math.radians(float(gp["MEAN_ANOMALY"])) + n * dt) % (2 * math.pi)
    big = mean if e < 0.8 else math.pi
    for _ in range(12):                                   # Kepler's equation
        big -= (big - e * math.sin(big) - mean) / (1 - e * math.cos(big))
    nu = 2 * math.atan2(math.sqrt(1 + e) * math.sin(big / 2), math.sqrt(1 - e) * math.cos(big / 2))
    r = a * (1 - e * math.cos(big))
    u = argp + nu
    x = r * (math.cos(raan) * math.cos(u) - math.sin(raan) * math.sin(u) * math.cos(inc))
    y = r * (math.sin(raan) * math.cos(u) + math.cos(raan) * math.sin(u) * math.cos(inc))
    z = r * math.sin(u) * math.sin(inc)
    lon = (math.degrees(math.atan2(y, x) - _gmst(when)) + 540.0) % 360.0 - 180.0
    lat = math.degrees(math.atan2(z, math.hypot(x, y)))
    return {"lat": round(lat, 3), "lon": round(lon, 3), "alt_km": round(r - EARTH_R, 1),
            "speed_kms": round(math.sqrt(MU * (2 / r - 1 / a)), 2), "period_min": round(2 * math.pi / n / 60, 1)}


def _rough(value: float) -> float:
    return round(float(value), 1)


class GodsEye:
    def __init__(self, settings_store: Any, fetch: Optional[Fetch] = None, listen: Optional[Callable[..., Awaitable[
            List[Dict[str, Any]]]]] = None, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 keep: Optional[Path] = None) -> None:
        self.store = settings_store
        self.keep = keep                # the last orbits fetched, kept for when CelesTrak can't be reached
        self.saved_at = ""              # when the orbits in use were saved, if they're the kept ones
        self.fetch = fetch or _fetch_json
        self.listen = listen or _listen_ais
        self.clock = clock
        self._flights: Dict[Tuple[float, float, int], Tuple[float, Dict[str, Any]]] = {}
        self._orbits: List[Dict[str, Any]] = []
        self._orbits_at = 0.0
        self._made_lock: Optional[asyncio.Lock] = None    # made on first use (Python 3.9 ties a lock to a loop)

    # -- flights --------------------------------------------------------------------------------------------------
    def _lock(self) -> asyncio.Lock:
        if self._made_lock is None:
            self._made_lock = asyncio.Lock()
        return self._made_lock

    async def flights(self, lat: float, lon: float, radius_nm: int = MOST_RADIUS_NM) -> Dict[str, Any]:
        lat, lon = _rough(max(-85.0, min(85.0, lat))), _rough(((lon + 180) % 360) - 180)
        radius = int(max(10, min(MOST_RADIUS_NM, radius_nm)))
        key = (lat, lon, radius)
        kept = self._flights.get(key)
        if kept and time.monotonic() - kept[0] < FLIGHTS_EVERY_S:
            return kept[1]
        data = await self.fetch(FLIGHTS_URL.format(lat=lat, lon=lon, radius=radius))
        shown, military = [], 0
        for a in (data or {}).get("ac") or []:
            if not isinstance(a, dict) or a.get("lat") is None or a.get("lon") is None:
                continue
            if int(a.get("dbFlags") or 0) & 1:             # adsb.lol: military -- never shown
                military += 1
                continue
            alt = a.get("alt_baro")
            shown.append({
                "id": str(a.get("hex") or ""), "kind": "flight", "lat": float(a["lat"]), "lon": float(a["lon"]),
                "name": str(a.get("flight") or "").strip() or str(a.get("r") or "").strip() or str(a.get("hex") or ""),
                "registration": str(a.get("r") or ""), "type": str(a.get("t") or ""),
                "altitude_ft": alt if isinstance(alt, (int, float)) else (0 if alt == "ground" else None),
                "on_ground": alt == "ground", "speed_kt": a.get("gs"), "heading": a.get("track"),
                "squawk": str(a.get("squawk") or ""), "emergency": str(a.get("emergency") or "none"),
            })
        result = {"flights": shown, "left_out": military, "middle": [lat, lon], "radius_nm": radius,
                  "source": "adsb.lol (ODbL)"}
        if len(self._flights) > 40:
            self._flights.clear()
        self._flights[key] = (time.monotonic(), result)
        return result

    # -- satellites -----------------------------------------------------------------------------------------------
    async def _load_orbits(self) -> List[Dict[str, Any]]:
        async with self._lock():
            if self._orbits and time.monotonic() - self._orbits_at < SATELLITES_EVERY_S:
                return self._orbits
            found: Dict[int, Dict[str, Any]] = {}
            failed = 0
            for group in SATELLITE_GROUPS:
                try:
                    rows = await self.fetch(SATELLITES_URL.format(group=group))
                except Exception as exc:
                    logger.info("CelesTrak's %s list didn't come: %s", group, type(exc).__name__)
                    failed += 1
                    continue
                for gp in rows if isinstance(rows, list) else []:
                    try:
                        number = int(gp["NORAD_CAT_ID"])
                        name = str(gp["OBJECT_NAME"]).strip()
                    except (KeyError, TypeError, ValueError):
                        continue
                    if MILITARY_SATELLITE.match(name) or str(gp.get("CLASSIFICATION_TYPE", "U")) != "U":
                        continue
                    found[number] = gp
            if found:
                self._orbits, self._orbits_at = list(found.values()), time.monotonic()
                self.saved_at = ""
                self._save_orbits()
            elif failed:
                if not self._orbits:
                    saved = self._saved_orbits()
                    if not saved:
                        raise GodsEyeError("CelesTrak didn't answer, so there are no satellites right now.")
                    self._orbits = saved
                self._orbits_at = time.monotonic() - SATELLITES_EVERY_S + RETRY_S     # tried again in a few minutes
            return self._orbits

    def _save_orbits(self) -> None:
        if self.keep is None:
            return
        try:
            self.keep.parent.mkdir(parents=True, exist_ok=True)
            part = self.keep.with_suffix(".part")
            part.write_text(json.dumps({"saved_at": self.clock().isoformat(), "orbits": self._orbits}), encoding="utf-8")
            os.replace(part, self.keep)
        except (OSError, TypeError, ValueError):
            logger.info("couldn't keep the satellite orbits", exc_info=True)

    def _saved_orbits(self) -> List[Dict[str, Any]]:
        if self.keep is None or not self.keep.is_file():
            return []
        try:
            data = json.loads(self.keep.read_text(encoding="utf-8"))
            orbits = [gp for gp in data.get("orbits") or [] if isinstance(gp, dict)]
        except (OSError, ValueError, AttributeError):
            return []
        self.saved_at = str(data.get("saved_at") or "")[:16]
        return orbits

    async def satellites(self) -> Dict[str, Any]:
        now = self.clock()
        shown = []
        for gp in await self._load_orbits():
            try:
                where = satellite_at(gp, now)
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            shown.append({"id": str(gp["NORAD_CAT_ID"]), "kind": "satellite", "name": str(gp["OBJECT_NAME"]).strip(),
                          "launch": str(gp.get("OBJECT_ID") or ""), "orbit_from": str(gp.get("EPOCH") or "")[:16],
                          **where})
        about = "Worked out from CelesTrak's published orbits: about right, not exact."
        if self.saved_at:
            about = (f"Worked out from the orbits saved on this PC on {self.saved_at.replace('T', ' at ')}: the newest "
                     "couldn't be fetched, so these are rougher than usual.")
        return {"satellites": shown, "about": about, "source": "CelesTrak", "saved_at": self.saved_at}

    async def path(self, norad: str, minutes: int = 95, every: int = 3) -> List[List[float]]:
        """Where one satellite goes next (its ground track), for drawing."""
        gp = next((g for g in await self._load_orbits() if str(g.get("NORAD_CAT_ID")) == str(norad)), None)
        if gp is None:
            raise GodsEyeError("I don't have that satellite.")
        now = self.clock()
        out = []
        for step in range(0, max(1, min(minutes, 200)) + 1, max(1, every)):
            at = satellite_at(gp, now + timedelta(minutes=step))
            out.append([at["lat"], at["lon"]])
        return out

    # -- ships ----------------------------------------------------------------------------------------------------
    async def has_ship_key(self) -> bool:
        return bool(reveal(await self.store.get(SHIP_KEY, "") or ""))

    async def set_ship_key(self, key: str) -> None:
        key = (key or "").strip()
        if key and not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
            raise GodsEyeError("That doesn't look like an aisstream.io key.")
        await self.store.set(SHIP_KEY, protect(key) if key else "", actor="owner")

    async def ships(self, lat: float, lon: float, span: float = 5.0) -> Dict[str, Any]:
        key = reveal(await self.store.get(SHIP_KEY, "") or "")
        if not key:
            return {"ships": [], "off": "Ships need your own free aisstream.io key: add it on the globe."}
        lat, lon = _rough(lat), _rough(lon)
        span = max(1.0, min(10.0, span))
        box = [[_rough(max(-90.0, lat - span)), _rough(max(-180.0, lon - span))],
               [_rough(min(90.0, lat + span)), _rough(min(180.0, lon + span))]]
        heard = await self.listen(key, box, SHIPS_LISTEN_S)
        ships: Dict[str, Dict[str, Any]] = {}
        for message in heard:
            meta = message.get("MetaData") or {}
            body = (message.get("Message") or {}).get("PositionReport") or {}
            mmsi = str(meta.get("MMSI") or body.get("UserID") or "")
            if not mmsi or meta.get("latitude") is None or meta.get("longitude") is None:
                continue
            name = str(meta.get("ShipName") or "").strip()
            if re.search(r"\b(?:WARSHIP|NAVY|COAST GUARD|USNS|USS|HMS|HMCS|HMAS|ROKS|JS)\b", name.upper()):
                continue                                    # says it's military: left out
            ships[mmsi] = {"id": mmsi, "kind": "ship", "name": name or f"MMSI {mmsi}", "lat": float(meta["latitude"]),
                           "lon": float(meta["longitude"]), "speed_kt": body.get("Sog"), "heading": body.get("Cog"),
                           "status": body.get("NavigationalStatus")}
            if len(ships) >= MOST_SHIPS:
                break
        return {"ships": list(ships.values()), "source": "aisstream.io", "box": box}

    async def status(self) -> Dict[str, Any]:
        return {"has_ship_key": await self.has_ship_key(), "attribution": ATTRIBUTION}


async def _fetch_json(url: str) -> Any:
    import httpx

    async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": AGENT}) as client:
        reply = await client.get(url)
    reply.raise_for_status()
    return reply.json()


async def _listen_ais(key: str, box: List[List[float]], seconds: float) -> List[Dict[str, Any]]:
    """A few seconds of aisstream.io's position reports for the box, then the line is closed."""
    import websockets

    heard: List[Dict[str, Any]] = []
    try:
        async with websockets.connect(SHIPS_URL, open_timeout=10, close_timeout=2) as line:
            await line.send(json.dumps({"APIKey": key, "BoundingBoxes": [box],
                                        "FilterMessageTypes": ["PositionReport"]}))
            end = asyncio.get_event_loop().time() + seconds
            while len(heard) < MOST_SHIPS * 3:
                left = end - asyncio.get_event_loop().time()
                if left <= 0:
                    break
                try:
                    raw = await asyncio.wait_for(line.recv(), timeout=left)
                except asyncio.TimeoutError:
                    break
                try:
                    heard.append(json.loads(raw))
                except ValueError:
                    continue
    except Exception as exc:
        raise GodsEyeError(f"aisstream.io didn't answer ({type(exc).__name__}). Check the key on the globe.")
    if heard and isinstance(heard[0], dict) and heard[0].get("error"):
        raise GodsEyeError(f"aisstream.io said: {str(heard[0]['error'])[:120]}")
    return heard
