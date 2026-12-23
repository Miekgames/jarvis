"""Plugins said (3.0): "what plugins do I have?", "add the dice example plugin", "turn on the dice plugin" (asks
first, showing what it is), "turn off the dice plugin", "make a plugin called weather station", "check for new
plugins" -- and each plugin's own words ("roll 2d6"), once it's on."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from ...core.util import truncate
from ...services import plugins as plugin_rules
from .registry import ToolRegistry, fail, ok

_PLUG = r"plug-?ins?"
_SAID = (
    ("list_plugins", re.compile(rf"(?:what|which)\s+{_PLUG}\s+(?:do\s+i\s+have|are\s+there|have\s+i\s+got)"
                                rf"|(?:list|show)\s+(?:me\s+)?(?:all\s+)?(?:my\s+|the\s+)?{_PLUG}", re.I)),
    ("check_plugins", re.compile(rf"(?:check|look)\s+for\s+(?:new\s+)?{_PLUG}|reload\s+(?:the\s+|my\s+)?{_PLUG}", re.I)),
    ("add_example_plugin", re.compile(rf"(?:add|install|get)\s+the\s+(?:(?P<example>[a-z0-9-]+)\s+)?example\s+{_PLUG}"
                                      rf"|(?:add|install|get)\s+the\s+example\s+(?P<example2>[a-z0-9-]+)\s+{_PLUG}", re.I)),
    ("make_plugin", re.compile(rf"(?:make|create|start)\s+(?:me\s+)?(?:a\s+)?(?:new\s+)?{_PLUG}\s+(?:called|named)\s+"
                               r"[\"“]?(?P<name>[\w -]{2,40}?)[\"”]?", re.I)),
    ("plugin_on", re.compile(rf"(?:turn|switch)\s+on\s+(?:the\s+|my\s+)?(?P<name>[\w -]{{2,40}}?)\s+{_PLUG}"
                             rf"|(?:enable|use)\s+(?:the\s+|my\s+)?(?P<name2>[\w -]{{2,40}}?)\s+{_PLUG}", re.I)),
    ("plugin_off", re.compile(rf"(?:turn|switch)\s+off\s+(?:the\s+|my\s+)?(?P<name>[\w -]{{2,40}}?)\s+{_PLUG}"
                              rf"|(?:disable|stop\s+using)\s+(?:the\s+|my\s+)?(?P<name2>[\w -]{{2,40}}?)\s+{_PLUG}", re.I)),
)


def plugin_said(message: str, context=None) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?.!").replace("’", "'").split())
    if not said:
        return None
    for tool, pattern in _SAID:
        found = pattern.fullmatch(said)
        if not found:
            continue
        groups = {k: v for k, v in found.groupdict().items() if v}
        if tool == "add_example_plugin":
            return tool, {"example": (groups.get("example") or groups.get("example2") or "dice").lower()}
        if tool in ("plugin_on", "plugin_off", "make_plugin"):
            return tool, {"name": (groups.get("name") or groups.get("name2") or "").strip()}
        return tool, {}
    plugins = context.get("plugins") if context is not None else None
    if plugins is not None:
        return plugins.said(said)
    return None


def _review(plugin: Dict[str, Any]) -> str:
    """What the owner is agreeing to, in a few lines."""
    made = ", ".join(x for x in (plugin.get("version") and f"version {plugin['version']}",
                                plugin.get("author") and f"by {plugin['author']}") if x)
    needs = "; ".join(plugin_rules.NEEDS[n] for n in plugin.get("needs") or []) or "nothing beyond itself"
    words = ", ".join(f"“{e['words']}”" for e in plugin.get("says") or []) or "none"
    return (f"Turn on the {plugin['title']} plugin{f' ({made})' if made else ''}: {plugin.get('description') or ''}\n"
            f"It's a program on this PC (in {plugin['folder']}), started when you turn it on. It says it {needs}. "
            f"Its words: {words}. Each use asks you first until you say otherwise in Plugins.")


def register(registry: ToolRegistry) -> None:

    def _found(ctx, name: str):
        plugins = ctx.get("plugins")
        if plugins is None:
            return None, fail("Plugins aren't available here.")
        plugin = plugins.get(name)
        if plugin is None:
            return None, fail(f"I don't have a plugin called “{truncate(name, 40)}”. “What plugins do I have?” lists them.")
        return plugin, None

    @registry.add(
        "list_plugins",
        "The plugins in JARVIS's plugins folder: what each is, whether it's on, its words and tools.",
        {"type": "object", "properties": {}},
        category="plugins plugin list installed skills add-ons",
    )
    async def list_plugins(ctx):
        plugins = ctx.get("plugins")
        if plugins is None:
            return fail("Plugins aren't available here.")
        found = plugins.scan()
        if not found:
            return ok({"plugins": []}, f"There are no plugins yet. They go in {plugins.root}. “Add the dice example "
                                       "plugin” adds one to try, and “make a plugin called …” starts a new one.")
        words = {"new": "new: off until you look at it", "on": "on", "off": "off",
                 "changed": "off: its files changed since you turned it on", "broken": "can't be used"}
        lines = []
        for plugin in found:
            state = words.get(plugin["state"], plugin["state"])
            if plugin["state"] == "broken":
                state += f" ({plugin['problem']})"
            lines.append(f"**{plugin['title']}** ({state}){': ' + plugin['description'] if plugin['description'] else ''}")
        return ok({"plugins": found}, "\n".join(lines) + "\n\nThey're in Plugins, with what each says it uses.")

    def _prepare_on(ctx, arguments: Dict[str, Any]):
        plugin, problem = _found(ctx, arguments.get("name", ""))
        if problem is not None:
            return problem
        if plugin["problem"]:
            return fail(f"The {plugin['title']} plugin can't be used: {plugin['problem']}.")
        if plugin["state"] == "on":
            return fail(f"The {plugin['title']} plugin is already on.")
        return {"name": plugin["name"], "fingerprint": plugin["fingerprint"], "review": _review(plugin)}

    @registry.add(
        "plugin_on",
        "Turn on one of the plugins in the plugins folder. Shows the owner what it is and asks first.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        permission="plugins.manage",
        risk=Risk.HIGH,
        confirm_summary=lambda a: a.get("review") or f"Turn on the {a.get('name', '')} plugin",
        prepare=_prepare_on,
        category="plugins plugin turn on enable",
    )
    async def plugin_on(ctx, name: str, fingerprint: str = "", review: str = ""):
        plugins = ctx.get("plugins")
        if plugins is None:
            return fail("Plugins aren't available here.")
        try:
            plugin = await plugins.turn_on(name, fingerprint)
        except (KeyError, ValueError) as exc:
            return fail(str(exc).strip("'\""))
        if plugin.get("running") != "connected":
            return fail(f"The {plugin['title']} plugin is on, but its program didn't start: "
                        f"{plugin.get('error') or 'no answer'}. It's in Plugins.")
        tools = ", ".join(t["tool"] for t in plugin.get("tools") or []) or "none"
        words = ", ".join(f"“{e['words']}”" for e in plugin.get("says") or [])
        return ok({"plugin": plugin}, f"🧩 The {plugin['title']} plugin is on. Its tools: {tools}."
                                      + (f" Say {words}." if words else ""))

    @registry.add(
        "plugin_off",
        "Turn off one of the plugins.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        category="plugins plugin turn off disable",
    )
    async def plugin_off(ctx, name: str):
        plugin, problem = _found(ctx, name)
        if problem is not None:
            return problem
        await ctx.get("plugins").turn_off(plugin["name"])
        return ok({"plugin": plugin["name"]}, f"The {plugin['title']} plugin is off.")

    @registry.add(
        "make_plugin",
        "Start a new plugin: a folder in the plugins folder with a small program that has one 'hello' tool, to build "
        "on. It stays off until the owner turns it on.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        permission="plugins.manage",
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: f"Make a new plugin folder called “{plugin_rules._name_of(a.get('name', ''))}”",
        category="plugins plugin make create new build",
    )
    async def make_plugin(ctx, name: str):
        plugins = ctx.get("plugins")
        if plugins is None:
            return fail("Plugins aren't available here.")
        try:
            plugin = plugins.make(name)
        except ValueError as exc:
            return fail(str(exc))
        return ok({"plugin": plugin}, f"Made the {plugin['title']} plugin in {plugin['folder']}: server.py has its tools "
                                      "(one says hello) and plugin.json its name and words. It's off until you turn "
                                      "it on in Plugins.")

    @registry.add(
        "add_example_plugin",
        "Add an example plugin (dice: rolls dice and flips coins) to the plugins folder, off until turned on.",
        {"type": "object", "properties": {"example": {"type": "string"}}},
        category="plugins plugin example dice add",
    )
    async def add_example_plugin(ctx, example: str = "dice"):
        plugins = ctx.get("plugins")
        if plugins is None:
            return fail("Plugins aren't available here.")
        try:
            plugin = plugins.add_example(example or "dice")
        except KeyError:
            return fail("The example plugin there is is “dice”.")
        except ValueError as exc:
            return fail(str(exc))
        return ok({"plugin": plugin}, f"Added the {plugin['title']} plugin. It's off: look at it in Plugins, then "
                                      f"“turn on the {plugin['name']} plugin”.")

    @registry.add(
        "check_plugins",
        "Look in the plugins folder again: new plugins, and any that changed (those are turned off).",
        {"type": "object", "properties": {}},
        category="plugins plugin reload check",
    )
    async def check_plugins(ctx):
        plugins = ctx.get("plugins")
        if plugins is None:
            return fail("Plugins aren't available here.")
        off = await plugins.check()
        found = plugins.scan()
        new = [p["title"] for p in found if p["state"] == "new"]
        parts = [f"{len(found)} plugin{'s' if len(found) != 1 else ''}."]
        if new:
            parts.append("New, and off until you look at them: " + ", ".join(new) + ".")
        if off:
            parts.append("Turned off because their files changed: " + ", ".join(off) + ".")
        return ok({"plugins": found, "turned_off": off}, " ".join(parts))
