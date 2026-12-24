"""The owner (2026-12-23): "make the weather widget farenheit". °F (and mph) for places in the US unless the owner
says otherwise; "use Celsius" / "use Fahrenheit" change it. Nothing here reaches Open-Meteo."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools import getting_started_tools
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.services.weather import WeatherService

ROOT = Path(__file__).resolve().parent.parent
HOME = {"name": "Springfield", "country": "United States", "admin": "Illinois", "latitude": 39.8, "longitude": -89.6}
PARIS = {"name": "Paris", "country": "France", "admin": "Île-de-France", "latitude": 48.9, "longitude": 2.35}


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Store:
    def __init__(self, **kept):
        self.kept = dict(kept)

    async def get(self, key, default=None):
        return self.kept.get(key, default)

    async def set(self, key, value, **_):
        self.kept[key] = value


class Answer:
    def __init__(self, fahrenheit):
        self.f = fahrenheit

    def raise_for_status(self):
        pass

    def json(self):
        return {"current": {"temperature_2m": 34.0 if self.f else 1.1, "apparent_temperature": 28.0 if self.f else -2.2,
                            "weather_code": 3, "wind_speed_10m": 9.0 if self.f else 14.5, "is_day": 1},
                "current_units": {"temperature_2m": "°F" if self.f else "°C", "wind_speed_10m": "mp/h" if self.f else "km/h"},
                "daily": {"time": ["2026-12-23"], "weather_code": [3], "temperature_2m_max": [38.0],
                          "temperature_2m_min": [25.0], "precipitation_probability_max": [10]}}


def _service(store):
    asked = []

    class Client:
        async def get(self, url, params=None):
            asked.append(params or {})
            return Answer((params or {}).get("temperature_unit") == "fahrenheit")

    service = WeatherService(SimpleNamespace(WEATHER_LOCATION=""), store)
    service._http = lambda: Client()
    return service, asked


def test_fahrenheit_in_the_us_celsius_elsewhere_unless_told():
    service, _ = _service(Store())
    assert _run(service.units(HOME)) == "fahrenheit"
    assert _run(service.units(PARIS)) == "celsius"
    _run(service.set_units("celsius"))
    assert _run(service.units(HOME)) == "celsius"
    _run(service.set_units("fahrenheit"))
    assert _run(service.units(PARIS)) == "fahrenheit"
    _run(service.set_units(""))
    assert _run(service.units(PARIS)) == "celsius"


def test_the_weather_is_asked_for_in_fahrenheit_and_mph():
    service, asked = _service(Store(weather_location=HOME))
    found = _run(service.current())
    assert asked[-1]["temperature_unit"] == "fahrenheit" and asked[-1]["wind_speed_unit"] == "mph"
    assert found["unit"] == "°F" and found["units"] == "fahrenheit" and "34.0°F" in found["summary"]
    assert "9.0 mph" in found["summary"] and "mp/h" not in found["summary"]
    service, asked = _service(Store(weather_location=PARIS))
    found = _run(service.current())
    assert "temperature_unit" not in asked[-1] and found["unit"] == "°C" and "km/h" in found["summary"]


@pytest.mark.parametrize("said,units", [("use fahrenheit", "fahrenheit"), ("show the weather in Celsius", "celsius"),
                                        ("make the weather widget farenheit", "farenheit"),
                                        ("switch to fahrenheit", "fahrenheit"), ("Jarvis, use celsius please", "celsius")])
def test_saying_it(said, units):
    assert getting_started_tools.started_said(said) == ("weather_units", {"units": units})


def test_the_tool_and_the_widget(monkeypatch):
    from backend.core import events

    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append(kind))
    store = Store(weather_location=HOME)
    service, _ = _service(store)
    registry = ToolRegistry(ToolContext(weather=service, settings_store=store))
    getting_started_tools.register(registry)
    tool = registry.get("weather_units")
    assert tool.permission in ("", None)
    done = _run(tool.handler(registry.context, units="farenheit"))
    assert done.ok and store.kept["weather_units"] == "fahrenheit" and "Fahrenheit" in done.message
    assert published[-1] == "weather.place"                      # the widget looks again
    widget = (ROOT / "frontend/src/components/Widgets/kinds/Weather.tsx").read_text(encoding="utf-8")
    assert "{Math.round(weather.temperature)}{weather.unit || '°'}" in widget
    route = (ROOT / "backend/api/widget_routes.py").read_text(encoding="utf-8")
    assert "weather_units" in route                              # a change of units isn't the kept answer
