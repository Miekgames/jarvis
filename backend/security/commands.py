"""Which terminal commands only LOOK.

The owner's rule (2026-12-04): a command that only reads -- ipconfig, dir,
systeminfo, git status -- runs straight away; anything that changes something
waits for their OK, texted to them on Discord. This module is the judge of
"only reads", and it lives with the Guardian's fixed rules so that the model
asking for a command never gets to decide it.

It is an allowlist, not a denylist. A command is look-only when EVERY part of
it (split at pipes, `;`, `&&`, `||` and new lines) is a known reading command
whose arguments can't make it write. Anything unknown, anything that could run
other code -- brackets, script blocks, `$(...)`, redirection to a file, the
call operator -- counts as a change, and asks. Getting this wrong in the safe
direction costs the owner one tap; in the other direction it costs whatever
the command did.
"""
from __future__ import annotations

import re
from typing import List, Tuple

# Characters that let a command run something else or write somewhere.
_UNSAFE = re.compile(r"[(){}<>`&]|\$\(|@\(|@\{|\[[\w.]+\]::|\bstart-process\b|\binvoke-", re.I)
_SPLIT = re.compile(r"\|\||&&|[|;\n]")

# Programs that only read, whatever they're given (except the options listed).
_ALWAYS: dict = {
    "ipconfig": r"/(?:release|renew|flushdns|registerdns|setclassid)",
    "systeminfo": None, "whoami": None, "hostname": None, "tasklist": None, "ping": None,
    "tracert": None, "pathping": None, "nslookup": None, "netstat": None, "getmac": None,
    "where": None, "where.exe": None, "ver": None, "vol": None, "driverquery": None,
    "dir": None, "ls": None, "tree": None, "type": None, "cat": None, "more": None,
    "echo": None, "findstr": None, "find": None, "fc": None, "nvidia-smi": r"-(?:r|pm|pl|e|c|ac|rac|lgc|rgc|lmc)\b|--(?!query|format|id|help)",
    "arp": r"-[ds]\b", "sort": r"/o\b",
    "get-childitem": None, "gci": None, "get-content": None, "gc": None, "get-item": None,
    "get-process": None, "gps": None, "ps": None, "get-service": None, "gsv": None,
    "get-date": None, "get-location": None, "pwd": None, "get-volume": None, "get-psdrive": None,
    "get-netipaddress": None, "get-netadapter": None, "get-netipconfiguration": None,
    "get-computerinfo": None, "get-ciminstance": None, "get-wmiobject": None, "get-winevent": None,
    "get-eventlog": None, "get-hotfix": None, "get-printer": None, "get-printjob": None,
    "get-pnpdevice": None, "get-disk": None, "get-physicaldisk": None, "get-partition": None,
    "get-itemproperty": None, "get-itempropertyvalue": None, "get-filehash": None, "get-acl": None,
    "get-command": None, "get-help": None, "get-host": None, "get-history": None, "get-uptime": None,
    "get-scheduledtask": None, "get-appxpackage": None, "get-package": None, "get-netroute": None,
    "get-dnsclientcache": None, "get-nettcpconnection": None, "get-counter": None, "get-timezone": None,
    "test-path": None, "test-connection": None, "test-netconnection": None,
    "resolve-dnsname": None, "measure-object": None, "measure": None, "select-object": None,
    "select": None, "sort-object": None, "where-object": None, "where": None, "?": None,
    "format-table": None, "ft": None, "format-list": None, "fl": None, "format-wide": None,
    "out-string": None, "out-host": None, "select-string": None, "sls": None,
    "group-object": None, "compare-object": None, "convertto-json": None, "convertto-csv": None,
    "write-output": None,
}
# Programs that read only with certain first words.
_SUBCOMMANDS: dict = {
    "git": {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "describe", "blame",
            "ls-files", "shortlog", "tag", "config", "--version", "version"},
    "winget": {"list", "search", "show", "--version", "--info"},
    "sc": {"query", "qc", "queryex", "qdescription"},
    "route": {"print"},
    "pip": {"list", "show", "freeze", "--version", "-v", "-V"},
    "npm": {"ls", "list", "view", "outdated", "-v", "--version"},
    "python": {"--version", "-V"}, "py": {"--version", "-V", "--list", "-0"},
    "node": {"--version", "-v"},
    "wsl": {"--list", "-l", "--status", "--version"},
    "powercfg": {"/list", "/l", "/query", "/q", "/a", "/availablesleepstates", "/getactivescheme"},
    "tailscale": {"status", "ip", "version", "netcheck"},
    "ollama": {"list", "ls", "ps", "show", "--version", "-v"},
}
# ...and with these words anywhere after, they'd change something after all.
_SUB_CHANGES = {
    "git": re.compile(r"\s-(?:d|D|m|M|c|C)\b|--(?:delete|move|set-upstream|unset|add|replace-all|rename)\b"
                      r"|\b(?:add|remove|rename|set-url|prune)\b|\bconfig\b(?!.*--(?:get|list|l)\b)|\btag\s+-[ad]\b"
                      r"|\btag\s+[^-\s]", re.I),
    "winget": re.compile(r"--(?:accept|force|override|install|silent)", re.I),
}
_WMIC = re.compile(r"\b(?:call|set|delete|create)\b", re.I)
_NETSH_CHANGE = re.compile(r"\b(?:set|add|delete|reset|dump|import|export|connect|disconnect|install|uninstall)\b", re.I)
# Readers that would hand over a secret: still allowed to run only with the owner's OK.
_SECRETS = re.compile(r"get-credential|get-clipboard|\.env\b|id_rsa|id_ed25519|\.pem\b|\.key\b|\.ssh[\\/]"
                      r"|credentials|vault|login data|cookies|\\protect\\", re.I)
