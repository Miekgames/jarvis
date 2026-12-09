"""The permission report (2.0 security: permission audit reports).

Who may do what, read from what is really in force -- not from defaults:

- the capabilities JARVIS has at all (and which of them are risky);
- every paired device and what it may do away from the PC;
- every agent and what it may do (defaults, the owner's changes);
- what is connected: email, Discord, the browser extension, GitHub, Claude Code;
- what was actually used in the last 30 days: risky actions, approvals given and refused, what
  the Guardian stopped;
- every change to any of this in the last 30 days, from the audit log.

`text()` turns it into Markdown for chat, and `save()` writes that to Documents\\JARVIS Reports
when the owner asks for a copy.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.util import now_iso

logger = logging.getLogger("jarvis.permission_report")

DAYS = 30
CHANGE_EVENTS = ("permission.", "device.", "agents.permission", "agents.grant_for_run", "remote.",
                 "extension.paired", "extension.unpaired", "discord.paired", "discord.token_saved",
                 "github.token_", "email.connected", "email.disconnected", "integration.", "retention.",
                 "settings.changed", "network.")
CONNECTION_LABELS = {"email": "Email", "search": "Web search", "weather": "Weather", "github": "GitHub",
                     "home_assistant": "Home Assistant", "spotify": "Spotify", "google_calendar": "Google Calendar",
                     "gmail": "Gmail", "zoom": "Zoom", "teams": "Microsoft Teams"}


def folder() -> Path:
    return Path.home() / "Documents" / "JARVIS Reports"


def _since(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


class PermissionReport:
    def __init__(self, services: Dict[str, Any]):
        self.services = services

    def _get(self, name: str) -> Any:
        return self.services.get(name)

    async def build(self, days: int = DAYS) -> Dict[str, Any]:
        report: Dict[str, Any] = {"made_at": now_iso(), "days": days}
        for name, part in (("capabilities", self._capabilities), ("devices", self._devices),
                           ("agents", self._agents), ("connections", self._connections),
                           ("used", self._used), ("changes", self._changes)):
            try:
                report[name] = await part(days)
            except Exception as exc:
                logger.debug("report part %s failed", name, exc_info=True)
                report[name] = {"error": f"Couldn't be read: {exc}"}
        return report

    # ------------------------------------------------------------------
    async def _capabilities(self, days: int) -> Dict[str, Any]:
        from ..core import permissions as perms
        from ..services import web_safety

        service = self._get("permissions")
        rows = []
        for p in perms.REGISTRY:
            allowed = True if perms.ALL_GRANTED else bool(service.allowed(p.key)) if service is not None else False
            until = service.until(p.key) if service is not None and hasattr(service, "until") else ""
            rows.append({"key": p.key, "label": p.label, "risk": p.risk, "on": allowed, "until": until})
        return {"all_granted": bool(perms.ALL_GRANTED),
                "on": [r for r in rows if r["on"]], "off": [r for r in rows if not r["on"]],
                "risky_on": [r["label"] for r in rows if r["on"] and r["risk"] in ("high", "critical")],
                "for_a_while": [{"label": r["label"], "on": r["on"], "until": r["until"]}
                                for r in rows if r["until"] and not perms.ALL_GRANTED],
                "blocked_sites": web_safety.own_sites()}

    async def _devices(self, days: int) -> List[Dict[str, Any]]:
        from . import device_permissions as dp

        store = self._get("settings_store")
        stored = (await store.get(dp.SETTING, {}) or {}) if store is not None else {}
        registry = self._get("devices")
        paired = await registry.list() if registry is not None and hasattr(registry, "list") else []
        out = []
        def timed(key: str) -> Dict[str, str]:
            return {dp.BY_KEY[k].label: v for k, v in dp.until_for(stored, key).items() if k in dp.BY_KEY}

        for device in paired:
            allowed = dp.allowed_for(stored, device["id"])
            out.append({"name": device.get("name") or "a device", "kind": device.get("kind", ""),
                        "for_a_while": timed(device["id"]),
                        "last_seen": device.get("last_seen") or "",
                        "remote": [label for key, label in (("can_view", "see the screen"),
                                                            ("can_control", "use the mouse and keyboard"),
                                                            ("can_approve", "answer approvals"))
                                   if device.get(key)],
                        "may": [g.label for g in dp.GROUPS if allowed.get(g.key)],
                        "may_not": [g.label for g in dp.GROUPS if not allowed.get(g.key)]})
        for key, name in ((dp.DISCORD, "Discord"), (dp.UNPAIRED, "Devices that aren't paired")):
            if key == dp.DISCORD and any(d.get("kind") == "discord" for d in paired):
                continue
            allowed = dp.allowed_for(stored, key)
            out.append({"name": name, "kind": key, "last_seen": "", "remote": [], "for_a_while": timed(key),
                        "may": [g.label for g in dp.GROUPS if allowed.get(g.key)],
                        "may_not": [g.label for g in dp.GROUPS if not allowed.get(g.key)]})
        return out

    async def _agents(self, days: int) -> List[Dict[str, Any]]:
        hub = self._get("agent_orchestrator") or self._get("agents")
        if hub is None or not hasattr(hub, "roster"):
            return []
        from ..core.permissions import BY_KEY

        out = []
        for item in await hub.roster():
            if "allowed" not in item:
                continue                                  # the Guardian: it watches, it isn't granted things
            label = lambda keys: [BY_KEY[k].label if k in BY_KEY else k for k in keys]   # noqa: E731
            out.append({"name": item.get("label") or item.get("name") or item.get("key"), "may": label(item.get("allowed") or []),
                        "added": label(item.get("added") or []), "taken_away": label(item.get("taken_away") or []),
                        "tools": item.get("tool_count", 0)})
        return out

    async def _connections(self, days: int) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        db = self._get("db")
        for row in await db.fetch_all("SELECT key, account FROM integrations WHERE connected = 1 ORDER BY key"):
            if row["key"] in ("search",):
                continue                                  # nothing personal: a web search
            out.append({"name": CONNECTION_LABELS.get(row["key"], row["key"]), "detail": "connected"})
        integrations = self._get("integrations")
        github = integrations.get("github") if integrations is not None and hasattr(integrations, "get") else None
        source = github.token_source() if github is not None and hasattr(github, "token_source") else ""
        if source:
            out.append({"name": "GitHub token", "detail": "sealed on this PC" if source == "vault" else "from .env"})
        overnight = self._get("overnight")
        if overnight is not None and hasattr(overnight, "has_claude_token") and overnight.has_claude_token():
            out.append({"name": "Claude Code token (overnight work)", "detail": "sealed on this PC"})
        discord = self._get("discord")
        if discord is not None and hasattr(discord, "status"):
            status = await discord.status()
            if status.get("token_saved"):
                owners = len(status.get("owners") or [])
                out.append({"name": "Discord bot", "detail": f"{owners} account{'s' if owners != 1 else ''} "
                                                              "may give it orders"})
        extension = self._get("browser_extension")
        if extension is not None and hasattr(extension, "status"):
            for browser in extension.status().get("browsers") or []:
                out.append({"name": f"Browser extension ({browser.get('name') or 'Chrome'})",
                            "detail": "tabs, bookmarks, history and downloads"})
        return out

    async def _used(self, days: int) -> Dict[str, Any]:
        db = self._get("db")
        since = _since(days)
        sensitive = await db.fetch_all(
            "SELECT subject, COUNT(*) AS n, SUM(CASE WHEN result = 'ok' THEN 1 ELSE 0 END) AS worked"
            " FROM audit_log WHERE event = 'tool.sensitive' AND ts > ? GROUP BY subject ORDER BY n DESC LIMIT 25",
            (since,))
        answers = {r["status"]: int(r["n"]) for r in await db.fetch_all(
            "SELECT status, COUNT(*) AS n FROM confirmations WHERE ts > ? GROUP BY status", (since,))}
        guardian: Dict[str, int] = {}
        try:
            guardian = {r["kind"]: int(r["n"]) for r in await db.fetch_all(
                "SELECT kind, COUNT(*) AS n FROM security_events WHERE ts > ? GROUP BY kind", (since,))}
        except Exception:
            pass
        return {"sensitive": [{"tool": r["subject"], "times": int(r["n"]), "worked": int(r["worked"] or 0)}
                              for r in sensitive],
                "approved": answers.get("approved", 0), "refused": answers.get("rejected", 0),
                "unanswered": answers.get("expired", 0) + answers.get("cancelled", 0),
                "guardian": guardian}

    async def _changes(self, days: int) -> List[Dict[str, Any]]:
        db = self._get("db")
        rows = await db.fetch_all(
            "SELECT ts, event, subject, detail, result FROM audit_log WHERE ts > ? ORDER BY id DESC LIMIT 400",
            (_since(days),))
        out = []
        for row in rows:
            event = row["event"] or ""
            if not event.startswith(CHANGE_EVENTS):
                continue
            try:
                detail = json.loads(row["detail"] or "{}")
            except ValueError:
                detail = {}
            out.append({"ts": row["ts"], "event": event, "subject": row["subject"] or "",
                        "said": describe_change(event, row["subject"] or "", detail)})
            if len(out) >= 60:
                break
        return out


def _short(iso: str) -> str:
    return str(iso or "")[:16].replace("T", " ") + " UTC" if iso else ""


def describe_change(event: str, subject: str, detail: Dict[str, Any]) -> str:
    """One plain line for an audit entry about who may do what."""
    if event == "permission.changed":
        until = f" until {str(detail['until'])[:16].replace('T', ' ')} UTC" if detail.get("until") else ""
        return f"{subject} switched {'on' if detail.get('enabled') else 'off'}{until}"
    if event == "permission.expired":
        return f"{subject} went back {'on' if detail.get('back_to') else 'off'}: its time was up"
    if event == "permission.revoke_all":
        return "every capability switched off"
    if event in ("device.switches_changed", "device.permissions_changed"):
        changes = ", ".join(f"{k} {'on' if v else 'off'}" for k, v in detail.items() if isinstance(v, bool))
        timed = ", for a while" if detail.get("until") else ""
        return f"device switches changed ({changes or 'see the Devices screen'}{timed})"
    if event == "device.switch_expired":
        return (f"{subject}: {detail.get('switch', 'a switch')} went back "
                f"{'on' if detail.get('back_to') else 'off'}: its time was up")
    if event == "device.revoked" or event == "remote.device_disconnected":
        return f"a device was disconnected ({subject})" if subject else "a device was disconnected"
    if event == "remote.device_authorized":
        return "a device was paired"
    if event == "remote.all_disconnected":
        return "every device was disconnected"
    if event.startswith("agents.permission"):
        if event.endswith("_reset"):
            return f"the {subject} agent's permissions went back to its defaults"
        return (f"the {subject} agent {'may now' if detail.get('allowed') else 'may no longer'} use "
                f"{detail.get('permission', 'a permission')}")
    if event == "agents.grant_for_run":
        return f"an agent run was given {detail.get('permission', 'a permission')} for that one task"
    if event.startswith("retention."):
        return "record keeping changed"
    if event == "network.site_blocked":
        return f"{subject} blocked: JARVIS may not contact it"
    if event == "network.site_unblocked":
        return f"{subject} unblocked: JARVIS may contact it again"
    if event == "settings.changed":
        return f"setting changed: {subject}" if subject else "a setting changed"
    return event.replace(".", " ").replace("_", " ") + (f" ({subject})" if subject else "")


def text(report: Dict[str, Any]) -> str:
    """The report as Markdown."""
    lines = ["# Permission report", "",
             f"Made {report.get('made_at', '')[:16].replace('T', ' ')} UTC, covering the last "
             f"{report.get('days', DAYS)} days.", ""]
    caps = report.get("capabilities") or {}
    lines.append("## What JARVIS may do at all")
    if caps.get("error"):
        lines.append(caps["error"])
    elif caps.get("all_granted"):
        lines.append("Every capability is switched on (your choice). Approvals, the device switches and the "
                     "Security Guardian are what stand between a request and a risky action.")
    else:
        lines.append(f"{len(caps.get('on') or [])} capabilities on, {len(caps.get('off') or [])} off.")
        if caps.get("risky_on"):
            lines.append("High-risk ones on: " + ", ".join(caps["risky_on"]) + ".")
        for item in caps.get("for_a_while") or []:
            lines.append(f"- {item['label']}: {'on' if item['on'] else 'off'} until {_short(item['until'])}, "
                         "then back by itself.")
    if isinstance(caps, dict) and caps.get("blocked_sites"):
        lines.append("Sites JARVIS may not contact (you blocked them): " + ", ".join(caps["blocked_sites"]) + ".")
    lines.append("")

    lines.append("## Devices")
    devices = report.get("devices") or []
    if isinstance(devices, dict):
        lines.append(devices.get("error", ""))
    for d in devices:
        extra = f"; remote control: {', '.join(d['remote'])}" if d.get("remote") else ""
        lines.append(f"- **{d['name']}**: may {', '.join(x.lower() for x in d['may']) or 'only chat'}{extra}.")
        if d.get("may_not"):
            lines.append(f"  Not allowed: {', '.join(x.lower() for x in d['may_not'])}.")
        for label, until in (d.get("for_a_while") or {}).items():
            lines.append(f"  For a while: {label.lower()}, until {_short(until)}, then back by itself.")
    lines.append("")

    agents = report.get("agents") or []
    if agents and not isinstance(agents, dict):
        lines.append("## Agents")
        for a in agents:
            changed = ""
            if a.get("added"):
                changed += f" Added by you: {', '.join(a['added'])}."
            if a.get("taken_away"):
                changed += f" Taken away by you: {', '.join(a['taken_away'])}."
            lines.append(f"- **{a['name']}** ({a.get('tools', 0)} tools): {', '.join(a['may']) or 'nothing'}.{changed}")
        lines.append("")

    lines.append("## Connected")
    connections = report.get("connections") or []
    if isinstance(connections, dict):
        lines.append(connections.get("error", ""))
    elif not connections:
        lines.append("Nothing is connected.")
    for c in connections if isinstance(connections, list) else []:
        lines.append(f"- {c['name']}: {c['detail']}")
    lines.append("")

    used = report.get("used") or {}
    lines.append(f"## Used in the last {report.get('days', DAYS)} days")
    if used.get("error"):
        lines.append(used["error"])
    else:
        if used.get("sensitive"):
            lines.append("Risky actions: " + ", ".join(
                f"{u['tool']} ×{u['times']}" + ("" if u["worked"] == u["times"] else f" ({u['worked']} worked)")
                for u in used["sensitive"]) + ".")
        else:
            lines.append("No risky actions.")
        lines.append(f"Approvals: {used.get('approved', 0)} given, {used.get('refused', 0)} refused, "
                     f"{used.get('unanswered', 0)} not answered.")
        guardian = used.get("guardian") or {}
        if guardian:
            lines.append("Security Guardian: " + ", ".join(f"{n} {k}" for k, n in sorted(guardian.items())) + ".")
    lines.append("")

    lines.append("## Changes to who may do what")
    changes = report.get("changes") or []
    if isinstance(changes, dict):
        lines.append(changes.get("error", ""))
    elif not changes:
        lines.append("None.")
    for c in changes if isinstance(changes, list) else []:
        lines.append(f"- {c['ts'][:16].replace('T', ' ')}: {c['said']}")
    return "\n".join(lines).rstrip() + "\n"


def save(report: Dict[str, Any], where: Optional[Path] = None) -> Path:
    target = Path(where) if where else folder()
    target.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H%M")
    path = target / f"Permission report {stamp}.md"
    path.write_text(text(report), encoding="utf-8")
    return path
