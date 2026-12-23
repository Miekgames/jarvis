"""Device batteries (3.0, the owner's list 47): "battery levels", "how much battery do my headphones have?".

What Windows itself knows, only read:
- Bluetooth headphones, earbuds, controllers, mice, keyboards -- and a phone connected for calls: the battery level
  Windows shows in Settings > Bluetooth (the device property DEVPKEY_Bluetooth_Battery), read through PowerShell.
  Not every device reports one, and a device that isn't connected keeps its last level, so only connected ones count.
- Xbox controllers: XInput's battery information (empty / low / medium / full, or plugged in).
- this PC's own battery, if it has one.
A phone's battery is seen only while it's connected to this PC by Bluetooth; otherwise that's said plainly.
A heads-up comes when one is low (under 15%, or "low" for a controller), once a day each, never while it's charging.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import re
import time
from datetime import date
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("jarvis.device_batteries")

SETTING = "device_batteries"              # {"warn": bool, "told": {name: "YYYY-MM-DD"}}
LOW_PERCENT = 15
EVERY_S = 30 * 60
_BATTERY_KEY = "{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2"
_PHONE = re.compile(r"\b(?:phone|iphone|cell|mobile)\b", re.I)
_PC = re.compile(r"\b(?:pc|computer|laptop|this\s+(?:pc|computer|laptop)|desktop)\b", re.I)
_LEVEL_WORDS = {0: "empty", 1: "low", 2: "medium", 3: "full"}
# What "my headphones" or "the mouse" can be called in a device's own name.
_KINDS = {"headphone": ("headphone", "headset", "buds", "airpods", "beats", "wh-", "wf-", "bose", "jbl"),
          "earbud": ("buds", "airpods", "beats", "wf-"), "headset": ("headset", "headphone"),
          "mouse": ("mouse", "mx master", "mx anywhere", "g305", "g502"), "keyboard": ("keyboard", "keys", "k380")}
_NOISE = re.compile(r"\s+(?:hands-?free(?:\s+(?:ag|hf))?(?:\s+audio)?|avrcp\s+transport|stereo|a2dp\s+sink|le)$", re.I)
_IS_CONNECTED = "{83DA6326-97A6-4088-9453-A1923F573B29} 15"

Reader = Callable[[], Awaitable[List[Dict[str, Any]]]]


def clean_name(name: str) -> str:
    name = " ".join(str(name or "").split())
    for _ in range(2):
        name = _NOISE.sub("", name)
    return name


async def read_bluetooth() -> List[Dict[str, Any]]:
    from .peripherals import powershell_json

    script = (
        "Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
        "Where-Object { $_.InstanceId -match '^(BTHENUM|BTHLE|BTHLEDEVICE)\\\\' } | ForEach-Object { "
        f"$b = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{_BATTERY_KEY}' "
        "-ErrorAction SilentlyContinue).Data; "
        f"if ($null -ne $b) {{ $c = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{_IS_CONNECTED}' "
        "-ErrorAction SilentlyContinue).Data; "
        "[pscustomobject]@{ name = $_.FriendlyName; percent = [int]$b; connected = [bool]$c } } }")
    rows = await powershell_json(script, timeout=40)
    found: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        name, percent = clean_name(row.get("name")), row.get("percent")
        if not name or not isinstance(percent, int) or not 0 <= percent <= 100:
            continue
        connected = bool(row.get("connected"))
        old = found.get(name)
        if old is None or (connected, percent) > (old["connected"], old["percent"]):
            kind = ("phone" if _PHONE.search(name) else
                    "controller" if re.search(r"\bcontroller\b", name, re.I) else "bluetooth")
            found[name] = {"name": name, "kind": kind, "percent": percent, "charging": None, "connected": connected}
    return list(found.values())


class _XInputBattery(ctypes.Structure):
    _fields_ = [("BatteryType", ctypes.c_ubyte), ("BatteryLevel", ctypes.c_ubyte)]


def _controllers_now() -> List[Dict[str, Any]]:
    try:
        xinput = ctypes.WinDLL("xinput1_4")
    except (AttributeError, OSError):
        return []
    found = []
    for index in range(4):
        info = _XInputBattery()
        if xinput.XInputGetBatteryInformation(index, 0, ctypes.byref(info)) != 0 or info.BatteryType == 0:
            continue                                     # nothing in that slot
        name = "Xbox controller" + (f" {index + 1}" if index else "")
        if info.BatteryType == 1:
            found.append({"name": name, "kind": "controller", "percent": None, "level": "plugged in", "charging": True})
        elif info.BatteryType == 0xFF:
            found.append({"name": name, "kind": "controller", "percent": None, "level": "unknown", "charging": None})
        else:
            found.append({"name": name, "kind": "controller", "percent": None,
                          "level": _LEVEL_WORDS.get(info.BatteryLevel, "unknown"), "charging": False})
    return found


async def read_controllers() -> List[Dict[str, Any]]:
    return await asyncio.get_event_loop().run_in_executor(None, _controllers_now)


async def read_pc() -> List[Dict[str, Any]]:
    try:
        import psutil

        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    if not battery:
        return []
    return [{"name": "this PC", "kind": "pc", "percent": int(round(battery.percent)),
             "charging": bool(battery.power_plugged)}]


def is_low(device: Dict[str, Any]) -> bool:
    if device.get("charging") or device.get("connected") is False:
        return False
    if device.get("percent") is not None:
        return device["percent"] < LOW_PERCENT
    return device.get("level") in ("empty", "low")


def amount(device: Dict[str, Any]) -> str:
    return f"{device['percent']}%" if device.get("percent") is not None else (device.get("level") or "unknown")


def line(device: Dict[str, Any]) -> str:
    if device.get("connected") is False:
        return f"{device['name']}: not connected right now"
    extra = " (charging)" if device.get("charging") and device.get("percent") is not None else ""
    flag = " — low" if is_low(device) and device.get("percent") is not None else ""     # "low" says it already
    return f"{device['name']}: {amount(device)}{extra}{flag}"


PHONE_ANSWER = ("I can only see your phone's battery while it's connected to this PC by Bluetooth, and it isn't "
                "right now. (An iPhone doesn't share it any other way.)")


class DeviceBatteries:
    def __init__(self, services: Dict[str, Any], readers: Optional[List[Reader]] = None,
                 today: Callable[[], date] = date.today, sleep=asyncio.sleep) -> None:
        self.services = services
        self._readers = readers if readers is not None else [read_bluetooth, read_controllers, read_pc]
        self._today = today
        self._sleep = sleep
        self._task: Optional[asyncio.Task] = None

    async def levels(self) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        for reader in self._readers:
            try:
                found += await reader()
            except Exception:
                logger.debug("a battery reader failed", exc_info=True)
        if any(d["kind"] == "controller" and d.get("connected") and d.get("percent") is not None for d in found):
            # The same controller over Bluetooth, which tells its percent: XInput's "unknown" for it adds nothing.
            found = [d for d in found if not (d["kind"] == "controller" and d.get("level") == "unknown")]
        return found

    @staticmethod
    def pick(devices: List[Dict[str, Any]], said: str) -> List[Dict[str, Any]]:
        """The device(s) meant by "my headphones", "the controller", "the mouse"."""
        said = re.sub(r"^(?:my|the)\s+", "", (said or "").strip().lower())
        if not said:
            return devices
        if _PC.search(said):
            return [d for d in devices if d["kind"] == "pc"]
        if _PHONE.search(said):
            return [d for d in devices if d["kind"] == "phone"]
        if re.search(r"\b(?:controller|gamepad|xbox)s?\b", said):
            return [d for d in devices if d["kind"] == "controller"]
        for kind, hints in _KINDS.items():
            if kind in said:
                hit = [d for d in devices if d["kind"] == "bluetooth" and any(h in d["name"].lower() for h in hints)]
                if hit:
                    return hit
        from .peripherals import best_match

        name = best_match(said, [d["name"] for d in devices])
        return [d for d in devices if d["name"] == name]

    async def _config(self) -> Dict[str, Any]:
        return dict(await self.services["settings_store"].get(SETTING, {}) or {})

    async def set_warnings(self, on: bool) -> None:
        config = await self._config()
        config["warn"] = bool(on)
        await self.services["settings_store"].set(SETTING, config, actor="owner")

    async def check(self) -> List[str]:
        """The heads-ups due now (each device once a day), and they're sent."""
        config = await self._config()
        if config.get("warn", True) is False:
            return []
        today, told = self._today().isoformat(), dict(config.get("told") or {})
        said = []
        for device in await self.levels():
            if is_low(device) and told.get(device["name"]) != today:
                told[device["name"]] = today
                said.append(f"{device['name']} battery is low ({amount(device)})." if device.get("percent") is not None
                            else f"{device['name']} battery is {amount(device)}.")
        if said:
            config["told"] = {k: v for k, v in told.items() if v == today}
            await self.services["settings_store"].set(SETTING, config, actor="jarvis")
            notes = self.services.get("notifications")
            for news in said:
                if notes is not None:
                    try:
                        await notes.create("🔋 " + news, "Charge it when you can.", source="batteries", say=news)
                    except Exception:
                        logger.debug("couldn't tell about a battery", exc_info=True)
        return said

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await self._sleep(180)
        while True:
            try:
                await self.check()
            except Exception:
                logger.debug("battery check failed", exc_info=True)
            await self._sleep(EVERY_S)
