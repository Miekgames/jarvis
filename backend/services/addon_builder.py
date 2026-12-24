"""Self-upgrade (3.0, the owner's list 67): Claude Code builds an add-on, JARVIS checks it, the owner says yes.

An add-on is a JARVIS plugin (services/plugins.py): its own folder with a manifest (plugin.json) and a small program
that runs as its own process, with none of JARVIS's keys or settings. The builder:

  1. Looks for an existing way: JARVIS's own everyday words, and the add-ons it has, already do it? Then it says so.
  2. Prepares a workspace: a fresh folder under add-on builds (never the plugins folder), with the plugin template.
  3-5. Claude Code (headless, in that folder only, standard library only, no installs) designs it (PLAN.md), writes it
     and tests it. Its tool calls move the steps along and fill "Written so far".
  6. Review: JARVIS itself reads the manifest, checks every file is inside the folder, runs the add-on's own tests,
     and starts it to see the tools it really offers (the live preview).
  7. Your approval: "Built and tested. Not installed yet." -- what it does, where it goes, what it can read, write and
     reach, that JARVIS's own code isn't touched, and the words to say. Nothing more happens without a yes.
  8. Install: copied into the plugins folder and turned on with the fingerprint that was shown; changed since? No.

Stop ends it at any step; nothing is installed. Every add-on can be turned off, changed (a new build from it) or
removed (moved to a removed-add-ons folder, not deleted). Building needs the "Hand coding projects to Claude Code"
permission and asks first, every time; it never happens in the tests (a pretend Claude Code stands in).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("jarvis.addon_builder")

STEPS = ("Look for an existing way", "Prepare the workspace", "Design", "Write", "Test", "Review", "Your approval",
         "Install")
TOOLS = ["Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "LS", "TodoWrite", "Bash(python:*)", "Bash(py:*)"]
REFUSED = ["WebFetch", "WebSearch", "Bash(pip:*)", "Bash(curl:*)", "Bash(git push:*)", "Bash(powershell:*)",
           "Bash(rm -rf:*)", "Bash(del:*)", "Bash(rmdir:*)"]
TEST_SECONDS, PREVIEW_SECONDS = 90, 12
_FREE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
_FILLER = {"a", "an", "the", "me", "my", "that", "which", "to", "for", "of", "and", "it", "can", "will", "add-on",
           "addon", "plugin", "build", "make", "write", "create", "jarvis", "please", "new", "so", "i", "you"}

_VERBS = {"tells", "tell", "shows", "show", "gives", "give", "says", "say", "lets", "let", "does", "do", "adds", "add",
          "tracks", "track", "keeps", "keep", "helps", "help", "reminds", "remind", "counts", "count", "lists", "list",
          "plays", "play", "checks", "check", "finds", "find", "gets", "get", "reads", "read", "turns", "turn",
          "puts", "put", "sends", "send", "converts", "convert", "translates", "translate", "displays", "display",
          "logs", "log", "creates", "makes", "builds", "writes", "generates", "generate", "calculates",
          "calculate", "works", "work", "out", "saves", "save", "stores", "store", "opens", "open", "runs", "run"}

Spawn = Callable[..., Awaitable[Any]]


def name_for(ask: str) -> str:
    """A short folder name from what was asked: "tells me the moon phase" -> "moon-phase"."""
    ask = re.sub(r"^(?:an?\s+)?(?:add-?on|plugin)\s+(?:that|which|to|for)\s+", "", (ask or "").strip(), flags=re.I)
    words = [w for w in re.findall(r"[a-z0-9]+", ask.lower()) if w not in _FILLER and len(w) > 1]
    while len(words) > 1 and words[0] in _VERBS:                 # "adds a habit tracker" -> "habit-tracker" (not "adds-...")
        words = words[1:]
    name = "-".join(words[:3])[:30].strip("-")
    return name if _FREE.match(name or "") else "my-add-on"


def brief(ask: str) -> str:
    return (
        f"You are building a JARVIS add-on in this folder, unattended; the owner can't answer questions. "
        f"The owner asked for: \"{ask.strip()}\".\n\n"
        "An add-on is a JARVIS plugin, already started here from the template:\n"
        "- plugin.json: title, version, author (\"Built by Claude Code for JARVIS\"), description, \"server\": "
        "\"server.py\", \"needs\" (only \"internet\", \"files\" or \"apps\", and only what it really uses), and "
        "\"says\": everyday words that reach its tools, like {\"words\": \"roll {dice}\", \"tool\": \"roll\", "
        "\"arguments\": {\"dice\": \"{dice}\"}}.\n"
        "- server.py: an MCP server on stdin/stdout using only Python's standard library. Keep the template's "
        "protocol code; change its tools (TOOLS).\n"
        "- test_addon.py: unittest tests that import server.py and check each tool; run them with "
        "`python -m unittest test_addon.py`.\n\n"
        "Work in this order: 1. Design: write PLAN.md (what it does, its tools, its words, what it needs). "
        "2. Write plugin.json and server.py. 3. Test: write test_addon.py and run it until it passes. "
        "4. Review: read your code again for mistakes and for anything it does that it doesn't need to; fix them "
        "and run the tests again.\n\n"
        "Rules: stay in this folder. Standard library only: install nothing. No network unless the ask needs it "
        "(then list \"internet\" in needs). Never read or write JARVIS's own files, keys or settings. Finish with a "
        "short report: what it does, its tools and what you tested.")


def command(exe: Path, ask: str) -> List[str]:
    return [str(exe), "-p", brief(ask), "--output-format", "stream-json", "--verbose",
            "--permission-mode", "acceptEdits", "--allowedTools", ",".join(TOOLS),
            "--disallowedTools", ",".join(REFUSED)]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AddonBuilder:
    def __init__(self, data_dir: Path, plugins: Any, said: Optional[Callable[[str], Awaitable[Optional[str]]]] = None,
                 notifications: Any = None, audit: Any = None, publish: Optional[Callable[[str, Dict[str, Any]], None]] = None,
                 find_claude: Optional[Callable[[], Optional[Path]]] = None, spawn: Optional[Spawn] = None,
                 python: str = sys.executable) -> None:
        self.root = Path(data_dir) / "addon_builds"
        self.removed = Path(data_dir) / "addons_removed"
        self.plugins = plugins
        self.said = said                     # JARVIS's own everyday words: "say X" if it already does it, else None
        self.notifications, self.audit = notifications, audit
        self.publish = publish
        self.find_claude = find_claude
        self.spawn = spawn or asyncio.create_subprocess_exec
        self.python = python
        self.job: Optional[Dict[str, Any]] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = False

    # -- what the screen sees ---------------------------------------------------------------------------------------
    def view(self) -> Dict[str, Any]:
        if self.job is None:
            return {"job": None}
        job = dict(self.job)
        job["seconds"] = round((job.get("ended") or time.monotonic()) - job["t0"])
        job.pop("t0", None), job.pop("ended", None)
        return {"job": job}

    def _changed(self) -> None:
        if self.publish is not None:
            try:
                self.publish("addon.progress", self.view())
            except Exception:
                logger.debug("progress not published", exc_info=True)

    def _step(self, index: int, status: str, note: str = "") -> None:
        steps = self.job["steps"]
        for earlier in steps[:index]:
            if earlier["status"] in ("waiting", "doing"):
                earlier["status"] = "done"
        steps[index]["status"] = status
        if note:
            steps[index]["note"] = note
        self.job["step"] = index
        self._changed()

    async def _record(self, event: str, detail: Dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            await self.audit.record(event, subject=(self.job or {}).get("name", ""), detail=detail)
        except Exception:
            logger.debug("audit failed", exc_info=True)

    # -- building ---------------------------------------------------------------------------------------------------
    def busy(self) -> bool:
        return self.job is not None and self.job["status"] == "building"

    async def build(self, ask: str, anyway: bool = False, change: str = "") -> Dict[str, Any]:
        """Starts a build in the background (the caller has already asked the owner). `change`: an add-on to start from."""
        if self.busy():
            raise ValueError("An add-on is already being built: stop it first, or wait for it.")
        ask = " ".join((ask or "").split())[:600]
        if not ask:
            raise ValueError("What should the add-on do?")
        name = change or name_for(ask)
        self._stop = False
        self.job = {"id": uuid.uuid4().hex[:10], "ask": ask, "name": name, "change": change, "status": "building",
                    "step": 0, "steps": [{"name": s, "status": "waiting", "note": ""} for s in STEPS],
                    "written": [], "claude": {"version": "", "model": "", "cost_usd": None}, "card": None,
                    "message": "", "folder": "", "started": _now(), "t0": time.monotonic(), "anyway": anyway}
        self._changed()
        await self._record("addon.build", {"ask": ask, "change": change})
        self._task = asyncio.ensure_future(self._run())
        return self.view()

    def stop(self) -> Dict[str, Any]:
        if not self.busy():
            return self.view()
        self._stop = True
        return self.view()

    async def _end(self, status: str, message: str, failed_step: Optional[int] = None) -> None:
        job = self.job
        job["status"], job["message"], job["ended"] = status, message, time.monotonic()
        if failed_step is not None:
            job["steps"][failed_step]["status"] = "failed" if status == "failed" else "stopped"
        self._changed()
        await self._record(f"addon.{status}", {"message": message[:300]})

    async def _run(self) -> None:
        job = self.job
        try:
            # 1. an existing way
            self._step(0, "doing")
            existing = await self._existing(job["ask"]) if not job["anyway"] and not job["change"] else None
            if existing:
                job["steps"][0]["note"] = existing
                await self._end("existing", f"JARVIS can already do that: {existing} Say “build it anyway” to make "
                                            "an add-on all the same.")
                return
            self._step(0, "done", "Nothing JARVIS has does it already." if not job["change"]
                       else f"Changing the {job['change']} add-on.")
            # 2. the workspace
            self._step(1, "doing")
            folder = self._workspace(job["name"], job["change"])
            job["folder"] = str(folder)
            self._step(1, "done", f"A folder of its own: {folder.name}")
            # 3-5. Claude Code
            exe = self.find_claude() if self.find_claude is not None else None
            if exe is None:
                await self._end("failed", "Claude Code isn't installed on this PC, so it can't build add-ons. (It comes "
                                          "with the Claude desktop app, or from claude.com/claude-code.)", 2)
                return
            self._step(2, "doing")
            ok = await self._claude(exe, folder)
            if not ok:
                return
            # 6. JARVIS's own review: tests, manifest, folder, live preview
            self._step(4, "doing", "JARVIS is running its tests itself")
            tests = await self._tests(folder)
            if not tests["passed"]:
                await self._end("failed", f"Its tests didn't pass when JARVIS ran them: {tests['said']}", 4)
                return
            self._step(4, "done", tests["said"])
            self._step(5, "doing")
            card = await self._review(folder, tests)
            if card.get("problem"):
                await self._end("failed", f"It can't be installed: {card['problem']}.", 5)
                return
            job["card"] = card
            self._step(5, "done", "Manifest, folder and tools checked; it starts.")
            # 7. the owner's yes
            self._step(6, "doing", "Waiting for your yes")
            job["status"], job["message"] = "ready", "Built and tested. Not installed yet."
            job["ready_at"] = time.time()
            job["ended"] = time.monotonic()
            self._changed()
            await self._record("addon.ready", {"fingerprint": card["fingerprint"], "needs": card["needs"]})
            if self.notifications is not None:
                try:
                    await self.notifications.create(title="Add-on built", body=f"{card['title']}: built and tested, not "
                                                    "installed yet. Say “yep” or press Install.", priority="normal",
                                                    source="addons")
                except Exception:
                    logger.debug("notify failed", exc_info=True)
        except _Stopped:
            await self._end("stopped", "Stopped. Nothing was installed.", job["step"])
        except Exception as exc:                                   # noqa: BLE001 -- said, not swallowed
            logger.exception("add-on build failed")
            await self._end("failed", f"The build stopped: {str(exc)[:200]}", job["step"])

    async def _existing(self, ask: str) -> Optional[str]:
        what = re.sub(r"^(?:an?\s+)?(?:add-?on|plugin)\s+(?:that|which|to|for)\s+", "", ask, flags=re.I).strip()
        tries = [what, re.sub(r"^(tells|shows|gives)\s+me\s+", r"tell me ", what, flags=re.I),
                 re.sub(r"^(tells|shows|gives|says)\b", lambda m: m.group(1)[:-1], what, flags=re.I)]
        for words in dict.fromkeys(t for t in tries if t):
            plugin = None
            try:
                plugin = self.plugins.said(words) if self.plugins is not None else None
            except Exception:
                plugin = None
            if plugin:
                return f"one of your add-ons answers “{words}”."
            if self.said is not None:
                found = await self.said(words)
                if found:
                    return f"say “{words}”."
        return None

    def _workspace(self, name: str, change: str) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        folder, n = self.root / name, 2
        while folder.exists():
            folder, n = self.root / f"{name}-{n}", n + 1
        if change:
            source = Path(self.plugins.root) / change
            if not source.is_dir():
                raise ValueError(f"There's no add-on called {change}.")
            shutil.copytree(source, folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            return folder
        from .plugins import EXAMPLES

        folder.mkdir(parents=True)
        title = name.replace("-", " ").title()
        template = (EXAMPLES / "template_server.txt").read_text(encoding="utf-8")
        (folder / "server.py").write_text(template.format(title=title, name=name, version="0.1.0"), encoding="utf-8")
        manifest = {"title": title, "version": "0.1.0", "author": "Built by Claude Code for JARVIS",
                    "description": "", "server": "server.py", "needs": [], "says": []}
        (folder / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return folder

    async def _claude(self, exe: Path, folder: Path) -> bool:
        job = self.job
        try:
            process = await self.spawn(*command(exe, job["ask"] if not job["change"] else
                                                f"Change the {job['change']} add-on: {job['ask']}"),
                                       cwd=str(folder), stdin=asyncio.subprocess.DEVNULL,
                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                       limit=16 * 1024 * 1024)
        except (OSError, ValueError) as exc:
            await self._end("failed", f"Claude Code wouldn't start: {exc}", 2)
            return False
        result: Dict[str, Any] = {}
        try:
            while True:
                if self._stop:
                    process.kill()
                    raise _Stopped()
                try:
                    line = await asyncio.wait_for(process.stdout.readline(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                if not line:
                    break
                try:
                    from ..autonomy.claude_code import _decode

                    event = json.loads(_decode(line))
                except ValueError:
                    continue
                self._follow(event, folder)
                if event.get("type") == "result":
                    result = event
        finally:
            if getattr(process, "returncode", 0) is None:
                try:
                    await asyncio.wait_for(process.wait(), timeout=10)
                except asyncio.TimeoutError:
                    process.kill()
        if result.get("total_cost_usd") is not None:
            job["claude"]["cost_usd"] = round(float(result["total_cost_usd"]), 4)
        outside = [w for w in job["written"] if w.startswith("..") or os.path.isabs(w)]
        if outside:
            await self._end("failed", "Claude Code wrote outside the add-on's folder (" + ", ".join(outside[:3]) +
                            "), so this add-on won't be offered.", job["step"])
            return False
        if not result or (result.get("is_error") and not job["written"]):
            said = str(result.get("result") or "Claude Code stopped without finishing.")
            await self._end("failed", said[:300], job["step"])
            return False
        self._step(3 if job["step"] < 3 else job["step"], "done")
        return True

    def _follow(self, event: Dict[str, Any], folder: Path) -> None:
        """Moves the steps on from what Claude Code is doing, and keeps the files it writes."""
        job = self.job
        if event.get("type") == "system" and event.get("subtype") == "init":
            job["claude"]["version"] = str(event.get("claude_code_version") or "")
            job["claude"]["model"] = str(event.get("model") or "")
            self._changed()
            return
        if event.get("type") != "assistant":
            return
        for block in (event.get("message") or {}).get("content") or []:
            if block.get("type") != "tool_use":
                continue
            name, args = block.get("name", ""), block.get("input") or {}
            path = args.get("file_path") or ""
            if name in ("Write", "Edit", "MultiEdit") and path:
                try:
                    shown = os.path.relpath(Path(path).resolve(), folder.resolve())
                except ValueError:                       # another drive
                    shown = str(path)
                shown = shown.replace("\\", "/")
                if shown not in job["written"]:
                    job["written"].append(shown)
                lower = shown.lower()
                if lower == "plan.md":
                    stage = 2
                elif lower.startswith("test") or "/test" in lower:
                    stage = 4
                else:
                    stage = 3
            elif name == "Bash" and re.search(r"unittest|pytest|test_", str(args.get("command") or "")):
                stage = 4
            else:
                continue
            if stage >= job["step"]:
                self._step(stage, "doing")

    async def _tests(self, folder: Path) -> Dict[str, Any]:
        tests = sorted(p.name for p in folder.glob("test*.py"))
        if not tests:
            return {"passed": False, "said": "it has no tests."}
        env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "TEMP", "TMP", "PATHEXT")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            process = await asyncio.create_subprocess_exec(
                # -E -s -B, not -I: its tests import server.py from its own folder, which -I would leave out.
                self.python, "-E", "-s", "-B", "-m", "unittest", "-v", *tests, cwd=str(folder), env=env,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            out, _ = await asyncio.wait_for(process.communicate(), timeout=TEST_SECONDS)
        except asyncio.TimeoutError:
            process.kill()
            return {"passed": False, "said": f"they took over {TEST_SECONDS} seconds."}
        text = out.decode("utf-8", "replace")
        ran = re.search(r"Ran (\d+) tests?", text)
        count = int(ran.group(1)) if ran else 0
        if process.returncode != 0 or not count:
            last = [line for line in text.strip().splitlines() if line.strip()][-3:]
            return {"passed": False, "said": " ".join(last)[:300] or "they failed."}
        return {"passed": True, "count": count, "said": f"{count} test{'s' if count != 1 else ''} passed"}

    async def _preview(self, server: str, folder: Path) -> Dict[str, Any]:
        """Starts the add-on the way JARVIS will (its own process, nothing of JARVIS's) and asks for its tools."""
        env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "TEMP", "TMP")}
        process = await asyncio.create_subprocess_exec(
            self.python, "-I", server, cwd=str(folder), env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                "clientInfo": {"name": "jarvis-addon-check", "version": "1"}}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        try:
            process.stdin.write("".join(json.dumps(m) + "\n" for m in messages).encode("utf-8"))
            await process.stdin.drain()
            deadline = time.monotonic() + PREVIEW_SECONDS
            while time.monotonic() < deadline:
                line = await asyncio.wait_for(process.stdout.readline(), timeout=max(0.1, deadline - time.monotonic()))
                if not line:
                    break
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if reply.get("id") == 2:
                    tools = (reply.get("result") or {}).get("tools") or []
                    return {"starts": True, "tools": [{"name": str(t.get("name", "")),
                                                       "description": str(t.get("description", ""))[:160]}
                                                      for t in tools][:20]}
            return {"starts": False, "said": "it didn't list its tools."}
        except (asyncio.TimeoutError, OSError, ValueError):
            return {"starts": False, "said": "it didn't answer when started."}
        finally:
            if process.returncode is None:
                process.kill()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass

    async def _review(self, folder: Path, tests: Dict[str, Any]) -> Dict[str, Any]:
        from .plugins import NEEDS, read

        resolved = folder.resolve()
        for path in folder.rglob("*"):
            if path.is_symlink() or resolved not in path.resolve().parents and path.resolve() != resolved:
                return {"problem": "it has a file that points outside its folder"}
        plugin = read(folder)
        if plugin.get("problem"):
            return {"problem": plugin["problem"]}
        preview = await self._preview(plugin["server"], folder)
        if not preview.get("starts"):
            return {"problem": preview.get("said", "it doesn't start")}
        offered = {t["name"] for t in preview["tools"]}
        missing = sorted({s["tool"] for s in plugin["says"]} - offered)
        if missing:
            return {"problem": f"its words point at tools it doesn't have ({', '.join(missing)})"}
        needs = plugin["needs"]
        return {
            "title": plugin["title"], "description": plugin["description"], "version": plugin["version"],
            "fingerprint": plugin["fingerprint"], "needs": needs, "tests": tests["said"],
            "preview": preview["tools"],
            "grid": {
                "goes": f"Its own folder in JARVIS's add-ons ({self.job['change'] or plugin['name']}); off until you say yes",
                "can_read": "Files on this PC" if "files" in needs else "Only what each request gives it",
                "can_write": "Files on this PC" if "files" in needs else "Nothing on this PC",
                "internet": "Yes" if "internet" in needs else "No",
                "my_code": "Not touched: it runs as its own program, with none of JARVIS's keys or settings",
                "you_can_say": [s["words"] for s in plugin["says"]] or ["(no words of its own: JARVIS uses its tools)"],
                "programs": "Opens or controls other programs" if "apps" in needs else "",
            },
            "needs_words": [NEEDS[n] for n in needs],
        }

    # -- the owner's answer -----------------------------------------------------------------------------------------
    async def install(self, fingerprint_seen: str = "") -> Dict[str, Any]:
        job = self.job
        if job is None or job["status"] != "ready":
            raise ValueError("There's no add-on waiting to be installed.")
        card, folder = job["card"], Path(job["folder"])
        from .plugins import fingerprint

        now = fingerprint(folder)
        if now != card["fingerprint"] or (fingerprint_seen and fingerprint_seen != card["fingerprint"]):
            await self._end("failed", "It changed after it was checked, so it wasn't installed. Build it again.", 7)
            return self.view()
        self._step(6, "done", "You said yes")
        self._step(7, "doing")
        name = job["change"] or folder.name
        target = Path(self.plugins.root) / name
        if job["change"] and target.exists():
            await self.plugins.turn_off(name)
            self._park(target)
        elif target.exists():
            n = 2
            while (Path(self.plugins.root) / f"{name}-{n}").exists():
                n += 1
            name, target = f"{name}-{n}", Path(self.plugins.root) / f"{name}-{n}"
        shutil.copytree(folder, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.plugins.scan()
        shown = await self.plugins.turn_on(name, fingerprint_seen=card["fingerprint"])
        self._step(7, "done", f"Installed as {name}")
        job["status"], job["message"], job["installed_as"] = "installed", f"{card['title']} is installed and on.", name
        self._changed()
        await self._record("addon.installed", {"as": name, "fingerprint": card["fingerprint"]})
        return {**self.view(), "plugin": shown}

    async def not_now(self) -> Dict[str, Any]:
        job = self.job
        if job is None or job["status"] != "ready":
            raise ValueError("There's no add-on waiting.")
        job["status"], job["message"] = "kept", "Not installed. It's kept, so you can install it later."
        job["steps"][6]["note"] = "Not now"
        self._changed()
        await self._record("addon.not_now", {})
        return self.view()

    async def install_kept(self) -> Dict[str, Any]:
        if self.job is not None and self.job["status"] == "kept":
            self.job["status"] = "ready"
        return await self.install()

    def _park(self, folder: Path) -> Path:
        self.removed.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self.removed / f"{folder.name}-{stamp}"
        shutil.move(str(folder), str(target))
        return target

    async def remove(self, name: str) -> Dict[str, Any]:
        """Off, then moved to the removed-add-ons folder (kept, not deleted)."""
        folder = Path(self.plugins.root) / name
        if not _FREE.match(name or "") or not folder.is_dir():
            raise KeyError(name)
        try:
            await self.plugins.turn_off(name)
        except KeyError:
            pass
        parked = self._park(folder)
        self.plugins.scan()
        await self._record("addon.removed", {"name": name, "kept_in": str(parked)})
        return {"removed": name, "kept_in": str(parked)}


class _Stopped(Exception):
    pass


__all__ = ["AddonBuilder", "STEPS", "brief", "command", "name_for"]
