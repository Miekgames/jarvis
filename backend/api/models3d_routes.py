"""3D models (2.0.2): list, make from words, change, undo, files (STL/OBJ/GLB), a picture, save, delete."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..container import container
from ..services import models3d
from .deps import current_user

router = APIRouter()


def _shelf():
    shelf = container.get("models3d")
    if shelf is None:
        raise HTTPException(503, "3D models aren't available.")
    return shelf


def _problem(exc: models3d.ModelError) -> HTTPException:
    return HTTPException(404 if "no such model" in str(exc) else 400, str(exc))


class NewModel(BaseModel):
    description: str


class Change(BaseModel):
    change: str


class Save(BaseModel):
    formats: Optional[List[str]] = None


@router.get("/models3d", tags=["models3d"])
async def models(user: Dict[str, Any] = Depends(current_user)):
    return {"models": await _shelf().list(), "formats": list(models3d.FORMATS)}


@router.get("/models3d/{model_id}", tags=["models3d"])
async def model(model_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().get(model_id)
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.post("/models3d", tags=["models3d"])
async def make(body: NewModel, user: Dict[str, Any] = Depends(current_user)):
    """Designed by JARVIS's own AI from simple shapes, then checked and built here."""
    try:
        return await _shelf().make(body.description)
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.post("/models3d/{model_id}/change", tags=["models3d"])
async def change(model_id: str, body: Change, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().change(model_id, body.change)
    except models3d.ModelError as exc:
        raise _problem(exc)


class Resize(BaseModel):
    cm: float = Field(..., gt=0, le=50000)
    measure: str = Field("height", pattern="^(height|width|depth|longest)$")


@router.post("/models3d/{model_id}/resize", tags=["models3d"])
async def resize(model_id: str, body: Resize, user: Dict[str, Any] = Depends(current_user)):
    """An exact size (for printing): plain scaling, no AI; undone like a change."""
    try:
        return await _shelf().resize(model_id, body.cm, body.measure)
    except models3d.ModelError as exc:
        raise _problem(exc)


class Name(BaseModel):
    title: str = Field("", max_length=80)


@router.post("/models3d/{model_id}/copy", tags=["models3d"])
async def copy(model_id: str, body: Name, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().copy(model_id, body.title)
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.post("/models3d/{model_id}/rename", tags=["models3d"])
async def rename(model_id: str, body: Name, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().rename(model_id, body.title)
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.post("/models3d/{model_id}/undo", tags=["models3d"])
async def undo(model_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().undo(model_id)
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.get("/models3d/{model_id}/file.{fmt}", tags=["models3d"])
async def file(model_id: str, fmt: str, inline: bool = False, user: Dict[str, Any] = Depends(current_user)):
    """The model as a file. `inline` is for the viewer (no download prompt)."""
    try:
        data, name, media = await _shelf().export(model_id, fmt)
    except models3d.ModelError as exc:
        raise _problem(exc)
    headers = {"Cache-Control": "no-store"}
    if not inline:
        headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return Response(content=data, media_type=media, headers=headers)


@router.get("/models3d/{model_id}/picture.png", tags=["models3d"])
async def picture(model_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        data = await _shelf().picture(model_id)
    except models3d.ModelError as exc:
        raise _problem(exc)
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@router.post("/models3d/{model_id}/save", tags=["models3d"])
async def save(model_id: str, body: Save, user: Dict[str, Any] = Depends(current_user)):
    """The files in Documents\\JARVIS 3D Models, on the PC."""
    try:
        return await _shelf().save(model_id, body.formats)
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.delete("/models3d/{model_id}", tags=["models3d"])
async def delete(model_id: str, user: Dict[str, Any] = Depends(current_user)):
    """The panel asks first."""
    try:
        gone = await _shelf().delete(model_id)
    except models3d.ModelError as exc:
        raise _problem(exc)
    audit = container.get("audit")
    if audit is not None:
        await audit.record("models3d.deleted", subject=gone["title"], detail={"id": gone["id"]})
    return gone
