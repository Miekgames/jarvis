"""Finding a file from how it's described (3.0, the owner's list 23).

"find my maths homework", "the PDF I downloaded last week", "where's the budget spreadsheet", "photos from yesterday
in Downloads". What's said is split into what the file is called, what kind of file it is, when it was changed and
which folder it's in. Windows' own search index answers when it's on (fast, and it covers every indexed folder);
without it the allowed folders are walked for up to 15 seconds and that's said.

Names are matched loosely, the way people describe them: "maths" finds "Math", "homework" finds "HW", "budget" finds
"Budget_2026". Every word has to be there; if nothing has them all, files with all but one are offered as close
matches, and said to be close. The newest come first among equally good ones.

Only names, dates and sizes are read here -- never what's in a file. The results go to a card on the screen with Open
and Show in folder, which run the open_found_file tool (permissions, the file check, the audit log).
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger("jarvis.file_finder")

WALK_SECONDS = 15.0
MAX_DEPTH = 9
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "appdata", ".cache", "$recycle.bin",
              "system volume information", ".next", "site-packages", "windows", "program files",
              "program files (x86)", "programdata"}
_CLUTTER = ("~$", ".tmp", ".lnk", ".ini", ".crdownload", ".part", ".partial", "desktop.ini", "thumbs.db")

_DOCS = (".docx", ".doc", ".pdf", ".odt", ".rtf", ".txt", ".md", ".pages")
_PICTURES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".tif", ".tiff")
KINDS: Dict[str, Tuple[str, ...]] = {
    "spreadsheet": (".xlsx", ".xlsm", ".xls", ".csv", ".ods", ".numbers"),
    "excel": (".xlsx", ".xlsm", ".xls", ".csv"),
    "document": _DOCS, "doc": _DOCS, "word": (".docx", ".doc"), "essay": (".docx", ".doc", ".pdf", ".odt", ".txt"),
    "pdf": (".pdf",),
    "presentation": (".pptx", ".ppt", ".odp", ".key"), "slides": (".pptx", ".ppt", ".odp", ".key"),
    "powerpoint": (".pptx", ".ppt"), "slideshow": (".pptx", ".ppt", ".odp"),
    "picture": _PICTURES, "photo": _PICTURES, "image": _PICTURES, "pic": _PICTURES, "screenshot": _PICTURES,
    "video": (".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv"), "clip": (".mp4", ".mov", ".mkv", ".webm"),
    "song": (".mp3", ".wav", ".flac", ".m4a", ".ogg"), "music": (".mp3", ".wav", ".flac", ".m4a", ".ogg"),
    "audio": (".mp3", ".wav", ".flac", ".m4a", ".ogg"), "recording": (".mp3", ".wav", ".m4a", ".ogg", ".webm"),
    "zip": (".zip", ".rar", ".7z"), "archive": (".zip", ".rar", ".7z", ".tar", ".gz"),
    "text": (".txt", ".md"), "note": (".txt", ".md", ".docx"),
    "code": (".py", ".js", ".ts", ".tsx", ".jsx", ".cs", ".cpp", ".c", ".h", ".java", ".html", ".css", ".json"),
    "script": (".py", ".js", ".ps1", ".bat", ".sh"),
    "model": (".stl", ".3mf", ".obj", ".blend", ".fbx", ".step", ".stp"),
}
# Words that keep their meaning as a name word as well as a kind ("screenshot" is in screenshots' names).
_KIND_AND_NAME = {"screenshot", "recording", "essay", "note"}

FOLDERS = {"downloads": "Downloads", "download": "Downloads", "desktop": "Desktop", "documents": "Documents",
           "pictures": "Pictures", "photos": "Pictures", "videos": "Videos", "music": "Music",
           "onedrive": "OneDrive"}

_FILLER = {
    "find", "where", "where's", "wheres", "is", "are", "was", "were", "show", "me", "open", "get", "look", "for",
    "search", "locate", "pull", "up", "bring", "the", "my", "a", "an", "that", "this", "those", "these", "i", "it",
    "file", "files", "of", "from", "about", "with", "in", "on", "at", "to", "and", "called", "named", "titled",
    "downloaded", "saved", "made", "created", "wrote", "written", "edited", "changed", "worked", "working", "did",
    "had", "have", "put", "some", "any", "all", "one", "copy", "version", "latest", "newest", "recent", "recently",
    "old", "older", "please", "jarvis", "can", "you", "could", "would", "folder", "do", "which", "what",
}
_ALIASES: Dict[str, Tuple[str, ...]] = {
    "maths": ("math",), "math": ("maths",), "homework": ("hw",), "hw": ("homework",),
    "assignment": ("assign", "asgn"), "resume": ("cv", "résumé"), "cv": ("resume",), "invoice": ("inv",),
    "receipt": ("rcpt",), "picture": ("pic", "img", "photo"), "photo": ("img", "pic", "picture", "image"),
    "pic": ("picture", "img", "photo"), "image": ("img",), "presentation": ("pres", "deck"),
    "christmas": ("xmas",), "xmas": ("christmas",), "english": ("eng",), "science": ("sci",),
    "history": ("hist",), "biology": ("bio",), "chemistry": ("chem",), "physics": ("phys",),
    "screenshot": ("screen shot", "screen_shot"),
}


@dataclass
class Asked:
    words: List[str] = field(default_factory=list)
    kinds: Tuple[str, ...] = ()
    kind_word: str = ""
    since: Optional[datetime] = None
    until: Optional[datetime] = None
    when_said: str = ""
    folder: str = ""                 # only inside this folder ("in Downloads")
    leaning: str = ""                # prefers this folder ("the PDF I downloaded")


def _start_of_day(moment: datetime) -> datetime:
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def parse(said: str, now: Optional[datetime] = None) -> Asked:
    """What a description asks for: name words, kind, when, which folder."""
    now = now or datetime.now()
    text = " " + " ".join((said or "").lower().replace("’", "'").split()) + " "
    asked = Asked()
    today = _start_of_day(now)

    spans = [
        (r"\btoday\b", today, None, "today"),
        (r"\byesterday\b", today - timedelta(days=1), today, "yesterday"),
        (r"\bthis week\b", today - timedelta(days=today.weekday()), None, "this week"),
        (r"\blast week\b", today - timedelta(days=today.weekday() + 7), today - timedelta(days=today.weekday()),
         "last week"),
        (r"\bthis month\b", today.replace(day=1), None, "this month"),
        (r"\blast month\b", (today.replace(day=1) - timedelta(days=1)).replace(day=1), today.replace(day=1),
         "last month"),
        (r"\bthis year\b", today.replace(month=1, day=1), None, "this year"),
    ]
    for pattern, since, until, words in spans:
        if re.search(pattern, text):
            asked.since, asked.until, asked.when_said = since, until, words
            text = re.sub(pattern, " ", text)
            break
    else:
        m = re.search(r"\b(?:in the |from the |over the )?(?:last|past) (\d+|two|three|four|five|few|couple of) "
                      r"(day|week|month)s?\b", text)
        if m:
            amount = {"two": 2, "three": 3, "four": 4, "five": 5, "few": 3, "couple of": 2}.get(m.group(1))
            amount = amount or int(m.group(1))
            days = amount * {"day": 1, "week": 7, "month": 30}[m.group(2)]
            asked.since, asked.when_said = today - timedelta(days=days), f"in the last {amount} {m.group(2)}s"
            text = text.replace(m.group(0), " ")

    m = re.search(r"\b(?:in|from|on|inside) (?:my |the )?(downloads?|desktop|documents|pictures|photos|videos|music|"
                  r"onedrive)(?: folder)?\b", text)
    if m:
        asked.folder = FOLDERS[m.group(1)]
        text = text.replace(m.group(0), " ")
    elif re.search(r"\bdownloaded\b", text):
        asked.leaning = "Downloads"

    words: List[str] = []
    for word in re.findall(r"[\w'-]+", text):
        word = word.strip("'-")
        if not word or word in _FILLER:
            continue
        kind = KINDS.get(word) or (KINDS.get(word[:-1]) if word.endswith("s") else None)
        if kind:
            if not asked.kinds:
                asked.kinds, asked.kind_word = kind, word.rstrip("s")
            if word.rstrip("s") not in _KIND_AND_NAME:
                continue                                 # "the Word document": both say the kind, neither the name
        if word.endswith("'s"):
            word = word[:-2]
        words.append(word)
    # "a screenshot": the kind says it; the word is kept but not required (see matches()).
    asked.words = words
    return asked


def _tokens(name: str) -> List[str]:
    stem = name.rsplit(".", 1)[0] if "." in name else name
    stem = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)          # camelCase
    stem = re.sub(r"([A-Za-z])(\d)", r"\1 \2", stem)
    stem = re.sub(r"(\d)([A-Za-z])", r"\1 \2", stem)
    return [t for t in re.split(r"[^0-9a-zA-Zà-ÿ]+", stem.lower()) if t]


def _variants(word: str) -> List[str]:
    found = [word]
    if word.endswith("ies") and len(word) > 4:
        found.append(word[:-3] + "y")
    elif word.endswith("es") and len(word) > 4:
        found += [word[:-2], word[:-1]]
    elif word.endswith("s") and len(word) > 3:
        found.append(word[:-1])
    for one in list(found):
        found += list(_ALIASES.get(one, ()))
    return list(dict.fromkeys(found))


def word_score(word: str, name: str, tokens: Sequence[str]) -> float:
    """1 for a whole word of the name, 0.8 for the start of one, 0.6 inside the name; 0 if it isn't there."""
    best = 0.0
    lowered = name.lower()
    for variant in _variants(word):
        if variant in tokens:
            return 1.0
        if len(variant) >= 3 and any(t.startswith(variant) for t in tokens):
            best = max(best, 0.8)
        elif len(variant) >= 4 and variant in lowered:
            best = max(best, 0.6)
    return best


