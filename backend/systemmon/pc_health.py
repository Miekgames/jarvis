"""PC health (3.0, the owner's list 22): "how's my PC's health?" in plain words.

The live numbers come from the metrics service (systemmon/metrics.py, a sample every few seconds). This turns them
into findings, each with what to do about it:

  * the main drive filling up;
  * memory or the processor busy for the last few minutes, not just this second, and which apps use the most;
  * a hot graphics card;
  * Windows waiting for a restart to finish an update;
  * a drive that Windows itself reports as unhealthy;
  * a low battery, or a PC that hasn't restarted in a week.

What isn't measured is said, not guessed: Windows doesn't give apps the processor's temperature without extra
software, so the stats panel says "not reported". It only reads: nothing is closed, deleted or changed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import now_iso

logger = logging.getLogger("jarvis.pc_health")

ACT, WATCH = "act", "watch"
_DRIVES_KEEP_S = 1800.0
_drives: Tuple[float, List[Dict[str, str]]] = (0.0, [])


def _gb(value: float) -> str:
    return f"{value:.0f} GB" if value >= 10 else f"{value:.1f} GB"


def _names(apps: List[Tuple[str, float]], unit: str) -> str:
    shown = [f"{name} ({amount:.1f} {unit})" if unit == "GB" else f"{name} ({amount:.0f}%)" for name, amount in apps[:3]]
    return ", ".join(shown)


def _average(recent: List[Dict[str, Any]], key: str) -> Optional[float]:
    values = [r.get(key) for r in recent if isinstance(r.get(key), (int, float))]
    return sum(values) / len(values) if len(values) >= 3 else None


def findings_from(latest: Dict[str, Any], recent: List[Dict[str, Any]], *,
                  top_memory: Optional[List[Tuple[str, float]]] = None,
                  top_cpu: Optional[List[Tuple[str, float]]] = None,
                  reboot_pending: bool = False,
                  drives: Optional[List[Dict[str, str]]] = None) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []

    def add(level: str, what: str, do: str, key: str) -> None:
        found.append({"level": level, "what": what, "do": do, "key": key})

    free, total = latest.get("disk_free_gb"), latest.get("disk_total_gb")
    if isinstance(free, (int, float)) and total:
        share = free / total * 100
        if free < 10 or share < 5:
            add(ACT, f"The main drive is nearly full: {_gb(free)} free of {_gb(total)}.",
                "Empty the Recycle Bin, or say “find duplicate files”: Windows slows down when its drive is this full.",
                "disk")
        elif free < 30 or share < 12:
            add(WATCH, f"The main drive has {_gb(free)} free of {_gb(total)} ({share:.0f}%).",
                "Worth clearing some space soon: say “find duplicate files”.", "disk")

    memory = _average(recent, "mem")
    if memory is not None and memory >= 90:
        used, whole = latest.get("mem_used_gb"), latest.get("mem_total_gb")
        amount = f" ({used:.1f} of {whole:.0f} GB)" if used and whole else ""
        apps = f"Using the most: {_names(top_memory, 'GB')}. Closing one of those frees the most." if top_memory else \
            "Closing apps you aren't using frees it."
        add(ACT if memory >= 96 else WATCH,
            f"Memory has been {memory:.0f}% full{amount} for the last few minutes, which slows things down.", apps,
            "memory")

    busy = _average(recent, "cpu")
    if busy is not None and busy >= 85:
        apps = f"Busiest: {_names(top_cpu, '%')}." if top_cpu else "Say “what's using my CPU?” to see which app."
        add(WATCH, f"The processor has been {busy:.0f}% busy for the last few minutes.", apps, "cpu")

    heat = latest.get("gpu_temp")
    if isinstance(heat, (int, float)):
        if heat >= 85:
            add(ACT, f"The graphics card is at {heat:.0f}°C, which is hot.",
                "Check that its fans spin and the case has airflow; most cards slow themselves down when this hot.",
                "gpu_temp")
        elif heat >= 78:
            add(WATCH, f"The graphics card is warm, at {heat:.0f}°C.",
                "Fine during a game; if it's this warm doing nothing, check the fans and dust.", "gpu_temp")

    if reboot_pending:
        add(WATCH, "Windows is waiting for a restart to finish installing an update.",
            "Restart when it suits you; the nightly restart does it too, if it's on.", "update")

    for drive in drives or []:
        status = (drive.get("health") or "").strip()
        if status and status.lower() != "healthy":
            add(ACT, f"Windows reports the drive “{drive.get('name') or 'a drive'}” as {status.lower()}.",
                "Back up what's on it soon and check it with its maker's tool: a drive that reports problems can fail.",
                "drive")

    battery, plugged = latest.get("battery"), latest.get("power_plugged")
    if isinstance(battery, (int, float)) and battery < 20 and plugged is False:
        add(WATCH, f"The battery is at {battery:.0f}%.", "Plug it in soon.", "battery")

    up = latest.get("uptime_seconds")
    if isinstance(up, (int, float)) and up > 7 * 86400:
        add(WATCH, f"The PC hasn't restarted in {int(up // 86400)} days.",
            "A restart clears out memory and finishes updates.", "uptime")

    found.sort(key=lambda f: 0 if f["level"] == ACT else 1)
    return found


def summary(found: List[Dict[str, str]]) -> str:
    if not found:
        return "Your PC looks healthy: nothing needs doing."
    act = sum(1 for f in found if f["level"] == ACT)
    if act:
        return f"{act} thing{'s' if act != 1 else ''} on your PC need{'s' if act == 1 else ''} doing" + (
            f", and {len(found) - act} to keep an eye on." if len(found) > act else ".")
    return f"Nothing urgent; {len(found)} thing{'s' if len(found) != 1 else ''} to keep an eye on."


def stats_line(latest: Dict[str, Any]) -> str:
    parts = []
    if isinstance(latest.get("cpu"), (int, float)):
        parts.append(f"processor {latest['cpu']:.0f}%")
    if isinstance(latest.get("mem"), (int, float)):
        used, whole = latest.get("mem_used_gb"), latest.get("mem_total_gb")
        parts.append(f"memory {latest['mem']:.0f}%" + (f" ({used:.1f} of {whole:.0f} GB)" if used and whole else ""))
    if isinstance(latest.get("gpu"), (int, float)):
        heat = latest.get("gpu_temp")
        parts.append(f"graphics card {latest['gpu']:.0f}%" + (f" at {heat:.0f}°C" if heat is not None else ""))
    if latest.get("gpu_mem_used_gb") is not None and latest.get("gpu_mem_total_gb"):
        parts.append(f"video memory {latest['gpu_mem_used_gb']:.1f} of {latest['gpu_mem_total_gb']:.0f} GB")
    if latest.get("disk_free_gb") is not None and latest.get("disk_total_gb"):
        parts.append(f"main drive {_gb(latest['disk_free_gb'])} free of {_gb(latest['disk_total_gb'])}")
    up = latest.get("uptime_seconds")
    if isinstance(up, (int, float)):
        days, hours = int(up // 86400), int(up % 86400 // 3600)
        parts.append(f"on for {days} day{'s' if days != 1 else ''} {hours} h" if days else f"on for {hours} h")
    return ", ".join(parts)


# -- what the checks read (each one stubbed in tests) ---------------------------------------------------------------
_WINDOWS_OWN = {"system idle process", "idle", "system", "registry", "memory compression", "memcompression",
                "svchost", "dwm", "csrss", "lsass", "services", "wininit", "winlogon", "smss", "fontdrvhost",
                "msmpeng", "audiodg", "secure system"}


def top_apps(count: int = 3) -> Tuple[List[Tuple[str, float]], List[Tuple[str, float]]]:
    """The apps using the most memory (GB) and processor (%), with an app's processes added together."""
    try:
        import psutil
    except ImportError:
        return [], []
    processes = []
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            proc.cpu_percent(None)
            processes.append(proc)
        except Exception:
            continue
    time.sleep(0.5)
    memory: Dict[str, float] = {}
    cpu: Dict[str, float] = {}
    cores = psutil.cpu_count() or 1
    for proc in processes:
        try:
            name = (proc.info.get("name") or "").rsplit(".exe", 1)[0] or "?"
            if name.lower() in _WINDOWS_OWN:
                continue                                    # parts of Windows, not apps anyone can close
            info = proc.info.get("memory_info")
            memory[name] = memory.get(name, 0.0) + ((info.rss if info else 0) / 1_073_741_824)
            cpu[name] = cpu.get(name, 0.0) + proc.cpu_percent(None) / cores
        except Exception:
            continue
    by_memory = sorted(memory.items(), key=lambda kv: kv[1], reverse=True)[:count]
    by_cpu = [kv for kv in sorted(cpu.items(), key=lambda kv: kv[1], reverse=True)[:count] if kv[1] >= 1]
    return by_memory, by_cpu


