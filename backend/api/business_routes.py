"""The image maker.

Making images and sending them to the owner's own devices. Every route is
local: nothing here publishes, uploads to a storefront or posts anywhere,
because no such code exists -- which is what makes the whole of it safe to
drive from a phone over the tailnet. (2.2: the wallpaper-pack routes -- packs,
estimates, builds -- were removed with the pack maker.)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..container import container
from ..core.events import bus
from .deps import current_user

router = APIRouter()


def _service():
    service = container.get("business")
    if service is None:
        raise HTTPException(status_code=503, detail="The image maker is not available.")
    return service


# ---------------------------------------------------------------------------
@router.get("/business/catalogue", tags=["images"])
async def catalogue(user: Dict[str, Any] = Depends(current_user)):
    return _service().catalogue()


@router.get("/business/images", tags=["images"])
async def images(user: Dict[str, Any] = Depends(current_user)):
    return {"images": _service().images()}


class MakeRequest(BaseModel):
    palette: Optional[str] = None
    style: Optional[str] = None
    count: int = 1
    size: Optional[str] = None


@router.post("/business/make", tags=["images"])
async def make(payload: MakeRequest, user: Dict[str, Any] = Depends(current_user)):
    """Make 1-6 images. A second or two each, so it simply waits for them."""
    service = _service()
    try:
        made = await service.make(payload.palette or None, payload.style or None,
                                  payload.count, payload.size or None)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc).strip("'\""))
    bus.publish("images.made", {"images": made["images"]}, source="images")
    return made


@router.get("/business/images/{name}", tags=["images"])
async def image(name: str, user: Dict[str, Any] = Depends(current_user)):
    """One image. Only a plain file name inside the images folder: a name arrives from the
    client, and joining client text onto a path is how directory traversal happens."""
    service = _service()
    path = service.path_of(name)
    if path is None:
        raise HTTPException(status_code=404, detail="No image by that name.")
    root = Path(service.root).resolve()
    try:
        path.resolve().relative_to(root)
    except ValueError:
        raise HTTPException(status_code=403, detail="Outside the images folder.")
    return FileResponse(path, media_type="image/png")


# ---------------------------------------------------------------------------
@router.get("/business/devices", tags=["images"])
async def devices(user: Dict[str, Any] = Depends(current_user)):
    """Devices on the tailnet that files can be sent to."""
    service = container.get("taildrop")
    if service is None:
        return {"available": False, "devices": [], "detail": "Not available."}
    ready = service.availability()
    if not ready.get("available"):
        return {**ready, "devices": []}
    found = [d.as_dict() for d in await service.devices()]
    return {**ready, "devices": found}


class SendRequest(BaseModel):
    """Which images (by file name, 1-6) to send to which device."""
    names: List[str]
    device: str


@router.post("/business/send-images", tags=["images"])
async def send_images(payload: SendRequest, user: Dict[str, Any] = Depends(current_user)):
    """Send images to one of the owner's own devices. The button press is the ask."""
    business = container.get("business")
    taildrop = container.get("taildrop")
    if business is None or taildrop is None:
        raise HTTPException(status_code=503, detail="Sending is not available.")
    chosen = [business.path_of(name) for name in payload.names[:6]]
    if not chosen or any(path is None for path in chosen):
        raise HTTPException(status_code=404, detail="One of those images isn't there any more.")
    return await taildrop.send_many(chosen, payload.device)
