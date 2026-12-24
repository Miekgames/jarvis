"""Stage 7, autonomous development: snapshots, going back, and fixing what fails.

The owner's choices (2026-12-05):
  * backups are local git snapshots, taken before and after each change and
    restorable by number, name or date ("go back to before the login fix",
    "undo what you did yesterday"); nothing leaves the PC, and the owner's own
    branches, staged files and history are never touched;
  * a failing build or test is fixed and retested up to three times, only a
    version that passes is kept, and then it's reported -- what was fixed, or
    what still fails;
  * going back always asks first, and what's there is snapshotted before it's
    replaced, so going back can itself be undone.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from ...core.util import truncate
from .registry import ToolRegistry, fail, ok

_FILLER = {"the", "my", "a", "an", "project", "app", "game", "site", "website", "folder", "one", "that",
           "this", "for", "of", "in", "on", "to", "its", "it's"}


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in _FILLER and len(w) > 1}


async def known_projects(ctx) -> List[Dict[str, str]]:
    """Every project folder JARVIS can name, newest first: what it built, its projects folder,
    and the code workspaces the owner registered."""
    from .project_tools import projects_overview

    seen: set = set()
    out: List[Dict[str, str]] = []

    def add(name: str, folder: Any) -> None:
        try:
            resolved = Path(str(folder)).resolve()
        except (OSError, RuntimeError):
            return
        key = str(resolved).lower()
        if key in seen or not resolved.is_dir():
            return
        seen.add(key)
        out.append({"name": name or resolved.name, "folder": str(resolved)})

    try:
        for project in await projects_overview(ctx):
            if project.get("folder") and project.get("exists"):
                add(project.get("what") or "", project["folder"])
    except Exception:
        pass
    settings = ctx.get("settings")
    root = Path(getattr(settings, "DATA_DIR", ".")) / "projects"
    if root.is_dir():
        folders = [d for d in root.iterdir() if d.is_dir()]
        for folder in sorted(folders, key=lambda d: d.stat().st_mtime, reverse=True):
            add(folder.name, folder)
    code = ctx.get("code")
    if code is not None:
        try:
            for workspace in await code.workspaces():
                add(workspace.get("name") or "", workspace.get("path") or "")
        except Exception:
            pass
    return out


def _is_path(name: str) -> bool:
    return "\\" in name or "/" in name or bool(re.match(r"^[a-zA-Z]:", name)) or name.startswith("~")


async def find_project(ctx, name: str) -> Tuple[Optional[Path], str]:
    """The project folder the owner means: (folder, "") or (None, why not)."""
    name = (name or "").strip().strip("\"'“”‘’")
    if name and _is_path(name):
        files = ctx.get("files")
        if files is not None and not files.is_allowed(name):
            return None, f"{name} is outside the folders I'm allowed to touch."
        path = Path(os.path.expandvars(name)).expanduser()
        return (path.resolve(), "") if path.is_dir() else (None, f"There's no folder at {name}.")
    projects = await known_projects(ctx)
    if not projects:
        return None, "I don't know of any projects yet. Tell me its folder."
    if not name or name.lower() in ("it", "that", "this", "the project", "the app", "last", "latest",
                                    "the last one", "my project"):
        return Path(projects[0]["folder"]), ""
    want = _words(name)
    scored = []
    for index, project in enumerate(projects):
        have = _words(project["name"]) | _words(Path(project["folder"]).name)
        hits = len(want & have)
        if hits:
            scored.append((hits, -index, project["folder"]))
    if not scored:
        known = ", ".join(Path(p["folder"]).name for p in projects[:8])
        return None, f"I couldn't find a project called “{name}”. The ones I know: {known}."
    scored.sort(reverse=True)
    return Path(scored[0][2]), ""


def _when(iso: str) -> str:
    try:
        moment = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    from ...core.util import clock as _clock, day_clock

    now = datetime.now(moment.tzinfo)
    clock = _clock(moment)
    if moment.date() == now.date():
        return f"today {clock}"
    if (now.date() - moment.date()).days == 1:
        return f"yesterday {clock}"
    return day_clock(moment)


def _line(snap: Dict[str, Any]) -> str:
    return f"#{snap['number']} {snap.get('label', '')} ({_when(snap.get('when', ''))})"


# What the owner says for these, recognised without the model. "Make my snake game an exe" was once taken
# for "build me a snake game" and started a whole new Claude Code project; these come first now.
_P = r"(?:the\s+project\s+|project\s+)?(?P<p>.+?)"
_SAID = [
    ("snapshot_project", re.compile(r"(?:take\s+|make\s+|save\s+)?(?:a\s+)?(?:snapshot|backup)\s+(?:of\s+)?" + _P
                                    + r"(?:\s+now)?", re.I)),
    ("snapshot_project", re.compile(r"back\s+up\s+" + _P + r"(?:\s+now)?", re.I)),
    ("project_snapshots", re.compile(r"(?:what|which)\s+(?:snapshots|backups)\s+(?:does|do)\s+" + _P + r"\s+have", re.I)),
    ("project_snapshots", re.compile(r"(?:list|show(?:\s+me)?)\s+(?:the\s+)?(?:snapshots|backups)\s+(?:of|for)\s+" + _P,
                                     re.I)),
    ("project_changes", re.compile(r"what(?:'s|’s|\s+has)\s+changed\s+in\s+" + _P + r"\s+since\s+(?P<since>.+)", re.I)),
    ("restore_project", re.compile(r"(?:restore|go\s+back\s+to|roll\s*back\s+to|revert\s+to)\s+(?:snapshot\s+)?"
                                   r"(?P<which>#?\d+|the\s+(?:last|previous|original|first)(?:\s+(?:one|snapshot|version))?"
                                   r"|before\s+.+?)(?:\s+(?:of|in|for|on)\s+" + _P + r")?", re.I)),
    ("fix_project", re.compile(r"(?:check|test)\s+" + _P + r"\s+and\s+fix\s+(?:it|them|what\s+fails)(?:\s+if\s+.+)?",
                               re.I)),
    ("fix_project", re.compile(r"(?:the\s+)?(?:tests?|build)\s+(?:is|are)\s+(?:failing|broken)\s+(?:in|on|for)\s+" + _P
                               + r"(?:,?\s+(?:please\s+)?fix\s+(?:it|them)(?:\s+please)?)?", re.I)),
    ("fix_project", re.compile(r"fix\s+(?:the\s+)?(?:failing\s+)?(?:tests?|build)\s+(?:in|of|for|on)\s+" + _P, re.I)),
    ("make_installable", re.compile(r"make\s+" + _P + r"\s+installable(?:\s+on\s+(?:my|a)\s+phone)?", re.I)),
    ("make_installable", re.compile(r"turn\s+" + _P + r"\s+into\s+a\s+(?:phone|home[\s-]?screen)\s+app", re.I)),
    ("build_iphone_app", re.compile(r"(?:make|turn|build)\s+" + _P + r"\s+(?:into\s+)?an?\s+(?:native\s+)?(?:iphone|ios)"
                                    r"\s+app", re.I)),
    ("build_iphone_app", re.compile(r"build\s+(?:the\s+|an?\s+)?ipa\s+(?:for|of)\s+" + _P, re.I)),
    ("package_desktop_app", re.compile(r"(?:make|turn)\s+" + _P + r"\s+(?:into\s+)?an?\s+(?:windows\s+)?(?:exe|executable"
                                       r"|windows\s+app|desktop\s+app)", re.I)),
    ("package_desktop_app", re.compile(r"package\s+" + _P + r"\s+(?:as|into)\s+an?\s+(?:windows\s+)?(?:exe|executable|app"
                                       r"|windows\s+app|desktop\s+app)(?:\s+for\s+windows)?", re.I)),
    ("deploy_site", re.compile(r"(?:put|get)\s+" + _P + r"\s+online", re.I)),
    ("deploy_site", re.compile(r"(?:deploy|publish)\s+" + _P + r"(?:\s+(?:to|on)\s+(?:github(?:\s+pages)?|the\s+web"
                               r"|the\s+internet|pages))?", re.I)),
]


def dev_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(tool, arguments) when the owner asks for one of these in words JARVIS knows."""
    said = " ".join((message or "").strip().split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|will\s+you\s+)+", "", said, flags=re.I)
    plain = said.rstrip("?.! ")
    for tool, pattern in _SAID:
        found = pattern.fullmatch(plain)
        if not found:
            continue
        parts = found.groupdict()
        project = (parts.get("p") or "").strip()
        project = re.sub(r"\s+(?:please|now)$", "", project, flags=re.I)
        arguments: Dict[str, Any] = {"project": project}
        if tool == "restore_project":
            arguments["which"] = parts.get("which") or ""
        if tool == "project_changes":
            arguments["since"] = parts.get("since") or ""
        return tool, arguments
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "snapshot_project",
        "Save a snapshot of a project's files now, to go back to later: 'snapshot my tip calculator', "
        "'save a backup of the game before I change it'. Kept on this PC in the project's own git "
        "(made for it if it has none); the owner's own branches and commits are never touched.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
            "label": {"type": "string", "description": "What this snapshot is, e.g. 'before the dark mode'"},
        }},
        permission="files.write",
        category="project snapshot backup save version checkpoint code app game",
        timeout=180.0,
    )
    async def snapshot_project(ctx, project: str = "", label: str = ""):
        snapshots = ctx.get("snapshots")
        if snapshots is None:
            return fail("Snapshots aren't available.")
        folder, why = await find_project(ctx, project)
        if folder is None:
            return fail(why)
        try:
            snap = await snapshots.take(folder, label or "snapshot asked for")
        except Exception as exc:
            return fail(f"I couldn't snapshot {folder.name}: {exc}")
        if not snap.get("changed"):
            return ok(snap, f"Nothing has changed in {folder.name} since snapshot {_line(snap)}, so that one "
                            "already holds it.")
        return ok(snap, f"📸 Saved snapshot #{snap['number']} of {folder.name} ({snap['files']} files): "
                        f"“{snap['label']}”. Say “go back to snapshot {snap['number']}” to return to it.")

    @registry.add(
        "project_snapshots",
        "List a project's snapshots (its local backups), newest first: 'what snapshots does the game "
        "have?', 'show me the backups of my site'.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
        }},
        permission="files.read",
        category="project snapshots backups versions history list code app game",
        timeout=60.0,
    )
    async def project_snapshots(ctx, project: str = ""):
        snapshots = ctx.get("snapshots")
        if snapshots is None:
            return fail("Snapshots aren't available.")
        folder, why = await find_project(ctx, project)
        if folder is None:
            return fail(why)
        listing = await snapshots.list(folder)
        if not listing:
            return ok({"folder": str(folder), "snapshots": []},
                      f"{folder.name} has no snapshots yet. Say “snapshot {folder.name}” to make one.")
        lines = [_line(s) for s in listing[:15]]
        more = f"\n…and {len(listing) - 15} older." if len(listing) > 15 else ""
        return ok({"folder": str(folder), "snapshots": listing},
                  f"Snapshots of {folder.name}, newest first:\n" + "\n".join(lines) + more)

    async def _restore_ready(ctx, arguments: Dict[str, Any]):
        from ...services.snapshots import pick

        snapshots = ctx.get("snapshots")
        if snapshots is None:
            return fail("Snapshots aren't available.")
        arguments = {k: v for k, v in dict(arguments).items() if not k.startswith("_")}
        folder, why = await find_project(ctx, str(arguments.get("project") or ""))
        if folder is None:
            return fail(why)
        listing = await snapshots.list(folder)
        if not listing:
            return fail(f"{folder.name} has no snapshots, so there's nothing to go back to.")
        which = str(arguments.get("which") or "")
        target = pick(listing, which)
        if target is None:
            return fail(f"{folder.name} has no snapshot matching “{which}”. The latest: "
                        + "; ".join(_line(s) for s in listing[:5]) + ".")
        arguments.update({"_folder": str(folder), "_number": target["number"], "_name": folder.name,
                          "_line": _line(target)})
        return arguments

    @registry.add(
        "restore_project",
        "Put a project back to one of its snapshots: 'go back to before the login fix', 'undo what you did "
        "to the game yesterday', 'restore snapshot 3'. Always asks first. What's there now is saved as a "
        "snapshot before anything changes, so this can be undone too.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
            "which": {"type": "string", "description": "The snapshot: a number, 'last', 'previous', 'the "
                                                       "original', a time ('yesterday', '2pm') or words from its label"},
        }},
        permission="files.write",
        risk=Risk.HIGH,
        prepare=_restore_ready,
        confirm_summary=lambda a: (f"Put {a.get('_name', 'the project')} back to snapshot {a.get('_line', '')}? "
                                   "Files changed since then go back to how they were and files made since are "
                                   "removed. What's there now is saved as a snapshot first, so this can be undone."),
        category="project restore undo revert go back snapshot backup rollback code app game",
        timeout=180.0,
    )
    async def restore_project(ctx, project: str = "", which: str = "", _folder: str = "", _number: int = 0,
                              _name: str = ""):
        snapshots = ctx.get("snapshots")
        if snapshots is None or not _folder:
            return fail("Snapshots aren't available.")
        try:
            done = await snapshots.restore(Path(_folder), str(_number))
        except Exception as exc:
            return fail(f"I couldn't put {_name} back: {exc}")
        target, before = done["restored"], done["saved_first"]
        if not done.get("verified"):
            return fail(f"I put {_name} back to snapshot #{target['number']}, but the files don't match it "
                        f"exactly afterwards. What was there before is snapshot #{before['number']}.", data=done)
        return ok(done, f"⏪ {_name} is back to snapshot {_line(target)}, checked file by file. What was there "
                        f"before is snapshot #{before['number']}: say “go back to snapshot {before['number']}” "
                        "to undo this.")

    @registry.add(
        "project_changes",
        "What changed in a project since a snapshot, or between two: 'what's changed in the game since "
        "this morning?', 'what's different between snapshot 2 and 4?'.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
            "since": {"type": "string", "description": "The earlier snapshot (number, time or label words)"},
            "until": {"type": "string", "description": "The later snapshot; empty for the files as they are now"},
        }},
        permission="files.read",
        category="project changes diff difference since snapshot what changed code app game",
        timeout=120.0,
    )
    async def project_changes(ctx, project: str = "", since: str = "", until: str = ""):
        snapshots = ctx.get("snapshots")
        if snapshots is None:
            return fail("Snapshots aren't available.")
        folder, why = await find_project(ctx, project)
        if folder is None:
            return fail(why)
        if not await snapshots.list(folder):
            return fail(f"{folder.name} has no snapshots to compare with.")
        try:
            stat = await snapshots.changes(folder, since or "last", until)
        except Exception as exc:
            return fail(str(exc))
        later = f"snapshot “{until}”" if until else "now"
        if not stat.strip():
            return ok({"folder": str(folder), "changes": ""}, f"Nothing in {folder.name} differs between "
                                                              f"“{since or 'the last snapshot'}” and {later}.")
        return ok({"folder": str(folder), "changes": stat},
                  f"Changes in {folder.name} from “{since or 'the last snapshot'}” to {later}:\n"
                  + truncate(stat, 3000))

    @registry.add(
        "fix_project",
        "Run a project's own tests (or build, or open its page in a browser) and, if they fail, fix it and "
        "retest, up to three tries, keeping only a version that passes; then report what was fixed or what "
        "still fails: 'the tests are failing in my game, fix them', 'check the tip calculator works'. Runs "
        "in the background; the report comes back to this chat.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
        }},
        permission="code.delegate",
        category="project fix tests failing build broken retest repair debug check works code app game",
        timeout=60.0,
    )
    async def fix_project(ctx, project: str = ""):
        engine = ctx.get("tasks")
        if engine is None or ctx.get("autofix") is None:
            return fail("Background tasks aren't available.")
        folder, why = await find_project(ctx, project)
        if folder is None:
            return fail(why)
        record = await engine.create(
            name=f"Check and fix: {folder.name}", task_type="project",
            params={"task": f"Check {folder.name} and fix what fails", "folder": str(folder), "mode": "fix",
                    "conversation_id": ctx.get("conversation_id")},
            priority="normal")
        return ok({"task_id": record["id"], "folder": str(folder)},
                  f"🔧 Checking {folder.name}: its tests (or build, or its page in a browser). If they fail I'll "
                  "fix and retest up to three times, keeping only a version that passes, and snapshot it first. "
                  "The report comes back here. Say “stop the project” to stop.")

    # ==================================================================
    # GitHub Pages
    # ==================================================================
    async def _deploy_ready(ctx, arguments: Dict[str, Any]):
        from ...services.pages import PagesError

        pages = ctx.get("pages")
        if pages is None:
            return fail("Publishing isn't available.")
        arguments = {k: v for k, v in dict(arguments).items() if not k.startswith("_")}
        folder, why = await find_project(ctx, str(arguments.get("project") or ""))
        if folder is None:
            return fail(why)
        try:
            plan = await pages.plan(folder, str(arguments.get("name") or ""))
        except PagesError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"I couldn't get {folder.name} ready to publish: {type(exc).__name__}: {exc}")
        if plan["secrets"]:
            return fail(f"I won't publish {folder.name}: these files contain what looks like a secret, and a "
                        "GitHub Pages site is public:\n" + "\n".join(f"• {s}" for s in plan["secrets"][:12])
                        + "\nTake them out (or move the values to .env) and ask again.", data=plan)
        arguments.update({"_plan": plan, "_name": folder.name})
        return arguments

    def _deploy_summary(a: Dict[str, Any]) -> str:
        plan = a.get("_plan") or {}
        where = (f"your repository {plan.get('repo')}, which it was published to before" if plan.get("update")
                 else f"a new PUBLIC repository, {plan.get('repo')}")
        built = f" It was built first ({plan['built']})." if plan.get("built") else ""
        warn = (" Its index.html links to paths starting with “/”, which may not load under the site's own "
                "folder on github.io." if plan.get("root_paths") else "")
        return (f"Publish {a.get('_name', 'the site')} to GitHub Pages? Its {plan.get('files', 0)} files go to "
                f"{where}, and the site will be at {plan.get('url')}: anyone can see the site and its files. "
                f"No secrets were found in them.{built}{warn}")

    @registry.add(
        "deploy_site",
        "Publish a website or web app to GitHub Pages -- the only place JARVIS deploys: 'put my tip "
        "calculator online', 'deploy the site'. Always asks first; won't publish if a secret is found in "
        "the files. Needs the owner's GitHub token (added at the PC in Integrations).",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
            "name": {"type": "string", "description": "The site's name in its address, if the owner gave one"},
        }},
        permission="github.write",
        risk=Risk.HIGH,
        prepare=_deploy_ready,
        confirm_summary=_deploy_summary,
        category="deploy publish website site online github pages host launch web app put online",
        timeout=900.0,
    )
    async def deploy_site(ctx, project: str = "", name: str = "", _plan: Optional[Dict[str, Any]] = None,
                          _name: str = ""):
        from ...services.pages import PagesError

        pages = ctx.get("pages")
        if pages is None or not _plan:
            return fail("Publishing isn't available.")
        try:
            done = await pages.deploy(Path(_plan["folder"]), _plan)
        except PagesError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"Publishing {_name} stopped part-way: {type(exc).__name__}: {exc}")
        _follow_live(ctx, done, _name)
        return ok(done, f"📤 Published {done['files']} files of {_name} to {done['repo_url']}. GitHub is "
                        f"building the page now; I'll say here once {done['url']} really serves it (usually a "
                        "minute or two). It isn't live until then.")


    # ==================================================================
    # installable: phone web app, Windows .exe
    # ==================================================================
    @registry.add(
        "make_installable",
        "Make a web app installable on a phone (a home-screen app that works offline): 'make the tip "
        "calculator installable', 'turn my site into a phone app'. Adds a manifest, icons and a service worker "
        "(keeping any it already has), snapshots the project first, then checks it in a real browser.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
        }},
        permission="files.write",
        category="project pwa installable phone app home screen offline manifest web app iphone android",
        timeout=600.0,
    )
    async def make_installable(ctx, project: str = ""):
        from ...services import packaging
        from ...services.pages import Pages, PagesError, site_root

        folder, why = await find_project(ctx, project)
        if folder is None:
            return fail(why)
        snapshots = ctx.get("snapshots")
        before = None
        if snapshots is not None:
            try:
                before = await snapshots.take(folder, "before: making it installable")
            except Exception:
                before = None
        try:
            done = packaging.make_installable(folder)
            if done["vite"]:
                await Pages()._build(folder)
            root = site_root(folder)
            checked = await packaging.check_installable(root) if root is not None else \
                {"installable": False, "problems": ["there's no built page to check"]}
        except (packaging.PackagingError, PagesError) as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"I couldn't finish making {folder.name} installable: {type(exc).__name__}: {exc}")
        undo = f" Snapshot #{before['number']} holds it as it was." if before else ""
        added = ", ".join(done["added"]) or "nothing new (it already had what it needs)"
        if not checked["installable"]:
            return fail(f"I added {added} to {folder.name}, but the browser check found problems: "
                        + "; ".join(checked["problems"]) + "." + undo, data={**done, "check": checked})
        return ok({**done, "check": checked},
                  f"📱 {folder.name} is installable. Added: {added}. Checked in a browser: the service worker "
                  "runs, the manifest and icons load, and it opens with the network off." + undo
                  + " A phone only installs it from an https address, so put it online first (“deploy it”), "
                  "then on an iPhone open it in Safari → Share → Add to Home Screen.")

    @registry.add(
        "package_desktop_app",
        "Package a project as a Windows app (.exe): 'make my game an exe', 'package the tip calculator for "
        "Windows'. Python apps with PyInstaller; web apps in their own Edge window. The .exe goes in the "
        "project's release folder and is started once to check it runs. Runs in the background; the report "
        "comes back here.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
        }},
        permission="dev.execute",
        category="project package exe windows desktop app executable installer pyinstaller build release",
        timeout=60.0,
    )
    async def package_desktop_app(ctx, project: str = ""):
        engine = ctx.get("tasks")
        if engine is None:
            return fail("Background tasks aren't available.")
        folder, why = await find_project(ctx, project)
        if folder is None:
            return fail(why)
        record = await engine.create(
            name=f"Windows app: {folder.name}", task_type="project",
            params={"task": f"Package {folder.name} as a Windows app", "folder": str(folder), "mode": "package",
                    "conversation_id": ctx.get("conversation_id")},
            priority="normal")
        return ok({"task_id": record["id"], "folder": str(folder)},
                  f"🖥️ Packaging {folder.name} as a Windows .exe. It takes a minute or two; then I start it once "
                  "to check it really runs, and the report comes back here.")


    # ==================================================================
    # native iPhone app (.ipa) on GitHub's Macs
    # ==================================================================
    async def _iphone_ready(ctx, arguments: Dict[str, Any]):
        from ...services.pages import PagesError

        builder = ctx.get("ios_build")
        if builder is None:
            return fail("iPhone builds aren't available.")
        arguments = {k: v for k, v in dict(arguments).items() if not k.startswith("_")}
        folder, why = await find_project(ctx, str(arguments.get("project") or ""))
        if folder is None:
            return fail(why)
        try:
            plan = await builder.plan(folder, str(arguments.get("name") or ""))
        except PagesError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"I couldn't get {folder.name} ready to build: {type(exc).__name__}: {exc}")
        if plan["secrets"]:
            return fail(f"I won't build {folder.name} for iPhone: these files contain what looks like a secret, "
                        "and the build happens in a public repository:\n"
                        + "\n".join(f"• {s}" for s in plan["secrets"][:12]), data=plan)
        arguments.update({"_plan": plan, "_name": folder.name})
        return arguments

    def _iphone_summary(a: Dict[str, Any]) -> str:
        plan = a.get("_plan") or {}
        where = (f"your repository {plan.get('repo')}, where it was built before" if plan.get("update")
                 else f"a new PUBLIC repository, {plan.get('repo')}")
        return (f"Build {plan.get('name', a.get('_name', 'the app'))} as an iPhone app? Its {plan.get('files', 0)} "
                f"web files and a small iPhone wrapper go to {where}; anyone can see them. GitHub's Mac builds it "
                "(about 5 to 10 minutes) and posts the unsigned .ipa there, for Sideloadly or AltStore. No secrets "
                "were found in the files.")

    @registry.add(
        "build_iphone_app",
        "Build a web app or game as a native iPhone app (.ipa) on GitHub's Mac computers, to install with "
        "Sideloadly or AltStore: 'make my snake game an iPhone app', 'build the ipa for the tip calculator'. "
        "Always asks first; refuses if a secret is in the files. Needs the owner's GitHub token (added at the "
        "PC in Integrations, with the workflow scope). The result comes back here when GitHub has built it.",
        {"type": "object", "properties": {
            "project": {"type": "string", "description": "The project's name or folder; empty for the latest"},
            "name": {"type": "string", "description": "A name for its repository, if the owner gave one"},
        }},
        permission="github.write",
        risk=Risk.HIGH,
        prepare=_iphone_ready,
        confirm_summary=_iphone_summary,
        category="iphone ios ipa native app sideload altstore sideloadly apple phone app build",
        timeout=600.0,
    )
    async def build_iphone_app(ctx, project: str = "", name: str = "", _plan: Optional[Dict[str, Any]] = None,
                               _name: str = ""):
        from ...services.pages import PagesError

        builder = ctx.get("ios_build")
        if builder is None or not _plan:
            return fail("iPhone builds aren't available.")
        try:
            started = await builder.start(_plan)
        except PagesError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"Starting the iPhone build stopped part-way: {type(exc).__name__}: {exc}")
        _follow_build(ctx, started, _plan.get("name") or _name)
        return ok(started, f"📲 GitHub is building {_plan.get('name') or _name} for iPhone now: {started['actions_url']}. "
                           "It usually takes 5 to 10 minutes; I'll say here when the .ipa is ready, or why not.")


