"""A problem report: one text file, on the desktop, that someone can send to whoever helps them with JARVIS (2.1).

"make a problem report" writes what's useful for finding a fault -- the version, Windows and Python, how
JARVIS started up, which parts are switched on, the AI set-up, recent problems and the errors from its
log -- and nothing personal:

  * no conversations, memories, notes, emails or anything else said or kept (those tables are never read);
  * no keys, tokens or passwords: only whether each key is set;
  * personal details taken out of everything that's left: the owner's name, the Windows user and computer
    name, folder paths under the user's own folder, email addresses, phone numbers, IP and MAC addresses,
    Tailscale names, web addresses' queries, and long tokens.

The file is plain text, so the owner can read all of it before sending it anywhere; JARVIS sends it nowhere.
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import re
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

LOG_ERRORS = 40                       # the most recent errors and warnings, repeats counted once
LOG_DAYS = 7
LOG_TAIL_BYTES = 4 * 1024 * 1024      # read at most this much of the end of the log
# Log lines that quote what was said or answered: kept up to here, the quote left out.
QUOTING = ("reply claimed an action with no tool call", "a step of the request never ran",
           "couldn't answer -- the main model will", "couldn't draft a reply", "asking again", "saying so")


def desktop_folder() -> Path:
    """The desktop as Windows has it (it may have been moved, e.g. into OneDrive)."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as key:
            return Path(winreg.QueryValueEx(key, "Desktop")[0])
    except (OSError, ImportError):
        return Path.home() / "Desktop"


class Scrubber:
    """Takes keys and personal details out of text."""

    def __init__(self, root: Path, owner: str = "", extra: Iterable[str] = ()):
        words: List[tuple] = []
        home = str(Path.home())
        for value, label in ((str(root), "<JARVIS folder>"), (home, "<your folder>"),
                             (home.replace("\\", "/"), "<your folder>")):
            if value and len(value) > 3:
                words.append((value, label))
        for value, label in ((getpass.getuser(), "<you>"), (owner, "<you>"),
                             (socket.gethostname(), "<this PC>"), (os.environ.get("COMPUTERNAME", ""), "<this PC>"),
                             (os.environ.get("USERDOMAIN", ""), "<this PC>")):
            if value and len(value.strip()) >= 3:
                words.append((value.strip(), label))
        for value in extra:
            if value and len(str(value).strip()) >= 3:
                words.append((str(value).strip(), "<private>"))
        words.sort(key=lambda w: -len(w[0]))                # longer first: a path before the name inside it
        self._words = [(re.compile(re.escape(v) if label.endswith("folder>") else rf"(?<![\w]){re.escape(v)}(?![\w])",
                                   re.I), label) for v, label in words]

    _PATTERNS = [
        (re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"), "<email>"),
        (re.compile(r"(?i)\b[\w-]+(?:\.[\w-]+)*\.ts\.net\b"), "<tailscale name>"),
        (re.compile(r"(?i)\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b"), "<MAC address>"),
        (re.compile(r"\b(?!127\.0\.0\.1\b)(?!0\.0\.0\.0\b)(?:\d{1,3}\.){3}\d{1,3}\b"), "<IP address>"),
        (re.compile(r"(?i)\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}\b"), "<IP address>"),
        (re.compile(r"(?<![\w.:+-])(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?|\d{2,4}[ .-])\d{3,4}[ .-]\d{3,4}(?![\w.:-])"),
         "<phone number>"),
        (re.compile(r"\b\d{17,20}\b"), "<id>"),
        (re.compile(r"(?i)(https?://[^\s?#'\"]+)[?#][^\s'\"]*"), r"\1?<removed>"),
        (re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), "<long token>"),
    ]

    def __call__(self, text: Any) -> str:
        from ..core.screening import screener
        from ..core.util import redact

        out = str(text if text is not None else "")
        out, _ = screener.strip_credentials(out)
        out = redact(out)
        for pattern, label in self._words:
            out = pattern.sub(label, out)
        out = re.sub(r"(?i)\b([A-Z]:\\Users\\)[^\\/\s<]+", r"\1<you>", out)
        out = re.sub(r"(?i)(/(?:Users|home)/)[^/\s<]+", r"\1<you>", out)
        # File names can be personal: a quoted path to the closing quote (names have spaces), else to a space.
        out = re.sub(r"(?i)(['\"])(?:<your folder>|[A-Z]:\\Users\\<you>)[\\/][^'\"]*\1", r"\1<a file in your folder>\1", out)
        out = re.sub(r"<your folder>[\\/][^\s'\"<>]*", "<a file in your folder>", out)
        out = re.sub(r"(?i)\b[A-Z]:\\Users\\<you>\\[^\s'\"<>]*", "<a file in your folder>", out)
        for pattern, label in self._PATTERNS:
            out = pattern.sub(label, out)
        return out


