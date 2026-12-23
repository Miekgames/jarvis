"""What you worked on (3.0, item 1): the documents, projects and pages the owner spent time on each day, so JARVIS
can say what they were working on, pull it up again later and do something with it.

    "what was I working on yesterday?"       -> the day's write-up says it (services/days.py keeps it with the day)
    "pick up where I left off"               -> opens the last thing worked on
    "pull up the essay I worked on Tuesday"  -> finds it by its name and day, and opens it
    "open everything I worked on yesterday"  -> the day's main things, one after another
    then "summarize it", "send it to my phone", "remind me to finish it tomorrow" act on what was pulled up

Nothing new is collected for it. JARVIS already notes the focused window's app and title while activity awareness is on
(intelligence/awareness.py, the focus_sessions table); a day's titles are read here for what they name -- "essay.docx -
Word", "main.py - snake-game - Visual Studio Code", "History essay - Google Docs - Google Chrome" -- and kept with that
day's write-up, encrypted, forgotten with it and gone with it when the conversations' time limit takes the day. Pages are
kept only for sites people work in (Google Docs, GitHub, Canva...), never ordinary browsing; games, chat and media
never count. When awareness or memory is off, nothing is kept.

Where a thing is on disk isn't in a window title. It's looked for once the day is written up, in Windows' own list of
recently opened files (its Recent folder) and then by name in the folders JARVIS may look in, and looked for again when
it's pulled up; when it can't be found JARVIS says so rather than opening something else.
"""
from __future__ import annotations

import logging
import os
import re
import struct
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("jarvis.work_log")

MIN_SECONDS = 120            # less than two minutes in it on a day isn't working on it
MAX_ITEMS = 10               # a day's things, most time first
WORK_CATEGORIES = frozenset({"development", "productivity", "creative"})

# What each program is called when it's said ("in Word"), by its process name.
APP_NAMES = {
    "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "onenote": "OneNote", "notepad": "Notepad",
    "notepad++": "Notepad++", "code": "VS Code", "code - insiders": "VS Code", "cursor": "Cursor", "windsurf": "Windsurf",
    "devenv": "Visual Studio", "pycharm64": "PyCharm", "pycharm": "PyCharm", "idea64": "IntelliJ IDEA", "webstorm64": "WebStorm",
    "rider64": "Rider", "clion64": "CLion", "sublime_text": "Sublime Text", "obsidian": "Obsidian", "notion": "Notion",
    "acrord32": "Acrobat", "acrobat": "Acrobat", "sumatrapdf": "SumatraPDF", "soffice": "LibreOffice", "blender": "Blender",
    "photoshop": "Photoshop", "illustrator": "Illustrator", "afterfx": "After Effects", "premiere": "Premiere Pro",
    "figma": "Figma", "krita": "Krita", "gimp": "GIMP", "davinciresolve": "DaVinci Resolve", "resolve": "DaVinci Resolve",
    "unity": "Unity", "unrealeditor": "Unreal Editor", "mspaint": "Paint",
}
_CODE_EDITORS = frozenset({"code", "code - insiders", "cursor", "windsurf"})
_JETBRAINS = frozenset({"pycharm64", "pycharm", "idea64", "webstorm64", "rider64", "clion64"})
# The program's own name at the end of its title: "essay.docx - Word", "Blender 4.2", "Adobe Photoshop 2025".
_APP_TAIL = re.compile(
    r"^(?:microsoft\s+)?(?:word|excel|powerpoint|onenote|notepad(?:\+\+)?|paint|visual\s+studio(?:\s+code)?(?:\s*-\s*insiders)?|"
    r"microsoft\s+visual\s+studio|cursor|windsurf|sublime\s+text(?:\s*\(.*\))?|obsidian(?:\s+v[\d.]+)?|notion|"
    r"adobe\s+[a-z ]+?(?:\s+\d{4})?|acrobat(?:\s+reader)?|sumatrapdf|libreoffice(?:\s+\w+)?|blender(?:\s+[\d.]+)?|"
    r"photoshop|illustrator|figma|krita|gimp(?:\s+[\d.]+)?|davinci\s+resolve(?:\s+\w+)?|unity(?:\s+[\d.]+.*)?|"
    r"unreal\s+editor|pycharm|intellij\s+idea|webstorm|rider|clion)$", re.I)
