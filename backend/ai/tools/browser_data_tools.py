"""Bookmarks, history, downloads and site checks in the owner's Chrome and Edge.

Through the JARVIS extension, on this PC only:

  "bookmark this", "bookmark this in Recipes", "find my bookmark about tax
  forms", "what bookmarks are in my Recipes folder", "delete my bookmark for old blog"
  (asks first); "what was that site about standing desks I looked at
  yesterday?"; "what did I just download?", "open my last download", "show my
  last download in its folder"; "is this site safe?", "is paypa1.com legit?".

History never leaves the PC: it's searched in the browser and the matches
come back here. Opening a download never runs a program: a program is shown
in its folder for the owner to run themselves.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from ...core.permissions import Risk
from ...core.util import truncate
from ...integrations.own_browser import address_of
from ...services import site_check
from ...services.fileops import human_bytes
from .registry import ToolRegistry, fail, ok

# Programs and scripts: never opened for the owner, only shown in their folder.
RUNNABLE = {".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appinstaller", ".bat", ".cmd", ".com", ".scr",
            ".pif", ".cpl", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".lnk",
            ".jar", ".reg", ".dll", ".sys", ".inf", ".application", ".url", ".iso", ".img", ".vhd", ".vhdx"}
SAFE_DANGER = ("", "safe", "accepted")


def _extension(ctx):
    extension = ctx.get("browser_extension")
    if extension is None:
        raise ConnectionError("The browser extension connection isn't available here.")
    return extension


async def _everywhere(ctx, op: str, **args: Any) -> List[Dict[str, Any]]:
    """Ask every connected browser; a browser that fails is skipped unless all of them do."""
    answers = await _extension(ctx).ask_all(op, **args)
    good = [a for a in answers if "data" in a]
    if not good:
        raise RuntimeError(answers[0]["error"] if answers else "No browser answered.")
    return good


def _when(text: str, now: Optional[datetime] = None) -> Tuple[int, int, str]:
    """'yesterday' -> (start ms, end ms, 'yesterday'); unknown -> everything."""
    now = now or datetime.now()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    said = (text or "").strip().lower()
    span: Optional[Tuple[datetime, datetime]] = None
    if re.search(r"\btoday\b|\bthis\s+morning\b|\bearlier\b", said):
        span = (day, now)
    elif re.search(r"\byesterday\b|\blast\s+night\b", said):
        span = (day - timedelta(days=1), day)
    elif re.search(r"\bthis\s+week\b", said):
        span = (day - timedelta(days=day.weekday()), now)
    elif re.search(r"\blast\s+week\b", said):
        monday = day - timedelta(days=day.weekday())
        span = (monday - timedelta(days=7), monday)
    elif re.search(r"\bthis\s+month\b", said):
        span = (day.replace(day=1), now)
    else:
        m = re.search(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b", said)
        if m:
            span = (now - timedelta(days=int(m.group(1))), now)
    if span is None:
        return 0, 0, ""
    return int(span[0].timestamp() * 1000), int(span[1].timestamp() * 1000), said


def _at(ms: float, now: Optional[datetime] = None) -> str:
    if not ms:
        return ""
    moment = datetime.fromtimestamp(ms / 1000)
    today = (now or datetime.now()).date()
    if moment.date() == today:
        return f"today {moment:%H:%M}"
    if moment.date() == today - timedelta(days=1):
        return f"yesterday {moment:%H:%M}"
    return f"{moment:%a} {moment.day} {moment:%b %H:%M}"


def _host(url: str) -> str:
    return (urlsplit(url or "").hostname or "").replace("www.", "")


def _downloads_folder() -> Path:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as key:
            return Path(winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
    except OSError:
        return Path.home() / "Downloads"


def _folder_downloads(count: int) -> List[Dict[str, Any]]:
    """The newest files in the Downloads folder: used when no browser is connected."""
    folder = _downloads_folder()
    try:
        files = [p for p in folder.iterdir() if p.is_file() and not p.name.endswith((".crdownload", ".partial", ".tmp"))]
    except OSError:
        return []
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "path": str(p), "size": p.stat().st_size, "state": "complete", "exists": True,
             "danger": "", "url": "", "started": datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(),
             "browser": ""} for p in files[:count]]


def _iso_ms(text: str) -> float:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp() * 1000
    except ValueError:
        return 0.0


def _open_file(path: str, show: bool) -> None:
    if show:
        subprocess.Popen(["explorer", "/select,", path])
    else:
        os.startfile(path)  # type: ignore[attr-defined]


def register(registry: ToolRegistry) -> None:

    # -- bookmarks -----------------------------------------------------------------
    @registry.add(
        "bookmarks",
        "The owner's bookmarks in Chrome and Edge: find ones about something ('find my bookmark about "
        "tax forms'), list a folder ('what's in my Recipes folder'), or list the folders.",
        {"type": "object", "properties": {"query": {"type": "string"}, "folder": {"type": "string"}}},
        permission="browser.extension",
        category="bookmarks bookmark favourites favorites folder find saved sites chrome edge",
    )
    async def bookmarks(ctx, query: str = "", folder: str = ""):
        try:
            if folder:
                got = await _everywhere(ctx, "bookmarks_folder", name=folder)
                found = [g for g in got if g["data"].get("folder")]
                if not found:
                    names = sorted({n for g in got for n in g["data"].get("folders") or []})
                    return fail(f"There's no bookmark folder called “{folder}”."
                                + (f" Your folders: {', '.join(names[:25])}." if names else ""))
                blocks = []
                for g in found:
                    items = g["data"].get("items") or []
                    head = f"**{g['data']['folder']}**" + (f" ({g['browser']})" if len(got) > 1 else "")
                    rows = [f"- 📁 {i['title']}" if i.get("folder") else f"- {i.get('title') or i.get('url')} ({_host(i['url'])})"
                            for i in items[:40]]
                    blocks.append(head + f": {len(items)} item{'s' if len(items) != 1 else ''}\n" + "\n".join(rows))
                return ok({"folders": [g["data"] for g in found]}, "\n\n".join(blocks))
            if query:
                got = await _everywhere(ctx, "bookmarks_search", query=query)
                rows = [{**b, "browser": g["browser"]} for g in got for b in g["data"].get("bookmarks") or []]
                if not rows:
                    return ok({"bookmarks": []}, f"No bookmarks match “{query}”.")
                both = len(got) > 1
                lines = [f"- {b.get('title') or b['url']} ({_host(b['url'])})"
                         + (f" in {b['folder']}" if b.get("folder") else "") + (f", {b['browser']}" if both else "")
                         for b in rows[:25]]
                return ok({"bookmarks": rows}, f"{len(rows)} bookmark{'s' if len(rows) != 1 else ''} match “{query}”:\n"
                          + "\n".join(lines))
            got = await _everywhere(ctx, "bookmarks_folders")
            lines = [f"- {f['path']} ({f['count']})" + (f", {g['browser']}" if len(got) > 1 else "")
                     for g in got for f in g["data"].get("folders") or []]
            return ok({"folders": [g["data"] for g in got]}, "Your bookmark folders:\n" + "\n".join(lines[:60]))
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))

    @registry.add(
        "bookmark_page",
        "Bookmark the page the owner is on (or an address) in Chrome or Edge, optionally in a folder: "
        "'bookmark this', 'bookmark this in Recipes'.",
        {"type": "object", "properties": {
            "folder": {"type": "string"}, "address": {"type": "string"}, "title": {"type": "string"},
            "browser": {"type": "string", "description": "chrome or edge; default: the one in use"},
        }},
        permission="browser.extension",
        category="bookmark this page save add favourite favorite chrome edge",
    )
    async def bookmark_page(ctx, folder: str = "", address: str = "", title: str = "", browser: str = ""):
        url = ""
        if address:
            url = address_of(address) or ""
            if not url:
                return fail(f"“{address}” isn't a web address.")
        try:
            made = await _extension(ctx).ask("bookmark_add", browser=browser, url=url, title=title[:200],
                                             folder=folder[:80])
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        where = f" in {made['folder']}" if made.get("folder") else ""
        name = truncate(made.get("title") or made.get("url") or "it", 80)
        if made.get("already"):
            return ok(made, f"“{name}” is already bookmarked{where} in {made.get('via', 'your browser')}.")
        return ok(made, f"🔖 Bookmarked “{name}”{where} in {made.get('via', 'your browser')}.")

    @registry.add(
        "remove_bookmark",
        "Delete one of the owner's bookmarks, found by part of its title or address. Always asks first.",
        {"type": "object", "properties": {"match": {"type": "string"}}, "required": ["match"]},
        permission="browser.extension",
        category="bookmark delete remove unbookmark chrome edge",
    )
    async def remove_bookmark(ctx, match: str):
        try:
            got = await _everywhere(ctx, "bookmarks_search", query=match)
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        rows = [{**b, "browser": g["browser"], "via": g["id"]} for g in got for b in g["data"].get("bookmarks") or []]
        exact = [b for b in rows if (b.get("title") or "").strip().lower() == match.strip().lower()]
        hits = exact or rows
        if not hits:
            return fail(f"No bookmark matches “{match}”.")
        if len(hits) > 1:
            return fail(f"{len(hits)} bookmarks match “{match}”; which one? "
                        + "; ".join(f"“{truncate(b.get('title') or b['url'], 50)}” ({_host(b['url'])})" for b in hits[:8]))
        hit = hits[0]
        confirmations = ctx.get("confirmations")
        if confirmations is None or not await confirmations.request(
                tool="remove_bookmark", risk=Risk.MEDIUM, always=True,
                summary=f"Delete the bookmark “{truncate(hit.get('title') or hit['url'], 80)}” ({_host(hit['url'])}) "
                        f"from {hit['browser']}?",
                detail={"url": hit["url"], "folder": hit.get("folder", "")}):
            return fail("You didn't OK it, so the bookmark is still there.")
        try:
            gone = await _extension(ctx).ask("bookmark_remove", browser=hit["via"], bookmark=hit["id"])
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        return ok(gone, f"Deleted the bookmark “{truncate(gone.get('title') or gone.get('url'), 80)}” from {hit['browser']}.")

    # -- history -------------------------------------------------------------------
    @registry.add(
        "browser_history",
        "Search the owner's Chrome and Edge history on this PC: 'what was that site about standing "
        "desks I looked at yesterday?', 'when did I last visit the bank's site?'. when: today, "
        "yesterday, this week, last week, last N days.",
        {"type": "object", "properties": {"query": {"type": "string"}, "when": {"type": "string"}}},
        permission="browser.extension",
        category="history browsing visited site looked at yesterday earlier chrome edge web pages seen",
    )
    async def browser_history(ctx, query: str = "", when: str = ""):
        start, end, said = _when(when)
        try:
            got = await _everywhere(ctx, "history_search", query=query, start=start, end=end, max=60)
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        rows = [{**h, "browser": g["browser"]} for g in got for h in g["data"].get("history") or []]
        rows.sort(key=lambda h: -(h.get("last") or 0))
        what = f" about “{query}”" if query else ""
        span = f" {said}" if said else ""
        if not rows:
            return ok({"history": []}, f"Nothing in your browser history{what}{span}.")
        both = len(got) > 1
        lines = [f"- {_at(h.get('last'))}: {truncate(h.get('title') or h['url'], 90)} ({_host(h['url'])})"
                 + (f", {h['browser']}" if both else "") for h in rows[:20]]
        return ok({"history": rows[:60]}, f"From your history{what}{span}:\n" + "\n".join(lines))

    # -- downloads -----------------------------------------------------------------
    async def _recent(ctx, count: int, query: str = "") -> List[Dict[str, Any]]:
        extension = ctx.get("browser_extension")
        if extension is None or not getattr(extension, "online", True):
            rows = _folder_downloads(count if not query else 60)
            return [r for r in rows if not query or query.lower() in r["name"].lower()][:count]
        got = await _everywhere(ctx, "downloads_recent", max=count, query=query)
        rows = [{**d, "browser": g["browser"], "via": g["id"]} for g in got for d in g["data"].get("downloads") or []]
        rows.sort(key=lambda d: -_iso_ms(d.get("started", "")))
        return rows[:count]

    @registry.add(
        "browser_downloads",
        "What the owner downloaded recently in Chrome or Edge (from where, how big, whether it's done): "
        "'what did I just download?'. Falls back to the Downloads folder.",
        {"type": "object", "properties": {"query": {"type": "string"}, "count": {"type": "integer"}}},
        permission="browser.extension",
        category="downloads downloaded download latest recent just file chrome edge",
    )
    async def browser_downloads(ctx, query: str = "", count: int = 8):
        try:
            rows = await _recent(ctx, max(1, min(int(count or 8), 30)), query)
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        if not rows:
            return ok({"downloads": []}, "No downloads" + (f" match “{query}”." if query else " yet."))
        lines = []
        for d in rows:
            state = {"in_progress": f"still downloading ({human_bytes(d.get('received', 0))} so far)",
                     "interrupted": "didn't finish"}.get(d.get("state", ""), "")
            if d.get("state") == "complete" and d.get("exists") is False:
                state = "since deleted or moved"
            if d.get("danger") not in SAFE_DANGER:
                state = (state + "; " if state else "") + "the browser flagged it as unsafe"
            source = f" from {_host(d['url'])}" if d.get("url") else ""
            when = _at(_iso_ms(d.get("started", "")))
            lines.append(f"- {d['name']} ({human_bytes(d.get('size') or 0)}){source}, {when}" + (f": {state}" if state else ""))
        head = "Your latest downloads" if rows[0].get("browser") else "Newest in your Downloads folder"
        return ok({"downloads": rows}, f"{head}:\n" + "\n".join(lines))

    @registry.add(
        "open_download",
        "Open the owner's latest download (or one matching a name), or show it in its folder. "
        "Programs and scripts are only shown in their folder, never run.",
        {"type": "object", "properties": {"match": {"type": "string"}, "show": {"type": "boolean"}}},
        permission="browser.extension",
        category="open download downloaded file latest last show folder",
    )
    async def open_download(ctx, match: str = "", show: bool = False):
        try:
            rows = await _recent(ctx, 20, match)
        except (ConnectionError, RuntimeError) as exc:
            return fail(str(exc))
        done = [d for d in rows if d.get("state", "complete") == "complete" and d.get("exists", True)
                and d.get("path") and Path(d["path"]).is_file()]
        if not done:
            busy = [d for d in rows if d.get("state") == "in_progress"]
            if busy:
                return fail(f"“{busy[0]['name']}” is still downloading.")
            return fail("I can't find that download on the PC" + (f" (“{match}”)." if match else "."))
        item = done[0]
        if item.get("danger") not in SAFE_DANGER:
            return fail(f"Your browser flagged “{item['name']}” as unsafe, so I won't open it.")
        runnable = Path(item["path"]).suffix.lower() in RUNNABLE
        caution = ""
        if not (show or runnable):
            # Checked before it's opened (2.0 security): Defender, a program dressed as a document,
            # a fake source site, macros. A danger verdict means it isn't opened.
            from ...services import file_check

            try:
                size = Path(item["path"]).stat().st_size
                checked = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: file_check.check(item["path"], scan=size < 300 * 1024 * 1024))
            except Exception:
                checked = None
            if checked is not None and checked["verdict"] == "danger":
                return fail(file_check.said(checked) + " So I haven't opened it.")
            if checked is not None and checked["verdict"] == "caution":
                caution = " " + file_check.said(checked)
        try:
            await asyncio.get_event_loop().run_in_executor(None, _open_file, item["path"], show or runnable)
        except OSError as exc:
            return fail(f"Windows couldn't open it: {exc}")
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("download.open", subject=item["name"], detail={"shown": bool(show or runnable)})
            except Exception:
                pass
        if runnable and not show:
            return ok(item, f"“{item['name']}” is a program or script, so I don't run it: I've shown it in its folder. "
                            "Run it yourself if you trust where it came from"
                            + (f" ({_host(item['url'])})." if item.get("url") else "."))
        return ok(item, f"{'Showed' if show else 'Opened'} “{item['name']}”" + (" in its folder." if show else ".")
                  + caution)

    # -- is this site safe? -------------------------------------------------------
    @registry.add(
        "check_site",
        "Check whether a web address (or the owner's current tab) looks like phishing or a fake "
        "site: look-alike addresses, a well-known name on someone else's site. Checked on this PC.",
        {"type": "object", "properties": {"address": {"type": "string"}}},
        permission="browser.extension",
        category="safe site legit scam phishing fake real website check link trust",
    )
    async def check_site(ctx, address: str = ""):
        password = False
        if address:
            url = address_of(address) or address_of(address.split()[0]) or ""
            if not url:
                return fail(f"“{address}” isn't a web address.")
        else:
            try:
                tab = await _extension(ctx).ask("tab_check")
            except (ConnectionError, RuntimeError):
                try:
                    tab = await _extension(ctx).ask("page_text")
                except (ConnectionError, RuntimeError) as exc:
                    return fail(f"Which site? Give me its address. ({exc})")
            url, password = tab.get("url") or "", bool(tab.get("password"))
        verdict = site_check.check(url, password=password)
        if verdict["level"] == "ok":
            return ok(verdict, f"{verdict['host'] or url} doesn't look like a fake: it isn't a look-alike of a "
                               "well-known site and nothing about its address is odd. (That's a check of the "
                               "address, not a guarantee the site is honest.)")
        return ok(verdict, site_check.said(verdict))
