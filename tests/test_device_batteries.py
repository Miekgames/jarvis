"""Device batteries (3.0, the owner's list 47). Pretend readers only: no real device is ever read in a test."""
from __future__ import annotations

from datetime import date

from backend.ai.tools.battery_tools import battery_said
from backend.services.device_batteries import DeviceBatteries, clean_name, is_low, line


def _bt(name, percent, connected=True, kind="bluetooth"):
    return {"name": name, "kind": kind, "percent": percent, "charging": None, "connected": connected}


DEVICES = [_bt("Sound Pro Headphones", 42), _bt("Desk Mouse", 9), _bt("Old Earbuds", 5, connected=False),
           _bt("Pretend Phone", 64, kind="phone"),
           {"name": "Xbox controller", "kind": "controller", "percent": None, "level": "low", "charging": False}]


def _batteries(settings_store, devices=DEVICES, day=date(2026, 12, 23), notes=None):
    async def reader():
        return [dict(d) for d in devices]
    services = {"settings_store": settings_store}
    if notes is not None:
        services["notifications"] = notes
    return DeviceBatteries(services, readers=[reader], today=lambda: day)


def test_names_and_lines():
    assert clean_name("Sound Pro Hands-Free AG") == "Sound Pro" and clean_name("Pretend Phone Hands-Free HF") == "Pretend Phone"
    assert line(DEVICES[0]) == "Sound Pro Headphones: 42%"
    assert line(DEVICES[1]) == "Desk Mouse: 9% — low"
    assert line(DEVICES[2]) == "Old Earbuds: not connected right now" and not is_low(DEVICES[2]), "a stale level"
    assert line(DEVICES[4]) == "Xbox controller: low"
    assert not is_low({"name": "PC", "kind": "pc", "percent": 5, "charging": True})


def test_said_instantly():
    assert battery_said("battery levels") == ("device_batteries", {})
    assert battery_said("check my batteries") == ("device_batteries", {})
    assert battery_said("how much battery do my headphones have?") == ("device_batteries", {"name": "headphones"})
    assert battery_said("is my controller charged") == ("device_batteries", {"name": "controller"})
    assert battery_said("what's my mouse battery") == ("device_batteries", {"name": "mouse"})
    assert battery_said("how much battery does my phone have left") == ("device_batteries", {"name": "phone"})
    assert battery_said("turn off battery warnings") == ("device_batteries", {"warnings": "off"})
    assert battery_said("is the volume low") is None and battery_said("is my phone charging cable here") is None


async def test_the_tool(settings_store):
    from backend.ai.tools import battery_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(device_batteries=_batteries(settings_store)))
    battery_tools.register(registry)
    run = registry.get("device_batteries").handler
    every = await run(registry.context)
    assert every.message.splitlines() == ["- Sound Pro Headphones: 42%", "- Desk Mouse: 9% — low", "- Pretend Phone: 64%",
                                          "- Xbox controller: low", "- Old Earbuds: not connected right now"]
    assert (await run(registry.context, name="headphones")).message == "Sound Pro Headphones: 42%."
    assert (await run(registry.context, name="my phone")).message == "Pretend Phone: 64%."
    assert (await run(registry.context, name="earbuds")).message == \
        "Old Earbuds isn't connected right now, so I can't see its battery."
    assert "controller: low" in (await run(registry.context, name="controller")).message
    assert not (await run(registry.context, name="toaster")).ok


async def test_no_phone_connected(settings_store):
    from backend.ai.tools import battery_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(device_batteries=_batteries(settings_store, devices=DEVICES[:2])))
    battery_tools.register(registry)
    phone = await registry.get("device_batteries").handler(registry.context, name="phone")
    assert phone.ok and phone.message.startswith("I can only see your phone's battery while it's connected")


async def test_a_heads_up_once_a_day_and_never_when_off(settings_store):
    told = []

    class Notes:
        async def create(self, title, body="", **kw):
            told.append(title)

    batteries = _batteries(settings_store, notes=Notes())
    assert await batteries.check() == ["Desk Mouse battery is low (9%).", "Xbox controller battery is low."]
    assert told == ["🔋 Desk Mouse battery is low (9%).", "🔋 Xbox controller battery is low."]
    assert await batteries.check() == [], "once a day"
    tomorrow = _batteries(settings_store, day=date(2026, 12, 24), notes=Notes())
    assert len(await tomorrow.check()) == 2
    await tomorrow.set_warnings(False)
    later = _batteries(settings_store, day=date(2026, 12, 25), notes=Notes())
    assert await later.check() == []
