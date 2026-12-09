"""
Conditions: an automation's "only if", and the If steps inside a workflow.

One evaluator for both, so "only between 9 and 5" means the same thing at the
top of an automation and halfway down it. Each condition is checked against
the triggering event's data and live state (time of day, active mode, metrics).
"""
from __future__ import annotations

import logging
from datetime import datetime
from datetime import time as time_cls
from typing import Any, Dict, Iterable, Optional

from ..core.util import as_float

logger = logging.getLogger("jarvis.automations")

CONDITION_KINDS = {
    "time_between": "Local time is between start and end (HH:MM)",
    "day_of_week": "Today is one of the listed days (0=Monday)",
    "mode_is": "The active mode is one of the listed modes",
    "metric_above": "A live metric is above a value",
    "metric_below": "A live metric is below a value",
    "field": "A field of the triggering event compares as specified",
    "not_sleeping": "JARVIS is awake",
}

_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_OPS = {"eq": "is", "ne": "isn't", "contains": "contains", "gt": "is more than", "lt": "is less than", "in": "is one of"}


async def evaluate(condition: Dict[str, Any], event: Optional[Dict[str, Any]],
                   settings_store=None, metrics=None, now: Optional[datetime] = None) -> bool:
    """One condition; `negate` flips it."""
    kind = (condition or {}).get("kind", "")
    result = await _inner(kind, condition or {}, event or {}, settings_store, metrics, now or datetime.now())
    return (not result) if condition.get("negate") else result


async def passes(conditions: Iterable[Dict[str, Any]], event: Optional[Dict[str, Any]],
                 settings_store=None, metrics=None, match: str = "all") -> bool:
    """All of them (the default), or any one of them with match="any". None at all passes."""
    conditions = list(conditions or [])
    if not conditions:
        return True
    for condition in conditions:
        ok = await evaluate(condition, event, settings_store, metrics)
        if match == "any" and ok:
            return True
        if match != "any" and not ok:
            return False
    return match != "any"


async def _inner(kind: str, condition: Dict[str, Any], event: Dict[str, Any],
                 settings_store, metrics, now: datetime) -> bool:
    if kind == "time_between":
        moment = now.time()
        start = parse_time(condition.get("start", "00:00"))
        end = parse_time(condition.get("end", "23:59"))
        if start <= end:
            return start <= moment <= end
        return moment >= start or moment <= end          # the window crosses midnight

    if kind == "day_of_week":
        days = condition.get("days") or []
        return now.weekday() in [int(d) for d in days]

    if kind == "mode_is":
        modes = condition.get("modes") or ([condition["mode"]] if condition.get("mode") else [])
        active = await settings_store.get("active_mode", "normal") if settings_store is not None else "normal"
        return active in modes

    if kind in ("metric_above", "metric_below"):
        if metrics is None:
            return False
        value = metrics.latest().get(condition.get("metric", "cpu"))
        if value is None:
            return False
        threshold = as_float(condition.get("value"), 0)
        return float(value) > threshold if kind == "metric_above" else float(value) < threshold

    if kind == "field":
        return compare(event.get(condition.get("field", "")), condition.get("op", "eq"), condition.get("value"))

    if kind == "not_sleeping":
        return not bool(await settings_store.get("sleeping", False)) if settings_store is not None else True

    logger.warning("unknown condition kind '%s'", kind)
    return False


def describe(condition: Dict[str, Any]) -> str:
    """In words, for previews and run histories."""
    c = condition or {}
    kind = c.get("kind", "")
    if kind == "time_between":
        text = f"it's between {c.get('start', '00:00')} and {c.get('end', '23:59')}"
    elif kind == "day_of_week":
        days = [_DAYS[int(d)] for d in (c.get("days") or []) if str(d).isdigit() and 0 <= int(d) < 7]
        text = f"it's {', '.join(days) or 'one of no days'}"
    elif kind == "mode_is":
        text = f"the mode is {' or '.join(c.get('modes') or [c.get('mode', '?')])}"
    elif kind in ("metric_above", "metric_below"):
        text = f"{c.get('metric', 'cpu')} is {'above' if kind == 'metric_above' else 'below'} {c.get('value')}"
    elif kind == "field":
        text = f"{c.get('field', '?')} {_OPS.get(c.get('op', 'eq'), c.get('op', 'eq'))} {c.get('value')}"
    elif kind == "not_sleeping":
        text = "JARVIS is awake"
    else:
        text = f"condition '{kind}'"
    return f"not ({text})" if c.get("negate") else text


def parse_time(text: str) -> time_cls:
    try:
        hour, _, minute = str(text).partition(":")
        return time_cls(int(hour), int(minute or 0))
    except (ValueError, TypeError):
        return time_cls(0, 0)


def compare(value: Any, operator: str, expected: Any) -> bool:
    try:
        if operator == "eq":
            return str(value) == str(expected)
        if operator == "ne":
            return str(value) != str(expected)
        if operator == "contains":
            return str(expected).lower() in str(value).lower()
        if operator == "gt":
            return float(value) > float(expected)
        if operator == "lt":
            return float(value) < float(expected)
        if operator == "in":
            return value in (expected or [])
    except (TypeError, ValueError):
        return False
    return False