_SPLIT = re.compile(r"\s+[-–—|]\s+")
# Not a thing: an editor's welcome page, a new blank document, a settings screen.
_NOTHING = re.compile(
    r"^(?:untitled(?:[-\s]?\d+)?|document\s?\d*|book\s?\d*|presentation\s?\d*|drawing\s?\d*|new\s+(?:tab|document|file|"
    r"project|blank\s+document)|welcome|get\s+started|start(?:\s+page)?|home|settings|preferences|extensions?(?::.*)?|"
    r"keyboard\s+shortcuts|release\s+notes(?::.*)?|output|terminal|problems|search|recent|open|options|untitled\s+design|"
    r"blank|sign\s+in|log\s+in|loading.*)$", re.I)
_MARKS = re.compile(r"^[\s*●•○◌]+|[\s*●•]+$")
_EXTRAS = re.compile(r"\s*(?:\[(?:compatibility\s+mode|read-only|protected\s+view|autosaved|autorecovered|wsl:[^\]]*|"
                     r"ssh:[^\]]*|administrator|unsaved|modified)\]|\((?:read-only|workspace|not\s+responding|"
                     r"compatibility\s+mode|unsaved|administrator)\)|\s+-\s+(?:saved|saving\.{0,3}|autosave(?:d)?\s+\w+)"
                     r"(?:\s+to\s+.+)?)\s*", re.I)
_FULL_PATH = re.compile(r"([A-Za-z]:\\[^<>:\"|?*\r\n\]\[]+?\.[A-Za-z0-9]{1,6})(?=$|[\]\s)\"])")
_HAS_EXT = re.compile(r"\.[A-Za-z0-9]{1,6}$")
_ZOOM = re.compile(r"\s+@\s+[\d.]+%.*$")                         # Photoshop: "logo.psd @ 66.7% (Layer 1, RGB/8)"

# The browser at the end of a page's title, and Edge's "and 3 more pages" and profile name before it.
_MORE_PAGES = re.compile(r"\s+and\s+\d+\s+more\s+pages?(?=\s+[-–—])", re.I)
_BROWSER = re.compile(r"\s+[-–—]\s+(?:google\s+chrome|"
                      r"mozilla\s+firefox|firefox(?:\s+developer\s+edition)?|microsoft\W*edge|brave|opera(?:\s+gx)?|vivaldi|"
                      r"arc|zen(?:\s+browser)?|chromium)\s*$", re.I)
# Sites people work in: (title pattern, the site's name, where its recent files are). Anything else in a browser is
# browsing, and isn't kept.
_SITES: Tuple[Tuple["re.Pattern[str]", str, str], ...] = (
    (re.compile(r"^(?P<name>.+?)\s+[-–—]\s+google\s+docs$", re.I), "Google Docs", "https://docs.google.com/document/u/0/"),
    (re.compile(r"^(?P<name>.+?)\s+[-–—]\s+google\s+sheets$", re.I), "Google Sheets", "https://docs.google.com/spreadsheets/u/0/"),
    (re.compile(r"^(?P<name>.+?)\s+[-–—]\s+google\s+slides$", re.I), "Google Slides", "https://docs.google.com/presentation/u/0/"),
    (re.compile(r"^(?P<name>.+?)(?:\s+[-–—]\s+[^-–—]{1,40})?\s+[-–—]\s+canva$", re.I), "Canva", "https://www.canva.com/projects"),
    (re.compile(r"^(?P<name>.+?)\s+[-–—]\s+figma$", re.I), "Figma", "https://www.figma.com/files/recents-and-sharing"),
    (re.compile(r"^(?P<name>.+?)\s+[-–—]\s+overleaf.*$", re.I), "Overleaf", "https://www.overleaf.com/project"),
    (re.compile(r"^(?P<name>.+?)\s+[-–—]\s+replit$", re.I), "Replit", "https://replit.com/repls"),
)
_GITHUB = re.compile(r"(?:^github\s+[-–—]\s+|·\s+)(?P<repo>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100})(?=$|:|\s)",
                     re.I)


