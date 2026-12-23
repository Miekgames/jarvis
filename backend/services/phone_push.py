"""Which notifications reach the phone, and where a tap on one opens (3.0, idea 10).

Every notification used to go to every phone that turned them on, and a tap always opened the start page. Now the
owner picks, in the Notifications panel's "On your phone" part:

  * the kinds that come through: reminders (and the calendar, countdowns, follow-ups), messages (email), answers
    (research, agents, tasks and routines finishing), security (the Guardian, cards waiting for a yes, spending)
    and everything else (JARVIS itself: updates, the PC's health);
  * quiet hours on the phone (say 22:00 to 07:00): only the critical ones come through then;
  * "only while I'm away from the PC": nothing doubles up on the phone while they're at the desk.

Critical notifications always come through. Whatever doesn't go to the phone is still in JARVIS's list, as before.
A tap opens the part it's about: a reminder opens Reminders, an email Email, a security one Security.
"""
from __future__ import annotations

from datetime import datetime, time as clock_time
from typing import Any, Dict, Optional, Tuple

SETTING = "phone_notifications"
GROUPS = ("reminders", "messages", "answers", "security", "system")
LABELS = {"reminders": "Reminders and the calendar", "messages": "Messages (email)",
          "answers": "Answers and finished jobs", "security": "Security and things waiting for your yes",
          "system": "Everything else (updates, the PC's health)"}
_SOURCES = {
    "reminders": {"scheduler", "calendar", "countdowns", "followup", "checklists", "reminders", "timers"},
    "messages": {"email", "mail", "integrations", "discord", "texts", "calls"},
    "answers": {"research", "agents", "tasks", "goals", "chains", "automations", "automation", "ai", "handoff",
                "documents", "images", "code", "devtools", "deploy"},
    "security": {"security", "confirm", "ai_apps", "spending", "shopping", "owner", "guardian", "permissions"},
}
_OPENS = {"reminders": "reminders", "messages": "email", "answers": "", "security": "security", "system": "notifications"}
DEFAULTS: Dict[str, Any] = {"groups": {g: True for g in GROUPS}, "quiet": {"on": False, "from": "22:00", "to": "07:00"},
                            "away_only": False}


def group_of(record: Dict[str, Any]) -> str:
    source = (record.get("source") or "").lower()
    if record.get("title") == "Reminder" or source.startswith("reminder") or source == "brain":
        return "reminders"                     # the brain's "Good morning", "Your day", "Your week" too
    for group, sources in _SOURCES.items():
        if source in sources:
            return group
    return "system"


def rules_of(stored: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The owner's choices over the defaults (everything comes through, as before 3.0)."""
    stored = stored if isinstance(stored, dict) else {}
    groups = {g: bool((stored.get("groups") or {}).get(g, True)) for g in GROUPS}
    quiet = {**DEFAULTS["quiet"], **{k: v for k, v in (stored.get("quiet") or {}).items() if k in ("on", "from", "to")}}
    quiet["on"] = bool(quiet["on"])
    return {"groups": groups, "quiet": quiet, "away_only": bool(stored.get("away_only", False))}


def _hhmm(text: Any) -> Optional[clock_time]:
    try:
        hours, minutes = str(text).strip().split(":")
        return clock_time(int(hours), int(minutes))
    except (ValueError, TypeError):
        return None


def in_quiet_hours(quiet: Dict[str, Any], now: datetime) -> bool:
    start, end = _hhmm(quiet.get("from")), _hhmm(quiet.get("to"))
    if not quiet.get("on") or start is None or end is None or start == end:
        return False
    here = now.time()
    return start <= here < end if start < end else (here >= start or here < end)      # 22:00-07:00 runs past midnight


def opens(record: Dict[str, Any]) -> str:
    """Where a tap on it opens: "/?open=reminders", or the start page."""
    if (record.get("source") or "").lower() == "brain":
        return "/?open=morning" if record.get("title") == "Good morning" else "/?open=brain"   # the morning card (3.0)
    panel = _OPENS.get(group_of(record), "")
    return f"/?open={panel}" if panel else "/"


def decide(record: Dict[str, Any], stored: Optional[Dict[str, Any]], now: datetime,
           away: Optional[bool] = None) -> Tuple[bool, str]:
    """(send it to the phone?, why not). `away`: whether the owner is away from the PC (None: not known)."""
    if (record.get("priority") or "") == "critical":
        return True, ""
    if (record.get("source") or "") == "phone_drop":
        return False, "it came from the phone"                 # "From your phone: photo.jpg" is for the PC
    rules = rules_of(stored)
    if record.get("digest"):                               # "3 notifications while you were playing": if any kind is on
        if not any(rules["groups"].values()):
            return False, "every kind is off for the phone"
    elif not rules["groups"][group_of(record)]:
        return False, f"{group_of(record)} are off for the phone"
    if in_quiet_hours(rules["quiet"], now):
        return False, "the phone's quiet hours"
    if rules["away_only"] and away is False:
        return False, "the owner is at the PC"
    return True, ""


def validate(body: Dict[str, Any]) -> Dict[str, Any]:
    """What the screen sent, checked: unknown kinds dropped, times as HH:MM."""
    rules = rules_of(body)
    for key in ("from", "to"):
        if _hhmm(rules["quiet"][key]) is None:
            raise ValueError("Quiet hours need times like 22:00 and 07:00.")
        found = _hhmm(rules["quiet"][key])
        rules["quiet"][key] = f"{found.hour:02d}:{found.minute:02d}"
    return rules


__all__ = ["DEFAULTS", "GROUPS", "LABELS", "SETTING", "decide", "group_of", "in_quiet_hours", "opens", "rules_of",
           "validate"]
