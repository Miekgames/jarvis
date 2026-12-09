"""The owner's knowledge graph: people, projects, events, files and memories, joined up.

"What do you know about Sam?", "what's connected to the Brightwater project?",
"Sam works on the board game app". Everything JARVIS already keeps -- lasting
memories, contacts, calendar events, projects (and the folders they live in),
goals -- becomes a node, and what links them becomes an edge, each edge
saying where it came from. The owner can add links by saying them.

What's in it is built from data the owner can already see and delete; the
graph adds the joins, not new secrets. Names in memories are picked out by
the local model once per memory (and redone when the memory changes);
everything else is read directly from its table or folder.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso, truncate

logger = logging.getLogger("jarvis.graph")

KINDS = ("person", "project", "event", "file", "memory", "place", "organisation", "topic", "goal", "note")
_KIND_WORDS = {"organization": "organisation", "org": "organisation", "company": "organisation",
               "product": "project", "app": "project", "game": "project", "brand": "project",
               "location": "place", "city": "place", "thing": "topic", "idea": "topic"}
EXTRACT = (
    "List the people, projects (apps, games, brands, products), organisations and places named in "
    "this note about the owner, and how each relates to the owner or to each other. Reply with JSON "
    'only: {"things": [{"name": "...", "kind": "person|project|organisation|place|topic"}], '
    '"links": [{"from": "...", "relation": "...", "to": "..."}]}. Use "owner" for the owner. '
    "Only names actually written in the note; an empty list if none.\n\nNote: "
)


def key_of(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s'-]", " ", (name or "").lower()).split())


def kind_of(kind: str) -> str:
    kind = (kind or "").strip().lower()
    kind = _KIND_WORDS.get(kind, kind)
    return kind if kind in KINDS else "topic"


def parse_extraction(answer: str) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """The model's JSON, forgiving of fences and chatter; nothing invented on failure."""
    m = re.search(r"\{.*\}", answer or "", re.S)
    if not m:
        return [], []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return [], []
    things = [{"name": str(t.get("name", "")).strip(), "kind": kind_of(str(t.get("kind", "")))}
              for t in data.get("things") or [] if isinstance(t, dict) and str(t.get("name", "")).strip()]
    links = [{"from": str(l.get("from", "")).strip(), "relation": str(l.get("relation", "")).strip()[:60],
              "to": str(l.get("to", "")).strip()}
             for l in data.get("links") or [] if isinstance(l, dict)]
    return things[:12], [l for l in links if l["from"] and l["to"] and l["relation"]][:12]


_RELATION = re.compile(
    r"^(?P<a>.+?)\s+(?P<rel>is\s+my|is\s+the|is\s+a|is\s+an|works?\s+(?:on|at|for|with)|lives?\s+in|"
    r"belongs?\s+to|is\s+part\s+of|is\s+for|owns|made|built|runs|manages|leads|knows|is\s+in)\s+(?P<b>.+)$", re.I)


def link_said(text: str) -> Optional[Tuple[str, str, str]]:
    """'Sam works on the board game app' -> ('Sam', 'works on', 'board game app')."""
    said = " ".join((text or "").strip().rstrip(".!").split())
    m = _RELATION.match(said)
    if not m:
        return None
    a, rel, b = m.group("a").strip(), m.group("rel").lower(), m.group("b").strip()
    b = re.sub(r"^(?:the|a|an|my)\s+", "", b, flags=re.I)
    if len(a) > 60 or len(b) > 80 or a.lower() in ("it", "this", "that", "he", "she", "they"):
        return None
    return a, " ".join(rel.split()), b


