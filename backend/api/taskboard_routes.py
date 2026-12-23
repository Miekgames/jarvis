"""The task board (3.0, idea 63): services/task_board.py."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from ..container import container
from ..services import task_board
from .deps import current_user

router = APIRouter()


@router.get("/taskboard", tags=["taskboard"])
async def taskboard(user: Dict[str, Any] = Depends(current_user)):
    return await task_board.board(container.services)