def app_name(app: str) -> str:
    """How a program is said: "winword" is "Word"."""
    key = (app or "").lower().removesuffix(".exe")
    return APP_NAMES.get(key) or (key[:1].upper() + key[1:] if key else "")


def _clean(text: str) -> str:
    said = _EXTRAS.sub(" ", " ".join(str(text or "").split()))
    return _MARKS.sub("", " ".join(said.split())).strip()


def _thing(name: str) -> bool:
    name = name.strip()
    return 2 <= len(name) <= 160 and not _NOTHING.fullmatch(name) and not _APP_TAIL.fullmatch(name)


def thing_of(app: str, title: str, category: str = "") -> Optional[Dict[str, str]]:
    """What a window title says was being worked on, or None (a welcome page, browsing, a game).

    {"key", "kind": file|project|page, "name", "app", and maybe "file" (a project's file), "site", "url", "path"}."""
    exe = (app or "").lower().removesuffix(".exe")
    title = _clean(title)
    if not title or title.lower() in ("jarvis", "j.a.r.v.i.s."):
        return None
    if category == "browser":
        page = _BROWSER.sub("", _MORE_PAGES.sub("", title)).strip()
        # Edge puts the profile's name before its own ("Budget - Google Sheets - Personal - Microsoft Edge"): try
        # the title as it is, then without its last part.
        tries = [page]
        if _SPLIT.search(page):
            tries.append(page[:max(m.start() for m in _SPLIT.finditer(page))])
        for page in tries:
            repo = _GITHUB.search(page)
            if repo:
                name = repo.group("repo")
                return {"key": "page:github:" + name.lower(), "kind": "page", "name": name, "app": "GitHub",
                        "site": "GitHub", "url": f"https://github.com/{name}"}
            for pattern, site, url in _SITES:
                found = pattern.fullmatch(page)
                if found and _thing(found.group("name")):
                    name = found.group("name").strip()
                    return {"key": f"page:{site.lower()}:{name.lower()}", "kind": "page", "name": name, "app": site,
                            "site": site, "url": url}
        return None
    if category not in WORK_CATEGORIES and exe not in APP_NAMES:
        return None
    said_app = app_name(exe)
    full = _FULL_PATH.search(title)
    if full:
        path = full.group(1).strip()
        name = re.split(r"[\\/]", path)[-1]
        if _thing(name):
            return {"key": "file:" + path.lower(), "kind": "file", "name": name, "app": said_app, "path": path}
    parts = [p.strip() for p in _SPLIT.split(title) if p.strip()]
    while parts and _APP_TAIL.fullmatch(parts[-1]):
        parts.pop()
    if not parts:
        return None
    if exe in _CODE_EDITORS:
        # "main.py - snake-game", "snake-game", "main.py"
        if len(parts) >= 2 and _thing(parts[-1]):
            project, file = parts[-1], parts[0]
            return {"key": "project:" + project.lower(), "kind": "project", "name": project, "app": said_app,
                    "file": file if _HAS_EXT.search(file) else ""}
        one = parts[0]
        if not _thing(one):
            return None
        if _HAS_EXT.search(one):
            return {"key": "file:" + one.lower(), "kind": "file", "name": one, "app": said_app}
        return {"key": "project:" + one.lower(), "kind": "project", "name": one, "app": said_app, "file": ""}
    if exe in _JETBRAINS or exe == "devenv":
        # "snake-game – main.py" (JetBrains), "SnakeGame" (Visual Studio)
        project = re.sub(r"\s*\[[^\]]*\]$", "", parts[0]).strip()
        if not _thing(project):
            return None
        file = parts[1] if len(parts) > 1 and _HAS_EXT.search(parts[1]) else ""
        return {"key": "project:" + project.lower(), "kind": "project", "name": project, "app": said_app, "file": file}
    name = _ZOOM.sub("", parts[0]).strip()
    if not _thing(name):
        return None
    return {"key": "file:" + name.lower(), "kind": "file", "name": name, "app": said_app}


