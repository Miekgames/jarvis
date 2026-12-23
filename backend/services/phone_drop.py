"""The phone drop (3.0, the owner's list 34 and 35): things going between the PC and the phone.

PC -> phone: "send a screenshot to my phone", "send number 2 to my phone" (after "find ..."), "send budget.xlsx to
my phone". A copy goes on the drop shelf (data/phone_drop), the phone gets a notification if it has them on, and
JARVIS on the phone shows it under "From your PC" with a Download button.

Phone -> PC: the drop card's "Send a file to the PC" (or a photo shared to JARVIS) is saved in the PC's
Downloads\\From your phone folder, and the PC says so.

Only the owner's signed-in devices can reach it (the same sign-in as everything else). Files are sent only from
the folders JARVIS may use; nothing is sent anywhere else. Old things leave the shelf after a week.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("jarvis.phone_drop")

SETTING = "phone_drop_items"
MAX_BYTES = 200_000_000                      # one file at a time, either way
MOST_KEPT = 30
KEEP_DAYS = 7
RECEIVED_NAME = "From your phone"

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_KINDS = {".png": "picture", ".jpg": "picture", ".jpeg": "picture", ".gif": "picture", ".webp": "picture",
          ".heic": "picture", ".mp4": "video", ".mov": "video", ".webm": "video", ".mp3": "audio", ".m4a": "audio",
          ".wav": "audio", ".pdf": "PDF", ".doc": "document", ".docx": "document", ".txt": "text",
          ".xlsx": "spreadsheet", ".xls": "spreadsheet", ".csv": "spreadsheet", ".pptx": "slides", ".zip": "zip"}


def safe_name(name: str) -> str:
    """A file name that's safe to save on Windows: no folders, no odd characters, not too long."""
    name = Path((name or "").replace("\\", "/")).name
    name = _BAD.sub("_", name).strip(" .")
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    if stem.lower() in _WINDOWS_NAMES:
        stem = f"_{stem}"
    stem, extension = stem[:100], extension[:10]
    name = f"{stem}.{extension}" if extension else stem
    return name or "file"


def free_name(folder: Path, name: str) -> Path:
    """`folder/name`, or "name (2).ext" when that's taken."""
    target = folder / name
    if not target.exists():
        return target
    stem, extension = target.stem, target.suffix
    for number in range(2, 1000):
        target = folder / f"{stem} ({number}){extension}"
        if not target.exists():
            return target
    return folder / f"{stem} {uuid.uuid4().hex[:6]}{extension}"


def size_words(size: int) -> str:
    for unit, step in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if size >= step:
            return f"{size / step:.1f} {unit}".replace(".0 ", " ")
    return f"{size} bytes"


def kind_of(name: str) -> str:
    return _KINDS.get(Path(name).suffix.lower(), "file")


