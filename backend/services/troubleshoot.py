"""Finding out what's wrong with the PC or an app, and the fixes the owner OKs.

The owner's rule (2026-12-04): find the cause -- Windows' error logs, what's
running, what starts with Windows -- tell them, and ASK before fixing: closing
an app or turning off a startup item always waits for their yes.

Everything here reads, except `restart_app` and `set_startup`, which the tools
put behind a confirmation.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import struct
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, List, Optional

from .peripherals import best_match, powershell_json

logger = logging.getLogger("jarvis.troubleshoot")


# =====================================================================================
# apps
# =====================================================================================
def hung_windows() -> Dict[int, List[str]]:
    """pid -> titles of its visible windows that Windows says aren't responding."""
    user32 = ctypes.windll.user32
    found: Dict[int, List[str]] = {}
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.IsHungAppWindow(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            length = user32.GetWindowTextLengthW(hwnd)
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            found.setdefault(pid.value, []).append(buffer.value)
        return True

    user32.EnumWindows(proc(each), 0)
    return found


def _processes(name: str) -> List[Any]:
    import psutil

    wanted = name.lower().strip()
    if wanted.endswith(".exe"):
        wanted = wanted[:-4]
    out = []
    for p in psutil.process_iter(["pid", "name", "exe"]):
        n = (p.info.get("name") or "").lower()
        base = n[:-4] if n.endswith(".exe") else n
        if base == wanted or (len(wanted) >= 3 and wanted in base):
            out.append(p)
    return out


async def recent_crashes(name: str = "", days: int = 7, limit: int = 10) -> List[Dict[str, Any]]:
    """Application crashes (event 1000) and hangs (1002) from Windows' log, newest first."""
    seconds = max(1, int(days)) * 86400 * 1000
    # In @( … ): with no crashes on record (the usual case) Get-WinEvent ends in an error even when
    # told to be quiet, and "no crashes" was logged as "PowerShell failed" each time an app closed.
    script = (
        "@(Get-WinEvent -FilterXml \"<QueryList><Query Id='0' Path='Application'><Select Path='Application'>"
        f"*[System[(EventID=1000 or EventID=1002) and TimeCreated[timediff(@SystemTime) &lt;= {seconds}]]]"
        "</Select></Query></QueryList>\" -MaxEvents 200 -ErrorAction SilentlyContinue) | ForEach-Object { "
        "[pscustomobject]@{ when = $_.TimeCreated.ToString('o'); kind = $(if ($_.Id -eq 1002) {'stopped responding'} "
        "else {'crashed'}); app = [string]$_.Properties[0].Value; detail = ($_.Message -split \"`n\")[0] } }")
    try:
        rows = await powershell_json(script, timeout=60)
    except Exception as exc:
        logger.info("couldn't read the event log: %s", exc)
        return []
    wanted = name.lower().replace(".exe", "")
    rows = [{**r, "detail": str(r.get("detail") or "").strip()} for r in rows
            if not wanted or wanted in str(r.get("app") or "").lower()]
    return rows[:limit]


async def app_health(name: str) -> Dict[str, Any]:
    """Is it running, responding, how heavy is it, and has it crashed lately."""
    import psutil

    found = await asyncio.to_thread(_processes, name)
    hung = await asyncio.to_thread(hung_windows)
    for p in found:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    await asyncio.sleep(1.0)
    processes = []
    for p in found:
        try:
            with p.oneshot():
                processes.append({"pid": p.pid, "name": p.name(), "cpu": round(p.cpu_percent(None) / psutil.cpu_count(), 1),
                                  "memory_mb": round(p.memory_info().rss / 2**20), "responding": p.pid not in hung,
                                  "exe": p.info.get("exe") or ""})
        except Exception:
            continue
    return {"app": name, "running": bool(processes), "processes": processes,
            "not_responding": [p for p in processes if not p["responding"]],
            "crashes": await recent_crashes(name, days=7, limit=5)}


async def restart_app(name: str) -> Dict[str, Any]:
    """Close every process of an app and open it again from the same program file."""
    import psutil

    found = await asyncio.to_thread(_processes, name)
    if not found:
        raise LookupError(f"{name} isn't running.")
    exe = next((p.info.get("exe") for p in found if p.info.get("exe")), "")
    for p in found:
        try:
            p.terminate()
        except Exception:
            pass
    gone, alive = await asyncio.to_thread(psutil.wait_procs, found, 5)
    for p in alive:
        try:
            p.kill()
        except Exception:
            pass
    if not exe:
        return {"app": name, "closed": True, "reopened": False}
    os.startfile(exe)                                     # opens it as the owner would
    for _ in range(20):
        await asyncio.sleep(0.5)
        if await asyncio.to_thread(_processes, Path(exe).stem):
            return {"app": name, "closed": True, "reopened": True, "exe": exe}
    return {"app": name, "closed": True, "reopened": False, "exe": exe}


async def checkup() -> Dict[str, Any]:
    """What could be making the PC slow or misbehave, right now."""
    import psutil

    for p in psutil.process_iter():
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    await asyncio.sleep(1.0)
    cores = psutil.cpu_count() or 1
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            procs.append({"name": p.info["name"], "cpu": round(p.cpu_percent(None) / cores, 1),
                          "memory_mb": round((p.info["memory_info"].rss if p.info["memory_info"] else 0) / 2**20)})
        except Exception:
            continue
    hung = await asyncio.to_thread(hung_windows)
    names = {}
    for pid in hung:
        try:
            names[pid] = psutil.Process(pid).name()
        except Exception:
            names[pid] = str(pid)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    startup = await startup_items()
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "memory_percent": memory.percent,
        "disk_free_gb": round(disk.free / 2**30, 1), "disk_percent": disk.percent,
        "up_for_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
        "top_cpu": sorted(procs, key=lambda p: -p["cpu"])[:5],
        "top_memory": sorted(procs, key=lambda p: -p["memory_mb"])[:5],
        "not_responding": [{"app": names.get(pid, str(pid)), "windows": titles} for pid, titles in hung.items()],
        "crashes_today": await recent_crashes(days=1, limit=8),
        "startup_on": len([s for s in startup if s["enabled"]]),
    }


