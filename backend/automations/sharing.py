"""
Automations to reuse and to share (2.0 stage 9).

Templates: ready-made automations to start from. Each one only uses triggers,
events and steps that exist, and is shown in full and edited before saving.

Sharing is a small file (the owner's choice: no accounts, no gallery). Export
takes out what belongs to this PC -- ids, device markers, web-request headers
(they can hold passwords) -- and says what it removed. Import is the careful
half: someone else's steps, so the file is checked strictly (known step kinds
only, sizes capped), everything in it is shown with warnings about what it can
do, and it's saved switched OFF for the owner to look at and test first.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Tuple

from ..security.device_permissions import unstamped
from .actions import ACTION_KINDS, describe_action
from .conditions import CONDITION_KINDS

FORMAT = "jarvis-automation"
VERSION = 1
MAX_BYTES = 64_000
MAX_STEPS = 60
MAX_DEPTH = 4
MAX_TEXT = 2000

_TRIGGERS = {"event", "schedule", "metric", "calendar_before", "mode_change", "manual", "phrase"}
_STEP_KINDS = set(ACTION_KINDS)
_NESTED = ("actions", "then", "else")
_PRIVATE_KEYS = {"_from_device", "conversation_id", "task_id", "schedule_id", "headers"}


# ---------------------------------------------------------------------------
# templates
# ---------------------------------------------------------------------------
TEMPLATES: List[Dict[str, Any]] = [
    {
        "key": "morning_brief",
        "name": "Morning brief on weekdays",
        "description": "Every weekday at 8:00, the morning brief.",
        "trigger": {"kind": "schedule", "cron": "0 8 * * 1-5"},
        "actions": [{"kind": "brain", "which": "morning"}],
    },
    {
        "key": "welcome_back",
        "name": "Welcome back",
        "description": "When you come back to the PC: the morning brief before noon, otherwise a summary of "
                       "the alerts JARVIS raised while you were away.",
        "trigger": {"kind": "event", "event": "awareness.active"},
        "cooldown": 3600,
        "actions": [{"kind": "if", "conditions": [{"kind": "time_between", "start": "05:00", "end": "12:00"}],
                     "then": [{"kind": "brain", "which": "morning"}],
                     "else": [{"kind": "command", "text": "summarise my unread JARVIS alerts"}]}],
    },
    {
        "key": "updates_sunday",
        "name": "Software updates on Sunday, after asking",
        "description": "Sunday at 18:00 it asks you first, then checks for software updates and tells you.",
        "trigger": {"kind": "schedule", "cron": "0 18 * * 0"},
        "actions": [{"kind": "approve", "question": "Check for software updates now?", "minutes": 60},
                    {"kind": "command", "text": "check for software updates"}],
    },
    {
        "key": "cpu_hot",
        "name": "CPU running hot",
        "description": "When the CPU goes over 90%, tell you what's using it.",
        "trigger": {"kind": "metric", "metric": "cpu", "op": "above", "value": 90},
        "cooldown": 900,
        "actions": [{"kind": "command", "text": "what's using my CPU?"}],
    },
    {
        "key": "internet_down",
        "name": "Internet down",
        "description": "When the internet drops, a notification on the PC.",
        "trigger": {"kind": "event", "event": "network.offline"},
        "cooldown": 300,
        "actions": [{"kind": "notify", "title": "Internet", "body": "The internet just dropped.",
                     "priority": "normal", "desktop": True}],
    },
    {
        "key": "game_mode",
        "name": "Gaming mode for games",
        "description": "When you start a game, switch to gaming mode.",
        "trigger": {"kind": "event", "event": "gaming.started"},
        "actions": [{"kind": "set_mode", "mode": "gaming"}],
    },
    {
        "key": "meeting_prep",
        "name": "Before a meeting",
        "description": "15 minutes before a calendar event: a reminder and what you need for it.",
        "trigger": {"kind": "calendar_before", "minutes": 15},
        "actions": [{"kind": "command", "text": "prepare me for my next meeting"}],
    },
    {
        "key": "evening_wrap",
        "name": "Evening wrap-up",
        "description": "Every day at 21:00, the evening wrap-up.",
        "trigger": {"kind": "schedule", "cron": "0 21 * * *"},
        "actions": [{"kind": "brain", "which": "evening"}],
    },
    {
        "key": "failed_task",
        "name": "A task failed",
        "description": "When a background task fails: a notification, and say it out loud if you're not in a game.",
        "trigger": {"kind": "event", "event": "task.failed"},
        "actions": [{"kind": "notify", "title": "A task failed", "body": "A background task failed. "
                     "Open Tasks to see why.", "priority": "high"},
                    {"kind": "if", "conditions": [{"kind": "mode_is", "modes": ["gaming"], "negate": True}],
                     "then": [{"kind": "speak", "text": "A background task failed."}]}],
    },
]


def templates() -> List[Dict[str, Any]]:
    return [{**copy.deepcopy(t), "steps": [describe_action(a) for a in t["actions"]]} for t in TEMPLATES]


def template(key: str) -> Dict[str, Any]:
    for item in TEMPLATES:
        if item["key"] == key:
            return copy.deepcopy(item)
    raise KeyError(key)


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------
def export(automation: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """The file's contents, and what was taken out (in words)."""
    removed: List[str] = []
    actions = _strip(unstamped(copy.deepcopy(automation.get("actions") or [])), removed)
    file = {
        "format": FORMAT,
        "version": VERSION,
        "name": str(automation.get("name") or "Automation")[:120],
        "description": str(automation.get("description") or "")[:500],
        "trigger": copy.deepcopy(automation.get("trigger") or {"kind": "manual"}),
        "conditions": copy.deepcopy(automation.get("conditions") or []),
        "actions": actions,
        "cooldown": int(automation.get("cooldown") or 0),
    }
    return file, sorted(set(removed))


