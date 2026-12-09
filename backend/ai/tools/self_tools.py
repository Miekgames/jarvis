"""JARVIS about itself (2026-12-09): what it is, how it's doing, and publishing its own updates.

  "what version are you", "tell me about yourself", "what's waiting to be published",
  "how many people have downloaded you", "any issues on your github",
  "check yourself for bugs" (its own tests, and its own log),
  "publish an update" (gets it ready, then asks before anything goes public),
  "get an update ready", "how's the update going", "stop the update".

The work is services/self_release.py. Publishing always asks first, whatever the confirmation
settings; from a phone it also needs that phone to be allowed to change JARVIS's code.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from ...core.permissions import Risk
from ... import __version__
from ...services.self_release import ReleaseError
from .registry import ToolRegistry, fail, ok

STAGES = {
    "preparing": "being got ready",
    "ready": "ready to publish",
    "publishing": "being published",
    "watching": "pushed; GitHub is building the download",
    "published": "published",
    "failed": "stopped with a problem",
    "blocked": "held back: something private was found in it",
    "tests_failed": "held back: the tests failed",
    "needs_hand": "waiting for a person: some files changed in both copies",
    "nothing": "not needed: nothing new since the last release",
    "stopped": "stopped",
    "changed": "out of date: files changed after the tests",
    "build_failed": "pushed, but GitHub's build failed",
}

_VERSION = r"(?:v(?:ersion)?\s*)?\d+\.\d+\.\d+"
_ME = r"(?:you|yourself|jarvis)"
_OPT_VERSION = r"(?:\s+" + _VERSION + r")?"
_SAID = [
    ("about_yourself", {"topic": "version"}, re.compile(
        r"what\s+version\s+(?:are\s+you|of\s+jarvis\s+(?:is\s+this|are\s+you|am\s+i\s+(?:on|running))|"
        r"(?:are\s+you|is\s+jarvis)\s+(?:on|running))|which\s+version\s+(?:are\s+you|is\s+this)(?:\s+on)?|"
        r"what'?s\s+your\s+version(?:\s+number)?", re.I)),
    ("about_yourself", {"topic": "update"}, re.compile(
        r"what'?s\s+(?:new|changed)\s+since\s+(?:your|the)\s+last\s+(?:release|update)|"
        r"what\s+(?:changes\s+)?(?:is|are)\s+waiting\s+to\s+(?:be\s+published|go\s+out)|"
        r"(?:is|are)\s+there\s+(?:any\s+)?(?:changes|updates?)\s+waiting\s+to\s+(?:be\s+published|go\s+out)", re.I)),
    ("about_yourself", {"topic": "new"}, re.compile(
        r"what'?s\s+new\s+in\s+(?:(?:this|the\s+latest|the\s+new|your(?:\s+latest)?|the\s+current)\s+"
        r"(?:version|update|release)|" + _VERSION.replace(r"\d+\.\d+\.\d+", r"\d+\.\d+(?:\.\d+)?") + r"|jarvis(?:\s+"
        + _VERSION.replace(r"\d+\.\d+\.\d+", r"\d+\.\d+(?:\.\d+)?") + r")?)|what\s+did\s+(?:the\s+)?(?:last\s+|latest\s+)?"
        r"update\s+(?:add|change|bring)|what\s+can\s+you\s+do\s+now\s+that\s+you\s+couldn'?t\s+before", re.I)),
    ("about_yourself", {"topic": "errors"}, re.compile(
        r"(?:any|have\s+you\s+had\s+any)\s+errors\s+(?:in\s+your\s+log|today|lately)|"
        r"what\s+errors\s+have\s+you\s+had(?:\s+(?:today|lately))?|check\s+your\s+(?:own\s+)?log", re.I)),
    ("about_yourself", {}, re.compile(
        r"tell\s+me\s+about\s+yourself|describe\s+yourself|are\s+you\s+self[\s-]?aware|"
        r"how\s+(?:big|large)\s+is\s+your\s+(?:own\s+)?code|how\s+long\s+have\s+you\s+been\s+(?:running|up|on)|"
        r"how\s+many\s+tools\s+do\s+you\s+have|what\s+are\s+you\s+made\s+of", re.I)),
    ("your_github", {}, re.compile(
        rf"how\s+many\s+(?:people\s+have\s+|times\s+have\s+(?:people|they)\s+)?download(?:ed|s)\s+(?:of\s+)?{_ME}|"
        rf"how\s+many\s+(?:downloads|stars)\s+(?:do\s+you\s+have|have\s+you\s+(?:got|had))|"
        rf"(?:are\s+there\s+)?any\s+(?:new\s+|open\s+)?issues\s+on\s+your\s+github|"
        rf"check\s+your\s+(?:own\s+)?github|how'?s\s+your\s+github(?:\s+doing)?|"
        rf"is\s+there\s+a\s+new(?:er)?\s+version\s+of\s+{_ME}(?:\s+out)?", re.I)),
    ("check_yourself", {}, re.compile(
        # Plain "check yourself" / "run a self-check" are the quick diagnostics (run_diagnostics).
        r"check\s+yourself\s+for\s+(?:bugs|problems|errors)|test\s+yourself|run\s+your\s+(?:own\s+)?tests|"
        r"(?:check|look\s+at)\s+your\s+own\s+code\s+for\s+bugs|look\s+for\s+bugs\s+in\s+yourself|"
        r"are\s+there\s+(?:any\s+)?bugs\s+in\s+you", re.I)),
    ("update_status", {}, re.compile(
        r"how'?s\s+the\s+(?:update|release)\s+going|(?:where|how\s+far)\s+(?:is|has)\s+the\s+(?:update|release)"
        r"(?:\s+got(?:ten)?)?|is\s+the\s+update\s+(?:ready|done|out)", re.I)),
    ("stop_update", {}, re.compile(
        r"(?:stop|cancel|call\s+off)\s+(?:the\s+)?(?:update|release)|stop\s+(?:checking|testing)\s+yourself", re.I)),
    ("prepare_update", {}, re.compile(
        rf"(?:get|make)\s+(?:an?\s+|the\s+|a\s+new\s+)?(?:update|release){_OPT_VERSION}\s+ready|"
        rf"(?:get|make)\s+{_VERSION}\s+ready|prepare\s+(?:an?\s+|the\s+|a\s+new\s+)?(?:update|release)"
        rf"(?:\s+{_VERSION})?", re.I)),
    ("publish_update", {}, re.compile(
        rf"(?:publish|release|push\s+out|ship)\s+(?:an?\s+|the\s+|a\s+new\s+|your\s+)?(?:new\s+)?"
        rf"(?:update|release|version)(?:\s+{_VERSION})?(?:\s+(?:to|on)\s+(?:your\s+(?:own\s+)?)?github)?|"
        rf"(?:publish|release)\s+{_VERSION}|publish\s+yourself(?:\s+(?:to|on)\s+github)?|"
        rf"(?:push|publish)\s+(?:an?\s+|the\s+)?update\s+to\s+(?:your\s+(?:own\s+)?)?github", re.I)),
]


def self_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|will\s+you\s+)", "", said, flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me|now)$", "", said, flags=re.I)
    for tool, arguments, pattern in _SAID:
        found = pattern.fullmatch(said)
        if found:
            out = dict(arguments)
            version = re.search(r"\d+\.\d+\.\d+", said) if tool in ("prepare_update", "publish_update") else None
            if version:
                out["version"] = version.group(0)
            return tool, out
    return None


def _ago(seconds: int) -> str:
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} day{'s' if days != 1 else ''} {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min"


def whats_new(root, version: str) -> str:
    """The "New in X.Y.Z" (or "New in X.Y") list of the guide that ships with this copy (docs/WHAT-JARVIS-CAN-DO.md), each
    item's name and first sentence -- written for people, and the same in every copy."""
    from pathlib import Path

    try:
        text = (Path(root) / "docs" / "WHAT-JARVIS-CAN-DO.md").read_text(encoding="utf-8")
    except OSError:
        return ""
    found = None
    for short in (str(version), ".".join(str(version).split(".")[:2])):   # "New in 2.0.2", else "New in 2.0"
        found = re.search(r"^## New in " + re.escape(short) + r"\s*$(?P<body>.*?)(?=^## |\Z)", text, re.M | re.S)
        if found:
            break
    if not found:
        return ""
    items = []
    for name, what in re.findall(r"^- \*\*(.+?)\*\*: (.+)$", found.group("body"), re.M):
        first = re.split(r"(?<=[.!?])\s+(?=[A-Z“\"])", what.strip(), maxsplit=1)[0]
        items.append(f"- **{name}**: {first}")
    if not items:
        return ""
    return f"New in JARVIS {short}:\n" + "\n".join(items) + "\n\nSay “help” and a name (“help 3d”) for how to use each."


