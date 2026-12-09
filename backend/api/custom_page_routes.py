"""Your pages (section 17): list, open, design from a description, change, delete.

Not GitHub Pages -- that's in dev_routes.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from ..services import custom_pages
from .deps import current_user

router = APIRouter()


def _pages():
    service = container.get("custom_pages")
    if service is None:
        raise HTTPException(503, "Your pages aren't available.")
    return service


class NewPage(BaseModel):
    description: str


class Change(BaseModel):
    part: str
    op: str
    value: Optional[Any] = None


@router.get("/my-pages", tags=["pages"])
async def pages(user: Dict[str, Any] = Depends(current_user)):
    return {"pages": await _pages().all()}


@router.get("/my-pages/{page_id}", tags=["pages"])
async def page(page_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _pages().get(page_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\""))


@router.post("/my-pages", tags=["pages"])
async def make(body: NewPage, user: Dict[str, Any] = Depends(current_user)):
    """Design a page from words (the model chooses from the fixed parts), check it, keep it."""
    service = _pages()
    orchestrator = container.get("orchestrator")
    if orchestrator is None:
        raise HTTPException(503, "No AI model is available to design a page.")
    try:
        spec = await custom_pages.design(orchestrator.ask, body.description)
        return await service.make(spec)
    except custom_pages.PageError as exc:
        raise HTTPException(400, str(exc))


@router.post("/my-pages/{page_id}/change", tags=["pages"])
async def change(page_id: str, body: Change, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _pages().act(page_id, body.part, body.op, body.value)
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\""))
    except custom_pages.PageError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/my-pages/{page_id}", tags=["pages"])
async def delete(page_id: str, user: Dict[str, Any] = Depends(current_user)):
    """The page asks first."""
    try:
        gone = await _pages().delete(page_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\""))
    audit = container.get("audit")
    if audit is not None:
        await audit.record("custom_page.deleted", subject=gone["title"], detail={"id": gone["id"]})
    return gone
