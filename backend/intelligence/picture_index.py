"""Finding pictures by what they look like.

"Find the screenshot with the blue error box", "the photo of my dog on the
beach", "that picture of a receipt from Walmart". Each picture in the
owner's picture folders is described once by the local vision model -- what
it shows, and any words in it -- plus its main colours, and the
descriptions are searched.

Honest about cost: describing a picture takes the local model a few seconds,
so the first pass over a big Pictures folder runs in the background for a
long while. It only starts when the owner asks ("index my pictures"), goes
one picture at a time, pauses during games, and picks up where it left off.
Nothing leaves the PC; nothing is written into the picture folders.
"""
from __future__ import annotations

import asyncio
import colorsys
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core.events import bus
from ..core.util import now_iso, truncate

logger = logging.getLogger("jarvis.pictures")

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
MIN_BYTES = 8_000
MAX_BYTES = 40_000_000
PROMPT = ("Describe this picture in one or two plain sentences: what it shows, the setting, the main "
          "colours, and what kind of picture it is (photo, screenshot of an app or website, document, "
          "receipt, meme, drawing...). Then on a new line write TEXT: followed by the main words "
          "visible in it, or TEXT: none.")
_STOP = {"the", "a", "an", "of", "with", "and", "or", "in", "on", "at", "to", "my", "me", "find", "show",
         "picture", "pictures", "photo", "photos", "image", "images", "pic", "that", "this", "where",
         "there", "is", "was", "some", "from", "for", "it", "i", "one", "which", "has", "had", "looks",
         "like", "look", "about", "any"}
_SYNONYMS = {"screenshot": {"screenshot", "screen", "window", "app", "website"},
             "photo": {"photo", "photograph"}, "dog": {"dog", "puppy"}, "cat": {"cat", "kitten"},
             "car": {"car", "vehicle"}, "receipt": {"receipt", "invoice", "bill"},
             "error": {"error", "warning", "failed", "exception"}}


def default_folders() -> List[Path]:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    candidates = [home / "Pictures", home / "Desktop", home / "Downloads", home / "Videos" / "Captures",
                  home / "OneDrive" / "Pictures", home / "OneDrive" / "Desktop"]
    return [p for p in candidates if p.is_dir()]


def colour_names(rgb_counts: Iterable[Tuple[int, Tuple[int, int, int]]]) -> List[str]:
    """The main colours of a picture as words, from (count, (r, g, b)) pairs."""
    totals: Dict[str, int] = {}
    for count, (r, g, b) in rgb_counts:
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if l < 0.13:
            name = "black"
        elif l > 0.9:
            name = "white"
        elif s < 0.15:
            name = "grey"
        else:
            hue = h * 360
            if hue < 15 or hue >= 345:
                name = "red"
            elif hue < 40:
                name = "orange" if l > 0.35 else "brown"
            elif hue < 70:
                name = "yellow"
            elif hue < 165:
                name = "green"
            elif hue < 200:
                name = "teal"
            elif hue < 255:
                name = "blue"
            elif hue < 290:
                name = "purple"
            else:
                name = "pink"
        totals[name] = totals.get(name, 0) + count
    whole = sum(totals.values()) or 1
    return [name for name, count in sorted(totals.items(), key=lambda kv: -kv[1]) if count / whole >= 0.08][:4]


def picture_colours(path: Path) -> Tuple[List[str], int, int]:
    from PIL import Image

    with Image.open(path) as image:
        width, height = image.size
        small = image.convert("RGB").resize((48, 48))
        counts = small.getcolors(48 * 48) or []
    return colour_names(counts), width, height


def split_answer(answer: str) -> Tuple[str, str]:
    """The model's description, and the TEXT: line apart from it."""
    caption, text = answer.strip(), ""
    m = re.search(r"(?im)^\s*\**TEXT\**\s*:\s*(.*)$", answer)
    if m:
        caption = answer[:m.start()].strip()
        text = m.group(1).strip()
        if text.lower().strip(".") in ("none", "no text", "n/a"):
            text = ""
    return " ".join(caption.split()), text


