"""File management tools. All paths are confined to the configured roots."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

from ...core.permissions import Risk
from ...services.files import PathNotAllowed
from .registry import ToolRegistry, fail, ok


def _in_project(ctx, path: Optional[str]) -> bool:
    """Inside one of JARVIS's own project folders, where deleting doesn't ask."""
    service = ctx.get("files")
    return bool(path) and service is not None and hasattr(service, "in_project") and service.in_project(path)


# Files that change on their own or are someone's leftovers, not work: kept out of "what did I change".
_CLUTTER_NAMES = {"desktop.ini", "thumbs.db", "ntuser.dat"}
_CLUTTER_ENDINGS = (".tmp", ".temp", ".lock", ".crdownload", ".part", ".partial", ".log", ".etl", ".lnk",
                    ".db-wal", ".db-shm", ".db-journal", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal")


def _clutter(path: str) -> bool:
    name = Path(path).name.lower()
    return (name in _CLUTTER_NAMES or name.startswith(("~$", ".", "ntuser.")) or name.endswith(_CLUTTER_ENDINGS))


def _span(when: str, hours: int, now: datetime) -> Tuple[datetime, datetime, str]:
    """(from, to, words) for "today", "yesterday", "this week", or the last N hours."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    when = (when or "").strip().lower()
    if when == "today":
        return midnight, now, "today"
    if when == "yesterday":
        return midnight - timedelta(days=1), midnight, "yesterday"
    if when in ("this week", "week"):
        return midnight - timedelta(days=midnight.weekday()), now, "this week"
    hours = max(1, min(int(hours or 24), 24 * 31))
    words = f"in the last {hours} hours" if hours % 24 else (
        "in the last day" if hours == 24 else f"in the last {hours // 24} days")
    return now - timedelta(hours=hours), now, words


def _when(moment: datetime, now: datetime) -> str:
    clock = f"{moment.hour % 12 or 12}:{moment.minute:02d} {'am' if moment.hour < 12 else 'pm'}"
    days = (now.date() - moment.date()).days
    if days == 0:
        return clock
    if days == 1:
        return f"yesterday {clock}"
    return f"{moment:%a} {moment.day} {moment:%b} {clock}"


def _folder(path: str) -> str:
    """The folder, shown from the home folder down when it's inside it."""
    parent = Path(path).parent
    try:
        return str(parent.relative_to(Path.home())) or "your home folder"
    except ValueError:
        return str(parent)


# Kinds of file said in place of a name ("open the spreadsheet I was working on").
_DOCS = (".docx", ".doc", ".pdf", ".odt", ".rtf", ".txt", ".md")
_PICTURES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp")
_KINDS = {
    "spreadsheet": (".xlsx", ".xlsm", ".xls", ".csv", ".ods"),
    "document": _DOCS, "doc": _DOCS, "pdf": (".pdf",),
    "presentation": (".pptx", ".ppt", ".odp"), "slides": (".pptx", ".ppt", ".odp"),
    "picture": _PICTURES, "photo": _PICTURES, "image": _PICTURES,
    "video": (".mp4", ".mov", ".mkv", ".avi", ".webm"),
}
_FILLER = {"the", "my", "a", "an", "file", "that", "this", "i", "was", "working", "on", "last", "latest",
           "recent", "newest", "edited", "editing", "changed", "one", "in", "with"}


def _named(path: str, match: str) -> bool:
    """Every word of `match` is in the file's name, or is the kind of file it is."""
    name = Path(path).name.lower()
    for word in re.findall(r"[\w-]+", (match or "").lower()):
        if word in _FILLER:
            continue
        kind = _KINDS.get(word) or _KINDS.get(word.rstrip("s"))
        if kind:
            if not name.endswith(kind):
                return False
        elif word not in name:
            return False
    return True


