"""GitHub watcher, nightly backups, holiday themes and the weekly report by voice (3.0, the owner's list 76, 77, 78
and 80). The work is in services/github_watch.py, folder_backups.py, holidays.py and weekly_report.py.

  "watch octocat/hello-world on GitHub", "stop watching ...", "what's new on GitHub?", "what repos are you watching?"
  "back up D:\\Projects\\thing every night", "put my backups in D:\\Backups", "back up my folders now", "did my backup work?"
  "what holiday theme is on?", "turn off holiday themes", "show me the Halloween theme", "set my birthday theme for March 3"
  "weekly report", "what did I use you for this week?", "turn off the weekly report"
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis|thanks))+$", re.I)
_REPO = r"(?P<repo>(?:https?://github\.com/)?[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100})"
_GH_ADD = re.compile(r"(?:watch|follow|keep\s+an\s+eye\s+on|track|monitor)\s+(?:the\s+)?(?:repo(?:sitory)?\s+)?" + _REPO +
                     r"(?:\s+(?:on|in)\s+github)?", re.I)
_GH_DROP = re.compile(r"(?:stop|quit)\s+(?:watching|following|tracking|monitoring)\s+(?:the\s+)?(?:repo(?:sitory)?\s+)?"
                      + _REPO + r"(?:\s+(?:on|in)\s+github)?", re.I)
_GH_NEWS = re.compile(r"(?:what'?s|anything)\s+new\s+on\s+(?:my\s+)?github|check\s+(?:my\s+)?github(?:\s+repos)?|"
                      r"any\s+(?:new\s+)?(?:github\s+)?(?:stars|issues)(?:\s+on\s+(?:my\s+)?(?:github|repos))?|"
                      r"did\s+(?:my\s+|a\s+|any\s+)?(?:github\s+)?builds?\s+fail", re.I)
_GH_LIST = re.compile(r"(?:what|which)\s+repos?(?:itories)?\s+are\s+you\s+watching|"
                      r"(?:show|list)\s+(?:me\s+)?(?:my\s+)?(?:watched\s+)?(?:github\s+)?repos(?:itories)?(?:\s+you'?re\s+watching)?",
                      re.I)
_PATH = r"(?P<path>[A-Za-z]:\\[^\n]{0,240}?|\\\\[^\n]{2,240}?)"
_BK_ADD = re.compile(r"(?:back\s*up|backup)\s+" + _PATH + r"(?:\s+(?:every\s+night|nightly|each\s+night))", re.I)
_BK_TO = re.compile(r"(?:put|save|keep|store)\s+(?:my\s+|the\s+)?backups\s+(?:in|on|to|at)\s+" + _PATH, re.I)
_BK_NAMED = re.compile(r"(?:back\s*up|backup)\s+(?:my\s+|the\s+)?(?P<name>jarvis|documents|desktop|pictures|photos|music|"
                       r"videos|downloads)(?:\s+folder)?(?:\s+(?:every\s+night|nightly|each\s+night))", re.I)
_BK_DROP = re.compile(r"(?:stop\s+backing\s+up|don'?t\s+back\s*up)\s+" + _PATH, re.I)
_BK_NOW = re.compile(r"(?:back\s*up|backup)\s+(?:my\s+|the\s+)?(?:folders|backups?)\s+now|run\s+(?:my\s+|the\s+)?backups?(?:\s+now)?|"
                     r"(?:do|start)\s+(?:a|the|my)\s+backup(?:\s+now)?", re.I)
_BK_HOW = re.compile(r"did\s+(?:my\s+|the\s+|last\s+night'?s\s+)?backups?\s+(?:work|run|go\s+ok(?:ay)?|fail)|"
                     r"how\s+did\s+(?:my\s+|the\s+)?backups?\s+go|(?:show|what\s+are)\s+my\s+backups|"
                     r"what\s+backups\s+(?:do\s+i\s+have|are\s+there|have\s+i\s+got)|(?:list|show)\s+(?:me\s+)?(?:my|the)\s+backups|"
                     r"what\s+(?:folders\s+)?(?:do\s+you|are\s+you)\s+back(?:ing)?\s*up|"
                     r"which\s+folders\s+(?:do\s+you\s+back\s*up|are\s+(?:being\s+)?backed\s+up)", re.I)
_HOL_WHAT = re.compile(r"(?:what|which)\s+(?:holiday\s+)?theme\s+is\s+(?:on|it)(?:\s+today)?|is\s+there\s+a\s+holiday\s+theme(?:\s+today)?|"
                       r"what'?s\s+the\s+next\s+holiday\s+theme", re.I)
_HOL_OFF = re.compile(r"(?:turn|switch)\s+off\s+(?:the\s+)?holiday\s+themes?|(?:no|stop\s+the)\s+holiday\s+themes?|"
                      r"disable\s+(?:the\s+)?holiday\s+themes?", re.I)
_HOL_ON = re.compile(r"(?:turn|switch)\s+on\s+(?:the\s+)?holiday\s+themes?|enable\s+(?:the\s+)?holiday\s+themes?|"
                     r"bring\s+back\s+(?:the\s+)?holiday\s+themes?", re.I)
_HOL_SHOW = re.compile(r"(?:(?:show\s+me|preview|try|switch\s+to|change\s+to|turn\s+on|put\s+on|use|start)\s+)?"
                       r"(?:the\s+|what\s+)?(?P<name>[\w' ]{3,30}?)\s+theme(?:\s+looks\s+like)?", re.I)
_HOL_OFF_ONE = re.compile(r"(?:turn|switch)\s+off\s+(?:the\s+)?(?P<name>[\w' ]{3,30}?)\s+theme|"
                          r"(?:stop|end|hide)\s+(?:the\s+)?(?P<other>[\w' ]{3,30}?)\s+theme", re.I)
_HOL_STOP = re.compile(r"stop\s+(?:the\s+)?(?:theme\s+)?preview|(?:hide|end)\s+(?:the\s+)?(?:theme\s+)?preview", re.I)
_BDAY = re.compile(r"(?:set\s+(?:my|the)\s+birthday\s+theme\s+(?:for|to|on)|(?:my|the)\s+birthday\s+theme\s+(?:is|goes)\s+"
                   r"(?:on\s+)?|put\s+(?:my|the)\s+birthday\s+theme\s+on)\s+(?:on\s+)?(?P<day>[\w/ -]{3,24})", re.I)
_WEEK = re.compile(r"(?:my\s+|the\s+|show\s+(?:me\s+)?(?:my\s+|the\s+)?)?weekly\s+(?:jarvis\s+)?report|"
                   r"what\s+did\s+i\s+(?:use|ask)\s+you\s+(?:for\s+)?(?:most\s+)?this\s+week|"
                   r"(?:how\s+did\s+i\s+use\s+you|my\s+week\s+with\s+you)\s+this\s+week|what\s+failed\s+this\s+week", re.I)
_WEEK_OFF = re.compile(r"(?:turn|switch)\s+off\s+(?:the\s+|my\s+)?weekly\s+report|no\s+more\s+weekly\s+reports?", re.I)
_WEEK_ON = re.compile(r"(?:turn|switch)\s+on\s+(?:the\s+|my\s+)?weekly\s+report", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("’", "'").split()).strip().rstrip("?!").strip()
    said = said.rstrip(".") if not re.search(r"\\\.?$", said) else said
    return _TAIL.sub("", _LEAD.sub("", said, count=1)).strip(" ,")


def _at(hhmm: str) -> str:
    """"02:00" -> "2 AM" (or "02:00" with the 24-hour clock)."""
    from ...core.util import clock_hm

    try:
        hour, minute = (int(x) for x in (hhmm or "").split(":")[:2])
    except ValueError:
        return hhmm
    return clock_hm(hour, minute)


def upkeep_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _said(message)
    if not said:
        return None
    for pattern, tool, action in ((_GH_DROP, "github_watch", "remove"), (_GH_ADD, "github_watch", "add")):
        found = pattern.fullmatch(said)
        if found:
            return tool, {"action": action, "repo": found.group("repo")}
    if _GH_NEWS.fullmatch(said):
        return "github_watch", {"action": "check"}
    if _GH_LIST.fullmatch(said):
        return "github_watch", {"action": "list"}
    for pattern, action in ((_BK_TO, "destination"), (_BK_DROP, "remove"), (_BK_ADD, "add")):
        found = pattern.fullmatch(said)
        if found:
            return "folder_backups", {"action": action, "path": found.group("path").strip().strip('"')}
    found = _BK_NAMED.fullmatch(said)
    if found:
        return "folder_backups", {"action": "add", "path": f"{found.group('name')} folder"}
    if _BK_NOW.fullmatch(said):
        return "folder_backups", {"action": "now"}
    if _BK_HOW.fullmatch(said):
        return "folder_backups", {"action": "status"}
    if _HOL_WHAT.fullmatch(said):
        return "holiday_theme", {"action": "status"}
    if _HOL_OFF.fullmatch(said):
        return "holiday_theme", {"action": "off"}
    if _HOL_ON.fullmatch(said):
        return "holiday_theme", {"action": "on"}
    if _HOL_STOP.fullmatch(said):
        return "holiday_theme", {"action": "preview", "name": ""}
    found = _HOL_OFF_ONE.fullmatch(said)
    if found:
        from ...services.holidays import theme_said

        if theme_said(found.group("name") or found.group("other")):
            return "holiday_theme", {"action": "preview", "name": ""}     # "turn off the Halloween theme"
    found = _HOL_SHOW.fullmatch(said)
    if found:
        from ...services.holidays import theme_said

        name = theme_said(found.group("name"))
        if name:
            return "holiday_theme", {"action": "preview", "name": name}
    found = _BDAY.fullmatch(said)
    if found:
        from ...services.holidays import birthday_from

        if birthday_from(found.group("day")):
            return "holiday_theme", {"action": "birthday", "day": found.group("day")}
    if _WEEK_OFF.fullmatch(said):
        return "weekly_report", {"action": "off"}
    if _WEEK_ON.fullmatch(said):
        return "weekly_report", {"action": "on"}
    if _WEEK.fullmatch(said):
        return "weekly_report", {"action": "show"}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "github_watch",
        "Watch GitHub repositories for new stars, new issues and failed builds (public ones; a private one needs the "
        "owner's own read-only token). action: add/remove (repo as owner/name), check, list.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["add", "remove", "check", "list"]},
            "repo": {"type": "string"},
        }, "required": ["action"]},
        category="github repo repository stars issues build failed watch actions ci",
        timeout=60.0,
    )
    async def github_watch(ctx, action: str, repo: str = ""):
        from ...services.github_watch import GitHubError

        watch = ctx.get("github_watch")
        if watch is None:
            return fail("The GitHub watcher isn't available here.")
        try:
            if action == "add":
                done = await watch.add(repo)
                if not done["added"]:
                    return ok(done, f"I'm already watching {done['repo']}.")
                return ok(done, f"Watching {done['repo']} ({done['stars']} stars now). I'll tell you about new stars, "
                                "issues and failed builds; I look every 15 minutes.")
            if action == "remove":
                return ok({}, "Stopped watching it." if await watch.remove(repo) else "I wasn't watching that one.")
            if action == "list":
                view = await watch.view()
                if not view["repos"]:
                    return ok(view, "I'm not watching any GitHub repositories. Say “watch owner/name on GitHub”.")
                return ok(view, "Watching " + ", ".join(r["repo"] for r in view["repos"]) + ".")
            if not await watch.repos():
                return ok({}, "I'm not watching any GitHub repositories yet. Say “watch owner/name on GitHub”.")
            changes = await watch.check_all()
            if watch.last_problem and not changes:
                return fail(watch.last_problem)
            if not changes:
                return ok({"changes": []}, "Nothing new on GitHub since I last looked.")
            return ok({"changes": changes}, " ".join(c["text"] for c in changes[:6])
                      + (f" And {len(changes) - 6} more in your notifications." if len(changes) > 6 else ""))
        except GitHubError as exc:
            return fail(str(exc))

    @registry.add(
        "folder_backups",
        "Nightly backups of folders the owner picks. action: add/remove (path of a folder to back up every night), "
        "destination (path where the backups go), now (back up now), status (how the last one went).",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["add", "remove", "destination", "now", "status"]},
            "path": {"type": "string"},
        }, "required": ["action"]},
        permission="files.write",
        category="backup back up folders nightly every night zip copy save project",
        timeout=1800.0,
    )
    async def folder_backups(ctx, action: str, path: str = ""):
        from ...services.dictation import owner_speaking
        from ...services.folder_backups import BackupError, FolderBackups

        backups: FolderBackups = ctx.get("folder_backups")
        if backups is None:
            return fail("Backups aren't available here.")
        if action in ("add", "remove", "destination") and not owner_speaking():
            return fail("Only you can change what's backed up, at the PC or from a device allowed to control it.")
        try:
            if action == "add":
                config = await backups.add(path)
                where = config["to"] or "nowhere yet: say “put my backups in” and a folder, ideally on another drive"
                return ok(config, f"I'll back up {config.get('added') or path} every night at {_at(config['time'])}, to {where}.")
            if action == "remove":
                return ok(await backups.remove(path), f"I won't back up {path} any more. Old backups are kept.")
            if action == "destination":
                config = await backups.set_destination(path)
                return ok(config, f"Backups go to {config['to']}, keeping the last {config['keep']} of each folder.")
            if action == "now":
                last = await backups.run_now(why="asked")
                return ok(last, FolderBackups.say(last)) if last["ok"] else fail(FolderBackups.say(last), last)
            config = await backups.config()
            if not config["folders"]:
                return ok(config, "No folders are backed up yet: say “back up” and a folder “every night”, like “back up "
                                  "my JARVIS folder every night”.")
            which = ", ".join(config["folders"])
            plan = (f"I back up {which} every night at {_at(config['time'])}, to {config['to'] or 'nowhere yet (say “put my backups in” and a folder)'}"
                    f", keeping the last {config['keep']} of each.")
            if not config["last"]:
                return ok(config, plan + " None has run yet.")
            return ok(config, plan + f" Last backup ({config['last']['at'][:16].replace('T', ' ')}): "
                              + FolderBackups.say(config["last"]))
        except BackupError as exc:
            return fail(str(exc))

    @registry.add(
        "holiday_theme",
        "Holiday themes that switch on by date (Halloween, New Year, Valentine's, St Patrick's, Easter, July 4th, "
        "Thanksgiving, the owner's birthday). action: status, on, off, preview (name, or '' to stop), birthday (day).",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["status", "on", "off", "preview", "birthday"]},
            "name": {"type": "string"},
            "day": {"type": "string"},
        }, "required": ["action"]},
        category="holiday theme halloween new year valentine easter thanksgiving birthday july decorations",
    )
    async def holiday_theme(ctx, action: str, name: str = "", day: str = ""):
        from ...services.holidays import NAMES, PREVIEW_MIN, theme_said

        holidays = ctx.get("holidays")
        if holidays is None:
            return fail("Holiday themes aren't available here.")
        if action == "on":
            await holidays.set_on(True)
        elif action == "off":
            await holidays.set_on(False)
            bus.publish("holiday.theme", {"name": None}, source="holidays")
            return ok({}, "Holiday themes are off.")
        elif action == "preview":
            key = theme_said(name) if name else None
            if name and not key:
                return fail("I have themes for " + ", ".join(NAMES.values()) + ".")
            await holidays.preview(key)
            bus.publish("holiday.theme", {"name": await holidays.now()}, source="holidays")
            return ok({"name": key}, f"Here's the {NAMES[key]} theme for {PREVIEW_MIN} minutes." if key
                      else "Preview's off.")
        elif action == "birthday":
            try:
                found = await holidays.set_birthday(day)
            except ValueError as exc:
                return fail(str(exc))
            from datetime import date as _date

            when = _date(2000, int(found[:2]), int(found[3:])).strftime("%B ") + str(int(found[3:])) if found else ""
            return ok({"birthday": found}, f"Got it: the birthday theme comes on {when}." if found
                      else "No birthday theme, then.")
        bus.publish("holiday.theme", {"name": await holidays.now()}, source="holidays")
        return ok({"name": await holidays.now()}, await holidays.say())

    @registry.add(
        "weekly_report",
        "The weekly JARVIS report: what the owner used JARVIS for most this week, their top commands, and anything "
        "that failed. action: show, on/off (the Sunday-evening notification).",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["show", "on", "off"]}},
         "required": ["action"]},
        category="weekly report week summary usage top commands failed stats",
    )
    async def weekly_report(ctx, action: str = "show"):
        from ...services.weekly_report import say

        weekly = ctx.get("weekly_report")
        if weekly is None:
            return fail("The weekly report isn't available here.")
        if action in ("on", "off"):
            await weekly.set_on(action == "on")
            return ok({}, "I'll send your weekly report on Sunday evenings." if action == "on"
                      else "No more weekly reports on Sundays. You can still ask for one.")
        report = await weekly.report()
        bus.publish("weekly.report", {**report, "conversation_id": ctx.get("conversation_id")}, source="weekly_report")
        return ok(report, say(report))


__all__ = ["upkeep_said"]
