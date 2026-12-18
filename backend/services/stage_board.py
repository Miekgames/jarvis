"""The results board: when research finishes, the screen fills with panels made from what it found.

Every panel comes from the finished result itself -- the report's paragraphs, the real counts (minutes,
searches, pages read), the sources and the sites they came from, and a video only when a search really
found one. Nothing is made up to fill the grid: a kind of panel with nothing behind it is simply left out.

The last board is kept in memory, so a page opened (or reloaded) afterwards shows it too, until the owner
clears it from the screen.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from ..core.events import bus
from ..core.util import now_iso, truncate

MAX_SOURCES = 12
MAX_BARS = 6

# The long research report is written as exactly these four paragraphs (long_research.write).
_PARTS = ("The answer", "The details", "Caveats", "What's next")

_last: Optional[Dict[str, Any]] = None
_cleared: Optional[Dict[str, Any]] = None          # the one last taken off the screen ("bring the results back")


def _site(url: str) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _paragraphs(text: str) -> List[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]


def plain_text(text: str) -> str:
    """A report's markdown as it reads on a panel: no ** or #, and "- " as a bullet."""
    out = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text or "", flags=re.S)
    out = re.sub(r"(?<![\w*])\*(?=[^\s*])([^*\n]+?)(?<=\S)\*(?![\w*])", r"\1", out)         # *this* too
    out = re.sub(r"(?m)^\s*#{1,6}\s+", "", out)
    out = re.sub(r"(?m)^(\s*)[-*+]\s+", r"\1• ", out)
    out = re.sub(r"\[([^\]]+)\]\((?:https?://)[^)\s]+\)", r"\1", out)
    return re.sub(r"`([^`\n]+)`", r"\1", out).strip()


def title_of(question: str) -> str:
    """What the board is about, short: "research the state of VR" -> "state of VR"."""
    words = " ".join((question or "").strip(" ?.!").split())
    words = re.sub(r"^(?:please\s+)?(?:research|look\s+into|find\s+out\s+about|deep\s+dive\s+into)\s+", "", words,
                   flags=re.I)
    words = re.sub(r"^(?:the|a|an)\s+", "", words, flags=re.I)
    return truncate(words, 48) or "Research"


def board_id(seed: str) -> str:
    return "brd_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]


def _sections(report: str, header: str) -> List[Dict[str, Any]]:
    """Panels from a report with headings: one for each, titled with it. Without headings, a paragraph each."""
    if not re.search(r"(?m)^#{1,4}\s+", report or ""):
        return _text_panels(report, header)
    out: List[Dict[str, Any]] = []
    for block in re.split(r"(?m)^#{1,4}\s+", report):
        head, _, body = block.strip().partition("\n")
        head = plain_text(head).strip(" :")
        if not head:
            continue
        if not body.strip():
            if len(head) >= 80:                         # words before the first heading, on one line
                out.append({"kind": "text", "header": f"{header} // THE ANSWER", "title": "The answer", "body": head})
            continue                                    # else the report's own title, with nothing under it
        # A long heading once, as the title: as the small line above it too, it took up half the panel.
        over = head.upper() if len(head) <= 24 else f"PART {len(out) + 1}"
        out.append({"kind": "text", "header": f"{header} // {over}", "title": truncate(head, 80),
                    "body": plain_text(body)})
    return out


def _text_panels(report: str, header: str) -> List[Dict[str, Any]]:
    parts = _paragraphs(report)
    panels = []
    for n, body in enumerate(parts):
        title = _PARTS[n] if n < len(_PARTS) else f"Part {n + 1}"
        found = re.match(r"^\**\s*what'?s\s+next\s*:?\**\s*", body, re.I)
        if found:
            title, body = "What's next", body[found.end():].strip()
        panels.append({"kind": "text", "header": f"{header} // {title.upper()}", "title": title,
                       "body": plain_text(body)})
    return panels