def describe_facts(facts: Dict[str, Any], topic: str = "") -> str:
    version = facts.get("version")
    edition = "your own copy, with everything allowed" if facts.get("edition") == "own" else "the public edition"
    if topic == "version":
        return f"I'm JARVIS {version} ({edition}). My code lives at {facts.get('home')}."
    waiting = facts.get("waiting") or {}
    update = facts.get("update") or {}
    if topic == "update":
        if waiting.get("error"):
            return f"I couldn't look at what's waiting: {waiting['error']}"
        if not waiting.get("repo"):
            return "There's no release folder, so there's nothing of mine to publish from this copy."
        parts = [f"Since {waiting.get('last_release') or 'the first release'}: "
                 f"{waiting.get('changed_count', 0)} changed file(s) in the public copy"]
        if waiting.get("commits_since_release"):
            parts.append(f"{waiting['commits_since_release']} commit(s) not released")
        if waiting.get("to_port"):
            parts.append(f"{waiting['to_port']} file(s) changed here that haven't been carried over yet")
        line = ", ".join(parts) + "."
        if update.get("stage"):
            line += f" The update{(' v' + update['version']) if update.get('version') else ''} is " \
                    f"{STAGES.get(update['stage'], update['stage'])}."
        return line + " Say “publish an update” to get one out -- I'll check it and ask you first."
    errors = facts.get("errors") or {}
    if topic == "errors":
        if errors.get("count") is None:
            return "I couldn't read my log."
        if not errors["count"]:
            return "No errors in my log in the last day."
        latest = "; ".join(f"{e['where']}: {e['message']}" for e in errors.get("latest", [])[-3:])
        return f"{errors['count']} error(s) in my log in the last day. The latest: {latest}"
    code = facts.get("code") or {}
    lines = [
        f"I'm JARVIS {version}, {edition}, running from {facts.get('folder')} on Python {facts.get('python')}, "
        f"up for {_ago(facts.get('uptime_s') or 0)}.",
        f"My code: {code.get('python_files', 0)} Python files ({code.get('python_lines', 0):,} lines) behind "
        f"{code.get('screen_files', 0)} screen files ({code.get('screen_lines', 0):,} lines), checked by "
        f"{code.get('test_files', 0)} test files. I have {facts.get('tools') or 'many'} tools and my database "
        f"is at version {facts.get('schema')}.",
    ]
    if errors.get("count") is not None:
        lines.append("No errors in my log in the last day." if not errors["count"]
                     else f"{errors['count']} error(s) in my log in the last day (“any errors in your log?”).")
    if waiting.get("repo"):
        lines.append(f"Waiting to be published: {waiting.get('changed_count', 0)} file(s)"
                     + (f", plus {waiting['to_port']} not carried over yet" if waiting.get("to_port") else "")
                     + f" since {waiting.get('last_release') or 'the first release'}.")
    lines.append(f"I live at {facts.get('home')}; I can check myself, read my GitHub, and publish my own "
                 "updates when you say so.")
    return " ".join(lines)


