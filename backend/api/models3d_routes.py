"""3D models (2.0.2): list, make from words, change, undo, files (STL/OBJ/GLB), a picture, save, delete."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..container import container
from ..services import models3d, words3d, works3d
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


class NewWords(BaseModel):
    text: str = Field(..., min_length=1, max_length=200)
    kind: str = Field("standing", pattern="^(standing|plate|keychain)$")
    font: str = Field("bold", max_length=20)
    color: str = Field("", max_length=20)
    base: str = Field("", max_length=20)
    shape: str = Field("", pattern="^(|heart|star|circle)$")


class Change(BaseModel):
    change: str


class Save(BaseModel):
    formats: Optional[List[str]] = None


@router.get("/models3d", tags=["models3d"])
async def models(user: Dict[str, Any] = Depends(current_user)):
    return {"models": await _shelf().list(), "formats": list(models3d.FORMATS),
            "works": {"gap_mm": _shelf().gap(), "printer": _shelf().printer(), "filaments": _shelf().filaments(), "room": works3d.MOST_CELLS, "animals": list(works3d.FLEXIS),
                      "fidgets": [{"id": name, "does": does, "room": room} for name, (_, room, _, does) in works3d.FIDGETS.items()]}}


@router.get("/models3d/{model_id}", tags=["models3d"])
async def model(model_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().get(model_id)
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.post("/models3d", tags=["models3d"])
async def make(body: NewModel, user: Dict[str, Any] = Depends(current_user)):
    """Designed by JARVIS's own AI from shapes, then checked and built here. "The word LUCKY in gold" or "a keychain
    that says MOM" is cut from real letters instead: no AI."""
    from ..ai.tools.models3d_tools import owner_name

    try:
        name = await owner_name(container)
        if re.search(r"\bfidget\b", body.description, re.I) and not re.search(r"\bspinner\b", body.description, re.I):
            said = re.sub(r"\bmy\s+name\b", lambda _: f"the name “{name}”" if name else "my name", body.description, flags=re.I)
            if re.search(r"\bmy\s+name\b", said, re.I):
                raise models3d.ModelError("I don't know your name yet; type the name itself.")
            return await _shelf().make(said)
        want = words3d.wanted(body.description, name, in_3d=True)
        if want is not None and not want.text:
            raise models3d.ModelError("I don't know your name yet; type the name itself.")
        if want is not None:
            return await _shelf().make_words(want, body.description)
        return await _shelf().make(body.description)
    except models3d.ModelError as exc:
        raise _problem(exc)


class NewWorks(BaseModel):
    thing: str = Field(..., pattern="^(" + "|".join(works3d.THINGS) + ")$")
    items: List[str] = Field([], max_length=works3d.MOST_CELLS)
    words: str = Field("", max_length=20)
    animal: str = Field("", max_length=20)
    arms: int = Field(3, ge=2, le=6)
    bearing: bool = False
    tablet: bool = False
    cables: int = Field(3, ge=1, le=8)
    thick: float = Field(5.0, ge=2.5, le=12.0)
    color: str = Field("", max_length=20)


class Printer(BaseModel):
    gap_mm: float = Field(..., ge=works3d.GAP_MIN, le=works3d.GAP_MAX)


@router.post("/models3d/printer", tags=["models3d"])
async def printer(body: Printer, user: Dict[str, Any] = Depends(current_user)):
    """The gap this printer needs between moving parts (what the fit test shows), for everything made from now on."""
    return {"gap_mm": _shelf().set_gap(body.gap_mm)}


@router.post("/models3d/works", tags=["models3d"])
async def works(body: NewWorks, user: Dict[str, Any] = Depends(current_user)):
    """A fidget board, a spinner, a gyro, a flexi animal or the fit test: parts that move once printed. No AI."""
    try:
        return await _shelf().make_works(works3d.clean(body.dict()))
    except (models3d.ModelError, works3d.WorksError) as exc:
        raise _problem(models3d.ModelError(str(exc)))


