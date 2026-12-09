"""Research, 2.0: checking a claim against sources, spreadsheets worked out exactly,
and the research already done -- searched and saved as a file."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ...core.util import truncate
from .registry import ToolRegistry, fail, ok

_SAID = [
    # Only wordings that name a claim: "check the weather" or "verify my backup" aren't claims.
    ("claim", re.compile(
        r"(?:fact[\s-]?check(?:\s+(?:this|that|the\s+claim))?[:,]?(?:\s+that)?"
        r"|verify\s+(?:that|the\s+claim(?:\s+that)?)[:,]?"
        r"|check\s+(?:this|the|that)\s+claim[:,]?(?:\s+that)?"
        r"|is\s+it\s+(?:really\s+)?true\s+that"
        r"|is\s+(?:this|that|it)\s+(?:claim\s+)?true[:,])\s+(?P<claim>.{8,300})", re.I)),
    ("search", re.compile(
        r"what\s+did\s+(?:my|the|your)\s+research\s+(?:say|find)\s+(?:about|on)\s+(?P<query>.{3,120})"
        r"|(?:search|look\s+through)\s+my\s+research\s+(?:for|about)\s+(?P<query2>.{3,120})"
        r"|have\s+(?:i|you|we)\s+researched\s+(?P<query3>.{3,120}?)(?:\s+before)?", re.I)),
    ("export", re.compile(
        r"(?:save|export|keep)\s+(?:the|my)\s+research\s+(?:on|about|into)\s+(?P<query>.{3,120}?)\s+(?:as|to|in)\s+a\s+file"
        r"|(?:save|export)\s+(?:the|that)\s+(?:research|report)\s+(?:as|to)\s+a\s+file", re.I)),
]


def research_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = {k: (v or "").strip() for k, v in m.groupdict().items()}
        if action == "claim":
            claim = g.get("claim", "")
            if re.match(r"(?:my|the)\s+(?:email|inbox|calendar|code|tests?|build|spelling|grammar)\b", claim, re.I):
                return None                       # "check my email", "check the tests": not a claim
            return "check_claim", {"claim": claim}
        if action == "search":
            return "search_research", {"query": g.get("query") or g.get("query2") or g.get("query3")}
        if action == "export":
            return "export_research", {"query": g.get("query", "")}
    return None


def register(registry: ToolRegistry) -> None:
    # -- checking a claim ---------------------------------------------------------------
    @registry.add(
        "check_claim",
        "Check whether a claim is true against web sources: searches, reads the pages, and judges each source "
        "(supports / contradicts / doesn't say) with the exact sentence; the verdict -- supported, contradicted, "
        "sources disagree, or unclear -- follows from those, and quotes that aren't really on the page don't "
        "count. Kept in the research history. Use for 'is it true that…', 'fact check…', 'verify that…'.",
        {"type": "object", "properties": {"claim": {"type": "string", "description": "The claim, as a sentence"}},
         "required": ["claim"]},
        permission="web.search",
        category="research fact check verify claim true false sources citation evidence",
        timeout=280.0,
    )
    async def check_claim(ctx, claim: str):
        from ...intelligence import claim_check
        from ...intelligence.research_library import save_claim

        web, orchestrator = ctx.get("web"), ctx.get("orchestrator")
        if web is None or orchestrator is None:
            return fail("Web search isn't available.")

        async def ask(prompt: str, system: str) -> str:
            return await orchestrator.ask(prompt, system=system, purpose="reasoning", max_tokens=1500,
                                          temperature=0.0)

        try:
            result = await claim_check.check(claim, web, ask)
        except ValueError as exc:
            return fail(str(exc))
        text = claim_check.said(result)
        try:
            result["project_id"] = await save_claim(ctx.get("research"), result, text)
        except Exception:
            result["project_id"] = None
        return ok(result, text)

    # -- spreadsheets --------------------------------------------------------------------
    @registry.add(
        "analyse_spreadsheet",
        "Work out answers from a spreadsheet (.xlsx, .xlsm, .csv, .tsv) EXACTLY -- the arithmetic is done in code, "
        "not estimated. operation: summary (columns, kinds, totals; start here if the columns aren't known), "
        "sum, average, min, max, median, count, count_distinct, rows (list matching rows, sorted by column). "
        "group_by: a column to total per group ('spend by category'). where: filters, e.g. "
        "[{\"column\": \"Date\", \"op\": \">=\", \"value\": \"2026-11-01\"}] (ops = != > < >= <= contains). "
        "Say the answer with the number of rows it came from. Find the file first with find_files if only "
        "its name is known.",
        {"type": "object", "properties": {
            "path": {"type": "string"},
            "operation": {"type": "string", "enum": ["summary", "sum", "average", "min", "max", "median", "count",
                                                      "count_distinct", "rows"]},
            "column": {"type": "string"},
            "group_by": {"type": "string"},
            "where": {"type": "array", "items": {"type": "object", "properties": {
                "column": {"type": "string"}, "op": {"type": "string"}, "value": {}}}},
            "sheet": {"type": "string"},
            "limit": {"type": "integer"},
            "lowest_first": {"type": "boolean"},
        }, "required": ["path"]},
        permission="files.read",
        category="spreadsheet excel xlsx csv analyse analyze sum total average budget data numbers table",
        timeout=120.0,
    )
    async def analyse_spreadsheet(ctx, path: str, operation: str = "summary", column: str = "",
                                  group_by: str = "", where: Optional[List[Dict[str, Any]]] = None,
                                  sheet: str = "", limit: int = 10, lowest_first: bool = False):
        import asyncio

        from ...services import sheets
        from ...services.files import PathNotAllowed

        files = ctx.get("files")
        if files is None:
            return fail("Files aren't available.")
        try:
            target = files.resolve(path)
        except PathNotAllowed as exc:
            return fail(str(exc))
        if not target.is_file():
            return fail(f"There's no file at {target}.")
        try:
            table = await asyncio.get_running_loop().run_in_executor(None, sheets.load, target, sheet)
            result = sheets.compute(table, operation, column, group_by, where or [], limit, lowest_first)
        except sheets.SheetError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"I couldn't read {target.name}: {type(exc).__name__}: {exc}")
        return ok({**result, "file": str(target)}, sheets.said(result, target.name))

    # -- the research already done ---------------------------------------------------------
    @registry.add(
        "search_research",
        "Search the research already done (deep research, quick research, claim checks) for a topic: which "
        "projects mention it, and the sentence that does. Use for 'what did my research say about X?', 'have I "
        "researched X before?'.",
        {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        permission="web.search",
        category="research history saved findings search past reports",
    )
    async def search_research(ctx, query: str):
        from ...intelligence.research_library import search

        research = ctx.get("research")
        if research is None:
            return fail("Research isn't available.")
        found = await search(research, query)
        if not found:
            return ok({"found": []}, f"Nothing in your saved research mentions “{query}”.")
        lines = [f"Saved research about “{query}”:"]
        for p in found:
            lines.append(f"- {truncate(p['question'], 90)} ({(p['updated_at'] or '')[:10]}): {p['matched']}")
        return ok({"found": found}, "\n".join(lines))

    @registry.add(
        "export_research",
        "Save a research report as a Markdown file in Documents\\JARVIS Research (the report, its sources with "
        "their addresses, and where sources disagree). project_id, or a query naming it; empty = the newest.",
        {"type": "object", "properties": {"project_id": {"type": "string"}, "query": {"type": "string"}}},
        permission="files.write",
        category="research export save report file markdown keep share",
    )
    async def export_research(ctx, project_id: str = "", query: str = ""):
        import asyncio

        from ...intelligence.research_library import export, search

        research = ctx.get("research")
        if research is None:
            return fail("Research isn't available.")
        if not project_id:
            if query:
                found = await search(research, query, limit=1)
                if not found:
                    return fail(f"I couldn't find research about “{query}”.")
                project_id = found[0]["id"]
            else:
                newest = await research.list(limit=1)
                if not newest:
                    return fail("There's no research saved yet.")
                project_id = newest[0]["id"]
        project = await research.get(project_id)
        if not project:
            return fail("That research project doesn't exist.")
        if not (project.get("report") or project.get("summary")):
            return fail("That research hasn't finished, so there's no report to save yet.")
        path = await asyncio.get_running_loop().run_in_executor(None, export, project, None)
        return ok({"path": str(path), "project_id": project_id},
                  f"📄 Saved “{truncate(project['question'], 80)}” as {path}.")
