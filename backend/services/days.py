"""Earlier days (3.0): what was talked about and done on a day that's over.

"What did we talk about yesterday?", "what did I get done on Monday?", "when did we last talk about the printer?"
JARVIS kept every conversation and every command, but nothing could find a day in them: memory was facts about the
owner, and the recent conversations were only titles. So once a day is over, the first quiet moment writes it up:

  * a few lines on what was talked about, by the local AI, from only what was said that day (and when the AI isn't
    running, the conversations' names instead, said as such);
  * what was done: the commands that ran, from the history, word for word -- never the AI's idea of it;
  * what the owner worked on: the documents, projects and pages they spent time on, from the window titles JARVIS
    already notes (services/work_log.py), so "pick up where I left off" and "pull up the essay from Tuesday" work.

That's kept in `days`, encrypted like the conversations. The day before is told to the AI with every request (a line
or two), and a day whose summary shares words with the request as well. Nothing in it is new: it's read from the
conversations and the history, which stay where they are.

Never: while memory is switched off, from a conversation had in show mode (other people's questions), or a day the
owner said to forget ("forget what we talked about yesterday" -- the conversations themselves aren't touched by that).
"""
from __future__ import annotations

import asyncio
import calendar
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.util import iso, now_iso, truncate
from ..db.database import dumps, loads

logger = logging.getLogger("jarvis.days")

LOOK_BACK_DAYS = 14          # days written up after the fact, at most this far back
LOOK_EVERY_S = 20 * 60
MAX_CHARS = 9000             # of a day's talk, read by the AI for its summary
MAX_DONE = 12
SHOW_CHATS = "show_mode_chats"

_SYSTEM = ("You write a short diary of one day between a person and their assistant, JARVIS, from what was said. "
           "Three to six short lines, each starting with '- ', past tense, in the second person ('You asked...', "
           "'We worked on...'). Only what's in the conversation: no guesses, no advice, no greeting. Leave out small talk.")
_WEEKDAYS = {name: i for i, name in enumerate(calendar.day_name)}
_WEEKDAYS.update({name[:3]: i for name, i in list(_WEEKDAYS.items())})
_WEEKDAYS = {k.lower(): v for k, v in _WEEKDAYS.items()}
_STOP = frozenset("the a an and or but to of in on at for with about from that this it is was were be been am are i "
                  "you me my we our your jarvis what when did do does done have has had can could would will just "
                  "so then than there their they them how why who which yesterday today tomorrow last time again "
                  "talk talked talking said say asked ask".split())


def local_bounds(day: str) -> Tuple[str, str]:
    """UTC ISO bounds of a local day, for the tables that keep UTC times."""
    tz = datetime.now().astimezone().tzinfo
    start = datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=tz)
    return iso(start.astimezone(timezone.utc)), iso((start + timedelta(days=1)).astimezone(timezone.utc))


def which_days(when: str, today: Optional[date] = None) -> Tuple[str, str]:
    """(first, last) local days for "yesterday", "on Monday", "last Friday", "this week", "last week", "3 days ago",
    "December 18"; ("", "") when it can't be read."""
    from ..ai.memory_care import day_from, period_range

    today = today or datetime.now().astimezone().date()
    said = " ".join((when or "").lower().replace("’", "'").split()).strip(" .?!")
    said = re.sub(r"^(?:on|in|at|from|during|over|for)\s+(?:the\s+)?", "", said)
    if not said:
        return "", ""
    weekday = re.fullmatch(r"(?:(last|this|past)\s+)?([a-z]+?)(?:'s)?(?:\s+(?:morning|afternoon|evening|night))?", said)
    if weekday and weekday.group(2) in _WEEKDAYS:
        back = (today.weekday() - _WEEKDAYS[weekday.group(2)]) % 7 or 7
        day = (today - timedelta(days=back)).isoformat()
        return day, day
    if said in ("the weekend", "this weekend", "last weekend", "the other day", "recently", "lately", "the past few days",
                "the last few days"):
        if "weekend" in said:
            saturday = today - timedelta(days=(today.weekday() - 5) % 7 or 7)
            return saturday.isoformat(), min(saturday + timedelta(days=1), today).isoformat()
        return (today - timedelta(days=4)).isoformat(), (today - timedelta(days=1)).isoformat()
    start, end = period_range(said, now=datetime.combine(today, datetime.min.time()).astimezone())
    if start:
        return start, end
    if re.search(r"\d|today|yesterday|night|ago|week|month|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec", said):
        day = day_from(said, now=datetime.combine(today, datetime.min.time()).astimezone())
        if day != today.isoformat() or said in ("today", "this morning", "tonight", "earlier", "earlier today"):
            return day, day
    return "", ""


