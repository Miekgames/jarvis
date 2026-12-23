"""What you worked on (3.0, item 1): "what was I working on yesterday?", "pick up where I left off", "pull up the essay
I worked on Tuesday", "open everything I worked on yesterday" -- and then "summarize it", "send it to my phone", "show
it in its folder", "remind me to finish it tomorrow", "open the second one". See services/work_log.py.

The things themselves come from each day's write-up (services/days.py). Acting on one goes through the tool that does
that job (summarise_document, send_file_to_device, set_reminder, open_site), so it asks and is refused exactly as it
would be on its own; a follow-up ("summarize it") only counts right after something was listed or pulled up in the
same conversation (the orchestrator's _plain_work), so it never takes words meant for something else.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ...core.util import truncate
from ...services import work_log
from ...services.days import spoken_day, which_days
from .registry import ToolRegistry, fail, ok

# Commands after which "open the second one", "summarize it" mean the thing listed or pulled up.
WORK_TOOLS = frozenset({"worked_on", "open_worked_on", "work_follow_up"})
KEEP_S = 30 * 60                      # what was pulled up is "it" for half an hour
MAX_OPEN = 4                          # "open everything I worked on yesterday": a day's main things, at most this many

_STATE: Dict[str, Dict[str, Any]] = {}   # conversation -> {"listed": [...], "current": {...}, "at": monotonic}

_WHEN = r"(?P<when>(?:on\s+|from\s+|over\s+|during\s+|in\s+)?(?:the\s+)?[a-z0-9' ,-]{3,30}?)"
_LEAD = (r"^(?:(?:hey|ok|okay|so|alright)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you|would\s+you|"
         r"will\s+you|let'?s|i\s+want\s+to|i'?d\s+like\s+to)\s+)*")
_OPEN = (r"(?:open(?:\s+up)?|pull\s+up|bring\s+up|re-?open|get|load|show\s+me|go\s+back\s+to|get\s+back\s+to|"
         r"jump\s+back\s+into|back\s+to)")
_TAIL = r"(?:\s+(?:again|please|for\s+me|now))*"
_LEFT_OFF = re.compile(
    _LEAD + r"(?:(?:pick\s+(?:it\s+|things\s+)?up|carry\s+on|continue|start\s+again|get\s+going\s+again|resume|go\s+on|"
    r"take\s+me\s+back|go\s+back|get\s+back)\s+)?(?:from\s+|to\s+)?where\s+(?:i|we)\s+left\s+off(?:\s+" + _WHEN + r")?"
    + _TAIL, re.I)
_LAST = re.compile(
    _LEAD + _OPEN + r"\s+(?:what|the\s+(?:thing|stuff|file|project|document|page|work)s?)\s+(?:that\s+)?(?:i|we)\s+"
    r"(?:was|were)\s+(?:last\s+)?(?:working|doing)\s+on(?:\s+" + _WHEN + r")?" + _TAIL, re.I)
_LAST_THING = re.compile(_LEAD + _OPEN + r"\s+(?:the\s+)?last\s+(?:thing|file|project|document)\s+(?:that\s+)?(?:i|we)\s+"
                         r"(?:was\s+|were\s+)?work(?:ed|ing)\s+on" + _TAIL, re.I)
_ALL = re.compile(
    _LEAD + _OPEN + r"\s+(?:everything|all\s+(?:of\s+)?(?:the\s+)?(?:things|stuff|files|projects)|all\s+of\s+(?:it|that))\s+"
    r"(?:that\s+)?(?:i|we)\s+(?:was\s+|were\s+)?work(?:ed|ing)\s+on(?:\s+" + _WHEN + r")?" + _TAIL, re.I)
_LIKE = re.compile(_LEAD + r"set\s+(?:me|everything|things|it\s+all)\s+(?:back\s+)?up\s+(?:like|the\s+way\s+it\s+was|"
                   r"the\s+way\s+i\s+had\s+it|as\s+i\s+had\s+it)\s+" + _WHEN + _TAIL, re.I)
_NAMED = re.compile(
    _LEAD + _OPEN + r"\s+(?P<what>(?:the|my|that|this)\s+.{2,60}?)\s+(?:that\s+|which\s+)?(?:i|we)\s+(?:was\s+|were\s+)?"
    r"(?:work(?:ed|ing)|did)\s+on(?:\s+" + _WHEN + r")?" + _TAIL, re.I)
_LIST = re.compile(
    _LEAD + r"(?:(?:what\s+(?:have\s+i\s+been|was\s+i|am\s+i|were\s+we|have\s+we\s+been)\s+working\s+on|what\s+did\s+i\s+"
    r"(?:last\s+)?work\s+on|what\s+(?:things|files|projects)\s+(?:have\s+i\s+been|was\s+i)\s+working\s+on)"
    r"(?:\s+(?:lately|recently|last|so\s+far|these\s+days))?|where\s+(?:did|was|were)\s+(?:i|we)\s+(?:leave|leaving)\s+off)"
    + _TAIL, re.I)

# Follow-ups: only right after a list or a pull-up in the same conversation.
_NTH = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5,
        "last": -1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_F_OPEN = re.compile(_LEAD + _OPEN + r"\s+(?:(?:the\s+)?(?P<nth>first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last)"
                     r"(?:\s+one)?|number\s+(?P<n>\d|one|two|three|four|five)|(?P<it>it|that|that\s+one|this\s+one))" + _TAIL,
                     re.I)
_F_SUM = re.compile(_LEAD + r"(?:(?:summari[sz]e|sum\s+up|recap|go\s+over)\s+(?:it|that|this)(?:\s+for\s+me)?|"
                    r"what'?s\s+in\s+(?:it|that)|what\s+does\s+(?:it|that)\s+say)" + _TAIL, re.I)
_F_SEND = re.compile(_LEAD + r"send\s+(?:it|that|this)\s+to\s+my\s+(?P<device>phone|iphone|tablet|ipad|laptop)" + _TAIL, re.I)
_F_SHOW = re.compile(_LEAD + r"(?:show\s+(?:me\s+)?(?:it\s+)?(?:in\s+(?:its|the)\s+folder|where\s+it\s+is)|where\s+is\s+"
                     r"(?:it|that)(?:\s+saved)?|open\s+(?:its|the)\s+folder)" + _TAIL, re.I)
_F_REMIND = re.compile(_LEAD + r"remind\s+me\s+to\s+(?P<doing>finish|work\s+on|send|submit|print|check|look\s+at|go\s+over|"
                       r"hand\s+in)\s+(?:it|that|this)(?:\s+(?P<when>.{2,40}))?" + _TAIL, re.I)
_F_TIME = re.compile(_LEAD + r"how\s+long\s+(?:did\s+i\s+(?:spend|work)\s+on|was\s+i\s+on)\s+(?:it|that)" + _TAIL, re.I)


def _clean(message: str) -> str:
    said = " ".join((message or "").strip().replace("’", "'").split())
    return re.sub(r"[\s?!.]+$", "", said)


def _today(when: str) -> bool:
    return bool(re.fullmatch(r"(?:today|earlier(?:\s+today)?|this\s+(?:morning|afternoon|evening)|tonight|so\s+far(?:\s+today)?)",
                             (when or "").strip().lower()))


def _when_ok(when: str) -> bool:
    when = (when or "").strip(" ,")
    return not when or _today(when) or bool(which_days(when)[0])


def work_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """A plainly worded request about what the owner worked on, or None."""
    said = _clean(message)
    if not said or len(said) > 160:
        return None
    for pattern, arguments in ((_LEFT_OFF, {}), (_LAST, {}), (_LAST_THING, {}), (_ALL, {"all": True}), (_LIKE, {"all": True})):
        found = pattern.fullmatch(said)
        if found:
            when = (found.groupdict().get("when") or "").strip(" ,")
            if not _when_ok(when):
                return None
            return "open_worked_on", {**arguments, **({"when": when} if when else {})}
    found = _NAMED.fullmatch(said)
    if found:
        when = (found.group("when") or "").strip(" ,")
        what = re.sub(r"^(?:the|my|that|this)\s+", "", found.group("what"), flags=re.I).strip()
        if not _when_ok(when) or not what or re.fullmatch(r"(?:thing|stuff|file|project|document|page|work)s?", what, re.I):
            return None
        return "open_worked_on", {"what": what, **({"when": when} if when else {})}
    if _LIST.fullmatch(said):
        return "worked_on", {}
    return None


def follow_up_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"Open the second one", "summarize it", "send it to my phone": only asked right after a list or a pull-up."""
    said = _clean(message)
    if not said or len(said) > 120:
        return None
    found = _F_OPEN.fullmatch(said)
    if found:
        if found.group("it"):
            return "work_follow_up", {"action": "open"}
        word = (found.group("nth") or found.group("n") or "").lower()
        number = int(word) if word.isdigit() else _NTH.get(word, 0)
        return ("work_follow_up", {"action": "open", "number": number}) if number else None
    if _F_SUM.fullmatch(said):
        return "work_follow_up", {"action": "summarize"}
    found = _F_SEND.fullmatch(said)
    if found:
        return "work_follow_up", {"action": "send", "device": found.group("device").lower()}
    if _F_SHOW.fullmatch(said):
        return "work_follow_up", {"action": "show"}
    found = _F_REMIND.fullmatch(said)
    if found:
        return "work_follow_up", {"action": "remind", "doing": found.group("doing").lower(),
                                  "when": (found.group("when") or "").strip()}
    if _F_TIME.fullmatch(said):
        return "work_follow_up", {"action": "time"}
    return None


