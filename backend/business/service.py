"""The image maker: one service holding the pictures JARVIS has made.

2.2: the wallpaper-pack maker is gone (packs, zips, a price, a readme and a
licence -- a shop's worth of packaging). What it was built on stays: original
abstract images from a palette and a style, made on this PC in a second or
two, saved as plain PNGs in `data/images/`.

Everything here is local. Making an image writes into that folder and nothing
else; this package reaches no network at all, which a test enforces, and that
is what makes it safe to drive by voice or from a phone.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import palettes
from .wallpapers import RESOLUTIONS, STYLE_DESCRIPTIONS, STYLES, Spec, render_spec

logger = logging.getLogger("jarvis.business")

# Rendering is CPU work, so one batch at a time. Made on first use: on Python 3.9 a lock made at import time needs an
# event loop right then, and importing this module outside one (a plain test) failed.
_MAKE_LOCK: "asyncio.Lock | None" = None


def _make_lock() -> asyncio.Lock:
    global _MAKE_LOCK
    if _MAKE_LOCK is None:
        _MAKE_LOCK = asyncio.Lock()
    return _MAKE_LOCK

MAX_IMAGES = 6
DEFAULT_SIZE = "desktop-1080p"
DEFAULT_PALETTE = "nebula"
# Said sizes -> the renderer's names.
SIZES = {
    "4k": "desktop-4k", "1440p": "desktop-1440p", "1080p": "desktop-1080p",
    "ultrawide": "ultrawide", "ultra wide": "ultrawide",
    "android": "phone-android", "iphone": "phone", "phone": "phone",
    "ipad": "tablet", "tablet": "tablet",
    "desktop": "desktop-1080p", "computer": "desktop-1080p", "pc": "desktop-1080p",
    "monitor": "desktop-1080p", "laptop": "desktop-1080p",
}
# What people say -> a palette. First match wins, so the specific words come first.
_PALETTE_WORDS: Tuple[Tuple[str, str], ...] = (
    (r"black and white|monochrome|grey ?scale|gray ?scale", "monochrome"),
    (r"storm|thunder", "storm-front"),
    (r"rain|grey|gray|slate", "slate-rain"),
    (r"sunset|autumn|fall|copper|bronze", "copper-dusk"),
    (r"fire|flame|lava|ember|red|orange|warm", "ember"),
    (r"forest|jungle|green|leaf|leaves|trees?", "deep-forest"),
    (r"space|galaxy|nebula|stars?|cosmic|purple|violet", "nebula"),
    (r"tide|lagoon|teal|turquoise|reef", "tidepool"),
    (r"ocean|sea|harbou?r|night|midnight|blue|water|calm", "midnight-harbour"),
    (r"ice|icy|snow|winter|arctic|frost|cold", "arctic"),
    (r"desert|beach|sand|dune|beige|cream", "sand"),
    (r"pink|rose|flowers?|blossom|bloom|pastel", "bloom"),
)
_STYLE_WORDS: Tuple[Tuple[str, str], ...] = (
    (r"aurora|northern lights", "aurora"),
    (r"contour|topograph|map|lines", "topographic"),
    (r"flow|swirl|trails?|streams?|particles?", "flow"),
    (r"mountains?|hills?|landscape|horizons?|dunes?|layers?", "dunes"),
    (r"gradient|blend|soft|mesh|smooth", "mesh"),
)


def styles_for(palette: palettes.Palette) -> tuple:
    """Which styles suit a palette. Flow and aurora add light to a dark ground,
    so on a light palette they wash out into a pale smear."""
    if palette.dark:
        return ("mesh", "aurora", "flow", "topographic", "dunes")
    return ("mesh", "topographic", "dunes")


def size_name(said: Optional[str]) -> str:
    """'phone', 'desktop-4k', '4K' -> a size the renderer knows."""
    key = " ".join((said or "").lower().split())
    if not key:
        return DEFAULT_SIZE
    if key in RESOLUTIONS:
        return key
    for word, name in SIZES.items():
        if re.search(rf"\b{re.escape(word)}\b", key):
            return name
    raise KeyError(f"No size called {said!r}. Try: desktop, 4K, ultrawide, phone or tablet.")


def guess(text: str) -> Dict[str, Optional[str]]:
    """A palette, a style and a size from how someone asked: "a blue aurora for my phone"."""
    said = " ".join((text or "").lower().replace("-", " ").split())
    found: Dict[str, Optional[str]] = {"palette": None, "style": None, "size": None}
    for palette in palettes.PALETTES:
        if palette.name.lower() in said or palette.slug in said:
            found["palette"] = palette.slug
            break
    if found["palette"] is None:
        for pattern, slug in _PALETTE_WORDS:
            if re.search(rf"\b(?:{pattern})\b", said):
                found["palette"] = slug
                break
    for pattern, style in _STYLE_WORDS:
        if re.search(rf"\b(?:{pattern})", said):
            found["style"] = style
            break
    for word, name in SIZES.items():
        if re.search(rf"\b{re.escape(word)}\b", said):
            found["size"] = name
            break
    return found


class BusinessService:
    """Making images. Never publishing. (The name is from the old workshop.)"""

    def __init__(self, settings, activity=None, audit=None):
        self.settings = settings
        self.activity = activity
        self.audit = audit
        self.root = Path(settings.DATA_DIR) / "images"

    # -- discovery ---------------------------------------------------------
    def catalogue(self) -> Dict[str, Any]:
        """What can be made, for the model and the interface alike."""
        return {
            "styles": {name: STYLE_DESCRIPTIONS.get(name, name) for name in sorted(STYLES)},
            "palettes": [
                {"slug": p.slug, "name": p.name, "mood": p.mood, "dark": p.dark, "colors": list(p.colors)}
                for p in palettes.PALETTES
            ],
            "sizes": {name: list(size) for name, size in RESOLUTIONS.items()},
            "root": str(self.root),
        }

    def images(self, limit: int = 60) -> List[Dict[str, Any]]:
        """Images made so far, newest first."""
        if not self.root.exists():
            return []
        found = []
        for path in self.root.glob("*.png"):
            try:
                stat = path.stat()
            except OSError:
                continue
            found.append((stat.st_mtime, path.name, path, stat.st_size))
        found.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [_describe_file(path, mtime, size) for mtime, _, path, size in found[:limit]]

    def path_of(self, name: str) -> Optional[Path]:
        """The file for an image's name -- only ever inside the images folder."""
        clean = Path(name or "").name
        if not clean.endswith(".png") or clean != name:
            return None
        path = self.root / clean
        return path if path.is_file() else None

    # -- making ------------------------------------------------------------
    async def make(self, palette: Optional[str] = None, style: Optional[str] = None, count: int = 1,
                   size: Optional[str] = None, seed: Optional[int] = None) -> Dict[str, Any]:
        """Render `count` images (1-6) and save them. Returns what was made, and what was picked."""
        picked: List[str] = []
        if not palette:
            palette = DEFAULT_PALETTE
            picked.append("palette")
        chosen = palettes.get(palette)
        if style and style not in STYLES:
            raise KeyError(f"No style called {style!r}. Available: {', '.join(sorted(STYLES))}")
        if not size:
            picked.append("size")
        sized = size_name(size)
        width, height = RESOLUTIONS[sized]
        wanted = max(1, min(int(count or 1), MAX_IMAGES))
        start = seed if seed is not None else _seed_now()
        mix = (style,) if style else styles_for(chosen)
        specs = [Spec(style=mix[i % len(mix)], palette=chosen.slug, seed=(start + i * 7919) % 1_000_000,
                      width=width, height=height) for i in range(wanted)]

        async with _make_lock():
            self.root.mkdir(parents=True, exist_ok=True)
            paths = await asyncio.to_thread(self._render_all, specs)

        made = []
        for path in paths:
            stat = path.stat()
            made.append(_describe_file(path, stat.st_mtime, stat.st_size))
        await self._record(f"made {len(made)} {chosen.name} image(s) ({sized})")
        return {"images": made, "palette": chosen.name, "size": sized, "picked": picked,
                "styles": sorted({s.style for s in specs}), "folder": str(self.root)}

    def _render_all(self, specs: List[Spec]) -> List[Path]:
        paths = []
        for spec in specs:
            path = self.root / spec.filename()
            render_spec(spec).save(path, format="PNG")
            paths.append(path)
        return paths

    # -- internals ---------------------------------------------------------
    async def _record(self, message: str) -> None:
        if self.activity is not None:
            try:
                await self.activity.record(message, source="images", level="info")
            except Exception:
                logger.debug("activity log failed", exc_info=True)
        if self.audit is not None:
            try:
                await self.audit.record("images.make", subject=message)
            except Exception:
                logger.debug("audit failed", exc_info=True)


def describe_name(name: str) -> str:
    """'midnight-harbour-aurora-004211-1920x1080.png' -> 'Midnight Harbour aurora'."""
    return _describe_file(Path(name), 0, 0)["title"]


def _describe_file(path: Path, mtime: float, size: int) -> Dict[str, Any]:
    """Filenames are "<palette>-<style>-<seed>-<width>x<height>.png" (the palette may have hyphens)."""
    parts = path.stem.split("-")
    palette, style, dims = path.stem, "", ""
    for index, part in enumerate(parts):
        if part.isdigit() and index >= 2:
            palette, style = "-".join(parts[:index - 1]), parts[index - 1]
            dims = parts[index + 1] if index + 1 < len(parts) else ""
            break
    return {
        "name": path.name,
        "title": f"{palette.replace('-', ' ').title()} {style}".strip(),
        "palette": palette,
        "style": style,
        "size": dims,
        "kilobytes": round(size / 1024),
        "made_at": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(),
        "path": str(path),
    }


def _seed_now() -> int:
    """A seed that varies but stays small enough to read aloud."""
    return int(datetime.now(timezone.utc).strftime("%j%H%M%S")) % 1_000_000
