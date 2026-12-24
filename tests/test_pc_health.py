"""PC health and the live stats panel (3.0, the owner's list 22). Pretend readings: nothing here reads the real
registry, drives or processes."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from backend.systemmon import pc_health
from backend.systemmon.pc_health import ACT, WATCH, findings_from, stats_line, summary

ROOT = Path(__file__).resolve().parents[1]

HEALTHY = {"cpu": 12.0, "mem": 55.0, "mem_used_gb": 8.8, "mem_total_gb": 15.9, "disk": 60.0, "disk_free_gb": 190.0,
           "disk_total_gb": 475.3, "gpu": 20.0, "gpu_temp": 45.0, "gpu_mem": 30.0, "gpu_mem_used_gb": 3.6,
           "gpu_mem_total_gb": 12.0, "uptime_seconds": 3 * 3600, "battery": None, "power_plugged": None, "temps": {}}


def test_a_healthy_pc_says_so():
    found = findings_from(HEALTHY, [HEALTHY] * 5)
    assert found == []
    assert summary(found) == "Your PC looks healthy: nothing needs doing."


def test_a_full_drive_and_busy_memory_say_what_to_do_and_which_apps():
    latest = {**HEALTHY, "disk_free_gb": 6.0, "mem": 95.0, "mem_used_gb": 15.1}
    recent = [{**latest, "mem": m} for m in (94, 95, 96, 95)]
    found = findings_from(latest, recent, top_memory=[("chrome", 3.2), ("ollama", 2.4), ("Discord", 0.9)])
    keys = {f["key"]: f for f in found}
    assert keys["disk"]["level"] == ACT and "6.0 GB free of 475 GB" in keys["disk"]["what"]
    assert "find duplicate files" in keys["disk"]["do"]
    assert keys["memory"]["level"] == WATCH and "95% full (15.1 of 16 GB)" in keys["memory"]["what"]
    assert "chrome (3.2 GB)" in keys["memory"]["do"]
    assert found[0]["level"] == ACT                                     # what needs doing comes first
    assert summary(found).startswith("1 thing on your PC needs doing, and 1 to keep an eye on")


def test_one_busy_second_isnt_a_finding_but_minutes_are():
    spike = {**HEALTHY, "cpu": 99.0}
    assert findings_from(spike, [HEALTHY, HEALTHY, spike]) == []
    busy = [{**HEALTHY, "cpu": c} for c in (88, 92, 95, 90)]
    found = findings_from(spike, busy, top_cpu=[("game", 61.0)])
    assert found[0]["key"] == "cpu" and "Busiest: game (61%)" in found[0]["do"]


def test_heat_updates_drives_battery_and_uptime():
    latest = {**HEALTHY, "gpu_temp": 88.0, "battery": 12.0, "power_plugged": False, "uptime_seconds": 9 * 86400}
    found = findings_from(latest, [latest] * 3, reboot_pending=True,
                          drives=[{"name": "Samsung SSD", "health": "Healthy"}, {"name": "Old HDD", "health": "Warning"}])
    keys = {f["key"]: f for f in found}
    assert keys["gpu_temp"]["level"] == ACT and "88°C" in keys["gpu_temp"]["what"]
    assert "restart" in keys["update"]["what"]
    assert keys["drive"]["level"] == ACT and "“Old HDD” as warning" in keys["drive"]["what"]
    assert "12%" in keys["battery"]["what"]
    assert "9 days" in keys["uptime"]["what"]
    assert sum(1 for f in found if f["key"] == "drive") == 1           # the healthy drive isn't mentioned


def test_the_numbers_right_now_in_words():
    line = stats_line(HEALTHY)
    assert line == ("processor 12%, memory 55% (8.8 of 16 GB), graphics card 20% at 45°C, video memory 3.6 of 12 GB, "
                    "main drive 190 GB free of 475 GB, on for 3 h")


async def test_the_check_and_the_tools(monkeypatch):
    monkeypatch.setattr(pc_health, "top_apps", lambda count=3: ([("chrome", 3.2)], []))
    monkeypatch.setattr(pc_health, "restart_pending", lambda: True)
    monkeypatch.setattr(pc_health, "drive_health", lambda: [{"name": "SSD", "health": "Healthy"}])
    metrics = SimpleNamespace(latest=lambda: HEALTHY, recent=lambda n=40: [HEALTHY] * 5)
    result = await pc_health.check({"metrics": metrics})
    assert result["summary"].startswith("Nothing urgent; 1 thing")
    assert result["processor_temperature"] == "not reported by Windows"
    from backend import __version__
    assert result["version"] == __version__

    from backend.ai.tools import pc_health_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core.events import bus

    published = []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, source="": published.append((name, data)))
    registry = ToolRegistry(ToolContext(metrics=metrics))
    pc_health_tools.register(registry)
    said = await registry.get("pc_health").handler(registry.context)
    assert said.ok and "Windows is waiting for a restart" in said.message and "Right now: processor 12%" in said.message
    shown = await registry.get("pc_stats_panel").handler(registry.context, on=False)
    assert shown.ok and published[-1] == ("ui.open_panel", {"panel": "pcstats", "on": False})


def test_the_phrases_bring_the_tools():
    from backend.ai.tools.registry import _PC_HEALTH, _PC_STATS

    for said in ("how's my PC's health?", "is my computer ok", "why is my PC so slow", "check my PC"):
        assert _PC_HEALTH.search(said), said
    for said in ("what's my health insurance", "check my email"):
        assert not _PC_HEALTH.search(said), said
    for said in ("show my PC stats", "hide the stats", "open the stats panel"):
        assert _PC_STATS.search(said), said


def test_the_screen_has_the_panel_with_every_reading():
    panel = (ROOT / "frontend/src/components/PcStats.tsx").read_text(encoding="utf-8")
    for name in ("'CPU'", "'GPU'", "'VRAM'", "'RAM'", "'DISK'", "NET", "UP", "JARVIS"):
        assert name in panel, name
    assert "temp not reported by Windows" in panel                  # said, not made up
    assert "/system/pc-health" in panel and "jarvis:pcstats" in panel
    assert "<PcStats />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "jarvis:pcstats" in (ROOT / "frontend/src/components/Sidebar.tsx").read_text(encoding="utf-8")
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "event.data.panel === 'pcstats'" in store


def test_metrics_give_video_memory_in_gb(monkeypatch):
    from backend.systemmon import metrics as metrics_module

    service = metrics_module.MetricsService.__new__(metrics_module.MetricsService)
    service._gpu_available = True

    class _Done:
        returncode = 0
        stdout = "NVIDIA GeForce RTX 3060, 35, 7936, 12288, 43\n"

    monkeypatch.setattr(metrics_module, "_run", lambda *a, **k: _Done())
    gpu = service._gpu()
    assert gpu["memory_used_mb"] == 7936.0 and gpu["memory_total_mb"] == 12288.0


def test_a_slow_pc_is_checked_straight_away():
    """The owner, 2026-12-20: "why is my pc going so slow right now?" went to the model."""
    from backend.ai.tools.pc_health_tools import pc_said

    for said in ("why is my pc going so slow right now?", "why is my computer so slow", "my PC is really slow",
                 "how come my laptop is lagging", "my computer is so slow right now", "why's my pc running slow today"):
        assert pc_said(said) == ("troubleshoot", {}), said
    for said in ("why is my internet slow", "slow down", "why is the game slow", "my pc is fast"):
        assert pc_said(said) is None, said