# -- what was listed and pulled up, per conversation ---------------------------------------------------------------------
def _state(conversation: Optional[str]) -> Dict[str, Any]:
    kept = _STATE.get(conversation or "")
    if kept is None or time.monotonic() - kept.get("at", 0) > KEEP_S:
        kept = _STATE[conversation or ""] = {"listed": [], "current": None, "at": time.monotonic()}
    return kept


def _remember(conversation: Optional[str], listed: Optional[List[Dict[str, Any]]] = None,
              current: Optional[Dict[str, Any]] = None) -> None:
    kept = _state(conversation)
    if listed is not None:
        kept["listed"] = listed
    if current is not None:
        kept["current"] = current
    kept["at"] = time.monotonic()
    if len(_STATE) > 200:
        for key in sorted(_STATE, key=lambda k: _STATE[k].get("at", 0))[:50]:
            _STATE.pop(key, None)


def _span(when: str, today: date, back: int = 30) -> Tuple[str, str]:
    if not when:
        return (today - timedelta(days=back)).isoformat(), today.isoformat()
    if _today(when):
        return today.isoformat(), today.isoformat()
    return which_days(when, today)


def _day_said(day: str, today: date) -> str:
    return "today" if day == today.isoformat() else spoken_day(day, today)


# -- opening a thing (on their own, so tests never open anything) --------------------------------------------------------
def _start_file(path: str, show: bool) -> None:
    from . import browser_data_tools as opener

    opener._open_file(path, show)


