"""Spreadsheets worked out properly (2.0 research).

"What did I spend most on in budget.xlsx?" has an exact answer, and a language
model reading the cells and estimating isn't it. This reads the sheet (xlsx via
openpyxl, csv/tsv via the csv module) and does the arithmetic itself: sums,
averages, counts, min/max/median, grouped and filtered. Every answer says how
many rows it came from, and rows whose cell wasn't a number are counted and said,
not silently dropped.
"""
from __future__ import annotations

import csv
import io
import re
import statistics
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

MAX_ROWS = 200_000
OPERATIONS = ("summary", "sum", "average", "min", "max", "median", "count", "count_distinct", "rows")
_COMPARE = ("=", "!=", ">", "<", ">=", "<=", "contains", "not contains")


class SheetError(ValueError):
    """Why the sheet couldn't be worked on, in words for the owner."""


def load(path: Path, sheet: str = "") -> Dict[str, Any]:
    """{'headers', 'rows', 'sheet', 'sheets', 'truncated'} -- the first non-empty row is the header."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv", ".txt"):
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if suffix == ".tsv" else csv.excel
        grid = [row for row in csv.reader(io.StringIO(text), dialect)]
        sheets = [path.stem]
        chosen = path.stem
    elif suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True, data_only=True)
        try:
            sheets = list(book.sheetnames)
            chosen = _pick_sheet(sheets, sheet)
            grid = []
            for row in book[chosen].iter_rows(values_only=True):
                grid.append(list(row))
                if len(grid) > MAX_ROWS + 50:
                    break
        finally:
            book.close()
    else:
        raise SheetError(f"I can work out .xlsx, .xlsm, .csv and .tsv files, not {suffix or 'that kind of file'}.")
    grid = [row for row in grid if any(_filled(c) for c in row)]
    if not grid:
        raise SheetError(f"“{chosen}” is empty.")
    headers = [str(h).strip() if _filled(h) else f"Column {i + 1}" for i, h in enumerate(grid[0])]
    width = len(headers)
    rows = [list(r[:width]) + [None] * (width - len(r)) for r in grid[1:MAX_ROWS + 1]]
    return {"headers": headers, "rows": rows, "sheet": chosen, "sheets": sheets,
            "truncated": len(grid) - 1 > MAX_ROWS}


def _pick_sheet(sheets: List[str], wanted: str) -> str:
    if not wanted:
        return sheets[0]
    for name in sheets:
        if name.lower() == wanted.lower():
            return name
    for name in sheets:
        if wanted.lower() in name.lower():
            return name
    raise SheetError(f"There's no sheet called “{wanted}”. The sheets are: {', '.join(sheets)}.")


def _filled(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def number(value: Any) -> Optional[float]:
    """A cell as a number: 12, "1,234.50", "$45", "(30)" (negative), "12%" (0.12). None if it isn't one."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()").replace(",", "").replace(" ", "")
    text = re.sub(r"^[£$€¥₹]|[£$€¥₹]$", "", text)
    percent = text.endswith("%")
    text = text.rstrip("%")
    try:
        result = float(text)
    except ValueError:
        return None
    if percent:
        result /= 100
    return -result if negative else result


def find_column(headers: Sequence[str], name: str) -> int:
    if not name:
        raise SheetError("Say which column.")
    wanted = name.strip().lower()
    for i, header in enumerate(headers):
        if header.lower() == wanted:
            return i
    matches = [i for i, header in enumerate(headers) if wanted in header.lower() or header.lower() in wanted]
    if len(matches) == 1:
        return matches[0]
    raise SheetError(f"There's no column “{name}”. The columns are: {', '.join(headers)}.")


def _kind(values: List[Any]) -> str:
    filled = [v for v in values if _filled(v)]
    if not filled:
        return "empty"
    if sum(1 for v in filled if isinstance(v, (datetime, date))) >= len(filled) * 0.8:
        return "date"
    if sum(1 for v in filled if number(v) is not None) >= len(filled) * 0.8:
        return "number"
    return "text"