class KnowledgeGraph:
    def __init__(self, db, settings, orchestrator=None):
        self.db = db
        self.settings = settings
        self.orchestrator = orchestrator

    # -- nodes and edges -------------------------------------------------
    async def node(self, kind: str, name: str, detail: str = "", source: str = "", ref: str = "") -> Dict[str, Any]:
        kind, key = kind_of(kind), key_of(name)
        if not key:
            raise ValueError("A thing needs a name.")
        row = await self.db.fetch_one("SELECT * FROM kg_nodes WHERE kind = ? AND key = ?", (kind, key))
        now = now_iso()
        if row:
            if (detail and detail != row["detail"]) or (ref and ref != row["ref"]):
                await self.db.execute("UPDATE kg_nodes SET detail = ?, ref = ?, updated_at = ? WHERE id = ?",
                                      (detail or row["detail"], ref or row["ref"], now, row["id"]))
            return dict(await self.db.fetch_one("SELECT * FROM kg_nodes WHERE id = ?", (row["id"],)))
        node_id = new_id("kg")
        await self.db.execute(
            "INSERT INTO kg_nodes (id, kind, name, key, detail, source, ref, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (node_id, kind, name.strip()[:120], key, truncate(detail, 1000), source, ref, now, now))
        return dict(await self.db.fetch_one("SELECT * FROM kg_nodes WHERE id = ?", (node_id,)))

    async def link(self, src: str, relation: str, dst: str, source: str = "") -> None:
        if src == dst:
            return
        await self.db.execute(
            "INSERT OR IGNORE INTO kg_edges (id, src, dst, relation, source, created_at) VALUES (?,?,?,?,?,?)",
            (new_id("kge"), src, dst, " ".join(relation.lower().split())[:60], source, now_iso()))

    async def owner(self) -> Dict[str, Any]:
        name = getattr(self.settings, "OWNER_NAME", "") or "You"
        return await self.node("person", name, "the owner", "jarvis", "owner")

    async def find(self, name: str) -> List[Dict[str, Any]]:
        """Nodes these words name: exact, then contained, best first."""
        key = key_of(name)
        if not key:
            return []
        if key in ("me", "myself", "i", "owner"):
            return [await self.owner()]
        exact = await self.db.fetch_all("SELECT * FROM kg_nodes WHERE key = ? AND kind != 'memory'", (key,))
        if exact:
            return [dict(r) for r in exact]
        like = await self.db.fetch_all(
            "SELECT * FROM kg_nodes WHERE kind != 'memory' AND (key LIKE ? OR ? LIKE '%' || key || '%') "
            "ORDER BY length(key) LIMIT 5", (f"%{key}%", key))
        return [dict(r) for r in like if len(r["key"]) >= 3]

    async def neighbours(self, node_id: str, limit: int = 40) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT e.relation, e.source, n.*, 'out' AS direction FROM kg_edges e JOIN kg_nodes n ON n.id = e.dst "
            "WHERE e.src = ? UNION ALL "
            "SELECT e.relation, e.source, n.*, 'in' AS direction FROM kg_edges e JOIN kg_nodes n ON n.id = e.src "
            "WHERE e.dst = ? LIMIT ?", (node_id, node_id, limit))
        return [dict(r) for r in rows]

    async def about(self, name: str) -> Optional[Dict[str, Any]]:
        found = await self.find(name)
        if not found:
            return None
        node = found[0]
        links = await self.neighbours(node["id"])
        # One step further for the things it's tied to (Sam -> game app -> its folder).
        second: List[Dict[str, Any]] = []
        for link in links[:8]:
            if link["kind"] in ("project", "person", "organisation"):
                for far in await self.neighbours(link["id"], 6):
                    if far["id"] != node["id"]:
                        second.append({"via": link["name"], **far})
        return {"node": node, "links": links, "further": second[:20], "others": found[1:]}

    async def stats(self) -> Dict[str, Any]:
        kinds = await self.db.fetch_all("SELECT kind, COUNT(*) AS n FROM kg_nodes GROUP BY kind")
        edges = await self.db.fetch_value("SELECT COUNT(*) FROM kg_edges", default=0)
        return {"nodes": {r["kind"]: r["n"] for r in kinds}, "links": int(edges or 0)}

    async def forget_link(self, a: str, b: str) -> int:
        left, right = await self.find(a), await self.find(b)
        if not left or not right:
            return 0
        return await self.db.execute(
            "DELETE FROM kg_edges WHERE (src = ? AND dst = ?) OR (src = ? AND dst = ?)",
            (left[0]["id"], right[0]["id"], right[0]["id"], left[0]["id"]))

    # -- what the owner says ---------------------------------------------
    async def say_link(self, a: str, relation: str, b: str) -> Dict[str, Any]:
        """The owner stating a fact: 'Sam works on the board game app'."""
        left = (await self.find(a) or [None])[0] or await self.node(_guess_kind(a, relation, "from"), a, source="owner")
        right = (await self.find(b) or [None])[0] or await self.node(_guess_kind(b, relation, "to"), b, source="owner")
        await self.link(left["id"], relation, right["id"], "owner")
        return {"from": left, "relation": relation, "to": right}

    # -- building from what JARVIS already keeps -------------------------
    async def rebuild(self, use_model: bool = True, limit_model_calls: int = 25) -> Dict[str, int]:
        counts = {"projects": 0, "contacts": 0, "events": 0, "memories": 0, "goals": 0}
        me = await self.owner()
        for row in await self.db.fetch_all("SELECT * FROM projects"):
            node = await self.node("project", row["name"], row["description"], "projects", row["id"])
            await self.link(me["id"], "works on", node["id"], "projects")
            counts["projects"] += 1
        workspace = Path(getattr(self.settings, "DATA_DIR", ".")) / "projects"
        if workspace.is_dir():
            for folder in sorted(workspace.iterdir()):
                if not folder.is_dir():
                    continue
                name = re.sub(r"-\d{8}-\d{4}$", "", folder.name).replace("-", " ")
                node = await self.node("project", name, f"built by JARVIS in {folder}", "projects", str(folder))
                where = await self.node("file", folder.name, str(folder), "projects", str(folder))
                await self.link(node["id"], "lives in", where["id"], "projects")
                await self.link(me["id"], "asked for", node["id"], "projects")
                counts["projects"] += 1
        for row in await self.db.fetch_all("SELECT * FROM contacts"):
            person = await self.node("person", row["name"], ", ".join(x for x in (row["email"], row["phone"]) if x),
                                     "contacts", row["id"])
            await self.link(me["id"], "knows", person["id"], "contacts")
            if row["organization"]:
                org = await self.node("organisation", row["organization"], source="contacts")
                await self.link(person["id"], "works at", org["id"], "contacts")
            counts["contacts"] += 1
        for row in await self.db.fetch_all("SELECT * FROM calendar_events ORDER BY start_at DESC LIMIT 300"):
            event = await self.node("event", row["title"], f"{row['start_at'][:16]} {row['location']}".strip(),
                                    "calendar", row["id"])
            await self.link(me["id"], "attends", event["id"], "calendar")
            try:
                attendees = json.loads(row["attendees"] or "[]")
            except ValueError:
                attendees = []
            for who in attendees[:20]:
                name = who.get("name") or who.get("email") if isinstance(who, dict) else str(who)
                if name:
                    person = await self.node("person", name, source="calendar")
                    await self.link(person["id"], "attends", event["id"], "calendar")
            if row["location"]:
                place = await self.node("place", row["location"], source="calendar")
                await self.link(event["id"], "at", place["id"], "calendar")
            counts["events"] += 1
        try:
            goals = await self.db.fetch_all("SELECT * FROM goals")
        except Exception:
            goals = []
        for row in goals:
            goal = await self.node("goal", truncate(row["objective"], 100), row["status"], "goals", row["id"])
            await self.link(me["id"], "is aiming for", goal["id"], "goals")
            counts["goals"] += 1
        counts["memories"] = await self._from_memories(me, use_model, limit_model_calls)
        return counts

    async def _from_memories(self, me: Dict[str, Any], use_model: bool, budget: int) -> int:
        done = 0
        # A memory that's no longer true ("lived in Chicago") leaves the graph; it's history now.
        for old in await self.db.fetch_all(
                "SELECT n.id FROM kg_nodes n JOIN memory m ON m.id = n.ref"
                " WHERE n.kind = 'memory' AND m.status != 'current'"):
            await self.db.execute("DELETE FROM kg_edges WHERE src = ? OR dst = ?", (old["id"], old["id"]))
            await self.db.execute("DELETE FROM kg_nodes WHERE id = ?", (old["id"],))
        for row in await self.db.fetch_all(
                "SELECT * FROM memory WHERE status = 'current' ORDER BY updated_at DESC LIMIT 500"):
            existing = await self.db.fetch_one("SELECT * FROM kg_nodes WHERE kind = 'memory' AND ref = ?", (row["id"],))
            # Picked up and never confirmed reads differently from what the owner said.
            relation = "remembered" if row.get("confirmed", 1) else "assumed"
            if existing and existing["source"] == f"memory@{row['updated_at']}":
                await self._owner_edge(me["id"], existing["id"], relation)
                continue
            node = await self.node("memory", truncate(row["value"], 100) + f" #{row['id'][-6:]}",
                                   row["value"], f"memory@{row['updated_at']}", row["id"])
            if existing and existing["id"] != node["id"]:
                await self.db.execute("DELETE FROM kg_nodes WHERE id = ?", (existing["id"],))
            await self.db.execute("UPDATE kg_nodes SET source = ? WHERE id = ?",
                                  (f"memory@{row['updated_at']}", node["id"]))
            await self._owner_edge(me["id"], node["id"], relation)
            # Names already known are linked without asking the model.
            known = await self.db.fetch_all("SELECT id, name, key FROM kg_nodes WHERE kind NOT IN ('memory', 'file')")
            text = key_of(row["value"])
            for thing in known:
                if len(thing["key"]) >= 3 and re.search(rf"\b{re.escape(thing['key'])}\b", text) and thing["id"] != me["id"]:
                    await self.link(node["id"], "mentions", thing["id"], "memory")
            if use_model and self.orchestrator is not None and done < budget:
                await self._extract(row["value"], node, me)
            done += 1
        return done

    async def _owner_edge(self, me_id: str, node_id: str, relation: str) -> None:
        """The owner -> memory link, as "remembered" (confirmed) or "assumed" -- one of them."""
        await self.db.execute("DELETE FROM kg_edges WHERE src = ? AND dst = ? AND relation IN ('remembered', 'assumed')"
                              " AND relation != ?", (me_id, node_id, relation))
        await self.link(me_id, relation, node_id, "memory")

    async def _extract(self, text: str, memory_node: Dict[str, Any], me: Dict[str, Any]) -> None:
        try:
            answer = await self.orchestrator.ask(EXTRACT + text, purpose="fast")
        except Exception:
            return
        things, links = parse_extraction(answer)
        made: Dict[str, Dict[str, Any]] = {"owner": me}
        for thing in things:
            if key_of(thing["name"]) in ("owner", "user", "the user", "me"):
                continue
            if key_of(thing["name"]) not in key_of(text):
                continue                                  # only names that are really in the note
            node = await self.node(thing["kind"], thing["name"], source="memory")
            made[key_of(thing["name"])] = node
            await self.link(memory_node["id"], "mentions", node["id"], "memory")
        for link in links:
            a = made.get(key_of(link["from"])) or (me if key_of(link["from"]) in ("owner", "user") else None)
            b = made.get(key_of(link["to"])) or (me if key_of(link["to"]) in ("owner", "user") else None)
            if a and b:
                await self.link(a["id"], link["relation"], b["id"], "memory")


