"""The devices that reach JARVIS, and what each may do (2.0 stage 8), as tools.

  devices             every device and its switches
  device_permission   switch one thing for one device: off from anywhere, on only at the PC
  disconnect_device   a paired device loses its access (works from anywhere)
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_REMOTE = {"view": "can_view", "control": "can_control", "approve": "can_approve"}
_REMOTE_LABEL = {"can_view": "see the screen", "can_control": "use the mouse and keyboard",
                 "can_approve": "answer approval questions"}
_PSEUDO = {"discord": "Discord", "unpaired": "devices that aren't paired"}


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
        "anywhere; switching ON only at the PC itself.",
        {"type": "object", "properties": {
            "device": {"type": "string", "description": "The device: its name ('my phone', 'iPhone app'), "
                       "'discord', 'unpaired' for devices that aren't paired, or 'this device'."},
            "switch": {"type": "string", "enum": ["power", "delete", "terminal", "self_edit", "apps", "email",
                                                  "home_security", "coding", "view", "control", "approve"]},
            "allowed": {"type": "boolean"},
        }, "required": ["device", "switch", "allowed"]},
        risk=Risk.LOW,
        # Allowing more is asked about (at the PC); taking away just happens.
        risk_for=lambda _ctx, a: Risk.MEDIUM if a.get("allowed") else Risk.LOW,
        confirm_summary=lambda a: f"Allow {a.get('device')} to use “{a.get('switch')}”?",
        category="devices",
    )
    async def device_permission(ctx, device: str, switch: str, allowed: bool):
        from ...security import device_permissions as dp
        from ...security.context import is_local

        target = await _which(ctx, device)
        if target is None:
            if (device or "").strip().lower() in ("", "this", "this device", "here", "me"):
                return fail("You're at the PC, which isn't limited by device switches.")
            return fail(f"I don't know a device called “{device}”. Say “what devices do you know?” to see them.")
        switch = (switch or "").strip().lower()
        at_pc = is_local()
        try:
            if switch in _REMOTE:
                if not target.get("paired") or target["id"] in _PSEUDO:
                    return fail("Remote control is only for paired devices. Pair it at the PC first "
                                "(“authorize my phone”).")
                service = ctx.get("devices")
                await service.set_remote(target["id"], {_REMOTE[switch]: bool(allowed)}, at_pc)
                label = _REMOTE_LABEL[_REMOTE[switch]]
            else:
                store = ctx.get("settings_store")
                stored = await store.get(dp.SETTING, {}) or {}
                await store.set(dp.SETTING, dp.change(stored, target["id"], {switch: bool(allowed)}, at_pc))
                label = dp.BY_KEY[switch].label.lower()
                audit = ctx.get("audit")
                if audit is not None:
                    await audit.record("device.switches_changed", subject=target["id"],
                                       detail={switch: bool(allowed), "by": "chat"})
        except PermissionError as exc:
            return fail(str(exc))
        except KeyError as exc:
            return fail(str(exc).strip("'\""))
        return ok({"device": target["id"], "switch": switch, "allowed": bool(allowed)},
                  f"{'✅' if allowed else '⛔'} {target['name']}: {label} — "
                  f"{'allowed' if allowed else 'switched off'}. It takes effect straight away.")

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