def _required(asked: Asked) -> List[str]:
    """The words a name has to have ("a screenshot from today": the kind says it, the word isn't required)."""
    return [w for w in asked.words if w not in _KIND_AND_NAME or not asked.kinds]


def score(asked: Asked, name: str) -> Tuple[float, int]:
    """(how well the name fits, how many words are missing)."""
    tokens = _tokens(name)
    required = _required(asked)
    optional = [w for w in asked.words if w not in required]       # "essay" in "english essay": nicer if it's there
    bonus = 0.25 * sum(1 for w in optional if word_score(w, name, tokens)) / len(optional) if optional else 0.0
    if not required:
        return 1.0 + bonus, 0
    scores = [word_score(w, name, tokens) for w in required]
    missing = sum(1 for s in scores if s == 0)
    return sum(scores) / len(scores) + bonus, missing


def _clutter(name: str) -> bool:
    lowered = name.lower()
    return lowered.startswith(("~$", ".")) or lowered.endswith(_CLUTTER) or lowered in _CLUTTER


def _fits_filters(asked: Asked, name: str, modified: float) -> bool:
    if asked.kinds and not name.lower().endswith(asked.kinds):
        return False
    if asked.since is not None and modified < asked.since.timestamp():
        return False
    if asked.until is not None and modified >= asked.until.timestamp():
        return False
    return True


