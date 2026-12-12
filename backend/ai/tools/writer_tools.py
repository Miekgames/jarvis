"""Documents JARVIS writes (2.0.3) -- tools and phrases.

  "write me a letter to my landlord about the broken heating"   "make a Word doc with a camping packing list"
  "make a spreadsheet of my monthly bills"   "write a packing list as a PDF"   "save that as a Word doc"
  "make a text file that says: gate code is on the fridge"      (exactly those words)
  "add sunscreen to the packing list doc"   "change the landlord letter so it's more formal"
  "undo the last change to the landlord letter"   "open the landlord letter"
  "save the landlord letter as a PDF"   "what documents have you made?"

The files are real ones in the owner's documents folder: documents/writer.py.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from ...documents import formats
from ...documents.writer import DocumentError
from .registry import ToolRegistry, fail, ok

_KIND = (r"(?:(?P<xlsx{n}>excel\s+(?:spread\s?sheet|sheet|file|doc(?:ument)?)|(?:excel\s+)?spread\s?sheet(?:\s+file)?|"
         r"xlsx(?:\s+file)?)"
         r"|(?P<pdf{n}>pdf(?:\s+(?:file|doc(?:ument)?))?)"
         r"|(?P<txt{n}>text\s+(?:file|doc(?:ument)?)|txt(?:\s+file)?)"
         r"|(?P<md{n}>markdown\s+(?:file|doc(?:ument)?))"
         r"|(?P<docx{n}>(?:(?:microsoft\s+)?word\s+)?doc(?:ument|x)?(?:\s+file)?|word\s+file))")
_VERB = r"(?:write|make|create|draft|type(?:\s+up)?|generate|start|put\s+together|prepare)"
_LOOK = r"(?:(?:new|quick|short|simple|blank|basic|long|detailed|formal|nice|proper|one[- ]page)\s+){0,2}"
_CALLED = r"(?:\s*,?\s*(?:called|named|titled)\s+[\"“']?(?P<title{n}>[^\"”]{{2,80}}?)[\"”']?)"

# "Make a Word doc about …": the word after it has to lead into what's in it, so "make a document
# scanner app" is still something to build.
_MAKE = re.compile(
    r"(?:" + _VERB + r")\s+(?:me\s+|us\s+)?(?:a|an|the|another)\s+" + _LOOK + _KIND.format(n="")
    + r"(?:\s*,?\s*(?:called|named|titled)\s+[\"“']?(?P<title>[^\"”:]{2,80}?)[\"”']?)?"
    r"(?:\s*,?\s*(?P<exact>(?:that\s+(?:just\s+)?says|which\s+says|saying|with\s+the\s+(?:words|text))\s*:?)\s*(?P<words>.+)"
    r"|\s*,?\s*(?P<lead>about|for|with|of|on|that|to|listing|comparing|explaining|showing|tracking|from|covering|"
    r"which|outlining|describing)\s+(?P<what>.+)|\s*:\s*(?P<what2>.+))?", re.I | re.S)
_AS = re.compile(
    r"(?:" + _VERB + r"|give)\s+(?:me\s+|us\s+)?(?P<what>.{4,}?)\s*,?\s+(?:(?:and\s+)?(?:save|put)\s+it\s+)?(?:as|in|into|to)\s+"
    r"(?:a\s+|an\s+)?(?:new\s+)?" + _KIND.format(n="") + r"(?:\s+format)?" + _CALLED.format(n="") + "?", re.I | re.S)
# Things that are a document whatever you call the file.
_PAPER = re.compile(
    r"(?:" + _VERB + r")\s+(?:me\s+|us\s+)?(?P<what>(?:a|an|my)\s+(?:[\w'-]+\s+){0,3}?"
    r"(?:letter|r[eé]sum[eé]|cv|essay|invoice|itinerary|meeting\s+agenda)\b(?P<rest>.*))", re.I | re.S)
_NOT_PAPER = re.compile(r"\b(?:app|tool|website|site|program|script|generator|builder|maker|template\s+engine|tracker|game|"
                        r"reminder|email|e-mail|3\s?-?d)\b", re.I)
_SAVE_THAT = re.compile(
    r"(?:save|put|turn|make|export|write|type)\s+(?:that|this|it|(?:your|the)\s+(?:last\s+)?(?:answer|reply|message))"
    r"\s*(?:up\s+)?(?:as|in|into|to)?\s*(?:a\s+|an\s+)?(?:new\s+)?" + _KIND.format(n="") + _CALLED.format(n="") + "?", re.I)
_LIST = re.compile(
    r"(?:what|which)\s+(?:documents|docs|files)\s+(?:have\s+you|did\s+you)\s+(?:made?|written|write|created?)(?:\s+(?:for\s+)?me)?"
    r"|(?:show|list|open)\s+(?:me\s+)?(?:all\s+)?(?:the\s+)?(?:documents|docs)\s+(?:you(?:'ve|\s+have)?|jarvis)\s+"
    r"(?:made|wrote|written|created)(?:\s+(?:for\s+)?me)?", re.I)

# One that's already there. It has to be called a document of some sort ("the packing list" alone is a checklist).
_SORT = r"(?:doc(?:ument)?|word\s+doc(?:ument)?|word\s+file|letter|spread\s?sheet|excel\s+(?:sheet|file)|pdf|text\s+file|file|"\
        r"essay|r[eé]sum[eé]|cv|invoice|itinerary|agenda)"
_ONE = r"(?:the|my|that|this)\s+(?P<which>(?:[\w'&-]+\s+){0,6}?" + _SORT + r")"
_NAMED: Tuple[Tuple[str, "re.Pattern"], ...] = (
    ("undo_document_change", re.compile(
        r"undo\s+(?:the\s+|that\s+|your\s+)?(?:last\s+)?(?:change|edit)s?\s+(?:to|in|on)\s+" + _ONE
        + r"|put\s+" + _ONE.replace("<which>", "<which2>") + r"\s+back(?:\s+(?:how|the\s+way)\s+it\s+was)?", re.I)),
    ("convert_document", re.compile(
        r"(?:save|export|turn|convert|make|copy)\s+" + _ONE + r"\s+(?:as|to|into|in)?\s*(?:a\s+|an\s+)?"
        + _KIND.format(n="_to"), re.I)),
    ("delete_file", re.compile(r"(?:delete|bin|trash|get\s+rid\s+of)\s+" + _ONE, re.I)),
    ("open_document", re.compile(r"(?P<verb>open|show|pull\s+up|bring\s+up)\s+(?:me\s+)?" + _ONE
                                 + r"(?P<where>\s+in\s+(?:its|the)\s+folder)?(?:\s+(?:up|again))?", re.I)),
    ("change_document", re.compile(
        r"(?P<add>add|put)\s+(?P<what>.{2,}?)\s+(?:to|in|into|on|onto)\s+" + _ONE
        + r"|(?P<cut>remove|delete|take|cut)\s+(?P<what2>.{2,}?)\s+(?:out\s+of|from|off)\s+"
        + _ONE.replace("<which>", "<which2>")
        + r"|(?:change|edit|update|fix|rewrite|revise|reword)\s+" + _ONE.replace("<which>", "<which3>")
        + r"\s*(?:so\s+(?:that\s+)?|to\s+|and\s+|:|,|-|with\s+)\s*(?P<change>.{2,})"
        + r"|make\s+" + _ONE.replace("<which>", "<which4>")
        + r"\s+(?P<how>(?:a\s+(?:bit|little)\s+|much\s+)?(?:(?:more|less)\s+[\w-]+|short\w*|long\w*|friendl\w*|simpl\w*|"
          r"polite\w*|formal|clear\w*|warm\w*|firm\w*|nic\w+)(?:\s+and\s+[\w ]{2,30})?)", re.I | re.S)),
)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("’", "'").split(" ")).strip()
    said = re.sub(r"^(?:hey\s+)?(?:jarvis[,:]?\s+)?(?:(?:ok(?:ay)?|so|and|also|now)[,]?\s+)*", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?|i\s+(?:want|need)\s+you\s+to\s+|"
                  r"i'?d\s+like\s+you\s+to\s+|help\s+me\s+)+", "", said, flags=re.I)
    said = re.sub(r"^i\s+(?:need|want)\s+(?=an?\s)", "make ", said, flags=re.I)
    return re.sub(r"[\s?.!]*(?:,?\s*(?:please|for\s+me|thanks|thank\s+you))*[\s?.!]*$", "", said, flags=re.I)


def _kind(found, suffix: str = "") -> str:
    groups = found.groupdict()
    return next((kind for kind in ("xlsx", "pdf", "txt", "md", "docx") if groups.get(kind + suffix)), "docx")


def document_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Asking for a new document, in words that can't mean anything else."""
    said = _said(message)
    if not said or len(said) > 6000:
        return None
    if _LIST.fullmatch(said):
        return "my_documents", {}
    found = _SAVE_THAT.fullmatch(said)
    if found:
        return "create_document", {"from_last_reply": True, "kind": _kind(found),
                                   "title": (found.group("title") or "").strip()}
    found = _MAKE.fullmatch(said)
    if found:
        title = (found.group("title") or "").strip()
        if found.group("exact"):
            return "create_document", {"what": found.group("words").strip().strip("\"“”"), "kind": _kind(found),
                                       "title": title, "exact": True}
        lead, what = (found.group("lead") or "").lower(), (found.group("what") or found.group("what2") or "").strip()
        if lead in ("that", "which", "for", "to", "from", "listing", "comparing", "explaining", "showing", "tracking",
                    "covering", "outlining", "describing") and what:
            what = f"a document {lead} {what}" if _kind(found) != "xlsx" else f"a spreadsheet {lead} {what}"
        if what or title:
            return "create_document", {"what": what or title, "kind": _kind(found), "title": title}
        return "create_document", {"what": "", "kind": _kind(found), "title": ""}
    found = _AS.fullmatch(said)
    if found and not _NOT_PAPER.search(found.group("what")) and \
            not re.fullmatch(r"(?:that|this|it|(?:a|the|my)\s+\w+)", found.group("what").strip(), re.I):
        return "create_document", {"what": found.group("what").strip(), "kind": _kind(found),
                                   "title": (found.group("title") or "").strip()}
    found = _PAPER.fullmatch(said)
    if found and not _NOT_PAPER.search(found.group("what")):
        return "create_document", {"what": found.group("what").strip(), "kind": "docx", "title": ""}
    return None