def describe_github(info: Dict[str, Any], version: str) -> str:
    lines = [f"github.com/{info['repo']}: ⭐ {info['stars']} star(s), {info['forks']} fork(s), "
             f"{info['downloads']} download(s) of the last {len(info['releases'])} release(s)."]
    if info["releases"]:
        latest = info["releases"][0]
        lines.append(f"Latest release: {latest['tag']} ({str(latest.get('published') or '')[:10]}), "
                     f"downloaded {latest['downloads']} time(s).")
    if info.get("newer_out"):
        lines.append(f"A newer version than mine ({version}) is out: {info['latest']}.")
    if info["issues"]:
        lines.append(f"{len(info['issues'])} open issue(s): "
                     + "; ".join(f"#{i['number']} {i['title']}" for i in info["issues"][:5]))
    else:
        lines.append("No open issues.")
    return " ".join(lines)


def describe_state(state: Dict[str, Any]) -> str:
    stage = state.get("stage")
    if not stage:
        return "No update is under way. Say “publish an update” and I'll get one ready, then ask you."
    version = f"v{state['version']}" if state.get("version") else "The update"
    line = f"{version} is {STAGES.get(stage, stage)}."
    if state.get("error") and stage not in ("ready", "published", "watching"):
        line += f" {state['error']}"
    if stage in ("published", "watching") and state.get("url"):
        line += f" {state['url']}"
    log = state.get("log") or []
    if stage in ("preparing", "publishing") and log:
        line += f" Last step: {log[-1]}"
    return line