def work_of(sessions: Iterable[Dict[str, Any]], least: int = MIN_SECONDS, most: int = MAX_ITEMS) -> List[Dict[str, Any]]:
    """A day's window sessions -> the things worked on, most time first: each with "seconds", "first" and "last"."""
    things: Dict[str, Dict[str, Any]] = {}
    for row in sessions:
        seconds = int(row.get("seconds") or 0)
        if seconds <= 0 or row.get("idle"):
            continue
        thing = thing_of(row.get("app", ""), row.get("title", ""), row.get("category", ""))
        if thing is None:
            continue
        started = str(row.get("started_at") or "")
        kept = things.get(thing["key"])
        if kept is None:
            kept = things[thing["key"]] = {**thing, "seconds": 0, "first": started, "last": started}
        kept["seconds"] += seconds
        kept["first"] = min(kept["first"], started) if kept["first"] else started
        if started >= kept["last"]:
            kept["last"] = started
            if thing.get("file"):
                kept["file"] = thing["file"]             # a project's file: the last one open
            if thing.get("path"):
                kept["path"] = thing["path"]
    found = [t for t in things.values() if t["seconds"] >= least]
    found.sort(key=lambda t: (-t["seconds"], t["name"].lower()))
    return found[:most]


def spoken_time(seconds: int) -> str:
    """4800 -> "1 h 20 min", 300 -> "5 min"."""
    minutes = max(1, round(int(seconds or 0) / 60))
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return f"{hours} h {minutes} min"
    return f"{hours} h" if hours else f"{minutes} min"


def said_item(item: Dict[str, Any]) -> str:
    """"**essay.docx** in Word (1 h 20 min)", "**snake-game** in VS Code (main.py, 45 min)"."""
    extra = [item["file"]] if item.get("file") else []
    extra.append(spoken_time(item.get("seconds", 0)))
    where = f" in {item['app']}" if item.get("app") and item.get("app") != item.get("name") else ""
    return f"**{item['name']}**{where} ({', '.join(extra)})"


# -- where it is on disk -------------------------------------------------------------------------------------------------
def lnk_target(path: Any) -> Optional[str]:
    """The file a Windows shortcut (.lnk) points at, from its LinkInfo (MS-SHLLINK), or None."""
    try:
        data = Path(path).read_bytes()[:65536]
    except OSError:
        return None
    if len(data) < 0x4C or data[:4] != b"\x4c\x00\x00\x00":
        return None
    flags = struct.unpack_from("<I", data, 0x14)[0]
    at = 0x4C
    if flags & 0x1:                                       # HasLinkTargetIDList
        if at + 2 > len(data):
            return None
        at += 2 + struct.unpack_from("<H", data, at)[0]
    if not flags & 0x2 or at + 28 > len(data):            # HasLinkInfo
        return None
    size, header, info_flags, _volume, local, _network, suffix = struct.unpack_from("<7I", data, at)
    if not info_flags & 0x1 or at + size > len(data):     # VolumeIDAndLocalBasePath
        return None

    def ansi(offset: int) -> str:
        start = at + offset
        end = data.find(b"\x00", start, at + size)
        return data[start:end if end >= 0 else at + size].decode("mbcs" if os.name == "nt" else "latin-1", "replace")

    if header >= 0x24 and at + 36 <= len(data):
        local_unicode = struct.unpack_from("<I", data, at + 28)[0]
        if local_unicode:
            start = at + local_unicode
            end = start
            while end + 1 < at + size and data[end:end + 2] != b"\x00\x00":
                end += 2
            base = data[start:end].decode("utf-16-le", "replace")
            return (base + ansi(suffix)) if base else None
    base = ansi(local)
    return (base + ansi(suffix)) if base else None


