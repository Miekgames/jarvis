"""Video breakdown (3.0, idea 70): the card's paste box, subtitle files and video files from this PC.

A video file is sent from the screen to JARVIS on this PC (raw body, like /voice/transcribe), kept in a temporary
file only while it's heard, then deleted."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()
MOST_FILE = 1_500_000_000
KINDS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac"}


class Words(BaseModel):
    text: str
    url: str = ""
    source: str = "transcript"


def _videos():
    videos = container.get("video_breakdown")
    if videos is None:
        raise HTTPException(503, "Video breakdowns aren't available here.")
    return videos


@router.get("/videos/breakdown", tags=["videos"])
async def state(user: Dict[str, Any] = Depends(current_user)):
    videos = _videos()
    return {"job": videos.job, "hearing": not videos.stt_problem(), "problem": videos.stt_problem()}


@router.post("/videos/breakdown", tags=["videos"])
async def from_words(body: Words, user: Dict[str, Any] = Depends(current_user)):
    if len(body.text) > 400_000:
        raise HTTPException(413, "That's too long (over 400,000 characters).")
    try:
        return await _videos().from_text(body.text, body.url, "subtitles" if body.source == "subtitles" else "transcript")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/videos/breakdown/file", tags=["videos"])
async def from_file(request: Request, user: Dict[str, Any] = Depends(current_user)):
    videos = _videos()
    problem = videos.stt_problem()
    if problem:
        raise HTTPException(409, problem)
    name = Path(request.headers.get("x-filename", "video.mp4")).name[:120]
    if Path(name).suffix.lower() not in KINDS:
        raise HTTPException(400, "Pick a video or sound file (mp4, mkv, mov, webm, mp3, m4a, wav …).")
    handle = tempfile.NamedTemporaryFile(suffix=Path(name).suffix.lower(), delete=False)
    size = 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MOST_FILE:
                raise HTTPException(413, "That file is too big (over 1.5 GB).")
            handle.write(chunk)
        handle.close()
        if not size:
            raise HTTPException(400, "The file was empty.")
        return await videos.from_file(Path(handle.name), name)
    except (HTTPException, ValueError) as exc:
        handle.close()
        Path(handle.name).unlink(missing_ok=True)
        if isinstance(exc, ValueError):
            raise HTTPException(409, str(exc))
        raise


@router.post("/videos/breakdown/stop", tags=["videos"])
async def stop(user: Dict[str, Any] = Depends(current_user)):
    return _videos().stop()
