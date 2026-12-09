"""Words the owner says that a speech model has never heard (2.0).

Whisper writes down what it expects to hear. "Open my Pixelquill project" can come
back as "pixel quill" -- unless the model is told, in its prompt, that Pixelquill is
a word here. This gathers the owner's own names -- their projects, checklists,
countdowns and pages -- every half hour and hands them to the speech service as that hint.
A hint, not a filter: anything can still be heard. Nothing leaves the PC.
"""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List

logger = logging.getLogger("jarvis.voice.vocabulary")

REFRESH_SECONDS = 30 * 60
MAX_WORDS = 40
MAX_CHARS = 500
_COMMON = {"app", "apps", "project", "projects", "test", "new", "my", "the", "list", "game", "site",
           "website", "untitled", "folder", "copy", "tmp", "temp", "src", "build", "dist"}


def spoken(name: str) -> str:
    """A folder or list name as it's said: "habit-tracker_v2" -> "habit tracker v2"."""
    name = re.sub(r"[_\-.]+", " ", str(name or ""))
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)          # camelCase -> camel Case
    return " ".join(name.split())[:40]


def pick(names: Iterable[str]) -> List[str]:
    """Distinct, worth hinting (not "app" or "test"), in order, up to MAX_WORDS and MAX_CHARS."""
    out: List[str] = []
    seen = set()
    total = 0
    for raw in names:
        name = spoken(raw)
        key = name.lower()
        if len(name) < 3 or key in seen or key in _COMMON or name.isdigit():
            continue
        if total + len(name) + 2 > MAX_CHARS:
            break
        seen.add(key)
        out.append(name)
        total += len(name) + 2
        if len(out) >= MAX_WORDS:
            break
    return out


async def gather(services: Dict[str, Any], context: Any = None) -> List[str]:
    names: List[str] = []
    if context is not None:
        try:
            from ..ai.tools.dev_tools import known_projects

            names += [Path(p["folder"]).name for p in await known_projects(context)]
        except Exception:
            logger.debug("no project names for the vocabulary", exc_info=True)
    for key, method, field in (("checklists", "all", "title"), ("countdowns", "list", "title"),
                                ("custom_pages", "all", "title")):
        service = services.get(key)
        if service is None:
            continue
        try:
            names += [item.get(field) or "" for item in await getattr(service, method)()]
        except Exception:
            logger.debug("no %s for the vocabulary", key, exc_info=True)
    return pick(names)


class Vocabulary:
    def __init__(self, services: Dict[str, Any], context: Any = None) -> None:
        self.services = services
        self.context = context
        self.words: List[str] = []
        self._task: "asyncio.Task | None" = None

    async def refresh(self) -> List[str]:
        self.words = await gather(self.services, self.context)
        voice = self.services.get("voice")
        if voice is not None:
            voice.extra_words = list(self.words)
        return self.words

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="voice-vocabulary")

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(20)
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("vocabulary refresh failed", exc_info=True)
            await asyncio.sleep(REFRESH_SECONDS)
