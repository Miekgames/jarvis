"""The Guardian's fixed rules: plain code, checked on every action JARVIS takes.

These are the floor. The Guardian's AI sits on top and may make a decision
stricter -- ask instead of allow, block instead of ask -- but nothing it says,
and nothing any page, email or model says, loosens one of these.

Each rule returns a Verdict: allow, ask (the owner approves this one action),
or block. The strictest verdict of all the rules is the one that stands.

  lockdown      while JARVIS is locked down, only reading, looking and stopping
                things is allowed
  money         anything that pays, buys, transfers or checks out asks every time -- except (3.0) an order
                JARVIS's own orderer checked against every one of the owner's ordering limits, which waits
                out a spoken undo window instead
  credentials   a secret (API key, token, private key, password in a URL) in
                something leaving the PC is blocked; written into a file, asks
  tainted       after a web page or email tried to give orders, any action asks
  paths         changing the operating system's files, or credential files, is blocked
  commands      a command that wipes disks, deletes recursively, disables
                security or downloads-and-runs is blocked; any other command asks
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

ALLOW, ASK, BLOCK = "allow", "ask", "block"
_RANK = {ALLOW: 0, ASK: 1, BLOCK: 2}


@dataclass
class Verdict:
    action: str = ALLOW
    rule: str = ""
    why: str = ""
    by: str = "rules"
    detail: Dict[str, Any] = field(default_factory=dict)

    def stricter_than(self, other: "Verdict") -> bool:
        return _RANK[self.action] > _RANK[other.action]


def strictest(verdicts: Iterable[Verdict]) -> Verdict:
    best = Verdict()
    for verdict in verdicts:
        if verdict.stricter_than(best):
            best = verdict
    return best


# -- which actions only read --------------------------------------------------------------
# Permissions that only look: their tools change nothing.
READ_PERMISSIONS = frozenset({"files.read", "apps.read", "system.info", "web.search", "web.fetch",
                              "calendar.read", "email.read", "contacts.read", "notifications.read",
                              "dev.workspace", "github.read"})
_READ_NAME = re.compile(r"^(?:list|show|read|get|search|find|what|check|look|recall|describe|explain|"
                        r"how_long|when|where|define|convert|calculate|weather|world_clock|wikipedia|"
                        r"news|live_lookup|web_search|calendar_view|system_status|security_status|"
                        r"open_loops|ask_brain|knowledge|goal_progress|life_goals|workout_history|"
                        r"exercise_progress|my_habits|mail_replies_waiting|local_models|run_diagnostics|"
                        r"what_went_wrong|help|summari[sz]e|app_windows|app_read|browser_read|screen_recap)", re.I)
# Stopping things must always work -- above all in a lockdown.
STOPPING = frozenset({"security_lockdown", "stop_task", "stop_all_tasks", "stop_away_work", "stop_building",
                      "stop_agent", "discord_hang_up", "pause_loop", "stop_loop", "stop_research_watch",
                      "control_task", "cancel_reminder", "end_workout", "browser_close", "discard_edit",
                      "discard_mail_reply", "remote_stop", "remote_pause", "remote_disconnect",
                      "remote_status"})


def only_reads(tool: str, permission: str = "", risk: str = "low") -> bool:
    if risk not in ("", "low"):
        return False
    if permission in READ_PERMISSIONS:
        return True
    return bool(_READ_NAME.match(tool or ""))


# -- rule: lockdown ------------------------------------------------------------------------------
def rule_lockdown(locked: bool, tool: str, permission: str, risk: str) -> Verdict:
    if not locked or tool in STOPPING or tool in ("security_status", "security_unlock") \
            or only_reads(tool, permission, risk):
        return Verdict()
    return Verdict(BLOCK, "lockdown", "JARVIS is locked down: only reading and stopping things is allowed "
                                      "until you unlock it at the PC.")


# -- rule: money ---------------------------------------------------------------------------------
_MONEY_TOOL = re.compile(r"purchase|checkout|pay(?:ment)?s?\b|transfer_money|send_money|buy_|order_item|wallet|"
                         r"crypto|trade", re.I)
_MONEY_WORDS = re.compile(r"\b(?:buy\s+now|place\s+(?:your\s+)?order|checkout|check\s+out|pay(?:\s+now)?|"
                          r"purchase|complete\s+purchase|send\s+money|transfer|confirm\s+payment|add\s+card)\b", re.I)
_CLICKS = ("app_click", "browser_click", "use_app", "app_keys", "pc_click", "do_on_pc")


def rule_money(tool: str, arguments: Dict[str, Any]) -> Verdict:
    if tool == "shop_order":
        # 3.0 ordering: the owner set limits for orders that go without asking -- a trusted shop, their limited
        # card, a per-order and a monthly cap, and ordering on its own switched on and allowed. `cleared` is set by
        # the orderer's own check of those limits (shopping_tools._prepare, which replaces whatever the request
        # said) just before this rule runs. Cleared orders wait out the undo window instead of asking; any other
        # order asks, as does anything else that spends money.
        return Verdict() if arguments.get("cleared") is True else Verdict(
            ASK, "money", "this order is outside your ordering limits")
    if _MONEY_TOOL.search(tool or ""):
        return Verdict(ASK, "money", "this would spend or move money")
    if tool in _CLICKS:
        target = " ".join(str(arguments[k]) for k in ("target", "goal", "keys") if arguments.get(k))
        if _MONEY_WORDS.search(target):
            return Verdict(ASK, "money", f"“{target[:60]}” looks like paying or buying")
    return Verdict()


# -- rule: credentials -----------------------------------------------------------------------------
# Leaving the PC: to people, services, or another app's input box.
OUTGOING = frozenset({"send_email", "send_mail_reply", "redraft_mail_reply", "discord_send_project",
                      "change_with_api", "browser_type", "app_type", "app_copy_between", "use_app",
                      "send_file_to_device", "continue_on_phone", "post_update", "publish", "share",
                      "pc_type", "pc_clipboard", "do_on_pc", "automation_webhook"})
_WRITES = frozenset({"write_file", "save_skill", "remember", "capture", "make_checklist", "add_to_checklist",
                     "edit_yourself", "propose_code_change"})


def _texts(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _texts(v)]
    return []


def secrets_in(arguments: Dict[str, Any]) -> List[str]:
    """Kinds of secret found in an action's arguments (API keys, tokens, private keys...)."""
    from ..core.screening import screener

    found: List[str] = []
    for text in _texts(arguments):
        _, counts = screener.strip_credentials(text)
        found += [label for label in counts if label not in found]
    return found


