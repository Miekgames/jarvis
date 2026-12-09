"""Your pages: small screens JARVIS makes from a description (2.0 section 17: AI-generated
application interfaces). Not to be confused with services/pages.py, which publishes to GitHub Pages.

"make me a page to track my water and sleep" -> a page with a water counter that starts again
each day and a sleep log with hours. The model only chooses from five kinds of part and fills in
their labels -- it never writes code -- and what it gives back is checked strictly before
anything is kept:

  counter    a number you add to: "glasses of water" (+1), optionally per day, with a goal
  number     one number you set: "savings", "weight"
  checklist  items to tick off
  log        rows you add, with up to five fields (numbers or text) and the date
  note       free text

Pages live in the database, encrypted like notes, work the same on the phone, and are changed
from their panel or by saying so ("add 2 to water"). Every change is announced as
"custom_pages.changed" so an open panel and the conversation agree.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.events import bus
from ..core.util import new_id, now_iso

KINDS = ("counter", "number", "checklist", "log", "note")
MOST_PARTS = 8
MOST_PAGES = 50
MOST_ITEMS = 60
MOST_ROWS = 500
MOST_FIELDS = 5
MOST_NOTE = 5000


class PageError(ValueError):
    pass


def _words(value: Any, most: int, what: str, required: bool = True) -> str:
    text = " ".join(str(value or "").replace("\n", " ").split())[:most]
    if required and not text:
        raise PageError(f"{what} is missing.")
    return text


def _whole(value: Any, low: int, high: int, default: Optional[int]) -> Optional[int]:
    if value in (None, ""):
        return default
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def clean_spec(raw: Any) -> Dict[str, Any]:
    """A page's design, checked and tidied; PageError if it can't be used."""
    if not isinstance(raw, dict):
        raise PageError("A page's design must be a JSON object.")
    parts_in = raw.get("parts") if isinstance(raw.get("parts"), list) else raw.get("widgets")
    if not isinstance(parts_in, list) or not parts_in:
        raise PageError("A page needs at least one part.")
    parts: List[Dict[str, Any]] = []
    seen = set()
    for index, part in enumerate(parts_in[:MOST_PARTS], 1):
        if not isinstance(part, dict):
            continue
        kind = str(part.get("kind") or part.get("type") or "").strip().lower()
        if kind not in KINDS:
            continue
        label = _words(part.get("label") or part.get("name"), 60, "A part's name")
        if label.lower() in seen:
            continue
        seen.add(label.lower())
        clean: Dict[str, Any] = {"id": f"p{index}", "kind": kind, "label": label}
        if kind == "counter":
            clean["step"] = _whole(part.get("step"), 1, 1000, 1)
            clean["goal"] = _whole(part.get("goal"), 1, 1_000_000, None)
            clean["unit"] = _words(part.get("unit"), 20, "", required=False)
            clean["daily"] = bool(part.get("daily", part.get("per_day", False)))
        elif kind == "number":
            clean["unit"] = _words(part.get("unit"), 20, "", required=False)
        elif kind == "checklist":
            items = part.get("items") if isinstance(part.get("items"), list) else []
            clean["items"] = [t for t in (_words(i, 120, "", required=False) for i in items[:MOST_ITEMS]) if t]
        elif kind == "log":
            fields_in = part.get("fields") if isinstance(part.get("fields"), list) else []
            fields, names = [], set()
            for field in fields_in[:MOST_FIELDS]:
                if isinstance(field, str):
                    field = {"name": field, "type": "text"}
                if not isinstance(field, dict):
                    continue
                name = _words(field.get("name") or field.get("label"), 30, "", required=False)
                if not name or name.lower() in names:
                    continue
                names.add(name.lower())
                kind_of = str(field.get("type") or "text").lower()
                fields.append({"name": name, "type": "number" if kind_of in ("number", "int", "float", "integer")
                               else "text"})
            if not fields:
                fields = [{"name": "Entry", "type": "text"}]
            clean["fields"] = fields
        parts.append(clean)
    if not parts:
        raise PageError("None of the page's parts is a kind JARVIS can show (" + ", ".join(KINDS) + ").")
    return {"title": _words(raw.get("title"), 60, "The page's name"),
            "description": _words(raw.get("description"), 200, "", required=False),
            "parts": parts}


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _number(value: Any) -> float:
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        raise PageError(f"“{value}” isn't a number.")
    if number != number or abs(number) > 1e12:
        raise PageError(f"“{value}” isn't a number JARVIS can keep.")
    return number


def _shown(number: float) -> Any:
    return int(number) if float(number).is_integer() else round(number, 2)


def view(spec: Dict[str, Any], data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Each part with what it holds now (a daily counter reads 0 on a new day)."""
    out = []
    for part in spec["parts"]:
        held = data.get(part["id"]) or {}
        shown = dict(part)
        if part["kind"] == "counter":
            value = held.get("value", 0)
            if part.get("daily") and held.get("day") != _today():
                value = 0
            shown["value"] = _shown(value)
        elif part["kind"] == "number":
            shown["value"] = held.get("value")
        elif part["kind"] == "checklist":
            done = set(held.get("done") or [])
            items = held.get("items") if isinstance(held.get("items"), list) else part.get("items", [])
            shown["items"] = [{"text": t, "done": t in done} for t in items]
        elif part["kind"] == "log":
            rows = held.get("rows") or []
            shown["rows"] = rows[-MOST_ROWS:]
            totals = {}
            for field in part["fields"]:
                if field["type"] == "number":
                    numbers = [r[field["name"]] for r in rows if isinstance(r.get(field["name"]), (int, float))]
                    if numbers:
                        totals[field["name"]] = {"total": _shown(sum(numbers)),
                                                 "average": _shown(sum(numbers) / len(numbers))}
            shown["totals"] = totals
        elif part["kind"] == "note":
            shown["text"] = held.get("text", "")
        out.append(shown)
    return out


