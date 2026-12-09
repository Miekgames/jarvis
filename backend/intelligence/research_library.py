"""Research that was done, kept findable and keepable (2.0 research).

- search(): "what did my research say about X?" -- the saved projects (deep research,
  quick research, claim checks) whose question, summary or report mention it, best
  first, with the sentence that matched.
- export(): a project as a Markdown file in Documents\\JARVIS Research -- the report,
  the sources with their addresses, and any disagreements -- to keep or share.
- save_claim(): a claim check kept with the other research, so it's in the history too.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.util import now_iso, truncate

STOP = {"what", "did", "does", "said", "says", "about", "my", "the", "research", "find", "found", "that",
        "this", "with", "from", "have", "was", "were", "and", "for", "into", "on", "of", "a", "an", "to", "in"}


def default_folder() -> Path:
    return Path.home() / "Documents" / "JARVIS Research"


def _terms(query: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9]{3,}", (query or "").lower()) if w not in STOP]


def _sentence(text: str, terms: List[str]) -> str:
    for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
        lowered = sentence.lower()
        if any(t in lowered for t in terms):
            return truncate(sentence.strip(), 240)
    return ""


async def search(research, query: str, limit: int = 5) -> List[Dict[str, Any]]:
    terms = _terms(query)
    if not terms:
        return []
    scored = []
    for project in await research.list(limit=200):
        question = (project.get("question") or "").lower()
        body = f"{project.get('summary') or ''} {project.get('report') or ''}"
        lowered = body.lower()
        score = sum(3 for t in terms if t in question) + sum(1 for t in terms if t in lowered)
        if not score:
            continue
        scored.append((score, project.get("updated_at") or "", {
            "id": project["id"], "question": project.get("question") or "", "status": project.get("status"),
            "updated_at": project.get("updated_at"), "summary": truncate(project.get("summary") or "", 300),
            "matched": _sentence(body, terms) or truncate(project.get("summary") or "", 240)}))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)          # best match, then newest
    return [s[2] for s in scored[:limit]]


def markdown(project: Dict[str, Any]) -> str:
    when = (project.get("updated_at") or project.get("created_at") or now_iso())[:10]
    lines = [f"# {project.get('question') or 'Research'}", "", f"*Researched by JARVIS, {when}.*", ""]
    if project.get("summary"):
        lines += ["## Summary", "", project["summary"].strip(), ""]
    report = (project.get("report") or "").strip()
    if report and report != (project.get("summary") or "").strip():
        lines += ["## Report", "", report, ""]
    conflicts = project.get("conflicts") or []
    if conflicts:
        lines += ["## Where sources disagree", ""]
        for c in conflicts:
            lines.append(f"- {c.get('claim', '')}" + (f" — {c.get('detail')}" if c.get("detail") else ""))
        lines.append("")
    sources = [s for s in project.get("sources") or [] if s.get("url")]
    if sources:
        lines += ["## Sources", ""]
        for s in sources:
            note = " (possibly out of date)" if s.get("stale") else ""
            note += " (couldn't be reached)" if not s.get("reachable", True) else ""
            lines.append(f"{s.get('n', '-')}. [{s.get('title') or s.get('domain') or s['url']}]({s['url']}){note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def file_name(question: str, when: Optional[str] = None) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (question or "research").lower()).strip("-")[:60] or "research"
    day = (when or datetime.now().isoformat())[:10]
    return f"{slug}-{day}.md"


def export(project: Dict[str, Any], folder: Optional[Path] = None) -> Path:
    folder = Path(folder or default_folder())
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / file_name(project.get("question") or "", project.get("updated_at"))
    n = 2
    while target.exists() and target.read_text(encoding="utf-8", errors="ignore") != markdown(project):
        target = target.with_name(f"{target.stem.rsplit('-v', 1)[0]}-v{n}.md")
        n += 1
    target.write_text(markdown(project), encoding="utf-8")
    return target


async def save_claim(research, result: Dict[str, Any], said: str) -> Optional[str]:
    """A claim check kept with the other research (its sources too), so it's in the history."""
    from ..core.util import new_id

    if research is None:
        return None
    project = await research.create(f"Claim: {result['claim']}", "quick")
    verdict = said.split("\n", 1)[0]
    await research.db.execute(
        "UPDATE research_projects SET status = 'complete', summary = ?, report = ?, updated_at = ? WHERE id = ?",
        (verdict[:600], said, now_iso(), project["id"]))
    for s in result.get("sources") or []:
        await research.db.execute(
            "INSERT INTO research_sources (id, project_id, n, url, title, domain, excerpt, published, retrieved_at,"
            " stale, stale_reason, reachable, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id("src"), project["id"], s["n"], s["url"], s.get("title") or "", s.get("domain") or "",
             s.get("quote") or "", None, result.get("checked_at") or now_iso(), 0, "", 1, ""))
    return project["id"]