def rule_credentials(tool: str, arguments: Dict[str, Any]) -> Verdict:
    kinds = secrets_in(arguments)
    if not kinds:
        return Verdict()
    if tool in OUTGOING:
        return Verdict(BLOCK, "credentials", f"it would send a secret ({', '.join(kinds)}) off this PC",
                       detail={"kinds": kinds})
    if tool in _WRITES:
        return Verdict(ASK, "credentials", f"it would write a secret ({', '.join(kinds)}) down",
                       detail={"kinds": kinds})
    return Verdict(ASK, "credentials", f"there's a secret ({', '.join(kinds)}) in what it would do",
                   detail={"kinds": kinds})


# -- rule: tainted ---------------------------------------------------------------------------------
def rule_tainted(request: Optional[Dict[str, Any]], tool: str, permission: str, risk: str) -> Verdict:
    if not request or not request.get("tainted") or tool in STOPPING or only_reads(tool, permission, risk):
        return Verdict()
    return Verdict(ASK, "tainted", "something JARVIS read during this request tried to give it orders ("
                   + "; ".join(request["tainted"][:2]) + ")")


# -- rule: paths -----------------------------------------------------------------------------------
_PROTECTED_PATH = re.compile(r"(?:^|[\\/])(?:windows|program files(?: \(x86\))?|programdata|system32|syswow64|"
                             r"boot|\$recycle\.bin|system volume information)(?:[\\/]|$)"
                             r"|[\\/]\.(?:ssh|aws|gnupg|kube|docker)(?:[\\/]|$)"
                             r"|[\\/]appdata[\\/]roaming[\\/]microsoft[\\/](?:credentials|protect|crypto)"
                             r"|(?:^|[\\/])(?:id_rsa|id_ed25519|credentials(?:\.json)?|\.env|[^\\/]*\.pem|[^\\/]*\.key)$",
                             re.I)
_CHANGES_FILES = frozenset({"write_file", "delete_file", "move_file", "trash", "organise_folder",
                            "organize_folder", "rename_file", "copy_file"})


def rule_paths(tool: str, arguments: Dict[str, Any]) -> Verdict:
    if tool not in _CHANGES_FILES:
        return Verdict()
    for key in ("path", "source", "destination", "target", "folder", "directory"):
        value = str(arguments.get(key) or "")
        if value and _PROTECTED_PATH.search(value.replace("/", "\\")):
            return Verdict(BLOCK, "paths", f"“{value[:80]}” belongs to Windows or holds credentials")
    return Verdict()


# -- rule: commands --------------------------------------------------------------------------------
_DANGEROUS_COMMAND = re.compile(
    r"\bformat\s+[a-z]:|\bdiskpart\b|\bcipher\s+/w\b|\bbcdedit\b|\bvssadmin\s+delete\b|\bwbadmin\s+delete\b"
    r"|\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r|\brmdir\s+/s\b|\brd\s+/s\b|\bdel\s+(?:/[a-z]\s+)*/s\b"
    r"|\bremove-item\b[^\n]*-recurse"
    r"|\breg\s+delete\b|\bset-mppreference\b[^\n]*-disable|\bnetsh\s+advfirewall\s+set\b[^\n]*off"
    r"|-(?:enc|encodedcommand)\b|\b(?:iex|invoke-expression)\b"
    r"|\b(?:curl|wget|invoke-webrequest|iwr)\b[^\n|]*\|\s*(?:iex|sh|bash|powershell|pwsh|cmd)"
    r"|\bshutdown\s+/[srp]\b|\bnet\s+user\b[^\n]*\s/add|\bschtasks\s+/create\b|\btakeown\b|\bicacls\b[^\n]*/grant",
    re.I)