def change(spec: Dict[str, Any], data: Dict[str, Any], part_id: str, op: str, value: Any = None) -> str:
    """Apply one change to `data` in place; returns what was done, in words."""
    part = next((p for p in spec["parts"] if p["id"] == part_id), None)
    if part is None:
        raise PageError("That page has no such part.")
    held = dict(data.get(part_id) or {})
    kind, label = part["kind"], part["label"]
    if kind == "counter":
        current = held.get("value", 0)
        if part.get("daily") and held.get("day") != _today():
            current = 0
        if op in ("add", "subtract"):
            amount = _number(value) if value not in (None, "") else part.get("step", 1)
            current = current + (amount if op == "add" else -amount)
            current = max(current, 0)          # a count of things stops at none; a "number" can go below
        elif op == "set":
            current = _number(value)
        elif op == "reset":
            current = 0
        else:
            raise PageError(f"A counter can be added to, set or reset, not “{op}”.")
        held.update({"value": _shown(current), "day": _today()})
        said = f"{label}: {_shown(current)}" + (f" {part['unit']}" if part.get("unit") else "") + (
            f" of {part['goal']}" if part.get("goal") else "") + (" today" if part.get("daily") else "")
    elif kind == "number":
        if op == "reset":
            held["value"] = None
            said = f"{label} cleared"
        elif op in ("set", "add", "subtract"):
            amount = _number(value)
            base = held.get("value") or 0
            held["value"] = _shown(amount if op == "set" else base + (amount if op == "add" else -amount))
            said = f"{label}: {held['value']}" + (f" {part['unit']}" if part.get("unit") else "")
        else:
            raise PageError(f"A number can be set, added to or cleared, not “{op}”.")
    elif kind == "checklist":
        items = list(held.get("items") if isinstance(held.get("items"), list) else part.get("items", []))
        done = set(held.get("done") or [])
        text = _words(value, 120, "The item", required=op not in ("reset",))
        match = next((i for i in items if i.lower() == text.lower()), None) if text else None
        if op == "add_item":
            if match:
                raise PageError(f"“{match}” is already on {label}.")
            if len(items) >= MOST_ITEMS:
                raise PageError(f"{label} already has {MOST_ITEMS} items.")
            items.append(text)
            said = f"Added “{text}” to {label}"
        elif op in ("check", "uncheck", "remove_item"):
            if match is None:
                raise PageError(f"“{text}” isn't on {label}.")
            if op == "check":
                done.add(match)
                said = f"Ticked off “{match}”"
            elif op == "uncheck":
                done.discard(match)
                said = f"Unticked “{match}”"
            else:
                items.remove(match)
                done.discard(match)
                said = f"Took “{match}” off {label}"
        elif op == "reset":
            done = set()
            said = f"Unticked everything on {label}"
        else:
            raise PageError(f"A checklist item can be added, ticked, unticked or removed, not “{op}”.")
        held.update({"items": items, "done": sorted(done & set(items))})
    elif kind == "log":
        rows = list(held.get("rows") or [])
        if op == "add_row":
            given = value if isinstance(value, dict) else {}
            row: Dict[str, Any] = {"at": now_iso()}
            for field in part["fields"]:
                raw = given.get(field["name"])
                if raw in (None, ""):
                    continue
                row[field["name"]] = _shown(_number(raw)) if field["type"] == "number" else _words(raw, 200, "")
            if len(row) == 1:
                raise PageError("Fill in at least one field.")
            rows.append(row)
            rows = rows[-MOST_ROWS:]
            said = f"Added to {label}: " + ", ".join(f"{k} {v}" for k, v in row.items() if k != "at")
        elif op == "remove_row":
            index = _whole(value, -10_000, 10_000, None)
            if index is None or not -len(rows) <= index < len(rows):
                raise PageError("There's no such row.")
            rows.pop(index)
            said = f"Removed a row from {label}"
        else:
            raise PageError(f"A log takes new rows or removes them, not “{op}”.")
        held["rows"] = rows
    else:   # note
        if op not in ("set", "reset"):
            raise PageError(f"A note can be written or cleared, not “{op}”.")
        held["text"] = "" if op == "reset" else str(value or "")[:MOST_NOTE]
        said = f"Saved {label}" if held["text"] else f"Cleared {label}"
    data[part_id] = held
    return said


