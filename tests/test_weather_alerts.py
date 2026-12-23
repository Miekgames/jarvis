"""Weather alerts (3.0, the owner's list 30). No real weather service is reached: the requests are pretend."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.services import weather_alerts as wa
from backend.services.weather_alerts import WeatherAlerts, from_forecast, from_nws, priority_for


def _later(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _feature(ident, event, severity="Severe", ends_in=3.0, kind="Alert", refs=()):
    return {"id": ident, "properties": {
        "id": ident, "event": event, "severity": severity, "messageType": kind, "status": "Actual",
        "headline": f"{event} issued for your area", "ends": _later(ends_in), "areaDesc": "Cook County",
        "instruction": "Stay off the roads.", "references": [{"identifier": r} for r in refs]}}


class PretendWeather:
    def __init__(self, country="United States"):
        self.country = country

    async def _resolve_location(self, place):
        return {"name": "Springfield", "country": self.country, "latitude": 39.78172, "longitude": -89.65021}


class Notes:
    def __init__(self):
        self.sent = []

    async def create(self, **kw):
        self.sent.append(kw)
        return kw


class Web:
    def __init__(self, nws=None, forecast=None, fail_nws=False):
        self.nws, self.forecast, self.fail_nws, self.asked = nws or {"features": []}, forecast, fail_nws, []

    async def __call__(self, url, params, headers):
        self.asked.append((url, params, headers))
        if url == wa.NWS_URL:
            if self.fail_nws:
                raise RuntimeError("503 Service Unavailable")
            return self.nws
        return self.forecast or {"daily": {}}


@pytest.fixture()
def made(settings_store):
    def make(web, country="United States"):
        notes = Notes()
        services = {"settings_store": settings_store, "weather": PretendWeather(country), "notifications": notes}
        return WeatherAlerts(services, fetch=web), notes
    return make


def test_a_warning_is_said_out_loud_with_its_own_switch():
    from backend.services.announcer import DEFAULTS, kind_of, line_for

    record = {"source": "weather", "say": "Weather alert: Tornado Warning until 6:00 PM."}
    assert kind_of(record) == "weather" and line_for(record, DEFAULTS) == record["say"]
    assert line_for(record, {**DEFAULTS, "weather": False}) == ""


def test_how_loud_each_alert_is():
    assert priority_for({"event": "Tornado Warning", "severity": "Extreme"}) == "critical"
    assert priority_for({"event": "Winter Storm Warning", "severity": "Moderate"}) == "critical"
    assert priority_for({"event": "Winter Storm Watch", "severity": "Moderate"}) == "high"
    assert priority_for({"event": "Wind Advisory", "severity": "Minor"}) == "high"
    assert priority_for({"event": "Special Weather Statement", "severity": "Minor"}) == "normal"


def test_cancelled_and_ended_alerts_are_left_out():
    alerts = from_nws({"features": [_feature("a1", "Flood Warning"), _feature("a2", "Flood Warning", kind="Cancel"),
                                    _feature("a3", "Heat Advisory", ends_in=-1)]})
    assert [a["id"] for a in alerts] == ["a1"]


async def test_a_new_warning_is_told_once_and_gets_through_focus(made):
    web = Web(nws={"features": [_feature("a1", "Tornado Warning", "Extreme")]})
    alerts, notes = made(web)
    fresh = await alerts.check()
    assert [a["event"] for a in fresh] == ["Tornado Warning"]
    told = notes.sent[0]
    assert told["priority"] == "critical" and told["source"] == "weather"
    assert told["title"] == "⚠️ Tornado Warning" and "Stay off the roads." in told["body"]
    assert told["say"].startswith("Weather alert: Tornado Warning until")
    url, params, headers = web.asked[0]
    assert params == {"point": "39.7817,-89.6502"} and "@" not in headers["User-Agent"]
    assert await alerts.check() == [] and len(notes.sent) == 1, "told once"
    # An update of the same warning (a new id that refers to the old one) isn't told again.
    web.nws = {"features": [_feature("a2", "Tornado Warning", "Extreme", refs=("a1",))]}
    assert await alerts.check() == [] and len(notes.sent) == 1
    assert "Tornado Warning until" in alerts.brief()


async def test_outside_the_us_a_heads_up_from_the_forecast_says_so(made):
    today = datetime.now().date()
    forecast = {"daily": {"time": [today.isoformat(), (today + timedelta(days=1)).isoformat()],
                          "weather_code": [3, 95], "wind_gusts_10m_max": [20, 90],
                          "temperature_2m_max": [10, 12], "temperature_2m_min": [2, 4]}}
    web = Web(forecast=forecast)
    alerts, notes = made(web, country="Germany")
    fresh = await alerts.check()
    assert [a["event"] for a in fresh] == ["Thunderstorms", "Very strong wind (gusts near 90 km/h)"]
    assert all(url == wa.FORECAST_URL for url, _, _ in web.asked), "no US feed for a German city"
    assert "from the forecast, not an official warning" in notes.sent[0]["body"]
    assert notes.sent[0]["priority"] == "high"
    assert from_forecast({"daily": {"time": [today.isoformat()], "weather_code": [61]}}) == []


async def test_asked_answers_and_an_unreachable_service_is_said(made, settings_store):
    alerts, notes = made(Web())
    assert await alerts.answer() == "No official weather alerts for your area right now."
    down, _ = made(Web(fail_nws=True))
    assert (await down.answer()).startswith("I couldn't check: the weather service didn't answer")
    await settings_store.patch(wa.SETTING, {"on": False}, actor="test")
    assert "Weather alerts are off" in await alerts.answer()
    assert notes.sent == [], "asking doesn't make a notification"


async def test_no_city_no_request(made):
    web = Web()
    alerts, _ = made(web)
    alerts.services["weather"] = None
    assert await alerts.check() == [] and web.asked == []
    assert "I don't know your city yet" in await alerts.answer()


def test_said_instantly():
    from backend.ai.tools.weather_alert_tools import weather_alert_said

    for said in ("any weather alerts?", "are there any weather warnings for today", "check the weather alerts",
                 "is there a tornado warning", "any storm warning tonight?"):
        assert weather_alert_said(said) == ("weather_alerts", {"action": "check"}), said
    assert weather_alert_said("turn off weather alerts") == ("weather_alerts", {"action": "off"})
    assert weather_alert_said("switch on weather alerts") == ("weather_alerts", {"action": "on"})
    assert weather_alert_said("what's the weather") is None
    assert weather_alert_said("write a weather alerts app") is None


async def test_the_weather_answer_carries_a_warning_thats_out(made):
    from backend.ai.tools import web_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    alerts, _ = made(Web(nws={"features": [_feature("w1", "Winter Storm Warning")]}))
    await alerts.check(announce=False)

    class Weather:
        async def current(self, place=None):
            return {"ok": True, "location": "Springfield, United States", "summary": "Springfield: snow, -3°C",
                    "conditions": "snow", "temperature": -3, "feels_like": -8, "humidity": 90, "wind_speed": 20,
                    "unit": "°C", "forecast": [], "sunrise": None, "sunset": None}

    registry = ToolRegistry(ToolContext(weather=Weather(), weather_alerts=alerts))
    web_tools.register(registry)
    result = await registry.get("weather").handler(registry.context)
    assert result.ok and "⚠️ Winter Storm Warning until" in result.message
    elsewhere = await registry.get("weather").handler(registry.context, location="Paris")
    assert "Winter Storm" not in elsewhere.message, "another city's weather doesn't get this city's warning"