def _strip(steps: Any, removed: List[str]) -> Any:
    if isinstance(steps, list):
        return [_strip(step, removed) for step in steps]
    if not isinstance(steps, dict):
        return steps
    out = {}
    for key, value in steps.items():
        if key in _PRIVATE_KEYS:
            if key == "headers" and value:
                removed.append("the headers of a web request (they can hold passwords)")
            elif key not in ("_from_device",):
                removed.append(f"this PC's {key.replace('_', ' ')}")
            continue
        out[key] = _strip(value, removed) if key in _NESTED else value
    return out


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------
def check(file: Any, raw_size: int = 0) -> Dict[str, Any]:
    """Is this a JARVIS automation file, and what would it do? Never saves anything.

    {"ok": bool, "errors": [...], "warnings": [...], "automation": {...}, "steps": [...]}"""
    errors: List[str] = []
    warnings: List[str] = []
    if raw_size > MAX_BYTES:
        return {"ok": False, "errors": [f"The file is too big ({raw_size // 1000} KB; the limit is "
                                        f"{MAX_BYTES // 1000} KB)."], "warnings": []}
    if not isinstance(file, dict) or file.get("format") != FORMAT:
        return {"ok": False, "errors": ["This isn't a JARVIS automation file."], "warnings": []}
    if int(file.get("version") or 0) > VERSION:
        errors.append("It was made by a newer JARVIS; update this one first.")

    trigger = file.get("trigger") if isinstance(file.get("trigger"), dict) else {}
    if trigger.get("kind") not in _TRIGGERS:
        errors.append(f"Unknown trigger “{trigger.get('kind')}”.")
    if trigger.get("kind") == "phrase":
        # A routine (3.0): the words that run it.
        phrases = trigger.get("phrases")
        said = [p for p in phrases if isinstance(p, str) and p.strip()] if isinstance(phrases, list) else []
        if not said or len(said) != len(phrases) or len(said) > 5 or any(len(p) > 80 for p in said):
            errors.append("Say what its words are: up to 5 ways of saying it, each a few words.")
        else:
            trigger = {"kind": "phrase", "phrases": [" ".join(p.split()) for p in said]}
    if trigger.get("kind") == "schedule":
        from ..scheduler.cron import CronError, CronExpression

        try:
            CronExpression(str(trigger.get("cron", "")))
        except CronError:
            errors.append("Its schedule isn't a valid time.")

    conditions = file.get("conditions") if isinstance(file.get("conditions"), list) else []
    for condition in conditions:
        if not isinstance(condition, dict) or condition.get("kind") not in CONDITION_KINDS:
            errors.append(f"Unknown condition “{(condition or {}).get('kind') if isinstance(condition, dict) else condition}”.")

    actions = file.get("actions") if isinstance(file.get("actions"), list) else []
    if not actions:
        errors.append("It has no steps.")
    count = [0]
    _check_steps(actions, 1, count, errors, warnings)
    if count[0] > MAX_STEPS:
        errors.append(f"It has {count[0]} steps; the limit is {MAX_STEPS}.")

    automation = {
        "name": str(file.get("name") or "Imported automation")[:120],
        "description": str(file.get("description") or "")[:500],
        "trigger": trigger,
        "conditions": conditions,
        "actions": _strip(unstamped(actions), []),
        "cooldown": max(0, min(int(file.get("cooldown") or 0), 86_400)),
    }
    return {"ok": not errors, "errors": errors, "warnings": sorted(set(warnings)),
            "automation": automation, "steps": [describe_action(a) for a in automation["actions"]] if not errors else []}


def _check_steps(steps: List[Any], depth: int, count: List[int], errors: List[str], warnings: List[str]) -> None:
    if depth > MAX_DEPTH:
        errors.append(f"Its steps are nested more than {MAX_DEPTH} deep.")
        return
    for step in steps:
        count[0] += 1
        if not isinstance(step, dict) or step.get("kind") not in _STEP_KINDS:
            errors.append(f"Unknown step “{step.get('kind') if isinstance(step, dict) else step}”.")
            continue
        for value in step.values():
            if isinstance(value, str) and len(value) > MAX_TEXT:
                errors.append("A step has more text than allowed.")
        kind = step["kind"]
        if kind == "run_tool":
            warnings.append(f"It runs the “{step.get('tool')}” tool directly. Your permissions and "
                            "confirmations still apply.")
        elif kind == "command":
            warnings.append("It says things to JARVIS as if you said them (shown in the steps).")
        elif kind == "webhook":
            warnings.append(f"It sends a web request to {str(step.get('url'))[:120]}.")
        elif kind == "create_task":
            warnings.append("It starts background tasks.")
        elif kind in ("sleep", "set_mode"):
            warnings.append("It changes JARVIS's mode or puts it to sleep.")
        for key in _NESTED:
            if key in step:
                if not isinstance(step[key], list):
                    errors.append(f"A step's “{key}” isn't a list of steps.")
                else:
                    _check_steps(step[key], depth + 1, count, errors, warnings)