def document_named_said(message: str) -> Optional[Tuple[str, str, Dict[str, Any]]]:
    """(tool, which document, the rest): only taken when JARVIS made a document by that name."""
    said = _said(message)
    if not said or len(said) > 1500:
        return None
    for tool, pattern in _NAMED:
        found = pattern.fullmatch(said)
        if not found:
            continue
        g = found.groupdict()
        which = next((g[k] for k in ("which", "which2", "which3", "which4") if g.get(k)), "").strip()
        extra: Dict[str, Any] = {}
        if tool == "convert_document":
            extra = {"kind": _kind(found, "_to")}
        elif tool == "open_document":
            extra = {"show": bool(g.get("where"))}
        elif tool == "change_document":
            if g.get("add"):
                extra = {"change": f"Add this: {g['what'].strip()}"}
            elif g.get("cut"):
                extra = {"change": f"Remove this: {g['what2'].strip()}"}
            else:
                extra = {"change": (g.get("change") or f"Make it {g.get('how')}").strip()}
        return tool, which, extra
    return None


async def document_match(message: str, writer) -> Optional[Tuple[str, Dict[str, Any]]]:
    """A phrase about a document JARVIS made, checked against the ones there are."""
    named = document_named_said(message)
    if named is None or writer is None:
        return None
    tool, which, extra = named
    item = await writer.find(which)
    if item is None:
        return None
    if re.fullmatch(_SORT, which, re.I) and not _lately(item):
        return None                     # "the document", long after the last one: not necessarily that one
    if tool == "delete_file":
        return tool, {"path": item["path"]}
    return tool, {"document": item["title"], **extra}


