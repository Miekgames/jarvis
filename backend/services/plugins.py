"""Plugins (3.0): new skills for JARVIS without changing JARVIS.

A plugin is a folder in the data folder's `plugins` folder:

    plugins/dice/plugin.json     what it is, who made it, what it says it uses, and the words that reach it
    plugins/dice/server.py       the program: an MCP server on stdin/stdout (Python's standard library is enough)

Its tools become JARVIS tools through the MCP plug-in machinery (integrations.mcp_manager), so the same protections
hold: each use is asked about unless the owner says not to for that plugin, none run while the owner is away, its
descriptions and results are screened. On top of that:

  * **Off until looked at.** A new plugin is listed, with its tools and what it says it uses, and does nothing until
    the owner turns it on. A plugin is a program on the PC: the panel says so plainly.
  * **Pinned to what was looked at.** Turning one on keeps a fingerprint of its files. If they change afterwards, it's
    turned off, and the owner is told, until they look at it again.
  * **Nothing of JARVIS's.** It runs as its own process (`python -I`), in its own folder, with a bare environment: no
    keys, no tokens, none of JARVIS's settings. It gets the arguments of each call and nothing else.
  * **Written down.** Turning one on or off, and every call, goes in the audit log.

Its words ("roll {dice}", "flip a coin") reach its tools without the model, after JARVIS's own words, so a plugin
can never take over something JARVIS already understands.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.plugins")

STATE = "plugins"                                    # settings: {name: {"on", "fingerprint", "ask"}}
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
NEEDS = {"internet": "uses the internet", "files": "reads or writes files on this PC",
         "apps": "opens or controls other programs"}
MAX_FILES, MAX_BYTES, MAX_SAYS = 200, 5_000_000, 30
EXAMPLES = Path(__file__).parent / "plugin_examples"
_SLOT = re.compile(r"\{([a-z_][a-z0-9_]{0,30})\}")


def server_of(name: str) -> str:
    return "plugin_" + name.replace("-", "_")


def fingerprint(folder: Path) -> str:
    """All of its files, as they are: a change to any of them is a change."""
    digest, count, size = hashlib.sha256(), 0, 0
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        relative = path.relative_to(folder).as_posix()
        if "__pycache__" in relative.split("/") or relative.endswith(".pyc"):
            continue
        data = path.read_bytes()
        count, size = count + 1, size + len(data)
        if count > MAX_FILES or size > MAX_BYTES:
            raise ValueError(f"it has more than {MAX_FILES} files or {MAX_BYTES // 1_000_000} MB")
        digest.update(relative.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
    return digest.hexdigest()


def _pattern(words: str) -> "re.Pattern[str]":
    """"roll {dice}" -> roll\\s+(?P<dice>.+?): its {slots} take whatever is said there."""
    parts, at = [], 0
    for found in _SLOT.finditer(words):
        parts.append(re.escape(words[at:found.start()]))
        parts.append(rf"(?P<{found.group(1)}>.+?)")
        at = found.end()
    parts.append(re.escape(words[at:]))
    return re.compile(re.sub(r"(?:\\ | )+", r"\\s+", "".join(parts)), re.I)


def read(folder: Path) -> Dict[str, Any]:
    """One plugin, read and checked. {"problem": "..."} says why it can't be used."""
    from ..core.screening import screener

    name = folder.name
    plugin: Dict[str, Any] = {"name": name, "title": name, "version": "", "author": "", "description": "",
                              "needs": [], "says": [], "folder": str(folder), "problem": ""}
    if not NAME.match(name):
        return {**plugin, "problem": "its folder name must be short, lower case, with only letters, numbers and -"}
    try:
        manifest = json.loads((folder / "plugin.json").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("it isn't an object")
    except (OSError, ValueError) as exc:
        return {**plugin, "problem": f"its plugin.json can't be read ({str(exc)[:120]})"}
    text = lambda key, most: " ".join(str(manifest.get(key) or "").split())[:most]          # noqa: E731
    plugin.update(title=text("title", 60) or name, version=text("version", 20), author=text("author", 80),
                  description=text("description", 300))
    for words in (plugin["title"], plugin["description"]):
        if screener.scan(words):
            return {**plugin, "problem": "its description tries to give JARVIS orders"}
    server = (folder / str(manifest.get("server") or "server.py")).resolve()
    if folder.resolve() not in server.parents or server.suffix != ".py" or not server.is_file():
        return {**plugin, "problem": "its server must be a .py file inside its own folder"}
    plugin["server"] = str(server)
    needs = manifest.get("needs") or []
    if not isinstance(needs, list) or any(n not in NEEDS for n in needs):
        return {**plugin, "problem": "its “needs” can only list " + ", ".join(sorted(NEEDS))}
    plugin["needs"] = list(dict.fromkeys(needs))
    says = manifest.get("says") or []
    if not isinstance(says, list) or len(says) > MAX_SAYS:
        return {**plugin, "problem": f"its “says” must be a list of up to {MAX_SAYS}"}
    for entry in says:
        if not isinstance(entry, dict) or not isinstance(entry.get("words"), str) or not isinstance(entry.get("tool"), str):
            return {**plugin, "problem": "each of its “says” needs words and a tool"}
        words = " ".join(entry["words"].split())
        slots = set(_SLOT.findall(words))
        arguments = entry.get("arguments") or {}
        if not 2 <= len(words) <= 80 or not isinstance(arguments, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", entry["tool"]):
            return {**plugin, "problem": f"its words “{words[:40]}” aren't right"}
        used = {s for v in arguments.values() if isinstance(v, str) for s in _SLOT.findall(v)}
        try:
            _pattern(words)
        except re.error:
            return {**plugin, "problem": f"its words “{words[:40]}” use a {{slot}} twice"}
        if not used <= slots:
            return {**plugin, "problem": f"its words “{words[:40]}” use a {{slot}} they don't have"}
        plugin["says"].append({"words": words, "tool": entry["tool"], "arguments": arguments})
    # 3.0 ordering: a shop. Its quote stays a tool the model can use; its order and cancel are only ever called by
    # JARVIS's orderer, inside the owner's limits (services/shopping.py).
    shop = manifest.get("shop")
    if shop is not None:
        tool = lambda v: isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v) is not None   # noqa: E731
        if not isinstance(shop, dict) or not tool(shop.get("quote")) or not tool(shop.get("order")) \
                or (shop.get("cancel") not in (None, "") and not tool(shop.get("cancel"))):
            return {**plugin, "problem": "its “shop” needs the names of its quote and order tools (and cancel, if "
                                         "it has one)"}
        plugin["shop"] = {"quote": shop["quote"], "order": shop["order"], "cancel": shop.get("cancel") or ""}
    try:
        plugin["fingerprint"] = fingerprint(folder)
    except (OSError, ValueError) as exc:
        return {**plugin, "problem": f"it can't be checked: {exc}"}
    return plugin


class Plugins:
    def __init__(self, root: Path, mcp, settings_store, audit=None, notifications=None, registry=None) -> None:
        self.root = Path(root)
        self.mcp = mcp
        self.settings_store = settings_store
        self.audit = audit
        self.notifications = notifications
        self.registry = registry if registry is not None else getattr(mcp, "registry", None)
        self.found: Dict[str, Dict[str, Any]] = {}
        self.running: Dict[str, Dict[str, Any]] = {}         # name -> its MCP server's description

    # -- what there is ----------------------------------------------------------
    def _state(self) -> Dict[str, Dict[str, Any]]:
        state = self.settings_store.get_cached(STATE, {}) if self.settings_store is not None else {}
        return dict(state) if isinstance(state, dict) else {}

    async def _keep(self, state: Dict[str, Dict[str, Any]]) -> None:
        await self.settings_store.set(STATE, state, actor="owner")

    def scan(self) -> List[Dict[str, Any]]:
        """Every plugin folder, and where each stands: new, on, off, changed or broken."""
        state = self._state()
        found: Dict[str, Dict[str, Any]] = {}
        if self.root.is_dir():
            for folder in sorted(p for p in self.root.iterdir() if p.is_dir()):
                plugin = read(folder)
                kept = state.get(folder.name) or {}
                plugin["ask"] = bool(kept.get("ask", True))
                if plugin["problem"]:
                    plugin["state"] = "broken"
                elif not kept:
                    plugin["state"] = "new"
                elif kept.get("fingerprint") != plugin["fingerprint"]:
                    plugin["state"] = "changed"            # looked at once, but not as it is now
                else:
                    plugin["state"] = "on" if kept.get("on") else "off"
                found[folder.name] = plugin
        self.found = found
        return [self._shown(p) for p in found.values()]

    def _shown(self, plugin: Dict[str, Any]) -> Dict[str, Any]:
        server = self.running.get(plugin["name"]) or {}
        return {**{k: v for k, v in plugin.items() if k != "server"},
                "needs_words": [NEEDS[n] for n in plugin.get("needs") or []],
                "running": server.get("state", ""), "error": server.get("error", ""),
                "tools": server.get("tools", []), "skipped": server.get("skipped", [])}

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        self.scan()
        wanted = _name_of(name)
        for plugin in self.found.values():
            if plugin["name"] == wanted or _name_of(plugin["title"]) == wanted:
                return plugin
        return None

    # -- on and off ---------------------------------------------------------------
    async def start(self) -> None:
        """At start-up: the plugins that are on, if they're still what the owner looked at."""
        self.scan()
        for plugin in list(self.found.values()):
            if plugin["state"] == "on":
                await self._attach(plugin)
            elif plugin["state"] == "changed" and (self._state().get(plugin["name"]) or {}).get("on"):
                await self._changed(plugin)

    async def turn_on(self, name: str, fingerprint_seen: str = "") -> Dict[str, Any]:
        plugin = self.get(name)
        if plugin is None:
            raise KeyError(name)
        if plugin["problem"]:
            raise ValueError(f"The {plugin['title']} plugin can't be used: {plugin['problem']}.")
        if fingerprint_seen and fingerprint_seen != plugin["fingerprint"]:
            raise ValueError(f"The {plugin['title']} plugin changed while you were looking at it: look again.")
        state = self._state()
        state[plugin["name"]] = {**(state.get(plugin["name"]) or {}), "on": True, "fingerprint": plugin["fingerprint"],
                                 "since": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        state[plugin["name"]].setdefault("ask", True)
        await self._keep(state)
        await self._record("plugin.on", plugin, {"fingerprint": plugin["fingerprint"], "needs": plugin["needs"]})
        self.scan()
        await self._attach(self.found[plugin["name"]])
        return self._shown(self.found[plugin["name"]])

    async def turn_off(self, name: str) -> Dict[str, Any]:
        plugin = self.get(name)
        if plugin is None:
            raise KeyError(name)
        state = self._state()
        if plugin["name"] in state:
            state[plugin["name"]] = {**state[plugin["name"]], "on": False}
            await self._keep(state)
        await self._detach(plugin["name"])
        await self._record("plugin.off", plugin, {})
        self.scan()
        return self._shown(self.found[plugin["name"]])

    async def set_ask(self, name: str, ask: bool) -> Dict[str, Any]:
        plugin = self.get(name)
        if plugin is None:
            raise KeyError(name)
        state = self._state()
        state[plugin["name"]] = {**(state.get(plugin["name"]) or {}), "ask": bool(ask)}
        await self._keep(state)
        await self._record("plugin.ask" if ask else "plugin.no_asking", plugin, {})
        self.scan()
        if self.found[plugin["name"]]["state"] == "on":
            await self._attach(self.found[plugin["name"]])              # its tools, asked about or not
        return self._shown(self.found[plugin["name"]])

    async def _attach(self, plugin: Dict[str, Any]) -> None:
        if self.mcp is None:
            return
        server = server_of(plugin["name"])
        self.mcp.attach(server, {
            "transport": "stdio", "command": sys.executable, "args": ["-I", plugin["server"]],
            "cwd": plugin["folder"], "env": {}, "clean_env": True, "url": "", "headers": {},
            "enabled": True, "trusted": not plugin.get("ask", True), "include": [],
            "exclude": [t for k, t in (plugin.get("shop") or {}).items() if k != "quote" and t]})
        described = await self.mcp.connect(server)
        self.running[plugin["name"]] = described
        for tool in described.get("tools") or []:
            self._audited(tool["name"], plugin, tool["tool"])

    async def _detach(self, name: str) -> None:
        self.running.pop(name, None)
        if self.mcp is not None:
            await self.mcp.detach(server_of(name))

    async def _changed(self, plugin: Dict[str, Any]) -> None:
        state = self._state()
        state[plugin["name"]] = {**(state.get(plugin["name"]) or {}), "on": False}
        await self._keep(state)
        await self._detach(plugin["name"])
        await self._record("plugin.changed", plugin, {"fingerprint": plugin.get("fingerprint", "")}, result="off")
        if self.notifications is not None:
            try:
                await self.notifications.create(
                    title=f"The {plugin['title']} plugin is off",
                    body=f"Its files changed since you turned it on, so it's off until you look at it again "
                         f"(Plugins).", priority="high", source="security", action={"panel": "plugins"})
            except Exception:
                logger.debug("couldn't say the plugin changed", exc_info=True)

    async def check(self) -> List[str]:
        """Any plugin that's on but whose files changed: off now. Returns their names."""
        before = {n for n, p in self.found.items() if p.get("state") == "on"} | set(self.running)
        self.scan()
        off = []
        for name in before:
            plugin = self.found.get(name)
            if plugin is None or plugin["state"] in ("changed", "broken"):
                if plugin is not None:
                    await self._changed(plugin)
                else:
                    await self._detach(name)
                off.append(name)
        return off

    def _audited(self, registered: str, plugin: Dict[str, Any], remote: str) -> None:
        tool = self.registry.get(registered) if self.registry is not None else None
        if tool is None or getattr(tool.handler, "_audited", False):
            return
        inner = tool.handler

        async def handler(ctx, **arguments):
            # Its files, checked before each use: a plugin changed while on is stopped, not run.
            current = self.found.get(plugin["name"]) or {}
            try:
                same = fingerprint(Path(plugin["folder"])) == current.get("fingerprint")
            except (OSError, ValueError):
                same = False
            if not same:
                await self.check()
                from ..ai.tools.registry import fail

                return fail(f"The {plugin['title']} plugin changed since you turned it on, so it's off until you "
                            "look at it again (Plugins).")
            result = await inner(ctx, **arguments)
            await self._record("plugin.call", plugin, {"tool": remote, "arguments": arguments},
                               result="ok" if getattr(result, "ok", False) else "failed")
            return result

        handler._audited = True                                          # type: ignore[attr-defined]
        tool.handler = handler

    async def _record(self, event: str, plugin: Dict[str, Any], detail: Dict[str, Any], result: str = "ok") -> None:
        if self.audit is None:
            return
        try:
            await self.audit.record(event, subject=plugin["name"], detail={"title": plugin.get("title"), **detail},
                                    result=result)
        except Exception:
            logger.debug("couldn't write %s to the audit log", event, exc_info=True)

    # -- new ones -----------------------------------------------------------------
    def make(self, name: str, title: str = "") -> Dict[str, Any]:
        """A new plugin folder from the template: one "hello" tool, off until looked at."""
        name = _name_of(name)
        if not NAME.match(name):
            raise ValueError("A plugin's name is a few letters, numbers or dashes: “weather-station”.")
        folder = self.root / name
        if folder.exists():
            raise ValueError(f"There's already a plugin called {name}.")
        title = " ".join((title or name.replace("-", " ").title()).split())[:60]
        folder.mkdir(parents=True)
        template = (EXAMPLES / "template_server.txt").read_text(encoding="utf-8")
        (folder / "server.py").write_text(template.format(title=title, name=name, version="0.1.0"), encoding="utf-8")
        manifest = {"title": title, "version": "0.1.0", "author": "", "description": "A new plugin.",
                    "server": "server.py", "needs": [],
                    "says": [{"words": "say hello to {name}", "tool": "hello", "arguments": {"name": "{name}"}}]}
        (folder / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return self._shown(read(folder) | {"state": "new", "ask": True})

    def add_example(self, example: str = "dice") -> Dict[str, Any]:
        source = EXAMPLES / _name_of(example)
        if not source.is_dir():
            raise KeyError(example)
        folder = self.root / source.name
        if folder.exists():
            raise ValueError(f"The {source.name} plugin is already there.")
        shutil.copytree(source, folder)
        self.scan()
        return self._shown(self.found[source.name])

    # -- its words ------------------------------------------------------------------
    # -- 3.0 ordering: shops ------------------------------------------------------------------
    def shops(self) -> List[Dict[str, Any]]:
        """Plugins that are shops: {name, title, on}."""
        self.scan()
        return [{"name": p["name"], "title": p["title"], "on": p["state"] == "on" and p["name"] in self.running,
                 "can_cancel": bool(p["shop"]["cancel"])} for p in self.found.values() if p.get("shop")]

    async def call_shop(self, name: str, which: str, arguments: Dict[str, Any]) -> Tuple[bool, str]:
        """A shop plugin's quote, order or cancel, for JARVIS's orderer only. The same checks as any call: on,
        unchanged since the owner looked at it, and written down. (done, what it said)"""
        self.scan()
        plugin = self.found.get(name)
        if plugin is None or not plugin.get("shop"):
            return False, "there's no such shop plugin."
        if plugin["state"] in ("changed", "broken") and name in self.running:
            await self.check()
            return False, (f"the {plugin['title']} plugin changed since you turned it on, so it's off until you look "
                           "at it again (Plugins).")
        if plugin["state"] != "on" or name not in self.running:
            return False, f"the {plugin['title']} plugin isn't on (Plugins)."
        remote = plugin["shop"].get(which) or ""
        if not remote:
            return False, f"the {plugin['title']} shop can't {which} through JARVIS."
        server = (getattr(self.mcp, "servers", None) or {}).get(server_of(name))
        client = getattr(server, "client", None)
        if client is None or getattr(server, "state", "") != "connected":
            return False, f"the {plugin['title']} plugin isn't running."
        from ..integrations.mcp_client import content_text

        try:
            result = await client.call_tool(remote, arguments)
            text, done = content_text(result) or "", not result.get("isError")
        except Exception as exc:
            text, done = f"it failed: {str(exc)[:200]}", False
        await self._record("plugin.call", plugin, {"tool": remote, "arguments": arguments, "for": "ordering"},
                           result="ok" if done else "failed")
        return done, text

    def said(self, message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
        """A plugin's words, said by themselves: (its tool, the arguments). Only plugins that are on."""
        from ..integrations.mcp_manager import tool_name

        said = " ".join((message or "").strip().rstrip(".!?").replace("’", "'").split())
        if not said:
            return None
        for name in sorted(self.running):
            plugin = self.found.get(name)
            if plugin is None or plugin.get("state") != "on":
                continue
            ranked = sorted(plugin["says"], key=lambda e: len(_SLOT.findall(e["words"])))
            for entry in ranked:
                found = _pattern(entry["words"]).fullmatch(said)
                if not found:
                    continue
                slots = found.groupdict()
                arguments = {key: _SLOT.sub(lambda m: slots.get(m.group(1), ""), value) if isinstance(value, str) else value
                             for key, value in entry["arguments"].items()}
                registered = tool_name(server_of(name), entry["tool"])
                if self.registry is not None and self.registry.get(registered) is None:
                    continue
                return registered, arguments
        return None

    async def close(self) -> None:
        for name in list(self.running):
            await self._detach(name)


def _name_of(text: str) -> str:
    text = re.sub(r"^(?:the|my)\s+", "", " ".join((text or "").strip().lower().split()))
    text = re.sub(r"\s+plug-?in$", "", text)
    return re.sub(r"[^a-z0-9-]+", "-", text).strip("-")