def _site_bars(sources: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    sites = Counter((s.get("site") or _site(s.get("url", ""))) for s in sources)
    sites.pop("", None)
    if len(sites) < 2:
        return None                       # one bar isn't a chart
    bars = [{"label": site, "value": count} for site, count in sites.most_common(MAX_BARS)]
    return {"kind": "bars", "header": "SOURCES // BY SITE", "title": "Where it came from", "bars": bars,
            "unit": "sources"}


def _source_panel(sources: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    items = [{"title": truncate(str(s.get("title") or s.get("site") or s.get("url")), 90), "url": s.get("url", ""),
              "site": s.get("site") or _site(s.get("url", ""))} for s in sources if s.get("url")][:MAX_SOURCES]
    if not items:
        return None
    return {"kind": "sources", "header": f"SOURCES // {len(items)}", "title": "Sources", "items": items}


def _video_panel(video: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not video or not video.get("id"):
        return None
    return {"kind": "video", "header": "VIDEO // YOUTUBE", "title": truncate(str(video.get("title") or ""), 90),
            "video_id": video["id"], "url": video.get("url") or f"https://www.youtube.com/watch?v={video['id']}"}


def _number(n: Any) -> int:
    try:
        return int(n or 0)
    except (TypeError, ValueError):
        return 0


def research_board(result: Dict[str, Any], question: str = "", video: Optional[Dict[str, Any]] = None,
                   task_id: str = "") -> Dict[str, Any]:
    """A board from a finished long research (long_research.LongResearch.run's result)."""
    question = question or result.get("question", "")
    sources = list(result.get("sources") or [])
    text = _sections(result.get("report", ""), "RESEARCH")
    minutes = result.get("minutes")
    stat = None
    if minutes:
        searches, pages = _number(result.get("searches")), _number(result.get("pages_read"))
        stat = {"kind": "stat", "header": "RESEARCH // TIME", "value": f"≈{round(float(minutes))}m",
                "caption": f"researched: {searches} searches, {pages} pages read"}
    visual = [p for p in (stat, _site_bars(sources), _video_panel(video)) if p]
    panels = _interleave(text, visual)
    listed = _source_panel(sources)
    if listed:
        panels.append(listed)
    return _finish(question, "research", panels, task_id)


def quick_board(result: Dict[str, Any]) -> Dict[str, Any]:
    """A board from a finished quick research (ResearchService.synthesise's result)."""
    sources = [{"title": c.get("title", ""), "url": c.get("url", ""), "site": _site(c.get("url", ""))}
               for c in (result.get("citations") or [])]
    panels: List[Dict[str, Any]] = []
    if result.get("summary"):
        panels.append({"kind": "text", "header": "RESEARCH // SUMMARY", "title": "In short",
                       "body": plain_text(result["summary"])})
    sections = _sections(result.get("report") or "", "REPORT")
    count = _number(result.get("source_count")) or len(sources)
    stat = {"kind": "stat", "header": "RESEARCH // SOURCES", "value": str(count),
            "caption": "sources read" + (f", {len(result.get('conflicts') or [])} disagreeing"
                                         if result.get("conflicts") else "")} if count else None
    visual = [p for p in (stat, _site_bars(sources)) if p]
    panels += _interleave(sections[:6], visual)
    listed = _source_panel(sources)
    if listed:
        panels.append(listed)
    return _finish(result.get("question", ""), "research", panels, result.get("project_id", ""))


def _interleave(text: List[Dict[str, Any]], visual: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Text, then a picture or a number, then text: the grid reads better than all the words first."""
    out: List[Dict[str, Any]] = []
    visual = list(visual)
    for panel in text:
        out.append(panel)
        if visual:
            out.append(visual.pop(0))
    return out + visual


def _finish(question: str, kind: str, panels: List[Dict[str, Any]], task_id: str) -> Dict[str, Any]:
    made = now_iso()
    bid = board_id(f"{task_id}|{question}|{made}")
    for n, panel in enumerate(panels, 1):
        panel["id"] = f"{bid}-{n}"
    return {"id": bid, "kind": kind, "title": title_of(question), "question": question, "task_id": task_id,
            "made_at": made, "panels": panels}


async def find_video(web: Any, question: str) -> Optional[Dict[str, Any]]:
    """One video about the question, from a real search (None when there isn't one, or search fails)."""
    from .camera_mode import youtube_id

    if web is None or not (question or "").strip():
        return None
    try:
        results = list(await web.search(f"{question} site:youtube.com", 5))
    except Exception:
        return None
    for item in results:
        video = youtube_id(str(item.get("url") or ""))
        if video:
            return {"id": video, "title": str(item.get("title") or question),
                    "url": f"https://www.youtube.com/watch?v={video}"}
    return None


def show(board: Dict[str, Any]) -> Dict[str, Any]:
    """Put a board on every screen (and keep it for pages opened later)."""
    global _last
    if not board.get("panels"):
        return board
    _last = board
    bus.publish("stage.board", board, source="stage")
    return board


def last() -> Optional[Dict[str, Any]]:
    return _last


def clear(board_id_: str = "") -> bool:
    """Take the board off the screen ("clear view"); only the one named, when one is named."""
    global _last, _cleared
    if _last is None or (board_id_ and _last.get("id") != board_id_):
        return False
    _cleared, _last = _last, None
    bus.publish("stage.board.cleared", {"id": board_id_}, source="stage")
    return True


def clear_view() -> None:
    """"Clear view" said or typed: the board off every screen, and the job cards tucked away as chips."""
    clear()
    bus.publish("stage.clear", {}, source="stage")


def tidy() -> None:
    """"Tidy" said or typed: every screen puts the board's panels square in a grid."""
    bus.publish("stage.tidy", {}, source="stage")


def bring_back() -> Optional[Dict[str, Any]]:
    """The board that's up, or the last one cleared, on every screen again (None when there hasn't been one)."""
    board = _last or _cleared
    return show(board) if board is not None else None
