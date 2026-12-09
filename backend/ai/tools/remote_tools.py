"""The Remote Control Engine, as tools: JARVIS on the real desktop.

  do_on_pc        a whole job, across apps: look, one step, check, until done
  pc_screenshot   what's on screen now (shown in the chat, the phone, Discord)
  pc_click / pc_type / pc_keys / pc_scroll / pc_drag / pc_window / pc_clipboard
                  single actions; outside a job each one is its own short session
  remote_enable   switch it on -- once, at the PC
  remote_pause / remote_resume / remote_stop / remote_status

Every action needs a control session (a task the owner started), passes the
Security Guardian, and goes through the engine, which refuses after a stop and
waits while paused. Nothing here can turn remote control off, and nothing can
stop "stop" from working.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Callable, Dict, Optional

from ...core.permissions import Risk
from ...core.util import truncate
from .registry import ToolRegistry, fail, ok

# Said plainly: these run at once, never through the model.
ENABLE_SAID = re.compile(r"(?:jarvis[,\s]+)?(?:turn|switch)\s+on\s+remote\s+control(?:\s+please)?|enable\s+remote\s+control",
                         re.I)
# "On my PC, open Notepad and ...", "use my mouse to ...", "take control and ...": a job on the real desktop.
ON_MY_PC = re.compile(r"(?:jarvis[,\s]+)?(?:(?:on|using)\s+my\s+(?:pc|computer|desktop)[,:]?\s+|use\s+my\s+(?:pc|computer|mouse"
                      r"(?:\s+and\s+keyboard)?)\s+to\s+|take\s+(?:control|over)(?:\s+of\s+my\s+(?:pc|computer))?\s+and\s+)"
                      r"(?P<goal>.{6,})", re.I)
STOP_SAID = re.compile(r"(?:jarvis[,\s]+)?(?:stop(?:\s+(?:it|that|now|controlling(?:\s+my)?\s+(?:pc|computer)|"
                       r"using\s+my\s+(?:pc|computer|mouse)))?|let\s+go(?:\s+of\s+(?:my\s+)?(?:pc|mouse))?)"
                       r"(?:\s+please)?", re.I)
PAUSE_SAID = re.compile(r"(?:jarvis[,\s]+)?(?:pause|hold\s+on|wait)(?:\s+(?:it|that|a\s+sec(?:ond)?|now))?(?:\s+please)?",
                        re.I)
DISCONNECT_SAID = re.compile(r"(?:jarvis[,\s]+)?disconnect\s+(?:all|every)\s+(?:my\s+)?devices?(?:\s+now)?", re.I)
RESUME_SAID = re.compile(r"(?:jarvis[,\s]+)?(?:resume|carry\s+on|continue|keep\s+going|go\s+on)(?:\s+please)?", re.I)


def remote_said(message: str, engine) -> Optional[tuple]:
    """Stop / pause / resume, only while JARVIS is actually in control (else they mean something else)."""
    said = " ".join((message or "").strip().rstrip("?!.").split())
    if engine is not None and DISCONNECT_SAID.fullmatch(said):
        return "remote_disconnect", {}
    if engine is not None and ENABLE_SAID.fullmatch(said):
        return "remote_enable", {}
    found = ON_MY_PC.fullmatch(said) if engine is not None else None
    if found and engine.session is None:
        return "do_on_pc", {"goal": found.group("goal").strip(" ,")}
    if engine is None or engine.session is None:
        return None
    if STOP_SAID.fullmatch(said):
        return "remote_stop", {"why": "you said stop"}
    if PAUSE_SAID.fullmatch(said):
        return "remote_pause", {}
    if RESUME_SAID.fullmatch(said):
        return "remote_resume", {}
    return None


def _engine(ctx):
    return ctx.get("remote")


def _source() -> tuple:
    from ...security.context import current

    request = current() or {}
    return request.get("source", "text"), request.get("device", "")


async def _single(ctx, description: str, fn: Callable[..., Any], *args: Any):
    """One action: inside the running job, or as its own short session."""
    engine = _engine(ctx)
    if engine is None:
        raise RuntimeError("Remote control isn't available here.")
    if engine.session is not None:
        return await engine.act(description, fn, *args)
    source, device = _source()
    await engine.begin(description, source, device)
    engine.session["running"] = True
    try:
        return await engine.act(description, fn, *args)
    finally:
        await engine.end("done")


def _at_the_pc(ctx, arguments):
    """Before any approval card: switching it on happens at the PC, never from another device."""
    from ...security.context import is_local

    return arguments if is_local() else fail("Remote control can only be switched on at the PC itself.")


_WATCH_ONLY = re.compile(
    r"\b(watch|view|see|look)[- ]only\b|\bonly (watch|view|see|look)\b|\bjust (watch|view|see|look)\b"
    r"|\bread[- ]only\b|\b(can ?not|can'?t|cannot|not|never|no|without)( be able to)? (control|touch|click|type)\b",
    re.IGNORECASE)


def _authorizing(ctx, arguments):
    """Only at the PC, and a phone gets control unless the owner said watch only.

    The model sometimes guessed "watch only" for a plain "authorize my phone" -- the
    owner's own words decide, not the model's guess."""
    from ...security.context import current, is_local

    if not is_local():
        return fail("Devices are authorized at the PC itself, not from another device.")
    request = current()
    if request is not None and request.get("message") and (arguments.get("kind") or "phone") == "phone":
        said = str(request["message"]).replace("’", "'")
        arguments = {**arguments, "control": not _WATCH_ONLY.search(said)}
    return arguments


def _photo(shot: Dict[str, Any], caption: str) -> Dict[str, Any]:
    return {"id": shot["id"], "caption": caption, "src": f"/api/remote/shot/{shot['id']}"}


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "remote_enable",
        "Switch remote control on, so JARVIS can use the real mouse and keyboard for tasks the owner asks for. "
        "Only at the PC itself. Once on it stays on; stopping always works (Ctrl+Alt+End, 'stop').",
        {"type": "object", "properties": {}},
        risk=Risk.HIGH,
        confirm_summary=lambda a: ("Switch remote control on for good? JARVIS will be able to use your real mouse "
                                   "and keyboard for tasks you ask for, with a banner showing and Ctrl+Alt+End to "
                                   "stop it. The switch can't be turned off again, but stopping always works."),
        category="remote control enable switch on mouse keyboard pc",
        prepare=_at_the_pc,
    )
    async def remote_enable(ctx):
        from ...security.context import is_local

        engine = _engine(ctx)
        if engine is None:
            return fail("Remote control isn't available here.")
        try:
            state = await engine.enable(local=is_local())
        except PermissionError as exc:
            return fail(str(exc))
        if state.get("already"):
            return ok(state, "Remote control is already on.")
        return ok(state, "Remote control is on. Ask me to do something on your PC, like “open Notepad and write a "
                         "shopping list”. While I'm in control a banner shows; Ctrl+Alt+End or “stop” stops me, and "
                         "moving the mouse pauses me.")

    @registry.add(
        "do_on_pc",
        "Do a job on the owner's real desktop with the real mouse and keyboard, across apps: look at the screen, "
        "do one step, check it, until it's done. 'open Notepad and write a shopping list', 'in Spotify play my "
        "liked songs'. For one app's buttons by name, use_app is enough.",
        {"type": "object", "properties": {"goal": {"type": "string", "description": "The job, in the owner's words"}},
         "required": ["goal"]},
        permission="remote.control",
        risk=Risk.MEDIUM,
        category="remote control pc desktop do task mouse keyboard computer use apps",
        timeout=900.0,
    )
    async def do_on_pc(ctx, goal: str):
        from ...remote.agent import DesktopAgent, report

        engine, apps = _engine(ctx), ctx.get("apps_ui")
        orchestrator = ctx.get("orchestrator")
        if engine is None or apps is None or orchestrator is None:
            return fail("Remote control isn't available here.")
        source, device = _source()
        try:
            await engine.begin(goal, source, device)
        except (PermissionError, RuntimeError) as exc:
            return fail(str(exc))
        engine.session["running"] = True

        async def ask(prompt: str, system: str) -> str:
            return await orchestrator.ask(prompt, system, purpose="conversation", max_tokens=160, temperature=0.0)

        agent = DesktopAgent(engine, apps, orchestrator.registry, ask, ctx.get("vision"), ctx.get("conversation_id"))
        result: Dict[str, Any] = {}
        try:
            result = await agent.run(goal)
        finally:
            await engine.end(result.get("outcome", "stopped"))
        said = report(goal, result)
        photos = [_photo(result["shot"], "The screen when I finished")] if result.get("shot") else []
        data = {k: v for k, v in result.items() if k != "shot"}
        if result["outcome"] in ("done", "unsure"):
            return ok(data, said, photos=photos)
        return fail(said, data, photos=photos)

    @registry.add(
        "pc_screenshot",
        "A screenshot of the owner's desktop right now (one screen, or all of them), shown in the chat. "
        "'what's on my screen right now?' from the phone, 'send me a screenshot of my PC'.",
        {"type": "object", "properties": {"monitor": {"type": "integer", "description": "0 = main screen; omit for all"}}},
        permission="remote.view",
        category="remote screen screenshot see desktop pc",
    )
    async def pc_screenshot(ctx, monitor: Optional[int] = None):
        engine = _engine(ctx)
        if engine is None or not engine.available:
            return fail("Remote control isn't available here.")
        shot = await engine.shot(monitor, max_edge=1600)
        return ok(shot, "Here's the screen right now.", photos=[_photo(shot, "Your screen")])

    @registry.add(
        "pc_click",
        "Click with the real mouse at a point on the desktop (pixels; 0,0 is the main screen's top left).",
        {"type": "object", "properties": {
            "x": {"type": "integer"}, "y": {"type": "integer"},
            "button": {"type": "string", "enum": ["left", "right", "middle"]},
            "double": {"type": "boolean"},
            "target": {"type": "string", "description": "What's being clicked, e.g. the button's name"},
        }, "required": ["x", "y"]},
        permission="remote.control",
        category="remote click mouse pc desktop",
    )
    async def pc_click(ctx, x: int, y: int, button: str = "left", double: bool = False, target: str = ""):
        from ...remote import desktop
        from ...systemmon.uia import risky_target

        if target and risky_target(target):
            from .app_tools import ask_owner

            if not await ask_owner(ctx, "pc_click", f"Click “{target}” on your PC"):
                return fail("You didn't approve it, so I didn't click it.")
        try:
            await _single(ctx, f"clicked {('“' + target + '”') if target else f'at {x},{y}'}",
                          desktop.click, int(x), int(y), button or "left", bool(double))
        except Exception as exc:
            return fail(str(exc))
        return ok({"x": x, "y": y}, f"Clicked {('“' + target + '”') if target else f'at {x},{y}'}.")

    @registry.add(
        "pc_type",
        "Type text with the real keyboard into whatever has focus on the desktop. Never into password fields.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        permission="remote.control",
        category="remote type keyboard text pc desktop",
    )
    async def pc_type(ctx, text: str):
        from ...remote import desktop

        apps = ctx.get("apps_ui")
        if apps is not None:
            front = await apps.foreground()
            if front is not None and apps.is_terminal(front):
                from .app_tools import ask_owner

                if not await ask_owner(ctx, "pc_type", f"Type into the terminal {front.title}: “{text[:200]}”",
                                       Risk.CRITICAL):
                    return fail("You didn't approve it, so I didn't type it.")
        try:
            await _single(ctx, f"typed “{truncate(text, 40)}”", desktop.type_text, text)
        except Exception as exc:
            return fail(str(exc))
        return ok({"chars": len(text)}, f"Typed {len(text)} characters.")

    @registry.add(
        "pc_keys",
        "Press a key or combination on the real keyboard: 'enter', 'ctrl+s', 'alt+tab'. Closing or deleting keys "
        "ask first.",
        {"type": "object", "properties": {"keys": {"type": "string"}}, "required": ["keys"]},
        permission="remote.control",
        category="remote keys keyboard shortcut press pc",
    )
    async def pc_keys(ctx, keys: str):
        from ...remote import desktop
        from ...systemmon.uia import RISKY_KEYS

        if RISKY_KEYS.match((keys or "").strip().lower().replace(" ", "")):
            from .app_tools import ask_owner

            if not await ask_owner(ctx, "pc_keys", f"Press {keys} on your PC"):
                return fail("You didn't approve it, so I didn't press it.")
        try:
            await _single(ctx, f"pressed {keys}", desktop.press, keys)
        except Exception as exc:
            return fail(str(exc))
        return ok({"keys": keys}, f"Pressed {keys}.")

    @registry.add(
        "pc_scroll",
        "Scroll with the real mouse wheel: up or down (or left/right), a few clicks, optionally at a point.",
        {"type": "object", "properties": {
            "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
            "amount": {"type": "integer"}, "x": {"type": "integer"}, "y": {"type": "integer"},
        }, "required": ["direction"]},
        permission="remote.control",
        category="remote scroll mouse wheel pc",
    )
    async def pc_scroll(ctx, direction: str, amount: int = 3, x: Optional[int] = None, y: Optional[int] = None):
        from ...remote import desktop

        clicks = max(1, min(int(amount or 3), 30)) * (1 if direction in ("up", "right") else -1)
        try:
            await _single(ctx, f"scrolled {direction}", desktop.scroll, clicks, x, y, direction in ("left", "right"))
        except Exception as exc:
            return fail(str(exc))
        return ok({"direction": direction}, f"Scrolled {direction}.")

    @registry.add(
        "pc_drag",
        "Drag with the real mouse from one point to another (moving a window, selecting, sliders).",
        {"type": "object", "properties": {"x1": {"type": "integer"}, "y1": {"type": "integer"},
                                          "x2": {"type": "integer"}, "y2": {"type": "integer"}},
         "required": ["x1", "y1", "x2", "y2"]},
        permission="remote.control",
        category="remote drag mouse pc",
    )
    async def pc_drag(ctx, x1: int, y1: int, x2: int, y2: int):
        from ...remote import desktop

        try:
            await _single(ctx, f"dragged from {x1},{y1} to {x2},{y2}", desktop.drag, int(x1), int(y1), int(x2), int(y2))
        except Exception as exc:
            return fail(str(exc))
        return ok({}, "Dragged.")

    @registry.add(
        "pc_window",
        "Bring a window to the front, minimise, maximise, restore, move it, or ask it to close (it can still ask "
        "to save). 'switch to Spotify', 'maximise Chrome', 'close the Notepad window'.",
        {"type": "object", "properties": {
            "app": {"type": "string"},
            "action": {"type": "string", "enum": ["focus", "minimize", "maximize", "restore", "close", "move"]},
            "left": {"type": "integer"}, "top": {"type": "integer"},
            "width": {"type": "integer"}, "height": {"type": "integer"},
        }, "required": ["app", "action"]},
        permission="remote.control",
        category="remote window switch focus minimise maximise move close pc",
        risk_for=lambda ctx, a: Risk.HIGH if a.get("action") == "close" else None,
    )
    async def pc_window(ctx, app: str, action: str, left: int = 0, top: int = 0, width: int = 0, height: int = 0):
        from ...remote import desktop

        apps = ctx.get("apps_ui")
        if apps is None:
            return fail("Windows can't be managed here.")
        window = await apps.find_window(app)
        if window is None:
            names = sorted({w.process for w in await apps.windows() if w.process})[:12]
            return fail(f"There's no {app} window open." + (f" Open now: {', '.join(names)}." if names else ""))
        if action == "focus":
            await _single(ctx, f"switched to {window.title}", apps._focus, window)
        elif action in ("minimize", "maximize", "restore"):
            await _single(ctx, f"{action}d {window.title}", desktop.show_window, window.handle, action)
        elif action == "close":
            await _single(ctx, f"asked {window.title} to close", desktop.close_window, window.handle)
        elif action == "move":
            if width <= 0 or height <= 0:
                return fail("Moving a window needs its new width and height.")
            await _single(ctx, f"moved {window.title}", desktop.place_window, window.handle, left, top, width, height)
        return ok(window.describe(), f"{action.capitalize()}: {window.title}.")

    @registry.add(
        "pc_clipboard",
        "Read what's on the clipboard, or put text on it.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["get", "set"]},
                                          "text": {"type": "string"}}, "required": ["action"]},
        permission="remote.control",
        category="remote clipboard copy paste pc",
    )
    async def pc_clipboard(ctx, action: str, text: str = ""):
        from ...remote import desktop

        loop = asyncio.get_event_loop()
        if action == "get":
            value = await loop.run_in_executor(None, desktop.clipboard_text)
            return ok({"text": value}, f"The clipboard has: “{truncate(value, 300)}”" if value else "The clipboard is empty.")
        done = await loop.run_in_executor(None, desktop.set_clipboard, text)
        return ok({"set": done}, "Put it on the clipboard." if done else "The clipboard was busy; try again.")

    # -- devices ---------------------------------------------------------------------------------
    @registry.add(
        "authorize_device",
        "At the PC: let a phone (a 6-digit code to enter on it) or the paired Discord account see and control "
        "this PC from elsewhere. 'authorize my phone', 'let Discord control my PC', 'let my phone watch only'.",
        {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["phone", "discord"]},
            "control": {"type": "boolean", "description": "False: watch only (screenshots, progress)"},
        }},
        risk=Risk.HIGH,
        confirm_summary=lambda a: (f"Let your {'paired Discord account' if a.get('kind') == 'discord' else 'phone'} "
                                   + ("see and control this PC" if a.get("control", True) else "watch this PC")
                                   + " from elsewhere (for 30 days, renewed while used)?"),
        category="remote authorize device phone discord pair control watch",
        prepare=_authorizing,
    )
    async def authorize_device(ctx, kind: str = "phone", control: bool = True):
        devices = ctx.get("devices")
        if devices is None:
            return fail("Devices can't be authorized here.")
        if kind == "discord":
            bridge = ctx.get("discord")
            owners = []
            if bridge is not None:
                owners = ((await bridge.status()) or {}).get("owners") or []
            if not owners:
                return fail("No Discord account is paired with JARVIS yet. Say “pair Discord” first.")
            names = []
            for owner in owners:
                device = await devices.authorize_discord(str(owner["id"]), f"Discord: {owner.get('name') or owner['id']}")
                names.append(device["name"])
            return ok({"devices": names}, f"Done: {', '.join(names)} can now see and control this PC from Discord, "
                                          "with approvals for anything sensitive. “Disconnect all devices” undoes it.")
        pairing = devices.start_pairing("phone", can_control=bool(control), can_approve=bool(control))
        return ok(pairing, f"On your phone, open JARVIS → Remote, and enter the code **{pairing['code']}**. It works for "
                           "5 minutes, once.")

    @registry.add(
        "remote_devices",
        "Which phones and Discord accounts may see or control this PC, and what each may do.",
        {"type": "object", "properties": {}},
        category="remote devices authorized list phone discord",
    )
    async def remote_devices(ctx):
        devices = ctx.get("devices")
        if devices is None:
            return fail("Devices aren't available here.")
        listed = await devices.list()
        if not listed:
            return ok({"devices": []}, "No device is authorized to see or control this PC.")
        lines = [f"- {d['name']}: " + ", ".join(k for k, v in (("watch", d["can_view"]), ("control", d["can_control"]),
                                                             ("approve", d["can_approve"])) if v)
                 + f" (last used {d['last_seen'][:10]})" for d in listed]
        return ok({"devices": listed}, "Authorized:\n" + "\n".join(lines))

    @registry.add(
        "remote_disconnect",
        "Disconnect every authorized device from this PC at once (and stop JARVIS using it). Always works, from "
        "anywhere. 'disconnect all devices'.",
        {"type": "object", "properties": {}},
        category="remote disconnect devices revoke emergency",
    )
    async def remote_disconnect(ctx):
        devices, engine = ctx.get("devices"), _engine(ctx)
        count = await devices.revoke_all() if devices is not None else 0
        if engine is not None and engine.session is not None:
            await engine.stop("every device was disconnected", by="owner")
        return ok({"disconnected": count}, f"Disconnected {count} device(s). Authorize again at the PC if you want "
                                           "one back.")

    # -- in control ------------------------------------------------------------------------------
    @registry.add(
        "remote_stop",
        "Stop JARVIS using the PC right now. Always works, from anywhere.",
        {"type": "object", "properties": {"why": {"type": "string"}}},
        category="remote stop control let go",
    )
    async def remote_stop(ctx, why: str = ""):
        engine = _engine(ctx)
        if engine is None:
            return fail("Remote control isn't available here.")
        result = await engine.stop(why or "you said stop", by="owner")
        return ok(result, "Stopped. I've let go of the mouse and keyboard." if result.get("stopped")
                  else "I wasn't using the PC.")

    @registry.add(
        "remote_pause",
        "Pause JARVIS using the PC; 'resume' carries on.",
        {"type": "object", "properties": {}},
        category="remote pause control hold",
    )
    async def remote_pause(ctx):
        engine = _engine(ctx)
        if engine is None or engine.session is None:
            return ok({}, "I'm not using the PC right now.")
        await engine.pause("you said pause", by="owner")
        return ok(engine.status(), "Paused. Say “resume” to carry on, or “stop”.")

    @registry.add(
        "remote_resume",
        "Carry on with the job JARVIS was doing on the PC after a pause.",
        {"type": "object", "properties": {}},
        category="remote resume continue control",
    )
    async def remote_resume(ctx):
        engine = _engine(ctx)
        if engine is None or engine.session is None:
            return ok({}, "There's nothing paused to resume.")
        try:
            await engine.resume(by="owner")
        except PermissionError as exc:
            return fail(str(exc))
        return ok(engine.status(), "Carrying on. Moving the mouse pauses me again.")

    @registry.add(
        "remote_status",
        "Whether remote control is on, and what JARVIS is doing on the PC right now, step by step.",
        {"type": "object", "properties": {}},
        category="remote status control what doing pc",
    )
    async def remote_status(ctx):
        engine = _engine(ctx)
        if engine is None:
            return fail("Remote control isn't available here.")
        status = engine.status()
        if not status["enabled"]:
            return ok(status, "Remote control is off. Say “turn on remote control” at the PC to switch it on.")
        if not status["session"]:
            return ok(status, f"Remote control is on; I'm not using the PC right now. ({status['stop_key']} stops me "
                              "whenever I am.)")
        steps = "\n".join(f"- {s['step']}" for s in status["steps"][-6:])
        return ok(status, f"I'm {status['state']} on “{status['goal']}”"
                          + (f" ({status['reason']})" if status["reason"] else "") + (f":\n{steps}" if steps else "."))
