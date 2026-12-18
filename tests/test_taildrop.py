"""Sending files to the owner's own devices over Tailscale.

The guard that matters most here is the address check. "Send this to my
phone" resolving to the wrong destination would mean quietly copying private
files somewhere they should not go, so a send can only ever target a
Tailscale address.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.integrations.taildrop import Device, Taildrop, _first_ip, _is_tailnet


class _Settings:
    DATA_DIR = Path(".")


@pytest.fixture
def taildrop(monkeypatch):
    """Tailscale's CLI is stood in for (2.1.1): the tests pass on a machine without it, and never send anything
    for real on one with it."""
    monkeypatch.setattr(Taildrop, "executable", property(lambda self: Path("tailscale-for-tests")))

    async def never(*args, **kwargs):
        raise AssertionError("the real tailscale CLI isn't run in tests")

    made = Taildrop(_Settings())
    monkeypatch.setattr(made, "_run", never)
    return made


# -------------------------------------------------------------- addresses
def test_tailnet_addresses_are_recognised():
    assert _is_tailnet("100.64.0.10")
    assert _is_tailnet("100.64.0.20")
    assert _is_tailnet("fd7a:115c:a1e0::5501:3df7")


def test_everything_else_is_refused():
    """A send must never leave the tailnet."""
    for address in ("192.168.1.5", "8.8.8.8", "10.0.0.1", "127.0.0.1",
                    "100.63.255.255", "100.128.0.1", "2001:db8::1",
                    "", "not-an-ip", "localhost"):
        assert not _is_tailnet(address), address


def test_ipv4_is_preferred_when_a_device_has_both():
    node = {"TailscaleIPs": ["fd7a:115c:a1e0::1", "100.64.0.20"]}
    assert _first_ip(node) == "100.64.0.20"


def test_a_device_with_no_address_yields_nothing():
    assert _first_ip({}) == ""
    assert _first_ip({"TailscaleIPs": []}) == ""


# ---------------------------------------------------------------- devices
@pytest.fixture
def stocked(taildrop, monkeypatch):
    devices = [
        Device("DESKTOP-EXAMPLE", "windows", "100.64.0.10", True, is_self=True),
        Device("localhost", "iOS", "100.64.0.20", True),
    ]

    async def fake(online_only=True):
        return devices

    monkeypatch.setattr(taildrop, "devices", fake)
    return taildrop


@pytest.mark.asyncio
async def test_a_phone_is_found_by_its_operating_system(stocked):
    """This phone's hostname is literally "localhost", so matching on the
    name is both useless and alarming. The OS is what identifies it."""
    for wanted in ("phone", "my phone", "iphone", "mobile"):
        found = await stocked.find_device(wanted)
        assert found is not None, wanted
        assert found.address == "100.64.0.20"


@pytest.mark.asyncio
async def test_a_device_can_be_named_exactly(stocked):
    found = await stocked.find_device("100.64.0.20")
    assert found is not None and found.os == "iOS"


@pytest.mark.asyncio
async def test_this_machine_is_never_a_destination(stocked):
    """Sending a file to the machine it is already on is always a mistake."""
    found = await stocked.find_device("DESKTOP-EXAMPLE")
    assert found is None


@pytest.mark.asyncio
async def test_an_unknown_device_is_not_guessed_at(stocked):
    assert await stocked.find_device("the printer") is None
    assert await stocked.find_device("") is None


# ----------------------------------------------------------------- sending
@pytest.mark.asyncio
async def test_sending_a_missing_file_fails_clearly(stocked, tmp_path):
    result = await stocked.send(tmp_path / "nope.png", "phone")
    assert not result["ok"]
    assert "not a file" in result["detail"]


@pytest.mark.asyncio
async def test_sending_a_directory_is_refused(stocked, tmp_path):
    result = await stocked.send(tmp_path, "phone")
    assert not result["ok"]


@pytest.mark.asyncio
async def test_an_unknown_device_lists_what_is_online(stocked, tmp_path):
    target = tmp_path / "a.png"
    target.write_bytes(b"x")
    result = await stocked.send(target, "nonexistent-device")
    assert not result["ok"]
    assert "localhost" in result["detail"], "say what could be sent to instead"


@pytest.mark.asyncio
async def test_a_device_outside_the_tailnet_is_refused(taildrop, tmp_path, monkeypatch):
    """The guard behind everything else: even if resolution went wrong, the
    copy must not go to a non-Tailscale address."""
    async def fake(online_only=True):
        return [Device("spoofed", "linux", "8.8.8.8", True)]

    monkeypatch.setattr(taildrop, "devices", fake)
    target = tmp_path / "a.png"
    target.write_bytes(b"x")

    result = await taildrop.send(target, "spoofed")
    assert not result["ok"]
    assert "not a Tailscale address" in result["detail"]


@pytest.mark.asyncio
async def test_sending_several_reports_each(stocked, tmp_path, monkeypatch):
    """A partial send is worth knowing the shape of, so one failure does not
    hide the rest."""
    good = tmp_path / "a.png"
    good.write_bytes(b"x")
    missing = tmp_path / "gone.png"

    async def fake_send(path, device):
        return {"ok": Path(path).exists(), "detail": "", "device": {"name": "p"}}

    monkeypatch.setattr(stocked, "send", fake_send)
    result = await stocked.send_many([good, missing], "phone")
    assert result["sent"] == 1
    assert result["total"] == 2
    assert result["ok"] is False


def test_availability_is_honest_when_tailscale_is_absent(taildrop, monkeypatch):
    monkeypatch.setattr(type(taildrop), "executable", property(lambda self: None))
    state = taildrop.availability()
    assert state["available"] is False
    assert "not installed" in state["detail"]


# ------------------------------------------------- choosing what to send
def test_image_names_are_readable():
    """"Sent 623530011" tells nobody anything. The seed is the first all-digit part, and the
    palette before it may contain hyphens of its own, so splitting from the left guesses wrong."""
    from backend.business.service import describe_name

    assert describe_name("ember-mesh-623550-1290x2796.png") == "Ember mesh"
    assert describe_name("midnight-harbour-aurora-623480-1290x2796.png") == "Midnight Harbour aurora"
    # Nothing numeric: fall back to the stem rather than an empty string.
    assert describe_name("something-odd.png") == "Something Odd"


def _made(tmp_path, names):
    """A stand-in image maker holding these files, newest first."""
    import os
    import time

    folder = tmp_path / "images"
    folder.mkdir(exist_ok=True)
    now = time.time()
    for age, name in enumerate(names):
        path = folder / name
        path.write_bytes(b"png")
        os.utime(path, (now - (age + 1) * 300, now - (age + 1) * 300))

    from backend.business.service import BusinessService

    class _Settings:
        DATA_DIR = tmp_path

    return BusinessService(_Settings())


@pytest.mark.asyncio
async def test_those_images_means_the_last_batch(tmp_path):
    """"Send those images to my phone" right after making some: the newest batch, not every
    image ever made, and not the same one picture every time."""
    import os
    import time

    from backend.ai.tools import build_registry

    service = _made(tmp_path, ["old-mesh-000001-1290x2796.png"])
    now = time.time()
    for index in range(3):
        path = tmp_path / "images" / f"ember-flow-00001{index}-1290x2796.png"
        path.write_bytes(b"png")
        os.utime(path, (now + index, now + index))
    seen = []

    class _Taildrop:
        async def send_many(self, paths, device):
            seen.extend(p.name for p in paths)
            return {"ok": True, "sent": len(paths), "total": len(paths),
                    "results": [{"ok": True, "device": {"name": "phone"}}]}

    registry = build_registry({"business": service, "taildrop": _Taildrop()})
    result = await registry.get("send_images_to_phone").handler(registry.context)
    assert result.ok, result.message
    assert sorted(seen) == [f"ember-flow-00001{i}-1290x2796.png" for i in range(3)]
    assert "Ember flow" in result.message


@pytest.mark.asyncio
async def test_a_named_image_is_respected_and_others_are_refused(tmp_path):
    from backend.ai.tools import build_registry

    service = _made(tmp_path, ["alpha-mesh-000001-1290x2796.png", "beta-mesh-000002-1290x2796.png"])
    seen = []

    class _Taildrop:
        async def send_many(self, paths, device):
            seen.extend(p.name for p in paths)
            return {"ok": True, "sent": len(paths), "total": len(paths),
                    "results": [{"ok": True, "device": {"name": "phone"}}]}

    registry = build_registry({"business": service, "taildrop": _Taildrop()})
    tool = registry.get("send_images_to_phone")
    assert (await tool.handler(registry.context, name="beta-mesh-000002-1290x2796.png")).ok
    assert seen == ["beta-mesh-000002-1290x2796.png"]
    # Only a plain file name inside the images folder: never a path somewhere else.
    for sneaky in ("../secret.png", "C:/Windows/win.png", "nope.png"):
        assert not (await tool.handler(registry.context, name=sneaky)).ok
    assert seen == ["beta-mesh-000002-1290x2796.png"]


def test_sending_images_from_the_image_maker(tmp_path, monkeypatch):
    """The Image maker panel's "send to my phone": the chosen pictures go to the chosen device,
    6 at most, and a name that isn't one of its images is a 404, not a file from elsewhere."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import business_routes
    from backend.api.deps import current_user

    names = [f"dusk-mesh-0000{i:02}-1290x2796.png" for i in range(9)]
    service = _made(tmp_path, names)
    sent = {}

    async def send_many(paths, device):
        sent.update(paths=[p.name for p in paths], device=device)
        return {"ok": True, "sent": len(paths), "total": len(paths)}

    from types import SimpleNamespace

    services = {"business": service, "taildrop": SimpleNamespace(send_many=send_many)}
    monkeypatch.setattr(business_routes.container, "get", lambda name: services.get(name))
    app = FastAPI()
    app.include_router(business_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    done = client.post("/api/business/send-images", json={"names": names[:3], "device": "phone"})
    assert done.status_code == 200 and done.json()["sent"] == 3
    assert sent == {"paths": names[:3], "device": "phone"}
    client.post("/api/business/send-images", json={"names": names, "device": "phone"})
    assert len(sent["paths"]) == 6
    assert client.post("/api/business/send-images",
                       json={"names": ["../../.env"], "device": "phone"}).status_code == 404
    assert client.get("/api/business/images/..%2F..%2F.env").status_code == 404
    assert client.get(f"/api/business/images/{names[0]}").status_code == 200
