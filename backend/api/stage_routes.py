"""The screen's stage: the results board on it, and the time-of-day mood it moves in."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class Clear(BaseModel):
    id: str = ""


def _mood_setting() -> Any:
    from ..services import mood

    store = container.get("settings_store")
    return store.get_cached(mood.SETTING, mood.DEFAULT) if store is not None else mood.DEFAULT


@router.get("/stage", tags=["stage"])
async def stage(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    """What's on the stage now: the last results board (or none), and the mood."""
    from ..services import mood, show_mode, stage_board

    board, store = stage_board.last(), container.get("settings_store")
    if board and show_mode.is_on(store) and str(board.get("made_at") or "") < str(show_mode.state(store).get("since") or ""):
        board = None                                     # from before: it comes back when they're done showing
    return {"board": board, "mood": mood.describe(_mood_setting())}


@router.get("/mood", tags=["stage"])
async def current_mood(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    """The time-of-day mood by the PC's clock (or the one the owner holds, or none when it's off)."""
    from ..services import mood

    return mood.describe(_mood_setting())


@router.post("/stage/board/clear", tags=["stage"])
async def clear_board(body: Clear, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    """"Clear view": the board leaves the screen (every screen), and the core goes back to the middle."""
    from ..services import stage_board

    return {"ok": stage_board.clear(body.id)}