def summary(table: Dict[str, Any]) -> Dict[str, Any]:
    headers, rows = table["headers"], table["rows"]
    columns = []
    for i, header in enumerate(headers):
        values = [r[i] for r in rows]
        kind = _kind(values)
        filled = [v for v in values if _filled(v)]
        info: Dict[str, Any] = {"column": header, "kind": kind, "filled": len(filled),
                                "distinct": len({str(v) for v in filled})}
        if kind == "number":
            nums = [n for n in (number(v) for v in filled) if n is not None]
            if nums:
                info.update(sum=_round(sum(nums)), average=_round(sum(nums) / len(nums)), min=_round(min(nums)),
                            max=_round(max(nums)))
        elif kind == "date":
            dates = [v for v in filled if isinstance(v, (datetime, date))]
            info.update(first=str(min(dates))[:10], last=str(max(dates))[:10])
        elif kind == "text":
            counts: Dict[str, int] = {}
            for v in filled:
                counts[str(v).strip()] = counts.get(str(v).strip(), 0) + 1
            info["most_common"] = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        columns.append(info)
    return {"sheet": table["sheet"], "sheets": table["sheets"], "rows": len(rows), "columns": columns,
            "truncated": table["truncated"]}


def _matches(cell: Any, op: str, value: Any) -> bool:
    if op in ("contains", "not contains"):
        found = str(value).lower() in str(cell or "").lower()
        return found if op == "contains" else not found
    left, right = number(cell), number(value)
    if left is not None and right is not None:
        a, b = left, right
    elif isinstance(cell, (datetime, date)):
        a, b = str(cell)[:10], str(value)[:10]
    else:
        a, b = str(cell or "").strip().lower(), str(value).strip().lower()
        if op not in ("=", "!="):
            return False                                     # "greater than" means nothing for words
    return {"=": a == b, "!=": a != b, ">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]


def where(table: Dict[str, Any], conditions: Sequence[Dict[str, Any]]) -> List[List[Any]]:
    rows = table["rows"]
    for condition in conditions or []:
        op = str(condition.get("op") or "=").strip().lower()
        if op not in _COMPARE:
            raise SheetError(f"“{op}” isn't a comparison I know ({', '.join(_COMPARE)}).")
        index = find_column(table["headers"], str(condition.get("column") or ""))
        rows = [r for r in rows if _matches(r[index], op, condition.get("value"))]
    return rows


def _round(value: float) -> float:
    return round(value, 4) if abs(value) < 1000 else round(value, 2)


def _aggregate(op: str, values: List[Any]) -> Tuple[Optional[float], int]:
    """(result, cells that weren't numbers)."""
    if op == "count":
        return float(sum(1 for v in values if _filled(v))), 0
    if op == "count_distinct":
        return float(len({str(v).strip() for v in values if _filled(v)})), 0
    nums = [number(v) for v in values if _filled(v)]
    skipped = sum(1 for n in nums if n is None)
    nums = [n for n in nums if n is not None]
    if not nums:
        return None, skipped
    result = {"sum": sum(nums), "average": sum(nums) / len(nums), "min": min(nums), "max": max(nums),
              "median": statistics.median(nums)}[op]
    return _round(result), skipped


def compute(table: Dict[str, Any], operation: str, column: str = "", group_by: str = "",
            conditions: Sequence[Dict[str, Any]] = (), limit: int = 10, ascending: bool = False) -> Dict[str, Any]:
    operation = (operation or "summary").strip().lower()
    if operation not in OPERATIONS:
        raise SheetError(f"“{operation}” isn't something I can work out ({', '.join(OPERATIONS)}).")
    if operation == "summary":
        return summary(table)
    rows = where(table, conditions)
    headers = table["headers"]
    if operation == "rows":
        index = find_column(headers, column) if column else None
        if index is not None:
            rows = sorted(rows, key=lambda r: (number(r[index]) is None, number(r[index]) or 0), reverse=not ascending)
        limit = max(1, min(int(limit or 10), 50))
        return {"operation": "rows", "matched": len(rows), "headers": headers,
                "rows": [[_cell(c) for c in r] for r in rows[:limit]]}
    index = find_column(headers, column) if column else 0
    if operation not in ("count", "count_distinct") and not column:
        raise SheetError("Say which column to work out.")
    if not group_by:
        value, skipped = _aggregate(operation, [r[index] for r in rows])
        return {"operation": operation, "column": headers[index], "value": value, "rows": len(rows),
                "skipped": skipped}
    key = find_column(headers, group_by)
    groups: Dict[str, List[Any]] = {}
    for r in rows:
        label = str(_cell(r[key])).strip() if _filled(r[key]) else "(blank)"
        groups.setdefault(label, []).append(r[index])
    results, skipped_total = [], 0
    for label, values in groups.items():
        value, skipped = _aggregate(operation, values)
        skipped_total += skipped
        results.append({"group": label, "value": value, "rows": len(values)})
    results.sort(key=lambda g: (g["value"] is None, (g["value"] or 0) * (1 if ascending else -1)))
    limit = max(1, min(int(limit or 10), 50))
    return {"operation": operation, "column": headers[index], "group_by": headers[key], "groups": results[:limit],
            "group_count": len(results), "rows": len(rows), "skipped": skipped_total}


def _cell(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M") if (value.hour or value.minute) else value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def said(result: Dict[str, Any], name: str = "") -> str:
    """The answer in words, with how it was worked out."""
    where_from = f" in {name}" if name else ""
    if "columns" in result:
        lines = [f"“{result['sheet']}”{where_from}: {result['rows']} rows"
                 + (f" (of sheets {', '.join(result['sheets'])})" if len(result["sheets"]) > 1 else "") + "."]
        for c in result["columns"]:
            if c["kind"] == "number" and "sum" in c:
                lines.append(f"- {c['column']}: numbers, total {_fmt(c['sum'])}, average {_fmt(c['average'])}, "
                             f"from {_fmt(c['min'])} to {_fmt(c['max'])}")
            elif c["kind"] == "date":
                lines.append(f"- {c['column']}: dates, {c['first']} to {c['last']}")
            elif c["kind"] == "text":
                common = ", ".join(f"{v} ({n})" for v, n in c.get("most_common", [])[:3])
                lines.append(f"- {c['column']}: text, {c['distinct']} different" + (f"; most often {common}" if common else ""))
            else:
                lines.append(f"- {c['column']}: empty")
        if result.get("truncated"):
            lines.append(f"(Only the first {MAX_ROWS:,} rows were read.)")
        return "\n".join(lines)
    op = result["operation"]
    if op == "rows":
        if not result["rows"]:
            return "No rows match."
        head = " | ".join(result["headers"])
        body = "\n".join(" | ".join(str(c if c is not None else "") for c in r) for r in result["rows"])
        return f"{result['matched']} rows match; the first {len(result['rows'])}:\n{head}\n{body}"
    label = {"sum": "Total", "average": "Average", "min": "Lowest", "max": "Highest", "median": "Median",
             "count": "Count", "count_distinct": "Different values"}[op]
    skipped = (f" {result['skipped']} cell(s) weren't numbers and were left out." if result.get("skipped") else "")
    if "groups" in result:
        lines = [f"{label} of {result['column']} by {result['group_by']}, worked out from {result['rows']} rows"
                 + (f" ({result['group_count']} groups; the top {len(result['groups'])})" if result["group_count"] > len(result["groups"]) else "") + ":"]
        lines += [f"- {g['group']}: {_fmt(g['value'])} ({g['rows']} rows)" for g in result["groups"]]
        return "\n".join(lines) + skipped
    if result["value"] is None:
        return f"There were no numbers in {result['column']} to work out." + skipped
    return f"{label} of {result['column']}: {_fmt(result['value'])}, worked out from {result['rows']} rows.{skipped}"


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        if value.is_integer():
            return f"{int(value):,}"
        return f"{value:,.2f}" if abs(value) >= 1 else f"{value:.4g}"
    return str(value)