def words_of(query: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9']+", (query or "").lower()) if w not in _STOP and len(w) > 1]


def score(row: Dict[str, Any], words: List[str]) -> float:
    caption = (row.get("caption") or "").lower()
    text = (row.get("text") or "").lower()
    name = Path(row.get("path") or "").name.lower()
    folder = (row.get("folder") or "").lower()
    colours = (row.get("colours") or "").lower()
    total = 0.0
    for word in words:
        options = _SYNONYMS.get(word, {word})
        stem = word[:-1] if word.endswith("s") and len(word) > 3 else word
        options = options | {stem}
        if any(re.search(rf"\b{re.escape(o)}", caption) for o in options):
            total += 2.0
        if any(re.search(rf"\b{re.escape(o)}", text) for o in options):
            total += 2.0
        if any(o in name for o in options):
            total += 1.0
        if word in colours.split(","):
            total += 1.5
        if word.startswith("screenshot") and ("screenshot" in folder or "capture" in folder):
            total += 1.5
    return total


class PictureIndex:
    def __init__(self, db, settings_store, activity, vision=None, gaming=None):
        self.db = db
        self.settings_store = settings_store
        self.activity = activity
        self.vision = vision
        self.gaming = gaming
        self._task: Optional[asyncio.Task] = None
        self.progress: Dict[str, Any] = {"done": 0, "todo": 0, "current": "", "started": None}

    async def folders(self) -> List[Path]:
        config = await self.settings_store.get("picture_index", {}) or {}
        chosen = [Path(f) for f in config.get("folders") or [] if Path(f).is_dir()]
        return chosen or default_folders()

    async def add_folder(self, folder: str) -> List[str]:
        path = Path(folder).expanduser()
        if not path.is_dir():
            raise ValueError(f"There's no folder {folder}.")
        config = dict(await self.settings_store.get("picture_index", {}) or {})
        folders = [str(p) for p in await self.folders()]
        if str(path) not in folders:
            folders.append(str(path))
        config["folders"] = folders
        await self.settings_store.set("picture_index", config)
        return folders

    def _scan(self, folders: List[Path]) -> List[Tuple[Path, float, int]]:
        found = []
        for folder in folders:
            for root, dirs, files in os.walk(folder):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in
                           ("node_modules", "cache", "thumbnails", "$recycle.bin")]
                for name in files:
                    path = Path(root) / name
                    if path.suffix.lower() not in EXTENSIONS:
                        continue
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    if MIN_BYTES <= stat.st_size <= MAX_BYTES:
                        found.append((path, stat.st_mtime, stat.st_size))
        found.sort(key=lambda f: -f[1])                    # newest first: most likely wanted
        return found

    async def pending(self) -> List[Tuple[Path, float, int]]:
        folders = await self.folders()
        files = await asyncio.get_event_loop().run_in_executor(None, self._scan, folders)
        known = {r["path"]: r["mtime"] for r in await self.db.fetch_all("SELECT path, mtime FROM image_index")}
        return [f for f in files if abs(known.get(str(f[0]), -1) - f[1]) > 1]

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> Dict[str, Any]:
        if self.vision is None:
            raise RuntimeError("Looking at pictures needs the vision service.")
        available = await self.vision._local_choice()
        if not available:
            raise RuntimeError("No local vision model is installed. Run `ollama pull gemma3` first.")
        config = dict(await self.settings_store.get("picture_index", {}) or {})
        config["on"] = True
        await self.settings_store.set("picture_index", config)
        if not self.running:
            self._task = asyncio.create_task(self._work(), name="picture-index")
        todo = len(await self.pending())
        return {"todo": todo, "folders": [str(f) for f in await self.folders()], "model": available["model"]}

    async def stop(self) -> None:
        """The owner said stop: off until asked again."""
        config = dict(await self.settings_store.get("picture_index", {}) or {})
        config["on"] = False
        await self.settings_store.set("picture_index", config)
        await self.halt()

    async def halt(self) -> None:
        """JARVIS shutting down: stop for now, carry on at the next start."""
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def boot(self) -> None:
        if (await self.settings_store.get("picture_index", {}) or {}).get("on"):
            try:
                await self.start()
            except Exception:
                logger.debug("picture index not resumed", exc_info=True)

    async def _work(self) -> None:
        while True:
            todo = await self.pending()
            self.progress.update(todo=len(todo), started=self.progress.get("started") or now_iso())
            if not todo:
                if self.progress["current"]:
                    await self._release_model()          # done for now: give the card back
                self.progress["current"] = ""
                await asyncio.sleep(600)                 # look again for new pictures later
                continue
            for path, mtime, size in todo:
                while (self.gaming is not None and await _playing(self.gaming)) or self._chatting():
                    await asyncio.sleep(30)
                self.progress["current"] = str(path)
                await self.index_one(path, mtime, size)
                self.progress["done"] = self.progress.get("done", 0) + 1
                self.progress["todo"] = max(0, self.progress["todo"] - 1)
                if self.progress["done"] % 25 == 0:
                    bus.publish("pictures.progress", dict(self.progress), source="pictures")
                await asyncio.sleep(0.5)

    def _chatting(self) -> bool:
        """A conversation in the last three minutes: the graphics card is the chat model's."""
        orchestrator = getattr(self.vision, "orchestrator", None)
        return orchestrator is not None and time.monotonic() - getattr(orchestrator, "last_chat_at", 0.0) < 180

    async def _release_model(self) -> None:
        """Unload the vision model: it would otherwise sit on the graphics card
        next to the chat model until Ollama's keep-alive ran out."""
        try:
            local = await self.vision._local_choice()
            if local and hasattr(local["provider"], "unload"):
                await local["provider"].unload(local["model"])
        except Exception:
            logger.debug("vision model not unloaded", exc_info=True)

    async def index_one(self, path: Path, mtime: float, size: int) -> Dict[str, Any]:
        row = {"path": str(path), "folder": str(path.parent), "mtime": mtime, "size": size, "width": 0,
               "height": 0, "caption": "", "text": "", "colours": "", "indexed_at": now_iso(), "error": ""}
        try:
            colours, width, height = await asyncio.get_event_loop().run_in_executor(None, picture_colours, path)
            row.update(colours=",".join(colours), width=width, height=height)
            if min(width, height) >= 64:
                started = time.monotonic()
                answer = await self.vision.describe_locally(PROMPT, path=path, max_edge=896, max_tokens=220)
                row["caption"], row["text"] = split_answer(answer)
                row["caption"], row["text"] = truncate(row["caption"], 700), truncate(row["text"], 700)
                logger.debug("described %s in %.1fs", path.name, time.monotonic() - started)
        except Exception as exc:
            row["error"] = truncate(str(exc), 200)
        await self.db.execute(
            "INSERT OR REPLACE INTO image_index (path, folder, mtime, size, width, height, caption, text, "
            "colours, indexed_at, error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            tuple(row[k] for k in ("path", "folder", "mtime", "size", "width", "height", "caption", "text",
                                   "colours", "indexed_at", "error")))
        return row

    async def search(self, description: str, limit: int = 8) -> List[Dict[str, Any]]:
        words = words_of(description)
        if not words:
            return []
        rows = [dict(r) for r in await self.db.fetch_all(
            "SELECT * FROM image_index WHERE caption != '' OR text != ''")]
        scored = [(score(r, words), r) for r in rows]
        scored = [(s, r) for s, r in scored if s >= max(2.0, len(words) * 0.9)]
        scored.sort(key=lambda sr: (-sr[0], -sr[1]["mtime"]))
        return [{**r, "score": round(s, 1)} for s, r in scored[:limit] if Path(r["path"]).exists()]

    async def status(self) -> Dict[str, Any]:
        done = await self.db.fetch_value("SELECT COUNT(*) FROM image_index WHERE caption != ''", default=0)
        return {"running": self.running, "described": int(done or 0), **self.progress,
                "folders": [str(f) for f in await self.folders()]}


async def _playing(gaming) -> bool:
    try:
        return bool(await gaming.current())
    except Exception:
        return False