# =====================================================================================
# startup apps
# =====================================================================================
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def _startup_folders() -> List[tuple]:
    appdata = os.environ.get("APPDATA", "")
    programdata = os.environ.get("PROGRAMDATA", "")
    return [("user", Path(appdata) / r"Microsoft\Windows\Start Menu\Programs\Startup"),
            ("all users", Path(programdata) / r"Microsoft\Windows\Start Menu\Programs\StartUp")]


def _approved(hive, sub: str, name: str) -> Optional[bool]:
    import winreg

    try:
        with winreg.OpenKey(hive, _APPROVED + "\\" + sub) as key:
            data, _ = winreg.QueryValueEx(key, name)
        return bool(data) and data[0] in (0x02, 0x06)
    except OSError:
        return None


def _startup_items() -> List[Dict[str, Any]]:
    import winreg

    items: List[Dict[str, Any]] = []
    for hive, scope in ((winreg.HKEY_CURRENT_USER, "user"), (winreg.HKEY_LOCAL_MACHINE, "all users")):
        for path, sub in ((_RUN, "Run"), (r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Run32")):
            try:
                with winreg.OpenKey(hive, path) as key:
                    for i in range(winreg.QueryInfoKey(key)[1]):
                        name, command, _ = winreg.EnumValue(key, i)
                        state = _approved(hive, sub, name)
                        items.append({"name": name, "command": str(command)[:200], "scope": scope,
                                      "kind": "registry", "sub": sub, "enabled": state is not False})
            except OSError:
                continue
    for scope, folder in _startup_folders():
        hive = winreg.HKEY_CURRENT_USER if scope == "user" else winreg.HKEY_LOCAL_MACHINE
        if folder.is_dir():
            for f in folder.iterdir():
                if f.name.lower() == "desktop.ini":
                    continue
                state = _approved(hive, "StartupFolder", f.name)
                items.append({"name": f.stem, "file": f.name, "command": str(f), "scope": scope,
                              "kind": "folder", "sub": "StartupFolder", "enabled": state is not False})
    return items


async def startup_items() -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_startup_items)


def approved_value(enabled: bool) -> bytes:
    """What Task Manager writes: 02 + zeros when on; 03 + the time it was turned off when off."""
    if enabled:
        return bytes([0x02]) + bytes(11)
    filetime = int((time.time() + 11644473600) * 10_000_000)
    return bytes([0x03, 0, 0, 0]) + struct.pack("<Q", filetime)


def _set_startup(item: Dict[str, Any], enabled: bool) -> None:
    import winreg

    hive = winreg.HKEY_CURRENT_USER if item["scope"] == "user" else winreg.HKEY_LOCAL_MACHINE
    value = item.get("file") or item["name"]
    try:
        with winreg.CreateKeyEx(hive, _APPROVED + "\\" + item["sub"], 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, value, 0, winreg.REG_BINARY, approved_value(enabled))
    except PermissionError:
        raise PermissionError(f"“{item['name']}” starts for every user on this PC, so changing it needs an "
                              "administrator. Turn it off in Task Manager → Startup apps instead.")


async def set_startup(name: str, enabled: bool) -> Dict[str, Any]:
    items = await startup_items()
    chosen = best_match(name, [i["name"] for i in items])
    if chosen is None:
        raise LookupError(f"Nothing called “{name}” starts with Windows. Startup apps: "
                          + ", ".join(i["name"] for i in items) + ".")
    item = next(i for i in items if i["name"] == chosen)
    if item["enabled"] == enabled:
        return {"name": chosen, "enabled": enabled, "changed": False}
    await asyncio.to_thread(_set_startup, item, enabled)
    after = next((i for i in await startup_items() if i["name"] == chosen), item)
    return {"name": chosen, "enabled": after["enabled"], "changed": after["enabled"] == enabled}