# ----------------------------------------------------------------------
# designing one from words
# ----------------------------------------------------------------------
DESIGN_SYSTEM = (
    "You design one small page for a personal assistant app. Reply with ONLY a JSON object, no prose. "
    "Shape: {\"title\": str, \"description\": str, \"parts\": [ ... at most 8 ... ]}. Each part is one of:\n"
    "{\"kind\": \"counter\", \"label\": str, \"step\": int, \"unit\": str, \"goal\": int or null, \"daily\": bool}"
    " -- a number you add to; daily=true starts again at 0 each day\n"
    "{\"kind\": \"number\", \"label\": str, \"unit\": str} -- one number you set\n"
    "{\"kind\": \"checklist\", \"label\": str, \"items\": [str]} -- things to tick off\n"
    "{\"kind\": \"log\", \"label\": str, \"fields\": [{\"name\": str, \"type\": \"number\" or \"text\"}]}"
    " -- rows added over time, dated automatically, at most 5 fields\n"
    "{\"kind\": \"note\", \"label\": str} -- free text\n"
    "Use only what the request needs; keep labels short and plain. No code, no HTML."
)


def parse_design(reply: str) -> Dict[str, Any]:
    """The JSON object in a model's reply, checked."""
    text = (reply or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise PageError("The design came back without a page in it.")
    try:
        raw = json.loads(text[start:end + 1])
    except ValueError:
        raise PageError("The design came back garbled.")
    return clean_spec(raw)


async def design(ask: Callable[..., Awaitable[str]], description: str) -> Dict[str, Any]:
    """Ask the model for a design, once more if the first reply can't be used."""
    wanted = _words(description, 500, "What the page is for")
    last = ""
    for attempt in range(2):
        prompt = f"Design a page for this request: {wanted}"
        if last:
            prompt += f"\nYour last reply couldn't be used ({last}). Reply with the JSON object only."
        try:
            reply = await ask(prompt, system=DESIGN_SYSTEM, purpose="fast", temperature=0.2)
        except Exception as exc:      # no model answered: say so, don't try again
            raise PageError(f"No AI model could design the page just now ({str(exc)[:160]}). "
                            "Try again once one is running.") from exc
        try:
            return parse_design(reply)
        except PageError as exc:
            last = str(exc)
    raise PageError(f"I couldn't design that page ({last}). Try saying what to count, list or keep track of.")


# ----------------------------------------------------------------------
class CustomPages:
    def __init__(self, db):
        self.db = db

    async def _row(self, page_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM custom_pages WHERE id = ?", (page_id,))
        if row is None:
            raise KeyError("There's no such page.")
        return row

    @staticmethod
    def _out(row: Dict[str, Any]) -> Dict[str, Any]:
        spec = json.loads(row["spec"])
        data = json.loads(row["data"] or "{}")
        return {"id": row["id"], "title": spec["title"], "description": spec.get("description", ""),
                "parts": view(spec, data), "created_at": row["created_at"], "updated_at": row["updated_at"]}

    async def all(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM custom_pages ORDER BY updated_at DESC")
        out = []
        for row in rows:
            try:
                page = self._out(row)
            except (ValueError, KeyError):
                continue
            out.append({"id": page["id"], "title": page["title"], "description": page["description"],
                        "parts": len(page["parts"]), "updated_at": page["updated_at"]})
        return out

    async def get(self, page_id: str) -> Dict[str, Any]:
        return self._out(await self._row(page_id))

    async def make(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        spec = clean_spec(spec)
        count = await self.db.fetch_value("SELECT COUNT(*) FROM custom_pages", default=0)
        if int(count or 0) >= MOST_PAGES:
            raise PageError(f"There are {MOST_PAGES} pages already; delete one first.")
        page_id, now = new_id("cpg"), now_iso()
        await self.db.execute("INSERT INTO custom_pages (id, title, spec, data, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                              (page_id, spec["title"], json.dumps(spec), "{}", now, now))
        bus.publish("custom_pages.changed", {"id": page_id}, source="custom_pages")
        return await self.get(page_id)

    async def act(self, page_id: str, part_id: str, op: str, value: Any = None) -> Dict[str, Any]:
        row = await self._row(page_id)
        spec, data = json.loads(row["spec"]), json.loads(row["data"] or "{}")
        said = change(spec, data, part_id, op, value)
        await self.db.execute("UPDATE custom_pages SET data = ?, updated_at = ? WHERE id = ?",
                              (json.dumps(data), now_iso(), page_id))
        bus.publish("custom_pages.changed", {"id": page_id}, source="custom_pages")
        return {**await self.get(page_id), "said": said}

    async def delete(self, page_id: str) -> Dict[str, Any]:
        row = await self._row(page_id)
        await self.db.execute("DELETE FROM custom_pages WHERE id = ?", (page_id,))
        bus.publish("custom_pages.changed", {"id": page_id, "deleted": True}, source="custom_pages")
        return {"id": page_id, "title": json.loads(row["spec"])["title"]}

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        """The page whose name fits these words best, if one fits well enough."""
        wanted = _plain(words)
        best, score = None, 0.0
        for page in await self.all():
            name = _plain(page["title"])
            ratio = 1.0 if name == wanted or (wanted and wanted in name.split()) else \
                SequenceMatcher(None, name, wanted).ratio()
            if ratio > score:
                best, score = page, ratio
        return best if best is not None and score >= 0.6 else None

    async def find_part(self, words: str, kinds=KINDS) -> Optional[Dict[str, Any]]:
        """{"page": page, "part": part} for the part (on any page) whose name fits these words."""
        wanted = _plain(words)
        if not wanted:
            return None
        best, score = None, 0.0
        for summary in await self.all():
            page = await self.get(summary["id"])
            for part in page["parts"]:
                if part["kind"] not in kinds:
                    continue
                name = _plain(part["label"])
                ratio = 1.0 if name == wanted else 0.9 if wanted in name.split() or name in wanted.split() \
                    else SequenceMatcher(None, name, wanted).ratio()
                if ratio > score:
                    best, score = {"page": page, "part": part}, ratio
        return best if best is not None and score >= 0.75 else None


def _plain(words: str) -> str:
    text = re.sub(r"\b(?:my|the|a|an|page|tracker|counter|log|list)\b", " ", (words or "").lower())
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())