# -- where the names come from -------------------------------------------------------------------------------------
def walk(roots: Iterable[Path], asked: Asked, seconds: float = WALK_SECONDS) -> Tuple[List[Dict[str, Any]], bool]:
    """Every file under `roots` whose name and dates could fit; (found, stopped early)."""
    deadline = time.monotonic() + seconds
    found: List[Dict[str, Any]] = []
    may_miss = 1 if len(_required(asked)) >= 2 else 0
    for root in roots:
        base_depth = len(root.parts)
        for current, dirnames, filenames in os.walk(root):
            if time.monotonic() > deadline:
                return found, True
            if len(Path(current).parts) - base_depth >= MAX_DEPTH:
                dirnames[:] = []
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS and not d.startswith(".")]
            for name in filenames:
                if _clutter(name) or (asked.kinds and not name.lower().endswith(asked.kinds)):
                    continue
                fit, missing = score(asked, name)
                if missing > may_miss:
                    continue
                full = os.path.join(current, name)
                try:
                    stat = os.stat(full)
                except OSError:
                    continue
                if not _fits_filters(asked, name, stat.st_mtime):
                    continue
                found.append({"path": full, "name": name, "modified": stat.st_mtime, "size": stat.st_size,
                              "fit": fit, "missing": missing})
                if len(found) >= 5000:
                    return found, True
    return found, False


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def _sql_text(value: str) -> str:
    return value.replace("'", "''").replace("%", "").replace("[", "").replace("_", "[_]")


