"""The document index (folders, progress, a search to try it) and the documents JARVIS writes (2.0.3)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..container import container
from ..documents.writer import DocumentError
from .deps import current_user
from .security_routes import at_the_pc

router = APIRouter()


def _index():
    index = container.get("documents")
    if index is None:
        raise HTTPException(status_code=503, detail="The document index is not available.")
    return index


def _writer():
    writer = container.get("document_writer")
    if writer is None:
        raise HTTPException(status_code=503, detail="Writing documents isn't available here.")
    return writer


async def _tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Through the tool runner, as saying it does: permissions, device switches and the audit log."""
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(status_code=503, detail="JARVIS isn't ready yet.")
    result = await orchestrator.registry.dispatch(name, arguments)
    if not result.ok:
        raise HTTPException(status_code=400, detail=result.message or "That couldn't be done.")
    return {"said": result.message, "data": result.data}


class Folder(BaseModel):
    path: str
    allow: bool = False


class SaveTo(BaseModel):
    path: str = Field(..., min_length=1, max_length=400)


class NewDocument(BaseModel):
    what: str = Field(..., min_length=1, max_length=20000)
    kind: str = Field("docx", max_length=10)
    title: str = Field("", max_length=80)
    exact: bool = False


class Change(BaseModel):
    change: str = Field(..., min_length=2, max_length=4000)


@router.get("/documents", tags=["documents"])
async def overview(user: Dict[str, Any] = Depends(current_user)):
    index = _index()
    granted = await index.granted()
    out = {"folders": [{**f, "allowed_here": f["path"] in granted} for f in await index.folders()],
           "totals": await index.stats()}
    writer = container.get("document_writer")
    if writer is not None:
        try:
            out["save_to"] = str(await writer.save_folder())
        except DocumentError as exc:
            out["save_to"], out["save_problem"] = "", str(exc)
        out["made"] = await writer.list()
    return out


@router.post("/documents/folders", tags=["documents"])
async def add_folder(payload: Folder, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A folder outside the ones JARVIS may use needs the owner's yes (`allow`), given at the PC:
    the same rule as every other permission, so a lost phone can't hand itself more."""
    index = _index()
    grant = False
    if index.needs_allowing(payload.path):
        if not at_the_pc(request):
            raise HTTPException(status_code=403, detail=(
                "JARVIS isn't allowed in that folder yet, and that can only be allowed at the PC itself: open "
                "http://localhost:8000 there, then Documents."))
        if not payload.allow:
            raise HTTPException(status_code=409, detail=(
                f"JARVIS isn't allowed in {payload.path.strip()} yet. If you allow it, JARVIS can read the files there, "
                "save new documents in it, and change or delete files there when you ask (deleting asks you first). "
                "“Stop indexing” takes that away again."))
        grant = True
    try:
        added = await index.add_folder(payload.path, grant=grant)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    audit = container.get("audit")
    if grant and audit is not None:
        await audit.record("documents.allow_folder", subject=added["path"])
    return added


@router.put("/documents/save-to", tags=["documents"])
async def save_to(payload: SaveTo, user: Dict[str, Any] = Depends(current_user)):
    try:
        return {"save_to": str(await _writer().set_save_folder(payload.path))}
    except DocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/documents/made", tags=["documents"])
async def write_document(payload: NewDocument, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("create_document", payload.dict())


async def _made(document_id: str) -> Dict[str, Any]:
    try:
        return await _writer().get(document_id)
    except DocumentError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/documents/made/{document_id}/file", tags=["documents"])
async def download(document_id: str, user: Dict[str, Any] = Depends(current_user)):
    """The file itself, for a phone or another PC."""
    item = await _made(document_id)
    try:
        path = _writer().files.resolve(item["path"])
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"“{item['name']}” isn't in {item['folder']} any more.")
    return FileResponse(str(path), filename=path.name, headers={"Cache-Control": "no-store",
                                                                "X-Content-Type-Options": "nosniff"})


@router.get("/documents/made/{document_id}/text", tags=["documents"])
async def text(document_id: str, user: Dict[str, Any] = Depends(current_user)):
    item = await _made(document_id)
    try:
        return {"text": await asyncio.to_thread(_writer().text_of, item)}
    except (DocumentError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/documents/made/{document_id}/change", tags=["documents"])
async def change(document_id: str, payload: Change, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("change_document", {"document": (await _made(document_id))["id"], "change": payload.change})


@router.post("/documents/made/{document_id}/undo", tags=["documents"])
async def undo(document_id: str, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("undo_document_change", {"document": (await _made(document_id))["id"]})


@router.post("/documents/made/{document_id}/open", tags=["documents"])
async def open_made(document_id: str, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("open_document", {"document": (await _made(document_id))["id"]})


@router.delete("/documents/made/{document_id}", tags=["documents"])
async def remove_made(document_id: str, file: bool = Query(False), user: Dict[str, Any] = Depends(current_user)):
    """Off the list; with `file`, the file goes to JARVIS's trash too (which asks first)."""
    item = await _made(document_id)
    if file and item["exists"] and Path(item["path"]).is_file():
        await _tool("delete_file", {"path": item["path"]})
    await _writer().forget(document_id)
    return {"removed": document_id, "file": bool(file)}


@router.post("/documents/refresh", tags=["documents"])
async def refresh(user: Dict[str, Any] = Depends(current_user)):
    await _index().refresh_all()
    return {"refreshing": True}


@router.delete("/documents/folders", tags=["documents"])
async def remove_folder(path: str = Query(...), user: Dict[str, Any] = Depends(current_user)):
    if not await _index().remove_folder(path):
        raise HTTPException(status_code=404, detail="That folder is not in the index.")
    return {"removed": path}


@router.get("/documents/search", tags=["documents"])
async def search(q: str = Query(..., min_length=1), limit: int = Query(8, le=20),
                 user: Dict[str, Any] = Depends(current_user)):
    return {"results": await _index().search(q, limit=limit)}