def recent_folder() -> Optional[Path]:
    """Windows' list of recently opened files and folders, as shortcuts."""
    roaming = os.environ.get("APPDATA")
    return Path(roaming) / "Microsoft" / "Windows" / "Recent" if roaming else None


def _same(name: str, other: str) -> bool:
    """"essay" (Word hides the ending) is "essay.docx"."""
    a, b = name.lower().strip(), other.lower().strip()
    return a == b or (not _HAS_EXT.search(a) and _HAS_EXT.sub("", b) == a)


def from_recent(item: Dict[str, Any], folder: Optional[Path] = None) -> Optional[str]:
    """Where Windows' Recent list says the thing is, when it's there and still exists."""
    folder = folder if folder is not None else recent_folder()
    if folder is None or not folder.is_dir():
        return None
    wanted = item.get("name", "")
    try:
        shortcuts = sorted(folder.glob("*.lnk"), key=lambda p: -p.stat().st_mtime)[:600]
    except OSError:
        return None
    for shortcut in shortcuts:
        if not _same(wanted, shortcut.stem):
            continue
        target = lnk_target(shortcut)
        if not target:
            continue
        found = Path(target)
        if (found.is_dir() if item.get("kind") == "project" else found.is_file()):
            return str(found)
    return None


def find_path(item: Dict[str, Any], fileops: Any = None, folder: Optional[Path] = None, seconds: float = 8.0) -> Optional[str]:
    """Where a file or project is on disk now: as it was last time, from Windows' Recent list, or by its name in the
    folders JARVIS may look in. None for a page, or when it's nowhere to be found."""
    if item.get("kind") == "page":
        return None
    kept = item.get("path")
    if kept and (Path(kept).is_dir() if item.get("kind") == "project" else Path(kept).is_file()):
        return kept
    found = from_recent(item, folder)
    if found:
        return found
    if fileops is not None and hasattr(fileops, "find_named"):
        try:
            return fileops.find_named(item.get("name", ""), folder=item.get("kind") == "project", seconds=seconds)
        except Exception:
            logger.debug("couldn't look for %s", item.get("name"), exc_info=True)
    return None


def matches(item: Dict[str, Any], what: str) -> int:
    """How well "the essay", "snake game", "my budget spreadsheet" fits a thing worked on (0 = not at all)."""
    words = [w for w in re.findall(r"[a-z0-9]+", (what or "").lower())
             if w not in {"the", "my", "a", "an", "that", "this", "file", "thing", "one", "project", "document", "doc",
                          "page", "i", "was", "on", "in", "of", "for", "with", "from", "it"}]
    if not words:
        return 0
    kinds = {"spreadsheet": (".xlsx", ".xls", ".csv", "sheets", "excel"), "presentation": (".pptx", "slides", "powerpoint"),
             "slides": (".pptx", "slides", "powerpoint"), "essay": (".docx", "docs", "word"), "pdf": (".pdf",),
             "code": ("vs code", "pycharm", "visual studio", "cursor"), "drawing": ("photoshop", "krita", "figma", "canva")}
    name = " ".join(re.findall(r"[a-z0-9]+", item.get("name", "").lower()))
    said = f"{name} {item.get('file', '')} {item.get('app', '')} {item.get('site', '')}".lower()
    score = 0
    for word in words:
        if re.search(r"(?<![a-z0-9])" + re.escape(word), name):
            score += 3
        elif word in said:
            score += 2
        elif any(hint in said for hint in kinds.get(word, ())):
            score += 1
    return score


def latest(items: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The thing last worked on: the one whose last window was latest."""
    found = [i for i in items if i]
    return max(found, key=lambda i: (i.get("day", ""), i.get("last", ""))) if found else None


def local_day(moment: str) -> str:
    try:
        return datetime.fromisoformat(moment.replace("Z", "+00:00")).astimezone().date().isoformat()
    except (TypeError, ValueError):
        return ""
