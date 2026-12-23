"""What each device may do with the PC, on top of the main permissions.

The owner's choice (2026-12-05): safe defaults per device, adjustable in the
Devices panel. Away from the PC the riskiest things -- shutting the PC down,
deleting files, the terminal, changing JARVIS's own code -- are off until the
owner allows them for that device. Taking a permission away works from
anywhere; giving one only at the PC itself, so a lost phone can't hand itself
more.

Who "a device" is, for the request being handled (security.context):

  * at the PC itself (typed there, or the wake word)     -> no device limits;
  * a paired device (its token: phone, the iPhone app, an
    authorized Discord account)                          -> its own switches;
  * Discord before it's authorized as a device           -> the "discord" switches;
  * anything else reaching JARVIS (a browser on another
    device that was never paired)                        -> the "unpaired" switches;
  * JARVIS's own background work, started by nobody     -> no device limits.

Work a device starts and that runs later (a background task) carries the
device with it, so it can't be used to get around these switches.

A change can be for a while ("let my phone delete files for an hour"): the time it runs out is
kept beside it (UNTIL), and from that moment the switch reads as its default again -- straight
away, whether or not the reliability check has tidied it up and said so yet (sweep()).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, FrozenSet, List, NamedTuple, Optional, Tuple

SETTING = "device_permissions"
UNTIL = "_until"                       # {device: {switch: when it runs out (ISO, UTC)}}
LONGEST_MINUTES = 7 * 24 * 60
UNPAIRED = "unpaired"
DISCORD = "discord"
TASK_KEY = "_from_device"


class Group(NamedTuple):
    key: str
    label: str
    description: str
    permissions: FrozenSet[str]
    default: bool


GROUPS: List[Group] = [
    Group("power", "Shut down, restart or sleep the PC",
          "Locking the PC and cancelling a shutdown always work.", frozenset({"system.power"}), False),
    Group("delete", "Delete files", "Moving files to the recoverable trash.", frozenset({"files.delete"}), False),
    Group("terminal", "Run terminal commands", "Any command in a terminal, even look-only ones.",
          frozenset({"shell.execute"}), False),
    Group("self_edit", "Change JARVIS's own code",
          "Editing, applying and rolling back changes to JARVIS itself, and publishing its updates. "
          "Reading its code is always fine.",
          frozenset({"code.self_modify"}), False),
    Group("apps", "Use and close other apps",
          "Clicking, typing and closing apps on the PC for you.", frozenset({"apps.control", "apps.close"}), True),
    Group("email", "Send email", "Sending mail and replies (each one still asks you first).",
          frozenset({"email.send"}), True),
    Group("phone", "Call and text people",
          "Calls and texts through your phone provider (each one still asks you first). Your replies to JARVIS's "
          "texts always work.", frozenset({"phone.send"}), False),
    Group("home_security", "Locks and cameras", "Smart-home locks, alarms and cameras.",
          frozenset({"smarthome.security"}), True),
    Group("coding", "Build and test projects",
          "Running builds and tests, Claude Code projects, git and GitHub changes.",
          frozenset({"dev.execute", "code.delegate", "dev.git_write", "github.write"}), True),
    # By tool, not permission: restoring replaces everything JARVIS keeps and restarts it.
    Group("restore", "Restore JARVIS's data from a backup",
          "Putting JARVIS's data back as one of its backups had it, which restarts JARVIS. Each one still "
          "asks you first, and a copy of how things were is kept.", frozenset(), False),
]
BY_KEY: Dict[str, Group] = {g.key: g for g in GROUPS}
_GROUP_OF: Dict[str, Group] = {p: g for g in GROUPS for p in g.permissions}
# Publishing JARVIS itself is changing JARVIS: off for phones until allowed at the PC.
_GROUP_OF_TOOL: Dict[str, Group] = {"restore_backup": BY_KEY["restore"], "publish_update": BY_KEY["self_edit"]}

# Tools that carry a risky permission but only look, and actions that only make the PC safer.
LOOK_ONLY_TOOLS = frozenset({"read_source", "source_files"})
SAFE_ACTIONS = {"power_control": frozenset({"lock", "cancel"})}


_NESTED = ("actions", "then", "else")


def stamp(action: Any, device: Optional[str]) -> Any:
    """Saved work set up from a device keeps that device's limits, steps inside steps
    included -- and a marker smuggled in from elsewhere can't swap in another device's.
    Set up at the PC (no device): left as it is."""
    if not device:
        return action
    if isinstance(action, list):
        return [stamp(item, device) for item in action]
    if not isinstance(action, dict):
        return action
    out = {**action, TASK_KEY: device}
    for key in _NESTED:
        if isinstance(out.get(key), list):
            out[key] = stamp(out[key], device)
    return out


def unstamped(action: Any) -> Any:
    """The same steps with every device marker taken out (for sharing as a file)."""
    if isinstance(action, list):
        return [unstamped(item) for item in action]
    if not isinstance(action, dict):
        return action
    out = {k: v for k, v in action.items() if k != TASK_KEY}
    for key in _NESTED:
        if isinstance(out.get(key), list):
            out[key] = unstamped(out[key])
    return out


def defaults() -> Dict[str, bool]:
    return {g.key: g.default for g in GROUPS}


def group_for(tool: str, permission: str, arguments: Optional[Dict[str, Any]] = None) -> Optional[Group]:
    """The device switch this call needs, or None when every device may do it."""
    if tool in _GROUP_OF_TOOL:
        return _GROUP_OF_TOOL[tool]
    if not permission or tool in LOOK_ONLY_TOOLS:
        return None
    safe = SAFE_ACTIONS.get(tool)
    if safe and str((arguments or {}).get("action") or "").lower() in safe:
        return None
    return _GROUP_OF.get(permission)


def device_of(origin: Optional[Dict[str, Any]]) -> Optional[str]:
    """Which device's switches apply to this request, or None for none (the PC, background work)."""
    if not origin:
        return None
    if origin.get("device_key"):
        return str(origin["device_key"])       # saved work, running as the device that set it up
    if origin.get("local"):
        return None
    authorized = origin.get("authorized") or {}
    if authorized.get("id"):
        return str(authorized["id"])
    device = str(origin.get("device") or "")
    if not device:
        return None
    return DISCORD if device.startswith("discord:") else UNPAIRED


