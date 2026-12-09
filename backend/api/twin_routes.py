"""The You page (2.0 stage 10): what JARVIS has learned about you, and the quiet cards."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


def _twin():
    twin = container.get("twin")
    if twin is None:
        raise HTTPException(status_code=503, detail="The You page isn't running.")
    return twin


async def _call(coroutine):
    try:
        return await coroutine
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'\""))
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class Correction(BaseModel):
    text: str = ""


class TwinSettings(BaseModel):
    learning: Optional[Dict[str, bool]] = None
    cards: Optional[bool] = None


class CardAnswer(BaseModel):
    answer: str


class QuestionAnswer(BaseModel):
    yes: bool


@router.get("/twin", tags=["twin"])
async def profile(user: Dict[str, Any] = Depends(current_user)):
    return await _twin().profile()


@router.post("/twin/refresh", tags=["twin"])
async def refresh(user: Dict[str, Any] = Depends(current_user)):
    result = await _twin().refresh()
    return {**result, "profile": await _twin().profile()}


@router.put("/twin/settings", tags=["twin"])
async def configure(payload: TwinSettings, user: Dict[str, Any] = Depends(current_user)):
    return await _call(_twin().configure(learning=payload.learning, cards=payload.cards))


@router.patch("/twin/items/{item_id}", tags=["twin"])
async def correct(item_id: str, payload: Correction, user: Dict[str, Any] = Depends(current_user)):
    return await _call(_twin().correct(item_id, payload.text))


@router.delete("/twin/items/{item_id}", tags=["twin"])
async def delete(item_id: str, user: Dict[str, Any] = Depends(current_user)):
    return await _call(_twin().delete(item_id))


@router.post("/twin/items/{item_id}/unmute", tags=["twin"])
async def unmute(item_id: str, user: Dict[str, Any] = Depends(current_user)):
    return await _call(_twin().unmute(item_id))


@router.post("/twin/relearn", tags=["twin"])
async def relearn(user: Dict[str, Any] = Depends(current_user)):
    return {"allowed": await _twin().relearn()}


@router.get("/twin/cards", tags=["twin"])
async def cards(user: Dict[str, Any] = Depends(current_user)):
    return await _twin().cards()


@router.post("/twin/cards/{item_id}", tags=["twin"])
async def answer_card(item_id: str, payload: CardAnswer, user: Dict[str, Any] = Depends(current_user)):
    return await _call(_twin().answer_card(item_id, payload.answer))


@router.post("/twin/questions/{item_id}", tags=["twin"])
async def answer_question(item_id: str, payload: QuestionAnswer, user: Dict[str, Any] = Depends(current_user)):
    return await _call(_twin().answer_question(item_id, payload.yes))


@router.post("/twin/rules/{item_id}/undo", tags=["twin"])
async def undo(item_id: str, user: Dict[str, Any] = Depends(current_user)):
    return await _call(_twin().undo(item_id))