def _start_folder(path: str, app: str, show: bool = False) -> str:
    """A project: in the editor it was worked in when that's here ("code", "cursor"), else in File Explorer. Says where."""
    editor = {"VS Code": "code", "Cursor": "cursor", "Windsurf": "windsurf"}.get(app or "")
    found = shutil.which(editor) if editor and not show else None
    if found:
        subprocess.Popen([found, path], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return app
    if show:
        subprocess.Popen(["explorer", "/select,", path])
    else:
        os.startfile(path)  # type: ignore[attr-defined]
    return "File Explorer"


def register(registry: ToolRegistry) -> None:

    async def _audit(ctx, event: str, subject: str, detail: Dict[str, Any]) -> None:
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record(event, subject=subject, detail=detail)
            except Exception:
                pass

    async def _open(ctx, item: Dict[str, Any], show: bool = False) -> Tuple[bool, str]:
        """Open one thing worked on; (opened, what to say)."""
        today = datetime.now().astimezone().date()
        when = _day_said(item.get("day", ""), today) if item.get("day") else "earlier"
        name = item["name"]
        if item.get("kind") == "page":
            if not item.get("url"):
                return False, (f"**{name}** was a page in {item.get('site') or 'your browser'} {when}, and I don't know "
                               "its address.")
            result = await registry.dispatch("open_site", {"address": item["url"]}, conversation_id=ctx.get("conversation_id"))
            if not result.ok:
                return False, result.message or f"I couldn't open {item.get('site') or 'it'}."
            if item.get("site") == "GitHub":
                return True, f"Opened **{name}** on GitHub (you were on it {when})."
            return True, (f"Opened {item['site']}: **{name}** (from {when}) is in your recent "
                          f"{'designs' if item['site'] == 'Canva' else 'files'} there.")
        loop = asyncio.get_event_loop()
        path = await loop.run_in_executor(None, work_log.find_path, item, ctx.get("fileops"), None, 8.0)
        if not path:
            where = f" in {item['app']}" if item.get("app") else ""
            return False, (f"You worked on **{name}**{where} {when}, but I can't find it now: it may have been moved, "
                           "renamed or deleted, or it's in a folder I don't look in (Settings → Files).")
        item["path"] = path
        if item.get("kind") == "project":
            try:
                opened_in = await loop.run_in_executor(None, _start_folder, path, item.get("app", ""), show)
            except OSError as exc:
                return False, f"Windows couldn't open it: {exc}"
            await _audit(ctx, "file.open", name, {"project": True, "shown": show})
            return True, (f"Opened **{name}** in {opened_in} (you worked on it {when}"
                          + (f", last in {item['file']}" if item.get("file") else "") + ").")
        from . import browser_data_tools as opener
        from ...services import file_check

        target = Path(path)
        runnable = target.suffix.lower() in opener.RUNNABLE
        caution = ""
        if not (show or runnable):
            try:
                size = target.stat().st_size
                checked = await loop.run_in_executor(None, lambda: file_check.check(str(target), scan=size < 300 * 1024 * 1024))
            except Exception:
                checked = None
            if checked is not None and checked["verdict"] == "danger":
                return False, file_check.said(checked) + " So I haven't opened it."
            if checked is not None and checked["verdict"] == "caution":
                caution = " " + file_check.said(checked)
        try:
            await loop.run_in_executor(None, _start_file, str(target), show or runnable)
        except OSError as exc:
            return False, f"Windows couldn't open it: {exc}"
        await _audit(ctx, "file.open", target.name, {"shown": bool(show or runnable), "worked_on": item.get("day", "")})
        if runnable and not show:
            return True, f"**{target.name}** is a program or script, so I've shown it in its folder instead of running it."
        if show:
            return True, f"Showing **{target.name}** in its folder."
        return True, f"Opened **{target.name}** (you worked on it {when} in {item.get('app') or 'its program'}).{caution}"

    async def _things(ctx, when: str = "") -> Tuple[Optional[List[Dict[str, Any]]], str]:
        days = ctx.get("days")
        if days is None:
            return None, "I don't keep track of earlier days here."
        if not await days.on():
            return None, "Memory is switched off, so I don't keep track of what you worked on. Turn it on in Memory."
        today = datetime.now().astimezone().date()
        first, last = _span(when, today)
        if not first:
            return None, f"I couldn't tell which day \"{truncate(when, 40)}\" is. Try yesterday, Monday or December 18."
        return await days.worked_on(first, last), ""

    async def _awareness_off(ctx) -> bool:
        store = ctx.get("settings_store")
        if store is None:
            return False
        try:
            return (await store.get("awareness", {}) or {}).get("enabled", True) is False
        except Exception:
            return False

    @registry.add(
        "worked_on",
        "What the owner worked on: the documents, projects and pages they spent time on, by day, from the window titles "
        "JARVIS notes. Use for 'what was I working on yesterday?', 'what have I been working on?', 'what did I work on "
        "last week?'. Numbered, so 'open the second one' works next.",
        {"type": "object", "properties": {
            "when": {"type": "string", "description": "yesterday, Monday, last week, today; empty for the last week"},
            "what": {"type": "string", "description": "Only things matching these words"},
        }},
        category="worked working on work files projects documents yesterday week earlier days what was i doing",
        timeout=60.0,
    )
    async def worked_on(ctx, when: str = "", what: str = ""):
        when = (when or "").strip()
        found, problem = await _things(ctx, when)
        if found is None:
            return fail(problem)
        today = datetime.now().astimezone().date()
        if not when:
            found = [i for i in found if i.get("day", "") >= (today - timedelta(days=6)).isoformat()]
        if what:
            found = [i for i in found if work_log.matches(i, what)]
        if not found:
            if await _awareness_off(ctx):
                return ok({"work": []}, "I don't know what you worked on: noting which window you're in is off "
                                        "(Settings → Awareness). “What files did I change yesterday?” looks at your folders instead.")
            span = f" {when}" if when else " in the last week"
            return ok({"work": []}, f"I don't have anything you worked on{span}: it only counts documents, code and "
                                    "work sites you had open for a couple of minutes or more.")
        listed = found[:9]
        lines, last_day = [], None
        for number, item in enumerate(listed, 1):
            if item.get("day") != last_day:
                last_day = item.get("day")
                day = _day_said(last_day or "", today)
                lines.append(f"{day[:1].upper()}{day[1:]}:")
            lines.append(f"{number}. {work_log.said_item(item)}")
        more = f"\n…and {len(found) - len(listed)} more." if len(found) > len(listed) else ""
        _remember(ctx.get("conversation_id"), listed=listed)
        return ok({"work": listed, "total": len(found)},
                  "\n".join(lines) + more + "\n\nSay “open the first one” (or another) to pick it up again.")

    @registry.add(
        "open_worked_on",
        "Open something the owner worked on before, found in what JARVIS remembers of their days: the last thing ('pick "
        "up where I left off', 'open what I was working on'), one by name and day ('pull up the essay I worked on "
        "Tuesday'), or a day's main things ('open everything I worked on yesterday'). Files open in their program, "
        "projects in their editor, work pages in the browser.",
        {"type": "object", "properties": {
            "what": {"type": "string", "description": "Words from its name or kind (essay, snake game, budget spreadsheet)"},
            "when": {"type": "string", "description": "yesterday, Tuesday, last week; empty for any recent day"},
            "all": {"type": "boolean", "description": "Every main thing of that day (at most 4), not just one"},
            "show": {"type": "boolean", "description": "Show it in its folder instead of opening it"},
        }},
        permission="apps.launch",
        category="open pull up pick up where i left off worked working on reopen continue essay project yesterday",
        timeout=120.0,
    )
    async def open_worked_on(ctx, what: str = "", when: str = "", all: bool = False, show: bool = False):
        when, what = (when or "").strip(), (what or "").strip()
        found, problem = await _things(ctx, when)
        if found is None:
            return fail(problem)
        if not found:
            if not what and not when and registry.get("open_recent_file") is not None:
                # Nothing remembered (awareness off, or a new copy): the file changed last is the next best thing.
                lead = ("I don't know what you worked on (noting which window you're in is off), so I went by the file "
                        "you changed last. " if await _awareness_off(ctx) else
                        "I don't have anything you worked on yet, so I went by the file you changed last. ")
                result = await registry.dispatch("open_recent_file", {}, conversation_id=ctx.get("conversation_id"))
                return ok(result.data, lead + (result.message or "")) if result.ok else fail(lead + (result.message or ""))
            span = f" {when}" if when else " in the last month"
            return fail(f"I don't have anything you worked on{span}" + (f" that matches “{what}”." if what else "."))
        today = datetime.now().astimezone().date()
        if all:
            day = found[0]["day"]                          # the newest day with work, or the day asked about
            chosen = sorted([i for i in found if i["day"] == day], key=lambda i: -i.get("seconds", 0))[:MAX_OPEN]
            lines, opened = [], 0
            for item in chosen:
                done, said = await _open(ctx, item, show)
                opened += int(done)
                lines.append(("- " if done else "- Not opened: ") + said)
            _remember(ctx.get("conversation_id"), listed=chosen, current=chosen[0])
            head = f"From {_day_said(day, today)}, {opened} of {len(chosen)} opened:"
            data = {"opened": opened, "items": chosen}
            return ok(data, head + "\n" + "\n".join(lines)) if opened else fail(head + "\n" + "\n".join(lines), data)
        if what:
            scored = [(work_log.matches(i, what), i) for i in found]
            best = max((s for s, _ in scored), default=0)
            if best <= 0:
                names = ", ".join(i["name"] for i in found[:4])
                return fail(f"I can't find “{truncate(what, 50)}” in what you worked on"
                            + (f" {when}" if when else " in the last month") + f". There was: {names}.")
            item = work_log.latest([i for s, i in scored if s == best])
        else:
            item = work_log.latest(found)
        done, said = await _open(ctx, item, show)
        _remember(ctx.get("conversation_id"), current=item)
        return ok({"item": item}, said) if done else fail(said, {"item": item})

    @registry.add(
        "work_follow_up",
        "Do something with what was just listed or pulled up from what the owner worked on: open one of the list, "
        "summarize it, send it to their phone, show it in its folder, remind them to finish it, or say how long they "
        "spent on it. Only right after 'what was I working on' or 'pick up where I left off'.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["open", "summarize", "send", "show", "remind", "time"]},
            "number": {"type": "integer", "description": "Which one of the list (1 = first, -1 = last)"},
            "device": {"type": "string", "description": "Where to send it: phone, tablet, laptop"},
            "doing": {"type": "string", "description": "For a reminder: finish, work on, send, submit..."},
            "when": {"type": "string", "description": "For a reminder: when, in the owner's words"},
        }, "required": ["action"]},
        category="it that open summarize send phone folder remind finish how long worked on",
        timeout=180.0,
    )
    async def work_follow_up(ctx, action: str, number: int = 0, device: str = "phone", doing: str = "finish", when: str = ""):
        conversation = ctx.get("conversation_id")
        kept = _state(conversation)
        item = kept.get("current")
        if action == "open" and number:
            listed = kept.get("listed") or []
            index = len(listed) - 1 if number == -1 else number - 1
            if not 0 <= index < len(listed):
                return fail(f"There {'was' if len(listed) == 1 else 'were'} only {len(listed)} in that list.")
            item = listed[index]
        elif item is None and len(kept.get("listed") or []) == 1:
            item = kept["listed"][0]
        if item is None:
            return fail("Which one? Say “open the first one” (or another number) from the list.")
        if action in ("open", "show"):
            # Opening is the open command's own permission, asked the same way.
            if not await _may(ctx, "open_worked_on"):
                return fail("Opening things is off in Permissions (“Launch applications”).")
            done, said = await _open(ctx, item, show=action == "show")
            _remember(conversation, current=item)
            return ok({"item": item}, said) if done else fail(said, {"item": item})
        name = item["name"]
        today = datetime.now().astimezone().date()
        if action == "time":
            return ok({"item": item}, f"You spent {work_log.spoken_time(item.get('seconds', 0))} on **{name}** "
                                      f"{_day_said(item.get('day', ''), today)}, going by the time its window was in front.")
        if action == "remind":
            text = f"{(doing or 'finish').strip()} {name}"
            return await registry.dispatch("set_reminder", {"text": text[:1].upper() + text[1:], "when": when or "tomorrow"},
                                           conversation_id=conversation)
        if item.get("kind") == "page":
            return fail(f"**{name}** is a page in {item.get('site') or 'your browser'}, not a file on this PC, so I can't "
                        + ("read it." if action == "summarize" else "send it."))
        path = await asyncio.get_event_loop().run_in_executor(None, work_log.find_path, item, ctx.get("fileops"), None, 8.0)
        if not path:
            return fail(f"I can't find **{name}** on this PC any more, so I can't do that.")
        if item.get("kind") == "project":
            return fail(f"**{name}** is a whole project folder: say which file in it.")
        if action == "summarize":
            return await registry.dispatch("summarise_document", {"path": path}, conversation_id=conversation)
        if action == "send":
            return await registry.dispatch("send_file_to_device", {"path": path, "device": device or "phone"},
                                           conversation_id=conversation)
        return fail("I can't do that with it.")

    async def _may(ctx, tool: str) -> bool:
        """Is a tool's permission on? (Opening from a list is the open command's job and needs what it needs.)"""
        found = registry.get(tool)
        permissions = ctx.get("permissions")
        if found is None or not found.permission or permissions is None:
            return True
        try:
            check = getattr(permissions, "allowed", None) or getattr(permissions, "is_granted", None)
            if check is None:
                return True
            answer = check(found.permission)
            if asyncio.iscoroutine(answer):
                answer = await answer
            return bool(answer)
        except Exception:
            return True
