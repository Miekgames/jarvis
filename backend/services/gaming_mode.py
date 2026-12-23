"""Gaming mode gives the graphics card to the game (3.0).

JARVIS's local AI normally stays loaded on the graphics card (several GB) so that replies start at once. In gaming
mode that memory is the game's:

  * when gaming mode starts (said, chosen, or switched on by itself when a game starts), every local model is let go;
  * a question asked during the game loads the model for that answer only, and it goes again two minutes later;
  * when gaming mode ends, the chat model is loaded again, as before.

The rest of gaming mode is the mode's own settings (services/modes.py: only important alerts, a lighter screen), and
screen watching and the picture index already pause while a game is running. Switched off with Settings > Gaming >
"Free the graphics card" (gaming.free_gpu).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from ..core.events import bus

logger = logging.getLogger("jarvis.gaming_mode")


def line(result: Dict[str, Any]) -> str:
    """What JARVIS says about the graphics card when gaming mode starts."""
    if not result.get("freed"):
        why = result.get("why") or ""
        return f"The local AI stays on the graphics card ({why})." if why else ""
    if result.get("let_go"):
        return (f"The local AI let go of {result.get('freed_gb') or 0:g} GB of graphics memory for the game. "
                "Ask me something and it loads again for that answer, which takes a few seconds, then lets go "
                "two minutes later.")
    return ("The graphics card is the game's: no local AI model is loaded now, and one that answers during the "
            "game lets go two minutes later.")


class GamingMode:
    def __init__(self, services: Dict[str, Any]):
        self.services = services
        self._lock = asyncio.Lock()
        self.last: Dict[str, Any] = {}

    def _provider(self):
        orchestrator = self.services.get("orchestrator")
        return (getattr(orchestrator, "providers", None) or {}).get("ollama")

    async def _wanted(self) -> bool:
        store = self.services.get("settings_store")
        if store is None:
            return True
        return ((await store.get("gaming", {})) or {}).get("free_gpu", True) is not False

    @property
    def on(self) -> bool:
        return bool(getattr(self._provider(), "stepped_aside", False))

    def status(self) -> Dict[str, Any]:
        return {"graphics_card_freed": self.on, **({k: v for k, v in self.last.items() if k != "freed"})}

    async def begin(self) -> Dict[str, Any]:
        """Let go of the graphics card. Safe to call twice: the second call returns what the first did."""
        async with self._lock:
            provider = self._provider()
            if provider is None or not hasattr(provider, "step_aside"):
                self.last = {"freed": False, "why": "no local AI is running on this PC"}
                return self.last
            if getattr(provider, "stepped_aside", False):
                return self.last or {"freed": True, "let_go": [], "freed_gb": 0.0}
            if not await self._wanted():
                self.last = {"freed": False, "why": "Free the graphics card is off in Settings, Gaming"}
                return self.last
            result = await provider.step_aside()
            self.last = {"freed": True, **result}
        logger.info("gaming mode: let go of %s (%.1f GB)", ", ".join(self.last.get("let_go") or []) or "nothing",
                    self.last.get("freed_gb") or 0)
        activity = self.services.get("activity")
        if activity is not None:
            try:
                await activity.record(f"Gaming mode: the local AI let go of the graphics card "
                                      f"({self.last.get('freed_gb') or 0:g} GB).", source="gaming")
            except Exception:
                pass
        bus.publish("gaming_mode.changed", {"on": True, "freed_gb": self.last.get("freed_gb") or 0},
                    source="gaming_mode")
        return self.last

    async def end(self) -> bool:
        """Gaming mode is over: the chat model loads again. False if it was never let go."""
        async with self._lock:
            provider = self._provider()
            if provider is None or not getattr(provider, "stepped_aside", False):
                return False
            provider.step_back_in()
            self.last = {}
        logger.info("gaming mode over: the chat model loads again")
        bus.publish("gaming_mode.changed", {"on": False}, source="gaming_mode")
        return True

    async def on_mode(self, event) -> None:
        data = getattr(event, "data", None) or {}
        if data.get("mode") == "gaming":
            await self.begin()
        elif data.get("previous") == "gaming":
            await self.end()
