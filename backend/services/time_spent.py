"""Where the owner's time went: per app and per project (2.0, personal assistant).

From what JARVIS already notes on this PC (the focused window: app, title,
how long), nothing new is collected. A window counts toward a project when
its title names the project's folder or name ("main.py - snake-game - Visual
Studio Code"). Switched off with the rest of activity awareness
(settings awareness.enabled): then nothing is noted, and this says so.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List

from ..core.util import since

# Names too plain to recognise a project by in a window title.
_PLAIN = {"app", "apps", "test", "tests", "demo", "main", "code", "project", "projects", "game", "site",
          "website", "home", "new", "untitled", "src", "docs", "temp", "tmp", "web", "my app", "jarvis"}


def project_keys(name: str) -> List[str]:
    """Ways a project shows up in a window title: 'snake-game', 'snake_game', 'snake game'."""
    base = " ".join(str(name or "").lower().split())
    if not base:
        return []
    keys = {base, base.replace("-", " "), base.replace("_", " "), base.replace(" ", "-"), base.replace(" ", "_")}
    return sorted(k for k in keys if len(k) >= 4 and k not in _PLAIN)


def by_project(sessions: Iterable[Dict[str, Any]], projects: Iterable[str]) -> List[Dict[str, Any]]:
    """[{name, seconds, apps: {app: seconds}}], most time first. Each window goes to one project
    at most: the one whose name is longest in its title (so 'snake game 2' beats 'snake game')."""
    patterns = []
    for name in projects:
        for key in project_keys(name):
            patterns.append((len(key), name, re.compile(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])")))
    patterns.sort(key=lambda p: -p[0])
    totals: Dict[str, Dict[str, Any]] = {}
    for row in sessions:
        title = " ".join(str(row.get("title") or "").lower().split())
        seconds = float(row.get("seconds") or 0)
        if not title or seconds <= 0:
            continue
        for _, name, pattern in patterns:
            if pattern.search(title):
                entry = totals.setdefault(name, {"name": name, "seconds": 0.0, "apps": {}})
                entry["seconds"] += seconds
                app = row.get("app") or "?"
                entry["apps"][app] = entry["apps"].get(app, 0.0) + seconds
                break
    return sorted(totals.values(), key=lambda e: -e["seconds"])


def minutes_said(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h" + (f" {rest} min" if rest else "")


async def project_names(services: Dict[str, Any]) -> List[str]:
    """Every project JARVIS can name: folders it built or knows, and the owner's projects list."""
    names: List[str] = []
    try:
        from ..ai.tools.dev_tools import known_projects

        for item in await known_projects(services):
            names.append(Path(item.get("folder") or "").name or item.get("name") or "")
    except Exception:
        pass
    db = services.get("db")
    if db is not None:
        try:
            for row in await db.fetch_all("SELECT name FROM projects WHERE status = 'active' LIMIT 50"):
                names.append(row["name"])
        except Exception:
            pass
    seen, out = set(), []
    for name in names:
        key = (name or "").strip().lower()
        if key and key not in seen and project_keys(name):
            seen.add(key)
            out.append(name.strip())
    return out


async def where_time_went(services: Dict[str, Any], hours: int = 24 * 7) -> Dict[str, Any]:
    awareness, db = services.get("awareness"), services.get("db")
    if awareness is None or db is None:
        return {"on": False, "why": "Activity awareness isn't running, so there's nothing noted."}
    on = await awareness.enabled()
    hours = max(1, min(int(hours or 168), 24 * 31))
    apps = await awareness.usage(hours=hours, limit=10)
    sessions = await db.fetch_all(
        "SELECT app, title, seconds FROM focus_sessions WHERE started_at > ? AND seconds > 0", (since(hours * 3600),))
    projects = by_project(sessions, await project_names(services))
    return {"on": on, "hours": hours,
            "apps": [{"app": a.get("app"), "seconds": a.get("seconds") or 0, "category": a.get("category")} for a in apps],
            "projects": projects[:10],
            "total_seconds": sum(float(s.get("seconds") or 0) for s in sessions)}


def said(found: Dict[str, Any], top: int = 5) -> str:
    """One or two lines for the weekly review or an answer."""
    if not found.get("apps") and not found.get("projects"):
        return ""
    parts = []
    apps = [a for a in found.get("apps", []) if (a.get("seconds") or 0) >= 300][:top]
    if apps:
        parts.append("🖥️ Time in apps: " + ", ".join(f"{a['app']} {minutes_said(a['seconds'])}" for a in apps))
    projects = [p for p in found.get("projects", []) if p["seconds"] >= 300][:top]
    if projects:
        parts.append("🛠️ By project: " + ", ".join(f"{p['name']} {minutes_said(p['seconds'])}" for p in projects))
    return "\n".join(parts)
