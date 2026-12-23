"""Game launcher (3.0, the owner's list 46): "play Elden Ring", "launch Rocket League", "what games do I have?".

The games installed through Steam and the Epic Games Launcher, read from their own local files (Steam's
libraryfolders.vdf and appmanifest_*.acf, Epic's Manifests\\*.item) -- nothing is fetched and no account is used.
A game is started the way its launcher's own shortcuts start it (steam://rungameid/..., the Epic launcher's link),
so the launcher does the signing in and the updates. Games from elsewhere are left to opening apps.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

logger = logging.getLogger("jarvis.game_library")

CACHE_S = 600
EPIC_MANIFESTS = Path(os.environ.get("ProgramData", "C:/ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
_NOT_GAMES = re.compile(r"redistributable|\bruntime\b|\bproton\b|steamworks|dedicated\s+server|\bsdk\b|soundtrack|"
                        r"benchmark|\bsteamvr\b|\bwallpaper\s+engine\b", re.I)
_ALIASES = {"gta 5": "grand theft auto v", "gta v": "grand theft auto v", "gta": "grand theft auto v",
            "cs2": "counter strike 2", "cs": "counter strike 2", "csgo": "counter strike 2",
            "rdr2": "red dead redemption 2", "r6": "rainbow six siege", "siege": "rainbow six siege",
            "pubg": "pubg battlegrounds", "botw": "breath of the wild", "ff7": "final fantasy vii"}


def norm(name: str) -> str:
    name = (name or "").lower().replace("&", " and ")
    name = re.sub(r"[™®©:'’\-–—!.,()\[\]]", " ", name)
    name = re.sub(r"\btom clancy s\b", "", name)
    return re.sub(r"\s+", " ", name).strip()


def _vdf_paths(text: str) -> List[Path]:
    return [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', text or "")]


def _acf(text: str) -> Dict[str, str]:
    return {k.lower(): v for k, v in re.findall(r'"(appid|name|StateFlags|installdir)"\s+"([^"]*)"', text or "", re.I)}


def steam_root() -> Optional[Path]:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            return Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except (ImportError, OSError):
        return None


def steam_games(root: Optional[Path]) -> List[Dict[str, Any]]:
    if root is None:
        return []
    libraries = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    try:
        libraries += [p for p in _vdf_paths(vdf.read_text(encoding="utf-8", errors="replace")) if p != root]
    except OSError:
        pass
    found: Dict[str, Dict[str, Any]] = {}
    for library in libraries:
        for manifest in sorted((library / "steamapps").glob("appmanifest_*.acf")):
            try:
                info = _acf(manifest.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name, appid = info.get("name", ""), info.get("appid", "")
            flags = int(info["stateflags"]) if info.get("stateflags", "").isdigit() else 4
            if not name or not appid.isdigit() or not flags & 4 or _NOT_GAMES.search(name):
                continue
            found[appid] = {"name": name, "store": "Steam", "id": appid, "url": f"steam://rungameid/{appid}"}
    return list(found.values())


def epic_games(folder: Optional[Path]) -> List[Dict[str, Any]]:
    if folder is None:
        return []
    found = []
    for item in sorted(folder.glob("*.item")):
        try:
            info = json.loads(item.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        name, app = info.get("DisplayName") or "", info.get("AppName") or ""
        categories = [str(c).lower() for c in info.get("AppCategories") or []]
        if not name or not app or info.get("bIsIncompleteInstall") or (categories and "games" not in categories) \
                or _NOT_GAMES.search(name):
            continue
        found.append({"name": name, "store": "Epic", "id": app,
                      "url": f"com.epicgames.launcher://apps/{app}?action=launch&silent=true"})
    return found


def best(name: str, games: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The installed game meant, only when it's clear."""
    wanted = norm(name)
    wanted = _ALIASES.get(wanted, wanted)
    if len(wanted) < 2:
        return None
    games = list(games)
    named = {norm(g["name"]): g for g in games}
    if wanted in named:
        return named[wanted]
    words = wanted.split()

    def enough(game_name: str) -> bool:                  # "ring" alone isn't ELDEN RING; "witcher 3" is The Witcher 3
        return len(words) >= 2 or len(wanted) >= 0.6 * len(game_name)

    starts = [g for n, g in named.items() if (n.startswith(wanted + " ") or n.endswith(" " + wanted)) and enough(n)]
    if len(starts) == 1:
        return starts[0]
    having = [g for n, g in named.items() if all(re.search(r"\b" + re.escape(w) + r"\b", n) for w in words)
              and enough(n)]
    if len(having) == 1 and len(wanted) >= 4:
        return having[0]
    close = difflib.get_close_matches(wanted, list(named), n=2, cutoff=0.84)
    if len(close) == 1 or (len(close) == 2 and difflib.SequenceMatcher(None, wanted, close[0]).ratio() >= 0.93):
        return named[close[0]]
    return None


def _start(url: str) -> bool:
    os.startfile(url)                                   # the launcher registered for steam:// / com.epicgames.launcher://
    return True


class GameLibrary:
    def __init__(self, steam: Optional[Path] = None, epic: Optional[Path] = None,
                 start: Callable[[str], bool] = _start, clock=time.monotonic, look=True) -> None:
        self._steam, self._epic, self._look = steam, epic, look
        self._start = start
        self._clock = clock
        self._games: List[Dict[str, Any]] = []
        self._at = -1e9

    def games(self, fresh: bool = False) -> List[Dict[str, Any]]:
        if fresh or self._clock() - self._at > CACHE_S:
            steam = self._steam if self._steam is not None else (steam_root() if self._look else None)
            epic = self._epic if self._epic is not None else (EPIC_MANIFESTS if self._look else None)
            try:
                found = steam_games(steam) + epic_games(epic if epic and epic.is_dir() else None)
            except Exception:
                logger.debug("couldn't list the games", exc_info=True)
                found = []
            self._games = sorted(found, key=lambda g: norm(g["name"]))
            self._at = self._clock()
        return list(self._games)

    def cached(self) -> List[Dict[str, Any]]:
        """For "play X" said: the list from the last look (looked at once if there isn't one yet)."""
        return self._games if self._at > -1e9 else self.games()

    def find(self, name: str) -> Optional[Dict[str, Any]]:
        return best(name, self.games())

    def launch(self, game: Dict[str, Any]) -> bool:
        return bool(self._start(game["url"]))