_WATCHING: set = set()


def _announce(name: str, text: str, ok: bool) -> None:
    """A deploy's outcome, for reaching the owner wherever they are (reach_out texts it)."""
    try:
        from ...core.events import bus

        bus.publish("deploy.result", {"name": name, "text": text, "ok": ok}, source="deploy")
    except Exception:
        pass


def _post(ctx, title: str, text: str):
    orchestrator, conversation = ctx.get("orchestrator"), ctx.get("conversation_id")
    notifications = ctx.get("notifications")

    async def send() -> None:
        try:
            if conversation and orchestrator is not None and hasattr(orchestrator, "say_later"):
                await orchestrator.say_later(conversation, text, source="deploy")
            elif notifications is not None:
                await notifications.create(title=title, body=text, priority="normal", source="deploy")
        except Exception:
            pass

    return send()


def _follow_build(ctx, started: Dict[str, Any], name: str) -> None:
    """Say when GitHub's build is done: the .ipa's link, or where it failed."""
    import asyncio

    builder = ctx.get("ios_build")

    async def watch() -> None:
        try:
            seen = await builder.wait(started["repo"], started["commit"])
        except Exception as exc:
            seen = {"done": False, "why": f"I lost track of it ({type(exc).__name__})",
                    "run_url": started.get("actions_url", "")}
        if seen["done"]:
            text = (f"📲 {name} for iPhone is built: {seen['ipa']} ({seen['size_mb']} MB) at {seen['release_url']}. "
                    "Download it on the PC and install it with Sideloadly (or open the link in AltStore). It's "
                    "unsigned, so they sign it with your Apple ID; I can't check it installs, only that GitHub built it.")
        else:
            text = (f"⚠️ The iPhone build of {name} didn't finish: {seen['why']}. "
                    + (f"GitHub's log: {seen['run_url']}" if seen.get("run_url") else ""))
        _announce(f"iPhone app: {name}", text, bool(seen["done"]))
        await _post(ctx, f"iPhone app: {name}", text)

    task = asyncio.ensure_future(watch())
    _WATCHING.add(task)
    task.add_done_callback(_WATCHING.discard)