def restart_pending() -> bool:
    """Windows waiting for a restart to finish an update (read from the registry, never written)."""
    if sys.platform != "win32":
        return False
    import winreg
    for path in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
                 r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending"):
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path))
            return True
        except OSError:
            continue
    return False


def drive_health() -> List[Dict[str, str]]:
    """Each drive's health as Windows reports it (Get-PhysicalDisk), kept for half an hour."""
    global _drives
    if sys.platform != "win32":
        return []
    if _drives[1] and time.monotonic() - _drives[0] < _DRIVES_KEEP_S:
        return _drives[1]
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-PhysicalDisk | Select-Object FriendlyName,HealthStatus | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        found = json.loads(result.stdout or "[]")
    except Exception:
        logger.debug("drive health couldn't be read", exc_info=True)
        return []
    if isinstance(found, dict):
        found = [found]
    drives = [{"name": str(d.get("FriendlyName") or ""), "health": str(d.get("HealthStatus") or "")}
              for d in found if isinstance(d, dict)]
    _drives = (time.monotonic(), drives)
    return drives


async def check(services: Dict[str, Any]) -> Dict[str, Any]:
    """The whole check: findings, what to do, and the numbers right now."""
    from .. import __version__

    metrics = services.get("metrics")
    latest = metrics.latest() if metrics is not None else {}
    recent = metrics.recent(40) if metrics is not None else []
    (top_memory, top_cpu), pending, drives = await asyncio.gather(
        asyncio.to_thread(top_apps), asyncio.to_thread(restart_pending), asyncio.to_thread(drive_health))
    found = findings_from(latest or {}, recent or [], top_memory=top_memory, top_cpu=top_cpu,
                          reboot_pending=pending, drives=drives)
    return {
        "summary": summary(found),
        "findings": found,
        "now": stats_line(latest or {}),
        "drives": drives,
        "processor_temperature": "not reported by Windows" if not (latest or {}).get("temps") else "measured",
        "version": __version__,
        "checked_at": now_iso(),
    }