class PhoneDrop:
    def __init__(self, services: Dict[str, Any], folder: Optional[Path] = None,
                 received: Optional[Path] = None, shoot=None) -> None:
        self.services = services
        self._folder = folder
        self._received = received
        self._shoot = shoot                    # tests: a pretend screenshot (bytes)
        self._lock = asyncio.Lock()

    # -- where things are kept --------------------------------------------------------------------
    def folder(self) -> Path:
        if self._folder is None:
            settings = self.services.get("settings")
            self._folder = Path(getattr(settings, "DATA_DIR", "data")) / "phone_drop"
        self._folder.mkdir(parents=True, exist_ok=True)
        return self._folder

    def received_folder(self) -> Path:
        folder = self._received or Path.home() / "Downloads" / RECEIVED_NAME
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    async def items(self) -> List[Dict[str, Any]]:
        store = self.services.get("settings_store")
        kept = (await store.get(SETTING, [])) if store is not None else []
        return [item for item in kept if isinstance(item, dict)] if isinstance(kept, list) else []

    async def _keep(self, items: List[Dict[str, Any]]) -> None:
        await self.services["settings_store"].set(SETTING, items, actor="owner")

    def path_of(self, item: Dict[str, Any]) -> Optional[Path]:
        """Where an item's file is: on the shelf (to the phone) or in the received folder (from the phone)."""
        if item.get("to") == "phone":
            path = self.folder() / item["id"] / item["name"]
            return path if path.is_file() else None
        path = Path(item.get("saved", ""))
        return path if item.get("saved") and path.is_file() else None

    async def find(self, item_id: str) -> Optional[Dict[str, Any]]:
        if not re.fullmatch(r"[0-9a-f]{12}", item_id or ""):
            return None
        return next((item for item in await self.items() if item["id"] == item_id), None)

    async def recent(self) -> Dict[str, Any]:
        await self.tidy()
        shown = []
        for item in await self.items():
            here = self.path_of(item) is not None
            shown.append({**{k: item[k] for k in ("id", "name", "size", "kind", "to", "created_at")},
                          "size_words": size_words(int(item.get("size", 0))), "here": here,
                          "where": item.get("where", "")})
        return {"to_phone": [i for i in shown if i["to"] == "phone"][::-1],
                "to_pc": [i for i in shown if i["to"] == "pc"][::-1],
                "received_folder": str(self.received_folder())}

    async def tidy(self, now: Optional[datetime] = None) -> int:
        """Things older than a week leave the shelf (files from the phone stay in the folder they were saved in)."""
        now = now or datetime.now().astimezone()
        def old(item: Dict[str, Any]) -> bool:
            try:
                return now - datetime.fromisoformat(item["created_at"]) > timedelta(days=KEEP_DAYS)
            except (KeyError, ValueError, TypeError):
                return True

        async with self._lock:
            items = await self.items()
            kept = [item for item in items if not old(item)]
            kept = kept[-MOST_KEPT:]                                  # oldest first, so the newest stay
            gone = [item for item in items if item not in kept]
            for item in gone:
                if item.get("to") == "phone" and re.fullmatch(r"[0-9a-f]{12}", item.get("id", "")):
                    shutil.rmtree(self.folder() / item["id"], ignore_errors=True)
            if gone:
                await self._keep(kept)
            return len(gone)

    async def _add(self, item: Dict[str, Any]) -> Dict[str, Any]:
        async with self._lock:
            items = await self.items()
            items.append(item)
            await self._keep(items)
        try:
            from ..core.events import bus

            bus.publish("drop.changed", {"id": item["id"], "to": item["to"]}, source="phone_drop")
        except Exception:
            logger.debug("couldn't tell the screen", exc_info=True)
        return item

    def _new(self, name: str, size: int, to: str, **more) -> Dict[str, Any]:
        return {"id": uuid.uuid4().hex[:12], "name": name, "size": int(size), "kind": kind_of(name), "to": to,
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"), **more}

    # -- PC -> phone ---------------------------------------------------------------------------------
    async def send_file(self, path: str) -> Dict[str, Any]:
        files = self.services.get("files")
        if files is None:
            raise RuntimeError("Files aren't available yet.")
        source = files.resolve(path)                     # only from the folders JARVIS may use
        if not source.is_file():
            raise FileNotFoundError(f"There's no file at {source}.")
        size = source.stat().st_size
        if size > MAX_BYTES:
            raise ValueError(f"{source.name} is {size_words(size)}: too big to send to the phone this way "
                             f"({size_words(MAX_BYTES)} at most).")
        item = self._new(safe_name(source.name), size, "phone", source=str(source))
        target = self.folder() / item["id"]
        target.mkdir(parents=True, exist_ok=True)
        await asyncio.get_event_loop().run_in_executor(None, shutil.copy2, source, target / item["name"])
        await self._add(item)
        item["pushed"] = await self._tell_phone(f"From your PC: {item['name']}", f"{item['kind'].capitalize()}, "
                                                f"{size_words(size)}. Tap to download it.")
        return item

    async def send_screenshot(self) -> Dict[str, Any]:
        stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
        name = f"Screenshot {stamp}.png"
        picture = await asyncio.get_event_loop().run_in_executor(None, self._screenshot)
        item = self._new(name, len(picture), "phone", source="the screen")
        target = self.folder() / item["id"]
        target.mkdir(parents=True, exist_ok=True)
        (target / name).write_bytes(picture)
        await self._add(item)
        item["pushed"] = await self._tell_phone("Screenshot from your PC", "Tap to see it.")
        return item

    def _screenshot(self) -> bytes:
        if self._shoot is not None:
            return self._shoot()
        import io

        from ..remote import desktop

        image = desktop.screenshot(None, 2600)           # every screen, shrunk so a phone can open it quickly
        buffer = io.BytesIO()
        image.save(buffer, "PNG", optimize=True)
        return buffer.getvalue()

    async def _tell_phone(self, title: str, body: str) -> bool:
        push = self.services.get("web_push")
        try:
            if push is None or not await push.devices():
                return False
            sent = await push.send(title, body, url="/?open=drop")
            return bool((sent or {}).get("sent"))
        except Exception:
            logger.info("the phone couldn't be told", exc_info=True)
            return False

    # -- phone -> PC ----------------------------------------------------------------------------------
    async def receive(self, name: str, chunks) -> Dict[str, Any]:
        """A file from the phone, arriving in pieces (an async iterator of bytes), saved in the received folder."""
        name = safe_name(name)
        folder = self.received_folder()
        part = folder / f".{uuid.uuid4().hex[:8]}.part"
        size = 0
        try:
            with open(part, "wb") as out:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError(f"That's more than {size_words(MAX_BYTES)}, so it wasn't kept.")
                    out.write(chunk)
            if size == 0:
                raise ValueError("That file was empty, so it wasn't kept.")
            async with self._lock:
                target = free_name(folder, name)
                part.replace(target)
        finally:
            if part.exists():
                part.unlink()
        item = self._new(target.name, size, "pc", saved=str(target), where=f"Downloads\\{RECEIVED_NAME}")
        await self._add(item)
        notes = self.services.get("notifications")
        if notes is not None:
            try:
                await notes.create(f"📱 From your phone: {target.name}", f"Saved in Downloads\\{RECEIVED_NAME} "
                                   f"({size_words(size)}).", priority="normal", source="phone_drop")
            except Exception:
                logger.debug("couldn't say it arrived", exc_info=True)
        return item

    async def remove(self, item_id: str) -> Dict[str, Any]:
        """Off the shelf. Something sent to the phone is deleted (it's a copy); something from the phone stays
        in the folder it was saved in."""
        async with self._lock:
            items = await self.items()
            item = next((i for i in items if i["id"] == item_id), None)
            if item is None:
                raise LookupError("That isn't on the shelf.")
            await self._keep([i for i in items if i["id"] != item_id])
        if item.get("to") == "phone":
            shutil.rmtree(self.folder() / item["id"], ignore_errors=True)
        return {"removed": item["name"], "kept_on_pc": item.get("to") == "pc"}