def index_query(asked: Asked, scopes: Sequence[Path], limit: int = 400) -> str:
    """The Windows Search query for a description: names, kinds, dates, inside the allowed folders."""
    where = ["(" + " OR ".join(f"SCOPE='file:{_sql_text(str(s).replace(chr(92), '/'))}'" for s in scopes) + ")"]
    for word in _required(asked):
        where.append("(" + " OR ".join(f"System.FileName LIKE '%{_sql_text(v)}%'" for v in _variants(word)) + ")")
    if asked.kinds:
        # (Windows Search turns down IN (...): found on this PC.)
        where.append("(" + " OR ".join(f"System.FileExtension = '{k}'" for k in asked.kinds) + ")")
    # The index keeps dates in UTC; a day's margin each way, then the exact local times are checked again.
    if asked.since is not None:
        where.append(f"System.DateModified >= '{_utc(asked.since - timedelta(days=1)):%Y-%m-%d %H:%M:%S}'")
    if asked.until is not None:
        where.append(f"System.DateModified < '{_utc(asked.until + timedelta(days=1)):%Y-%m-%d %H:%M:%S}'")
    return (f"SELECT TOP {int(limit)} System.ItemPathDisplay, System.Size, System.DateModified FROM SystemIndex "
            f"WHERE {' AND '.join(where)}")


def index_search(asked: Asked, scopes: Sequence[Path]) -> Optional[List[Dict[str, Any]]]:
    """Windows' search index, or None when it can't answer (no index, not Windows, an error)."""
    if os.name != "nt" or not scopes:
        return None
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None
    pythoncom.CoInitialize()
    connection = None
    try:
        connection = win32com.client.Dispatch("ADODB.Connection")
        connection.CommandTimeout = 8
        connection.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        records, _ = connection.Execute(index_query(asked, scopes))
        found: List[Dict[str, Any]] = []
        while not records.EOF:
            path = str(records.Fields.Item("System.ItemPathDisplay").Value or "")
            if path:
                try:
                    stat = os.stat(path)
                except OSError:
                    records.MoveNext()
                    continue
                name = os.path.basename(path)
                if os.path.isfile(path) and not _clutter(name) and _fits_filters(asked, name, stat.st_mtime):
                    fit, missing = score(asked, name)
                    found.append({"path": path, "name": name, "modified": stat.st_mtime, "size": stat.st_size,
                                  "fit": fit, "missing": missing})
            records.MoveNext()
        return found
    except Exception as exc:
        logger.info("Windows search index didn't answer (%s); walking the folders instead", type(exc).__name__)
        return None
    finally:
        try:
            if connection is not None:
                connection.Close()
        except Exception:
            pass
        pythoncom.CoUninitialize()


