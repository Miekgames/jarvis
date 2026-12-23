"""Weather alerts (3.0, the owner's list 30): JARVIS speaks up when a warning comes in for the owner's city.

  * In the US: the official alerts from the National Weather Service (api.weather.gov -- public, no key, no
    account). A warning (tornado, flood, winter storm...) comes in as "critical", so it gets through focus and
    gaming mode; a watch or an advisory as "high"; the rest as "normal".
  * Anywhere else (no official feed for it here): a heads-up from the forecast JARVIS already uses
    (Open-Meteo) -- thunderstorms, heavy snow, freezing rain, very strong wind, extreme heat or cold today or
    tomorrow -- and it says it's from the forecast, not an official warning.

Checked every 15 minutes while a city is set, and only when it's on (settings → "weather_alerts"). Each alert
is told once: an update of one already told isn't told again. Nothing about the owner is sent but the city's
position, the same as for the weather itself.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.events import bus
from ..core.util import clock as say_clock, parse_iso, truncate

logger = logging.getLogger("jarvis.weather_alerts")

SETTING = "weather_alerts"
DEFAULTS = {"on": True, "every_min": 15}
SEEN = "weather_alerts_seen"
NWS_URL = "https://api.weather.gov/alerts/active"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
# api.weather.gov asks every program for a name of its own; nothing about the owner is in it.
USER_AGENT = "JARVIS-local-assistant/3.0 (weather alerts)"
US_NAMES = {"united states", "united states of america", "usa", "us", "puerto rico", "guam",
            "u.s. virgin islands", "american samoa", "northern mariana islands"}
FIRST_CHECK_S = 90          # after start-up, so starting isn't slowed
KEEP_SEEN = 300

# The forecast's own codes (WMO) worth a heads-up, and what to call them.
_FORECAST_CODES = {
    95: "Thunderstorms", 96: "Thunderstorms with hail", 99: "Thunderstorms with heavy hail",
    75: "Heavy snow", 86: "Heavy snow showers", 66: "Freezing rain", 67: "Heavy freezing rain",
    57: "Freezing drizzle", 65: "Heavy rain", 82: "Violent rain showers",
}
GUST_KMH = 75.0
HOT_C = 38.0
COLD_C = -18.0

Fetch = Callable[[str, Dict[str, Any], Dict[str, str]], Awaitable[Any]]


def priority_for(alert: Dict[str, Any]) -> str:
    """A warning, or anything Extreme/Severe, gets through everything; a watch or advisory is "high"."""
    event = str(alert.get("event") or "").lower()
    severity = str(alert.get("severity") or "").lower()
    if severity in ("extreme", "severe") or event.endswith("warning") or event.endswith("emergency"):
        return "critical"
    if severity == "moderate" or event.endswith("watch") or event.endswith("advisory"):
        return "high"
    return "normal"


def _until(ends: str) -> str:
    when = parse_iso(ends or "")
    if when is None:
        return ""
    when = when.astimezone()
    day = "" if when.date() == datetime.now().astimezone().date() else when.strftime(" %A")
    return f"until {say_clock(when)}{day}"


def from_nws(payload: Dict[str, Any], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """The NWS answer (GeoJSON) as plain alerts; cancelled and already-ended ones left out."""
    now = now or datetime.now(timezone.utc)
    out = []
    for feature in (payload or {}).get("features") or []:
        props = feature.get("properties") or {}
        if str(props.get("messageType") or "").lower() == "cancel" or str(props.get("status") or "Actual") != "Actual":
            continue
        ends = props.get("ends") or props.get("expires") or ""
        end_at = parse_iso(ends)
        if end_at is not None and end_at <= now:
            continue
        alert = {
            "id": str(props.get("id") or feature.get("id") or ""),
            "event": " ".join(str(props.get("event") or "Weather alert").split()),
            "headline": " ".join(str(props.get("headline") or "").split()),
            "severity": str(props.get("severity") or ""),
            "ends": ends,
            "area": truncate(" ".join(str(props.get("areaDesc") or "").split()), 120),
            "instruction": truncate(" ".join(str(props.get("instruction") or "").split()), 280),
            "references": [str(r.get("identifier") or r.get("@id") or "") for r in props.get("references") or []
                           if isinstance(r, dict)],
            "official": True,
        }
        if alert["id"]:
            alert["priority"] = priority_for(alert)
            out.append(alert)
    return out


def from_forecast(payload: Dict[str, Any], today: Optional[date] = None) -> List[Dict[str, Any]]:
    """A heads-up from the forecast for today and tomorrow, one per kind of weather per day."""
    daily = (payload or {}).get("daily") or {}
    today = today or date.today()
    out = []
    for index, day in enumerate((daily.get("time") or [])[:2]):
        when = "today" if index == 0 else "tomorrow"
        found = []
        code = _at(daily.get("weather_code"), index)
        if code is not None and int(code) in _FORECAST_CODES:
            found.append(("code", _FORECAST_CODES[int(code)]))
        gust = _at(daily.get("wind_gusts_10m_max"), index)
        if gust is not None and gust >= GUST_KMH:
            found.append(("wind", f"Very strong wind (gusts near {round(gust)} km/h)"))
        high = _at(daily.get("temperature_2m_max"), index)
        if high is not None and high >= HOT_C:
            found.append(("heat", f"Extreme heat (up to {round(high)}°C)"))
        low = _at(daily.get("temperature_2m_min"), index)
        if low is not None and low <= COLD_C:
            found.append(("cold", f"Extreme cold (down to {round(low)}°C)"))
        for kind, what in found:
            out.append({"id": f"forecast:{day}:{kind}", "event": what, "headline": f"{what} {when}",
                        "severity": "", "ends": "", "area": "", "instruction": "", "references": [],
                        "official": False, "priority": "high", "when": when})
    return out


def _at(values: Any, index: int) -> Optional[float]:
    try:
        value = values[index]
        return None if value is None else float(value)
    except (TypeError, IndexError, ValueError):
        return None


def alert_text(alert: Dict[str, Any]) -> str:
    """ "Winter Storm Warning until 6:00 PM." / "Thunderstorms tomorrow (from the forecast, not an official warning)." """
    if not alert.get("official"):
        return f"{alert['headline']} (from the forecast, not an official warning)."
    until = _until(alert.get("ends") or "")
    return f"{alert['event']}{(' ' + until) if until else ''}."


class WeatherAlerts:
    def __init__(self, services: Dict[str, Any], fetch: Optional[Fetch] = None):
        self.services = services
        self._fetch = fetch
        self._task: Optional[asyncio.Task] = None
        self.current: List[Dict[str, Any]] = []
        self.checked_at: Optional[datetime] = None
        self.source = ""
        self.problem = ""

    # -- settings ---------------------------------------------------------------------------------
    async def config(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        stored = (await store.get(SETTING, {}) or {}) if store is not None else {}
        return {**DEFAULTS, **(stored if isinstance(stored, dict) else {})}

    async def switch(self, on: bool) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        if store is not None:
            await store.patch(SETTING, {"on": bool(on)}, actor="owner")
        if on:
            self.start()
        else:
            await self.stop()
            self.current = []
        return await self.config()

    # -- the loop -----------------------------------------------------------------------------------
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="weather-alerts")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_CHECK_S)
        while True:
            config = await self.config()
            if not config.get("on", True):
                return
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("weather alert check failed", exc_info=True)
            await asyncio.sleep(max(5, int(config.get("every_min") or 15)) * 60)

    # -- one check ----------------------------------------------------------------------------------
    async def _place(self) -> Optional[Dict[str, Any]]:
        weather = self.services.get("weather")
        if weather is None:
            return None
        try:
            return await weather._resolve_location(None)
        except Exception:
            return None

    async def _get(self, url: str, params: Dict[str, Any], headers: Dict[str, str]) -> Any:
        if self._fetch is not None:
            return await self._fetch(url, params, headers)
        import httpx

        async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            return response.json()

    async def look(self) -> List[Dict[str, Any]]:
        """What's out now for the owner's city -- official where there is a feed, else from the forecast."""
        place = await self._place()
        if place is None:
            self.problem = "no city"
            return []
        lat, lon = round(float(place["latitude"]), 4), round(float(place["longitude"]), 4)
        country = str(place.get("country") or "").strip().lower()
        self.problem = ""
        if not country or country in US_NAMES:
            try:
                payload = await self._get(NWS_URL, {"point": f"{lat},{lon}"},
                                          {"User-Agent": USER_AGENT, "Accept": "application/geo+json"})
                self.source = "nws"
                return from_nws(payload)
            except Exception as exc:
                if country:                       # a US city whose official feed didn't answer: said so
                    self.problem = f"the weather service didn't answer ({truncate(str(exc), 80)})"
                    return []
        try:
            payload = await self._get(FORECAST_URL, {
                "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
                "daily": "weather_code,wind_gusts_10m_max,temperature_2m_max,temperature_2m_min"}, {})
            self.source = "forecast"
            return from_forecast(payload)
        except Exception as exc:
            self.problem = f"the forecast didn't answer ({truncate(str(exc), 80)})"
            return []

    async def check(self, announce: bool = True) -> List[Dict[str, Any]]:
        """Look, keep what's current, and tell the new ones. Returns the new ones."""
        alerts = await self.look()
        self.current, self.checked_at = alerts, datetime.now(timezone.utc)
        store = self.services.get("settings_store")
        seen = list(((await store.get(SEEN, {}) or {}).get("ids") or []) if store is not None else [])
        known = set(seen)
        fresh = [a for a in alerts if a["id"] not in known and not (set(a.get("references") or []) & known)]
        if not fresh and all(a["id"] in known for a in alerts):
            return []
        seen = (seen + [a["id"] for a in alerts if a["id"] not in known])[-KEEP_SEEN:]
        if store is not None:
            await store.set(SEEN, {"ids": seen})
        if announce:
            for alert in fresh:
                await self._tell(alert)
        return fresh

    async def _tell(self, alert: Dict[str, Any]) -> None:
        text = alert_text(alert)
        body_bits = [alert.get("headline") or text]
        if alert.get("instruction"):
            body_bits.append(alert["instruction"])
        if not alert.get("official"):
            body_bits = [text]
        notifications = self.services.get("notifications")
        if notifications is not None:
            await notifications.create(title=f"⚠️ {alert['event']}" if alert.get("official") else f"🌦️ {alert['event']}",
                                       body="\n\n".join(body_bits), priority=alert.get("priority") or "high",
                                       source="weather", say=f"Weather alert: {text}")
        bus.publish("weather.alert", {"event": alert["event"], "text": text, "official": bool(alert.get("official")),
                                      "priority": alert.get("priority")}, source="weather_alerts")

    # -- for "any weather alerts?" and the weather answer ----------------------------------------------
    def brief(self, max_age_s: float = 3600) -> str:
        """What's out, from the last check (no new request): "⚠️ Winter Storm Warning until 6:00 PM." or "".
        Nothing when that check is older than `max_age_s`."""
        if not self.current or self.checked_at is None:
            return ""
        if (datetime.now(timezone.utc) - self.checked_at).total_seconds() > max_age_s:
            return ""
        return " ".join(("⚠️ " if a.get("official") else "🌦️ ") + alert_text(a) for a in self.current[:3])

    async def answer(self) -> str:
        config = await self.config()
        await self.check(announce=False)
        if self.problem == "no city":
            return "I don't know your city yet. Say “my city is Chicago”, with yours in it."
        if self.problem:
            return f"I couldn't check: {self.problem}."
        off = "" if config.get("on", True) else " (Weather alerts are off, so I won't speak up when one comes in — say “turn on weather alerts”.)"
        if not self.current:
            where = "official weather alerts" if self.source == "nws" else "warnings in the forecast"
            return f"No {where} for your area right now.{off}"
        return self.brief() + off
