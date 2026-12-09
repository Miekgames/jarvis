"""Your pages (2.0 section 17: AI-generated application interfaces) -- tools and phrases.

  "make me a page to track my water and sleep", "build me a tracker for my reading",
  "show my pages", "what's on my water page", "add 2 to water" (a counter or number on a page),
  "delete my reading page" (asks first).

The design is the model's, but only from a fixed set of parts, checked before it's kept
(services/custom_pages.py). Not GitHub Pages: that's publish_site in dev_tools.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from ...services import custom_pages
from .registry import ToolRegistry, fail, ok

_MAKE = re.compile(
    r"(?:make|build|create|design|set\s+up)\s+(?:me\s+)?(?:a|an)\s+(?:new\s+)?(?:page|tracker|screen)\s+"
    r"(?:to|so\s+i\s+can|where\s+i\s+can)\s+(?:track|count|log|keep\s+track\s+of|record|tick\s+off)\s+.{2,}"
    r"|(?:make|build|create|design|set\s+up)\s+(?:me\s+)?(?:a|an)\s+(?:new\s+)?(?:page|tracker)\s+for\s+"
    r"(?:tracking|counting|logging|my)\s+.{2,}"
    r"|(?:make|build|create|design|set\s+up)\s+(?:me\s+)?(?:a|an)\s+(?:new\s+)?[\w' -]{2,40}?\s+"
    r"(?:tracker|tracking\s+page|tracker\s+page|log\s+page)",
    re.I)
# Websites and apps are the builder's and GitHub Pages' -- never one of these pages.
_NOT_THESE = re.compile(r"\b(?:web\s*site|web\s*page|site|landing|home\s*page|html|portfolio|online|github|app|"
                        r"login|sign[\s-]?in|blog|store|shop)\b", re.I)
_LIST = re.compile(r"(?:list|what\s+are)\s+(?:me\s+)?(?:all\s+)?my\s+(?:custom\s+)?(?:pages|trackers)"
                   r"|what\s+(?:pages|trackers)\s+(?:do\s+i\s+have|have\s+you\s+made)", re.I)
_SHOW = re.compile(r"(?:what'?s|what\s+is)\s+on\s+(?:my|the)\s+(?P<page>[\w' -]{2,40}?)\s+(?:page|tracker)"
                   r"|show\s+(?:me\s+)?(?:my|the)\s+(?P<page2>[\w' -]{2,40}?)\s+(?:page|tracker)", re.I)
_DELETE = re.compile(r"(?:delete|remove|get\s+rid\s+of)\s+(?:my|the)\s+(?P<page>[\w' -]{2,40}?)\s+(?:page|tracker)",
                     re.I)
_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                 "eight": 8, "nine": 9, "ten": 10}
_ADD = re.compile(
    r"add\s+(?P<n>\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:more\s+)?to\s+"
    r"(?:my\s+|the\s+)?(?P<label>[\w' -]{2,40})", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    return re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)


def page_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Making or listing pages -- phrases that can't mean anything else."""
    said = _said(message)
    if _LIST.fullmatch(said):
        return "my_pages", {}
    if _MAKE.fullmatch(said) and not _NOT_THESE.search(said):
        return "make_page", {"description": said}
    return None


def page_named_said(message: str) -> Optional[Tuple[str, str]]:
    """("my_pages" or "delete_page", name) for "what's on my water page" / "delete my water page".
    Only taken when a page has that name (the caller checks): "show me the home page" is a website."""
    said = _said(message)
    found = _DELETE.fullmatch(said)
    if found:
        return "delete_page", found.group("page").strip()
    found = _SHOW.fullmatch(said)
    if found:
        return "my_pages", (found.group("page") or found.group("page2")).strip()
    return None


def page_add_said(message: str) -> Optional[Tuple[str, float]]:
    """("water", 2) for "add 2 to water"; whether a page has such a part is checked by the caller."""
    found = _ADD.fullmatch(_said(message))
    if found is None:
        return None
    amount = found.group("n").lower()
    number = float(_NUMBER_WORDS[amount]) if amount in _NUMBER_WORDS else float(amount)
    return found.group("label").strip(), number


def described(page: Dict[str, Any]) -> str:
    """A page's parts and what they hold, in words."""
    lines = [f"**{page['title']}**" + (f": {page['description']}" if page.get("description") else "")]
    for part in page["parts"]:
        kind, label = part["kind"], part["label"]
        if kind == "counter":
            lines.append(f"- {label}: {part['value']}" + (f" {part['unit']}" if part.get("unit") else "")
                         + (f" of {part['goal']}" if part.get("goal") else "") + (" today" if part.get("daily") else ""))
        elif kind == "number":
            value = part.get("value")
            lines.append(f"- {label}: " + ("not set" if value is None else f"{value}"
                                           + (f" {part['unit']}" if part.get("unit") else "")))
        elif kind == "checklist":
            done = sum(1 for i in part["items"] if i["done"])
            lines.append(f"- {label}: {done} of {len(part['items'])} ticked"
                         + (": " + ", ".join(("✓ " if i["done"] else "") + i["text"] for i in part["items"][:12])
                            if part["items"] else ""))
        elif kind == "log":
            rows = part.get("rows") or []
            last = rows[-1] if rows else None
            totals = "; ".join(f"{name} total {t['total']}, average {t['average']}"
                               for name, t in (part.get("totals") or {}).items())
            lines.append(f"- {label}: {len(rows)} entr{'y' if len(rows) == 1 else 'ies'}"
                         + (f" (last: {', '.join(f'{k} {v}' for k, v in last.items() if k != 'at')})" if last else "")
                         + (f"; {totals}" if totals else ""))
        else:
            text = part.get("text") or ""
            lines.append(f"- {label}: " + (text[:200] + ("…" if len(text) > 200 else "") if text else "empty"))
    return "\n".join(lines)


