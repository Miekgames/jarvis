"""The devices that reach JARVIS, and what each may do (2.0 stage 8), as tools.

  devices             every device and its switches
  device_permission   switch one thing for one device: off from anywhere, on only at the PC;
                      for a while too ("let my phone delete files for an hour")
  disconnect_device   a paired device loses its access (works from anywhere)
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_REMOTE = {"view": "can_view", "control": "can_control", "approve": "can_approve"}
_REMOTE_LABEL = {"can_view": "see the screen", "can_control": "use the mouse and keyboard",
                 "can_approve": "answer approval questions"}
_PSEUDO = {"discord": "Discord", "unpaired": "devices that aren't paired"}

# "let my phone delete files for an hour", "stop my iPad using apps for 2 hours"
_SWITCH_WORDS = [
    ("delete", r"delete\s+(?:my\s+)?files"),
    ("terminal", r"(?:use|run)\s+(?:the\s+)?terminal(?:\s+commands)?|run\s+commands"),
    ("power", r"(?:shut\s+down|restart|turn\s+off)\s+(?:the\s+|my\s+)?(?:pc|computer)"),
    ("self_edit", r"(?:change|edit)\s+(?:your|jarvis'?s?)\s+(?:own\s+)?code"),
    ("apps", r"(?:use|control|close)\s+(?:my\s+|other\s+|the\s+)?apps"),
    ("email", r"send\s+(?:e-?mails?|mail)"),
    ("home_security", r"(?:use\s+)?(?:the\s+)?(?:locks|cameras|alarm)"),
    ("coding", r"(?:build|run)\s+(?:and\s+test\s+)?(?:projects|builds|tests)"),
]
_DEVICE = r"(?P<device>(?:my|the)\s+[\w' -]*(?:phone|iphone|ipad|tablet|laptop|app)|discord)"
_LET = re.compile(rf"(?:let|allow)\s+{_DEVICE}\s+(?:to\s+)?(?P<what>.+?)(?:\s+(?P<how>for\s+.+))?", re.I)
_STOP = re.compile(rf"(?:stop|don'?t\s+let)\s+{_DEVICE}\s+(?:from\s+)?(?P<what>.+?)(?:\s+(?P<how>for\s+.+))?", re.I)


def minutes_said(text: str) -> Optional[int]:
    """'for an hour' -> 60, 'for 30 minutes', 'for 2 hours', 'for a day', 'for half an hour'."""
    words = " ".join((text or "").lower().replace("-", " ").split())
    words = re.sub(r"^for\s+(?:the\s+next\s+)?", "", words)
    if words in ("half an hour", "a half hour"):
        return 30
    if words in ("an hour", "one hour", "1 hour", "the hour"):
        return 60
    if words in ("a day", "one day", "the day", "today", "24 hours"):
        return 24 * 60
    match = re.fullmatch(r"(\d{1,4})\s*(minutes?|mins?|hours?|hrs?|days?)", words)
    if not match:
        return None
    n, unit = int(match.group(1)), match.group(2)
    return n * (1 if unit.startswith("m") else 60 if unit.startswith("h") else 24 * 60)


_GERUNDS = {"deleting": "delete", "using": "use", "running": "run", "shutting": "shut", "restarting": "restart",
            "turning": "turn", "changing": "change", "editing": "edit", "controlling": "control",
            "closing": "close", "sending": "send", "building": "build"}


def _switch_called(text: str) -> Optional[str]:
    words = (text or "").strip().lower().split()
    if words:
        words[0] = _GERUNDS.get(words[0], words[0])      # "stop my phone from deleting files"
    joined = " ".join(words)
    for key, pattern in _SWITCH_WORDS:
        if re.fullmatch(pattern, joined, re.I):
            return key
    return None


def device_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    for pattern, allowed in ((_LET, True), (_STOP, False)):
        match = pattern.fullmatch(said)
        if not match:
            continue
        switch = _switch_called(match.group("what"))
        if switch is None:
            return None
        args: Dict[str, Any] = {"device": match.group("device"), "switch": switch, "allowed": allowed}
        if match.group("how"):
            minutes = minutes_said(match.group("how"))
            if minutes is None:
                return None
            args["minutes"] = minutes
        return "device_permission", args
    return None


def _until_said(iso: str) -> str:
    try:
        when = datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return ""
    same_day = when.date() == datetime.now().astimezone().date()
    from ...core.util import clock

    return clock(when) if same_day else f"{when:%a} {clock(when)}"


async def _which(ctx, said: str) -> Optional[Dict[str, Any]]:
    """The device the owner means: a paired one by name, "this device", Discord, or unpaired ones."""
    from ...security.context import device_key, origin

    words = (said or "").strip().lower()
    devices = ctx.get("devices")
    if words in ("", "this", "this device", "this phone", "here", "me"):
        key = device_key()
        if key is None:
            return None
        authorized = origin().get("authorized") or {}
        return {"id": key, "name": authorized.get("name") or _PSEUDO.get(key, "this device"),
                "paired": bool(authorized.get("id"))}
    if devices is not None and hasattr(devices, "find"):
        found = await devices.find(words)
        if found is not None:
            return {**found, "paired": True}
    if "discord" in words:
        return {"id": "discord", "name": "Discord", "paired": False}
    if any(w in words for w in ("unpaired", "not paired", "other device", "any other", "everything else")):
        return {"id": "unpaired", "name": "devices that aren't paired", "paired": False}
    return None


def _for_a_while(minutes: Any) -> str:
    from ...security.device_permissions import for_a_while

    try:
        return for_a_while(int(minutes))
    except (TypeError, ValueError):
        return ""


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "devices",
        "List the devices that reach JARVIS (phone, iPhone app, Discord, other browsers) and what each one "
        "may do: remote control and the per-device switches (shut down, delete files, terminal, JARVIS's own "
        "code, apps, email, locks and cameras, builds).",
        {"type": "object", "properties": {}},
        category="devices",
    )
    async def devices(ctx):
        from ...security import device_permissions as dp
        from ...security.context import device_key

        service = ctx.get("devices")
        store = ctx.get("settings_store")
        if service is None or store is None:
            return fail("The device registry isn't running.")
        stored = await store.get(dp.SETTING, {}) or {}
        paired = await service.list()
        lines, rows = [], []

        def summary(key: str) -> str:
            allowed = dp.allowed_for(stored, key)
            off = [g.label.lower() for g in dp.GROUPS if not allowed[g.key]]
            return ("everything allowed" if not off else "not allowed: " + "; ".join(off))

        for d in paired:
            remote = [_REMOTE_LABEL[k] for k in ("can_view", "can_control", "can_approve") if d.get(k)]
            lines.append(f"• {d['name']} ({d['kind']}): remote control — "
                         f"{', '.join(remote) if remote else 'none'}; {summary(d['id'])}")
            rows.append({**d, "switches": dp.allowed_for(stored, d["id"])})
        if not any(d["kind"] == "discord" for d in paired):
            lines.append(f"• Discord (not authorized as a device): {summary('discord')}")
        lines.append(f"• Other devices (not paired): {summary('unpaired')}")
        here = device_key()
        where = "You're at the PC, so nothing is limited here." if here is None else \
            "You're asking from " + (next((d["name"] for d in paired if d["id"] == here), None)
                                     or _PSEUDO.get(here, "another device")) + "."
        return ok({"devices": rows, "here": here},
                  "Devices:\n" + "\n".join(lines) + f"\n{where} Taking things away works from anywhere; "
                  "allowing more only at the PC (or in the Devices panel there).")

    @registry.add(
        "device_permission",
        "Allow or stop one thing for one device. 'switch' is one of: power (shut down/restart/sleep), delete "
        "(delete files), terminal, self_edit (JARVIS's own code), apps, email, home_security (locks, cameras), "
        "coding (builds, tests, git), view / control / approve (remote control). Switching OFF works from "
        "anywhere; switching ON only at the PC itself. With 'minutes' the change lasts that long and then "
        "goes back by itself ('for an hour' = 60).",
        {"type": "object", "properties": {
            "device": {"type": "string", "description": "The device: its name ('my phone', 'iPhone app'), "
                       "'discord', 'unpaired' for devices that aren't paired, or 'this device'."},
            "switch": {"type": "string", "enum": ["power", "delete", "terminal", "self_edit", "apps", "email",
                                                  "home_security", "coding", "view", "control", "approve"]},
            "allowed": {"type": "boolean"},
            "minutes": {"type": "integer", "description": "Only for a change that should end by itself."},
        }, "required": ["device", "switch", "allowed"]},
        risk=Risk.LOW,
        # Allowing more is asked about (at the PC); taking away just happens.
        risk_for=lambda _ctx, a: Risk.MEDIUM if a.get("allowed") else Risk.LOW,
        confirm_summary=lambda a: (f"Allow {a.get('device')} to use “{a.get('switch')}”"
                                   + (f" {_for_a_while(a.get('minutes'))}" if a.get("minutes") else "") + "?"),
        category="devices",
    )
    async def device_permission(ctx, device: str, switch: str, allowed: bool, minutes: Optional[int] = None):
        from ...security import device_permissions as dp
        from ...security.context import is_local

        try:
            minutes = int(minutes) if minutes not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            return fail("How long should it last? Say it in minutes, hours or days.")

        target = await _which(ctx, device)
        if target is None:
            if (device or "").strip().lower() in ("", "this", "this device", "here", "me"):
                return fail("You're at the PC, which isn't limited by device switches.")
            return fail(f"I don't know a device called “{device}”. Say “what devices do you know?” to see them.")
        switch = (switch or "").strip().lower()
        at_pc = is_local()
        until = ""
        try:
            if switch in _REMOTE:
                if minutes is not None:
                    return fail("Remote-control switches can't be set for a while yet: switch it on, and say "
                                "“stop my phone controlling the PC” (or use Devices) when you're done.")
                if not target.get("paired") or target["id"] in _PSEUDO:
                    return fail("Remote control is only for paired devices. Pair it at the PC first "
                                "(“authorize my phone”).")
                service = ctx.get("devices")
                await service.set_remote(target["id"], {_REMOTE[switch]: bool(allowed)}, at_pc)
                label = _REMOTE_LABEL[_REMOTE[switch]]
            else:
                store = ctx.get("settings_store")
                stored = await store.get(dp.SETTING, {}) or {}
                new = dp.change(stored, target["id"], {switch: bool(allowed)}, at_pc, minutes=minutes)
                await store.set(dp.SETTING, new)
                label = dp.BY_KEY[switch].label.lower()
                until = dp.until_for(new, target["id"]).get(switch, "")
                audit = ctx.get("audit")
                if audit is not None:
                    detail: Dict[str, Any] = {switch: bool(allowed), "by": "chat"}
                    if until:
                        detail["until"] = until
                    await audit.record("device.switches_changed", subject=target["id"], detail=detail)
        except PermissionError as exc:
            return fail(str(exc))
        except (KeyError, ValueError) as exc:
            return fail(str(exc).strip("'\""))
        lasting = ""
        if switch not in _REMOTE and until:
            lasting = (f" {dp.for_a_while(minutes)} (until {_until_said(until)}); then it goes back by itself"
                       if minutes else "")
        elif switch not in _REMOTE and minutes:
            lasting = " (that's already how it normally is, so there's nothing to time)"
        return ok({"device": target["id"], "switch": switch, "allowed": bool(allowed), "until": until},
                  f"{'✅' if allowed else '⛔'} {target['name']}: {label} — "
                  f"{'allowed' if allowed else 'switched off'}{lasting}. It takes effect straight away.")

    @registry.add(
        "disconnect_device",
        "Disconnect one paired device (a phone, the iPhone app, Discord): it loses its access straight away "
        "and has to be paired again at the PC. Works from any device.",
        {"type": "object", "properties": {
            "device": {"type": "string", "description": "The device's name, or 'this device'"},
        }, "required": ["device"]},
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: f"Disconnect {a.get('device')}? It will need pairing again at the PC.",
        category="devices",
    )
    async def disconnect_device(ctx, device: str):
        from ...security import device_permissions as dp

        target = await _which(ctx, device)
        if target is None or not target.get("paired") or target["id"] in _PSEUDO:
            return fail(f"I don't know a paired device called “{device}”.")
        service = ctx.get("devices")
        if not await service.revoke(target["id"]):
            return fail(f"{target['name']} was already disconnected.")
        store = ctx.get("settings_store")
        if store is not None:
            await store.set(dp.SETTING, dp.forget(await store.get(dp.SETTING, {}) or {}, target["id"]))
        return ok({"device": target["id"]}, f"Disconnected {target['name']}. It has to be paired again at the PC.")