def _when(text: Any) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _ran_out(changes: Dict[str, Any], key: str, now: datetime) -> bool:
    until = (changes.get(UNTIL) or {}).get(key) if isinstance(changes.get(UNTIL), dict) else None
    if not until:
        return False
    when = _when(until)
    return when is None or when <= now          # unreadable counts as run out: the safe side


def allowed_for(stored: Optional[Dict[str, Any]], device: str,
                now: Optional[datetime] = None) -> Dict[str, bool]:
    """Every switch for one device: its defaults with the owner's changes on top
    (a change for a while only until it runs out)."""
    out = defaults()
    changes = ((stored or {}).get(device) or {}) if device else {}
    now = now or datetime.now(timezone.utc)
    for key, value in changes.items():
        if key in out and not _ran_out(changes, key, now):
            out[key] = bool(value)
    return out


def until_for(stored: Optional[Dict[str, Any]], device: str, now: Optional[datetime] = None) -> Dict[str, str]:
    """{switch: when its change runs out} for the changes that are for a while and still running."""
    changes = ((stored or {}).get(device) or {}) if device else {}
    now = now or datetime.now(timezone.utc)
    until = changes.get(UNTIL) if isinstance(changes.get(UNTIL), dict) else {}
    return {k: str(v) for k, v in (until or {}).items() if k in changes and not _ran_out(changes, k, now)}


def check(stored: Optional[Dict[str, Any]], device: Optional[str], tool: str, permission: str,
          arguments: Optional[Dict[str, Any]] = None) -> Optional[Group]:
    """The switch that stops this call from this device, or None if it may go ahead."""
    if device is None:
        return None
    group = group_for(tool, permission, arguments)
    if group is None:
        return None
    return None if allowed_for(stored, device).get(group.key, group.default) else group


