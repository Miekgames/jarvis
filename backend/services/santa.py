"""Where Santa is, from Google's Santa Tracker (the owner, 2026-12-24: "when i ask jarvis where santa is, it checks
santa tracker on google and tells me").

Google's tracker runs on two public files: the info (``santa-api.appspot.com/info``: the time now, this year's takeoff,
and where the route is) and the route (every stop, with its arrival, departure and the presents delivered by then,
on a past year's clock). The route is moved onto this year's clock by the takeoff, and Santa is wherever the time
now falls: before takeoff, at a stop, flying between two, or home again.

Only those two files are fetched, nothing about the owner is sent (no fingerprint), and the place Google guesses
for the caller (``location`` in the info) is never read, kept or logged. The route is kept for six hours."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from ..core.util import clock

logger = logging.getLogger("jarvis.santa")

INFO_URL = "https://santa-api.appspot.com/info?client=web&language=en&fingerprint=&routeOffset=0&streamOffset=0"
# The route is only fetched from Google's own hosts, whatever the info says.
ROUTE_HOSTS = frozenset({"firebasestorage.googleapis.com", "storage.googleapis.com", "santa-api.appspot.com",
                         "santatracker.google.com"})
ROUTE_KEEP_S = 6 * 3600
AGENT = "JARVIS home assistant (asks where Santa is)"
UNREACHABLE = "I couldn't reach Google's Santa Tracker just now, so I can't say where Santa is."

Fetch = Callable[[str], Awaitable[Any]]


async def _fetch_json(url: str) -> Any:
    import httpx

    async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": AGENT}, follow_redirects=False) as client:
        reply = await client.get(url)
    reply.raise_for_status()
    return reply.json()


def _google_route(url: Any) -> bool:
    try:
        bits = urlparse(str(url))
    except ValueError:
        return False
    return bits.scheme == "https" and (bits.hostname or "").lower() in ROUTE_HOSTS


def _place(stop: Dict[str, Any]) -> str:
    city, region = str(stop.get("city") or "").strip(), str(stop.get("region") or "").strip()
    if not city:
        return region or "somewhere"
    return f"{city}, {region}" if region and region.lower() != city.lower() else city


def _presents(count: float) -> str:
    """Said as a rough number: "7.7 billion", "340 million", "4.5 million", "40 thousand", "600"."""
    count = max(0, int(count))
    if count >= 1_000_000_000:
        return f"{count / 1e9:.1f}".rstrip("0").rstrip(".") + " billion"
    if count >= 10_000_000:
        return f"{round(count / 1e6):,} million"
    if count >= 1_000_000:
        return f"{count / 1e6:.1f}".rstrip("0").rstrip(".") + " million"
    if count >= 1000:
        return f"{round(count / 1000):,} thousand"
    return f"{count:,}"


def _minutes(ms: float) -> str:
    minutes = round(ms / 60000)
    if minutes < 1:
        return "any moment now"
    if minutes < 60:
        return f"in about {minutes} minute{'s' if minutes != 1 else ''}"
    hours = round(minutes / 60)
    return f"in about {hours} hour{'s' if hours != 1 else ''}"


def _day(moment: datetime, now: datetime) -> str:
    days = (moment.date() - now.date()).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    return f"on {moment:%A}, {moment:%B} {moment.day}"


class Santa:
    def __init__(self, fetch: Optional[Fetch] = None, tz: Optional[tzinfo] = None) -> None:
        self.fetch = fetch or _fetch_json
        self.tz = tz                                    # None: the PC's own time zone
        self._route: Tuple[str, float, List[Dict[str, Any]]] = ("", 0.0, [])
        self._made_lock: Optional[asyncio.Lock] = None  # made on first use (Python 3.9 ties a lock to a loop)

    def _lock(self) -> asyncio.Lock:
        if self._made_lock is None:
            self._made_lock = asyncio.Lock()
        return self._made_lock

    def _local(self, ms: float) -> datetime:
        moment = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        return moment.astimezone(self.tz) if self.tz is not None else moment.astimezone()

    async def _stops(self, urls: List[str]) -> List[Dict[str, Any]]:
        async with self._lock():
            kept_url, kept_at, kept = self._route
            if kept and kept_url in urls and time.monotonic() - kept_at < ROUTE_KEEP_S:
                return kept
            for url in urls:
                try:
                    route = await self.fetch(url)
                    stops = [s for s in (route or {}).get("destinations") or [] if isinstance(s, dict)]
                    stops = [s for s in stops if isinstance(s.get("arrival"), (int, float))
                             and isinstance(s.get("departure"), (int, float))]
                except Exception as exc:  # noqa: BLE001 - try the next copy of the route
                    logger.info("santa route %s: %s", urlparse(url).hostname, type(exc).__name__)
                    continue
                if len(stops) >= 2:
                    self._route = (url, time.monotonic(), stops)
                    return stops
            return []

    async def where(self) -> Dict[str, Any]:
        """{"ok", "state": before | stop | flying | home, "message", ...}; ok False if the tracker can't be reached."""
        try:
            info = await self.fetch(INFO_URL)
        except Exception as exc:  # noqa: BLE001 - offline, or Google's side is down
            logger.info("santa info: %s", type(exc).__name__)
            return {"ok": False, "message": UNREACHABLE}
        if not isinstance(info, dict) or str(info.get("status") or "OK").upper() != "OK" \
                or not isinstance(info.get("takeoff"), (int, float)):
            return {"ok": False, "message": UNREACHABLE}
        urls = info.get("route") or []
        urls = [urls] if isinstance(urls, str) else [u for u in urls if isinstance(u, str)]
        urls = [u for u in urls if _google_route(u)]
        stops = await self._stops(urls) if urls else []
        if not stops:
            return {"ok": False, "message": UNREACHABLE}
        now_ms = float(info["now"]) if isinstance(info.get("now"), (int, float)) else time.time() * 1000
        return self.at(stops, float(info["takeoff"]), now_ms)

    def at(self, stops: List[Dict[str, Any]], takeoff_ms: float, now_ms: float) -> Dict[str, Any]:
        """Where Santa is at now_ms on this year's clock, the route moved there by the takeoff."""
        shift = takeoff_ms - float(stops[0]["departure"])
        arrive = [float(s["arrival"]) + shift for s in stops]
        leave = [float(s["departure"]) + shift for s in stops]
        gifts = [float(s.get("presentsDelivered") or 0) for s in stops]
        now = self._local(now_ms)

        if now_ms < leave[0]:
            off = self._local(leave[0])
            when = f"{_day(off, now)} at {clock(off)}"
            soon = f", {_minutes(leave[0] - now_ms)}" if leave[0] - now_ms < 24 * 3600 * 1000 else ""
            return {"ok": True, "state": "before", "takeoff": off.isoformat(),
                    "message": f"Santa hasn't left the North Pole yet. He takes off {when}{soon}."}
        last = len(stops) - 1
        if now_ms >= arrive[last]:
            home = self._local(arrive[last])
            done = (f"He got home {_day(home, now)} at {clock(home)}" if now_ms - arrive[last] < 2 * 24 * 3600 * 1000
                    else "His trip is over for this year")
            return {"ok": True, "state": "home", "presents": int(gifts[last]),
                    "message": f"Santa's back at the North Pole. {done}, with about {_presents(gifts[last])} presents "
                               f"delivered."}
        for i in range(1, len(stops)):
            if now_ms < arrive[i]:                      # flying from stop i-1 to stop i
                count = gifts[i - 1]
                start, end, left = _place(stops[i - 1]), _place(stops[i]), _minutes(arrive[i] - now_ms)
                if i == 1:
                    said = f"Santa just took off from the North Pole and is flying to {end}. He lands there {left}."
                elif i < last:
                    said = f"Santa's flying from {start} to {end}, and lands {left}."
                else:
                    said = f"Santa's on his way home to the North Pole from {start}, and is home {left}."
                result = {"ok": True, "state": "flying", "from": start, "to": end}
                break
            if now_ms < leave[i]:                       # at stop i, delivering
                span = max(1.0, leave[i] - arrive[i])
                count = gifts[i - 1] + (gifts[i] - gifts[i - 1]) * (now_ms - arrive[i]) / span
                after = f" Next stop: {_place(stops[i + 1])}." if i + 1 < last else ""
                said = f"Santa's in {_place(stops[i])} right now, delivering presents.{after}"
                result = {"ok": True, "state": "stop", "at": _place(stops[i])}
                break
        else:                                           # not reached: the last arrival is checked above
            return {"ok": False, "message": UNREACHABLE}
        if count >= 1:
            said += f" He's delivered about {_presents(count)} presents so far."
        result.update(presents=int(count), message=said)
        return result


_default: Optional[Santa] = None


def default() -> Santa:
    global _default
    if _default is None:
        _default = Santa()
    return _default


__all__ = ["Santa", "default", "INFO_URL", "UNREACHABLE"]
