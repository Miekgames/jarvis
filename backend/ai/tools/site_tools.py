"""Sites JARVIS may not contact (2.0 security: network access permissions).

  "block example.com", "never let JARVIS visit example.com", "stop JARVIS contacting example.com",
  "unblock example.com" (asks first), "which sites have I blocked?".

A blocked site is refused everywhere JARVIS touches the web -- pages it reads, search results and
sources, its own browser -- and the Security Guardian refuses any tool handed its address (an
automation's web request included). See services/web_safety.py and security/rules.rule_sites.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...services import web_safety
from .registry import ToolRegistry, fail, ok

def _address(n: int) -> str:
    return rf"(?P<site{n}>[^\s,;]+\.[^\s,;]+)"


_BLOCK = re.compile(
    rf"(?:please\s+)?(?:block|ban|blacklist)\s+(?:jarvis\s+from\s+(?:going\s+to\s+|visiting\s+|contacting\s+|using\s+)?)?"
    rf"(?:the\s+(?:site|website)\s+)?{_address(1)}(?:\s+(?:for|from)\s+jarvis)?(?:\s+for\s+good)?"
    rf"|never\s+let\s+(?:jarvis|yourself)\s+(?:go\s+to|visit|open|contact|use|connect\s+to|read)\s+{_address(2)}(?:\s+again)?"
    rf"|stop\s+(?:jarvis|yourself)\s+(?:from\s+)?(?:going\s+to|visiting|opening|contacting|using|connecting\s+to|reading)"
    rf"\s+{_address(3)}",
    re.I)
_UNBLOCK = re.compile(
    rf"(?:please\s+)?(?:unblock|unban)\s+(?:the\s+(?:site|website)\s+)?{_address(1)}"
    rf"|(?:allow|let)\s+(?:jarvis\s+(?:to\s+)?(?:go\s+to|visit|contact|use|open)\s+)?{_address(2)}\s+again",
    re.I)
_LIST = re.compile(
    r"(?:which|what)\s+(?:sites|websites)\s+(?:are|have\s+i|did\s+i|have\s+you\s+been)\s+(?:been\s+)?blocked"
    r"|(?:which|what)\s+(?:sites|websites)\s+(?:can(?:'|’)?t|cannot|may\s+not)\s+(?:jarvis|you)\s+(?:visit|contact|go\s+to)"
    r"|(?:show|list)\s+(?:me\s+)?(?:the\s+|my\s+)?blocked\s+(?:sites|websites)|my\s+blocked\s+(?:sites|websites)",
    re.I)


# "block setup.exe" is about a file, not a site (some of these are real endings for sites, but rare).
_FILE_ENDINGS = frozenset({"exe", "msi", "bat", "cmd", "ps1", "dll", "scr", "vbs", "js", "jar", "lnk", "iso", "img",
                           "pdf", "doc", "docx", "docm", "xls", "xlsx", "xlsm", "ppt", "pptx", "txt", "csv", "jpg",
                           "jpeg", "png", "gif", "mp3", "mp4", "wav", "zip", "rar", "7z", "py", "json", "log"})


def site_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip(".!?").split())
    if _LIST.fullmatch(said):
        return "blocked_sites", {}
    for pattern, tool in ((_UNBLOCK, "unblock_site"), (_BLOCK, "block_site")):
        found = pattern.fullmatch(said)
        if found is not None:
            site = web_safety.site_of(next((v for v in found.groupdict().values() if v), ""))
            if site and site.rsplit(".", 1)[-1] not in _FILE_ENDINGS:
                return tool, {"site": site}
    return None


async def _save(ctx, sites: List[str]) -> List[str]:
    now = web_safety.set_own_sites(sites)
    store = ctx.get("settings_store")
    if store is not None:
        await store.set(web_safety.SITES_SETTING, {"sites": now})
    return now


async def _audit(ctx, event: str, site: str) -> None:
    audit = ctx.get("audit")
    if audit is not None:
        await audit.record(event, subject=site, detail={"site": site})


def _listed(sites: List[str]) -> str:
    if not sites:
        return "You haven't blocked any sites. (The content filter still blocks its categories.)"
    return (f"JARVIS won't contact {len(sites)} site{'s' if len(sites) != 1 else ''} you blocked: "
            + ", ".join(sites) + ". That covers pages it reads, search results, its own browser, and any "
            "tool or automation handed the address.")


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "block_site",
        "Block a website so JARVIS never contacts it: not read, not listed in results, not opened in its "
        "browser, and the Security Guardian refuses any tool or automation handed its address. Covers the "
        "site's subdomains too. 'block example.com', 'never let JARVIS visit example.com'.",
        {"type": "object", "properties": {
            "site": {"type": "string", "description": "The site, e.g. example.com"},
        }, "required": ["site"]},
        category="security network block site website domain contact never visit",
    )
    async def block_site(ctx, site: str):
        name = web_safety.site_of(site)
        if not name:
            return fail(f"“{site}” isn't a site's name. Say it like example.com.")
        if web_safety.blocked_by_owner(name):
            return ok({"sites": web_safety.own_sites()}, f"{name} is already blocked. " + _listed(web_safety.own_sites()))
        if len(web_safety.own_sites()) >= web_safety.MOST_SITES:
            return fail(f"That's {web_safety.MOST_SITES} blocked sites already; unblock one first.")
        now = await _save(ctx, web_safety.own_sites() + [name])
        await _audit(ctx, "network.site_blocked", name)
        return ok({"site": name, "sites": now}, f"Blocked {name} (and its subdomains): JARVIS won't contact it. "
                                                f"“unblock {name}” allows it again.")

    @registry.add(
        "unblock_site",
        "Allow JARVIS to contact a website the owner blocked before. Asks first. 'unblock example.com'.",
        {"type": "object", "properties": {
            "site": {"type": "string", "description": "The site, e.g. example.com"},
        }, "required": ["site"]},
        category="security network unblock allow site website domain",
        risk="high",                         # takes away a protection: asks, as it says
        confirm_summary=lambda a: f"Allow JARVIS to contact {web_safety.site_of(a.get('site', '')) or a.get('site', '?')} again?",
    )
    async def unblock_site(ctx, site: str):
        name = web_safety.site_of(site)
        if not name or name not in web_safety.own_sites():
            listed = web_safety.own_sites()
            return fail(f"{name or site} isn't on your blocked list. "
                        + (f"Blocked: {', '.join(listed)}." if listed else "You haven't blocked any sites."))
        now = await _save(ctx, [s for s in web_safety.own_sites() if s != name])
        await _audit(ctx, "network.site_unblocked", name)
        still = web_safety.blocked_host(name)
        return ok({"site": name, "sites": now}, f"Unblocked {name}: JARVIS may contact it again."
                  + (f" (The content filter still blocks it: {still}.)" if still else ""))

    @registry.add(
        "blocked_sites",
        "List the websites the owner has blocked JARVIS from contacting. 'which sites have I blocked?'.",
        {"type": "object", "properties": {}},
        category="security network blocked sites websites list",
    )
    async def blocked_sites(ctx):
        sites = web_safety.own_sites()
        return ok({"sites": sites}, _listed(sites))
