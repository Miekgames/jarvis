"""Real Word, Excel, PDF, text and Markdown files from simple Markdown, and back again (2.0.3).

The AI writes Markdown (headings, lists, tables, bold), because every model does that reliably;
this turns it into an actual .docx or .xlsx with real headings, lists and tables. Reading one back
gives the same Markdown, so "add sunscreen to the packing list" starts from what's in the file
now, including anything the owner changed in Word since.

Nothing is downloaded: python-docx and openpyxl come with JARVIS, and a PDF is printed by the
Edge or Chrome already on the PC, from a page with no scripts in it.
"""
from __future__ import annotations

import html
import io
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

KINDS: Dict[str, str] = {"docx": "Word document", "xlsx": "spreadsheet", "pdf": "PDF", "txt": "text file",
                         "md": "Markdown file"}
PDF_SECONDS = 30


class FormatError(Exception):
    """Something the owner should be told plainly."""


class Block(NamedTuple):
    kind: str                     # heading | para | bullet | number | quote | code | table | rule
    text: str = ""
    level: int = 0
    rows: Tuple[Tuple[str, ...], ...] = ()


# ===========================================================================
# Markdown -> blocks -> Markdown
# ===========================================================================
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_BULLET = re.compile(r"^(\s*)[-*+•]\s+(.+)$")
_NUMBER = re.compile(r"^(\s*)\d{1,3}[.)]\s+(.+)$")
_BOX = re.compile(r"^\[([ xX])\]\s+")          # "- [ ] Tent": a box to tick
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_DIVIDER = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> Tuple[str, ...]:
    inner = line.strip()
    inner = inner[1:] if inner.startswith("|") else inner
    inner = inner[:-1] if inner.endswith("|") and not inner.endswith("\\|") else inner
    return tuple(cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", inner))


def blocks_of(text: str) -> List[Block]:
    """Simple Markdown as a list of blocks. A single line break inside a paragraph is kept
    (an address at the top of a letter is four lines, not one)."""
    out: List[Block] = []
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    waiting: List[str] = []

    def flush() -> None:
        if waiting:
            out.append(Block("para", "\n".join(waiting)))
            waiting.clear()

    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        index += 1
        if line.strip().startswith("```"):
            flush()
            code = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code.append(lines[index].rstrip())
                index += 1
            index += 1
            out.append(Block("code", "\n".join(code)))
            continue
        if not line.strip():
            flush()
            continue
        found = _HEADING.match(line)
        if found:
            flush()
            out.append(Block("heading", found.group(2), min(len(found.group(1)), 4)))
            continue
        if _TABLE_LINE.match(line):
            flush()
            rows = [line]
            while index < len(lines) and _TABLE_LINE.match(lines[index]):
                rows.append(lines[index])
                index += 1
            table = [_cells(row) for row in rows if not _DIVIDER.match(row)]
            width = max((len(row) for row in table), default=0)
            if table and width:
                out.append(Block("table", rows=tuple(row + ("",) * (width - len(row)) for row in table)))
            continue
        if _RULE.match(line):
            flush()
            out.append(Block("rule"))
            continue
        for kind, pattern in (("bullet", _BULLET), ("number", _NUMBER)):
            found = pattern.match(line)
            if found:
                flush()
                depth = min(len(found.group(1).replace("\t", "    ")) // 2, 2)
                words = _BOX.sub(lambda b: "☐ " if b.group(1) == " " else "☑ ", found.group(2).strip())
                out.append(Block(kind, words, depth))
                break
        else:
            if line.lstrip().startswith(">"):
                flush()
                out.append(Block("quote", line.lstrip()[1:].strip()))
            else:
                waiting.append(line.strip())
    flush()
    return out


def markdown_of(blocks: List[Block]) -> str:
    parts: List[str] = []
    number, before = 0, ""
    for block in blocks:
        if block.kind != "number":
            number = 0
        if block.kind == "heading":
            text = "#" * max(1, block.level) + " " + block.text
        elif block.kind == "bullet":
            text = "  " * block.level + "- " + block.text
        elif block.kind == "number":
            number += 1
            text = "  " * block.level + f"{number}. " + block.text
        elif block.kind == "quote":
            text = "> " + block.text
        elif block.kind == "code":
            text = "```\n" + block.text + "\n```"
        elif block.kind == "rule":
            text = "---"
        elif block.kind == "table":
            rows = ["| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in row) + " |"
                    for row in block.rows]
            rows.insert(1, "|" + " --- |" * len(block.rows[0]))
            text = "\n".join(rows)
        else:
            text = block.text
        close = block.kind in ("bullet", "number") and before == block.kind
        parts.append(("\n" if close else "\n\n") + text if parts else text)
        before = block.kind
    return "".join(parts)


_INLINE = re.compile(r"\*\*(?P<b>[^*\n]+?)\*\*|__(?P<b2>[^_\n]+?)__|(?<![\w*])\*(?P<i>[^*\s][^*\n]*?)\*(?![\w*])"
                     r"|`(?P<c>[^`\n]+)`|\[(?P<t>[^\]\n]+)\]\((?P<u>https?://[^)\s]+)\)")


def runs_of(text: str) -> List[Tuple[str, str]]:
    """(words, "" | "bold" | "italic") in order. Links become "words (address)"."""
    out: List[Tuple[str, str]] = []
    at = 0
    for found in _INLINE.finditer(text or ""):
        if found.start() > at:
            out.append((text[at:found.start()], ""))
        g = found.groupdict()
        if g["b"] or g["b2"]:
            out.append((g["b"] or g["b2"], "bold"))
        elif g["i"]:
            out.append((g["i"], "italic"))
        elif g["c"]:
            out.append((g["c"], ""))
        else:
            out.append((g["t"] if g["t"] == g["u"] else f"{g['t']} ({g['u']})", ""))
        at = found.end()
    if at < len(text or ""):
        out.append((text[at:], ""))
    return out


def plain(text: str) -> str:
    """The words without the Markdown marks."""
    return "".join(words for words, _ in runs_of(text))


def plain_text(blocks: List[Block]) -> str:
    """For a .txt file: no #, ** or | marks."""
    parts: List[str] = []
    number, before = 0, ""
    for block in blocks:
        if block.kind != "number":
            number = 0
        if block.kind == "table":
            widths = [max(len(plain(row[n])) for row in block.rows) for n in range(len(block.rows[0]))]
            text = "\n".join("  ".join(plain(cell).ljust(widths[n]) for n, cell in enumerate(row)).rstrip()
                             for row in block.rows)
        elif block.kind == "bullet":
            text = "  " * block.level + "- " + plain(block.text)
        elif block.kind == "number":
            number += 1
            text = "  " * block.level + f"{number}. " + plain(block.text)
        elif block.kind == "rule":
            text = "-" * 40
        elif block.kind == "code":
            text = block.text
        else:
            text = plain(block.text)
        close = block.kind in ("bullet", "number") and before == block.kind
        parts.append(("\n" if close else "\n\n") + text if parts else text)
        before = block.kind
    return "".join(parts) + "\n"


# ===========================================================================
# Word
# ===========================================================================
_BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def to_docx(blocks: List[Block], title: str = "", author: str = "") -> bytes:
    import docx
    from docx.shared import Pt

    document = docx.Document()
    document.styles["Normal"].font.name = "Calibri"
    document.styles["Normal"].font.size = Pt(11)
    document.core_properties.title = _BAD_XML.sub("", title)[:200]
    document.core_properties.author = _BAD_XML.sub("", author)[:80]
    document.core_properties.comments = ""

    def fill(paragraph, text: str) -> None:
        for words, style in runs_of(_BAD_XML.sub("", text)):
            run = paragraph.add_run(words)
            run.bold = True if style == "bold" else None
            run.italic = True if style == "italic" else None

    before = ""
    numbered = None
    for block in blocks:
        if block.kind == "heading":
            fill(document.add_heading(level=max(1, min(block.level, 4))), block.text)
        elif block.kind == "bullet" and block.text[:1] in ("☐", "☑"):
            paragraph = document.add_paragraph(style="List" + (f" {block.level + 1}" if block.level else ""))
            paragraph.paragraph_format.space_after = Pt(2)
            fill(paragraph, block.text)                     # the box is the marker: no bullet as well
        elif block.kind in ("bullet", "number"):
            name = "List Bullet" if block.kind == "bullet" else "List Number"
            paragraph = document.add_paragraph(style=name + (f" {block.level + 1}" if block.level else ""))
            fill(paragraph, block.text)
            if block.kind == "number" and not block.level:
                # Each separate numbered list starts at 1 again; Word carries on counting otherwise.
                if before != "number" or numbered is None:
                    numbered = _restart_numbering(document, paragraph)
                _number_as(paragraph, numbered)
        elif block.kind == "quote":
            fill(document.add_paragraph(style="Quote"), block.text)
        elif block.kind == "code":
            run = document.add_paragraph().add_run(_BAD_XML.sub("", block.text))
            run.font.name = "Consolas"
            run.font.size = Pt(10)
        elif block.kind == "rule":
            document.add_paragraph("―" * 20)
        elif block.kind == "table":
            table = document.add_table(rows=len(block.rows), cols=len(block.rows[0]))
            table.style = "Table Grid"
            for y, row in enumerate(block.rows):
                for x, cell in enumerate(row):
                    paragraph = table.cell(y, x).paragraphs[0]
                    fill(paragraph, cell)
                    if y == 0:
                        for run in paragraph.runs:
                            run.bold = True
            document.add_paragraph()
        else:
            fill(document.add_paragraph(), block.text)
        before = block.kind
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _restart_numbering(document, paragraph) -> Optional[int]:
    """A fresh numbering for one list, starting at 1."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    try:
        style_num = paragraph.style.element.pPr.numPr.numId.val
        numbering = document.part.numbering_part.element
        abstract = next(n for n in numbering.findall(qn("w:num"))
                        if n.numId == style_num).abstractNumId.val
        made = numbering.add_num(abstract)
        override = OxmlElement("w:lvlOverride")
        override.set(qn("w:ilvl"), "0")
        start = OxmlElement("w:startOverride")
        start.set(qn("w:val"), "1")
        override.append(start)
        made.append(override)
        return made.numId
    except (AttributeError, StopIteration, KeyError):
        return None


def _number_as(paragraph, number_id: Optional[int]) -> None:
    if number_id is None:
        return
    properties = paragraph._p.get_or_add_pPr().get_or_add_numPr()
    properties.get_or_add_ilvl().val = 0
    properties.get_or_add_numId().val = number_id


def from_docx(path: Path) -> List[Block]:
    """A Word file as blocks, in the order they're on the page."""
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    def marked(paragraph) -> str:
        pieces: List[List[str]] = []
        for run in paragraph.runs:
            if not run.text:
                continue
            style = "bold" if run.bold else "italic" if run.italic else ""
            if pieces and pieces[-1][1] == style:
                pieces[-1][0] += run.text
            else:
                pieces.append([run.text, style])
        text = ""
        for words, style in pieces:
            mark = {"bold": "**", "italic": "*"}.get(style, "")
            core = words.strip()
            if mark and core and "\n" not in core:
                lead, tail = words[:len(words) - len(words.lstrip())], words[len(words.rstrip()):]
                text += f"{lead}{mark}{core}{mark}{tail}"
            else:
                text += words
        return text.strip() or paragraph.text.strip()      # a hyperlink's words aren't in .runs

    document = docx.Document(str(path))
    out: List[Block] = []
    for element in document.element.body.iterchildren():
        if element.tag.endswith("}p"):
            paragraph = Paragraph(element, document)
            text = marked(paragraph)
            if not text:
                continue
            style = (paragraph.style.name or "").lower() if paragraph.style is not None else ""
            level = int(re.search(r"\d", style).group()) if re.search(r"\d", style) else 1
            if style.startswith("title"):
                out.append(Block("heading", plain(text), 1))
            elif style.startswith("heading"):
                out.append(Block("heading", plain(text), min(level, 4)))
            elif style.startswith("list bullet") or (text[0] in "☐☑" and style.startswith("list")):
                out.append(Block("bullet", text, level - 1))
            elif style.startswith("list number"):
                out.append(Block("number", text, level - 1))
            elif style.startswith("quote"):
                out.append(Block("quote", text))
            elif set(text) == {"―"}:
                out.append(Block("rule"))
            else:
                out.append(Block("para", text))
        elif element.tag.endswith("}tbl"):
            rows = tuple(tuple(cell.text.strip() for cell in row.cells) for row in Table(element, document).rows)
            if rows and rows[0]:
                out.append(Block("table", rows=rows))
    return out


# ===========================================================================
# Excel
# ===========================================================================
# A cell may work something out, but only with plain arithmetic on this sheet: never WEBSERVICE,
# HYPERLINK, DDE or another file. Anything else starting with "=" is kept as words.
_FORMULA = re.compile(r"=(?:(?:SUM|AVERAGE|MIN|MAX|COUNT|COUNTA|ROUND|IF|ABS)\(|\$?[A-Z]{1,2}\$?\d{1,5}|"
                      r"\d+(?:\.\d+)?%?|[-+*/(),:<>=\s])+", re.I)
_MONEY = re.compile(r"^(?P<neg>-|\()?\s*(?P<sign>[$£€])\s*(?P<n>[\d,]+(?:\.\d+)?)\)?$")
_NUMERIC = re.compile(r"^-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
_PERCENT = re.compile(r"^(-?\d+(?:\.\d+)?)\s*%$")
_TOTAL = re.compile(r"^(?:grand\s+|monthly\s+|overall\s+)?totals?:?$", re.I)
_BAD_SHEET = re.compile(r"[\[\]:*?/\\]")


def _value(text: str) -> Tuple[Any, str]:
    """(what goes in the cell, its number format)."""
    text = _BAD_XML.sub("", plain(text).strip())
    found = _MONEY.match(text)
    if found:
        amount = float(found.group("n").replace(",", ""))
        return (-amount if found.group("neg") else amount), f'"{found.group("sign")}"#,##0.00'
    found = _PERCENT.match(text)
    if found:
        return round(float(found.group(1)) / 100, 8), "0.##%" if "." in found.group(1) else "0%"
    # "007" and long ids stay as written: turning them into numbers would lose digits.
    if _NUMERIC.match(text) and len(re.sub(r"\D", "", text)) <= 15 and not re.match(r"^-?0\d", text):
        number = text.replace(",", "")
        return (float(number) if "." in number else int(number)), ("#,##0" if "," in text else "General")
    return text, "General"


def to_xlsx(blocks: List[Block], title: str = "") -> bytes:
    """Each table is a sheet, named after the heading above it. A "Total" row adds up its columns
    with real SUM formulas, so it stays right when a number is changed in Excel."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheets: List[Tuple[str, Tuple[Tuple[str, ...], ...]]] = []
    heading = ""
    for block in blocks:
        if block.kind == "heading":
            heading = plain(block.text)
        elif block.kind == "table":
            sheets.append((heading or title, block.rows))
            heading = ""
    if not sheets:
        listed = [plain(b.text) for b in blocks if b.kind in ("bullet", "number")]
        if not listed:
            raise FormatError("There's no table in that, so there's nothing to put in a spreadsheet.")
        sheets.append((heading or title, (("Item",),) + tuple((item,) for item in listed)))

    book = openpyxl.Workbook()
    book.remove(book.active)
    used = set()
    for name, rows in sheets[:20]:
        base = _BAD_SHEET.sub(" ", _BAD_XML.sub("", name)).strip(" '")[:28].strip() or "Sheet"
        label, count = base, 2
        while label.lower() in used:
            label, count = f"{base[:25]} {count}", count + 1
        used.add(label.lower())
        sheet = book.create_sheet(label)
        numeric: Dict[int, List[str]] = {}
        for y, row in enumerate(rows, 1):
            total = y > 2 and y == len(rows) and bool(_TOTAL.match(plain(row[0]).strip()))
            for x, raw in enumerate(row, 1):
                cell = sheet.cell(row=y, column=x)
                value, shown = _value(raw) if y > 1 else (_BAD_XML.sub("", plain(raw)), "General")
                column = numeric.setdefault(x, [])
                if total and x > 1 and column and len(column) == y - 2:
                    letter = get_column_letter(x)
                    cell.value = f"=SUM({letter}2:{letter}{y - 1})"
                    shown = column[0]
                elif isinstance(value, str) and value.startswith("="):
                    cell.value = value
                    if y == 1 or not _FORMULA.fullmatch(value) or value.count("(") != value.count(")"):
                        cell.data_type = "s"                      # words, not a formula
                else:
                    cell.value = value
                    if isinstance(value, str):
                        cell.data_type = "s"
                    elif y > 1:
                        column.append(shown)
                cell.number_format = shown
                cell.alignment = Alignment(wrap_text=isinstance(value, str) and len(str(value)) > 40, vertical="top")
                if y == 1 or total:
                    cell.font = Font(bold=True)
                if y == 1:
                    cell.fill = PatternFill("solid", fgColor="DDEBF7")
        for x in range(1, len(rows[0]) + 1):
            longest = max(len(plain(row[x - 1])) for row in rows)
            sheet.column_dimensions[get_column_letter(x)].width = max(10, min(longest + 3, 50))
        sheet.freeze_panes = "A2"
    book.properties.title = _BAD_XML.sub("", title)[:200]
    book.properties.creator = "JARVIS"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def from_xlsx(path: Path) -> List[Block]:
    import openpyxl

    def shown(cell) -> str:
        value = cell.value
        if value is None:
            return ""
        fmt = cell.number_format or ""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            sign = next((s for s in "$£€" if s in fmt), "")
            if sign:
                return f"{'-' if value < 0 else ''}{sign}{abs(value):,.2f}"
            if "%" in fmt:
                return f"{round(value * 100, 4):g}%"
            return f"{value:,}" if "," in fmt else (f"{value:g}" if isinstance(value, float) else str(value))
        return str(value)

    book = openpyxl.load_workbook(str(path))
    out: List[Block] = []
    for sheet in book.worksheets[:20]:
        rows = [tuple(shown(cell) for cell in row) for row in sheet.iter_rows(max_row=2000, max_col=40)]
        while rows and not any(rows[-1]):
            rows.pop()
        if not rows:
            continue
        width = max((x + 1 for row in rows for x, cell in enumerate(row) if cell), default=1)
        out.append(Block("heading", sheet.title, 1))
        out.append(Block("table", rows=tuple(row[:width] for row in rows)))
    return out


# ===========================================================================
# PDF, printed by the browser already on the PC
# ===========================================================================
_STYLE = ("body{font:11pt Calibri,'Segoe UI',Arial,sans-serif;line-height:1.45;color:#111}"
          "h1{font-size:19pt;margin:0 0 10pt}h2{font-size:14pt;margin:16pt 0 6pt}h3,h4{font-size:12pt;margin:12pt 0 4pt}"
          "p{margin:0 0 9pt;white-space:pre-line}ul,ol{margin:0 0 9pt;padding-left:20pt}li{margin:2pt 0}"
          "table{border-collapse:collapse;margin:4pt 0 12pt;width:100%}td,th{border:1px solid #999;padding:4pt 6pt;"
          "text-align:left;vertical-align:top}th{background:#eee}pre{font:10pt Consolas,monospace;white-space:pre-wrap}"
          "blockquote{margin:0 0 9pt 14pt;font-style:italic}@page{margin:2cm}")


def to_html(blocks: List[Block], title: str = "") -> str:
    """A page of the document with everything escaped: no scripts, nothing loaded from anywhere."""
    def inline(text: str) -> str:
        tags = {"bold": "b", "italic": "i"}
        return "".join(f"<{tags[s]}>{html.escape(w)}</{tags[s]}>" if s else html.escape(w) for w, s in runs_of(text))

    out: List[str] = []
    listed = ""
    for block in blocks:
        wanted = {"bullet": "ul", "number": "ol"}.get(block.kind, "")
        if listed != wanted:
            if listed:
                out.append(f"</{listed}>")
            if wanted:
                out.append(f"<{wanted}>")
            listed = wanted
        if block.kind == "heading":
            out.append(f"<h{block.level}>{inline(block.text)}</h{block.level}>")
        elif wanted:
            box = ";list-style:none" if block.text[:1] in ("☐", "☑") else ""
            out.append(f'<li style="margin-left:{block.level * 16}pt{box}">{inline(block.text)}</li>')
        elif block.kind == "table":
            rows = ["<tr>" + "".join(f"<{'td' if y else 'th'}>{inline(c)}</{'td' if y else 'th'}>" for c in row)
                    + "</tr>" for y, row in enumerate(block.rows)]
            out.append("<table>" + "".join(rows) + "</table>")
        elif block.kind == "code":
            out.append(f"<pre>{html.escape(block.text)}</pre>")
        elif block.kind == "quote":
            out.append(f"<blockquote>{inline(block.text)}</blockquote>")
        elif block.kind == "rule":
            out.append("<hr>")
        else:
            out.append(f"<p>{inline(block.text)}</p>")
    if listed:
        out.append(f"</{listed}>")
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<title>{html.escape(title)}</title><style>{_STYLE}</style></head><body>" + "".join(out) + "</body></html>")


def to_pdf(blocks: List[Block], title: str = "") -> bytes:
    from ..autonomy.browser_check import find_browser

    try:
        browser = find_browser()
    except SystemExit:              # it's a script's helper too, and gives up that way
        browser = ""
    if not browser:
        raise FormatError("Making a PDF needs Edge or Chrome on this PC, and I can't find either. "
                          "I can make it a Word document instead.")
    work = Path(tempfile.mkdtemp(prefix="jarvis-pdf-"))
    try:
        page, made = work / "page.html", work / "page.pdf"
        page.write_text(to_html(blocks, title), encoding="utf-8")
        command = [str(browser), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                   "--disable-extensions", "--disable-sync", "--disable-background-networking",
                   f"--user-data-dir={work / 'profile'}", "--no-pdf-header-footer", f"--print-to-pdf={made}",
                   page.as_uri()]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            subprocess.run(command, timeout=PDF_SECONDS, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=flags, check=False)
        except subprocess.TimeoutExpired:
            raise FormatError("The browser took too long to make the PDF, so nothing was saved.")
        except OSError as exc:
            raise FormatError(f"The browser couldn't be started to make the PDF: {exc}")
        data = _printed(made)
        if not data:
            raise FormatError("The browser didn't produce a PDF, so nothing was saved.")
        return data
    finally:
        # Edge closes a moment after the PDF is written, and holds its profile until then.
        for _ in range(20):
            shutil.rmtree(work, ignore_errors=True)
            if not work.exists():
                break
            time.sleep(0.25)


def _printed(made: Path, seconds: float = PDF_SECONDS) -> bytes:
    """The finished PDF. Edge's command returns at once and the file is written after, so wait for
    a whole one (it ends with %%EOF)."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            data = made.read_bytes()
        except OSError:
            data = b""
        if data.startswith(b"%PDF") and b"%%EOF" in data[-64:]:
            return data
        time.sleep(0.1)
    return b""


# ===========================================================================
def build(kind: str, text: str, title: str = "", author: str = "") -> bytes:
    """The bytes of a real file of this kind."""
    if kind == "md":
        return (text.strip() + "\n").encode("utf-8")
    blocks = blocks_of(text)
    if kind == "docx":
        return to_docx(blocks, title, author)
    if kind == "xlsx":
        return to_xlsx(blocks, title)
    if kind == "pdf":
        return to_pdf(blocks, title)
    if kind == "txt":
        return plain_text(blocks).encode("utf-8")
    raise FormatError(f"I can't make a .{kind} file. I can make " + ", ".join(KINDS.values()) + "s.")


def read(path: Path) -> str:
    """What's in the file now, as Markdown."""
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return markdown_of(from_docx(path))
    if suffix == ".xlsx":
        return markdown_of(from_xlsx(path))
    if suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8", errors="replace")
    raise FormatError(f"I can't read a {suffix or 'nameless'} file back.")