@router.post("/models3d/words", tags=["models3d"])
async def words(body: NewWords, user: Dict[str, Any] = Depends(current_user)):
    """A word, a name plate or a keychain, cut from real letters: no AI."""
    try:
        return await _shelf().make_words(words3d.Wanted(
            text=body.text.strip(), kind=body.kind, font=body.font if body.font in words3d.shapes3d.FONTS else "bold",
            color=body.color.lower(), base=body.base.lower(), tag=body.shape if body.kind == "keychain" else ""))
    except models3d.ModelError as exc:
        raise _problem(exc)


@router.post("/models3d/{model_id}/change", tags=["models3d"])
async def change(model_id: str, body: Change, user: Dict[str, Any] = Depends(current_user)):
    from ..ai.tools.models3d_tools import size_change

    sized = size_change(body.change)
    try:
        if sized and sized.get("times"):            # "twice as big" typed in the box: exact, no AI
            return await _shelf().resize(model_id, 0, "longest", factor=float(sized["times"]))
        if sized:                                   # "10 cm tall"
            cm = float(sized["size"]) * models3d.UNITS_CM.get(sized.get("unit", "cm"), 1.0)
            return await _shelf().resize(model_id, cm, sized.get("measure", "longest"))
        return await _shelf().change(model_id, body.change)
    except models3d.ModelError as exc:
        raise _problem(exc)


class Resize(BaseModel):
    cm: float = Field(0, ge=0, le=50000)                    # an exact size, or
    measure: str = Field("height", pattern="^(height|width|depth|longest)$")
    factor: float = Field(0, ge=0, le=20)                   # times the size it is ("twice as big": 2)


@router.post("/models3d/{model_id}/resize", tags=["models3d"])
async def resize(model_id: str, body: Resize, user: Dict[str, Any] = Depends(current_user)):
    """An exact size (for printing), or a factor: plain scaling, no AI; undone like a change."""
    try:
        return await _shelf().resize(model_id, body.cm, body.measure, factor=body.factor)
    except models3d.ModelError as exc:
        raise _problem(exc)


class Printed(BaseModel):
    how: str = Field("", max_length=200)


@router.post("/models3d/{model_id}/printed", tags=["models3d"])
async def printed(model_id: str, body: Printed, user: Dict[str, Any] = Depends(current_user)):
    """"I printed it": logged, with how it came out and what to try next (only ever suggested)."""
    from ..services import prints3d

    shelf = _shelf()
    went = body.how if body.how in ("good", "stuck", "loose", "failed") else prints3d.how_it_went(body.how)
    try:
        logged = await shelf.log_print(model_id, went, body.how)
        whole = await shelf.get(model_id)
    except models3d.ModelError as exc:
        raise _problem(exc)
    return {**whole, "message": f"Logged ({logged['printed']} time{'s' if logged['printed'] != 1 else ''} now). "
                                + prints3d.after_print(whole["spec"], went, shelf.gap())}


class Palette(BaseModel):
    colours: List[str] = Field(default_factory=list, max_length=12)


@router.post("/models3d/{model_id}/palette", tags=["models3d"])
async def palette(model_id: str, body: Palette, user: Dict[str, Any] = Depends(current_user)):
    """Only these colours ([] = the owner's filaments, ["all"] = its own colours again)."""
    from ..services import prints3d

    shelf = _shelf()
    wanted = [c.lower() for c in body.colours]
    names = [] if "all" in wanted else prints3d.palette_for(wanted, shelf.filaments())
    if "all" not in wanted and not names:
        raise HTTPException(status_code=400, detail="Which colours? Tell JARVIS what you have, e.g. “I have black, white and red PLA”.")
    try:
        return await shelf.set_palette(model_id, names)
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
async def file(model_id: str, fmt: str, inline: bool = False, split: bool = False, user: Dict[str, Any] = Depends(current_user)):
    """The model as a file. `inline` is for the viewer (no download prompt); `split`: in pieces that fit the printer."""
    try:
        data, name, media = await _shelf().export(model_id, fmt, split=split)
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