def _follow_live(ctx, done: Dict[str, Any], name: str) -> None:
    """Say when the site is really live -- or that it isn't, after six minutes."""
    import asyncio

    pages, orchestrator = ctx.get("pages"), ctx.get("orchestrator")
    conversation, notifications = ctx.get("conversation_id"), ctx.get("notifications")

    async def watch() -> None:
        seen = await pages.wait_live(done["url"], done["index_sha"])
        if seen["live"]:
            text = f"🌐 {name} is live: {done['url']} (checked: it serves the site I published)."
        else:
            text = (f"⚠️ {name} was published to {done['repo_url']}, but {done['url']} still isn't serving it "
                    f"after {seen['seconds'] // 60} minutes (last answer: {seen.get('last') or 'none'}). "
                    "GitHub Pages is sometimes slow; ask me to check again later.")
        _announce(f"Site: {name}", text, bool(seen["live"]))
        try:
            if conversation and orchestrator is not None and hasattr(orchestrator, "say_later"):
                await orchestrator.say_later(conversation, text, source="deploy")
            elif notifications is not None:
                await notifications.create(title=f"Site: {name}", body=text, priority="normal", source="deploy")
        except Exception:
            pass

    task = asyncio.ensure_future(watch())
    _WATCHING.add(task)
    task.add_done_callback(_WATCHING.discard)