def _show_on_screen() -> None:
    bus.publish("ui.open_panel", {"panel": "self"}, source="ui")


def register(registry: ToolRegistry) -> None:
    def _service(ctx):
        return ctx.get("self_release")

    @registry.add(
        "about_yourself",
        "JARVIS about itself: its version and edition, its code (files, lines, tests, tools), how long it has "
        "been running, errors in its own log, and what's waiting to be published. topic: version, update, "
        "errors, new (what's new in this version), or empty for all of it.",
        {"type": "object", "properties": {
            "topic": {"type": "string", "enum": ["", "version", "update", "errors", "new"]},
        }},
        category="self version about yourself code errors log uptime release self-aware",
    )
    async def about_yourself(ctx, topic: str = ""):
        service = _service(ctx)
        if service is None:
            return fail("I can't look at myself here.")
        if topic == "new":
            new = whats_new(service.root, __version__)
            if not new:
                return fail(f"I can't find what's new in {__version__}: docs/WHAT-JARVIS-CAN-DO.md isn't here.")
            return ok({"version": __version__}, new)
        facts = await service.facts()
        if not topic:
            _show_on_screen()                      # "tell me about yourself": the panel too
        return ok(facts, describe_facts(facts, topic))

    @registry.add(
        "your_github",
        "JARVIS's own repository on GitHub: stars, forks, releases and their downloads, open issues, and "
        "whether a newer version than this one is out. Public information only.",
        {"type": "object", "properties": {}},
        category="self github stars downloads issues releases repository",
        timeout=40.0,
    )
    async def your_github(ctx):
        service = _service(ctx)
        if service is None:
            return fail("I can't look at my GitHub here.")
        try:
            info = await service.github(fresh=True)
        except ReleaseError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"I couldn't reach GitHub just now: {type(exc).__name__}.")
        from ... import __version__

        return ok(info, describe_github(info, __version__))

    @registry.add(
        "check_yourself",
        "Check JARVIS itself for bugs: run its own test suite (in the background; it takes a while) and look "
        "at its own log for errors. The result comes back here and as a notification.",
        {"type": "object", "properties": {}},
        permission="dev.execute",
        category="self check test bugs health yourself",
    )
    async def check_yourself(ctx):
        service = _service(ctx)
        if service is None:
            return fail("I can't check myself here.")
        conversation = ctx.get("conversation_id")
        orchestrator = ctx.get("orchestrator")

        async def report(text: str) -> None:
            if conversation and orchestrator is not None:
                await orchestrator.say_later(conversation, text, source="self_release")
        try:
            await service.start_check(report)
        except ReleaseError as exc:
            return fail(str(exc))
        return ok({"started": True}, "🔎 Checking myself: running my whole test suite and reading my log. That "
                                     "takes a while (about a quarter of an hour); I'll say here when it's done. "
                                     "“stop checking yourself” stops it.")

    @registry.add(
        "update_status",
        "Where an update of JARVIS itself stands: being got ready, ready, published, or why it stopped.",
        {"type": "object", "properties": {}},
        category="self update release status publish progress",
    )
    async def update_status(ctx):
        service = _service(ctx)
        if service is None:
            return fail("Updates aren't available here.")
        state = await service.state()
        _show_on_screen()
        return ok(state, describe_state(state))

    @registry.add(
        "stop_update",
        "Stop getting an update of JARVIS ready, or stop a self-check. A publish already pushing can't be "
        "stopped half-way.",
        {"type": "object", "properties": {}},
        category="self update release stop cancel",
    )
    async def stop_update(ctx):
        service = _service(ctx)
        if service is None:
            return fail("Updates aren't available here.")
        if await service.stop():
            return ok({"stopped": True}, "Stopped. Nothing was published.")
        return ok({"stopped": False}, "Nothing was running.")

    @registry.add(
        "prepare_update",
        "Get an update of JARVIS itself ready, without publishing it: carry this copy's changes to the public "
        "copy, set the next version, write or keep the release notes, check every file for secrets and personal "
        "details, and run the tests. Nothing goes public.",
        {"type": "object", "properties": {
            "version": {"type": "string", "description": "e.g. 2.1.0; empty = the next patch version"},
            "notes": {"type": "string", "description": "The release notes, if the owner wrote them"},
        }},
        permission="code.self_modify",
        risk=Risk.MEDIUM,
        category="self update release prepare version notes",
    )
    async def prepare_update(ctx, version: str = "", notes: str = ""):
        service = _service(ctx)
        if service is None:
            return fail("Updates aren't available here.")
        try:
            state = await service.start_prepare(version, notes, conversation_id=ctx.get("conversation_id"))
        except ReleaseError as exc:
            return fail(str(exc))
        _show_on_screen()
        return ok(state, f"Getting v{state['version']} ready: carrying changes over, setting the version, the "
                         "notes, a check for anything private, then the tests (that part takes a while). Nothing "
                         "goes public. I'll say when it's ready.")

    async def _publish_ready(ctx, arguments: Dict[str, Any]):
        service = _service(ctx)
        if service is None:
            return fail("Updates aren't available here.")
        arguments = {k: v for k, v in dict(arguments).items() if not k.startswith("_")}
        state = await service.state()
        wanted = str(arguments.get("version") or "").lstrip("vV")
        if state.get("stage") == "ready" and (not wanted or wanted == state.get("version")):
            try:
                plan = await service.readiness()
            except ReleaseError as exc:
                return fail(str(exc))
            arguments["_plan"] = plan
            return arguments
        if service.busy():
            return ok(state, f"v{state.get('version')} is still being got ready; I'll ask you before it's published.")
        try:
            started = await service.start_prepare(wanted, str(arguments.get("notes") or ""), then_publish=True,
                                                  conversation_id=ctx.get("conversation_id"))
        except ReleaseError as exc:
            return fail(str(exc))
        _show_on_screen()
        return ok(started, f"Getting v{started['version']} ready first: carrying changes over, the version, the "
                           "release notes, a check for anything private, then the tests (that part takes a while). "
                           "When it all passes I'll ask you before anything goes to GitHub.")

    def _publish_summary(a: Dict[str, Any]) -> str:
        plan = a.get("_plan") or {}
        return (f"Publish JARVIS v{plan.get('version')} to github.com/{plan.get('repo')}? It goes out to everyone, "
                f"for good: {plan.get('files')} changed file(s) are committed and pushed to {plan.get('branch')}, "
                f"then tagged v{plan.get('version')}, which makes GitHub build the download. “{plan.get('title')}”"
                + (f" -- {plan['intro']}" if plan.get("intro") else "")
                + f" Tests passed ({plan.get('tests')}) and nothing private was found.")

    @registry.add(
        "publish_update",
        "Publish a new update of JARVIS itself to its own GitHub: 'publish an update', 'release version 2.1.0'. "
        "If none is ready it gets one ready first (port, version, notes, privacy check, tests) and asks when it "
        "passes. Always asks the owner before anything goes public; never force-pushes.",
        {"type": "object", "properties": {
            "version": {"type": "string", "description": "e.g. 2.1.0; empty = the next patch version"},
            "notes": {"type": "string", "description": "The release notes, if the owner wrote them"},
        }},
        permission="github.write",
        risk=Risk.CRITICAL,
        prepare=_publish_ready,
        confirm_summary=_publish_summary,
        approve_on_discord=True,
        category="self publish release update github version ship",
        timeout=900.0,
    )
    async def publish_update(ctx, version: str = "", notes: str = "", _plan: Optional[Dict[str, Any]] = None):
        service = _service(ctx)
        if service is None or not _plan:
            return fail("Updates aren't available here.")
        try:
            done = await service.publish(_plan)
        except ReleaseError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"Publishing stopped part-way: {type(exc).__name__}: {str(exc)[:200]}")
        _show_on_screen()
        return ok(done, f"📤 Pushed JARVIS {done['tag']} to github.com/{done['repo']} (commit {done['commit']}). "
                        "GitHub is building the download now; I'll say when it's really up. It isn't out until then.")
