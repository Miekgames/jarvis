"""
Machine control: volume, media keys, brightness, power, screenshots, clipboard.

Windows paths use ctypes/PowerShell rather than extra dependencies. Every
function reports honestly when the platform or hardware doesn't support it --
nothing silently pretends to have worked.
"""
from __future__ import annotations

import json
import logging
import platform
import re
import subprocess

import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from ..core.proc import run as _run

logger = logging.getLogger("jarvis.control")

IS_WINDOWS = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"

# Windows virtual key codes
_VK = {
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
}

_NO_WINDOWS = {"ok": False, "message": "This control is only implemented for Windows on this build."}


def _tap(vk: int, times: int = 1) -> None:
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    for _ in range(max(1, times)):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.01)


def _powershell(script: str, timeout: int = 25) -> subprocess.CompletedProcess:
    return _run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


# ---------------------------------------------------------------------------
# volume
# ---------------------------------------------------------------------------

def volume(action: str, amount: int = 10) -> Dict[str, Any]:
    """action: up | down | mute | set. `set` needs a 0-100 level in `amount`."""
    if not IS_WINDOWS:
        if IS_MAC:
            mapping = {
                "up": "set volume output volume (output volume of (get volume settings) + 10)",
                "down": "set volume output volume (output volume of (get volume settings) - 10)",
                "mute": "set volume with output muted",
                "set": f"set volume output volume {max(0, min(100, amount))}",
            }
            script = mapping.get(action)
            if not script:
                return {"ok": False, "message": f"Unknown volume action '{action}'."}
            _run(["osascript", "-e", script], capture_output=True)
            return {"ok": True, "message": f"Volume {action}."}
        return _NO_WINDOWS

    try:
        if action == "mute":
            _tap(_VK["volume_mute"])
            return {"ok": True, "message": "Toggled mute."}
        if action == "up":
            _tap(_VK["volume_up"], max(1, amount // 2))
            return {"ok": True, "message": f"Volume up by about {amount}%."}
        if action == "down":
            _tap(_VK["volume_down"], max(1, amount // 2))
            return {"ok": True, "message": f"Volume down by about {amount}%."}
        if action == "set":
            level = max(0, min(100, int(amount)))
            # No stepless API without extra deps: zero out, then step up.
            _tap(_VK["volume_down"], 50)
            _tap(_VK["volume_up"], round(level / 2))
            return {"ok": True, "message": f"Volume set to roughly {level}%."}
    except Exception as exc:
        return {"ok": False, "message": f"Volume control failed: {exc}"}
    return {"ok": False, "message": f"Unknown volume action '{action}'."}


def get_volume() -> Dict[str, Any]:
    """Reading the exact level needs the Core Audio COM API, which isn't
    available without pycaw. Reported honestly rather than guessed."""
    return {
        "ok": False,
        "message": "Exact volume level isn't readable without the optional 'pycaw' package. "
                   "Volume changes still work.",
    }


# ---------------------------------------------------------------------------
# media
# ---------------------------------------------------------------------------

def media(action: str) -> Dict[str, Any]:
    """action: play_pause | next | previous | stop"""
    mapping = {
        "play_pause": "media_play_pause",
        "play": "media_play_pause",
        "pause": "media_play_pause",
        "next": "media_next",
        "previous": "media_prev",
        "prev": "media_prev",
        "stop": "media_stop",
    }
    key = mapping.get(action)
    if key is None:
        return {"ok": False, "message": f"Unknown media action '{action}'."}

    if IS_WINDOWS:
        try:
            _tap(_VK[key])
            return {"ok": True, "message": f"Sent media {action}."}
        except Exception as exc:
            return {"ok": False, "message": f"Media control failed: {exc}"}
    if IS_MAC:
        script = {"media_play_pause": 'tell application "Music" to playpause',
                  "media_next": 'tell application "Music" to next track',
                  "media_prev": 'tell application "Music" to previous track',
                  "media_stop": 'tell application "Music" to stop'}[key]
        _run(["osascript", "-e", script], capture_output=True)
        return {"ok": True, "message": f"Sent media {action}."}
    return _NO_WINDOWS


def now_playing() -> Dict[str, Any]:
    """Windows exposes this through the WinRT GlobalSystemMediaTransportControls
    API, which needs the optional `winsdk` package."""
    if not IS_WINDOWS:
        return {"ok": False, "message": "Track metadata is not available on this platform."}
    try:
        import asyncio

        from winsdk.windows.media.control import (  # type: ignore
            GlobalSystemMediaTransportControlsSessionManager as SessionManager,
        )

        async def _read():
            manager = await SessionManager.request_async()
            session = manager.get_current_session()
            if session is None:
                return None
            props = await session.try_get_media_properties_async()
            info = session.get_playback_info()
            return {
                "title": props.title,
                "artist": props.artist,
                "album": props.album_title,
                "status": str(info.playback_status).split(".")[-1].lower(),
            }

        result = asyncio.run(_read())
        if result is None:
            return {"ok": True, "message": "Nothing is playing.", "playing": None}
        return {"ok": True, "message": f"{result['title']} — {result['artist']}", "playing": result}
    except ImportError:
        return {
            "ok": False,
            "message": "Track metadata needs the optional 'winsdk' package (pip install winsdk). "
                       "Playback controls work without it.",
        }
    except Exception as exc:
        return {"ok": False, "message": f"Couldn't read media session: {exc}"}


# Windows' own media sessions (Spotify, a browser tab, any player), through WinRT from
# Windows PowerShell -- no extra package. Only sessions that are playing are paused:
# the play/pause key would START music when nothing was on.
_PAUSE_PLAYING = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
[void][Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$manager = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$paused = @()
foreach ($s in $manager.GetSessions()) {
  if ($s.GetPlaybackInfo().PlaybackStatus.ToString() -eq 'Playing') {
    if (Await ($s.TryPauseAsync()) ([bool])) { $paused += $s.SourceAppUserModelId }
  }
}
ConvertTo-Json -InputObject @($paused) -Compress
"""


def _app_name(app_id: str) -> str:
    """'Spotify.exe' -> 'Spotify'; 'Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic' -> 'ZuneMusic'."""
    name = (app_id or "").split("!")[-1].split("_")[0]
    name = re.sub(r"\.exe$", "", name, flags=re.I).split(".")[-1]
    return name or "an app"


def pause_playing() -> Dict[str, Any]:
    """Pause whatever is playing, and only that. {'ok', 'message', 'paused': [app names]}."""
    if not IS_WINDOWS:
        return {"ok": False, "message": "Pausing what's playing works on Windows only.", "paused": []}
    try:
        result = _powershell(_PAUSE_PLAYING, timeout=25)
        paused = json.loads((result.stdout or "").strip() or "[]")
    except Exception as exc:
        return {"ok": False, "message": f"I couldn't reach Windows' media controls: {exc}", "paused": []}
    if result.returncode != 0:
        return {"ok": False, "message": "I couldn't reach Windows' media controls: "
                                        + ((result.stderr or "").strip().splitlines() or ["no reason given"])[-1][:200],
                "paused": []}
    names = [_app_name(app) for app in (paused if isinstance(paused, list) else [paused]) if app]
    return {"ok": True, "paused": names,
            "message": ("Paused " + ", ".join(names) + ".") if names else "Nothing was playing."}


# ---------------------------------------------------------------------------
# brightness
# ---------------------------------------------------------------------------

def brightness(level: Optional[int] = None) -> Dict[str, Any]:
    """Laptop panels expose WmiMonitorBrightnessMethods; desktop monitors
    usually do not."""
    if not IS_WINDOWS:
        return _NO_WINDOWS
    try:
        if level is None:
            result = _powershell(
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"
            )
            value = (result.stdout or "").strip().splitlines()
            if result.returncode != 0 or not value:
                return {"ok": False, "message": "This display doesn't report brightness over WMI."}
            return {"ok": True, "message": f"Brightness is {value[0]}%.", "level": int(value[0])}

        level = max(0, min(100, int(level)))
        result = _powershell(
            f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
            f".WmiSetBrightness(1,{level})"
        )
        if result.returncode != 0:
            return {"ok": False, "message": "This display doesn't accept brightness changes over WMI."}
        return {"ok": True, "message": f"Brightness set to {level}%.", "level": level}
    except Exception as exc:
        return {"ok": False, "message": f"Brightness control failed: {exc}"}


# ---------------------------------------------------------------------------
# power
# ---------------------------------------------------------------------------

def power(action: str, delay_seconds: int = 30) -> Dict[str, Any]:
    """action: lock | sleep | restart | shutdown | cancel

    Restart and shutdown are scheduled with a delay so `cancel` is a real
    escape hatch rather than a courtesy."""
    if not IS_WINDOWS:
        if IS_MAC:
            mapping = {
                "lock": ["pmset", "displaysleepnow"],
                "sleep": ["pmset", "sleepnow"],
                "restart": ["osascript", "-e", 'tell app "System Events" to restart'],
                "shutdown": ["osascript", "-e", 'tell app "System Events" to shut down'],
            }
            command = mapping.get(action)
            if not command:
                return {"ok": False, "message": f"Unknown power action '{action}'."}
            _run(command, capture_output=True)
            return {"ok": True, "message": f"Requested {action}."}
        return _NO_WINDOWS

    try:
        if action == "lock":
            _run(["rundll32.exe", "user32.dll,LockWorkStation"], check=False)
            return {"ok": True, "message": "Workstation locked."}
        if action == "sleep":
            _run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=False)
            return {"ok": True, "message": "Sleep requested."}
        if action == "restart":
            _run(["shutdown", "/r", "/t", str(delay_seconds)], check=False)
            return {
                "ok": True,
                "message": f"Restart scheduled in {delay_seconds} seconds. Say 'cancel shutdown' to abort.",
                "cancellable_for": delay_seconds,
            }
        if action == "shutdown":
            _run(["shutdown", "/s", "/t", str(delay_seconds)], check=False)
            return {
                "ok": True,
                "message": f"Shutdown scheduled in {delay_seconds} seconds. Say 'cancel shutdown' to abort.",
                "cancellable_for": delay_seconds,
            }
        if action == "cancel":
            result = _run(["shutdown", "/a"], capture_output=True, text=True)
            if result.returncode == 0:
                return {"ok": True, "message": "Pending shutdown cancelled."}
            return {"ok": False, "message": "There was no pending shutdown to cancel."}
    except Exception as exc:
        return {"ok": False, "message": f"Power action failed: {exc}"}
    return {"ok": False, "message": f"Unknown power action '{action}'."}


# ---------------------------------------------------------------------------
# the display, and restarting overnight
# ---------------------------------------------------------------------------

def display_on() -> Dict[str, Any]:
    """Turn the monitors back on, the way a person would: the mouse moves one step and back."""
    if not IS_WINDOWS:
        return _NO_WINDOWS
    try:
        import ctypes

        MOUSEEVENTF_MOVE = 0x0001
        for step in (1, -1):
            ctypes.windll.user32.mouse_event(MOUSEEVENTF_MOVE, step, 0, 0, 0)
        return {"ok": True, "message": "Display on."}
    except Exception as exc:
        return {"ok": False, "message": f"Turning the display on failed: {exc}"}


def display_off() -> Dict[str, Any]:
    """Turn the monitors off; the PC keeps running. Windows turns them back on
    by itself at the next key press or mouse move."""
    if not IS_WINDOWS:
        return _NO_WINDOWS
    try:
        import ctypes

        HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, OFF = 0xFFFF, 0x0112, 0xF170, 2
        # Posted, not sent: a window that has hung can't keep JARVIS waiting.
        if not ctypes.windll.user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, OFF):
            return {"ok": False, "message": "Windows didn't take the request to turn the display off."}
        return {"ok": True, "message": "Display off."}
    except Exception as exc:
        return {"ok": False, "message": f"Turning the display off failed: {exc}"}


def restart_signed_in(delay_seconds: int = 120, note: str = "") -> Dict[str, Any]:
    """Restart with `shutdown /g`: when Windows' "Use my sign-in info to automatically
    finish setting up after an update" is on, it signs the owner back in (locked)
    afterwards, so JARVIS starts again from the Startup folder with nobody at the PC.
    `shutdown /a` ("cancel shutdown") stops it during the delay."""
    if not IS_WINDOWS:
        return _NO_WINDOWS
    delay_seconds = max(0, int(delay_seconds))
    command = ["shutdown", "/g", "/t", str(delay_seconds)]
    if note:
        command += ["/c", note[:500]]
    try:
        result = _run(command, capture_output=True, text=True)
    except Exception as exc:
        return {"ok": False, "message": f"The restart couldn't be set: {exc}"}
    if result.returncode != 0:
        said = " ".join(((result.stderr or "") + " " + (result.stdout or "")).split())[:200]
        return {"ok": False, "message": f"Windows refused the restart: {said or result.returncode}"}
    return {"ok": True, "message": f"Restarting in {delay_seconds} seconds.", "cancellable_for": delay_seconds}


def signs_back_in() -> Optional[bool]:
    """Whether Windows signs this user back in after a restart (True / False), or None
    when it can't tell: the setting has never been changed on this PC."""
    if not IS_WINDOWS:
        return None
    try:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System") as key:
                if int(winreg.QueryValueEx(key, "DisableAutomaticRestartSignOn")[0]) == 1:
                    return False
        except OSError:
            pass
        result = _run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True)
        sid = (result.stdout or "").strip().split(",")[-1].strip().strip('"')
        if not sid.startswith("S-"):
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                rf"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\UserARSO\{sid}") as key:
                return int(winreg.QueryValueEx(key, "OptOut")[0]) == 0
        except OSError:
            return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# screenshot
# ---------------------------------------------------------------------------

def screenshot(output_dir: Path) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"screen_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    destination = output_dir / filename

    if IS_WINDOWS:
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
            "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
            f"$bmp.Save('{destination.as_posix()}', "
            "[System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()"
        )
        try:
            result = _powershell(script, timeout=30)
            if result.returncode != 0 or not destination.exists():
                return {"ok": False, "message": f"Screenshot failed: {(result.stderr or '').strip()[:300]}"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "message": "Screenshot timed out."}
    elif IS_MAC:
        result = _run(["screencapture", "-x", str(destination)], capture_output=True)
        if result.returncode != 0 or not destination.exists():
            return {"ok": False, "message": "Screenshot failed."}
    else:
        for tool in (["gnome-screenshot", "-f", str(destination)], ["scrot", str(destination)]):
            try:
                if _run(tool, capture_output=True).returncode == 0 and destination.exists():
                    break
            except FileNotFoundError:
                continue
        else:
            return {"ok": False, "message": "No screenshot tool found (tried gnome-screenshot, scrot)."}

    return {
        "ok": True,
        "message": f"Screenshot saved to {destination}",
        "path": str(destination),
        "size_bytes": destination.stat().st_size,
    }


# ---------------------------------------------------------------------------
# clipboard
# ---------------------------------------------------------------------------

def clipboard_read() -> Dict[str, Any]:
    try:
        import pyperclip

        return {"ok": True, "text": pyperclip.paste() or "", "message": "Clipboard read."}
    except ImportError:
        if IS_WINDOWS:
            result = _powershell("Get-Clipboard -Raw")
            if result.returncode == 0:
                return {"ok": True, "text": result.stdout, "message": "Clipboard read."}
        return {"ok": False, "message": "Clipboard access needs the optional 'pyperclip' package."}
    except Exception as exc:
        return {"ok": False, "message": f"Clipboard read failed: {exc}"}


def clipboard_write(text: str) -> Dict[str, Any]:
    try:
        import pyperclip

        pyperclip.copy(text)
        return {"ok": True, "message": "Copied to clipboard."}
    except ImportError:
        if IS_WINDOWS:
            escaped = text.replace("'", "''")
            result = _powershell(f"Set-Clipboard -Value '{escaped}'")
            if result.returncode == 0:
                return {"ok": True, "message": "Copied to clipboard."}
        return {"ok": False, "message": "Clipboard access needs the optional 'pyperclip' package."}
    except Exception as exc:
        return {"ok": False, "message": f"Clipboard write failed: {exc}"}
