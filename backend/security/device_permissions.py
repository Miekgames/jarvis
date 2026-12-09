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
"""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, List, NamedTuple, Optional

SETTING = "device_permissions"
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
          "Editing, applying and rolling back changes to JARVIS itself. Reading its code is always fine.",
          frozenset({"code.self_modify"}), False),
    Group("apps", "Use and close other apps",
          "Clicking, typing and closing apps on the PC for you.", frozenset({"apps.control", "apps.close"}), True),
    Group("email", "Send email", "Sending mail and replies (each one still asks you first).",
          frozenset({"email.send"}), True),
    Group("home_security", "Locks and cameras", "Smart-home locks, alarms and cameras.",
          frozenset({"smarthome.security"}), True),
    Group("coding", "Build and test projects",
          "Running builds and tests, Claude Code projects, git and GitHub changes.",
          frozenset({"dev.execute", "code.delegate", "dev.git_write", "github.write"}), True),
]
BY_KEY: Dict[str, Group] = {g.key: g for g in GROUPS}
_GROUP_OF: Dict[str, Group] = {p: g for g in GROUPS for p in g.permissions}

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


def allowed_for(stored: Optional[Dict[str, Any]], device: str) -> Dict[str, bool]:
    """Every switch for one device: its defaults with the owner's changes on top."""
    out = defaults()
    changes = ((stored or {}).get(device) or {}) if device else {}
    for key, value in changes.items():
        if key in out:
            out[key] = bool(value)
    return out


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
           at_pc: bool) -> Dict[str, Any]:
    """The new stored value after switching some groups for one device.

    Raises PermissionError when this would give a device more than it has and
    the request isn't at the PC; KeyError for a switch that doesn't exist.
    """
    if not device:
        raise KeyError("Which device?")
    unknown = [k for k in updates if k not in BY_KEY]
    if unknown:
        raise KeyError(f"There's no device switch called {unknown[0]}.")
    current = allowed_for(stored, device)
    giving = [k for k, v in updates.items() if v and not current.get(k)]
    if giving and not at_pc:
        names = ", ".join(BY_KEY[k].label.lower() for k in giving)
        raise PermissionError(f"Allowing a device more ({names}) can only be done at the PC itself. "
                              "Taking things away works from anywhere.")
    result = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    mine = dict(result.get(device) or {})
    for key, value in updates.items():
        if bool(value) == BY_KEY[key].default:
            mine.pop(key, None)          # back to the default: nothing to remember
        else:
            mine[key] = bool(value)
    if mine:
        result[device] = mine
    else:
        result.pop(device, None)
    return result


def forget(stored: Optional[Dict[str, Any]], device: str) -> Dict[str, Any]:
    """A disconnected device's switches go with it."""
    return {k: v for k, v in (stored or {}).items() if k != device}


def describe(stored: Optional[Dict[str, Any]], device: str) -> List[Dict[str, Any]]:
    allowed = allowed_for(stored, device)
    return [{"key": g.key, "label": g.label, "description": g.description, "allowed": allowed[g.key],
             "default": g.default} for g in GROUPS]


def refusal(group: Group, device_name: str) -> str:
    return (f"From {device_name} I can't do that: “{group.label.lower()}” is switched off for this "
            "device. You can allow it at the PC (Devices panel), or do it there.")
