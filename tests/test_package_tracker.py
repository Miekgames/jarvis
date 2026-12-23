"""Package tracker (3.0, the owner's list 41). Settings in a temp database; no carrier site is called."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.ai.tools.package_tools import track_said
from backend.services.package_tracker import PackageTracker, carrier_for, line, page_for


def test_carriers_from_the_number():
    assert carrier_for("1Z999AA10123456784") == "UPS"
    assert carrier_for("9400 1118 9922 3197 4284 90") == "USPS"
    assert carrier_for("TBA123456789012") == "Amazon"
    assert carrier_for("123456789012") == "FedEx"
    assert carrier_for("1234567890") == "DHL"
    assert carrier_for("HELLO123") == ""
    assert page_for("UPS", "1Z999AA10123456784") == "https://www.ups.com/track?tracknum=1Z999AA10123456784"
    assert page_for("", "123") == ""


def test_said_instantly():
    assert track_said("track 1Z999AA10123456784 as the new keyboard") == (
        "track_package", {"number": "1Z999AA10123456784", "name": "new keyboard", "carrier": ""})
    assert track_said("track package 123456789012 with FedEx") == (
        "track_package", {"number": "123456789012", "name": "", "carrier": "FedEx"})
    assert track_said("track 9400 1118 9922 3197 4284 90") == (
        "track_package", {"number": "9400111899223197428490", "name": "", "carrier": ""})
    assert track_said("track 1Z999AA10123456784 as the keyboard from Amazon") == (
        "track_package", {"number": "1Z999AA10123456784", "name": "keyboard from Amazon", "carrier": ""})
    assert track_said("track the keyboard from amazon 1Z999AA10123456784") is None, "left to the model"
    assert track_said("stop tracking the keyboard package") == ("track_package", {"action": "remove", "number": "keyboard"})
    assert track_said("track my workout") is None and track_said("track my time on homework") is None
    assert track_said("forget it") is None and track_said("stop tracking my location") is None


async def test_own_numbers_join_the_emails(settings_store):
    tracker = PackageTracker(settings_store)
    await tracker.add("1Z999AA10123456784", "new keyboard")
    await tracker.add("123456789012", "")
    from_mail = [{"key": "m1", "tracking": "1Z999AA10123456784", "carrier": "UPS", "shop": "KeyShop",
                  "status": "out for delivery", "eta": "", "order": "", "what": "Your order shipped"}]
    rows = await tracker.together(from_mail)
    assert len(rows) == 2, "the keyboard's number is shown once, with the email's status"
    keyboard = rows[0]
    assert keyboard["status"] == "out for delivery" and keyboard["label"] == "new keyboard"
    assert keyboard["link"].startswith("https://www.ups.com/track?")
    assert rows[1]["own"] and rows[1]["carrier"] == "FedEx" and rows[1]["link"].startswith("https://www.fedex.com/")
    assert line(keyboard) == "- new keyboard via UPS: out for delivery · 1Z999AA10123456784"
    gone = await tracker.remove("the keyboard")
    assert gone["tracking"] == "1Z999AA10123456784" and len(await tracker.own()) == 1


async def test_old_ones_go_after_30_days(settings_store):
    then = datetime.now(timezone.utc) - timedelta(days=31)
    old = PackageTracker(settings_store, clock=lambda: then)
    await old.add("1Z999AA10123456784", "old thing")
    assert await PackageTracker(settings_store).own() == []


async def test_the_tool(settings_store):
    from backend.ai.tools import package_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(package_tracker=PackageTracker(settings_store)))
    package_tools.register(registry)
    added = await registry.get("track_package").handler(registry.context, number="1Z999AA10123456784",
                                                         name="new keyboard")
    assert added.ok and added.meta["links"] == [{"label": "Track on UPS",
                                                  "url": "https://www.ups.com/track?tracknum=1Z999AA10123456784"}]
    unknown = await registry.get("track_package").handler(registry.context, number="AB12CD34EF56")
    assert unknown.ok and "can't tell its carrier" in unknown.message
    wrong = await registry.get("track_package").handler(registry.context, number="hello")
    assert not wrong.ok


async def test_where_are_my_packages_without_email(settings_store):
    from backend.ai.tools import personal_assistant_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    tracker = PackageTracker(settings_store)
    registry = ToolRegistry(ToolContext(package_tracker=tracker))       # no mail watching at all
    personal_assistant_tools.register(registry)
    nothing = await registry.get("packages").handler(registry.context)
    assert not nothing.ok
    await tracker.add("1Z999AA10123456784", "new keyboard")
    shown = await registry.get("packages").handler(registry.context)
    assert shown.ok and shown.message.startswith("Email isn't connected, so these are only the tracking numbers you gave me:")
    assert "- new keyboard via UPS: you added it (its status is on the carrier's page) · 1Z999AA10123456784" in shown.message
    assert shown.meta["links"] == [{"label": "Track new keyboard",
                                    "url": "https://www.ups.com/track?tracknum=1Z999AA10123456784"}]