def spoken_day(day: str, today: Optional[date] = None) -> str:
    today = today or datetime.now().astimezone().date()
    moment = date.fromisoformat(day)
    gap = (today - moment).days
    if gap == 0:
        return "today"
    if gap == 1:
        return "yesterday"
    if 1 < gap < 7:
        return f"on {moment:%A}"
    return f"on {moment:%a} {moment.day} {moment:%b}" + (f" {moment.year}" if moment.year != today.year else "")


def about_days(text: str) -> bool:
    """Asking about earlier days ("what did we talk about yesterday?"): not itself what was talked about."""
    from ..ai.tools.days_tools import days_said

    try:
        return days_said(text) is not None
    except Exception:
        return False


def _talk_only(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows without questions about earlier days and JARVIS's answers to them."""
    out, skip = [], set()
    for row in rows:
        conversation = row.get("conversation_id")
        if row["role"] == "user":
            if about_days(str(row.get("text") or "")):
                skip.add(conversation)
                continue
            skip.discard(conversation)
        elif conversation in skip:
            skip.discard(conversation)
            continue
        out.append(row)
    return out


def words_of(text: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if len(w) > 2 and w not in _STOP]


class Days:
    def __init__(self, db, settings_store, memory=None, orchestrator=None) -> None:
        self.db, self.settings_store, self.memory, self.orchestrator = db, settings_store, memory, orchestrator
        self._watching: Optional[asyncio.Task] = None

    async def on(self) -> bool:
        if self.memory is not None:
            try:
                return bool(await self.memory.enabled())
            except Exception:
                return False
        return True

    # -- what a day had in it ------------------------------------------------------------------------------------
    async def _shown(self) -> set:
        kept = await self.settings_store.get(SHOW_CHATS, []) or []
        now = await self.settings_store.get("show_mode", {}) or {}
        return {c for c in [*kept, now.get("conversation")] if c}

    async def gather(self, day: str) -> Dict[str, Any]:
        low, high = local_bounds(day)
        shown = await self._shown()
        rows = await self.db.fetch_all(
            "SELECT m.conversation_id, m.role, m.text, m.created_at, c.title FROM messages m"
            " LEFT JOIN conversations c ON c.id = m.conversation_id"
            " WHERE m.created_at >= ? AND m.created_at < ? AND m.role IN ('user','assistant') AND m.text != ''"
            " ORDER BY m.created_at ASC, m.rowid ASC", (low, high))
        said, titles = [], []
        for row in _talk_only(rows):
            if row["conversation_id"] in shown:
                continue
            words = " ".join(str(row["text"] or "").split())
            if not words:
                continue
            said.append(("You" if row["role"] == "user" else "JARVIS", words, row["created_at"]))
            title = " ".join(str(row.get("title") or "").split())
            if title and title != "New conversation" and title not in titles and not about_days(title):
                titles.append(title)
        commands = await self.db.fetch_all(
            "SELECT ts, text, result_summary, conversation_id FROM commands WHERE ts >= ? AND ts < ? ORDER BY ts ASC",
            (low, high))
        done, seen = [], set()
        for row in commands:
            if row["conversation_id"] in shown:
                continue
            what = " ".join(str(row["result_summary"] or "").split())
            if not what or what.lower() in seen:
                continue
            seen.add(what.lower())
            done.append(truncate(what, 140))
        return {"said": said, "titles": titles, "done": done[-MAX_DONE:], "work": await self.work_on(day)}

    async def work_on(self, day: str) -> List[Dict[str, Any]]:
        """What was worked on that day, from the focused windows' titles (none while awareness was off)."""
        from . import work_log

        low, high = local_bounds(day)
        try:
            rows = await self.db.fetch_all(
                "SELECT app, title, category, started_at, seconds, idle FROM focus_sessions"
                " WHERE started_at >= ? AND started_at < ? AND seconds > 0 ORDER BY started_at ASC", (low, high))
        except Exception:
            return []
        return [{**item, "day": day} for item in work_log.work_of(rows)]

    async def make(self, day: str, use_model: bool = True) -> Optional[Dict[str, Any]]:
        """Write the day up (again). None when nothing was said or done, or it's to be forgotten."""
        kept = await self.db.fetch_one("SELECT forgotten FROM days WHERE day = ?", (day,))
        if kept and kept["forgotten"]:
            return None
        had = await self.gather(day)
        if not had["said"] and not had["done"] and not had["work"]:
            return None
        await self._find_paths(had["work"])
        summary, by_model = "", False
        if use_model and had["said"] and self.orchestrator is not None:
            lines, used = [], 0
            for who, words, _at in had["said"]:
                line = f"{who}: {truncate(words, 600)}"
                if used + len(line) > MAX_CHARS:
                    break
                lines.append(line)
                used += len(line)
            try:
                answer = await self.orchestrator.ask(
                    f"The day: {date.fromisoformat(day):%A %d %B %Y}\n\n" + "\n".join(lines) + "\n\nThe diary of that day:",
                    system=_SYSTEM, purpose="fast", max_tokens=260, temperature=0.2)
                summary = _diary(answer)
                by_model = bool(summary)
            except Exception:
                logger.debug("couldn't write up %s", day, exc_info=True)
        if not summary and had["titles"]:
            summary = "- Talked about: " + "; ".join(truncate(t, 70) for t in had["titles"][:6])
        topics = sorted(set(words_of(" ".join([summary, *had["titles"]]))))[:40]
        await self.db.execute(
            "INSERT INTO days (day, summary, topics, done, work, said, by_model, forgotten, made_at)"
            " VALUES (?,?,?,?,?,?,?,0,?)"
            " ON CONFLICT(day) DO UPDATE SET summary = excluded.summary, topics = excluded.topics, done = excluded.done,"
            " work = excluded.work, said = excluded.said, by_model = excluded.by_model, made_at = excluded.made_at",
            (day, summary, dumps(topics), dumps(had["done"]), dumps(had["work"]), len(had["said"]), int(by_model),
             now_iso()))
        return await self.get(day, make=False)

    async def _find_paths(self, work: List[Dict[str, Any]]) -> None:
        """Where each file or project is, looked for once as the day is written up (work_log.find_path)."""
        from . import work_log

        fileops = getattr(self, "fileops", None)
        for item in work:
            if item.get("kind") == "page" or item.get("path"):
                continue
            try:
                found = await asyncio.to_thread(work_log.find_path, item, fileops, None, 4.0)
            except Exception:
                found = None
            if found:
                item["path"] = found

    async def get(self, day: str, make: bool = True) -> Optional[Dict[str, Any]]:
        row = await self.db.fetch_one("SELECT * FROM days WHERE day = ?", (day,))
        if row is None and make and day < datetime.now().astimezone().date().isoformat():
            return await self.make(day)
        if row is None or row["forgotten"]:
            return None
        return {"day": row["day"], "summary": row["summary"], "done": loads(row["done"], []) or [],
                "work": _work(row), "topics": loads(row["topics"], []) or [], "said": int(row["said"] or 0),
                "by_model": bool(row["by_model"])}

    async def listed(self, limit: int = 30) -> List[Dict[str, Any]]:
        """The days written up, newest first (the Memory panel's Earlier days)."""
        rows = await self.db.fetch_all("SELECT * FROM days WHERE forgotten = 0 ORDER BY day DESC LIMIT ?", (int(limit),))
        out = []
        for r in rows:
            work = _work(r)
            if r["summary"] or loads(r["done"], []) or work:
                out.append({"day": r["day"], "summary": r["summary"], "done": loads(r["done"], []) or [], "work": work,
                            "said": int(r["said"] or 0), "by_model": bool(r["by_model"])})
        return out

    async def today(self) -> Dict[str, Any]:
        """Today isn't over: what's been done so far, and what was talked about, without the AI."""
        day = datetime.now().astimezone().date().isoformat()
        had = await self.gather(day)
        summary = ("- Talked about: " + "; ".join(truncate(t, 70) for t in had["titles"][:6])) if had["titles"] else ""
        return {"day": day, "summary": summary, "done": had["done"], "work": had["work"], "said": len(had["said"]),
                "by_model": False, "topics": []}

    async def worked_on(self, first: str, last: str) -> List[Dict[str, Any]]:
        """Every thing worked on between two days (each with its "day"), the newest day first."""
        if not await self.on():
            return []
        found = []
        for day in reversed(await self.between(first, last)):
            found.extend({**item, "day": day["day"]} for item in day.get("work") or [])
        return found

    async def between(self, first: str, last: str) -> List[Dict[str, Any]]:
        out = []
        day, end = date.fromisoformat(first), date.fromisoformat(last)
        today = datetime.now().astimezone().date()
        while day <= end and len(out) < 31:
            found = await (self.today() if day == today else self.get(day.isoformat()))
            if found and (found["summary"] or found["done"] or found.get("work")):
                out.append(found)
            day += timedelta(days=1)
        return out

    # -- finding the day something was said --------------------------------------------------------------------------
    async def when_said(self, about: str, days: int = 120, limit: int = 4) -> List[Dict[str, Any]]:
        """The days `about` came up, newest first, each with the first thing said about it that day."""
        wanted = words_of(about)
        if not wanted:
            return []
        low, _ = local_bounds((datetime.now().astimezone().date() - timedelta(days=days)).isoformat())
        shown = await self._shown()
        forgotten = {r["day"] for r in await self.db.fetch_all("SELECT day FROM days WHERE forgotten = 1")}
        # Never the question being asked now (it's saved before this runs), nor any other question about days.
        rows = await self.db.fetch_all(
            "SELECT conversation_id, role, text, created_at FROM messages WHERE created_at >= ?"
            " AND role IN ('user','assistant') AND text != '' ORDER BY created_at DESC, rowid DESC LIMIT 4000", (low,))
        rows = list(reversed(rows))
        rows = list(reversed(_talk_only(rows)))           # newest first again
        found: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            if row["conversation_id"] in shown:
                continue
            text = " ".join(str(row["text"] or "").split())
            have = set(words_of(text))
            if not all(any(h == w or (len(w) > 4 and h.startswith(w[:-1])) for h in have) for w in wanted):
                continue
            moment = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00")).astimezone()
            day = moment.date().isoformat()
            if day in forgotten:
                continue
            # Newest first, so the earliest thing said that day is the one kept.
            found[day] = {"day": day, "at": moment.strftime("%H:%M"), "who": "you" if row["role"] == "user" else "I",
                          "text": truncate(text, 160), "conversation_id": row["conversation_id"]}
        return sorted(found.values(), key=lambda d: d["day"], reverse=True)[:limit]

    async def days_of(self, conversation_id: str) -> List[str]:
        """The local days a conversation has messages on."""
        rows = await self.db.fetch_all("SELECT created_at FROM messages WHERE conversation_id = ?", (conversation_id,))
        out = set()
        for row in rows:
            try:
                out.add(datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00")).astimezone().date().isoformat())
            except ValueError:
                continue
        return sorted(out)

    async def redo(self, days: Sequence[str]) -> None:
        """A conversation on those days was deleted: their write-ups go, and are made again without it
        (a forgotten day stays forgotten)."""
        for day in days:
            await self.db.execute("DELETE FROM days WHERE day = ? AND forgotten = 0", (day,))

    async def forget(self, first: str, last: str) -> int:
        """The write-ups of those days are deleted and never made again. The conversations stay."""
        count, day, end = 0, date.fromisoformat(first), date.fromisoformat(last)
        while day <= end:
            await self.db.execute(
                "INSERT INTO days (day, summary, topics, done, said, by_model, forgotten, made_at) VALUES (?,'','[]','[]',0,0,1,?)"
                " ON CONFLICT(day) DO UPDATE SET summary = '', topics = '[]', done = '[]', forgotten = 1, made_at = excluded.made_at",
                (day.isoformat(), now_iso()))
            count += 1
            day += timedelta(days=1)
        return count

    # -- for the AI, with every request --------------------------------------------------------------------------
    async def context_block(self, query: str = "") -> str:
        if not await self.on():
            return ""
        today = datetime.now().astimezone().date()
        lines: List[str] = []
        yesterday = await self.get((today - timedelta(days=1)).isoformat(), make=False)
        if yesterday and yesterday["summary"]:
            lines.append(f"Yesterday ({today - timedelta(days=1):%a %d %b}):\n{truncate(yesterday['summary'], 500)}")
        if yesterday and yesterday.get("work"):
            from .work_log import spoken_time

            lines.append("Worked on yesterday: " + "; ".join(
                f"{w['name']} ({w.get('app') or w.get('kind')}, {spoken_time(w.get('seconds', 0))})"
                for w in yesterday["work"][:5]))
        wanted = set(words_of(query))
        if wanted:
            rows = await self.db.fetch_all(
                "SELECT day, summary, topics FROM days WHERE forgotten = 0 AND day < ? AND day >= ? ORDER BY day DESC",
                ((today - timedelta(days=1)).isoformat(), (today - timedelta(days=90)).isoformat()))
            hits = []
            for row in rows:
                shared = wanted & set(loads(row["topics"], []) or [])
                if shared:
                    hits.append((len(shared), row["day"], row["summary"]))
            for _n, day, summary in sorted(hits, reverse=True)[:2]:
                lines.append(f"{date.fromisoformat(day):%a %d %b}:\n{truncate(summary, 400)}")
        if not lines:
            return ""
        return ("Earlier days (what was talked about then; say it plainly if they ask, and don't bring it up "
                "otherwise):\n" + "\n".join(lines))

    # -- writing days up when nobody's waiting ------------------------------------------------------------------------
    async def catch_up(self, limit: int = 1) -> int:
        """Write up the days that are over and haven't been: the newest first, `limit` of them."""
        if not await self.on():
            return 0
        today = datetime.now().astimezone().date()
        made = 0
        for back in range(1, LOOK_BACK_DAYS + 1):
            day = (today - timedelta(days=back)).isoformat()
            if await self.db.fetch_one("SELECT day FROM days WHERE day = ?", (day,)):
                continue
            low, high = local_bounds(day)
            any_said = await self.db.fetch_value(
                "SELECT COUNT(*) FROM messages WHERE created_at >= ? AND created_at < ?", (low, high), default=0)
            any_done = await self.db.fetch_value(
                "SELECT COUNT(*) FROM commands WHERE ts >= ? AND ts < ?", (low, high), default=0)
            if not any_said and not any_done and not await self.work_on(day):
                continue
            if self.orchestrator is not None and getattr(self.orchestrator, "owner_busy", lambda: False)():
                break
            if await self.make(day) is not None:
                made += 1
            if made >= limit:
                break
        return made

    def watch(self) -> None:
        if self._watching is None or self._watching.done():
            self._watching = asyncio.ensure_future(self._watch())

    async def _watch(self) -> None:
        await asyncio.sleep(90)
        while True:
            try:
                await self.catch_up()
            except Exception:
                logger.debug("couldn't write up an earlier day", exc_info=True)
            await asyncio.sleep(LOOK_EVERY_S)

    async def close(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            try:
                await self._watching
            except (asyncio.CancelledError, Exception):
                pass
            self._watching = None


def _work(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A day's things worked on, as kept (none for a day written up before 3.0 kept them)."""
    try:
        found = loads(row["work"], []) if "work" in row.keys() else []
    except (KeyError, IndexError, TypeError):
        found = []
    return [{**item, "day": row["day"]} for item in found or [] if isinstance(item, dict) and item.get("name")]


def _diary(answer: str) -> str:
    lines = []
    for raw in (answer or "").splitlines():
        line = raw.strip().lstrip("*•").strip()
        if not line:
            continue
        line = re.sub(r"^(?:-|\d+[.)])\s*", "", line)
        if re.match(r"(?:here(?:'s| is)|the diary|diary of|sure|okay)\b", line, re.I):
            continue
        lines.append("- " + truncate(line, 200))
    return "\n".join(lines[:6])
