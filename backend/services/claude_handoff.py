"""Send to Claude Code (3.0, the owner's list 48): "send this to Claude Code", "ask Claude Code to fix the login bug".

Different from a project (ai/tools/project_tools.py, Claude Code working unattended): this opens a normal, visible
Claude Code window for the owner, in the right folder, with a short brief to start from -- what they asked, and, for
"this", JARVIS's last answer and the file open in the code editor in front. Nothing goes anywhere before they've seen
the brief and said yes. Only the editor's window title is used (the file and folder names), never what's on screen.

The folder: one they name (a JARVIS project, or a folder VS Code has open lately), else the project open in the code
editor in front. The brief is written to <folder>/.jarvis/brief.md (with a .gitignore of its own, so git leaves it
out), and Claude Code is asked to read it.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import unquote, urlparse

logger = logging.getLogger("jarvis.claude_handoff")

PROMPT = "Read .jarvis/brief.md and help with it."
EDITORS = {"code.exe": "VS Code", "code - insiders.exe": "VS Code", "cursor.exe": "Cursor", "windsurf.exe": "Windsurf",
           "zed.exe": "Zed", "sublime_text.exe": "Sublime Text"}
_PRIVATE = re.compile(r"incognito|inprivate|private\s+browsing|password|1password|bitwarden|keepass|\.env\b", re.I)
_VSCODE_STORAGE = Path(os.environ.get("APPDATA", "")) / "Code" / "User" / "globalStorage" / "storage.json"


def editor_in_front(window: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """{"editor", "file", "folder"} from a code editor's window title ("● app.py - my-game - Visual Studio Code")."""
    if not window:
        return None
    editor = EDITORS.get(str(window.get("app") or "").lower())
    title = str(window.get("title") or "").lstrip("●•* ").strip()
    if editor is None or not title or _PRIVATE.search(title):
        return None
    parts = [p.strip() for p in title.split(" - ") if p.strip()]
    if len(parts) >= 3:
        return {"editor": editor, "file": parts[0], "folder": parts[-2] if len(parts) == 3 else parts[1]}
    if len(parts) == 2:
        return {"editor": editor, "file": "", "folder": parts[0]}
    return None


def vscode_folders(storage: Path = _VSCODE_STORAGE) -> List[Path]:
    """The folders VS Code has had open lately (its own storage.json), the ones that still exist."""
    try:
        data = json.loads(storage.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found: List[Path] = []
    stack = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, str) and item.startswith("file:///"):
            path = unquote(urlparse(item).path).lstrip("/")
            folder = Path(path if re.match(r"^[A-Za-z]:", path) else "/" + path)
            if folder not in found and folder.is_dir():
                found.append(folder)
    return found


def _named(name: str, folders: List[Path]) -> Optional[Path]:
    wanted = re.sub(r"[\s_-]+", " ", name.strip().lower())
    if not wanted:
        return None
    plain = {f: re.sub(r"[\s_-]+", " ", f.name.lower()) for f in folders}
    exact = [f for f, n in plain.items() if n == wanted]
    if exact:
        return exact[0]
    inside = [f for f, n in plain.items() if wanted in n or (len(n) > 3 and n in wanted)]
    return inside[0] if len(inside) == 1 else None


def brief_text(ask: str, answer: str, editor: Optional[Dict[str, str]], folder: Path) -> str:
    lines = ["# From JARVIS", "", "The owner asked JARVIS (their assistant on this PC) to hand this to you.", ""]
    lines += ["## What they want", "", ask.strip() or "Help with what's below.", ""]
    if editor and editor.get("file"):
        lines += ["## Open in their editor", "", f"`{editor['file']}` in {editor['editor']} ({folder.name}).", ""]
    if answer.strip():
        lines += ["## JARVIS's last answer to them", "", answer.strip()[:6000], ""]
    lines += ["---", "Ask them before anything big or hard to undo. This file can be deleted when you're done."]
    return "\n".join(lines) + "\n"


def write_brief(folder: Path, text: str) -> Path:
    where = folder / ".jarvis"
    where.mkdir(exist_ok=True)
    ignore = where / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")          # git leaves the whole .jarvis folder out
    brief = where / "brief.md"
    brief.write_text(text, encoding="utf-8")
    return brief


def open_terminal(exe: Path, folder: Path, prompt: str) -> str:
    """A visible terminal in the folder running Claude Code. Which terminal it was."""
    args = [str(exe)] + ([prompt] if prompt else [])
    terminal = shutil.which("wt.exe") or shutil.which("wt")
    if terminal:
        subprocess.Popen([terminal, "-d", str(folder)] + args)
        return "Windows Terminal"
    command = "& " + " ".join("'" + a.replace("'", "''") + "'" for a in args)
    subprocess.Popen(["powershell.exe", "-NoExit", "-Command", command], cwd=str(folder),
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    return "PowerShell"


class ClaudeHandoff:
    def __init__(self, services: Dict[str, Any], find: Optional[Callable[[], Optional[Path]]] = None,
                 front: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
                 folders: Optional[Callable[[], List[Path]]] = None,
                 terminal: Callable[[Path, Path, str], str] = open_terminal) -> None:
        self.services = services
        self._find, self._front, self._folders, self._terminal = find, front, folders, terminal

    def claude(self) -> Optional[Path]:
        if self._find is not None:
            return self._find()
        from ..autonomy import claude_code

        return claude_code.find_claude()

    def front(self) -> Optional[Dict[str, Any]]:
        if self._front is not None:
            return self._front()
        from ..intelligence.awareness import foreground_window

        return foreground_window()

    def projects(self) -> List[Path]:
        settings = self.services.get("settings")
        root = Path(getattr(settings, "DATA_DIR", ".")) / "projects"
        mine = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
        return mine + (self._folders() if self._folders is not None else vscode_folders())

    def folder_for(self, said: str, editor: Optional[Dict[str, str]]) -> Optional[Path]:
        said = (said or "").strip().strip("\"'")
        if said and re.match(r"^[A-Za-z]:[\\/]|^\\\\", said) and Path(said).is_dir():
            return Path(said)
        known = self.projects()
        if said:
            return _named(re.sub(r"\s+(?:project|folder|repo)$", "", said, flags=re.I), known)
        if editor:
            return _named(editor["folder"], known)
        return None

    def start(self, exe: Path, folder: Path, brief: str) -> Dict[str, Any]:
        written = write_brief(folder, brief) if brief else None
        terminal = self._terminal(exe, folder, PROMPT if brief else "")
        return {"folder": str(folder), "brief": str(written) if written else "", "terminal": terminal}
