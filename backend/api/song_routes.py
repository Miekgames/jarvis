"""The song finder's Play button (3.0, idea 69): plays the track Spotify found, on the device that's playing."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class Track(BaseModel):
    uri: str


@router.post("/songs/play", tags=["songs"])
async def play(body: Track, user: Dict[str, Any] = Depends(current_user)):
    if not body.uri.startswith("spotify:track:") or len(body.uri) > 60:
        raise HTTPException(400, "That isn't a Spotify song.")
    spotify = container.get("spotify")
    if spotify is None or not await spotify.connected():
        raise HTTPException(409, "Spotify isn't connected.")
    from ..integrations.spotify import SpotifyError

    try:
        return await spotify.play_uris([body.uri])
    except SpotifyError as exc:
        raise HTTPException(409, str(exc))