def _show_on_screen(page_id: str = "") -> None:
    """Open Your pages on any JARVIS screen, at this page (or the list)."""
    bus.publish("ui.open_panel", {"panel": "mypages"}, source="ui")
    bus.publish("custom_pages.show", {"id": page_id}, source="custom_pages")


def _part_named(page: Dict[str, Any], words: str) -> Optional[Dict[str, Any]]:
    wanted = custom_pages._plain(words)
    if not wanted:
        return page["parts"][0] if len(page["parts"]) == 1 else None
    for part in page["parts"]:
        if custom_pages._plain(part["label"]) == wanted:
            return part
    return next((p for p in page["parts"] if wanted in custom_pages._plain(p["label"]).split()
                 or custom_pages._plain(p["label"]) in wanted), None)


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "make_page",
        "Design and make one of the owner's own pages from a description: a small screen with counters, "
        "numbers, checklists, logs and notes ('make me a page to track my water and sleep', 'build me a "
        "reading tracker'). It appears under Your pages and works on the phone. Not for websites (that's "
        "GitHub Pages) and not for a plain list (that's a checklist).",
        {"type": "object", "properties": {
            "description": {"type": "string", "description": "What the page is for, in the owner's words"},
        }, "required": ["description"]},
        permission="tasks.create",
        category="pages tracker make page screen interface custom",
        timeout=120.0,
    )
    async def make_page(ctx, description: str):
        pages = ctx.get("custom_pages")
        orchestrator = ctx.get("orchestrator")
        if pages is None or orchestrator is None:
            return fail("Your pages aren't available here.")
        try:
            spec = await custom_pages.design(orchestrator.ask, description)
            page = await pages.make(spec)
        except custom_pages.PageError as exc:
            return fail(str(exc))
        parts = ", ".join(f"{p['label']} ({p['kind']})" for p in page["parts"])
        _show_on_screen(page["id"])
        return ok({"page": page}, f"Made “{page['title']}”: {parts}. It's in Your pages (“open my pages”), "
                                  "and you can change it there or by telling me, e.g. “add 1 to "
                                  f"{page['parts'][0]['label'].lower()}”.")

    @registry.add(
        "my_pages",
        "The owner's own pages (made with make_page): list them, or with `page`, what one holds now.",
        {"type": "object", "properties": {
            "page": {"type": "string", "description": "Which page, by name. Empty = list them all."},
        }},
        category="pages tracker list show",
    )
    async def my_pages(ctx, page: str = ""):
        pages = ctx.get("custom_pages")
        if pages is None:
            return fail("Your pages aren't available here.")
        if page:
            found = await pages.find(page)
            if found is None:
                return fail(f"There's no page called “{page}”.")
            whole = await pages.get(found["id"])
            _show_on_screen(whole["id"])
            return ok({"page": whole}, described(whole))
        listed = await pages.all()
        _show_on_screen()
        if not listed:
            return ok({"pages": []}, "You don't have any pages yet. Say “make me a page to track …”.")
        return ok({"pages": listed}, "Your pages: " + ", ".join(p["title"] for p in listed)
                  + ". Say “what's on my … page” to see one.")

    @registry.add(
        "change_page",
        "Change something on one of the owner's pages: add to or set a counter or number, tick, untick, add "
        "or remove a checklist item, add a row to a log (`value` is an object of field: value), or write a "
        "note. op: add, subtract, set, reset, check, uncheck, add_item, remove_item, add_row, remove_row.",
        {"type": "object", "properties": {
            "page": {"type": "string", "description": "The page's name"},
            "part": {"type": "string", "description": "The part's name on that page"},
            "op": {"type": "string", "enum": ["add", "subtract", "set", "reset", "check", "uncheck", "add_item",
                                              "remove_item", "add_row", "remove_row"]},
            "value": {"description": "A number, an item's text, a note, or {field: value} for a log row"},
        }, "required": ["page", "op"]},
        permission="tasks.create",
        category="pages tracker change add log tick counter",
    )
    async def change_page(ctx, page: str, op: str, part: str = "", value: Any = None):
        pages = ctx.get("custom_pages")
        if pages is None:
            return fail("Your pages aren't available here.")
        found = await pages.find(page)
        if found is None:
            return fail(f"There's no page called “{page}”.")
        whole = await pages.get(found["id"])
        chosen = _part_named(whole, part)
        if chosen is None:
            return fail(f"“{whole['title']}” has no part called “{part}”. Its parts: "
                        + ", ".join(p["label"] for p in whole["parts"]) + ".")
        try:
            done = await pages.act(whole["id"], chosen["id"], op, value)
        except custom_pages.PageError as exc:
            return fail(str(exc))
        return ok({"page": done}, done["said"] + ".")

    @registry.add(
        "delete_page",
        "Delete one of the owner's pages and everything entered on it. Asks first.",
        {"type": "object", "properties": {
            "page": {"type": "string", "description": "The page's name"},
        }, "required": ["page"]},
        permission="tasks.create",
        risk="high",                         # what was entered goes with it: asks, as it says
        confirm_summary=lambda a: f"Delete the page “{a.get('page', '')}” and everything entered on it?",
        category="pages tracker delete remove",
    )
    async def delete_page(ctx, page: str):
        pages = ctx.get("custom_pages")
        if pages is None:
            return fail("Your pages aren't available here.")
        found = await pages.find(page)
        if found is None:
            return fail(f"There's no page called “{page}”.")
        gone = await pages.delete(found["id"])
        audit = ctx.get("audit")
        if audit is not None:
            await audit.record("custom_page.deleted", subject=gone["title"], detail={"id": gone["id"]})
        return ok(gone, f"Deleted the page “{gone['title']}”.")