_UPGRADE_LISTING = re.compile(r"^upgrade(?:\s+--?(?:include-unknown|u|disable-interactivity|accept-source-agreements))*\s*$", re.I)


def _words(part: str) -> List[str]:
    return [w for w in re.split(r"\s+", part.strip()) if w]


def _part_reads(part: str) -> Tuple[bool, str]:
    words = _words(part)
    if not words:
        return True, ""
    name = words[0].lower()
    if name.endswith(".exe"):
        name = name[:-4]
    rest = " ".join(words[1:])
    if name in _ALWAYS:
        bad = _ALWAYS[name]
        if bad and re.search(bad, rest, re.I):
            return False, f"“{words[0]}” with those options changes something"
        if name.startswith(("out-", "format-")) and re.search(r"-(?:filepath|literalpath|outfile)\b", rest, re.I):
            return False, "it writes to a file"
        return True, ""
    if name in _SUBCOMMANDS:
        first = words[1].lower() if len(words) > 1 else ""
        if name == "winget" and _UPGRADE_LISTING.match(rest):
            return True, ""                      # "winget upgrade" on its own only lists
        if first not in _SUBCOMMANDS[name]:
            return False, f"“{words[0]} {first}”".rstrip() + " can change things"
        changes = _SUB_CHANGES.get(name)
        if changes and changes.search(" " + rest):
            return False, f"“{words[0]} {first}” with those options changes something"
        return True, ""
    if name == "wmic":
        return (not _WMIC.search(rest)), "wmic can change settings"
    if name == "netsh":
        return ("show" in rest.lower() and not _NETSH_CHANGE.search(rest)), "netsh can change network settings"
    return False, f"“{words[0]}” isn't on the list of commands that only look"


def reads_only(command: str) -> Tuple[bool, str]:
    """(True, "") when the whole command only looks; else (False, why it counts as a change)."""
    text = (command or "").strip()
    if not text:
        return False, "there's no command"
    if _UNSAFE.search(text):
        return False, "it uses brackets, redirection or operators that can run other commands"
    if _SECRETS.search(text):
        return False, "it reads something that could hold a password or key"
    for part in _SPLIT.split(text):
        fine, why = _part_reads(part)
        if not fine:
            return False, why
    return True, ""
