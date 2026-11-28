"""Photos between the owner and JARVIS.

The owner sends one (the camera button in the app, a paste, or a picture in
a Discord DM) and asks about it; the local vision model looks at it. JARVIS
sends one -- a screenshot, a picture it found, what its own browser shows --
and it appears under the reply, or as an attachment on Discord.

A photo is always referred to by an id JARVIS gave it, for a file JARVIS
itself registered: a reply can't point the screen at some other file on the
PC, and the address for a photo only works for the signed-in owner.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.util import new_id, now_iso, truncate

UPLOAD_LIMIT = 15_000_000
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def image_kind(data: bytes) -> Optional[str]:
    """The picture's real type from its first bytes (not what its name claims)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:2] == b"BM":
        return ".bmp"
    return None


class PhotoShelf:
    def __init__(self, db, data_dir):
        self.db = db
        self.folder = Path(data_dir) / "photos"

    async def add(self, path: Path, caption: str = "", source: str = "", conversation_id: str = "") -> Dict[str, Any]:
        path = Path(path)
        if not path.is_file() or path.suffix.lower() not in IMAGE_TYPES:
            raise ValueError("That isn't a picture JARVIS can show.")
        photo_id = new_id("pho")
        await self.db.execute(
            "INSERT INTO photos (id, path, caption, source, conversation_id, created_at) VALUES (?,?,?,?,?,?)",
            (photo_id, str(path), truncate(caption, 200), source, conversation_id or "", now_iso()))
        return {"id": photo_id, "caption": truncate(caption, 200)}

    async def save_upload(self, data: bytes, filename: str = "", source: str = "upload",
                          conversation_id: str = "") -> Dict[str, Any]:
        if not data:
            raise ValueError("No picture arrived.")
        if len(data) > UPLOAD_LIMIT:
            raise ValueError("That picture is too big (15 MB at most).")
        kind = image_kind(data)
        if kind is None:
            raise ValueError("That doesn't look like a picture (PNG, JPEG, WebP, GIF or BMP).")
        self.folder.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^\w-]+", "-", Path(filename or "photo").stem)[:40].strip("-") or "photo"
        target = self.folder / f"{new_id('in')}-{stem}{kind}"
        target.write_bytes(data)
        return {**await self.add(target, Path(filename or "").name, source, conversation_id), "path": str(target)}

    async def keep_copy(self, path: Path, caption: str = "", source: str = "", conversation_id: str = "") -> Dict[str, Any]:
        """For pictures that are about to be deleted or overwritten (a screenshot)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.folder / f"{new_id('out')}{Path(path).suffix.lower() or '.png'}"
        shutil.copyfile(path, target)
        return await self.add(target, caption, source, conversation_id)

    async def get(self, photo_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM photos WHERE id = ?", (photo_id,))
        return dict(row) if row else {}

    async def path_of(self, photo_id: str) -> Optional[Path]:
        row = await self.get(photo_id)
        if not row:
            return None
        path = Path(row["path"])
        return path if path.is_file() else None

    async def latest_from_owner(self, conversation_id: str, minutes: int = 30) -> Optional[Dict[str, Any]]:
        from datetime import timedelta

        from ..core.util import utcnow

        since = (utcnow() - timedelta(minutes=minutes)).isoformat()
        row = await self.db.fetch_one(
            "SELECT * FROM photos WHERE conversation_id = ? AND source IN ('upload', 'discord') AND created_at >= ? "
            "ORDER BY created_at DESC LIMIT 1", (conversation_id, since))
        return dict(row) if row else None

    async def paths(self, photos: List[Dict[str, Any]]) -> List[Path]:
        out = []
        for photo in photos or []:
            path = await self.path_of(photo.get("id", ""))
            if path is not None:
                out.append(path)
        return out