def rank(asked: Asked, found: List[Dict[str, Any]], limit: int) -> Tuple[List[Dict[str, Any]], bool]:
    """The best first; (results, close matches only)."""
    exact = [f for f in found if f["missing"] == 0]
    close = not exact
    pool = exact or [f for f in found if f["missing"] == 1 and len(asked.words) >= 2]

    def key(item: Dict[str, Any]):
        leaning = 1 if asked.leaning and f"\\{asked.leaning.lower()}\\" in item["path"].lower().replace("/", "\\") \
            else 0
        return (-round(item["fit"], 1), -leaning, -item["modified"])

    seen, ranked = set(), []
    for item in sorted(pool, key=key):
        if item["path"].lower() in seen:
            continue
        seen.add(item["path"].lower())
        ranked.append(item)
        if len(ranked) >= limit:
            break
    return ranked, close and bool(ranked)


def _human(size: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("bytes", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def when_words(moment: float, now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    then = datetime.fromtimestamp(moment)
    clock = f"{then.hour % 12 or 12}:{then.minute:02d} {'am' if then.hour < 12 else 'pm'}"
    days = (now.date() - then.date()).days
    if days == 0:
        return f"today {clock}"
    if days == 1:
        return f"yesterday {clock}"
    if days < 7:
        return f"{then:%A} {clock}"
    return f"{then:%b} {then.day}, {then.year}" if then.year != now.year else f"{then:%b} {then.day}"


def folder_words(path: str) -> str:
    parent = Path(path).parent
    try:
        return str(parent.relative_to(Path.home())) or "your home folder"
    except ValueError:
        return str(parent)


class FileFinder:
    """Remembers the last results, so "open the second one" and the card's buttons know which file is meant."""

    def __init__(self, files_service, index=index_search, walker=walk):
        self.files = files_service
        self._index = index
        self._walk = walker
        self.last: List[Dict[str, Any]] = []
        self.last_said = ""

    def _roots(self, asked: Asked) -> List[Path]:
        roots = [Path(r) for r in (getattr(self.files, "user_roots", None) or getattr(self.files, "roots", []) or [])]
        roots += [Path(r) for r in (getattr(self.files, "allowed", None) or []) if Path(r) not in roots]
        if asked.folder:
            inside = [r / asked.folder for r in roots if (r / asked.folder).is_dir()]
            home = Path.home() / asked.folder
            if not inside and home.is_dir() and any(_within(home, r) for r in roots):
                inside = [home]
            return inside
        return [r for r in roots if r.is_dir()]

    async def find(self, said: str, limit: int = 8) -> Dict[str, Any]:
        import asyncio

        asked = parse(said)
        if not asked.words and not asked.kinds and asked.since is None and not asked.folder:
            return {"asked": said, "items": [], "why": "no words to look for"}
        roots = self._roots(asked)
        if not roots:
            return {"asked": said, "items": [], "why": f"the {asked.folder or 'allowed'} folder isn't one JARVIS "
                                                       "can look in"}
        loop = asyncio.get_event_loop()
        found = await loop.run_in_executor(None, self._index, asked, roots)
        how, partial = "index", False
        if not found:
            # No index, or it found nothing: a folder it doesn't cover (another drive) may still have it.
            how = "walk"
            found, partial = await loop.run_in_executor(None, self._walk, roots, asked)
        ranked, close = rank(asked, found, limit)
        now = datetime.now()
        items = [{"number": i + 1, "path": f["path"], "name": f["name"], "folder": folder_words(f["path"]),
                  "when": when_words(f["modified"], now), "size": _human(f["size"]),
                  "kind": Path(f["name"]).suffix.lower().lstrip(".")}
                 for i, f in enumerate(ranked)]
        self.last, self.last_said = items, said
        self.last_at = __import__("time").time()                # "send that to my phone" only just after (3.0)
        return {"asked": said, "words": list(asked.words), "items": items, "close": close, "how": how,
                "partial": partial,
                "total": len([f for f in found if f["missing"] == 0]) if not close else len(items),
                "kind": asked.kind_word, "when": asked.when_said, "folder": asked.folder}

    def pick(self, number: int) -> Optional[Dict[str, Any]]:
        if 1 <= number <= len(self.last):
            return self.last[number - 1]
        return None


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


_ASKING = re.compile(r"^(?:jarvis,?\s+)?(?:(?:can|could)\s+you\s+)?(?:please\s+)?(?:find|locate|search\s+for|"
                     r"look\s+for|where(?:'s|\s+is|\s+are|\s+did\s+i\s+(?:put|save))|help\s+me\s+find)\s+(.+)$")
_NOT_FILES = {"song", "music", "audio", "recording"}       # "find the song that goes ..." is something else


def file_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """A plain description of a file, run straight away (tools/assist_phrases.py). Only when it's plainly a file:
    it says "file"/"document", or a kind of file with "my", a time or a folder ("where's my budget spreadsheet",
    "find the PDF I downloaded last week"). "Find my keys" or "find a picture of a cat" go to the model."""
    said = " ".join((message or "").lower().replace("’", "'").split()).strip(" .!?")
    m = _ASKING.match(said)
    if not m:
        return None
    rest = m.group(1)
    asked = parse(rest)
    if asked.kind_word in _NOT_FILES:
        return None
    named = re.search(r"\b(?:files?|documents?)\b", rest) is not None
    qualified = bool(asked.kinds) and (re.search(r"\bmy\b", rest) is not None or asked.since is not None
                                       or bool(asked.folder) or bool(asked.leaning))
    if not (named or qualified) or not (asked.words or asked.kinds or asked.since or asked.folder):
        return None
    return "find_files", {"pattern": (message or "").strip()}


def said_about(result: Dict[str, Any]) -> str:
    """The spoken/written answer for a search."""
    items = result.get("items") or []
    kind = result.get("kind") or ""
    kind = {"pdf": "PDFs", "zip": "zip files", "excel": "Excel files", "word": "Word documents",
            "powerpoint": "PowerPoints"}.get(kind, f"{kind}s" if kind else "")
    when = result.get("when") or ""
    when = when if not when or when.startswith("in the last") else f"from {when}"
    described = " ".join(x for x in (kind, when, result.get("folder") and f"in {result['folder']}") if x)
    if not items:
        why = result.get("why")
        if why:
            return f"I couldn't look: {why}."
        stopped = " (I stopped looking after 15 seconds; Windows search indexing would make it faster.)" \
            if result.get("partial") else ""
        named = " ".join(result.get("words") or [])        # the name words, not the whole sentence
        if named:
            return f"I couldn't find a file called “{named}”{(' (' + described + ')') if described else ''}." + stopped
        if described:
            return f"I couldn't find any {described if kind else 'files ' + described}." + stopped
        return f"I couldn't find a file matching “{result.get('asked')}”." + stopped
    first = items[0]
    if result.get("close"):
        head = f"Nothing matched every word; the closest {'is' if len(items) == 1 else 'are'}:"
    elif len(items) == 1:
        single = " ".join(x for x in (result.get("when"), result.get("folder") and f"in {result['folder']}") if x)
        head = "Found it" + (f" ({single})" if single else "") + ":"
    else:
        more = result.get("total", len(items))
        head = f"Found {more} file{'s' if more != 1 else ''}" + (f" ({described})" if described else "") + \
            (", the best first:" if more > 1 else ":")
    lines = [head] + [f"{i['number']}. **{i['name']}** — {i['folder']}, {i['when']}, {i['size']}" for i in items[:5]]
    if len(items) > 1:
        lines.append("Say “open the first one” or “show the second one in its folder”.")
    elif first:
        lines.append("Say “open it” or “show it in its folder”.")
    return "\n".join(lines)
