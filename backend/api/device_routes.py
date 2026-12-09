"""The Devices panel (2.0 stage 8): every device that reaches JARVIS, and what each may do.

Two kinds of switch per device:

  * remote control -- see the screen, use the mouse and keyboard, answer
    approvals (remote/devices.py, from stage 2);
  * the risky things -- shut down, delete files, terminal, JARVIS's own code
    (off by default away from the PC), and apps, email, locks and cameras,
    builds (on by default) -- security/device_permissions.py.

Taking anything away works from any device; giving more only at the PC.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user
from .security_routes import at_the_pc

router = APIRouter()

_OTHERS = {
    "discord": ("Discord", "discord", "Your Discord messages and calls, until Discord is authorized as a device "
                "at the PC (“let Discord control my PC”)."),
    "unpaired": ("Other devices (not paired)", "unpaired", "Anything that reaches JARVIS without being paired: "
                 "a browser on another computer or phone. Pair a device to give it its own switches."),
}


def _devices():
    service = container.get("devices")
    if service is None or not hasattr(service, "set_remote"):
        raise HTTPException(503, "The device registry isn't running.")
    return service


def _store():
    store = container.get("settings_store")
    if store is None:
        raise HTTPException(503, "Settings aren't available.")
    return store


async def _here(request: Request) -> Dict[str, Any]:
    from ..security.context import device_key, origin

    key = device_key()
    return {"at_pc": at_the_pc(request), "device": key,
            "name": (origin().get("authorized") or {}).get("name") or ("this PC" if key is None else
                                                                     _OTHERS.get(key, ("this device",))[0])}


@router.get("/phone/https", tags=["devices"])
async def phone_https(request: Request, fresh: bool = False, user: Dict[str, Any] = Depends(current_user)):
    """Whether this phone can have an https address for JARVIS (for GPS, the microphone...), and the
    next step: Tailscale's HTTPS certificates (the owner, in its admin console), then "set up https
    for my phone" (JARVIS asks first), then just opening the address. Changes nothing."""
    from ..remote.phone_https import status

    return await status(fresh=fresh)


@router.get("/devices", tags=["devices"])
async def listing(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..security import device_permissions as dp

    stored = await _store().get(dp.SETTING, {}) or {}
    paired = await _devices().list()
    rows = [{**d, "paired": True, "remote": {k: d[k] for k in ("can_view", "can_control", "can_approve")},
             "switches": dp.describe(stored, d["id"])} for d in paired]
    others = []
    for key, (name, kind, about) in _OTHERS.items():
        if key == "discord" and any(d["kind"] == "discord" for d in paired):
            continue                               # Discord is a paired device with its own row
        others.append({"id": key, "name": name, "kind": kind, "about": about, "paired": False,
                       "switches": dp.describe(stored, key)})
    extension = container.get("browser_extension")
    return {"here": await _here(request), "devices": rows, "others": others,
            "extension": extension.status() if extension is not None else None}


class Switches(BaseModel):
    switches: Dict[str, bool] = {}
    remote: Dict[str, bool] = {}
    minutes: Optional[int] = None          # a change for a while: it goes back by itself


@router.put("/devices/{device_id}/switches", tags=["devices"])
async def set_switches(device_id: str, payload: Switches, request: Request,
                       user: Dict[str, Any] = Depends(current_user)):
    from ..security import device_permissions as dp

    at_pc = at_the_pc(request)
    known = device_id in _OTHERS or await _devices().get(device_id) is not None
    if not known:
        raise HTTPException(404, "There's no device with that id.")
    store = _store()
    try:
        if payload.switches:
            stored = await store.get(dp.SETTING, {}) or {}
            new = dp.change(stored, device_id, payload.switches, at_pc, minutes=payload.minutes)
            await store.set(dp.SETTING, new)
            audit = container.get("audit")
            if audit is not None:
                until = {k: v for k, v in dp.until_for(new, device_id).items() if k in payload.switches}
                await audit.record("device.switches_changed", subject=device_id,
                                   detail={**payload.switches, **({"until": until} if until else {})})
        if payload.remote:
            if device_id in _OTHERS:
                raise HTTPException(400, "Remote control is only for paired devices.")
            await _devices().set_remote(device_id, payload.remote, at_pc)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except (KeyError, ValueError) as exc:
        raise HTTPException(400, str(exc).strip("'\""))
    return await listing(request, user)


class Rename(BaseModel):
    name: str


@router.post("/devices/{device_id}/rename", tags=["devices"])
async def rename(device_id: str, payload: Rename, request: Request, user: Dict[str, Any] = Depends(current_user)):
    try:
        await _devices().rename(device_id, payload.name)
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\""))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return await listing(request, user)


@router.delete("/devices/{device_id}", tags=["devices"])
async def disconnect(device_id: str, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """Disconnecting takes access away, so it works from any device."""
    from ..security import device_permissions as dp

    if not await _devices().revoke(device_id):
        raise HTTPException(404, "There's no device with that id.")
    store = _store()
    await store.set(dp.SETTING, dp.forget(await store.get(dp.SETTING, {}) or {}, device_id))
    return await listing(request, user)


# -- one voice per place ---------------------------------------------------------------------------
# Every open screen gets every reply; only one per place should read it aloud. Tabs of one browser
# settle it among themselves (frontend/src/lib/leader.ts), but the desktop window (its own Edge
# profile) and a browser tab at the same PC can't see each other's storage, so the winner of each
# browser also asks here. Places: the PC itself, or each device. Fails open: no answer = speak.
_SPEAKER_S = 6.0
_speakers: Dict[str, Any] = {}


class Lease(BaseModel):
    id: str
    release: bool = False


@router.post("/speaker/lease", tags=["devices"])
async def speaker_lease(payload: Lease, request: Request, user: Dict[str, Any] = Depends(current_user)):
    import time

    from ..security.context import device_key

    place = "pc" if at_the_pc(request) else (device_key() or "other")
    now = time.monotonic()
    screen = payload.id[:64]
    holder = _speakers.get(place)
    if payload.release:
        if holder and holder[0] == screen:
            _speakers.pop(place, None)
        return {"speaker": False}
    if holder is None or holder[0] == screen or now - holder[1] > _SPEAKER_S:
        _speakers[place] = (screen, now)
        return {"speaker": True}
    return {"speaker": False}
