"""A few Windows settings JARVIS changes directly, and opening any Settings page.

Dark mode is two values in the registry (apps, and Windows itself) plus a
broadcast so open windows repaint. Everything else in Settings is opened at
the right page with an ms-settings: link, for the owner (or JARVIS's remote
control, with its banner) to change.
"""
from __future__ import annotations

import ctypes
import os
from typing import Optional

_THEME = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

PAGES = {
    "display": "display", "screen": "display", "night light": "nightlight", "sound": "sound",
    "audio": "sound", "bluetooth": "bluetooth", "devices": "bluetooth", "wifi": "network-wifi",
    "wi-fi": "network-wifi", "network": "network-status", "internet": "network-status",
    "apps": "appsfeatures", "installed apps": "appsfeatures", "default apps": "defaultapps",
    "startup": "startupapps", "updates": "windowsupdate", "windows update": "windowsupdate",
    "notifications": "notifications", "focus": "focus", "do not disturb": "notifications",
    "power": "powersleep", "battery": "batterysaver", "storage": "storagesense",
    "privacy": "privacy", "camera": "privacy-webcam", "microphone": "privacy-microphone",
    "personalization": "personalization", "background": "personalization-background",
    "colors": "colors", "themes": "themes", "mouse": "mousetouchpad", "keyboard": "keyboard",
    "printers": "printers", "time": "dateandtime", "date": "dateandtime", "language": "regionlanguage",
    "accounts": "yourinfo", "sign-in": "signinoptions", "vpn": "network-vpn", "taskbar": "taskbar",
    "multitasking": "multitasking", "gaming": "gaming-gamebar", "accessibility": "easeofaccess",
    "about": "about", "recovery": "recovery", "troubleshoot": "troubleshoot",
}


def dark_mode(on: Optional[bool] = None) -> bool:
    """Turn dark mode on or off (None: just read it); whether it's on after."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _THEME, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        if on is not None:
            light = 0 if on else 1
            winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, light)
            winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, light)
            _broadcast("ImmersiveColorSet")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
    return value == 0


def _broadcast(what: str) -> None:
    HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x001A, 0x0002
    result = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, ctypes.c_wchar_p(what),
                                             SMTO_ABORTIFHUNG, 3000, ctypes.byref(result))


def page_for(name: str) -> str:
    wanted = (name or "").strip().lower().replace(" settings", "")
    if wanted in PAGES:
        return PAGES[wanted]
    for key, page in PAGES.items():
        if key in wanted or wanted in key:
            return page
    raise LookupError(f"I don't know a Settings page for “{name}”. Pages I know: "
                      + ", ".join(sorted(PAGES)) + ".")


def open_settings(name: str) -> str:
    page = page_for(name)
    os.startfile(f"ms-settings:{page}")
    return page