def change(stored: Optional[Dict[str, Any]], device: str, updates: Dict[str, bool],
           at_pc: bool, minutes: Optional[int] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The new stored value after switching some groups for one device.

    With `minutes`, the change lasts that long and the switch then goes back to its default;
    without, it stays (and any time limit on that switch is dropped).

    Raises PermissionError when this would give a device more than it has and
    the request isn't at the PC; KeyError for a switch that doesn't exist;
    ValueError for a time that isn't between a minute and a week.
    """
    if not device:
        raise KeyError("Which device?")
    unknown = [k for k in updates if k not in BY_KEY]
    if unknown:
        raise KeyError(f"There's no device switch called {unknown[0]}.")
    if minutes is not None and not 1 <= int(minutes) <= LONGEST_MINUTES:
        raise ValueError("A change for a while can last from a minute to a week.")
    now = now or datetime.now(timezone.utc)
    current = allowed_for(stored, device, now)
    giving = [k for k, v in updates.items() if v and not current.get(k)]
    if giving and not at_pc:
        names = ", ".join(BY_KEY[k].label.lower() for k in giving)
        raise PermissionError(f"Allowing a device more ({names}) can only be done at the PC itself. "
                              "Taking things away works from anywhere.")
    result = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    mine = dict(result.get(device) or {})
    until = dict(mine.pop(UNTIL, None) or {})
    for key in [k for k in until if k not in mine or _ran_out({UNTIL: until}, k, now)]:
        until.pop(key, None)             # ran out (or nothing to time): tidy as we go
        mine.pop(key, None)
    for key, value in updates.items():
        if bool(value) == BY_KEY[key].default:
            mine.pop(key, None)          # back to the default: nothing to remember
            until.pop(key, None)
        else:
            mine[key] = bool(value)
            if minutes is not None:
                until[key] = (now + timedelta(minutes=int(minutes))).isoformat()
            else:
                until.pop(key, None)
    if until:
        mine[UNTIL] = until
    if any(k != UNTIL for k in mine):
        result[device] = mine
    else:
        result.pop(device, None)
    return result


def sweep(stored: Optional[Dict[str, Any]], now: Optional[datetime] = None
          ) -> Tuple[Dict[str, Any], List[Tuple[str, str, bool]]]:
    """Changes that ran out, taken away: (the new stored value, [(device, switch, what it went back to)])."""
    now = now or datetime.now(timezone.utc)
    result: Dict[str, Any] = {}
    gone: List[Tuple[str, str, bool]] = []
    for device, changes in (stored or {}).items():
        if not isinstance(changes, dict):
            continue
        mine = dict(changes)
        until = dict(mine.pop(UNTIL, None) or {})
        for key in list(until):
            if _ran_out({UNTIL: until}, key, now):
                until.pop(key, None)
                if key in mine:
                    mine.pop(key, None)
                    if key in BY_KEY:
                        gone.append((device, key, BY_KEY[key].default))
        if until:
            mine[UNTIL] = until
        if any(k != UNTIL for k in mine):
            result[device] = mine
    return result, gone


def for_a_while(minutes: int) -> str:
    """'for an hour', 'for 30 minutes', 'for 2 days'."""
    minutes = int(minutes)
    if minutes % (24 * 60) == 0:
        days = minutes // (24 * 60)
        return "for a day" if days == 1 else f"for {days} days"
    if minutes % 60 == 0:
        hours = minutes // 60
        return "for an hour" if hours == 1 else f"for {hours} hours"
    return "for a minute" if minutes == 1 else f"for {minutes} minutes"


def forget(stored: Optional[Dict[str, Any]], device: str) -> Dict[str, Any]:
    """A disconnected device's switches go with it."""
    return {k: v for k, v in (stored or {}).items() if k != device}


def describe(stored: Optional[Dict[str, Any]], device: str) -> List[Dict[str, Any]]:
    now = datetime.now(timezone.utc)
    allowed = allowed_for(stored, device, now)
    until = until_for(stored, device, now)
    return [{"key": g.key, "label": g.label, "description": g.description, "allowed": allowed[g.key],
             "default": g.default, "until": until.get(g.key, "")} for g in GROUPS]


def refusal(group: Group, device_name: str) -> str:
    return (f"From {device_name} I can't do that: “{group.label.lower()}” is switched off for this "
            "device. You can allow it at the PC (Devices panel), or do it there.")
