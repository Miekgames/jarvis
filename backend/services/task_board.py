"""The task board (3.0, idea 63): everything with a count of its own, with a progress bar each.
"52 of 130 done" is a checklist's ticked items, a goal's progress toward its number, or a planned job's steps.
Nothing is estimated: a row is only shown where something real can be counted."""
from __future__ import annotations

import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

COLUMNS = ("To do", "Going", "Done")


def _number(value: float) -> str:
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.1f}"


def _row(kind: str, key: str, title: str, done: float, total: float, words: str) -> Dict[str, Any]:
    percent = 100 if total <= 0 else max(0, min(100, round(done * 100 / total)))
    column = "Done" if percent >= 100 else "Going" if done > 0 else "To do"
    return {"kind": kind, "id": key, "title": title, "done": done, "total": total, "percent": percent,
            "words": words, "column": column}


async def board(services: Dict[str, Any]) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    left_out: List[str] = []

    checklists = services.get("checklists")
    if checklists is not None:
        try:
            for c in await checklists.all():
                total, done = int(c.get("total") or 0), int(c.get("done") or 0)
                if total:
                    rows.append(_row("checklist", c["id"], c["title"], done, total, f"{done} of {total} done"))
        except Exception:
            logger.debug("checklists unavailable", exc_info=True)
            left_out.append("checklists")

    goals = services.get("life_goals")
    if goals is not None:
        try:
            for g in await goals.all("active"):
                if g.get("target_value") in (None, ""):
                    continue                    # a goal with no number has nothing to count
                start, target = float(g.get("start_value") or 0), float(g["target_value"])
                now, unit = float(g.get("current_value") or 0), (g.get("unit") or "").strip()
                money = unit in ("$", "£", "€")
                after = "%" if unit == "%" else f" {unit}" if unit else ""
                said = (f"{unit}{_number(now)} of {unit}{_number(target)}" if money
                        else f"{_number(now)} of {_number(target)}{after}")
                rows.append(_row("goal", g["id"], g["title"], now - start, target - start, said))
        except Exception:
            logger.debug("goals unavailable", exc_info=True)
            left_out.append("goals")

    planner = services.get("goal_planner")
    if planner is not None:
        try:
            for g in await planner.list(active_only=True):
                p = await planner.progress(g["id"])
                total, done = int(p.get("total_milestones") or 0), int(p.get("completed_milestones") or 0)
                if total:
                    rows.append(_row("job", g["id"], p.get("objective") or g.get("objective") or "A job",
                                     done, total, f"{done} of {total} steps done"))
        except Exception:
            logger.debug("planned jobs unavailable", exc_info=True)
            left_out.append("JARVIS's planned jobs")

    rows.sort(key=lambda r: (COLUMNS.index(r["column"]), -r["percent"], r["title"].lower()))
    return {"columns": {name: [r for r in rows if r["column"] == name] for name in COLUMNS},
            "count": len(rows), "left_out": left_out}


def say(view: Dict[str, Any]) -> str:
    going = view["columns"]["Going"]
    if not view["count"]:
        return ("The task board is empty: it fills with checklists, goals with a number and JARVIS's planned jobs. "
                "Say “make a packing checklist” or “my goal is to read 20 books”.")
    head = f"{view['count']} on the board"
    if going:
        head += ": " + "; ".join(f"{r['title']} {r['words']}" for r in going[:3])
    return head + "."


__all__ = ["board", "say", "COLUMNS"]
