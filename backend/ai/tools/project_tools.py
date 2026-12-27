"""Projects: the big jobs that go to Claude Code.

"Build me a habit tracker app", "make me a Discord bot that rolls dice",
"while I'm away for two hours, build me a budgeting website", "work on my
snake game for an hour". Questions -- including questions about code -- stay
with the local model; only asking for something to be *made* starts a project.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ...core.util import truncate
from .registry import ToolRegistry, fail, ok

_THINGS = (r"apps?|applications?|web\s*sites?|sites?|web\s*apps?|games?|programs?|scripts?|tools?|"
           r"bots?|apis?|extensions?|plug-?ins?|dashboards?|trackers?|projects?|pages?|landing\s+pages?|"
           r"servers?|clis?|backends?|frontends?|services?|calculators?|utilit(?:y|ies)|widgets?|"
           r"portfolios?|blogs?|stores?|plugins?|simulations?|simulators?|sims?|animations?|"
           r"visuali[sz]ations?|visuali[sz]ers?|demos?|prototypes?|emulators?")
_BUILD = re.compile(
    r"(?:build|make|create|code|write|develop|program|design|put\s+together)\s+(?:me\s+|us\s+)?"
    r"(?:a\s+|an\s+|the\s+|my\s+|some\s+)?(?:new\s+)?(?:[\w'.+#-]+\s+){0,6}?(?:" + _THINGS + r")\b.*",
    re.I | re.S)
_AWAY = re.compile(r"(?:while|when)\s+i'?m\s+(?:away|out|gone|asleep)|i'?m\s+(?:going\s+out|heading\s+out|"
                   r"off\s+to\s+bed)", re.I)
_WORK_ON = re.compile(r"(?:work|keep\s+working)\s+on\s+(?P<what>.+?)\s+for\s+(?:about\s+|around\s+)?"
                      r"(?:\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|eight|ten|twelve|half\s+an)\s*"
                      r"(?:hours?|hrs?|minutes?|mins?)\b.*", re.I | re.S)
_START = re.compile(r"(?:start|begin|new)\s+(?:a\s+)?(?:new\s+)?(?:coding\s+)?project\s*[:,-]?\s+(?P<what>.{6,})",
                    re.I | re.S)
_FOLDER = re.compile(r"[A-Za-z]:\\[^\s\"'<>|?*]+")


_SEND_TO_DISCORD = re.compile(r"\b(?:send|share|dm)\b[^.]*?\bdiscord\b", re.I)

# "How are the apps we're making doing?", "give me a report on the apps".
_STATUS = re.compile(
    r"(?:how\s+(?:are|is)\s+(?:the|my|our)\s+(?:apps?|projects?|builds?)(?:\s+(?:that\s+)?(?:we'?re|you'?re|we\s+are|you\s+are)\s+"
    r"(?:making|building|working\s+on|coding))?\s+(?:doing|going|coming\s+(?:along|on))"
    r"|(?:(?:you\s+)?give\s+me\s+|can\s+i\s+(?:get|have)\s+)?(?:an?\s+|the\s+)?(?:report|update|status|rundown|summary)\s+(?:on|of|about|for)\s+"
    r"(?:the\s+|my\s+|our\s+|all\s+(?:the\s+|my\s+)?)?(?:other\s+)?(?:apps?|projects?|builds?)(?:\s+.*)?"
    r"|what\s+(?:apps?|projects?)\s+(?:are\s+you|is\s+(?:it|claude(?:\s+code)?|the\s+local\s+coder))\s+(?:making|building|working\s+on)"
    r"|what\s+(?:apps?|projects?)\s+(?:have\s+you\s+(?:made|built)|do\s+(?:i|we)\s+have)"
    r"|(?:list|show)\s+(?:me\s+)?(?:my|the|all)\s+(?:apps?|projects?)(?:\s+you(?:'ve)?\s+(?:made|built))?)", re.I)
# "Stop the local coder", "stop building the fonts app", "cancel the app build".
_STOP = re.compile(r"(?:stop|cancel|kill|end|halt)\s+(?:the\s+)?(?:local\s+coder|claude(?:\s+code)?|coder|builder|"
                   r"(?:app|project|coding)\s+build|building|making|coding|the\s+build)\b.*", re.I)
# 3.0: naming the local coder ("have the local coder build X", "make X with the local coder") gives it the job
# straight away; otherwise Claude Code builds and the local coder steps in only if it can't.
_LOCAL_CODER = re.compile(r"\blocal\s+coder\b", re.I)
_WITH_LOCAL = re.compile(r",?\s*(?:with|using|on|by|via)\s+(?:the\s+)?local\s+coder\b", re.I)
# "Give it the task of making a 2027 planner", "have the local coder build X", "get Claude to make X".
_GIVE = re.compile(r"(?:give\s+(?:it|him|them|the\s+local\s+coder|claude(?:\s+code)?)\s+(?:the\s+)?(?:task|job)\s+of\s+|"
                   r"(?:have|get|tell|ask)\s+(?:it|the\s+local\s+coder|claude(?:\s+code)?)\s+(?:to\s+)?)"
                   r"(?P<verb>making|building|creating|coding|make|build|create|code)\s+(?P<what>.+)", re.I)


# 3.0: adding to a build while it's being built ("make it so i can like add things while it is working like how
# i do with you"): "add rain to the game", "for the project, make the car blue", "tell Claude to also add a
# night mode", "add to the build: lap times".
_THING = r"(?:project|build|game|app|sim(?:ulator|ulation)?|website|site)"
_ADD = [
    re.compile(rf"add\s+(?P<what>.+?)\s+to\s+(?:the|my|this|that)\s+(?:[\w-]+\s+){{0,3}}?{_THING}(?:\s+(?:you'?re|we'?re|"
               rf"claude'?s|it'?s)\s+(?:building|making))?", re.I),
    re.compile(rf"add\s+to\s+(?:the|my|this)\s+{_THING}\s*[,:-]?\s+(?P<what>.+)", re.I),
    re.compile(rf"(?:for|in)\s+(?:the|my|this)\s+(?:[\w-]+\s+){{0,2}}?{_THING}\s+(?:you'?re|we'?re)\s+(?:building|making)"
               rf"\s*[,:-]?\s+(?P<what>.+)", re.I),
    # "tell Claude to also add a night mode", "have the coder make the car blue" (a new app is start_project)
    re.compile(r"(?:tell|ask|have)\s+(?:the\s+)?(?:local\s+coder|coder|claude(?:\s+code)?)\s+(?:to\s+)?(?:also\s+)?"
               r"(?P<what>(?:also\s+)?(?:add|put|include|give|change|fix|make\s+(?:the|it|its|them|their))\b.+)", re.I),
]


def added_said(said: str) -> Optional[str]:
    """What the owner is adding to the build in progress, when that's what they're saying."""
    plain = " ".join((said or "").split()).rstrip("?.! ")
    for pattern in _ADD:
        m = pattern.fullmatch(plain)
        if m:
            # "add rain to the game" is passed on whole: "rain" alone says too little to the coder.
            what = plain if pattern is _ADD[0] else m.group("what").strip(" ,:-")
            return what if len(what) >= 2 else None
    return None


def project_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """("start_project", arguments) when the owner is asking for something to be built."""
    from .control_tools import _minutes_said

    said = " ".join((message or "").strip().split())
    said = re.sub(r"^(?:hey\s+)?orion[,:]?\s+", "", said, flags=re.I)
    # Spoken requests start with filler: "and can you…", "okay so…".
    said = re.sub(r"^(?:(?:and|so|ok(?:ay)?|also|now|alright|well|um+|uh+)[,]?\s+)+", "", said, flags=re.I)
    # "Can you build me a website?" asks for one; "how do I build a website?" doesn't.
    asked = bool(re.match(r"(?:please\s+)?(?:can|could|would|will)\s+you\s+", said, re.I))
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|will\s+you\s+|"
                  r"i\s+(?:want|need)\s+you\s+to\s+|i'?d\s+like\s+you\s+to\s+)+", "", said, flags=re.I)
    plain = said.rstrip("?.! ")
    if _STATUS.fullmatch(plain):
        return "project_status", {}
    added = added_said(plain)
    if added:
        return "add_to_project", {"what": added}
    if _STOP.fullmatch(plain):
        return "stop_building", {}
    given = _GIVE.fullmatch(plain)
    if given:
        verb = {"making": "make", "building": "build", "creating": "create", "coding": "code"}.get(
            given.group("verb").lower(), given.group("verb").lower())
        task = _WITH_LOCAL.sub("", f"{verb} {given.group('what')}").strip()
        arguments = {"task": task, "minutes": _minutes_said(task) or 0, "folder": ""}
        if _LOCAL_CODER.search(plain):
            arguments["engine"] = "local"
        return "start_project", arguments
    if said.endswith("?") and not asked and not _AWAY.search(said):
        return None                                  # a question about building stays a chat
    said = said.rstrip("?")
    words = said.rstrip(".! ")
    minutes = _minutes_said(words) or 0
    folder = next((m.group(0).rstrip(".,") for m in _FOLDER.finditer(words)
                   if Path(m.group(0).rstrip(".,")).is_dir()), "")
    # "while I'm away for an hour, build me a habit tracker"
    if _AWAY.search(words):
        build = re.search(r"(?:build|make|create|code|write|develop|program|design)\b.*", words, re.I | re.S)
        if build and _BUILD.fullmatch(build.group(0)):
            return "start_project", {"task": build.group(0), "minutes": minutes, "folder": folder}
        return None
    m = _WORK_ON.fullmatch(words)
    if m:
        return "start_project", {"task": f"Work on {m.group('what')}", "minutes": minutes, "folder": folder}
    m = _START.fullmatch(words)
    if m:
        return "start_project", {"task": m.group("what"), "minutes": minutes, "folder": folder}
    local = bool(_WITH_LOCAL.search(words))
    words = _WITH_LOCAL.sub("", words).strip()
    chosen = {"engine": "local"} if local else {}
    if _BUILD.fullmatch(words):
        return "start_project", {"task": words, "minutes": minutes, "folder": folder, **chosen}
    # 3.0: "make an AI that learns to park" names no app, but it's a build all the same.
    from ...autonomy.kit import wants_learning

    if re.match(r"(?:build|make|create|code|write|develop|program|design)\b", words, re.I) and wants_learning(words):
        return "start_project", {"task": words, "minutes": minutes, "folder": folder, **chosen}
    return None


def project_folder(workspace: Path, task: str, when: Optional[datetime] = None) -> Path:
    """A new folder for a project: a few words of the task and the date."""
    words = [w for w in re.findall(r"[a-z0-9]+", task.lower())
             if w not in {"build", "make", "create", "code", "write", "me", "a", "an", "the", "my",
                          "for", "that", "with", "and", "to", "of", "it", "please", "while", "away"}]
    slug = "-".join(words[:5]) or "project"
    stamp = (when or datetime.now()).strftime("%Y%m%d-%H%M")
    return workspace / f"{slug}-{stamp}"


async def projects_overview(ctx) -> List[Dict[str, Any]]:
    """Every app ORION is building or has built: from its project jobs and its own
    away-mode builds, with what really happened -- never from memory."""
    out: List[Dict[str, Any]] = []
    engine = ctx.get("tasks")
    if engine is not None:
        for task in await engine.list(limit=60):
            if task.get("type") != "project":
                continue
            params = task.get("params") or {}
            result = task.get("result") or {}
            folder = params.get("folder") or result.get("folder") or ""
            out.append({
                "what": params.get("task") or task.get("name", ""),
                "status": task.get("status", ""),
                "engine": {"claude-code": "Claude Code", "local": "the local coder", "none": "nobody"}.get(
                    result.get("engine", ""), ""),
                "minutes": result.get("minutes"),
                "report": (result.get("report") or result.get("reason") or task.get("error") or "").strip(),
                "folder": folder, "exists": bool(folder) and Path(folder).is_dir(),
                "when": task.get("finished_at") or task.get("created_at") or "",
            })
    autonomy = ctx.get("autonomy")
    if autonomy is not None:
        status = autonomy.status()
        current = status.get("current")
        if current:
            out.insert(0, {"what": current.get("prompt", ""), "status": "running" if current.get("running") else "completed",
                           "engine": "the local coder", "minutes": current.get("elapsed_minutes"),
                           "report": current.get("summary", ""), "folder": current.get("workspace", ""),
                           "exists": True, "when": ""})
    return out


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "project_status",
        "How the apps and projects ORION is building (or built) are doing: what each is, whether it's "
        "building, done or failed, who built it, and its report. 'how are the apps we're making doing?', "
        "'give me a report on the apps'.",
        {"type": "object", "properties": {}},
        category="project projects apps status report progress building made how are doing",
    )
    async def project_status(ctx):
        # Projects whose folders were deleted are gone as far as the owner is concerned.
        items = [i for i in await projects_overview(ctx) if i["exists"] or i["status"] in ("running", "queued")]
        if not items:
            return ok({"projects": []}, "No apps are being built, and there aren't any finished ones. "
                                        "Say “build me …” to start one.")
        lines = []
        for item in items[:8]:
            out_of_usage = bool(re.search(r"limit|usage|not logged in|sign", item["report"], re.I))
            if item["engine"] == "nobody":
                state, who = "❌ couldn't start", ""
            elif item["engine"] == "the local coder" and out_of_usage:
                state, who = "🔁 handed to the local coder (Claude Code was out of usage)", ""
            else:
                state = {"running": "🔨 building now", "queued": "⏳ waiting to start", "completed": "✅ done",
                         "failed": "❌ failed", "cancelled": "⏹ stopped"}.get(item["status"], item["status"])
                who = f" by {item['engine']}" if item["engine"] else ""
            took = f", {item['minutes']} min" if item.get("minutes") else ""
            gone = ""
            first = item["report"].split("\n\n")[0].strip()
            lines.append(f"- **{truncate(item['what'], 70)}**: {state}{who}{took}{gone}"
                         + (f"\n  {truncate(first, 220)}" if first else ""))
        return ok({"projects": items}, "Your apps:\n" + "\n".join(lines))

    @registry.add(
        "stop_building",
        "Stop whatever app is being built right now (by Claude Code or the local coder): 'stop the local "
        "coder', 'stop building the fonts app'.",
        {"type": "object", "properties": {}},
        category="stop cancel project build local coder claude code building",
    )
    async def stop_building(ctx):
        stopped = []
        engine = ctx.get("tasks")
        if engine is not None:
            for task in await engine.list(limit=40):
                if task.get("type") == "project" and task.get("status") in ("running", "queued", "paused", "waiting"):
                    try:
                        await engine.cancel(task["id"])
                        stopped.append((task.get("params") or {}).get("task") or task.get("name", "a project"))
                    except Exception:
                        pass
        autonomy = ctx.get("autonomy")
        if autonomy is not None and autonomy.busy:
            current = (autonomy.status().get("current") or {}).get("prompt", "the local coder's build")
            await autonomy.stop()
            stopped.append(current)
        if not stopped:
            return ok({"stopped": []}, "Nothing is being built right now, so there was nothing to stop.")
        return ok({"stopped": stopped}, "Stopped: " + "; ".join(f"“{truncate(s, 70)}”" for s in stopped) + ".")


    @registry.add(
        "add_to_project",
        "While an app is being built (by Claude Code or the local coder), add something to it -- the way the "
        "owner would tell a person mid-job: 'add rain to the game', 'tell Claude to also add a night mode', "
        "'for the project, make the car blue'. The coder gets it straight after the step it's on.",
        {"type": "object", "properties": {
            "what": {"type": "string", "description": "What to add or change, in the owner's words"},
        }, "required": ["what"]},
        permission="code.delegate",
        category="add also project build game app while building tell claude coder include change",
    )
    async def add_to_project(ctx, what: str):
        from ...autonomy import additions

        what = " ".join((what or "").split())
        if len(what) < 2:
            return fail("What should I add?")
        engine = ctx.get("tasks")
        running = []
        if engine is not None:
            running = [t for t in await engine.list(limit=40) if t.get("type") == "project"
                       and t.get("status") in ("running", "queued", "paused", "waiting")]
        autonomy = ctx.get("autonomy")
        if running:
            task = running[0]
            name = (task.get("params") or {}).get("task") or task.get("name", "the project")
            additions.add(task["id"], what)
            local = (autonomy is not None and getattr(autonomy, "busy", False)
                     and ((autonomy.status().get("current") or {}).get("prompt") or "") == name)
            when = ("The local coder does it next." if local
                    else "Claude Code gets it as soon as it finishes the step it's on.")
            return ok({"task_id": task["id"], "added": what},
                      f"➕ Added to “{truncate(name, 60)}”: {what}. {when}")
        if autonomy is not None and getattr(autonomy, "busy", False) and autonomy.current is not None:
            autonomy.current.add_owner_jobs([what])          # an away-mode build started on its own
            name = (autonomy.status().get("current") or {}).get("prompt") or "the build"
            return ok({"added": what}, f"➕ Added to “{truncate(name, 60)}”: {what}. The local coder does it next.")
        return fail("Nothing is being built right now, so there's nothing to add it to. Say “make …” to start "
                    "a build, or “work on <the project> and add …” to change one that's finished.")

    @registry.add(
        "start_project",
        "Start a coding project: build an app, website, game, script, bot or tool, or work on an "
        "existing one for a while. It's done by Claude Code in its own folder (the local coder if "
        "Claude Code can't, or straight away when the owner asks for the local coder), and the report "
        "comes back when it's finished. Not for questions about code -- answer those directly.",
        {"type": "object", "properties": {
            "task": {"type": "string", "description": "What to build or do, in the owner's words"},
            "minutes": {"type": "integer", "description": "How long to keep working, if the owner said"},
            "folder": {"type": "string", "description": "An existing project folder, if the owner named one"},
            "engine": {"type": "string", "enum": ["claude", "local"],
                       "description": "'local' only when the owner asked for the local coder"},
        }, "required": ["task"]},
        permission="code.delegate",
        category="project build make create app website game script bot tool code develop program",
    )
    async def start_project(ctx, task: str, minutes: int = 0, folder: str = "", engine: str = ""):
        from ...autonomy.claude_code import MAX_MINUTES, find_claude
        from ...core.util import truncate

        task = (task or "").strip()
        if len(task) < 6:
            return fail("What should I build?")
        # The task engine is not `engine`: that name is the coder asked for ("with the local coder" ->
        # "local"), and reusing it sent every local-coder request to Claude Code.
        tasks = ctx.get("tasks")
        if tasks is None:
            return fail("Background tasks aren't available.")
        settings = ctx.get("settings")
        workspace = Path(getattr(settings, "DATA_DIR", ".")) / "projects"
        if folder and Path(folder).is_dir():
            where = Path(folder)
        else:
            where = project_folder(workspace, task)
        minutes = max(0, min(int(minutes or 0), MAX_MINUTES))
        record = await tasks.create(
            name=f"Project: {truncate(task, 60)}",
            task_type="project",
            params={"task": task, "minutes": minutes, "folder": str(where),
                    "engine": "local" if engine == "local" else "",
                    "conversation_id": ctx.get("conversation_id"),
                    # Files go to Discord only when asked: "...and send it to my Discord".
                    "send_files": bool(_SEND_TO_DISCORD.search(task))},
            priority="normal",
        )
        how_long = f" for about {minutes} minutes" if minutes else ""
        if engine == "local":
            said = (f"🛠️ On it: the local coder is building that{how_long or ' for up to an hour'}, as you asked, "
                    f"in {where}. I'll bring you the app when it's done. Say “stop the project” to stop it.")
        elif find_claude() is None:
            said = (f"🛠️ On it{how_long}. Claude Code isn't installed here, so the local coder will "
                    f"build what it can. I'll report back when it's done. Say “stop the project” to stop it.")
        else:
            said = (f"🛠️ On it: Claude Code is building that{how_long} in {where}. I'll put the report "
                    f"here and send a notification when it's done. Say “stop the project” to stop it.")
        return ok({"task_id": record["id"], "folder": str(where), "minutes": minutes}, said)
