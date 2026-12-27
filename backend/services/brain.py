"""The second brain: capture anything, find it again, and keep the day moving.

Four habits, each one thing to say:

  * **Capture** -- "note: the wifi box is in the hall cupboard", "idea: a
    sock-sorting app", "I need to email the landlord tomorrow at 3",
    "brain dump: …". Filed at once as a note, tagged, joined to the people
    and projects it mentions; a to-do becomes an open loop, and a time in it
    becomes a reminder.
  * **Recall** -- "what did I say about Sam's birthday?", "what was that app
    idea?". Searched across notes, open loops, lasting memories, past
    conversations, checklists and research, answered with where and when.
  * **Open loops** -- "what's on my plate?", "done with the landlord email".
    Nothing said-to-do quietly falls out of sight.
  * **Rhythm** -- a morning brief and an evening wrap-up (and a Sunday
    review) arrive by themselves; the evening one becomes the day's journal.

Everything is built from rows the owner can see and delete, and the briefs
are put together from those rows, not imagined by a model.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ..core.util import clock as say_clock, new_id, now_iso, parse_iso, truncate

logger = logging.getLogger("orion.brain")

KINDS = ("note", "idea", "todo", "journal")
DEFAULT_RHYTHM = {"morning": "08:00", "evening": "21:00", "weekly": "sun 18:00"}
# A line in the journal, after its time as clock() writes it: "10:05 PM", "10 PM" on the hour, "noon", "22:05".
_JOURNAL_LINE = re.compile(r"-\s+(?:noon|midnight|\d{1,2}:\d{2}(?:\s[AP]M)?|\d{1,2}\s[AP]M)\s+(.+)")
LAST_EVENING = "brain_last_evening"            # what the last nightly brief said, for "only what changed"
_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "for", "with", "about", "my", "me", "i",
         "what", "did", "do", "say", "said", "that", "this", "was", "is", "it", "you", "your", "we", "our",
         "when", "where", "which", "who", "how", "have", "has", "had", "note", "notes", "noted", "idea", "thing",
         "tell", "told", "mention", "mentioned", "remember", "last", "week", "time", "from", "any", "some", "be",
         "there", "can", "could", "would", "should", "brain", "search", "check", "again", "know"}


def words_of(text: str) -> List[str]:
    out = []
    for word in re.findall(r"[a-z0-9][a-z0-9'.-]*", (text or "").lower()):
        word = word.strip(".'-")
        if len(word) > 2 and word not in _STOP:
            out.append(word[:-2] if word.endswith("'s") else word)
    return list(dict.fromkeys(out))


def title_of(text: str, limit: int = 60) -> str:
    first = re.split(r"(?<=[.!?])\s|\n", (text or "").strip(), maxsplit=1)[0]
    first = first.strip(" .:;-")
    return (first[: limit - 1] + "…") if len(first) > limit else (first or "Note")


def tags_of(text: str) -> List[str]:
    return [t.lower() for t in re.findall(r"(?<!\w)#([\w-]{2,30})", text or "")]


def split_dump(text: str) -> List[str]:
    """A brain dump into its separate thoughts: lines, bullets, or '; '."""
    parts = re.split(r"\n+|;\s+|\s+-\s+(?=[A-Za-z])|(?<=[.!?])\s+(?=[A-Z])", text or "")
    return [p.strip(" -*•\t") for p in parts if len(p.strip(" -*•\t")) >= 3]


class Brain:
    def __init__(self, db, notes, settings_store, orchestrator=None, reminders=None, graph=None,
                 services: Optional[Dict[str, Any]] = None):
        self.db = db
        self.notes = notes
        self.settings_store = settings_store
        self.orchestrator = orchestrator
        self.reminders = reminders
        self.graph = graph
        self.services = services if services is not None else {}

    # -- capture ---------------------------------------------------------------
    async def capture(self, text: str, kind: str = "note", source: str = "") -> Dict[str, Any]:
        text = (text or "").strip()
        if len(text) < 2:
            raise ValueError("What should I note down?")
        kind = kind if kind in KINDS else "note"
        if kind == "journal":
            note = await self.notes.journal_append(text)
            return {"kind": "journal", "note": note, "loop": None, "reminder": None, "links": []}
        tags = sorted(set(tags_of(text)) | {kind})
        note = await self.notes.create(title_of(text), text, tags, kind="note" if kind == "todo" else kind)
        loop, reminder = None, None
        if kind == "todo":
            loop, reminder = await self._open_loop(text, note["id"], source)
        links = await self._link(note, text)
        return {"kind": kind, "note": note, "loop": loop, "reminder": reminder, "links": links}

    async def dump(self, text: str, source: str = "") -> List[Dict[str, Any]]:
        """Many thoughts at once: each filed as what it is."""
        from ..ai.tools.brain_tools import classify

        made = []
        for piece in split_dump(text)[:40]:
            kind, body = classify(piece)
            made.append(await self.capture(body, kind or ("todo" if _looks_todo(piece) else "note"), source))
        return made

    async def _open_loop(self, text: str, note_id: str, source: str):
        from ..scheduler.phrases import parse

        due, reminder = "", None
        # "...tomorrow at 10, remind me at 8 to iron my shirt": the reminder is
        # at 8, not at the first time in the sentence.
        asked = re.search(r"\bremind\s+me\s+(?P<when>(?:at|on|in|by|tomorrow|tonight|this|next)\b.*)", text, re.I)
        when_text = asked.group("when") if asked else text
        when = parse(when_text)
        if when is None and asked:
            when_text, when = text, parse(text)
        if when is not None and when.kind == "once" and when.run_at is not None and self.reminders is not None:
            try:
                reminder = await self.reminders.add(text, when_text)
                due = when.run_at.astimezone().isoformat(timespec="minutes")
            except Exception:
                logger.debug("no reminder for the loop", exc_info=True)
        loop_id = new_id("loop")
        await self.db.execute(
            "INSERT INTO open_loops (id, text, note_id, due_at, reminder_id, source, created_at) VALUES (?,?,?,?,?,?,?)",
            (loop_id, text, note_id, due, (reminder or {}).get("id", ""), source, now_iso()))
        return await self.loop(loop_id), reminder

    async def _link(self, note: Dict[str, Any], text: str) -> List[str]:
        """Join the note to the people and projects it names (knowledge graph)."""
        if self.graph is None:
            return []
        try:
            from ..intelligence.graph import key_of

            known = await self.db.fetch_all(
                "SELECT id, name, key, kind FROM kg_nodes WHERE kind IN ('person', 'project', 'organisation', 'place')")
            low = f" {key_of(text)} "
            hits = [k for k in known if len(k["key"]) >= 3 and f" {k['key']} " in low]
            if not hits:
                return []
            node = await self.graph.node("note", note["title"], text[:500], "brain", note["id"])
            for hit in hits[:8]:
                await self.graph.link(node["id"], "mentions", hit["id"], "brain")
            return [h["name"] for h in hits[:8]]
        except Exception:
            logger.debug("note not linked", exc_info=True)
            return []

    # -- open loops --------------------------------------------------------------
    async def loop(self, loop_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM open_loops WHERE id = ?", (loop_id,))
        return dict(row) if row else {}

    async def open_loops(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT * FROM open_loops WHERE status = 'open' ORDER BY (due_at = ''), due_at, created_at LIMIT ?",
            (limit,))
        return [dict(r) for r in rows]

    async def find_loop(self, words: str) -> Optional[Dict[str, Any]]:
        wanted = words_of(words)
        if not wanted:
            return None
        scored = []
        for loop in await self.open_loops(200):
            have = set(words_of(loop["text"]))
            hits = sum(1 for w in wanted if w in have or any(h.startswith(w[:5]) for h in have if len(w) >= 5))
            if hits:
                scored.append((hits / len(wanted), loop))
        scored.sort(key=lambda s: -s[0])
        if scored and scored[0][0] >= 0.5 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][1]
        return None

    async def close_loop(self, loop_id: str, status: str = "done") -> Dict[str, Any]:
        await self.db.execute("UPDATE open_loops SET status = ?, done_at = ? WHERE id = ?",
                              (status, now_iso(), loop_id))
        loop = await self.loop(loop_id)
        if loop.get("reminder_id") and self.reminders is not None and status == "done":
            try:
                await self.reminders.cancel(loop["reminder_id"])
            except Exception:
                pass
        return loop

    # -- recall ------------------------------------------------------------------
    async def gather(self, question: str, limit: int = 14) -> List[Dict[str, Any]]:
        """Everything the owner has kept that bears on the question, best first."""
        words = words_of(question)
        if not words:
            return []
        found: List[Dict[str, Any]] = []

        def add(kind: str, text: str, when: str, where: str = "") -> None:
            low = (text or "").lower()
            hits = sum(1 for w in words if w in low)
            if hits:
                found.append({"kind": kind, "text": truncate(" ".join(text.split()), 400), "when": when,
                              "where": where, "score": hits / len(words) + _recency(when)})

        likes = [f"%{w}%" for w in words[:6]]
        any_like = " OR ".join(["lower({col}) LIKE ?"] * len(likes))
        for row in await self.db.fetch_all(
                "SELECT id, title, body, kind, updated_at FROM notes WHERE archived = 0 AND ("
                + any_like.format(col="title || ' ' || reveal(body)") + ") ORDER BY updated_at DESC LIMIT 80", likes):
            add(row["kind"], f"{row['title']}: {row['body']}", row["updated_at"], f"note {row['id']}")
        for row in await self.db.fetch_all(
                "SELECT text, status, created_at FROM open_loops WHERE " + any_like.format(col="text") + " LIMIT 40", likes):
            add("to-do" + ("" if row["status"] == "open" else f" ({row['status']})"), row["text"], row["created_at"])
        for row in await self.db.fetch_all(
                "SELECT value, updated_at, status FROM memory WHERE " + any_like.format(col="reveal(value)")
                + " LIMIT 40", likes):
            # "Where did I use to live?" -- history answers that, labelled as no longer true.
            status = row.get("status") or "current"
            add("memory" if status == "current" else f"memory, no longer current ({status})",
                row["value"], row["updated_at"])
        try:
            # "When did I start at Acme?" -- the timeline knows the day.
            for row in await self.db.fetch_all(
                    "SELECT title, detail, happened_on, kind FROM timeline WHERE "
                    + any_like.format(col="reveal(title) || ' ' || reveal(detail)")
                    + " ORDER BY happened_on DESC LIMIT 40", likes):
                add(f"timeline ({row['kind']})", f"{row['title']} {row['detail']}".strip(), row["happened_on"])
        except Exception:
            pass
        # Every conversation, however old: what was said is the record.
        since = (datetime.now(timezone.utc) - timedelta(days=3650)).isoformat()
        for row in await self.db.fetch_all(
                "SELECT text, role, created_at, conversation_id FROM messages WHERE created_at >= ? AND role = 'user' "
                "AND text != '' AND (" + any_like.format(col="reveal(text)") + ") ORDER BY created_at DESC LIMIT 120",
                [since] + likes):
            add("you said", row["text"], row["created_at"], f"conversation {row['conversation_id']}")
        try:
            for row in await self.db.fetch_all(
                    "SELECT i.text, c.title, i.created_at FROM checklist_items i JOIN checklists c ON c.id = i.checklist_id "
                    "WHERE " + any_like.format(col="i.text || ' ' || c.title") + " LIMIT 40", likes):
                add("checklist", f"{row['title']}: {row['text']}", row["created_at"])
        except Exception:
            pass
        try:
            for row in await self.db.fetch_all(
                    "SELECT question, summary, updated_at FROM research_projects WHERE "
                    + any_like.format(col="reveal(question) || ' ' || reveal(summary)") + " LIMIT 20", likes):
                add("research", f"{row['question']}: {row['summary']}", row["updated_at"])
        except Exception:
            pass
        found.sort(key=lambda f: -f["score"])
        seen, out = set(), []
        for item in found:
            key = item["text"][:120]
            if key not in seen:
                seen.add(key)
                out.append(item)
        return out[:limit]

    async def ask(self, question: str) -> Dict[str, Any]:
        items = await self.gather(question)
        if not items:
            return {"answer": "", "items": []}
        listing = "\n".join(f"[{i + 1}] ({_day(item['when'])}, {item['kind']}) {item['text']}"
                            for i, item in enumerate(items))
        answer = ""
        if self.orchestrator is not None:
            try:
                answer = (await self.orchestrator.ask(
                    "These are things the owner noted, said or kept, newest and best matches first. Answer "
                    "their question from these only, briefly, saying when (the date) and citing like [2]. If "
                    f"they don't answer it, say so plainly.\n\nQuestion: {question}\n\n{listing}",
                    purpose="fast")).strip()
            except Exception:
                answer = ""
        return {"answer": answer, "items": items}

    async def context_for(self, message: str, limit: int = 3) -> str:
        """Notes that plainly bear on what's being said, for the model's context."""
        words = words_of(message)
        if len(words) < 1:
            return ""
        likes = [f"%{w}%" for w in words[:5]]
        rows = await self.db.fetch_all(
            "SELECT title, body, updated_at FROM notes WHERE archived = 0 AND kind != 'journal' AND ("
            + " OR ".join(["lower(title || ' ' || reveal(body)) LIKE ?"] * len(likes)) + ") ORDER BY updated_at DESC LIMIT 30",
            likes)
        scored = []
        for row in rows:
            low = f"{row['title']} {row['body']}".lower()
            hits = sum(1 for w in words if w in low)
            if hits >= min(2, len(words)):
                scored.append((hits, row))
        scored.sort(key=lambda s: -s[0])
        if not scored:
            return ""
        lines = [f"- ({_day(r['updated_at'])}) {truncate(' '.join((r['title'] + ': ' + r['body']).split()), 220)}"
                 for _, r in scored[:limit]]
        return "From the owner's own notes (use if relevant; say it's from their notes):\n" + "\n".join(lines)

    # -- the daily rhythm ------------------------------------------------------------
    async def morning(self) -> str:
        now = datetime.now().astimezone()
        parts = [f"☀️ **Good morning. {_long_day(now)}**"]
        weather = self.services.get("weather")
        if weather is not None:
            try:
                current = await weather.current()
                if current.get("ok"):
                    parts.append(f"🌤️ {current['summary']}")
            except Exception:
                pass
        calendar = self.services.get("calendar")
        if calendar is not None:
            try:
                events = await calendar.upcoming(limit=6, hours=16)
                if events:
                    parts.append("📅 " + "; ".join(f"{e['title']} at {_clock(e['start_at'])}" for e in events))
            except Exception:
                pass
        countdowns = self.services.get("countdowns")
        if countdowns is not None:
            try:
                from .countdowns import brief_line

                line = brief_line(await countdowns.list(), now.date())
                if line:
                    parts.append(line)
            except Exception:
                logger.debug("countdowns unavailable for the brief", exc_info=True)
        parts.extend(await self._personal_lines())
        reminders = await self._reminders_between(now, now.replace(hour=23, minute=59))
        if reminders:
            parts.append("⏰ Today: " + "; ".join(reminders[:6]))
        loops = await self.open_loops(8)
        if loops:
            rows = [f"- {truncate(l['text'], 90)}" + (f" (due {_when(l['due_at'])})" if l["due_at"] else "")
                    for l in loops[:5]]
            more = f" and {len(loops) - 5} more" if len(loops) > 5 else ""
            parts.append(f"📋 On your plate ({len(loops)}{more}):\n" + "\n".join(rows))
        goals = self.services.get("life_goals")
        if goals is not None:
            try:
                from .life_goals import describe as goal_line

                attention = await goals.needing_attention()
                if attention:
                    rows = [goal_line(g) + (f" · nothing logged for {g['quiet_days']} days" if g["quiet_days"] >= 14 else "")
                            for g in attention[:3]]
                    parts.append("🎯 Goals that need you:\n" + "\n".join(f"- {r}" for r in rows))
            except Exception:
                logger.debug("goals unavailable for the brief", exc_info=True)
        repeating = self.services.get("loops")
        if repeating is not None:
            try:
                running = [l for l in await repeating.list() if not l["paused"]]
                if running:
                    parts.append("🔁 Loops: " + ", ".join(truncate(l["what"], 40) for l in running[:5]))
            except Exception:
                pass
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday = [n for n in await self._notes_between(midnight - timedelta(days=1), midnight)
                     if n["kind"] != "journal"]
        ideas = [n for n in yesterday if n["kind"] == "idea"]
        if yesterday:
            parts.append(f"🧠 Yesterday you noted {len(yesterday)} thing{'s' if len(yesterday) != 1 else ''}"
                         + (f", including the idea “{truncate(ideas[0]['title'], 70)}”" if ideas else "") + ".")
        try:
            from .self_check import brief_line as broken_line

            broken = await broken_line(self.db, now)           # only when something stopped working
            if broken:
                parts.append(broken)
        except Exception:
            logger.debug("the self-check is unavailable for the brief", exc_info=True)
        old = await self._resurface(now)
        if old:
            parts.append(f"💭 From {_day(old['created_at'])}: “{truncate(old['title'], 90)}”")
        parts.append("Say “note: …” any time to add to your brain.")
        return "\n\n".join(parts)

    async def evening(self, keep: bool = True, changes_only: bool = False) -> str:
        """The day in a few lines. `changes_only` (the scheduled one each night, 2.1): what's open is said
        as what changed since last night's, and a line that's the same as last night's is left out."""
        now = datetime.now().astimezone()
        last = (await self.settings_store.get(LAST_EVENING, {}) or {}) if changes_only else {}
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        parts = [f"🌙 **Your day, {_long_day(now)}**"]
        asked = await self.db.fetch_all(
            "SELECT text FROM messages WHERE role = 'user' AND text != '' AND created_at >= ? ORDER BY created_at",
            (start.astimezone(timezone.utc).isoformat(),))
        if asked:
            topics = [truncate(" ".join(r["text"].split()), 50) for r in asked[-5:]]
            parts.append(f"💬 You asked me {len(asked)} thing{'s' if len(asked) != 1 else ''}, lately: "
                         + "; ".join(f"“{t}”" for t in topics))
        awareness = self.services.get("awareness")
        if awareness is not None:
            try:
                usage = await awareness.usage(hours=max(1, int((now - start).total_seconds() // 3600)), limit=5)
                spent = [f"{u.get('app')} {int((u.get('seconds') or 0) // 60)} min" for u in usage
                         if (u.get("seconds") or 0) >= 300]
                if spent:
                    parts.append("🖥️ Time in apps: " + ", ".join(spent))
            except Exception:
                pass
        closed = await self.db.fetch_all(
            "SELECT text FROM open_loops WHERE status = 'done' AND done_at >= ?", (start.astimezone(timezone.utc).isoformat(),))
        if closed:
            parts.append("✅ Done: " + "; ".join(truncate(r["text"], 60) for r in closed[:6]))
        noted = await self._notes_between(start, now)
        noted = [n for n in noted if n["kind"] != "journal"]
        if noted:
            parts.append("🧠 Noted today: " + "; ".join(("🎙️ " if n["kind"] == "voice" else "") + truncate(n["title"], 50)
                                                        for n in noted[:6]))
        focused = await self._focus_between(start, now)
        if focused:
            parts.append(focused)
        loops = await self.open_loops(50)
        still_open = ""
        if loops:
            still_open = f"📋 Still open: {len(loops)}" + f", like “{truncate(loops[0]['text'], 70)}”"
            parts.append(still_open)
        tomorrow = (start + timedelta(days=1))
        reminders = await self._reminders_between(tomorrow, tomorrow.replace(hour=23, minute=59))
        if reminders:
            parts.append("⏰ Tomorrow: " + "; ".join(reminders[:5]))
        booked = await self._calendar_between(tomorrow, tomorrow.replace(hour=23, minute=59))
        if booked:
            parts.append("📅 Tomorrow's calendar: " + "; ".join(booked[:5])
                         + (f" (and {len(booked) - 5} more)" if len(booked) > 5 else ""))
        waiting = await self._drafts_waiting()
        if waiting:
            parts.append(waiting)
        closing = "Anything to remember from today? Say “note: …” or “journal: …”."
        whole = "\n\n".join(parts + [closing])               # the journal keeps the whole day
        if changes_only:
            said_before = set(last.get("lines") or [])
            fresh = [part for part in parts[1:] if part not in said_before and part != still_open]
            if last.get("open") is not None:
                change = _open_change(loops, last.get("open") or [])
                if change:
                    fresh.append(change)
            elif still_open:
                fresh.append(still_open)                       # the first night: how many are open
            # Remembered for tomorrow night: what was open, and the lines said.
            await self.settings_store.set(LAST_EVENING, {"day": now.date().isoformat(),
                                                         "open": [loop["id"] for loop in loops],
                                                         "lines": parts[1:]})
            parts = parts[:1] + (fresh or ["Nothing new since last night's."])
        text = "\n\n".join(parts + [closing])
        if keep:
            await self._highlights_to_timeline(now, [r["text"] for r in closed], [n["title"] for n in noted])
            try:
                await self.notes.journal_append(whole.replace("**", ""))
            except Exception:
                logger.debug("journal not written", exc_info=True)
            # What ORION picked up about the owner on its own, put to them in one short
            # batch -- here, never in the middle of a conversation.
            asking = await self._assumptions_to_check()
            if asking:
                text = f"{text}\n\n{asking}"
        return text

    async def _assumptions_to_check(self) -> str:
        memory = self.services.get("memory")
        if memory is None or not hasattr(memory, "to_confirm"):
            return ""
        try:
            if await memory.awaiting_answer():
                return ""                  # the last batch is still open
            batch = await memory.to_confirm(5)
            if not batch:
                return ""
            from ..ai.memory_care import batch_text

            await memory.mark_asked([m["id"] for m in batch])
            return batch_text(batch)
        except Exception:
            logger.debug("couldn't put assumptions to the owner", exc_info=True)
            return ""

    async def _highlights_to_timeline(self, now: datetime, done: List[str], noted: List[str]) -> None:
        """The day's journal highlights on the timeline: what the owner wrote in their
        journal, what got done, what they noted. Nothing on a day with none of those."""
        timeline = self.services.get("timeline")
        if timeline is None:
            return
        try:
            day = now.strftime("%Y-%m-%d")
            written: List[str] = []
            journal = await self.notes.by_title("Journal " + day) if hasattr(self.notes, "by_title") else None
            for line in ((journal or {}).get("body") or "").splitlines():
                found = _JOURNAL_LINE.match(line.strip())
                if found and not found.group(1).startswith(("🌙", "🗓")):
                    written.append(found.group(1).strip())
            lines = [f"📓 {truncate(w, 120)}" for w in written[-3:]]
            lines += [f"✅ {truncate(d, 80)}" for d in done[:3]]
            lines += [f"🧠 {truncate(n, 80)}" for n in noted[:3]]
            if not lines:
                return
            await timeline.add(f"Your day, {_long_day(now)}", day, "\n".join(lines), kind="journal",
                               source="journal", ref=day)
        except Exception:
            logger.debug("journal highlights not added to the timeline", exc_info=True)

    async def weekly(self, keep: bool = True) -> str:
        now = datetime.now().astimezone()
        week_ago = now - timedelta(days=7)
        since = week_ago.astimezone(timezone.utc).isoformat()
        noted = [n for n in await self._notes_between(week_ago, now) if n["kind"] != "journal"]
        done = await self.db.fetch_value("SELECT COUNT(*) FROM open_loops WHERE status = 'done' AND done_at >= ?",
                                         (since,), default=0)
        opened = await self.db.fetch_value("SELECT COUNT(*) FROM open_loops WHERE created_at >= ?", (since,), default=0)
        still = await self.open_loops(100)
        stale = [l for l in still if (parse_iso(l["created_at"]) or now) < now - timedelta(days=7)]
        ideas = [n for n in noted if n["kind"] == "idea"]
        parts = [f"🗓️ **Your week, to {_long_day(now)}**",
                 f"🧠 {len(noted)} thing{'s' if len(noted) != 1 else ''} noted"
                 + (f", {len(ideas)} of them ideas: " + "; ".join(truncate(i['title'], 50) for i in ideas[:5]) if ideas else ""),
                 f"✅ {int(done or 0)} to-do{'s' if int(done or 0) != 1 else ''} done, {int(opened or 0)} new, {len(still)} still open"]
        if stale:
            parts.append("🕸️ Open for over a week, still worth it? " + "; ".join(truncate(l["text"], 60) for l in stale[:5])
                         + "\nSay “done with …” or “drop …” for each.")
        goals = self.services.get("life_goals")
        if goals is not None:
            try:
                from .life_goals import describe as goal_line

                active = await goals.all()
                if active:
                    rows = []
                    for goal in active:
                        line = goal_line(goal)
                        change = await goals.recent_change(goal["id"])
                        if change:
                            line += f" · +{change:g} {goal['unit']} this week".replace(" $", " $")
                        rows.append(line)
                    parts.append("🎯 Goals:\n" + "\n".join(f"- {r}" for r in rows))
            except Exception:
                logger.debug("goals unavailable for the review", exc_info=True)
        try:
            from .time_spent import said as time_said, where_time_went

            found = await asyncio.wait_for(where_time_went(self.services, hours=24 * 7), timeout=20)
            if found.get("on"):
                line = time_said(found)
                if line:
                    parts.append(line)
        except Exception:
            logger.debug("time per app/project unavailable for the review", exc_info=True)
        updates = self.services.get("updates")
        if updates is not None and keep:
            # The owner's rule: checked weekly, installed only when they say.
            line = await updates.weekly_line()
            if line:
                parts.append(line)
        text = "\n\n".join(parts)
        if keep:
            try:
                await self.notes.journal_append(text.replace("**", ""))
            except Exception:
                pass
        return text

    async def _notes_between(self, start: datetime, end: datetime) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT id, title, kind, created_at FROM notes WHERE archived = 0 AND created_at >= ? AND created_at <= ? "
            "ORDER BY created_at", (start.astimezone(timezone.utc).isoformat(timespec="seconds"),
                                    end.astimezone(timezone.utc).isoformat(timespec="seconds")))
        return [dict(r) for r in rows]

    async def _resurface(self, now: datetime) -> Optional[Dict[str, Any]]:
        """An idea or note from a week or more ago, not seen since: worth a second look."""
        cutoff = (now - timedelta(days=7)).astimezone(timezone.utc).isoformat(timespec="seconds")
        row = await self.db.fetch_one(
            "SELECT id, title, created_at FROM notes WHERE archived = 0 AND kind IN ('idea', 'note') AND updated_at < ? "
            "ORDER BY (kind = 'idea') DESC, RANDOM() LIMIT 1", (cutoff,))
        return dict(row) if row else None

    async def _personal_lines(self) -> List[str]:
        """For the morning: big emails, packages coming today, calendar clashes (2.0)."""
        lines: List[str] = []
        mail = self.services.get("mail_watch")
        if mail is not None and mail.connected():
            try:
                found = await asyncio.wait_for(mail.important(refresh=True), timeout=25)
                recent = [e for e in found.get("emails") or []
                          if e.get("unread") or e.get("due") or e.get("urgent")][:4]
                if recent:
                    lines.append("📬 Email worth a look:\n" + "\n".join(mail.line(e) for e in recent))
            except Exception:
                logger.debug("important mail unavailable for the morning", exc_info=True)
            try:
                found = await asyncio.wait_for(mail.packages(), timeout=25)
                today = datetime.now().date().isoformat()
                coming = [p for p in found.get("packages") or []
                          if p.get("status") != "delivered" and (p.get("eta") == today or p.get("status") == "out for delivery")]
                if coming:
                    lines.append("📦 Arriving today: " + "; ".join(
                        f"{truncate(p.get('shop') or p.get('carrier') or 'a package', 40)} ({p.get('status')})" for p in coming[:4]))
            except Exception:
                logger.debug("packages unavailable for the morning", exc_info=True)
        clashes = self.services.get("clash_watch")
        if clashes is not None:
            try:
                from .clashes import said as clash_said

                soon = await clashes.upcoming(days=2)
                if soon:
                    lines.append("⚠️ Calendar clash: " + "; ".join(clash_said(c) for c in soon[:3]))
            except Exception:
                logger.debug("clashes unavailable for the morning", exc_info=True)
        about = self.services.get("about_you")
        if about is not None:                 # birthdays, their teams, and headlines they asked for
            try:
                lines.extend(await asyncio.wait_for(about.morning_lines(), timeout=50))
            except Exception:
                logger.debug("nothing personal for the morning", exc_info=True)
        return lines

    async def _focus_between(self, start: datetime, end: datetime) -> str:
        """3.0 nightly recap: "🎯 Focused 1 hr 10 min in 2 sessions (your essay, maths); drifted 3 times." """
        try:
            rows = await self.db.fetch_all(
                "SELECT goal, started_at, ended_at, interruptions FROM pomodoro_sessions "
                "WHERE started_at >= ? AND started_at <= ? AND ended_at IS NOT NULL AND ended_at != ''",
                (start.astimezone(timezone.utc).isoformat(timespec="seconds"),
                 end.astimezone(timezone.utc).isoformat(timespec="seconds")))
        except Exception:
            return ""
        seconds, drifts, goals = 0.0, 0, []
        for row in rows:
            began, ended = parse_iso(row["started_at"] or ""), parse_iso(row["ended_at"] or "")
            if began is None or ended is None:
                continue
            seconds += max(0.0, (ended - began).total_seconds())
            drifts += int(row["interruptions"] or 0)
            goal = re.sub(r"\bmy\b", "your", " ".join(str(row["goal"] or "").split()))
            if goal and goal not in goals:
                goals.append(goal)
        if seconds < 60:
            return ""
        minutes = int(seconds // 60)
        took = f"{minutes // 60} hr {minutes % 60} min" if minutes >= 60 else f"{minutes} min"
        took = took.replace(" 0 min", "")
        count = len(rows)
        line = f"🎯 Focused {took} in {count} session{'s' if count != 1 else ''}"
        if goals:
            line += " (" + ", ".join(truncate(g, 40) for g in goals[:3]) + ")"
        if drifts:
            line += f"; drifted {drifts} time{'s' if drifts != 1 else ''}"
        return line + "."

    async def _calendar_between(self, start: datetime, end: datetime) -> List[str]:
        """What's booked (the calendar), not just the reminders: "9 AM Dentist", "all day: Sam's birthday"."""
        calendar = self.services.get("calendar")
        if calendar is None:
            return []
        try:
            events = await calendar.range(start.astimezone(timezone.utc).isoformat(),
                                          end.astimezone(timezone.utc).isoformat())
        except Exception:
            return []
        out = []
        for event in sorted(events, key=lambda e: str(e.get("start_at") or "")):
            title = truncate(" ".join(str(event.get("title") or "").split()), 50)
            if not title:
                continue
            when = parse_iso(str(event.get("start_at") or ""))
            if event.get("all_day") or when is None:
                out.append(f"all day: {title}")
            else:
                out.append(f"{say_clock(when.astimezone())} {title}")
        return out

    async def _drafts_waiting(self) -> str:
        drafts = self.services.get("drafts")
        if drafts is None:
            return ""
        try:
            waiting = await drafts.waiting()
        except Exception:
            return ""
        if not waiting:
            return ""
        many = len(waiting)
        return (f"✉️ {many} draft{'s are' if many != 1 else ' is'} waiting for your OK — say “show my drafts” "
                "to send or drop them.")

    async def _reminders_between(self, start: datetime, end: datetime) -> List[str]:
        if self.reminders is None:
            return []
        out = []
        try:
            for item in await self.reminders.list():
                when = parse_iso(item.get("next") or "")
                if when is not None and item.get("enabled", True) and start <= when.astimezone() <= end:
                    out.append(f"{truncate(item.get('message') or '', 60)} at {say_clock(when.astimezone())}")
        except Exception:
            pass
        return out

    # -- the rhythm's schedules ------------------------------------------------------
    async def rhythm(self) -> Dict[str, Any]:
        stored = dict(await self.settings_store.get("brain_rhythm", {}) or {})
        return {k: stored.get(k, {"on": True, "at": v, "schedule_id": ""}) for k, v in DEFAULT_RHYTHM.items()}

    async def set_rhythm(self, which: str, on: Optional[bool] = None, at: str = "") -> Dict[str, Any]:
        """Switch a brief on/off or move it; the schedule follows."""
        scheduler = self.services.get("scheduler")
        config = await self.rhythm()
        item = dict(config[which])
        if on is not None:
            item["on"] = bool(on)
        if at:
            item["at"] = at
        if item.get("schedule_id") and scheduler is not None:
            try:
                await scheduler.delete(item["schedule_id"])
            except Exception:
                pass
            item["schedule_id"] = ""
        if item["on"] and scheduler is not None:
            cron = _cron(item["at"], weekly=(which == "weekly"))
            made = await scheduler.create(f"Brain: {which} brief", {"kind": "brain", "which": which},
                                          kind="cron", cron=cron, misfire_grace=3600)
            item["schedule_id"] = made["id"]
        config[which] = item
        await self.settings_store.set("brain_rhythm", config)
        return item

    async def ensure_rhythm(self) -> None:
        """At start-up: the briefs the owner wants, scheduled once."""
        scheduler = self.services.get("scheduler")
        if scheduler is None:
            return
        for which, item in (await self.rhythm()).items():
            exists = False
            if item.get("schedule_id"):
                try:
                    exists = bool(await scheduler.get(item["schedule_id"]))
                except Exception:
                    exists = False
            if item.get("on", True) and not exists:
                await self.set_rhythm(which, True, item.get("at", DEFAULT_RHYTHM[which]))

    async def deliver(self, which: str) -> Dict[str, Any]:
        if which == "evening":
            text = await self.evening(changes_only=True)       # each night: only what changed (2.1)
        else:
            text = await {"morning": self.morning, "weekly": self.weekly}[which]()
        notifications = self.services.get("notifications")
        if notifications is not None:
            title = {"morning": "Good morning", "evening": "Your day", "weekly": "Your week"}[which]
            body = text
            if len(body) > 1800:
                # Shortened from the middle, so the question at the end ("are these right?") survives.
                head, mark, question = text.rpartition("\n\n🤔 ")
                body = (f"{head[:1790 - len(question)]}…{mark}{question}" if mark and len(question) < 1200
                        else text[:1800])
            await notifications.create(title=title, body=body, priority="normal", source="brain",
                                       action={"panel": "brain"})
        return {"which": which, "text": text}


def _open_change(loops: List[Dict[str, Any]], before: List[Any]) -> str:
    """ "📋 2 new to do since last night (like “…”); 3 done or dropped. 12 open." -- "" when nothing changed."""
    was = {str(i) for i in before}
    now = {str(loop["id"]) for loop in loops}
    new = [loop for loop in loops if str(loop["id"]) not in was]
    gone = len(was - now)
    if not new and not gone:
        return ""
    bits = []
    if new:
        bits.append(f"{len(new)} new to do since last night (like “{truncate(new[0]['text'], 70)}”)")
    if gone:
        bits.append(f"{gone} done or dropped")
    return "📋 " + "; ".join(bits) + f". {len(loops)} open."


def _looks_todo(text: str) -> bool:
    return bool(re.match(r"(?:i\s+(?:need|have|got)\s+to|i\s+gotta|i\s+should|must|todo|to\s+do|remember\s+to|"
                         r"buy|call|email|text|pay|book|fix|send|finish|clean|pick\s+up|schedule|cancel|renew)\b",
                         text.strip(), re.I))


def _recency(when: str) -> float:
    moment = parse_iso(when or "")
    if moment is None:
        return 0.0
    days = max(0.0, (datetime.now(timezone.utc) - moment).total_seconds() / 86400)
    return 0.3 / (1 + days / 7)


def _long_day(moment: datetime) -> str:
    """"Wednesday, December 23" (the tester: "Wednesday 23 December" read oddly)."""
    return f"{moment:%A}, {moment:%B} {moment.day}"


def _day(when: str) -> str:
    moment = parse_iso(when or "")
    if not moment:
        return "some time"
    moment = moment.astimezone()
    return f"{moment:%a}, {moment:%b} {moment.day}"


def _when(when: str) -> str:
    moment = parse_iso(when or "")
    return f"{moment.astimezone():%a} {say_clock(moment.astimezone())}" if moment else when


def _clock(when: str) -> str:
    moment = parse_iso(when or "")
    return say_clock(moment.astimezone()) if moment else when[11:16]


def _cron(at: str, weekly: bool = False) -> str:
    """'08:00' -> '0 8 * * *'; 'sun 18:00' -> weekly on Sunday (minute hour day month weekday)."""
    day = "*"
    m = re.fullmatch(r"(?:(mon|tue|wed|thu|fri|sat|sun)\w*\s+)?(\d{1,2}):(\d{2})", (at or "").strip().lower())
    if not m:
        raise ValueError(f"I couldn't read the time “{at}”.")
    if m.group(1) or weekly:
        day = str({"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}[(m.group(1) or "sun")])
    return f"{int(m.group(3))} {int(m.group(2))} * * {day}"
