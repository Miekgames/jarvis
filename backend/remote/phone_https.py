"""Can the phone reach JARVIS at an https:// address, and if not, what's the next step?

Phones only give a web page GPS, the microphone, a screen that stays awake and
notifications when the page is https://. JARVIS itself serves plain http on the
tailnet, so the https address comes from Tailscale ("tailscale serve"), which
needs HTTPS certificates switched on for the tailnet in the Tailscale admin
console -- something only the owner can do, signed in there.

status() answers, without changing anything:

    tailscale  -- installed here
    running    -- connected (signed in, up)
    certs      -- the tailnet has HTTPS certificates on (this PC has a cert name)
    url        -- the https:// address being served now, or ""
    next       -- "install" | "connect" | "certs" | "serve" | "open" | "" (nothing to do)

Asking Tailscale takes a moment, so the answer is kept for 30 seconds.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from typing import Any, Dict, Optional, Tuple

KEEP_S = 30.0
_cache: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)


def tailscale_exe() -> str:
    path = r"C:\Program Files\Tailscale\tailscale.exe"
    return shutil.which("tailscale") or (path if os.path.exists(path) else "")


def _ask(exe: str, *args: str, timeout: float = 10.0) -> str:
    from ..core.proc import run

    try:
        done = run([exe, *args], capture_output=True, text=True, timeout=timeout)
    except Exception:
        return ""
    return done.stdout or ""


def read_status(exe: Optional[str] = None) -> Dict[str, Any]:
    """Ask Tailscale now (blocking: call it in an executor)."""
    exe = tailscale_exe() if exe is None else exe
    out: Dict[str, Any] = {"tailscale": bool(exe), "running": False, "certs": False, "url": "", "next": "install"}
    if not exe:
        return out
    try:
        status = json.loads(_ask(exe, "status", "--json") or "{}")
    except ValueError:
        status = {}
    out["running"] = status.get("BackendState") == "Running"
    out["certs"] = bool(status.get("CertDomains"))
    if out["running"]:
        served = _ask(exe, "serve", "status")
        out["url"] = next(iter(re.findall(r"https://[\w.-]+", served)), "")
    out["next"] = ("connect" if not out["running"] else "certs" if not out["certs"]
                   else "serve" if not out["url"] else "open")
    return out


async def status(fresh: bool = False) -> Dict[str, Any]:
    global _cache
    at, kept = _cache
    if kept is not None and not fresh and time.monotonic() - at < KEEP_S:
        return dict(kept)
    loop = asyncio.get_event_loop()
    answer = await loop.run_in_executor(None, read_status)
    _cache = (time.monotonic(), answer)
    return dict(answer)


def forget() -> None:
    """After serving starts or stops, the next status() asks Tailscale again."""
    global _cache
    _cache = (0.0, None)
