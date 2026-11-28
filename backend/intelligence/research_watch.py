"""Research on a schedule, reporting only what changed.

"Research Switch 2 emulators every Monday at 9 and tell me what changed",
"keep an eye on AI Act news every week". Each run is a real research job
(searches, pages read, sources); the first one is the baseline, and every one
after it is compared with the last, so what arrives is "what's new since
last Monday" -- or plainly "nothing meaningful changed".
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from ..core.util import new_id, now_iso, parse_iso, truncate

logger = logging.getLogger("jarvis.research_watch")

WATCH_MINUTES = 10
NO_CHANGE = "NO CHANGE"
COMPARE = (
    "You are comparing two research reports on the same topic, written at different times.\n"
    "Topic: {topic}\n\nEARLIER REPORT ({when}):\n{old}\n\nNEW REPORT (today):\n{new}\n\n"
    "List only what is meaningfully new or different in the new report: new developments, "
    "changed facts or numbers, new releases, things that are no longer true. 2 to 5 short "
    "bullets, each naming its source if the new report gives one. Don't repeat what was "
    f"already known. If nothing meaningful changed, reply exactly {NO_CHANGE}."
)


def cadence_said(text: str) -> Optional[str]:
    """The 'every ...' part of a request, for the schedule parser."""
    m = re.search(r"\b(every\s+[^,.;]+?|each\s+[^,.;]+?|daily|weekly|monthly|hourly)"
                  r"(?=\s+(?:and|to|then|so)\b|[,.;]|$)", text or "", re.I)
    return m.group(1).strip() if m else None


class ResearchWatches:
    def __init__(self, db, scheduler, orchestrator=None, activity=None):
        self.db = db
        self.scheduler = scheduler
        self.orchestrator = orchestrator
        self.activity = activity

    async def create(self, topic: str, when: str, conversation_id: Optional[str] = None) -> Dict[str, Any]:
        from ..scheduler.phrases import parse

        topic = " ".join((topic or "").split()).strip(" .?")
        if len(topic) < 3:
            raise ValueError("What should I keep researching?")
        parsed = parse(when or "")
        if parsed is None or parsed.kind not in ("cron", "interval"):
            raise ValueError(f"I couldn't tell how often from “{when}”. Try “every Monday at 9” or “every day”.")
        if parsed.kind == "interval" and parsed.interval_seconds < 6 * 3600:
            raise ValueError("Research takes about ten minutes of reading; at most every six hours, please.")
        watch_id = new_id("rw")
        action = {"kind": "create_task", "name": f"Research watch: {truncate(topic, 60)}",
                  "type": "long_research",
                  "params": {"question": topic, "minutes": WATCH_MINUTES, "watch_id": watch_id,
                             "conversation_id": conversation_id}}
        schedule = await self.scheduler.create(
            f"Research watch: {truncate(topic, 60)}", action,
            kind=parsed.kind, cron=parsed.cron, interval_seconds=parsed.interval_seconds)
        await self.db.execute(
            "INSERT INTO research_watches (id, topic, cadence, schedule_id, created_at) VALUES (?,?,?,?,?)",
            (watch_id, topic, parsed.says or when, schedule["id"], now_iso()))
        return {**(await self.get(watch_id)), "next_run": schedule.get("next_run")}

    async def get(self, watch_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM research_watches WHERE id = ?", (watch_id,))
        return dict(row) if row else {}

    async def list(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM research_watches WHERE enabled = 1 ORDER BY created_at")
        out = []
        for row in rows:
            item = dict(row)
            try:
                schedule = await self.scheduler.get(row["schedule_id"])
                item["next_run"] = schedule.get("next_run")
            except Exception:
                item["next_run"] = None
            out.append(item)
        return out

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        from ..services.checklists import _best

        watches = await self.list()
        if not words.strip() and len(watches) == 1:
            return watches[0]
        found = _best(watches, " ".join(words.lower().split()), lambda w: w["topic"], partial_both_ways=True)
        if found is None:
            # "stop watching switch emulators" for "Switch 2 emulators for Android":
            # every word said is in the topic, and only one topic fits.
            said = set(re.findall(r"[a-z0-9]+", words.lower())) - {"the", "my", "on", "about", "news"}
            fits = [w for w in watches if said and said <= set(re.findall(r"[a-z0-9]+", w["topic"].lower()))]
            found = fits[0] if len(fits) == 1 else None
        return found

    async def stop(self, watch_id: str) -> Dict[str, Any]:
        watch = await self.get(watch_id)
        if not watch:
            raise ValueError("There's no such research watch.")
        try:
            await self.scheduler.delete(watch["schedule_id"])
        except Exception:
            logger.debug("schedule already gone", exc_info=True)
        await self.db.execute("UPDATE research_watches SET enabled = 0 WHERE id = ?", (watch_id,))
        return watch

    async def run_now(self, watch_id: str) -> Dict[str, Any]:
        watch = await self.get(watch_id)
        return await self.scheduler.run_now(watch["schedule_id"])

    async def finished(self, watch_id: str, report: str, sources: List[Dict[str, Any]]) -> str:
        """A run is done: what to tell the owner, comparing with last time."""
        watch = await self.get(watch_id)
        if not watch:
            return ""
        topic = watch["topic"]
        previous, when = watch.get("last_report") or "", watch.get("last_run") or ""
        await self.db.execute(
            "UPDATE research_watches SET last_report = ?, last_run = ?, runs = runs + 1 WHERE id = ?",
            (truncate(report, 12000), now_iso(), watch_id))
        if not previous:
            return (f"🔁 **Research watch: {topic}** (first report; from now on I'll tell you only what "
                    f"changed, {watch['cadence']})\n\n{report}")
        try:
            said = parse_iso(when).astimezone().strftime("%A %d %B") if when else "last time"
        except Exception:
            said = "last time"
        changes = ""
        if self.orchestrator is not None:
            try:
                changes = (await self.orchestrator.ask(
                    COMPARE.format(topic=topic, when=said, old=truncate(previous, 6000), new=truncate(report, 6000)),
                    purpose="reasoning")).strip()
            except Exception as exc:
                logger.warning("comparison failed: %s", exc)
        if not changes:
            return f"🔁 **Research watch: {topic}**: I couldn't compare it with {said}, so here's the full report.\n\n{report}"
        if changes.strip().upper().startswith(NO_CHANGE):
            return f"🔁 **Research watch: {topic}**: nothing meaningful has changed since {said}."
        links = "\n".join(f"- [{s.get('title') or s.get('url')}]({s.get('url')})" for s in (sources or [])[:6]
                          if s.get("url"))
        return (f"🔁 **Research watch: {topic}**: what's new since {said}\n\n{changes}"
                + (f"\n\nSources:\n{links}" if links else ""))
