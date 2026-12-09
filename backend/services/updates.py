"""Software updates through winget.

The owner's rule (2026-12-04): check weekly (the Sunday review lists what has
an update), and install only when they say -- "update them", "update Chrome".
JARVIS never restarts the PC itself.

"Update everything" leaves out what JARVIS itself runs on -- Python, Ollama,
Tailscale, Node.js -- because updating those mid-flight can stop JARVIS or cut
the phone off. They update when named, and the reply says why they were left.

Each install is checked afterwards: an app counts as updated only when winget
no longer lists it as having an update.
"""
from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("jarvis.updates")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CACHE_S = 6 * 3600
INSTALL_TIMEOUT_S = 20 * 60
# What JARVIS runs on: only updated when named.
CAREFUL = re.compile(r"^(?:python\.|ollama\.|tailscale\.|openjs\.nodejs)", re.I)


def parse(output: str) -> List[Dict[str, str]]:
    """winget's upgrade table -> rows. Columns are found from the header line's positions."""
    rows: List[Dict[str, str]] = []
    cols: Optional[List[tuple]] = None
    for raw in output.replace("\r\n", "\n").split("\n"):
        line = raw.split("\r")[-1].rstrip()
        header = re.search(r"Name\s+Id\s+Version\s+Available", line)
        if header:
            line = line[header.start():]          # anything before it is winget's spinner
            names = ["name", "id", "version", "available", "source"]
            heads = ["Name", "Id", "Version", "Available", "Source"]
            starts = [line.find(h) for h in heads]
            cols = [(names[i], starts[i], starts[i + 1] if i + 1 < len(starts) and starts[i + 1] > 0 else None)
                    for i in range(len(heads)) if starts[i] >= 0]
            continue
        if cols is None or not line.strip() or set(line.strip()) <= {"-"}:
            if cols is not None and not line.strip():
                cols = None
            continue
        if re.match(r"^\d+ upgrades? available|^The following packages", line.strip()):
            cols = None
            continue
        row = {name: line[start:end].strip() if end else line[start:].strip() for name, start, end in cols}
        if row.get("id") and row.get("available"):
            rows.append(row)
    return rows


class Updates:
    def __init__(self, audit=None):
        self.audit = audit
        self._cache: Optional[List[Dict[str, str]]] = None
        self._cached_at = 0.0
        self._lock: Optional[asyncio.Lock] = None      # made on first use: Python 3.9 ties it to a loop

    async def _winget(self, *args: str, timeout: float = 180) -> tuple:
        process = await asyncio.create_subprocess_exec(
            "winget", *args, "--disable-interactivity",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            creationflags=_NO_WINDOW)
        try:
            out, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            process.kill()
            raise TimeoutError("winget took too long.")
        return process.returncode, out.decode("utf-8", errors="replace")

    async def available(self, fresh: bool = False) -> List[Dict[str, str]]:
        """Apps with an update waiting: [{name, id, version, available, careful}]."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if not fresh and self._cache is not None and time.time() - self._cached_at < CACHE_S:
                return self._cache
            _, out = await self._winget("upgrade", "--include-unknown")
            rows = [{**r, "careful": bool(CAREFUL.match(r["id"]))} for r in parse(out)]
            self._cache, self._cached_at = rows, time.time()
            return rows

    def pick(self, rows: List[Dict[str, str]], wanted: List[str]) -> tuple:
        """(chosen rows, words that matched nothing). 'all' = everything but the careful ones."""
        if not wanted or any(w.strip().lower() in ("all", "everything", "them", "all of them") for w in wanted):
            return [r for r in rows if not r["careful"]], []
        chosen, missing = [], []
        for word in wanted:
            w = word.strip().lower()
            hit = next((r for r in rows if r["id"].lower() == w), None) or \
                next((r for r in rows if w and (w in r["name"].lower() or w in r["id"].lower())), None)
            if hit is None:
                missing.append(word)
            elif hit not in chosen:
                chosen.append(hit)
        return chosen, missing

    async def install(self, ids: List[str]) -> List[Dict[str, Any]]:
        """Update each app by id, one at a time; then check which really updated."""
        results: List[Dict[str, Any]] = []
        for package in ids:
            try:
                code, out = await self._winget(
                    "upgrade", "--id", package, "--exact", "--silent",
                    "--accept-package-agreements", "--accept-source-agreements",
                    timeout=INSTALL_TIMEOUT_S)
                results.append({"id": package, "exit_code": code, "said": out.strip().splitlines()[-1:] or [""]})
            except Exception as exc:
                results.append({"id": package, "exit_code": None, "said": [str(exc)]})
        left = {r["id"] for r in await self.available(fresh=True)}
        for r in results:
            r["updated"] = r["id"] not in left
        if self.audit is not None:
            try:
                await self.audit.record("updates.install", subject="winget",
                                        detail={"results": results}, result="ok")
            except Exception:
                logger.debug("audit failed", exc_info=True)
        return results

    async def weekly_line(self) -> str:
        """One line for the Sunday review: what has an update, and how to install it."""
        try:
            rows = await self.available(fresh=True)
        except Exception as exc:
            logger.info("couldn't check for updates: %s", exc)
            return ""
        if not rows:
            return "⬆️ Every app is up to date."
        names = [r["name"] for r in rows if not r["careful"]]
        careful = [r["name"] for r in rows if r["careful"]]
        line = f"⬆️ {len(rows)} app{'s' if len(rows) != 1 else ''} can update"
        if names:
            line += ": " + ", ".join(names[:8]) + (f" and {len(names) - 8} more" if len(names) > 8 else "")
        line += ". Say “update them” or name one."
        if careful:
            line += f" ({', '.join(careful[:4])} only when named: JARVIS runs on them.)"
        return line
