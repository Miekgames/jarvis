"""
Capability permissions.

Every tool declares the permission it needs, and the gate is checked before
the tool runs.

**These are all granted.** The owner asked for every capability on and for
the switches to go, so `allowed()` returns True and the per-permission
toggles are no longer in the interface. The registry below stays, because it
is still what tells the rest of the system how dangerous each capability is
-- `risk_of()` drives the confirmation tier, and removing the definitions
would quietly downgrade every risky action to medium.

What that means for safety, stated plainly rather than left implied: the
first of the three layers is gone. Confirmations and the audit log remain,
and unattended work has its own hold queue in `backend.autonomy.guard`,
which is now the principal safeguard rather than a backstop. The riskiest
consequence is `shell.execute`, described below as "developer mode only" and
now always available.

`revoke_all()` is kept and still works. It is the one route back if this
turns out to have been the wrong call.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from .util import now_iso

logger = logging.getLogger("jarvis.permissions")


# When True every capability is granted regardless of the switches below.
# Off in this edition: each capability has its own switch in Settings, the
# defaults are the conservative ones in REGISTRY, and setup offers presets.
ALL_GRANTED = False


class Risk:
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class PermissionDef(NamedTuple):
    key: str
    label: str
    description: str
    risk: str
    default: bool


REGISTRY: List[PermissionDef] = [
    # -- filesystem ----------------------------------------------------------
    PermissionDef("files.read", "Read files", "Search, preview and read files inside the allowed roots.", Risk.LOW, True),
    PermissionDef("files.write", "Write files", "Create, rename, move and copy files.", Risk.MEDIUM, True),
    PermissionDef("files.delete", "Delete files", "Send files to a recoverable trash folder.", Risk.HIGH, False),

    # -- applications & processes -------------------------------------------
    PermissionDef("apps.launch", "Launch applications", "Open installed applications.", Risk.LOW, True),
    PermissionDef("apps.close", "Close applications", "Terminate a running application.", Risk.MEDIUM, False),
    PermissionDef("apps.read", "Read other apps' windows",
                  "See the buttons, fields and text in the windows of other apps you have open, "
                  "through Windows UI Automation. Password fields are never read.", Risk.MEDIUM, False),
    PermissionDef("remote.view", "See the screen remotely",
                  "Take screenshots of your desktop for a task you asked for, and show them on your authorized "
                  "phone or Discord. They stay on this PC otherwise.", Risk.MEDIUM, False),
    PermissionDef("remote.control", "Use your real mouse and keyboard",
                  "Click, type, scroll and switch windows on your desktop for a task you started, with a banner "
                  "showing and Ctrl+Alt+End to stop it. Moving the mouse yourself pauses it.", Risk.HIGH, False),
    PermissionDef("apps.control", "Use other apps for you",
                  "Click buttons, type into fields, press keys and copy between apps. Anything that "
                  "sends, deletes, buys or confirms asks you first, and passwords are never typed.",
                  Risk.HIGH, False),
    PermissionDef("screen.watch", "Watch the screen",
                  "While switched on by you, note what changes on screen (window text, and now and "
                  "then a local picture description) so JARVIS can tell you what just happened. "
                  "Kept on this PC for two hours.", Risk.HIGH, False),
    PermissionDef("browser.own", "JARVIS's own browser",
                  "Browse in a separate browser with its own profile (not your Chrome): open pages, "
                  "read them, click and fill in forms with your saved details. Submitting anything asks you "
                  "first; passwords, card numbers and ID numbers are never filled.", Risk.HIGH, False),
    PermissionDef("browser.extension", "Browser extension (Chrome, Edge)",
                  "Read your current tab, selected text, open tabs, bookmarks, history and downloads, open "
                  "tabs and add bookmarks, through the JARVIS extension you install and pair. Deleting a "
                  "bookmark asks first.", Risk.HIGH, False),
    PermissionDef("api.hub", "Your own APIs",
                  "Call web services you add in the API hub, with keys sealed on this PC. Anything "
                  "but reading asks you first.", Risk.HIGH, False),

    # -- system --------------------------------------------------------------
    PermissionDef("system.info", "Read system state", "CPU, memory, disk, network, battery and process list.", Risk.LOW, True),
    PermissionDef("system.control", "Control the machine", "Volume, brightness and media keys.", Risk.MEDIUM, True),
    PermissionDef("system.screenshot", "Take screenshots", "Capture the screen to the local data folder.", Risk.MEDIUM, False),
    # 2.2: camera mode -- a live view the AI looks at every few seconds while the mode is on. Off until chosen.
    PermissionDef("camera.view", "Camera mode", "Use the camera while camera mode or the virtual desk is on; "
                  "frames are looked at and never saved.", Risk.MEDIUM, False),
    PermissionDef("system.power", "Power control", "Lock, sleep, restart or shut down the computer.", Risk.CRITICAL, False),
    PermissionDef("shell.execute", "Run shell commands", "Execute arbitrary commands. Developer mode only.", Risk.CRITICAL, False),
    PermissionDef("code.self_modify", "Edit its own code",
                  "Let JARVIS read and rewrite its own source using a dedicated code model. "
                  "Every change is diffed, syntax-checked, confirmed and backed up first.",
                  Risk.CRITICAL, False),
    PermissionDef("code.delegate", "Hand coding projects to Claude Code",
                  "Big jobs (\"build me an app\") go to Claude Code, which edits files and runs "
                  "development commands in the project's own folder, unattended. Pushing code "
                  "anywhere is never allowed.",
                  Risk.HIGH, False),

    # -- web -----------------------------------------------------------------
    PermissionDef("web.search", "Search the web", "Run web searches and read result snippets.", Risk.LOW, True),
    PermissionDef("web.fetch", "Open web pages", "Fetch and extract the text of a page.", Risk.LOW, True),

    # -- personal data -------------------------------------------------------
    PermissionDef("calendar.read", "Read calendar", "See events, meetings and availability.", Risk.LOW, True),
    PermissionDef("calendar.write", "Modify calendar", "Create, edit and cancel events.", Risk.MEDIUM, False),
    PermissionDef("email.read", "Read email", "Read, search and summarise messages.", Risk.MEDIUM, False),
    PermissionDef("email.send", "Send email", "Send messages on your behalf.", Risk.HIGH, False),
    PermissionDef("contacts.read", "Read contacts", "Look up people and their details.", Risk.LOW, True),
    PermissionDef("contacts.write", "Modify contacts", "Add and edit contact records.", Risk.MEDIUM, True),

    # -- communications ------------------------------------------------------
    PermissionDef("meetings.join", "Join meetings", "Open or join a meeting on your behalf.", Risk.HIGH, False),
    PermissionDef("discord.chat", "Chat through Discord",
                  "Answer you on Discord through your own bot. Only accounts you pair can use it.",
                  Risk.HIGH, False),
    PermissionDef("phone.send", "Calls and texts",
                  "Phone and text people through your own phone provider (Settings, Calls and texts). Each call "
                  "and text asks you first; JARVIS says it's an AI. Off until you add your own key.",
                  Risk.HIGH, False),

    # -- home ----------------------------------------------------------------
    PermissionDef("smarthome.control", "Control smart home", "Lights, plugs, thermostats and scenes.", Risk.HIGH, False),
    PermissionDef("smarthome.security", "Locks and cameras", "Doors, locks and camera feeds.", Risk.CRITICAL, False),

    # -- assistant internals -------------------------------------------------
    PermissionDef("tasks.create", "Create background tasks", "Queue long-running work.", Risk.LOW, True),
    PermissionDef("automation.manage", "Manage automations", "Create, edit and run automations.", Risk.MEDIUM, True),
    PermissionDef("plugins.manage", "Manage plugins",
                  "Turn plugins on and start new ones. A plugin is a program on this PC; each is off until you look "
                  "at it.", Risk.HIGH, True),
    PermissionDef("online.link", "Public link",
                  "Put JARVIS online: a public https address (Tailscale Funnel) that leads to the connector door, "
                  "and only that -- never the rest of JARVIS. Asks first every time; off by default.",
                  Risk.HIGH, False),
    PermissionDef("shopping.alone", "Order on its own",
                  "Order from your trusted shops without asking, inside your limits (Settings, Ordering): only on your "
                  "limited card, under your spending caps, and every order waits out an undo window first. Off by "
                  "default; anything outside the limits still asks.", Risk.HIGH, False),
    PermissionDef("connector.use", "AI app connector",
                  "Let AI apps you connect (like Claude) talk to JARVIS through the connector door, with the limits of "
                  "a device away from the PC. Each one needs your yes on your screen; off by default.",
                  Risk.HIGH, False),
    PermissionDef("memory.write", "Write to memory", "Remember preferences and facts about you.", Risk.LOW, True),
    PermissionDef("notifications.read", "Read desktop notifications",
                  "Read the notifications Windows itself receives -- messages, "
                  "reminders, alerts from other applications. Their text is held "
                  "in memory only: never written to disk, never logged. Off by "
                  "default.",
                  Risk.HIGH, False),
    PermissionDef("media.control", "Control media", "Play, pause and skip playback.", Risk.LOW, True),
    PermissionDef("dev.workspace", "Read your code",
                  "Index and read authorised project folders: symbols, imports, git status.",
                  Risk.LOW, True),
    PermissionDef("dev.execute", "Run builds and tests",
                  "Execute the project's own test and build scripts. These run arbitrary "
                  "code defined in the project.", Risk.HIGH, False),
    PermissionDef("dev.git_write", "Write to git",
                  "Stage and commit changes in an authorised repository.", Risk.HIGH, False),
    PermissionDef("github.read", "Read GitHub", "Browse repositories, issues and pull requests.", Risk.LOW, True),
    PermissionDef("github.write", "Write to GitHub", "Create issues, comments, branches and repositories; "
                  "publish sites to GitHub Pages (each one asks first).", Risk.HIGH, False),
]

BY_KEY: Dict[str, PermissionDef] = {p.key: p for p in REGISTRY}


class PermissionDenied(Exception):
    def __init__(self, key: str):
        self.key = key
        definition = BY_KEY.get(key)
        label = definition.label if definition else key
        super().__init__(
            f"Permission '{label}' ({key}) is disabled. Enable it in Settings -> Permissions "
            f"if you want me to do this."
        )


LONGEST_MINUTES = 7 * 24 * 60


def _when(text: Any) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


class PermissionService:
    """The capability switches. A change can be for a while ("allow web search for an hour"):
    from the time it runs out the switch reads as it was before, straight away; expire_due()
    then writes that back and records it."""

    def __init__(self, db, audit=None):
        self.db = db
        self.audit = audit
        self._cache: Dict[str, bool] = {}
        self._until: Dict[str, Tuple[datetime, bool]] = {}

    async def bootstrap(self) -> None:
        """Insert any permission introduced since the last run, without
        clobbering choices the user has already made."""
        existing = {r["key"] for r in await self.db.fetch_all("SELECT key FROM permissions")}
        rows = [
            (p.key, 1 if p.default else 0, p.label, p.description, p.risk, now_iso())
            for p in REGISTRY
            if p.key not in existing
        ]
        if rows:
            await self.db.execute_many(
                "INSERT INTO permissions (key, enabled, label, description, risk, updated_at)"
                " VALUES (?,?,?,?,?,?)",
                rows,
            )
            logger.info("registered %s new permissions", len(rows))
        # Refresh labels/descriptions so wording changes ship without a migration.
        await self.db.execute_many(
            "UPDATE permissions SET label = ?, description = ?, risk = ? WHERE key = ?",
            [(p.label, p.description, p.risk, p.key) for p in REGISTRY],
        )
        await self.refresh()

    async def refresh(self) -> None:
        rows = await self.db.fetch_all("SELECT key, enabled, expires_at, then_enabled FROM permissions")
        self._cache = {r["key"]: bool(r["enabled"]) for r in rows}
        self._until = {}
        for r in rows:
            if r["expires_at"]:
                # an unreadable time counts as run out: the safe side
                self._until[r["key"]] = (_when(r["expires_at"]) or datetime.min.replace(tzinfo=timezone.utc),
                                         bool(r["then_enabled"]))

    def _effective(self, key: str, now: Optional[datetime] = None) -> bool:
        temporary = self._until.get(key)
        if temporary is not None and temporary[0] <= (now or datetime.now(timezone.utc)):
            return temporary[1]
        return self._cache.get(key, False)

    def until(self, key: str) -> str:
        """When a change made for a while runs out ('' for a lasting one, or one already run out)."""
        temporary = self._until.get(key)
        if temporary is None or temporary[0] <= datetime.now(timezone.utc):
            return ""
        return temporary[0].isoformat()

    # ------------------------------------------------------------------
    def allowed(self, key: str) -> bool:
        """Whether a capability may be used.

        Always True while ALL_GRANTED stands. The cache is still maintained
        and `revoke_all()` still writes to it, so flipping this constant
        back restores the original behaviour without any other change.
        """
        if not key:
            return True
        if ALL_GRANTED:
            return True
        return self._effective(key)

    def require(self, key: str) -> None:
        if not self.allowed(key):
            raise PermissionDenied(key)

    def risk_of(self, key: str) -> str:
        definition = BY_KEY.get(key)
        return definition.risk if definition else Risk.MEDIUM

    # ------------------------------------------------------------------
    async def set(self, key: str, enabled: bool, actor: str = "user",
                  minutes: Optional[int] = None) -> Dict[str, Any]:
        """Switch one capability. With `minutes` the change lasts that long, then the switch goes
        back to what it was; without, it stays (and any time limit on it is dropped)."""
        if key not in BY_KEY:
            raise KeyError(f"unknown permission '{key}'")
        if minutes is not None and not 1 <= int(minutes) <= LONGEST_MINUTES:
            raise ValueError("A change for a while can last from a minute to a week.")
        now = datetime.now(timezone.utc)
        before = self._effective(key, now)
        expires, then = "", 0
        if minutes is not None and bool(enabled) != before:
            expires, then = (now + timedelta(minutes=int(minutes))).isoformat(), 1 if before else 0
        await self.db.execute(
            "UPDATE permissions SET enabled = ?, updated_at = ?, expires_at = ?, then_enabled = ? WHERE key = ?",
            (1 if enabled else 0, now_iso(), expires, then, key),
        )
        self._cache[key] = bool(enabled)
        if expires:
            self._until[key] = (_when(expires), bool(then))
        else:
            self._until.pop(key, None)
        if self.audit:
            detail: Dict[str, Any] = {"enabled": enabled, "actor": actor, "risk": self.risk_of(key)}
            if expires:
                detail["until"] = expires
            await self.audit.record("permission.changed", subject=key, detail=detail)
        logger.info("permission %s -> %s%s", key, "enabled" if enabled else "disabled",
                    f" until {expires}" if expires else "")
        return await self.get(key)

    async def expire_due(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Changes made for a while that have run out, written back to what they were."""
        now = now or datetime.now(timezone.utc)
        out = []
        for key, (until, then) in list(self._until.items()):
            if until > now:
                continue
            await self.db.execute(
                "UPDATE permissions SET enabled = ?, updated_at = ?, expires_at = '', then_enabled = 0 "
                "WHERE key = ?", (1 if then else 0, now_iso(), key))
            self._cache[key] = then
            self._until.pop(key, None)
            if self.audit:
                await self.audit.record("permission.expired", subject=key, detail={"back_to": then})
            definition = BY_KEY.get(key)
            out.append({"key": key, "label": definition.label if definition else key, "enabled": then})
        return out

    async def set_many(self, values: Dict[str, bool], actor: str = "user") -> List[Dict[str, Any]]:
        out = []
        for key, enabled in values.items():
            if key in BY_KEY:
                out.append(await self.set(key, bool(enabled), actor))
        return out

    async def revoke_all(self, actor: str = "user") -> int:
        await self.db.execute("UPDATE permissions SET enabled = 0, updated_at = ?, expires_at = '', then_enabled = 0",
                              (now_iso(),))
        await self.refresh()
        if self.audit:
            await self.audit.record("permission.revoke_all", subject="*", detail={"actor": actor})
        return len(REGISTRY)

    async def get(self, key: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM permissions WHERE key = ?", (key,))
        if not row:
            return {}
        item = dict(row)
        item["enabled"] = self._effective(key)
        item["expires_at"] = self.until(key)
        return item

    async def list(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM permissions ORDER BY key")
        out = []
        for row in rows:
            item = dict(row)
            item["enabled"] = self._effective(item["key"])
            item["expires_at"] = self.until(item["key"])
            item["group"] = item["key"].split(".")[0]
            out.append(item)
        return out