_COMMAND_KEYS = ("command", "cmd", "script", "shell", "commandline")
# Tools whose look-only commands run without asking (security/commands.py decides).
LOOKING_COMMANDS = frozenset({"run_command"})


def rule_commands(tool: str, arguments: Dict[str, Any]) -> Verdict:
    command = next((str(arguments[k]) for k in _COMMAND_KEYS if arguments.get(k)), "")
    if not command:
        return Verdict()
    if _DANGEROUS_COMMAND.search(command):
        return Verdict(BLOCK, "commands", f"“{command[:80]}” could wipe data or switch off protection",
                       detail={"command": command[:300]})
    if tool in LOOKING_COMMANDS:
        # The owner's rule: a terminal command that only looks runs straight away.
        # Whether it only looks is judged here, by the fixed list, never by the model.
        from .commands import reads_only

        fine, why = reads_only(command)
        if fine:
            return Verdict()
        return Verdict(ASK, "commands", f"it would change something on the PC ({why}): “{command[:80]}”",
                       detail={"command": command[:300]})
    return Verdict(ASK, "commands", f"it would run a command: “{command[:80]}”", detail={"command": command[:300]})


# -- rule: devices ---------------------------------------------------------------------------------
REMOTE_VIEW = frozenset({"pc_screenshot"})
REMOTE_CONTROL = frozenset({"do_on_pc", "pc_click", "pc_type", "pc_keys", "pc_scroll", "pc_drag", "pc_window",
                            "pc_clipboard", "remote_resume"})


def rule_devices(tool: str, request: Optional[Dict[str, Any]]) -> Verdict:
    """The real desktop, from another device, only for a device the owner authorized for it."""
    if tool not in REMOTE_VIEW and tool not in REMOTE_CONTROL:
        return Verdict()
    if not request:
        return Verdict(BLOCK, "devices", "JARVIS only takes the mouse and keyboard for something you ask for, "
                                         "never for background work")
    if request.get("local"):
        return Verdict()
    need = "can_view" if tool in REMOTE_VIEW else "can_control"
    if (request.get("authorized") or {}).get(need):
        return Verdict()
    return Verdict(BLOCK, "devices", "this device isn't authorized to " + ("see the PC's screen" if need == "can_view"
                   else "control the PC") + ". Authorize it at the PC: say “authorize my phone” there")


_ADDRESS_KEYS = ("url", "urls", "link", "links", "href", "address", "site", "domain", "host", "endpoint",
                 "webhook", "page", "to_url")
# A link written in a message, note or email isn't JARVIS contacting the site.
_TEXT_KEYS = ("text", "body", "content", "message", "note", "notes", "title", "summary", "description", "what",
              "reply", "draft", "caption", "subject")


def _addresses(arguments: Dict[str, Any], depth: int = 0) -> List[str]:
    """Web addresses an action is handed: under address-like keys, or values that are links."""
    found: List[str] = []
    if depth > 3 or not isinstance(arguments, dict):
        return found
    for key, value in arguments.items():
        values = value if isinstance(value, (list, tuple)) else [value]
        for item in values:
            if isinstance(item, dict):
                found.extend(_addresses(item, depth + 1))
            elif isinstance(item, str):
                name = str(key).lower()
                if name in _ADDRESS_KEYS or (name not in _TEXT_KEYS
                                             and item.strip().lower().startswith(("http://", "https://"))):
                    found.append(item.strip())
    return found


def rule_sites(tool: str, arguments: Dict[str, Any]) -> Verdict:
    """A site the owner blocked is never contacted, by any tool (network access permissions)."""
    from ..services.web_safety import blocked_by_owner, site_of

    for address in _addresses(arguments):
        site = blocked_by_owner(site_of(address))
        if site:
            return Verdict(BLOCK, "sites", f"you've blocked JARVIS from contacting {site}. "
                                           f"Say “unblock {site}” to allow it again")
    return Verdict()


def check(tool: str, arguments: Dict[str, Any], permission: str = "", risk: str = "low", locked: bool = False,
          request: Optional[Dict[str, Any]] = None) -> Verdict:
    """Every fixed rule, the strictest verdict winning."""
    arguments = arguments if isinstance(arguments, dict) else {}
    return strictest([
        rule_devices(tool, request),
        rule_lockdown(locked, tool, permission, risk),
        rule_money(tool, arguments),
        rule_credentials(tool, arguments),
        rule_tainted(request, tool, permission, risk),
        rule_paths(tool, arguments),
        rule_commands(tool, arguments),
        rule_sites(tool, arguments),
    ])
