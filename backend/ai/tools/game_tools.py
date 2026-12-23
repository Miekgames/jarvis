"""Game launcher (3.0, the owner's list 46): "play Elden Ring", "launch Rocket League", "what games do I have?".
services/game_library.py reads what Steam and the Epic Games Launcher have installed and starts a game through them."""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_PLAY = re.compile(r"(?P<verb>play|launch|start|open|run|fire\s+up|boot\s+up|load\s+up)\s+(?:up\s+)?(?:the\s+game\s+|my\s+)?"
                   r"(?P<game>.{2,60}?)(?:\s+(?:on\s+(?:steam|epic)|for\s+me|please|now))?", re.I)
_LIST = re.compile(r"(?:what|which)\s+games\s+(?:do\s+i\s+have|have\s+i\s+got|are\s+(?:installed|on\s+(?:here|my\s+pc|this\s+pc)))"
                   r"|(?:list|show)\s+(?:me\s+)?(?:all\s+)?my\s+games|my\s+games\s+list|what\s+can\s+i\s+play", re.I)


def _clean(message: str) -> str:
    said = " ".join((message or "").strip().replace("’", "'").split()).rstrip("?!.")
    return re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you|let's|lets|i\s+want\s+to)\s+", "", said,
                  flags=re.I)


def might_be_games(message: str) -> bool:
    said = _clean(message)
    return bool(_LIST.fullmatch(said) or _PLAY.fullmatch(said))


def games_said(message: str, library) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Claimed at once only when an installed game is clearly the one meant: "play some jazz" is never a game."""
    said = _clean(message)
    if _LIST.fullmatch(said):
        return "list_games", {}
    found = _PLAY.fullmatch(said)
    if found is None or library is None:
        return None
    from ...services.game_library import best, norm

    game = best(found.group("game"), library.cached())
    if game is None:
        return None
    if found.group("verb").lower() == "play":
        # "play" is music too: only the game's own name, near enough ("play counter strike" for Counter-Strike 2).
        wanted, named = norm(found.group("game")), norm(game["name"])
        if len(wanted) < 0.5 * len(named) and wanted not in ("gta", "cs2", "rdr2", "pubg"):
            return None
    return "play_game", {"name": game["name"]}


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "play_game",
        "Start a game installed through Steam or the Epic Games Launcher, by its name ('play Elden Ring', 'launch "
        "Rocket League'). The launcher starts it (and signs in or updates as it always does).",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        permission="apps.launch",
        category="games game play launch steam epic",
    )
    async def play_game(ctx, name: str):
        library = ctx.get("game_library")
        if library is None:
            return fail("The game launcher isn't available.")
        loop = asyncio.get_event_loop()
        game = await loop.run_in_executor(None, library.find, name)
        if game is None:
            return fail(f"I don't see “{name}” in your Steam or Epic games. Say “what games do I have?” for the list.")
        try:
            started = await loop.run_in_executor(None, library.launch, game)
        except OSError as exc:
            return fail(f"{game['store']} didn't take the request to start {game['name']} ({exc}). Is {game['store']} installed?")
        if not started:
            return fail(f"I couldn't start {game['name']}.")
        return ok({"game": game}, f"Starting {game['name']} through {game['store']}.")

    @registry.add(
        "list_games",
        "The games installed through Steam and the Epic Games Launcher on this PC.",
        {"type": "object", "properties": {}},
        permission="apps.launch",
        category="games list installed steam epic",
    )
    async def list_games(ctx):
        library = ctx.get("game_library")
        if library is None:
            return fail("The game launcher isn't available.")
        games = await asyncio.get_event_loop().run_in_executor(None, lambda: library.games(fresh=True))
        if not games:
            return ok({"games": []}, "I don't see any Steam or Epic games installed on this PC.")
        by_store: Dict[str, list] = {}
        for game in games:
            by_store.setdefault(game["store"], []).append(game["name"])
        lines = [f"{store} ({len(names)}): " + ", ".join(names[:40]) + (" …" if len(names) > 40 else "")
                 for store, names in by_store.items()]
        return ok({"games": games}, f"You have {len(games)} game{'s' if len(games) != 1 else ''} installed:\n"
                  + "\n".join(lines) + "\n\nSay “play” and its name.")