def _guess_kind(name: str, relation: str, side: str) -> str:
    rel = relation.lower()
    if side == "from" and re.match(r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?$", name.strip()):
        return "person"
    if side == "to":
        if rel.startswith("works at") or rel.startswith("works for"):
            return "organisation"
        if rel.startswith("lives in") or rel == "is in":
            return "place"
        if rel.startswith("works on") or rel in ("made", "built", "runs", "manages", "leads"):
            return "project"
        if rel in ("is my",):
            return "topic"
        if re.match(r"[A-Z][a-z]+$", name.strip()) and rel in ("knows", "works with"):
            return "person"
    if re.search(r"\b(?:app|game|site|website|project|bot|tool|brand)\b", name, re.I):
        return "project"
    return "topic"


def describe_about(found: Dict[str, Any]) -> str:
    node = found["node"]
    head = f"**{node['name']}** ({node['kind']})" + (f": {node['detail']}" if node["detail"] and node["kind"] != "memory" else "")
    lines = [head]
    for link in found["links"][:25]:
        if link["kind"] == "memory":
            label = "assumed, not confirmed" if link.get("relation") == "assumed" else "remembered"
            lines.append(f"- {label}: {truncate(link['detail'] or link['name'], 160)}")
        elif link["direction"] == "out":
            lines.append(f"- {link['relation']} **{link['name']}** ({link['kind']})")
        else:
            lines.append(f"- **{link['name']}** ({link['kind']}) {link['relation']} this")
    further = [f for f in found["further"] if f["kind"] != "memory"][:8]
    if further:
        lines.append("Further out: " + "; ".join(f"{f['via']} → {f['relation']} {f['name']}" for f in further))
    if len(lines) == 1:
        lines.append("Nothing is linked to it yet.")
    return "\n".join(lines)