def recent_log_problems(log_file: Path, now: Optional[datetime] = None, days: int = LOG_DAYS,
                        limit: int = LOG_ERRORS) -> List[Dict[str, Any]]:
    """The latest warnings and errors in JARVIS's log, each message once with how often it came."""
    if not log_file.is_file():
        return []
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    with open(log_file, "rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - LOG_TAIL_BYTES))
        lines = handle.read().decode("utf-8", errors="replace").splitlines()
    found: Dict[str, Dict[str, Any]] = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        level = str(entry.get("level") or "").lower()
        if level not in ("warning", "error", "critical"):
            continue
        try:
            when = datetime.fromisoformat(str(entry.get("ts")))
        except ValueError:
            continue
        if when < since:
            continue
        message = (str(entry.get("message") or "").strip().splitlines() or [""])[0][:200]
        for quoting in QUOTING:
            if quoting in message:
                message = message[:message.index(quoting) + len(quoting)] + " -- <what was said is left out>"
                break
        error = str(entry.get("error") or "")
        where, last = "", ""
        if error:
            frames = re.findall(r'File "([^"]+)", line (\d+), in (\S+)', error)
            mine = [f for f in frames if "backend" in f[0].replace("\\", "/")]
            if mine:
                path, number, func = mine[-1]
                rel = re.sub(r"/+", "/", path.replace("\\", "/"))
                rel = rel[rel.rfind("backend/"):]
                where = f"{rel}:{number} in {func}"
            tail = [x for x in error.strip().splitlines() if x.strip()]
            last = tail[-1].strip()[:300] if tail else ""
        key = f"{entry.get('logger')}|{message}|{last}"
        item = found.get(key)
        if item is None:
            found[key] = {"first": when, "last": when, "count": 1, "level": level,
                          "logger": str(entry.get("logger") or ""), "message": message, "where": where, "error": last}
        else:
            item["count"] += 1
            item["last"] = max(item["last"], when)
    ordered = sorted(found.values(), key=lambda i: i["last"], reverse=True)[:limit]
    return ordered


def _yes(value: Any) -> str:
    return "yes" if value else "no"


class ProblemReport:
    def __init__(self, root: Path, settings, services: Callable[[str], Any], owner: str = "",
                 extra_private: Iterable[str] = ()):
        self.root = Path(root)
        self.settings = settings
        self._get = services
        self.scrub = Scrubber(self.root, owner, extra_private)

    async def build(self, now: Optional[datetime] = None) -> str:
        from .. import __version__

        now = now or datetime.now(timezone.utc)
        out: List[str] = [f"JARVIS problem report -- {now.astimezone():%Y-%m-%d %H:%M} (local time)",
                          "Made by JARVIS for sending to whoever helps you with it. It has no conversations, "
                          "memories, notes or emails, no keys or passwords, and personal details (names, emails, "
                          "addresses, folder names) are replaced with <...>. Read it before sending if you like.",
                          ""]

        async def section(title: str, build) -> None:
            out.append(f"== {title} ==")
            try:
                lines = await build()
            except Exception as exc:
                lines = [f"(couldn't be read: {type(exc).__name__})"]
            out.extend(self.scrub(line) for line in lines)
            out.append("")

        async def about() -> List[str]:
            import psutil

            marker = self.root / "release.json"
            edition = ("installed from the download" if marker.exists() else
                       "a git copy" if (self.root / ".git").exists() else "a copy that wasn't installed from the download")
            started = datetime.fromtimestamp(psutil.Process(os.getpid()).create_time(), timezone.utc)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage(str(self.root))
            return [f"JARVIS {__version__} ({edition}), running for {_span(now - started)}",
                    f"Windows: {platform.platform()} ({platform.machine()})",
                    f"Python {platform.python_version()} ({'64' if sys.maxsize > 2 ** 32 else '32'}-bit)",
                    f"Processor: {os.cpu_count()} threads; memory {memory.total / 2 ** 30:.0f} GB "
                    f"({memory.percent:.0f}% in use)",
                    f"Free space on JARVIS's drive: {disk.free / 2 ** 30:.0f} GB of {disk.total / 2 ** 30:.0f} GB"]

        async def startup() -> List[str]:
            steps = list(self._get("boot_log") or [])
            if not steps:
                return ["(no start-up record)"]
            return [f"{s.get('label', s.get('key'))}: {s.get('status')}" + (f" -- {s['detail']}" if s.get("detail") else "")
                    for s in steps]

        async def ai() -> List[str]:
            s = self.settings
            keys = {"Anthropic (Claude)": getattr(s, "ANTHROPIC_API_KEY", ""), "OpenAI": getattr(s, "OPENAI_API_KEY", "")}
            for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "MISTRAL_API_KEY",
                         "DEEPSEEK_API_KEY", "XAI_API_KEY"):
                if os.environ.get(name):
                    keys[name.replace("_API_KEY", "").title()] = "set"
            lines = [f"Provider mode: {getattr(s, 'AI_PROVIDER', '?')} ({'local models only' if getattr(s, 'local_only', True) else 'cloud allowed'})",
                     "Keys set (never the keys themselves): " + ", ".join(f"{k} {_yes(v)}" for k, v in keys.items()),
                     f"Privacy mode: {'on' if getattr(s, 'PRIVACY_MODE', False) else 'off'}"]
            try:
                import httpx

                base = getattr(s, "OLLAMA_HOST", "") or "http://127.0.0.1:11434"
                async with httpx.AsyncClient(timeout=4.0) as client:
                    tags = (await client.get(base.rstrip("/") + "/api/tags")).json()
                names = sorted(m.get("name", "") for m in tags.get("models") or [])
                lines.append(f"Ollama: answering, {len(names)} models: {', '.join(names[:20])}")
            except Exception as exc:
                lines.append(f"Ollama: not answering ({type(exc).__name__})")
            return lines

        async def switched_on() -> List[str]:
            store = self._get("settings_store")
            lines = []
            for name, label in (("spotify", "Spotify"), ("email_account", "Email account"), ("discord", "Discord bot"),
                                ("hotword", "Wake word"), ("calendar_feeds", "Calendar feeds")):
                service = self._get(name)
                if service is None:
                    lines.append(f"{label}: not set up")
                    continue
                try:
                    state = getattr(service, "running", None)
                    state = state() if callable(state) else state
                    connected = getattr(service, "connected", None)
                    if callable(connected):
                        connected = connected()
                        if hasattr(connected, "__await__"):
                            connected = await connected
                except Exception as exc:
                    lines.append(f"{label}: couldn't be read ({type(exc).__name__})")
                    continue
                said = [f"running {_yes(state)}"] if isinstance(state, bool) else []
                said += [f"connected {_yes(connected)}"] if isinstance(connected, bool) else []
                lines.append(f"{label}: " + (", ".join(said) or "set up"))
            if store is not None:
                voice = await store.get("voice", {}) or {}
                lines.append("Voice: " + ", ".join(f"{k} {v}" for k, v in sorted(voice.items())
                                                   if isinstance(v, (bool, int, float)))[:400])
            return lines or ["(nothing to say)"]

        async def problems() -> List[str]:
            reliability = self._get("reliability")
            if reliability is None:
                return ["(not running)"]
            status = await reliability.status()
            lines = [f"Last backup: {(status.get('last') or {}).get('ts') or 'none'}"]
            integrity = status.get("integrity") or {}
            if integrity.get("result"):
                lines.append(f"Database check: {integrity['result']}")
            for problem in status.get("problems") or []:
                lines.append(f"Problem: {problem.get('title')} -- {problem.get('body')}")
            if not status.get("problems"):
                lines.append("No problems open.")
            return lines

        async def log() -> List[str]:
            log_file = Path(getattr(self.settings, "DATA_DIR", self.root / "data")) / "logs" / "jarvis.log"
            items = recent_log_problems(log_file, now)
            if not items:
                return [f"No warnings or errors in the last {LOG_DAYS} days."]
            lines = []
            for item in items:
                times = f" (x{item['count']}, last {item['last'].astimezone():%m-%d %H:%M})" if item["count"] > 1 else \
                    f" ({item['last'].astimezone():%m-%d %H:%M})"
                lines.append(f"[{item['level']}] {item['logger']}: {item['message']}{times}")
                if item["where"] or item["error"]:
                    lines.append(f"    {item['where']}{' -- ' if item['where'] and item['error'] else ''}{item['error']}")
            return lines

        await section("This JARVIS and this PC", about)
        await section("How it started", startup)
        await section("AI set-up", ai)
        await section("What's switched on", switched_on)
        await section("Backups and problems", problems)
        await section(f"Warnings and errors in its log (last {LOG_DAYS} days, newest first)", log)
        out.append("-- end of report --")
        return "\n".join(out) + "\n"

    def save(self, text: str, folder: Optional[Path] = None, now: Optional[datetime] = None) -> Path:
        """Write it as a new file (never over another one) and return where."""
        folder = Path(folder) if folder is not None else desktop_folder()
        folder.mkdir(parents=True, exist_ok=True)
        stamp = (now or datetime.now()).strftime("%Y-%m-%d %H%M")
        path = folder / f"JARVIS problem report {stamp}.txt"
        number = 2
        while path.exists():
            path = folder / f"JARVIS problem report {stamp} ({number}).txt"
            number += 1
        with open(path, "x", encoding="utf-8", newline="\r\n") as handle:
            handle.write(text)
        return path


def _span(delta: timedelta) -> str:
    seconds = max(0, int(delta.total_seconds()))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {seconds // 60} min"