def register(registry: ToolRegistry) -> None:

    def files(ctx):
        service = ctx.get("files")
        if service is None:
            raise RuntimeError("File service unavailable.")
        return service

    # ==================================================================
    @registry.add(
        "find_files",
        "Find a file from how the owner describes it, or search inside files: 'find my maths homework', 'the PDF I "
        "downloaded last week', 'where's the budget spreadsheet', 'photos from yesterday in Downloads', 'which file "
        "mentions the API key rotation' (search_content). The results are shown on the screen with Open and Show "
        "in folder; open_found_file opens one by its number.",
        {"type": "object", "properties": {
            "pattern": {"type": "string", "description": "The file as described, in the owner's words: name "
                                                         "words, kind, when, folder (or text inside, with "
                                                         "search_content)"},
            "root": {"type": "string", "description": "Folder to search from; defaults to the home folder"},
            "search_content": {"type": "boolean", "description": "Also search inside text files (slower)"},
            "limit": {"type": "integer"},
        }, "required": ["pattern"]},
        permission="files.read",
        category="files",
        timeout=90.0,
    )
    async def find_files(ctx, pattern: str, root: str = "", search_content: bool = False, limit: int = 25):
        finder = ctx.get("file_finder")
        if finder is not None and not search_content and not root:
            # 3.0: names, kinds, dates and folders as described, Windows' search index when it's on.
            from ...core.events import bus
            from ...services.file_finder import said_about

            result = await finder.find(pattern, limit=max(1, min(int(limit or 10), 10)))
            items = result.get("items") or []
            if items:
                bus.publish("files.found", {"asked": pattern, "close": bool(result.get("close")),
                                            "items": [{k: i[k] for k in ("number", "name", "folder", "when", "size",
                                                                         "kind")} for i in items]}, source="files")
            return ok({"count": len(items), "close": bool(result.get("close")), "how": result.get("how"),
                       "matches": [{k: i[k] for k in ("number", "path", "name", "folder", "when", "size")}
                                   for i in items]}, said_about(result))
        try:
            hits = await files(ctx).search(pattern, root or None, min(limit, 60), search_content)
        except PathNotAllowed as exc:
            return fail(str(exc))
        if not hits:
            return ok({"matches": []}, f"No files matched '{pattern}'.")
        return ok(
            {"count": len(hits), "matches": [
                {k: v for k, v in h.items() if k in ("path", "name", "size_human", "modified", "snippet")}
                for h in hits
            ]},
            f"Found {len(hits)} match(es).",
        )

    # ==================================================================
    @registry.add(
        "read_file",
        "Read a file's contents. Handles text, code, PDF, Word and Excel files. Also lists a folder if "
        "given a folder path.",
        {"type": "object", "properties": {
            "path": {"type": "string"},
            "max_chars": {"type": "integer", "description": "Truncate long files (default 20000)"},
        }, "required": ["path"]},
        permission="files.read",
        category="files",
    )
    async def read_file(ctx, path: str, max_chars: int = 20000):
        try:
            result = await files(ctx).read(path, min(max_chars, 60000))
        except (PathNotAllowed, FileNotFoundError, OSError) as exc:
            return fail(str(exc))
        return ok(result)

    @registry.add(
        "list_folder",
        "List the contents of a folder.",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        permission="files.read",
        category="files",
    )
    async def list_folder(ctx, path: str):
        try:
            return ok(await files(ctx).list_dir(path))
        except (PathNotAllowed, NotADirectoryError, OSError) as exc:
            return fail(str(exc))

    # ==================================================================
    @registry.add(
        "write_file",
        "Create a file or overwrite an existing one. The previous version is kept in JARVIS's trash.",
        {"type": "object", "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
            "append": {"type": "boolean", "description": "Append instead of overwriting"},
        }, "required": ["path", "content"]},
        permission="files.write",
        category="files",
    )
    async def write_file(ctx, path: str, content: str, append: bool = False):
        try:
            result = await files(ctx).write(path, content, append)
        except (PathNotAllowed, OSError) as exc:
            return fail(str(exc))
        return ok(result, f"Wrote {result['bytes_written']} characters to {result['path']}.")

    @registry.add(
        "create_folder",
        "Create a folder (including any missing parents).",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        permission="files.write",
        category="files",
    )
    async def create_folder(ctx, path: str):
        try:
            return ok(await files(ctx).mkdir(path), "Folder created.")
        except (PathNotAllowed, OSError) as exc:
            return fail(str(exc))

    @registry.add(
        "move_file",
        "Move or rename a file or folder.",
        {"type": "object", "properties": {
            "source": {"type": "string"},
            "destination": {"type": "string"},
        }, "required": ["source", "destination"]},
        permission="files.write",
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: f"Move '{a.get('source')}' to '{a.get('destination')}'?",
        category="files",
    )
    async def move_file(ctx, source: str, destination: str):
        try:
            result = await files(ctx).move(source, destination)
        except (PathNotAllowed, FileNotFoundError, FileExistsError, OSError) as exc:
            return fail(str(exc))
        return ok(result, f"Moved to {result['to']}.")

    @registry.add(
        "copy_file",
        "Copy a file or folder.",
        {"type": "object", "properties": {
            "source": {"type": "string"},
            "destination": {"type": "string"},
        }, "required": ["source", "destination"]},
        permission="files.write",
        category="files",
    )
    async def copy_file(ctx, source: str, destination: str):
        try:
            result = await files(ctx).copy(source, destination)
        except (PathNotAllowed, FileNotFoundError, OSError) as exc:
            return fail(str(exc))
        return ok(result, f"Copied to {result['to']}.")

    # ==================================================================
    @registry.add(
        "delete_file",
        "Delete a file or folder. It is moved to JARVIS's recoverable trash, not erased. Asks first, "
        "except for files inside JARVIS's own project folders.",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        permission="files.delete",
        risk=Risk.HIGH,
        confirm_summary=lambda a: (
            f"Delete '{a.get('path')}'? It will be moved to JARVIS's trash folder inside the data "
            f"directory, so it can be recovered -- but it will disappear from where it is now."
        ),
        category="files",
        # A project's own files (what JARVIS built) go without asking; anything else asks.
        risk_for=lambda ctx, a: Risk.LOW if _in_project(ctx, a.get("path")) else Risk.HIGH,
    )
    async def delete_file(ctx, path: str):
        try:
            result = await files(ctx).delete(path)
        except (PathNotAllowed, FileNotFoundError, OSError) as exc:
            return fail(str(exc))
        return ok(result, result["message"])

    @registry.add(
        "find_duplicate_files",
        "Find duplicate files (same size and content hash) under a folder.",
        {"type": "object", "properties": {"root": {"type": "string"}}},
        permission="files.read",
        category="files",
        timeout=180.0,
    )
    async def find_duplicate_files(ctx, root: str = ""):
        try:
            groups = await files(ctx).find_duplicates(root or None)
        except PathNotAllowed as exc:
            return fail(str(exc))
        wasted = sum(g["size"] * (g["count"] - 1) for g in groups)
        return ok(
            {"groups": groups[:20], "group_count": len(groups), "reclaimable_bytes": wasted},
            f"{len(groups)} duplicate group(s); about {wasted / 1_048_576:.0f} MB reclaimable.",
        )

    # ==================================================================
    @registry.add(
        "recently_changed_files",
        "Files the user changed or saved recently, newest first, across the folders JARVIS may look in. "
        "Use for 'what files did I change today', 'what was I working on yesterday', 'files I edited this "
        "week', 'what did I save in the last 3 hours'.",
        {"type": "object", "properties": {
            "when": {"type": "string", "enum": ["today", "yesterday", "this week", ""],
                     "description": "A day or this week; leave empty to use hours"},
            "hours": {"type": "integer", "description": "The last N hours (default 24), when 'when' is empty"},
            "limit": {"type": "integer", "description": "How many to list (default 15)"},
        }},
        permission="files.read",
        category="files recent recently changed edited modified saved worked working today yesterday week",
        timeout=60.0,
    )
    async def recently_changed_files(ctx, when: str = "", hours: int = 24, limit: int = 15):
        fileops = ctx.get("fileops")
        if fileops is None:
            return fail("Looking through your folders isn't available here.")
        now = datetime.now()
        start, end, words = _span(when, hours, now)
        looked = await fileops.recent_files(hours=int((now - start).total_seconds() // 3600) + 1,
                                            limit=1000, seconds=30)
        rows = []
        for item in looked.get("files", []):
            try:
                moment = datetime.fromisoformat(item["modified"])
            except (KeyError, ValueError):
                continue
            if start <= moment < end and not _clutter(item["path"]):
                rows.append({**item, "folder": _folder(item["path"]), "when": _when(moment, now)})
        shown = rows[:max(1, min(int(limit or 15), 40))]
        stopped = " I stopped looking after 30 seconds, so there may be more." if looked.get("partial") else ""
        if not shown:
            return ok({"files": [], "partial": bool(looked.get("partial"))},
                      f"You haven't changed any files {words} in the folders I can look in.{stopped}")
        lines = [f"- **{Path(r['path']).name}** in {r['folder']} ({r['when']})" for r in shown]
        more = f"\n…and {len(rows) - len(shown)} more." if len(rows) > len(shown) else ""
        count = f"{len(rows)} file" + ("s" if len(rows) != 1 else "")
        return ok({"files": shown, "total": len(rows), "partial": bool(looked.get("partial"))},
                  f"You changed {count} {words}, newest first:\n" + "\n".join(lines) + more + stopped)

    @registry.add(
        "open_recent_file",
        "Open the file the user changed most recently, or the newest one matching a name or kind, or show "
        "it in its folder: 'open the file I was working on', 'open the spreadsheet I edited earlier', 'show "
        "me where my budget file is'. Programs and scripts are only shown in their folder, never run.",
        {"type": "object", "properties": {
            "match": {"type": "string", "description": "Words from its name, or a kind (spreadsheet, document, "
                                                       "pdf, presentation, picture, video)"},
            "show": {"type": "boolean", "description": "Show it in its folder instead of opening it"},
        }},
        permission="apps.launch",
        category="open recent recently last file working on edited changed show folder where",
        timeout=90.0,
    )
    async def open_recent_file(ctx, match: str = "", show: bool = False):
        from . import browser_data_tools as opener

        fileops = ctx.get("fileops")
        if fileops is None:
            return fail("Looking through your folders isn't available here.")
        looked = await fileops.recent_files(hours=24 * 14, limit=2000, seconds=30)
        found = [f for f in looked.get("files", []) if not _clutter(f["path"]) and _named(f["path"], match)
                 and Path(f["path"]).is_file()]
        if not found:
            stopped = " (I stopped looking after 30 seconds.)" if looked.get("partial") else ""
            return fail("I can't find a file you changed in the last two weeks"
                        + (f" that matches “{match}”." if match else ".") + stopped)
        item = found[0]
        path = Path(item["path"])
        runnable = path.suffix.lower() in opener.RUNNABLE
        loop = asyncio.get_event_loop()
        caution = ""
        if not (show or runnable):
            # The same check as opening a download: a file can be new because it was just downloaded.
            from ...services import file_check

            try:
                size = path.stat().st_size
                checked = await loop.run_in_executor(
                    None, lambda: file_check.check(str(path), scan=size < 300 * 1024 * 1024))
            except Exception:
                checked = None
            if checked is not None and checked["verdict"] == "danger":
                return fail(file_check.said(checked) + " So I haven't opened it.")
            if checked is not None and checked["verdict"] == "caution":
                caution = " " + file_check.said(checked)
        try:
            await loop.run_in_executor(None, opener._open_file, str(path), show or runnable)
        except OSError as exc:
            return fail(f"Windows couldn't open it: {exc}")
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("file.open", subject=path.name, detail={"shown": bool(show or runnable)})
            except Exception:
                pass
        now = datetime.now()
        try:
            moment = datetime.fromisoformat(item["modified"])
            changed = ("changed at " if moment.date() == now.date() else "changed ") + _when(moment, now)
        except (KeyError, ValueError):
            changed = "changed recently"
        where = f"in {_folder(str(path))}, {changed}"
        if runnable and not show:
            said = (f"“{path.name}” is a program or script, so I've shown it in its folder ({where}) "
                    "instead of running it.")
        elif show:
            said = f"Showing **{path.name}** in its folder ({where})."
        else:
            said = f"Opened **{path.name}** ({where}).{caution}"
        return ok({"path": str(path), "shown": bool(show or runnable)}, said)

    # ==================================================================
    @registry.add(
        "open_found_file",
        "Open one of the files find_files just found, or show it in its folder, by its number in that list: 'open "
        "the first one', 'open number 3', 'show the second one in its folder', 'open it'. Programs and scripts are "
        "only shown in their folder, never run.",
        {"type": "object", "properties": {
            "number": {"type": "integer", "description": "Its number in the list; 1 is the first"},
            "show": {"type": "boolean", "description": "Show it in its folder instead of opening it"},
        }},
        permission="apps.launch",
        category="open found file first second third one number show folder files",
    )
    async def open_found_file(ctx, number: int = 1, show: bool = False):
        from . import browser_data_tools as opener

        finder = ctx.get("file_finder")
        item = finder.pick(int(number or 1)) if finder is not None else None
        if item is None:
            return fail("There's no file with that number from the last search. Ask me to find it first.")
        path = Path(item["path"])
        if not path.is_file():
            return fail(f"“{path.name}” isn't there any more.")
        runnable = path.suffix.lower() in opener.RUNNABLE
        loop = asyncio.get_event_loop()
        caution = ""
        if not (show or runnable):
            from ...services import file_check

            try:
                size = path.stat().st_size
                checked = await loop.run_in_executor(
                    None, lambda: file_check.check(str(path), scan=size < 300 * 1024 * 1024))
            except Exception:
                checked = None
            if checked is not None and checked["verdict"] == "danger":
                return fail(file_check.said(checked) + " So I haven't opened it.")
            if checked is not None and checked["verdict"] == "caution":
                caution = " " + file_check.said(checked)
        try:
            await loop.run_in_executor(None, opener._open_file, str(path), show or runnable)
        except OSError as exc:
            return fail(f"Windows couldn't open it: {exc}")
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("file.open", subject=path.name, detail={"shown": bool(show or runnable),
                                                                           "found": True})
            except Exception:
                pass
        if runnable and not show:
            said = f"“{path.name}” is a program or script, so I've shown it in its folder instead of running it."
        elif show:
            said = f"Showing **{path.name}** in its folder ({item['folder']})."
        else:
            said = f"Opened **{path.name}**.{caution}"
        return ok({"path": str(path), "shown": bool(show or runnable)}, said)

    # ==================================================================
    @registry.add(
        "summarise_document",
        "Read a document (PDF, Word, text, spreadsheet) and answer a question about it or summarise it.",
        {"type": "object", "properties": {
            "path": {"type": "string"},
            "question": {"type": "string", "description": "Optional question; omit for a summary"},
        }, "required": ["path"]},
        permission="files.read",
        category="files",
        timeout=180.0,
    )
    async def summarise_document(ctx, path: str, question: str = ""):
        try:
            document = await files(ctx).read(path, max_chars=60000)
        except (PathNotAllowed, FileNotFoundError, OSError) as exc:
            return fail(str(exc))

        text = document.get("text", "")
        if not text:
            return fail(document.get("message") or "No readable text found in that file.")

        orchestrator = ctx.get("orchestrator")
        prompt = (
            f"Answer this question using only the document below. If it doesn't contain the answer, "
            f"say so.\n\nQUESTION: {question}\n\nDOCUMENT ({path}):\n{text}"
            if question
            else f"Summarise this document. Cover what it is, the key points, and anything that looks "
                 f"like an action or deadline.\n\nDOCUMENT ({path}):\n{text}"
        )
        answer = await orchestrator.ask(prompt, purpose="conversation", max_tokens=2000)
        return ok({"path": path, "answer": answer, "truncated": document.get("truncated", False)}, answer)

    # ==================================================================
    @registry.add(
        "trash",
        "Inspect or restore items in JARVIS's recoverable trash.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "restore"]},
            "path": {"type": "string", "description": "Trash path to restore"},
        }, "required": ["action"]},
        permission="files.read",
        category="files",
    )
    async def trash(ctx, action: str, path: str = ""):
        service = files(ctx)
        if action == "list":
            items = await service.trash_contents()
            return ok({"items": items[:60], "count": len(items)})
        if not path:
            return fail("Restoring needs the trash path (get it from action='list').")
        try:
            return ok(await service.restore(path), "Restored.")
        except (ValueError, OSError) as exc:
            return fail(str(exc))
