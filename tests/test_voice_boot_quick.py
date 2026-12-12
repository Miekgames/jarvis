"""Booting doesn't wait for the speech packages to import (it once took 73 s after a reboot)."""
import time

import pytest

from backend.voice.service import VoiceService


@pytest.mark.asyncio
async def test_the_boot_check_doesnt_wait_for_the_imports(settings, settings_store, activity, monkeypatch):
    voice = VoiceService(settings, settings_store, activity)
    probes = []

    def slow():
        probes.append(1)
        time.sleep(1.5)
        return True, True
    monkeypatch.setattr(VoiceService, "_probe", staticmethod(slow))
    started = time.monotonic()
    quick = await voice.health(quick=True)
    assert time.monotonic() - started < 1.0 and quick["status"] in ("online", "degraded")
    assert (await voice.health())["status"] == "online"           # the real answer waits for the import, once
    assert (await voice.health())["status"] == "online" and probes == [1]


@pytest.mark.asyncio
async def test_nor_does_the_health_check_at_boot(settings, settings_store, activity, db, monkeypatch):
    from backend.systemmon.health import HealthService
    voice = VoiceService(settings, settings_store, activity)

    def slow():
        time.sleep(1.5)
        return True, True
    monkeypatch.setattr(VoiceService, "_probe", staticmethod(slow))
    started = time.monotonic()
    report = await HealthService({"db": db, "voice": voice}, settings).quick_check()
    assert time.monotonic() - started < 1.0
    assert report["checks"]["voice"]["status"] in ("online", "degraded")