def _lately(item: Dict[str, Any], hours: float = 12) -> bool:
    try:
        changed = datetime.fromisoformat(str(item["changed_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return False
    changed = changed if changed.tzinfo else changed.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - changed).total_seconds() < hours * 3600


def _links(item: Dict[str, Any]) -> Dict[str, Any]:
    """A Download button under the answer: how a phone gets the file."""
    return {"links": [{"label": "Download", "url": f"/api/documents/made/{item['id']}/file"}]}


def preview(text: str, kind: str, most: int = 420) -> str:
    blocks = formats.blocks_of(text)
    if kind == "xlsx":
        tables = [b.rows for b in blocks if b.kind == "table"]
        if tables:
            rows = sum(len(t) - 1 for t in tables)
            return f"{rows} row{'s' if rows != 1 else ''}: {', '.join(formats.plain(c) for c in tables[0][0] if c)}."
    plain = formats.plain_text(blocks).strip()
    if len(plain) <= most:
        return "> " + plain.replace("\n", "\n> ")
    cut = plain[:most].rsplit(" ", 1)[0].rstrip(" ,.;:")
    return "> " + cut.replace("\n", "\n> ") + " …"


def _to_fill(missing) -> str:
    if not missing:
        return ""
    return "\n\nI left these for you to fill in: " + ", ".join(missing) + "."


def register(registry: ToolRegistry) -> None:

    def _writer(ctx):
        writer = ctx.get("document_writer")
        if writer is None:
            raise DocumentError("Writing documents isn't available here.")
        return writer

    async def _find(ctx, words: str):
        writer = _writer(ctx)
        item = await writer.find(words)
        if item is None:
            there = [d["title"] for d in await writer.list() if d["exists"]]
            raise DocumentError((f"I haven't made a document called “{words}”." if words else "I haven't made any documents yet.")
                                + (f" There's {', '.join(there[:8])}." if there else " Say “write me a letter to …”."))
        return writer, item

    @registry.add(
        "create_document",
        "Write a document and save it as a real file in the owner's documents folder: a Word document (default), "
        "an Excel spreadsheet, a PDF or a text file. Use for 'write me a letter to...', 'make a Word doc about...', "
        "'make a spreadsheet of...', 'save that as a document'. Never overwrites a file.",
        {"type": "object", "properties": {
            "what": {"type": "string", "description": "What it should be about, with every detail the owner gave; "
                                                      "or the exact words when exact is true"},
            "kind": {"type": "string", "enum": ["docx", "xlsx", "pdf", "txt", "md"],
                     "description": "docx (Word) unless they asked for a spreadsheet (xlsx), PDF or text file"},
            "title": {"type": "string", "description": "What to call it, if they said"},
            "exact": {"type": "boolean", "description": "Save exactly the words in 'what' instead of writing about them"},
            "from_last_reply": {"type": "boolean", "description": "Save your previous answer in this conversation as it is"},
        }},
        permission="files.write",
        category="create write make document word doc letter spreadsheet excel pdf text file save essay resume",
        timeout=600.0,
    )
    async def create_document(ctx, what: str = "", kind: str = "docx", title: str = "", exact: bool = False,
                              from_last_reply: bool = False):
        try:
            writer = _writer(ctx)
            if from_last_reply:
                orchestrator, conversation = ctx.get("orchestrator"), ctx.get("conversation_id")
                last = (await orchestrator._last_reply(conversation)).strip() if orchestrator is not None else ""
                if last.startswith((WROTE, CHANGED)):
                    item = await writer.find("")            # "save it as a PDF", straight after writing it
                    if item is not None and item["kind"] != kind:
                        return await convert_document(ctx, "", kind)
                if not last:
                    return fail("There's no answer of mine in this conversation to save yet. Tell me what the document "
                                "should say, e.g. “make a Word doc with a packing list for camping”.")
                what, exact = last, True
            if not (what or "").strip():
                return fail("What should it say? Tell me in one go, e.g. “make a Word doc with a packing list for "
                            "camping” or “write a letter to my landlord about the heating”.")
            item = await writer.create(what, kind, title, exact)
        except DocumentError as exc:
            return fail(str(exc))
        return ok({"id": item["id"], "path": item["path"], "fill_in": item["gaps"]},
                  f"{WROTE} **{item['name']}** and saved it in {item['folder']}.\n\n{preview(item['text'], item['kind'])}"
                  f"{_to_fill(item['gaps'])}", **_links(item))

    @registry.add(
        "change_document",
        "Change a document JARVIS wrote: add, remove or reword something ('add sunscreen to the packing list doc', "
        "'make the landlord letter more formal'). Starts from what's in the file now and keeps the version before.",
        {"type": "object", "properties": {
            "document": {"type": "string", "description": "Words from its name; empty for the latest one"},
            "change": {"type": "string", "description": "What to change"},
        }, "required": ["change"]},
        permission="files.write",
        category="change edit update add document word doc letter spreadsheet rewrite",
        timeout=600.0,
    )
    async def change_document(ctx, change: str, document: str = ""):
        try:
            writer, item = await _find(ctx, document)
            item = await writer.change(item["id"], change)
        except DocumentError as exc:
            return fail(str(exc))
        return ok({"id": item["id"], "path": item["path"], "fill_in": item["gaps"]},
                  f"{CHANGED} **{item['name']}**. It now starts:\n\n{preview(item['text'], item['kind'], 300)}"
                  f"{_to_fill(item['gaps'])}\n\nSay “undo the last change to the {item['title']} doc” to put it back.",
                  **_links(item))

    @registry.add(
        "undo_document_change",
        "Put a document JARVIS wrote back to the version before its last change.",
        {"type": "object", "properties": {"document": {"type": "string", "description": "Words from its name"}}},
        permission="files.write",
        category="undo document change back version",
    )
    async def undo_document_change(ctx, document: str = ""):
        try:
            writer, item = await _find(ctx, document)
            item = await writer.undo(item["id"])
        except DocumentError as exc:
            return fail(str(exc))
        return ok({"id": item["id"], "path": item["path"]}, f"**{item['name']}** is back to how it was before the "
                                                            "last change.", **_links(item))

    @registry.add(
        "convert_document",
        "Save a copy of a document JARVIS wrote as another kind of file ('save the landlord letter as a PDF'). "
        "The original stays.",
        {"type": "object", "properties": {
            "document": {"type": "string", "description": "Words from its name; empty for the latest one"},
            "kind": {"type": "string", "enum": ["docx", "xlsx", "pdf", "txt", "md"]},
        }, "required": ["kind"]},
        permission="files.write",
        category="convert save export document pdf word copy",
        timeout=180.0,
    )
    async def convert_document(ctx, document: str = "", kind: str = "pdf"):
        try:
            writer, item = await _find(ctx, document)
            if item["kind"] == kind:
                return fail(f"“{item['name']}” is already a {formats.KINDS.get(kind, kind)}.")
            text = await asyncio.to_thread(writer.text_of, item)
            made = await writer.create(text, kind, item["title"], exact=True)
        except DocumentError as exc:
            return fail(str(exc))
        return ok({"id": made["id"], "path": made["path"]},
                  f"Saved **{made['name']}** in {made['folder']}. The {formats.KINDS[item['kind']]} is still there too.",
                  **_links(made))

    @registry.add(
        "open_document",
        "Open a document JARVIS wrote on the PC, or show it in its folder.",
        {"type": "object", "properties": {
            "document": {"type": "string", "description": "Words from its name; empty for the latest one"},
            "show": {"type": "boolean", "description": "Show it in its folder instead"},
        }},
        permission="apps.launch",
        category="open show document letter spreadsheet doc made wrote",
    )
    async def open_document(ctx, document: str = "", show: bool = False):
        from . import browser_data_tools as opener

        try:
            _, item = await _find(ctx, document)
        except DocumentError as exc:
            return fail(str(exc))
        if Path(item["path"]).suffix.lower() in opener.RUNNABLE:
            return fail("That isn't a document any more, so I haven't opened it.")
        try:
            await asyncio.get_event_loop().run_in_executor(None, opener._open_file, item["path"], bool(show))
        except OSError as exc:
            return fail(f"Windows couldn't open it: {exc}", **_links(item))
        return ok({"path": item["path"]}, f"{'Showing' if show else 'Opened'} **{item['name']}** "
                                          f"{'in its folder ' if show else ''}on the PC.", **_links(item))

    @registry.add(
        "my_documents",
        "List the documents JARVIS has written for the owner, newest first, and open the Documents screen.",
        {"type": "object", "properties": {}},
        permission="files.read",
        category="documents made written list letters spreadsheets",
    )
    async def my_documents(ctx):
        try:
            listed = await _writer(ctx).list()
        except DocumentError as exc:
            return fail(str(exc))
        bus.publish("ui.open_panel", {"panel": "documents"}, source="ui")
        if not listed:
            return ok({"documents": []}, "I haven't written any documents yet. Say “write me a letter to …” or “make a "
                                         "spreadsheet of …”.")
        lines = [f"- **{d['name']}** in {d['folder']}" + ("" if d["exists"] else " (not there any more)")
                 for d in listed[:12]]
        more = f"\n…and {len(listed) - 12} more on the Documents screen." if len(listed) > 12 else ""
        return ok({"documents": [{"title": d["title"], "path": d["path"], "there": d["exists"]} for d in listed[:40]]},
                  "Documents I've written for you, newest first:\n" + "\n".join(lines) + more)


WROTE = "I've written"
CHANGED = "I've changed"
