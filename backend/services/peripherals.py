"""The owner's devices: sound output, Bluetooth, displays and printers.

Each piece uses what Windows itself offers, nothing downloaded:
- sound: the Core Audio API through pycaw (the same thing the volume tool uses);
  switching the default device goes through Windows' policy-config interface.
- Bluetooth: the radio through Windows.Devices.Radios (WinRT, from PowerShell);
  headphones and speakers connect and disconnect through their audio driver's
  one-shot reconnect / disconnect property -- the way the Settings app's own
  "Connect" button works for audio. Controllers, phones and keyboards connect
  from their own side; for those JARVIS can say whether they're connected, and
  turning Bluetooth off disconnects everything.
- displays: DisplaySwitch.exe (extend / duplicate / one screen), and night
  light through its state in the registry.
- printers: the PrintManagement cmdlets.

Everything here reports what actually happened, read back after the change
where Windows lets us read it back.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import re
import subprocess
import warnings
from ctypes import POINTER, Structure, byref, c_int, c_uint, c_ulong, c_void_p, c_wchar_p, sizeof
from typing import Any, Dict, List, Optional

logger = logging.getLogger("jarvis.peripherals")
warnings.filterwarnings("ignore", module="pycaw")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# =====================================================================================
# helpers
# =====================================================================================
async def powershell(script: str, timeout: float = 45.0) -> str:
    """Run a PowerShell script; its output, or an error with what it printed."""
    process = await asyncio.create_subprocess_exec(
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; " + script,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        creationflags=_NO_WINDOW)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        raise TimeoutError("Windows took too long to answer.")
    text = out.decode("utf-8", errors="replace").strip()
    if process.returncode != 0:
        raise RuntimeError((err.decode("utf-8", errors="replace").strip() or text or "PowerShell failed")[:400])
    return text


async def powershell_json(script: str, timeout: float = 45.0) -> Any:
    text = await powershell(script + " | ConvertTo-Json -Depth 4 -Compress", timeout)
    if not text:
        return []
    data = json.loads(text)
    return data if isinstance(data, list) else [data]


def best_match(wanted: str, names: List[str]) -> Optional[str]:
    """The name that best fits what was said: exact, then contained, then word overlap."""
    w = (wanted or "").strip().lower()
    if not w:
        return None
    for n in names:
        if n.lower() == w:
            return n
    inside = [n for n in names if w in n.lower()]
    if inside:
        return min(inside, key=len)
    words = set(re.findall(r"[a-z0-9]+", w)) - {"the", "my", "a"}
    scored = [(len(words & set(re.findall(r"[a-z0-9]+", n.lower()))), n) for n in names]
    scored = [s for s in scored if s[0] > 0]
    return max(scored)[1] if scored else None


async def _in_com_thread(fn, *args):
    def work():
        import comtypes

        comtypes.CoInitialize()
        try:
            return fn(*args)
        finally:
            comtypes.CoUninitialize()
    return await asyncio.to_thread(work)


# =====================================================================================
# sound
# =====================================================================================
def _sound_devices(flow: str) -> Dict[str, Any]:
    from pycaw.pycaw import AudioUtilities, DEVICE_STATE, EDataFlow

    data_flow = EDataFlow.eRender.value if flow == "output" else EDataFlow.eCapture.value
    devices = AudioUtilities.GetAllDevices(data_flow, DEVICE_STATE.ACTIVE.value)
    try:
        default = (AudioUtilities.GetSpeakers() if flow == "output" else
                   AudioUtilities.CreateDevice(AudioUtilities.GetMicrophone())).id
    except Exception:
        default = ""
    return {"devices": [{"name": d.FriendlyName, "id": d.id, "default": d.id == default}
                        for d in devices if d.FriendlyName],
            "default": default}


async def sound_devices(flow: str = "output") -> Dict[str, Any]:
    return await _in_com_thread(_sound_devices, flow)


def _set_default(device_id: str) -> None:
    from pycaw.pycaw import AudioUtilities, ERole

    AudioUtilities.SetDefaultDevice(device_id, roles=[ERole.eConsole, ERole.eMultimedia, ERole.eCommunications])


async def set_sound_device(name: str, flow: str = "output") -> Dict[str, Any]:
    listing = await sound_devices(flow)
    names = [d["name"] for d in listing["devices"]]
    chosen = best_match(name, names)
    if chosen is None:
        raise LookupError(f"There's no {flow} device like “{name}”. Ones I can use: " + ", ".join(names) + ".")
    device = next(d for d in listing["devices"] if d["name"] == chosen)
    await _in_com_thread(_set_default, device["id"])
    after = await sound_devices(flow)
    return {"device": chosen, "switched": after["default"] == device["id"], "flow": flow}


def _mic_mute(mute: Optional[bool]) -> bool:
    from pycaw.pycaw import AudioUtilities

    volume = AudioUtilities.CreateDevice(AudioUtilities.GetMicrophone()).EndpointVolume
    if mute is not None:
        volume.SetMute(1 if mute else 0, None)
    return bool(volume.GetMute())


async def mic_mute(mute: Optional[bool]) -> bool:
    """Mute or unmute the default microphone (None: just read it); its state after."""
    return await _in_com_thread(_mic_mute, mute)


# =====================================================================================
# Bluetooth
# =====================================================================================
_IS_CONNECTED = "{83DA6326-97A6-4088-9453-A1923F573B29} 15"


async def bluetooth_devices() -> List[Dict[str, Any]]:
    """Paired devices and whether each is connected right now."""
    script = (
        "Get-PnpDevice -Class Bluetooth -PresentOnly -ErrorAction SilentlyContinue | "
        "Where-Object { $_.InstanceId -match '^(BTHENUM|BTHLE)\\\\DEV_' } | ForEach-Object { "
        f"$c = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{_IS_CONNECTED}' "
        "-ErrorAction SilentlyContinue).Data; "
        "[pscustomobject]@{ name = $_.FriendlyName; connected = [bool]$c; "
        "low_energy = ($_.InstanceId -like 'BTHLE*') } }")
    rows = await powershell_json(script)
    seen: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        if name in seen:
            seen[name]["connected"] = seen[name]["connected"] or bool(row.get("connected"))
        else:
            seen[name] = {"name": name, "connected": bool(row.get("connected"))}
    return sorted(seen.values(), key=lambda d: (not d["connected"], d["name"].lower()))


_RADIO_PRELUDE = (
    "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
    "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and "
    "$_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
    "function Wait-Op($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); "
    "$t.Wait(-1) | Out-Null; $t.Result }; "
    "[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null; "
    "[Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null; "
    "Wait-Op ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null; "
    "$radios = Wait-Op ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) "
    "([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]); "
    "$bt = $radios | Where-Object { $_.Kind -eq 'Bluetooth' } | Select-Object -First 1; "
    "if ($null -eq $bt) { Write-Output 'none'; exit 0 }; ")


async def bluetooth_radio(on: Optional[bool] = None) -> str:
    """Turn the Bluetooth radio on or off (None: just read it). 'on', 'off' or 'none'."""
    action = ""
    if on is not None:
        action = (f"Wait-Op ($bt.SetStateAsync('{'On' if on else 'Off'}')) "
                  "([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null; Start-Sleep -Milliseconds 600; ")
    out = await powershell(_RADIO_PRELUDE + action + "Write-Output ([string]$bt.State)", timeout=30)
    last = (out.splitlines() or ["none"])[-1].strip().lower()
    return "on" if last == "on" else "off" if last == "off" else "none" if last == "none" else last


# --- headphones and speakers: the audio driver's one-shot connect / disconnect ---
def _bt_interfaces():
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class KSPROPERTY(Structure):
        _fields_ = [("Set", GUID), ("Id", c_ulong), ("Flags", c_ulong)]

    class IKsControl(IUnknown):
        _iid_ = GUID("{28F54685-06FD-11D2-B27A-00A0C9223196}")
        _methods_ = [
            COMMETHOD([], HRESULT, "KsProperty", (["in"], POINTER(KSPROPERTY), "Property"),
                      (["in"], c_ulong, "PropertyLength"), (["in"], c_void_p, "PropertyData"),
                      (["in"], c_ulong, "DataLength"), (["out"], POINTER(c_ulong), "BytesReturned")),
            COMMETHOD([], HRESULT, "KsMethod", (["in"], c_void_p), (["in"], c_ulong), (["in"], c_void_p),
                      (["in"], c_ulong), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "KsEvent", (["in"], c_void_p), (["in"], c_ulong), (["in"], c_void_p),
                      (["in"], c_ulong), (["in"], c_void_p)),
        ]

    class IPart(IUnknown):
        _iid_ = GUID("{AE2DE0E4-5BCA-4F2D-AA46-5D13F8FDB3A9}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetName", (["out"], POINTER(c_wchar_p))),
            COMMETHOD([], HRESULT, "GetLocalId", (["out"], POINTER(c_uint))),
            COMMETHOD([], HRESULT, "GetGlobalId", (["out"], POINTER(c_wchar_p))),
            COMMETHOD([], HRESULT, "GetPartType", (["out"], POINTER(c_int))),
            COMMETHOD([], HRESULT, "GetSubType", (["out"], POINTER(GUID))),
            COMMETHOD([], HRESULT, "GetControlInterfaceCount", (["out"], POINTER(c_uint))),
            COMMETHOD([], HRESULT, "GetControlInterface", (["in"], c_uint), (["out"], POINTER(c_void_p))),
            COMMETHOD([], HRESULT, "EnumPartsIncoming", (["out"], POINTER(c_void_p))),
            COMMETHOD([], HRESULT, "EnumPartsOutgoing", (["out"], POINTER(c_void_p))),
            COMMETHOD([], HRESULT, "GetTopologyObject", (["out"], POINTER(POINTER(IUnknown)))),
            COMMETHOD([], HRESULT, "Activate", (["in"], c_ulong, "dwClsContext"), (["in"], POINTER(GUID), "refiid"),
                      (["out"], POINTER(POINTER(IUnknown)), "ppvObject")),
            COMMETHOD([], HRESULT, "RegisterControlChangeCallback", (["in"], POINTER(GUID)), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "UnregisterControlChangeCallback", (["in"], c_void_p)),
        ]

    class IConnector(IUnknown):
        _iid_ = GUID("{9C2C4058-23F5-41DE-877A-DF3AF236A09E}")

    IConnector._methods_ = [
        COMMETHOD([], HRESULT, "GetType", (["out"], POINTER(c_int))),
        COMMETHOD([], HRESULT, "GetDataFlow", (["out"], POINTER(c_int))),
        COMMETHOD([], HRESULT, "ConnectTo", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "Disconnect"),
        COMMETHOD([], HRESULT, "IsConnected", (["out"], POINTER(c_int))),
        COMMETHOD([], HRESULT, "GetConnectedTo", (["out"], POINTER(POINTER(IConnector)))),
        COMMETHOD([], HRESULT, "GetConnectorIdConnectedTo", (["out"], POINTER(c_wchar_p))),
        COMMETHOD([], HRESULT, "GetDeviceIdConnectedTo", (["out"], POINTER(c_wchar_p))),
    ]

    class IDeviceTopology(IUnknown):
        _iid_ = GUID("{2A07407E-6497-4A18-9787-32F79BD0D98F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetConnectorCount", (["out"], POINTER(c_uint))),
            COMMETHOD([], HRESULT, "GetConnector", (["in"], c_uint), (["out"], POINTER(POINTER(IConnector)))),
            COMMETHOD([], HRESULT, "GetSubunitCount", (["out"], POINTER(c_uint))),
            COMMETHOD([], HRESULT, "GetSubunit", (["in"], c_uint), (["out"], POINTER(c_void_p))),
            COMMETHOD([], HRESULT, "GetPartById", (["in"], c_uint), (["out"], POINTER(c_void_p))),
            COMMETHOD([], HRESULT, "GetDeviceId", (["out"], POINTER(c_wchar_p))),
            COMMETHOD([], HRESULT, "GetSignalPath", (["in"], c_void_p), (["in"], c_void_p), (["in"], c_int),
                      (["out"], POINTER(c_void_p))),
        ]

    return KSPROPERTY, IKsControl, IPart, IDeviceTopology


KSPROPSETID_BTAUDIO = "{7FA06C40-B8F6-4C7E-8556-E8C33A12E54D}"
ONESHOT_RECONNECT, ONESHOT_DISCONNECT = 0, 1


def bt_audio_names(device: str) -> List[str]:
    """The sound endpoints (any state) that belong to a Bluetooth device, by name."""
    from pycaw.pycaw import AudioUtilities, DEVICE_STATE, EDataFlow

    wanted = device.lower()
    return [d.FriendlyName for d in AudioUtilities.GetAllDevices(EDataFlow.eAll.value, DEVICE_STATE.MASK_ALL.value)
            if d.FriendlyName and wanted in d.FriendlyName.lower()]


def _bt_audio_controls(device: str):
    """IKsControl for each of the device's audio endpoints; [] if it has none."""
    import comtypes
    from comtypes import GUID
    from pycaw.pycaw import AudioUtilities, DEVICE_STATE, EDataFlow

    _, IKsControl, IPart, IDeviceTopology = _bt_interfaces()
    wanted = device.lower()
    controls = []
    for d in AudioUtilities.GetAllDevices(EDataFlow.eAll.value, DEVICE_STATE.MASK_ALL.value):
        if not d.FriendlyName or wanted not in d.FriendlyName.lower():
            continue
        try:
            enumerator = AudioUtilities.GetDeviceEnumerator()
            mm = enumerator.GetDevice(d.id)
            topology = mm.Activate(IDeviceTopology._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IDeviceTopology)
            connector = topology.GetConnector(0)
            other = connector.GetConnectedTo()
            part = other.QueryInterface(IPart)
            # The part belongs to the Bluetooth audio driver's own device: its control is there.
            filter_id = part.GetTopologyObject().QueryInterface(IDeviceTopology).GetDeviceId()
            driver = enumerator.GetDevice(filter_id)
            unknown = driver.Activate(IKsControl._iid_, comtypes.CLSCTX_ALL, None)
            controls.append((d.FriendlyName, unknown.QueryInterface(IKsControl)))
        except Exception as exc:
            logger.debug("no Bluetooth control for %s: %s", d.FriendlyName, exc)
    return controls


