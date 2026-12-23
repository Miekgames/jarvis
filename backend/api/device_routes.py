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

from fastapi import APIRouter, Depends, Header, HTTPException, Request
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


class ShortcutKeyBody(BaseModel):
    name: str = "Siri"


@router.post("/phone/shortcut-key", tags=["devices"])
async def shortcut_key(body: ShortcutKeyBody, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """Siri and the share sheet (3.0): a key for a Shortcut on the phone, made at the PC only and shown once,
    with the steps to build the shortcuts (services/shortcut_keys.py)."""
    from ..services import shortcut_keys

    if not at_the_pc(request):
        raise HTTPException(403, "Make the key at the PC: a key lets a phone ask JARVIS things, so only the PC "
                                 "gives one out.")
    device, key = await _devices().make_key((body.name or "").strip()[:60] or "Siri", kind=shortcut_keys.KIND)
    address = ""
    try:
        from ..remote.phone_https import status

        address = (await status()).get("url") or ""
    except Exception:
        address = ""
    return {"device": device, "key": key, "address": address, "steps": shortcut_keys.steps(address)}


class PhoneAskBody(BaseModel):
    text: str = ""
    shared: Optional[Any] = None


@router.post("/phone/ask", tags=["devices"])
async def phone_ask(body: PhoneAskBody, x_jarvis_device: Optional[str] = Header(None)):
    """Siri and the share sheet (3.0): a Shortcut asks, JARVIS answers ("said" is for speaking). Only with a key
    that's on (X-Jarvis-Device): a key that was disconnected is refused at once. What it leads to is judged by
    that key's own switches in Devices, like any paired device."""
    from ..services import shortcut_keys

    device = await _devices().lookup(x_jarvis_device) if x_jarvis_device else None
    if device is None:
        raise HTTPException(401, "That key isn't on. Make a new one at the PC: Devices, Siri and the share sheet.")
    if device.get("kind") == shortcut_keys.WIDGET_KIND:
        raise HTTPException(403, "A widget key can only show the summary; it can't ask JARVIS things.")
    message = shortcut_keys.compose(body.text, body.shared)
    if not message:
        raise HTTPException(400, "Nothing was said.")
    orchestrator = container.get("orchestrator")
    if orchestrator is None:
        raise HTTPException(503, "JARVIS is still starting.")
    audit = container.get("audit")
    if audit is not None:
        try:
            await audit.record("shortcut.ask", subject=device.get("name") or "a shortcut",
                               detail={"device": device.get("id"), "shared": body.shared is not None})
        except Exception:
            pass
    final, conversation = "", None
    async for event in orchestrator.chat(message, source="shortcut", stream=False):
        if event.get("type") == "final":
            final, conversation = event.get("text") or "", event.get("conversation_id")
        elif event.get("type") == "error":
            raise HTTPException(502, str(event.get("error") or "JARVIS couldn't answer."))
    return {"said": shortcut_keys.speakable(final) or "Done.", "text": final, "conversation_id": conversation}


async def _phone_address() -> str:
    try:
        from ..remote.phone_https import status

        return (await status()).get("url") or ""
    except Exception:
        return ""


@router.post("/phone/widget-key", tags=["devices"])
async def widget_key(body: ShortcutKeyBody, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A home screen widget (3.0): a key that can only read the widget's summary, made at the PC and shown once,
    inside the Scriptable script that draws the widget (services/shortcut_keys.py)."""
    from ..services import shortcut_keys

    if not at_the_pc(request):
        raise HTTPException(403, "Make the widget key at the PC.")
    name = (body.name or "").strip()[:60]
    device, key = await _devices().make_key(name if name and name != "Siri" else "Widget",
                                            kind=shortcut_keys.WIDGET_KIND)
    address = await _phone_address()
    return {"device": device, "script": shortcut_keys.widget_script(address, key),
            "steps": shortcut_keys.widget_steps(address)}


_widget_kept: Dict[str, Any] = {"at": 0.0, "summary": None}
WIDGET_KEEP_S = 300


@router.get("/phone/widget", tags=["devices"])
async def phone_widget(x_jarvis_device: Optional[str] = Header(None)):
    """The home screen widget's few lines (the morning brief's: weather, calendar, today's reminders, your plate),
    kept 5 minutes. Any key that's on may read it; a disconnected one is refused at once."""
    import time
    from datetime import datetime

    from ..services import morning_card, shortcut_keys

    device = await _devices().lookup(x_jarvis_device) if x_jarvis_device else None
    if device is None:
        raise HTTPException(401, "That widget key isn't on. Make a new one at the PC: Devices, Home screen widget.")
    if _widget_kept["summary"] is not None and time.monotonic() - _widget_kept["at"] < WIDGET_KEEP_S:
        return _widget_kept["summary"]
    brain = container.get("brain")
    if brain is None:
        raise HTTPException(503, "JARVIS is still starting.")
    summary = shortcut_keys.widget_summary(morning_card.card_from(await brain.morning()), datetime.now())
    _widget_kept.update(at=time.monotonic(), summary=summary)
    return summary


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
