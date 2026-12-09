"""Running a terminal command on the owner's PC, for a task they gave.

Whether a command may run without asking is NOT decided here: the Security
Guardian judges it (security/commands.py) before this code is reached, and a
command that changes something has already been approved by the owner -- on
Discord or in the app -- by the time it gets here.

What this does: run it in Windows PowerShell (or cmd), in a folder, with a
time limit, with no window, and return exactly what it printed and its exit
code. A command that runs over its time is killed with everything it started.
Every command is written to the audit log, look-only ones included.
"""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("jarvis.terminal")

DEFAULT_TIMEOUT_S = 60
MAX_TIMEOUT_S = 600
MAX_OUTPUT = 60_000            # characters kept from what a command prints
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _kill_tree(pid: int) -> None:
    try:
        import psutil

        parent = psutil.Process(pid)
        for child in parent.children(recursive=True):
            try:
                child.kill()
            except Exception:
                pass
        parent.kill()
    except Exception:
        logger.debug("couldn't kill %s", pid, exc_info=True)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "cp437", "mbcs"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def argv_for(command: str, program: str = "powershell") -> list:
    if (program or "").lower() == "cmd":
        return ["cmd.exe", "/d", "/c", command]
    # UTF-8 out, so names with accents come back as they are.
    prefix = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", prefix + command]


async def run(command: str, folder: str = "", program: str = "powershell",
              timeout_s: Optional[float] = None) -> Dict[str, Any]:
    """Run one command; {'exit_code', 'output', 'timed_out', 'seconds', 'folder'}."""
    limit = max(1, min(float(timeout_s or DEFAULT_TIMEOUT_S), MAX_TIMEOUT_S))
    where = Path(os.path.expandvars(os.path.expanduser(folder))) if folder else Path.home()
    if not where.is_dir():
        raise FileNotFoundError(f"There's no folder {where}.")
    loop = asyncio.get_event_loop()
    started = loop.time()
    process = await asyncio.create_subprocess_exec(
        *argv_for(command, program), cwd=str(where),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        creationflags=_NO_WINDOW)
    timed_out = False
    try:
        out, _ = await asyncio.wait_for(process.communicate(), timeout=limit)
    except asyncio.TimeoutError:
        timed_out = True
        _kill_tree(process.pid)
        try:
            out, _ = await asyncio.wait_for(process.communicate(), timeout=5)
        except Exception:
            out = b""
    except asyncio.CancelledError:
        _kill_tree(process.pid)
        raise
    text = _decode(out or b"").replace("\r\n", "\n").rstrip()
    if len(text) > MAX_OUTPUT:
        text = text[:MAX_OUTPUT // 2] + "\n…(cut)…\n" + text[-MAX_OUTPUT // 2:]
    return {"exit_code": None if timed_out else process.returncode, "output": text,
            "timed_out": timed_out, "seconds": round(loop.time() - started, 1), "folder": str(where)}