def _bt_audio_send(device: str, which: int) -> List[str]:
    from comtypes import GUID

    KSPROPERTY, *_ = _bt_interfaces()
    done = []
    for name, control in _bt_audio_controls(device):
        prop = KSPROPERTY(GUID(KSPROPSETID_BTAUDIO), which, 1)       # KSPROPERTY_TYPE_GET
        try:
            control.KsProperty(byref(prop), sizeof(prop), None, 0)
            done.append(name)
        except Exception as exc:
            logger.info("Bluetooth %s for %s refused: %s", "connect" if which == 0 else "disconnect", name, exc)
    return done


async def bluetooth_connect(name: str, connect: bool = True) -> Dict[str, Any]:
    """Connect or disconnect a paired Bluetooth audio device, then read back whether it is."""
    devices = await bluetooth_devices()
    chosen = best_match(name, [d["name"] for d in devices])
    if chosen is None:
        raise LookupError(f"No paired Bluetooth device like “{name}”. Paired: "
                          + ", ".join(d["name"] for d in devices) + ".")
    before = next(d for d in devices if d["name"] == chosen)["connected"]
    if before == connect:
        return {"device": chosen, "connected": before, "changed": False, "audio": True}
    if not await _in_com_thread(bt_audio_names, chosen):
        return {"device": chosen, "connected": before, "changed": False, "audio": False}
    if await bluetooth_radio() == "off" and connect:
        raise RuntimeError("Bluetooth is off. Say “turn Bluetooth on” first.")
    sent = await _in_com_thread(_bt_audio_send, chosen, ONESHOT_RECONNECT if connect else ONESHOT_DISCONNECT)
    after = before
    for _ in range(12):                                     # give it up to ~6 s to (dis)connect
        await asyncio.sleep(0.5)
        now = next((d for d in await bluetooth_devices() if d["name"] == chosen), None)
        after = bool(now and now["connected"])
        if after == connect:
            break
    return {"device": chosen, "connected": after, "changed": after != before, "audio": True, "sent": bool(sent)}


