"""Stage 5, universal computer control: the pieces JARVIS didn't have yet.

- terminal commands (look-only ones run; the rest wait for the owner's OK,
  texted to them on Discord -- the Guardian judges which is which),
- software updates through winget (check; install only when the owner says),
- sound output, Bluetooth, displays, night light and printers,
- finding what's wrong with an app or the PC, and the fixes the owner OKs
  (closing and reopening an app, turning startup apps off or on),
- Chrome tabs (switch, close), tidying Downloads, dark mode and Settings pages.

Opening and closing apps, files, the clipboard, screenshots, reading the
screen, JARVIS's own browser and driving app windows were already here.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ...core.permissions import Risk
from ...core.util import truncate
from .registry import ToolRegistry, fail, ok

COMMAND_FOR_MODEL = 8000


def _looks(command: str) -> bool:
    from ...security.commands import reads_only

    return reads_only(command)[0]


def _list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    return [p.strip() for p in re.split(r",|\band\b", str(value or "")) if p.strip()]


def register(registry: ToolRegistry) -> None:

    # ==================================================================
    # terminal
    # ==================================================================
    async def _command_ready(ctx, arguments: Dict[str, Any]):
        """Say in the request whether it can reach the owner on Discord."""
        arguments = dict(arguments)
        arguments.pop("_ask_where", None)
        if not _looks(str(arguments.get("command") or "")):
            bridge = ctx.get("discord")
            reachable = False
            if bridge is not None:
                try:
                    reachable = await bridge.can_dm()
                except Exception:
                    reachable = False
            arguments["_ask_where"] = "discord" if reachable else "app"
        return arguments

    def _command_summary(a: Dict[str, Any]) -> str:
        where = f" (in {a['folder']})" if a.get("folder") else ""
        text = f"Run this command on your PC{where}:\n`{truncate(str(a.get('command')), 600)}`"
        if a.get("_ask_where") == "app":
            text += "\n(Discord isn't connected, so I couldn't text you this.)"
        return text

    @registry.add(
        "run_command",
        "Run a terminal command (Windows PowerShell, or cmd) on the owner's PC for a task they gave, and "
        "return what it printed. Commands that only look (ipconfig, dir, systeminfo, git status, Get-Process, "
        "winget list) run straight away; anything that changes something waits for the owner's OK, which "
        "is texted to them on Discord. Prefer a dedicated tool when there is one.",
        {"type": "object", "properties": {
            "command": {"type": "string", "description": "The exact command line"},
            "folder": {"type": "string", "description": "Folder to run it in (default: the owner's home)"},
            "shell": {"type": "string", "enum": ["powershell", "cmd"]},
            "timeout_s": {"type": "integer", "description": "Seconds before it's stopped (default 60, max 600)"},
        }, "required": ["command"]},
        permission="shell.execute",
        risk=Risk.HIGH,
        risk_for=lambda ctx, a: Risk.LOW if _looks(str(a.get("command") or "")) else Risk.HIGH,
        confirm_summary=_command_summary,
        prepare=_command_ready,
        approve_on_discord=True,
        category="computer terminal command powershell cmd shell run prompt console",
        timeout=620.0,
    )
    async def run_command(ctx, command: str, folder: str = "", shell: str = "powershell", timeout_s: int = 60):
        from ...services import terminal

        looked = _looks(command)
        try:
            result = await terminal.run(command, folder=folder, program=shell, timeout_s=timeout_s)
        except FileNotFoundError as exc:
            return fail(str(exc))
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("terminal.command", subject=truncate(command, 200),
                                   detail={"command": command, "folder": result["folder"], "shell": shell,
                                           "look_only": looked, "exit_code": result["exit_code"],
                                           "timed_out": result["timed_out"]},
                                   result="ok" if result["exit_code"] == 0 else "error")
            except Exception:
                pass
        output = result["output"] or "(it printed nothing)"
        shown = output if len(output) <= COMMAND_FOR_MODEL else output[:COMMAND_FOR_MODEL] + "\n…(more cut)"
        if result["timed_out"]:
            return fail(f"`{truncate(command, 200)}` was still running after {int(result['seconds'])} s, so I "
                        f"stopped it. It had printed:\n```\n{shown}\n```", data=result)
        head = f"`{truncate(command, 200)}` → exit code {result['exit_code']} ({result['seconds']} s)"
        if result["exit_code"] != 0:
            return fail(f"{head}. It failed:\n```\n{shown}\n```", data=result)
        return ok(result, f"{head}:\n```\n{shown}\n```")

    # ==================================================================
    # software updates
    # ==================================================================
    def _updates(ctx):
        service = ctx.get("updates")
        if service is None:
            from ...services.updates import Updates

            service = Updates(ctx.get("audit"))
        return service

    @registry.add(
        "check_updates",
        "Which installed apps have a software update waiting (through winget). 'any updates?', "
        "'what needs updating?'. Installs nothing.",
        {"type": "object", "properties": {"fresh": {"type": "boolean", "description": "Check again now"}}},
        permission="system.info",
        category="computer updates update software apps upgrade winget outdated",
        timeout=200.0,
    )
    async def check_updates(ctx, fresh: bool = False):
        try:
            rows = await _updates(ctx).available(fresh=fresh)
        except Exception as exc:
            return fail(f"I couldn't check for updates: {exc}")
        if not rows:
            return ok({"updates": []}, "Every app is up to date.")
        lines = [f"- {r['name']}: {r['version']} → {r['available']}" + (" (only when named: JARVIS runs on it)"
                                                                        if r["careful"] else "") for r in rows]
        return ok({"updates": rows}, f"{len(rows)} apps can update:\n" + "\n".join(lines[:60])
                  + "\nSay “update them” or name the ones you want.")

    async def _updates_ready(ctx, arguments: Dict[str, Any]):
        arguments = dict(arguments)
        service = _updates(ctx)
        try:
            rows = await service.available()
        except Exception as exc:
            return fail(f"I couldn't check for updates: {exc}")
        chosen, missing = service.pick(rows, _list(arguments.get("apps")))
        if not chosen:
            return fail("Nothing to update" + (f": no update waiting for {', '.join(missing)}." if missing else "."))
        arguments["_ids"] = [r["id"] for r in chosen]
        arguments["_names"] = [r["name"] for r in chosen]
        arguments["_missing"] = missing
        everything = any(w.lower() in ("all", "everything", "them", "all of them")
                         for w in (_list(arguments.get("apps")) or ["all"]))
        arguments["_left"] = [r["name"] for r in rows if r["careful"]] if everything else []
        return arguments

    @registry.add(
        "install_updates",
        "Install software updates through winget -- only when the owner asks: 'update them', 'update "
        "Chrome and Spotify'. apps: names, or 'all'. 'all' leaves out what JARVIS runs on (Python, Ollama, "
        "Tailscale, Node.js), which update only when named. Never restarts the PC.",
        {"type": "object", "properties": {
            "apps": {"type": "array", "items": {"type": "string"}, "description": "App names or ids, or ['all']"},
        }},
        permission="system.control",
        risk=Risk.HIGH,
        prepare=_updates_ready,
        approve_on_discord=True,
        confirm_summary=lambda a: ("Update " + ", ".join(a.get("_names", [])[:12])
                                   + (f" and {len(a['_names']) - 12} more" if len(a.get("_names", [])) > 12 else "")
                                   + " (accepting their licence terms; each installs quietly)?"),
        category="computer updates update install upgrade software winget apps",
        timeout=3600.0,
    )
    async def install_updates(ctx, apps: Any = None, _ids: Optional[List[str]] = None,
                              _names: Optional[List[str]] = None, _missing: Optional[List[str]] = None,
                              _left: Optional[List[str]] = None):
        results = await _updates(ctx).install(list(_ids or []))
        done = [r["id"] for r in results if r["updated"]]
        failed = [r for r in results if not r["updated"]]
        names = dict(zip(_ids or [], _names or []))
        lines = []
        if done:
            lines.append("✅ Updated: " + ", ".join(names.get(i, i) for i in done) + ".")
        for r in failed:
            said = " ".join(r.get("said") or [])[:160]
            lines.append(f"❌ {names.get(r['id'], r['id'])} didn't update" + (f": {said}" if said else "."))
        if _missing:
            lines.append("No update waiting for: " + ", ".join(_missing) + ".")
        if _left:
            lines.append("Left alone because JARVIS runs on them (name one to update it): " + ", ".join(_left) + ".")
        text = "\n".join(lines) or "Nothing changed."
        return ok({"results": results}, text) if done else fail(text, data={"results": results})

    # ==================================================================
    # devices: sound, Bluetooth, displays, printers
    # ==================================================================
    @registry.add(
        "sound_output",
        "Switch which speakers or headset the PC plays through (and the matching microphone), or list them: "
        "'switch to my headphones', 'play through the monitor', 'what am I playing through?'. "
        "Also mutes or unmutes the microphone.",
        {"type": "object", "properties": {
            "device": {"type": "string", "description": "Part of the device's name; empty to list"},
            "kind": {"type": "string", "enum": ["output", "input"], "description": "Speakers (output) or microphone (input)"},
            "mic_mute": {"type": "string", "enum": ["mute", "unmute", ""], "description": "Mute or unmute the microphone"},
        }},
        permission="system.control",
        risk=Risk.MEDIUM,
        risk_for=lambda ctx, a: Risk.LOW if not (a.get("device") or a.get("mic_mute")) else Risk.MEDIUM,
        category="computer sound audio output speakers headphones headset device switch microphone mic mute",
    )
    async def sound_output(ctx, device: str = "", kind: str = "output", mic_mute: str = ""):
        from ...services import peripherals as p

        kind = "input" if kind == "input" else "output"
        try:
            if mic_mute in ("mute", "unmute"):
                muted = await p.mic_mute(mic_mute == "mute")
                return ok({"muted": muted}, "🎙️ Microphone " + ("muted." if muted else "on."))
            if device:
                try:
                    done = await p.set_sound_device(device, kind)
                except LookupError as missing:
                    # 3.0 (83): "switch to my Beats" with the Beats paired but not connected: connect them, then
                    # switch (Windows adds their speaker once they're connected).
                    import asyncio

                    if kind != "output":
                        raise
                    try:
                        joined = await p.bluetooth_connect(device, True)
                    except RuntimeError as off:                  # Bluetooth is off
                        return fail(str(off))
                    except Exception:
                        joined = {}
                    if not joined.get("connected"):
                        raise missing
                    done = None
                    for _ in range(8):                           # up to ~4 s for Windows to add the speaker
                        await asyncio.sleep(0.5)
                        try:
                            done = await p.set_sound_device(device, kind)
                            break
                        except LookupError:
                            continue
                    if done is None:
                        return fail(f"{joined['device']} connected, but Windows hasn't added it as a speaker yet. "
                                    "Say it again in a moment.")
                if not done["switched"]:
                    return fail(f"I asked Windows to use {done['device']}, but it's still on the old one.")
                return ok(done, f"🔊 Now {'playing through' if kind == 'output' else 'listening with'} "
                                f"{done['device']}.")
            listing = await p.sound_devices(kind)
        except LookupError as exc:
            return fail(str(exc))
        rows = [f"- {'▶ ' if d['default'] else ''}{d['name']}" for d in listing["devices"]]
        return ok(listing, ("Sound comes out of:\n" if kind == "output" else "Microphones:\n") + "\n".join(rows))

    @registry.add(
        "bluetooth",
        "Bluetooth: list paired devices and which are connected; connect or disconnect headphones or "
        "speakers; turn Bluetooth on or off. 'connect my Beats', 'disconnect my headphones', "
        "'turn Bluetooth off'. Controllers and phones connect from their own side.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "connect", "disconnect", "on", "off"]},
            "device": {"type": "string", "description": "Part of the device's name"},
        }},
        permission="system.control",
        risk=Risk.MEDIUM,
        risk_for=lambda ctx, a: Risk.LOW if (a.get("action") or "list") == "list" else Risk.MEDIUM,
        category="computer bluetooth connect disconnect headphones earbuds speaker controller paired pair",
        timeout=60.0,
    )
    async def bluetooth(ctx, action: str = "list", device: str = ""):
        from ...services import peripherals as p

        action = (action or "list").lower()
        try:
            if action in ("on", "off"):
                state = await p.bluetooth_radio(action == "on")
                if state == "none":
                    return fail("This PC has no Bluetooth radio Windows lets me switch.")
                if state != action:
                    return fail(f"I asked Windows to turn Bluetooth {action}, but it's still {state}.")
                return ok({"radio": state}, f"Bluetooth is {state}.")
            if action in ("connect", "disconnect"):
                if not device:
                    return fail("Which device?")
                done = await p.bluetooth_connect(device, action == "connect")
                if not done["audio"]:
                    return fail(f"{done['device']} isn't headphones or a speaker, so it connects from its own "
                                f"side (turn it on, or press its pair button). It's "
                                f"{'connected' if done['connected'] else 'not connected'} now.")
                if not done["changed"] and done["connected"] == (action == "connect"):
                    return ok(done, f"{done['device']} was already {'connected' if done['connected'] else 'disconnected'}.")
                if done["connected"] != (action == "connect"):
                    return fail(f"I asked {done['device']} to {action}, but it's still "
                                f"{'connected' if done['connected'] else 'not connected'}"
                                + (" -- is it on and nearby?" if action == "connect" else "."))
                return ok(done, f"🎧 {done['device']} {'connected' if done['connected'] else 'disconnected'}.")
            radio = await p.bluetooth_radio()
            devices = await p.bluetooth_devices()
        except (LookupError, RuntimeError, TimeoutError) as exc:
            return fail(str(exc))
        rows = [f"- {d['name']}: {'connected' if d['connected'] else 'not connected'}" for d in devices]
        return ok({"radio": radio, "devices": devices},
                  f"Bluetooth is {radio}. Paired:\n" + ("\n".join(rows) or "(nothing paired)"))

    @registry.add(
        "display_mode",
        "Displays: extend across both screens, duplicate, or show on one screen only; and night light on "
        "or off. 'extend my screens', 'duplicate', 'only the main screen', 'night light on'.",
        {"type": "object", "properties": {
            "mode": {"type": "string", "enum": ["extend", "duplicate", "main only", "second only", ""]},
            "night_light": {"type": "string", "enum": ["on", "off", ""]},
        }},
        permission="system.control",
        risk=Risk.MEDIUM,
        risk_for=lambda ctx, a: Risk.LOW if not (a.get("mode") or a.get("night_light")) else Risk.MEDIUM,
        category="computer display displays monitor screens extend duplicate mirror projector night light",
        timeout=40.0,
    )
    async def display_mode(ctx, mode: str = "", night_light: str = ""):
        import asyncio

        from ...services import peripherals as p

        lines, data = [], {}
        try:
            if night_light in ("on", "off"):
                state = await asyncio.to_thread(p.night_light, night_light == "on")
                data["night_light"] = state
                if state != (night_light == "on"):
                    return fail(f"I couldn't turn night light {night_light}.")
                lines.append(f"🌙 Night light {'on' if state else 'off'}.")
            if mode:
                done = await p.set_display_mode(mode)
                data.update(done)
                lines.append(f"🖥️ Screens set to {mode}: now showing on {len(done['screens'])} "
                             f"screen{'s' if len(done['screens']) != 1 else ''}.")
        except (ValueError, OSError) as exc:
            return fail(str(exc))
        if lines:
            return ok(data, " ".join(lines))
        screens = p.displays()
        state = await asyncio.to_thread(p.night_light, None)
        sizes = ", ".join(f"{s['width']}×{s['height']}" + (" (main)" if s["main"] else "") for s in screens)
        return ok({"screens": screens, "night_light": state},
                  f"Showing on {len(screens)} screen{'s' if len(screens) != 1 else ''}: {sizes}. "
                  f"Night light is {'on' if state else 'off'}.")

    @registry.add(
        "printers",
        "Printers: list them and their queues, print a file, or clear a stuck queue. "
        "'print this PDF', 'what's in the print queue?', 'clear the printer queue'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "queue", "print", "clear"]},
            "file": {"type": "string", "description": "File to print"},
            "printer": {"type": "string", "description": "Printer name (default printer if empty)"},
        }},
        permission="system.control",
        risk=Risk.MEDIUM,
        risk_for=lambda ctx, a: Risk.LOW if (a.get("action") or "list") in ("list", "queue") else Risk.MEDIUM,
        category="computer printer printers print queue printing document",
        timeout=90.0,
    )
    async def printers(ctx, action: str = "list", file: str = "", printer: str = ""):
        from ...services import peripherals as p

        try:
            if action == "print":
                if not file:
                    return fail("Which file?")
                done = await p.print_file(file, printer)
                return ok(done, f"🖨️ Sent {Path(done['file']).name} to {done['printer'] or 'the default printer'}"
                                + ("." if done["queued"] else " (it isn't in the queue yet: some apps print "
                                                               "straight through, or open a print window)."))
            if action == "clear":
                if not printer:
                    return fail("Which printer's queue?")
                done = await p.clear_queue(printer)
                return ok(done, f"Cleared {done['removed']} job{'s' if done['removed'] != 1 else ''} from {done['printer']}.")
            if action == "queue":
                jobs = await p.print_queue(printer)
                if not jobs:
                    return ok({"jobs": []}, "Nothing is waiting to print.")
                return ok({"jobs": jobs}, "\n".join(f"- {j['printer']}: {j['document']} ({j['status'] or 'waiting'})"
                                                   for j in jobs))
            rows = await p.printers()
        except (LookupError, FileNotFoundError, RuntimeError, TimeoutError) as exc:
            return fail(str(exc))
        return ok({"printers": rows}, "\n".join(
            f"- {r['name']}{' (default)' if r['default'] else ''}{' — offline' if r['offline'] else ''}"
            + (f", {r['jobs']} waiting" if r["jobs"] else "") for r in rows) or "No printers.")

    # ==================================================================
    # troubleshooting
    # ==================================================================
    @registry.add(
        "troubleshoot",
        "Find out what's wrong: with an app ('Discord is frozen', 'why does Chrome keep crashing?') or the "
        "whole PC ('why is my PC slow?', 'what's slowing start-up?'). Reads Windows' crash log, what's "
        "running and what starts with Windows. Changes nothing: offer the fix, and ask.",
        {"type": "object", "properties": {
            "app": {"type": "string", "description": "The app, if it's about one"},
        }},
        permission="system.info",
        category="computer troubleshoot frozen crash crashing not responding slow fix problem diagnose startup hang",
        timeout=120.0,
    )
    async def troubleshoot(ctx, app: str = ""):
        from ...services import troubleshoot as t

        if app:
            health = await t.app_health(app)
            lines = []
            if not health["running"]:
                lines.append(f"{app} isn't running.")
            else:
                total_cpu = sum(p["cpu"] for p in health["processes"])
                total_mb = sum(p["memory_mb"] for p in health["processes"])
                lines.append(f"{app} is running ({len(health['processes'])} process"
                             f"{'es' if len(health['processes']) != 1 else ''}, {total_cpu:.0f}% CPU, {total_mb} MB).")
                if health["not_responding"]:
                    lines.append("⚠️ Windows says it is NOT responding. I can close it and open it again "
                                 "if you want (anything unsaved in it would be lost).")
                else:
                    lines.append("It's responding.")
            for c in health["crashes"]:
                lines.append(f"- {c['when'][:16].replace('T', ' ')}: {c['app']} {c['kind']}.")
            if not health["crashes"]:
                lines.append("No crashes or freezes of it in Windows' log this week.")
            return ok(health, "\n".join(lines))
        report = await t.checkup()
        lines = [f"CPU {report['cpu_percent']:.0f}%, memory {report['memory_percent']:.0f}% used, "
                 f"{report['disk_free_gb']} GB free on the system drive, on for {report['up_for_hours']} h, "
                 f"{report['startup_on']} apps start with Windows."]
        heavy = [p for p in report["top_cpu"] if p["cpu"] >= 5]
        if heavy:
            lines.append("Busiest now: " + ", ".join(f"{p['name']} {p['cpu']:.0f}%" for p in heavy[:4]) + ".")
        lines.append("Most memory: " + ", ".join(f"{p['name']} {p['memory_mb']} MB" for p in report["top_memory"][:4]) + ".")
        for hung in report["not_responding"]:
            lines.append(f"⚠️ {hung['app']} isn't responding.")
        for c in report["crashes_today"][:5]:
            lines.append(f"- today {c['when'][11:16]}: {c['app']} {c['kind']}.")
        if report["memory_percent"] >= 85:
            lines.append("Memory is nearly full: closing something big would help most.")
        if report["disk_percent"] >= 90:
            lines.append("The system drive is nearly full, which slows Windows down.")
        return ok(report, "\n".join(lines))

    @registry.add(
        "restart_app",
        "Close an app and open it again -- for one that's frozen or misbehaving. Always asks first: "
        "anything unsaved in it is lost.",
        {"type": "object", "properties": {"app": {"type": "string"}}, "required": ["app"]},
        permission="apps.close",
        risk=Risk.HIGH,
        confirm_summary=lambda a: f"Close {a.get('app')} and open it again? Anything unsaved in it will be lost.",
        category="computer restart app frozen not responding reopen relaunch fix",
        timeout=60.0,
    )
    async def restart_app(ctx, app: str):
        from ...services import troubleshoot as t

        try:
            done = await t.restart_app(app)
        except LookupError as exc:
            return fail(str(exc))
        if not done["reopened"]:
            return fail(f"I closed {app}, but it didn't open again" + (" (I couldn't tell where it was installed)."
                                                                      if not done.get("exe") else "."), data=done)
        return ok(done, f"Closed {app} and opened it again.")

    @registry.add(
        "startup_apps",
        "What starts with Windows, and turning an app's start-up on or off: 'what starts with my PC?', "
        "'stop Spotify starting with Windows'. Changing one always asks first.",
        {"type": "object", "properties": {
            "app": {"type": "string", "description": "The app to change; empty to list"},
            "start_with_windows": {"type": "boolean", "description": "true to turn it on, false to turn it off"},
        }},
        permission="system.control",
        risk=Risk.HIGH,
        risk_for=lambda ctx, a: Risk.LOW if not a.get("app") or a.get("start_with_windows") is None else Risk.HIGH,
        confirm_summary=lambda a: (f"{'Let' if a.get('start_with_windows') else 'Stop'} {a.get('app')} "
                                   f"{'start' if a.get('start_with_windows') else 'starting'} with Windows?"),
        category="computer startup start-up boot apps start with windows launch login autostart",
    )
    async def startup_apps(ctx, app: str = "", start_with_windows: Optional[bool] = None):
        from ...services import troubleshoot as t

        if app and start_with_windows is not None:
            try:
                done = await t.set_startup(app, bool(start_with_windows))
            except (LookupError, PermissionError) as exc:
                return fail(str(exc))
            if not done["changed"] and done["enabled"] != bool(start_with_windows):
                return fail(f"I couldn't change {done['name']}.")
            verb = "starts" if done["enabled"] else "won't start"
            return ok(done, f"{done['name']} {verb} with Windows" + ("" if done["changed"] else " already") + ".")
        items = await t.startup_items()
        on = [i["name"] for i in items if i["enabled"]]
        off = [i["name"] for i in items if not i["enabled"]]
        return ok({"items": items}, f"{len(on)} start with Windows: " + ", ".join(on)
                  + (f".\nTurned off: {', '.join(off)}." if off else "."))

    # ==================================================================
    # Chrome tabs, Downloads, Windows settings
    # ==================================================================
    async def _tabs(ctx) -> List[Dict[str, Any]]:
        """Every open tab, in Chrome and Edge; each knows which browser it's in ('via')."""
        extension = ctx.get("browser_extension")
        if extension is None:
            raise ConnectionError("The browser extension connection isn't available here.")
        if not hasattr(extension, "ask_all"):
            return (await extension.ask("tabs")).get("tabs") or []
        answers = await extension.ask_all("tabs")
        good = [a for a in answers if "data" in a]
        if not good:
            raise ConnectionError(answers[0]["error"] if answers else "No browser answered.")
        return [{**t, "via": a["id"], "browser": a["browser"]} for a in good for t in a["data"].get("tabs") or []]

    def _in(tab: Dict[str, Any]) -> Dict[str, Any]:
        return {"browser": tab["via"]} if tab.get("via") else {}

    def _where(tabs: List[Dict[str, Any]]) -> str:
        names = sorted({t.get("browser") or "Chrome" for t in tabs})
        return " and ".join(names)

    def _matching(tabs: List[Dict[str, Any]], match: str) -> List[Dict[str, Any]]:
        m = (match or "").strip().lower()
        if not m:
            return []
        return [t for t in tabs if m in str(t.get("title") or "").lower() or m in str(t.get("url") or "").lower()]

    @registry.add(
        "chrome_switch_tab",
        "Switch to one of the owner's Chrome or Edge tabs by part of its title or address: 'go to my YouTube tab'.",
        {"type": "object", "properties": {"match": {"type": "string"}}, "required": ["match"]},
        permission="browser.extension",
        category="chrome tab switch go to focus extension browser",
    )
    async def chrome_switch_tab(ctx, match: str):
        try:
            hits = _matching(await _tabs(ctx), match)
            if not hits:
                return fail(f"No open tab matches “{match}”.")
            if hits[0].get("id") is None:
                return fail("The JARVIS extension needs updating to switch tabs: reload it in chrome://extensions "
                            "(edge://extensions in Edge).")
            done = await ctx.get("browser_extension").ask("switch", tab=hits[0]["id"], **_in(hits[0]))
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        return ok(done, f"Switched to “{truncate(hits[0].get('title') or hits[0].get('url'), 80)}”.")

    @registry.add(
        "chrome_close_tabs",
        "Close the owner's Chrome and Edge tabs whose title or address matches: 'close my YouTube tabs'. "
        "Asks first when it's more than 3.",
        {"type": "object", "properties": {"match": {"type": "string"}}, "required": ["match"]},
        permission="browser.extension",
        category="chrome tabs close extension browser",
    )
    async def chrome_close_tabs(ctx, match: str):
        try:
            hits = _matching(await _tabs(ctx), match)
            if not hits:
                return fail(f"No open tab matches “{match}”.")
            if any(t.get("id") is None for t in hits):
                return fail("The JARVIS extension needs updating to close tabs: reload it in chrome://extensions "
                            "(edge://extensions in Edge).")
            if len(hits) > 3:
                confirmations = ctx.get("confirmations")
                if confirmations is not None and not await confirmations.request(
                        tool="chrome_close_tabs", risk=Risk.HIGH, always=True,
                        summary=f"Close {len(hits)} {_where(hits)} tabs matching “{match}”?",
                        detail={"tabs": [t.get("title") for t in hits[:20]]}):
                    return fail("You didn't OK it, so the tabs are still open.")
            groups: Dict[str, List[Dict[str, Any]]] = {}
            for tab in hits:
                groups.setdefault(tab.get("via") or "", []).append(tab)
            done = {"closed": 0}
            for via, tabs in groups.items():
                got = await ctx.get("browser_extension").ask("close", tabs=[t["id"] for t in tabs],
                                                             **({"browser": via} if via else {}))
                done["closed"] += int((got or {}).get("closed") or len(tabs))
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        return ok(done, f"Closed {len(hits)} tab{'s' if len(hits) != 1 else ''}: "
                        + ", ".join(truncate(t.get("title") or t.get("url"), 40) for t in hits[:5]) + ".")

    @registry.add(
        "chrome_reopen_tab",
        "Reopen the tab(s) the owner closed last in Chrome or Edge, newest first: 'reopen what I closed', 'bring "
        "back the last 3 tabs'.",
        {"type": "object", "properties": {"count": {"type": "integer", "description": "How many (default 1)"}}},
        permission="browser.extension",
        category="chrome tab reopen closed restore bring back undo close extension browser",
    )
    async def chrome_reopen_tab(ctx, count: int = 1):
        extension = ctx.get("browser_extension")
        if extension is None:
            return fail("The browser extension connection isn't available here.")
        try:
            done = await extension.ask("reopen", count=max(1, min(int(count or 1), 10)))
        except (ConnectionError, RuntimeError) as exc:
            if "unknown request" in str(exc).lower() or "sessions" in str(exc).lower():
                return fail("The JARVIS extension needs updating to reopen tabs: reload it in chrome://extensions "
                            "(edge://extensions in Edge) and allow it.")
            return fail(str(exc))
        tabs = (done or {}).get("tabs") or []
        if not tabs:
            return ok(done, "There's nothing closed recently to reopen.")
        names = ", ".join(f"“{truncate(t.get('title') or t.get('url') or 'a tab', 50)}”" for t in tabs[:5])
        return ok(done, f"Reopened {names}.")

    def _downloads() -> Path:
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as key:
                return Path(winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
        except OSError:
            return Path.home() / "Downloads"

    @registry.add(
        "downloads",
        "The owner's latest downloads ('what did I just download?'). Tidying Downloads into folders by type -- "
        "now, every week, or undoing it -- is tidy_downloads.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["latest", "plan_tidy", "tidy"]},
            "count": {"type": "integer"},
        }},
        permission="files.write",
        risk=Risk.HIGH,
        risk_for=lambda ctx, a: Risk.HIGH if a.get("action") == "tidy" else Risk.LOW,
        confirm_summary=lambda a: "Sort the loose files in Downloads into folders by type? Nothing is deleted.",
        category="computer downloads downloaded latest tidy organise organize sort folder files",
        timeout=120.0,
    )
    async def downloads(ctx, action: str = "latest", count: int = 10):
        folder = _downloads()
        if not folder.is_dir():
            return fail(f"There's no Downloads folder at {folder}.")
        if action == "latest":
            files = sorted((f for f in folder.iterdir() if f.is_file()), key=lambda f: -f.stat().st_mtime)
            rows = [{"name": f.name, "path": str(f), "bytes": f.stat().st_size} for f in files[:max(1, min(count, 40))]]
            from ...services.fileops import human_bytes

            return ok({"files": rows, "folder": str(folder)},
                      "Latest downloads:\n" + "\n".join(f"- {r['name']} ({human_bytes(r['bytes'])})" for r in rows)
                      if rows else "Downloads is empty.")
        fileops = ctx.get("fileops")
        if fileops is None:
            return fail("File organising isn't available here.")
        try:
            plan = await fileops.organise_plan(str(folder))
        except PermissionError as exc:
            return fail(str(exc))
        if not plan["count"]:
            return ok(plan, "Downloads has no loose files to sort.")
        summary = ", ".join(f"{n} to {b}" for b, n in sorted(plan["by_bucket"].items(), key=lambda kv: -kv[1]))
        if action != "tidy":
            return ok(plan, f"Tidying Downloads would move {plan['count']} files: {summary}. Nothing moved yet; "
                            f"say “tidy it” to do it.")
        done = await fileops.apply_organise(plan["plan_id"])
        failed = f" {len(done['failed'])} couldn't move (already there, or in use)." if done["failed"] else ""
        return ok(done, f"Moved {done['count']} files in Downloads into folders: {summary}.{failed}")

    @registry.add(
        "windows_settings",
        "Windows settings: dark or light mode, or open a page of the Settings app ('open Bluetooth "
        "settings', 'open display settings'). For anything else in Settings, open the page.",
        {"type": "object", "properties": {
            "dark_mode": {"type": "string", "enum": ["on", "off", ""]},
            "open_page": {"type": "string", "description": "Settings page: display, sound, bluetooth, wifi, "
                                                           "apps, startup, updates, notifications, power, storage, "
                                                           "privacy, personalization, mouse, keyboard, printers, time"},
        }},
        permission="system.control",
        risk=Risk.MEDIUM,
        risk_for=lambda ctx, a: Risk.LOW if not a.get("dark_mode") else Risk.MEDIUM,
        category="computer windows settings dark mode light mode theme open settings page",
    )
    async def windows_settings(ctx, dark_mode: str = "", open_page: str = ""):
        from ...services import winsettings as w

        lines = []
        try:
            if dark_mode in ("on", "off"):
                state = w.dark_mode(dark_mode == "on")
                if state != (dark_mode == "on"):
                    return fail(f"I couldn't turn dark mode {dark_mode}.")
                lines.append(f"Dark mode {'on' if state else 'off'}.")
            if open_page:
                page = w.open_settings(open_page)
                lines.append(f"Opened Settings → {page}.")
        except (LookupError, OSError) as exc:
            return fail(str(exc))
        if not lines:
            return ok({"dark_mode": w.dark_mode(None)}, f"Dark mode is {'on' if w.dark_mode(None) else 'off'}.")
        return ok({}, " ".join(lines))