# =====================================================================================
# displays
# =====================================================================================
DISPLAY_MODES = {"extend": "/extend", "duplicate": "/clone", "clone": "/clone", "mirror": "/clone",
                 "main only": "/internal", "first only": "/internal", "pc screen only": "/internal",
                 "second only": "/external", "other only": "/external"}


def displays() -> List[Dict[str, Any]]:
    """The screens Windows is showing on now: where each is and how big."""
    user32 = ctypes.windll.user32

    class RECT(Structure):
        _fields_ = [("left", c_int), ("top", c_int), ("right", c_int), ("bottom", c_int)]

    class MONITORINFO(Structure):
        _fields_ = [("cbSize", c_ulong), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", c_ulong)]

    found: List[Dict[str, Any]] = []
    proc = ctypes.WINFUNCTYPE(c_int, c_void_p, c_void_p, POINTER(RECT), c_void_p)

    def each(handle, _dc, _rect, _data):
        info = MONITORINFO()
        info.cbSize = sizeof(MONITORINFO)
        user32.GetMonitorInfoW(c_void_p(handle), byref(info))
        r = info.rcMonitor
        found.append({"x": r.left, "y": r.top, "width": r.right - r.left, "height": r.bottom - r.top,
                      "main": bool(info.dwFlags & 1)})
        return 1

    user32.EnumDisplayMonitors(None, None, proc(each), 0)
    return found


async def set_display_mode(mode: str) -> Dict[str, Any]:
    flag = DISPLAY_MODES.get((mode or "").strip().lower())
    if flag is None:
        raise ValueError("Say extend, duplicate, main only or second only.")
    process = await asyncio.create_subprocess_exec("DisplaySwitch.exe", flag, creationflags=_NO_WINDOW)
    await asyncio.wait_for(process.wait(), timeout=15)
    await asyncio.sleep(3.0)                                # the screens take a moment to settle
    return {"mode": mode, "screens": displays()}


_NIGHT_KEY = (r"Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current"
              r"\default$windows.data.bluelightreduction.bluelightreductionstate"
              r"\windows.data.bluelightreduction.bluelightreductionstate")


def night_light_state(data: bytes) -> bool:
    return len(data) > 18 and data[18] == 0x15


def night_light_blob(data: bytes, on: bool) -> bytes:
    """Night light's stored state with it switched on or off.

    Off: ... 0x13 43 42 01 00 | d0 0a ...   On: ... 0x15 43 42 01 00 02 01 | d0 0a ...
    and the change stamp (bytes 10-14) moves on, which is what makes Windows apply it."""
    if len(data) < 25 or data[:4] != b"CB\x01\x00":
        raise ValueError("Night light's stored state isn't in the shape I know.")
    if night_light_state(data) == on:
        return bytes(data)
    out = bytearray(data)
    for i in range(10, 15):
        if out[i] != 0xFF:
            out[i] += 1
            break
    if on:
        out = out[:18] + bytes([0x15]) + out[19:23] + b"\x02\x01" + out[23:]
    else:
        if out[23:25] != b"\x02\x01":
            raise ValueError("Night light's stored state isn't in the shape I know.")
        out = out[:18] + bytes([0x13]) + out[19:23] + out[25:]
    return bytes(out)


def night_light(on: Optional[bool] = None) -> bool:
    """Switch night light on or off (None: just read it); whether it's on after."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _NIGHT_KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        data, kind = winreg.QueryValueEx(key, "Data")
        data = bytes(data)
        if on is not None and night_light_state(data) != on:
            winreg.SetValueEx(key, "Data", 0, kind, night_light_blob(data, on))
        data, _ = winreg.QueryValueEx(key, "Data")
    return night_light_state(bytes(data))


# =====================================================================================
# printers
# =====================================================================================
async def printers() -> List[Dict[str, Any]]:
    rows = await powershell_json(
        "Get-CimInstance Win32_Printer | ForEach-Object { $n = $_.Name; "
        "[pscustomobject]@{ name = $n; default = [bool]$_.Default; offline = [bool]$_.WorkOffline; "
        "jobs = @(Get-PrintJob -PrinterName $n -ErrorAction SilentlyContinue).Count } }")
    return [{"name": r.get("name"), "default": bool(r.get("default")), "offline": bool(r.get("offline")),
             "jobs": int(r.get("jobs") or 0)} for r in rows if r.get("name")]


def _quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


async def print_queue(printer: str = "") -> List[Dict[str, Any]]:
    names = [p["name"] for p in await printers()]
    chosen = [best_match(printer, names)] if printer else names
    jobs: List[Dict[str, Any]] = []
    for name in [c for c in chosen if c]:
        for row in await powershell_json(
                f"Get-PrintJob -PrinterName {_quote(name)} -ErrorAction SilentlyContinue | "
                "Select-Object Id, DocumentName, JobStatus, TotalPages"):
            jobs.append({"printer": name, "id": row.get("Id"), "document": row.get("DocumentName"),
                         "status": str(row.get("JobStatus") or ""), "pages": row.get("TotalPages")})
    return jobs


async def clear_queue(printer: str) -> Dict[str, Any]:
    names = [p["name"] for p in await printers()]
    chosen = best_match(printer, names)
    if chosen is None:
        raise LookupError(f"No printer like “{printer}”. Printers: " + ", ".join(names) + ".")
    before = len(await print_queue(chosen))
    await powershell(f"Get-PrintJob -PrinterName {_quote(chosen)} | Remove-PrintJob")
    return {"printer": chosen, "removed": before - len(await print_queue(chosen))}


async def print_file(path: str, printer: str = "") -> Dict[str, Any]:
    from pathlib import Path

    target = Path(path).expanduser()
    if not target.is_file():
        raise FileNotFoundError(f"There's no file {target}.")
    names = [p["name"] for p in await printers()]
    chosen = best_match(printer, names) if printer else next((p["name"] for p in await printers() if p["default"]), "")
    if printer and chosen is None:
        raise LookupError(f"No printer like “{printer}”. Printers: " + ", ".join(names) + ".")
    verb = (f"-Verb PrintTo -ArgumentList {_quote(chr(34) + chosen + chr(34))}" if printer else "-Verb Print")
    await powershell(f"Start-Process -FilePath {_quote(str(target))} {verb}", timeout=60)
    await asyncio.sleep(2.0)
    queued = [j for j in await print_queue(chosen) if j.get("document") and target.name.lower() in str(j["document"]).lower()]
    return {"file": str(target), "printer": chosen, "queued": bool(queued)}
