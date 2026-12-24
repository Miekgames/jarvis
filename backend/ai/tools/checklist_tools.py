"""Checklists by saying it.

"show me my checklists", "make a grocery list: eggs, milk and bread",
"add butter to my grocery list", "check off eggs", "uncheck eggs",
"remove bread from my grocery list", "reset my workout list", "clear the
checked ones from my grocery list", "delete my packing list".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...core.events import bus
from ...services.checklists import describe, split_items, tidy_title
from .registry import ToolRegistry, fail, ok

_LIST = r"(?:check\s*list|list)"

# -- resetting by itself on chosen days --------------------------------------------
_DAY_NAMES = (("sunday", "sun"), ("monday", "mon"), ("tuesday", "tues", "tue"), ("wednesday", "weds", "wed"),
              ("thursday", "thurs", "thur", "thu"), ("friday", "fri"), ("saturday", "sat"))
_DAY_WORD = re.compile(r"\b(" + "|".join(n for names in _DAY_NAMES for n in names) + r")s?\b", re.I)
_SHORT = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")


def days_of(text: str) -> List[int]:
    """Days of the week said in words, as cron numbers (Sunday = 0)."""
    said = (text or "").lower()
    if re.search(r"\bevery\s*day\b|\bdaily\b", said):
        return list(range(7))
    found = set()
    if re.search(r"\bweekdays?\b", said):
        found |= {1, 2, 3, 4, 5}
    if re.search(r"\bweekends?\b", said):
        found |= {0, 6}
    for word in _DAY_WORD.findall(said):
        found |= {n for n, names in enumerate(_DAY_NAMES) if word.lower() in names}
    return sorted(found)


def time_of(text: str) -> Optional[Tuple[int, int]]:
    """"at 6", "at 6:30am", "at 7pm" -> (hour, minute); "morning" -> 5:00."""
    m = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", text or "", re.I)
    if m:
        hour, minute = int(m.group(1)) % 24, int(m.group(2) or 0)
        if (m.group(3) or "").lower() == "pm" and hour < 12:
            hour += 12
        if (m.group(3) or "").lower() == "am" and hour == 12:
            hour = 0
        return hour, minute
    return None


def nice_days(days: List[int]) -> str:
    if days == list(range(7)):
        return "every day"
    if days == [1, 2, 3, 4, 5]:
        return "every weekday"
    names = [_SHORT[d] for d in days]
    return "every " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0])
# "Check this off my workout": which one isn't said, so JARVIS asks.
PRONOUNS = ("it", "that", "this", "them", "these", "those", "one", "this one", "that one")
WHICH_ONE = "Which one? Still to do on **"
_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    # "Reset my workout list every Monday, Wednesday and Friday (morning / at 6)".
    ("auto_reset", re.compile(rf"(?:auto[\s-]?reset|reset|untick|uncheck|clear)\s+(?:my|the)\s+(?P<name>.+?)"
                              rf"(?:\s*{_LIST})?\s+(?:every|each|on)\s+(?P<days>.+)", re.I)),
    ("auto_reset_stop", re.compile(rf"(?:stop|don'?t|quit|no\s+more)\s+(?:auto[\s-]?)?(?:resetting|reset|unticking)\s+"
                                   rf"(?:my|the)\s+(?P<name>.+?)(?:\s*{_LIST})?(?:\s+by\s+itself|\s+automatically)?", re.I)),
    ("auto_reset_show", re.compile(rf"when\s+(?:does|will)\s+(?:my|the)\s+(?P<name>.+?)(?:\s*{_LIST})?\s+reset(?:\s+itself)?", re.I)),
    ("show_all", re.compile(r"(?:show|open|pull\s+up|bring\s+up|see)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?(?:my|the)\s+"
                            r"(?:check\s*lists?|lists)|(?:my\s+)?check\s*lists|what\s+(?:check\s*lists|lists)\s+do\s+i\s+have", re.I)),
    ("show", re.compile(rf"(?:show|open|pull\s+up|bring\s+up|read)\s+(?:me\s+)?(?:my|the)\s+(?P<name>.+?)\s+{_LIST}"
                        rf"|what'?s\s+on\s+(?:my|the)\s+(?P<name2>.+?)\s+{_LIST}", re.I)),
    ("make", re.compile(rf"(?:make|create|start|new)\s+(?:me\s+)?(?:a\s+|an\s+|my\s+)?(?:new\s+)?(?P<name>[\w' -]*?)\s*(?P<kind>{_LIST})"
                        rf"(?:\s+(?P<join>for|called|named|titled)\s+(?P<name2>[^:]+?))?(?:\s*(?P<with>:|with|of|-)\s*(?P<items>.+))?", re.I)),
    ("add", re.compile(rf"(?:add|put)\s+(?P<items>.+?)\s+(?:to|on(?:to)?)\s+(?:my|the)\s+(?P<name>.*?)\s*{_LIST}", re.I)),
    # "Uncheck everything off of my workout": the list word can be left out
    # once "everything" says it's a whole list.
    ("uncheck_all", re.compile(rf"reset\s+(?:my|the)\s+(?P<name>.*?)\s*{_LIST}"
                               rf"|(?:uncheck|untick|unmark)\s+(?:everything|all(?:\s+the\s+items)?)\s+"
                               rf"(?:on|in|from|off(?:\s+of)?)\s+(?:my|the)\s+(?P<name2>.*?)(?:\s*{_LIST})?", re.I)),
    ("clear", re.compile(rf"(?:clear|remove|delete)\s+(?:the\s+|all\s+the\s+)?(?:checked|ticked|done|finished)"
                         rf"(?:\s+(?:items|ones|things))?\s+(?:from|on|off)\s+(?:my|the)\s+(?P<name>.*?)\s*{_LIST}", re.I)),
    ("uncheck", re.compile(rf"(?:uncheck|untick|unmark)\s+(?P<item>.+?)"
                           rf"(?:\s+(?:on|from|in|off(?:\s+of)?)\s+(?:my|the)\s+(?P<name>.*?)(?:\s*{_LIST})?)?", re.I)),
    # Ticked, never deleted (a workout list is used again; only "remove" or
    # "delete" deletes), however it's put:
    #   "scratch off pull ups (from my workout)"   "scratch pullups off of my workout"
    #   "check chest press off my workout"         "check leg curl on my workout list"
    #   "mark squats as done"
    # After "off (of) my", the list's name is enough ("my workout"); a bare
    # "check X on my Y" still needs "list", or "check the oven on my way out"
    # would be a checklist.
    ("check", re.compile(rf"(?:check|cross|tick|scratch|strike|knock)\s+off\s+(?P<item>.+?)"
                         rf"(?:\s+(?:on|from|in|off(?:\s+of)?)\s+(?:my|the)\s+(?P<name>.*?)(?:\s*{_LIST})?)?"
                         rf"|(?P<verb3>check|cross|tick|scratch|strike|knock|mark)\s+(?P<item3>.+?)\s+off"
                         rf"(?:(?:\s+(?:of|from|on))?\s+(?:my|the)\s+(?P<name3>.*?)(?:\s*{_LIST})?)?"
                         rf"|check\s+(?P<item4>.+?)\s+(?:on|from|in)\s+(?:my|the)\s+(?P<name4>.*?)\s*{_LIST}"
                         rf"|mark\s+(?P<item2>.+?)\s+(?:as\s+)?(?:done|complete|finished)"
                         rf"(?:\s+(?:on|in)\s+(?:my|the)\s+(?P<name2>.*?)(?:\s*{_LIST})?)?", re.I)),
    ("remove", re.compile(rf"(?:remove|take|delete)\s+(?P<item>.+?)\s+(?:off|from)\s+(?:my|the)\s+(?P<name>.*?)\s*{_LIST}", re.I)),
    ("delete", re.compile(rf"delete\s+(?:my|the)\s+(?P<name>.+?)\s*{_LIST}", re.I)),
]


def checklist_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(tool, arguments) for a plainly worded checklist request, else None."""
    said = " ".join((message or "").strip().strip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    said = re.sub(r"^(?:and\s+)?(?:also\s+)", "", said, flags=re.I)     # "can you also check off chest press?"
    said = re.sub(r",?\s+(?:please|for me|jarvis)$", "", said, flags=re.I)
    # "…from my checklist named Workout" is "…from my Workout checklist".
    said = re.sub(r"\b(my|the)\s+(check\s*list|list)\s+(?:named|called|titled)\s+[\"“']?(.+?)[\"”']?$",
                  r"\1 \3 \2", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        group = m.groupdict()
        name = (group.get("name") or group.get("name2") or group.get("name3") or group.get("name4") or "").strip()
        if action == "auto_reset":
            days = group.get("days") or ""
            if not days_of(days):
                continue                         # "reset my workout list on my phone": not days
            return "auto_reset_checklist", {"checklist": name, "days": days, "at": days}
        if action == "auto_reset_stop":
            return "auto_reset_checklist", {"checklist": name, "stop": True}
        if action == "auto_reset_show":
            return "auto_reset_checklist", {"checklist": name}
        if action == "show_all":
            return "show_checklists", {}
        if action == "show":
            return "show_checklists", {"checklist": name}
        if action == "make":
            kind = (group.get("kind") or "").lower().replace(" ", "")
            first = (group.get("name") or "").strip()
            second = (group.get("name2") or "").strip()
            items = group.get("items") or ""
            if second and (group.get("join") or "").lower() != "for":
                title = second                                     # "a grocery list called weekly shop"
            elif first and second:
                # "a packing list for my trip", "a to do list for tomorrow": both halves are the name.
                title = f"{first} {'checklist' if kind == 'checklist' else 'list'} for {second}"
            else:
                base = second or first
                title = base if (kind == "checklist" or not base or base.lower().endswith("list")) else f"{base} list"
            if not (first or second) and (group.get("with") or "").lower() == "of" and not re.search(r"[,;]", items):
                # "a list of movies to watch": that's what the list is, not its only item.
                title, items = items, ""
            return "make_checklist", {"title": tidy_title(title or "Checklist"), "items": split_items(items)}
        if action == "add":
            return "add_to_checklist", {"items": split_items(group["items"]), "checklist": name}
        if action in ("check", "uncheck"):
            item = re.sub(r"^(?:the|my)\s+", "", (group.get("item") or group.get("item2") or group.get("item3")
                                                    or group.get("item4") or "").strip(), flags=re.I)
            # "check the weather", "check my email", "knock it off": not a checklist item.
            if action == "check" and not name:
                said_off = m.group(0).lower().startswith(("check off", "cross off", "tick off", "scratch off",
                                                          "strike off", "knock off", "mark"))
                x_off = (group.get("verb3") or "").lower() in ("cross", "tick", "scratch", "strike")
                # "check pull-downs off my checklist" names the list word itself (the owner, 2026-12-23).
                off_a_list = bool(group.get("verb3")) and re.search(rf"\boff\s+(?:of\s+)?(?:my|the)\s+{_LIST}$", m.group(0), re.I)
                if not (said_off or x_off or off_a_list) or item.lower() in PRONOUNS:
                    return None
            return "check_off", {"item": item, "checklist": name, "done": action == "check"}
        if action == "remove":
            return "remove_from_checklist", {"item": group["item"].strip(), "checklist": name}
        if action == "uncheck_all":
            return "reset_checklist", {"checklist": name, "mode": "uncheck"}
        if action == "clear":
            return "reset_checklist", {"checklist": name, "mode": "clear_checked"}
        if action == "delete":
            return "delete_checklist", {"checklist": name}
    return None


def _show_on_screen(checklist_id: str = "") -> None:
    bus.publish("ui.open_panel", {"panel": "checklists"}, source="ui")
    bus.publish("checklists.show", {"id": checklist_id}, source="checklists")


def which_one_answer(message: str, last_reply: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The item named in reply to "Which one? Still to do on **Workout**: …"."""
    if not (last_reply or "").startswith(WHICH_ONE):
        return None
    said = " ".join((message or "").strip().strip("?!.").split())
    said = re.sub(r"^(?:the|um+|uh+|oh)\s+|\s+(?:one|please)$", "", said, flags=re.I)
    if not said or len(said.split()) > 6 or re.fullmatch(
            r"(?:never\s*mind|nevermind|cancel|nothing|none|forget\s+it|no|nope|stop)", said, re.I):
        return None
    title = last_reply[len(WHICH_ONE):].split("**", 1)[0]
    return "check_off", {"item": said, "checklist": title, "done": True}


_TO_DO = re.compile(r"(?:my\s+)?(?:to[- ]?dos?|tasks?)(?:\s+list)?", re.I)


async def _which(service, words: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """The checklist the owner means, or why it isn't clear."""
    found = await service.find(words or "")
    if found is not None:
        return await service.get(found["id"]), ""
    lists = await service.all()
    if not lists:
        return None, "You don't have any checklists yet. Say “make a grocery list: eggs, milk and bread”."
    names = ", ".join(c["title"] for c in lists)
    if words:
        return None, f"There's no checklist called “{words}”. You have: {names}."
    return None, f"Which checklist? You have: {names}."


# "mac n cheese", "mac 'n' cheese", "mac & cheese" and "mac and cheese" are one item.
_AND_WORDS = re.compile(r"(?<=\w)\s*(?:&|\+)\s*(?=\w)|(?<=\w)\s+'?n'?\s+(?=\w)", re.I)
_TOKEN = re.compile(r"[\w'&+.-]+")


def _same_words(text: str) -> List[str]:
    text = _AND_WORDS.sub(" and ", (text or "").lower())
    return [w.strip("'.-") for w in re.findall(r"[\w'.-]+", text) if w.strip("'.-")]


def in_their_words(items: List[Any], message: str) -> List[Any]:
    """Each item as the owner typed it, when the AI's version is the same words respelled.

    The model wrote "Mac and cheese" for "add mac n cheese to my list": the list keeps what they wrote.
    An item that isn't in their words (the model's own suggestion) is left as it is."""
    tokens = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(message or "")]
    if not tokens:
        return list(items)
    out: List[Any] = []
    for item in items:
        wanted = _same_words(str(item))
        found = None
        if wanted:
            for start in range(len(tokens)):
                for end in range(start + 1, min(len(tokens), start + len(wanted) + 4) + 1):
                    span = (message or "")[tokens[start][1]:tokens[end - 1][2]]
                    if _same_words(span) == wanted:
                        found = span.strip(" ,.;:!?")
                        break
                if found:
                    break
        out.append(found or item)
    return out


def register(registry: ToolRegistry) -> None:

    def service_of(ctx):
        return ctx.get("checklists")

    @registry.add(
        "show_checklists",
        "Show the owner's checklists (grocery list, workout...), or one of them: 'show me my "
        "checklists', 'what's on my grocery list?'. Opens the Checklists panel.",
        {"type": "object", "properties": {"checklist": {"type": "string", "description": "Which one, if named"}}},
        category="checklist checklists list lists grocery shopping workout todo show",
    )
    async def show_checklists(ctx, checklist: str = ""):
        service = service_of(ctx)
        if service is None:
            return fail("Checklists aren't available.")
        if checklist:
            chosen, why = await _which(service, checklist)
            if chosen is None and _TO_DO.fullmatch(checklist.strip()) and registry.get("open_loops") is not None:
                # "Add stamps to my to-do list" goes on their plate (the second brain): so that's what's on it.
                return await registry.dispatch("open_loops", {})
            if chosen is None:
                return fail(why)
            _show_on_screen(chosen["id"])
            return ok(chosen, describe(chosen))
        lists = await service.all()
        _show_on_screen()
        if not lists:
            return ok({"checklists": []}, "You don't have any checklists yet. Say “make a grocery list: "
                                          "eggs, milk and bread” to start one.")
        rows = [f"- **{c['title']}** ({c['done']} of {c['total']} done)" for c in lists]
        return ok({"checklists": lists}, "Your checklists:\n" + "\n".join(rows))

    @registry.add(
        "make_checklist",
        "Make a new checklist with items to tick off: 'make a grocery list with eggs, milk and "
        "bread', 'make a workout checklist: squats, push-ups, plank'.",
        {"type": "object", "properties": {
            "title": {"type": "string"},
            "items": {"type": "array", "items": {"type": "string"}},
        }, "required": ["title"]},
        category="checklist list make create new grocery shopping workout todo",
    )
    async def make_checklist(ctx, title: str, items: Optional[List[str]] = None):
        service = service_of(ctx)
        if service is None:
            return fail("Checklists aren't available.")
        made = await service.create(title, [str(i) for i in (items or [])])
        _show_on_screen(made["id"])
        return ok(made, f"Made it. {describe(made)}" if made["items"] else
                  f"Made **{made['title']}**. Say “add eggs to my {made['title'].lower()}” to fill it.")

    @registry.add(
        "add_to_checklist",
        "Add items to one of the owner's checklists: 'add butter and jam to my grocery list'.",
        {"type": "object", "properties": {
            "items": {"type": "array", "items": {"type": "string"}},
            "checklist": {"type": "string"},
        }, "required": ["items"]},
        category="checklist list add put grocery shopping workout todo",
    )
    async def add_to_checklist(ctx, items: List[str], checklist: str = ""):
        service = service_of(ctx)
        if service is None:
            return fail("Checklists aren't available.")
        chosen, why = await _which(service, checklist)
        if chosen is None:
            return fail(why)
        updated = await service.add(chosen["id"], [str(i) for i in items])
        added = len(updated["items"]) - len(chosen["items"])
        return ok(updated, f"Added {added} to **{updated['title']}**." if added else
                  f"Those are already on **{updated['title']}**.")

    @registry.add(
        "check_off",
        "Tick off (or untick) an item on a checklist: 'check off eggs', 'scratch pull ups off my workout list', "
        "'cross off milk', 'uncheck squats'. The item stays on the list, ticked.",
        {"type": "object", "properties": {
            "item": {"type": "string"},
            "checklist": {"type": "string"},
            "done": {"type": "boolean", "description": "False to untick"},
        }, "required": ["item"]},
        category="checklist list check off tick cross scratch strike done uncheck",
    )
    async def check_off(ctx, item: str, checklist: str = "", done: bool = True):
        service = service_of(ctx)
        if service is None:
            return fail("Checklists aren't available.")
        if (item or "").strip().lower() in PRONOUNS:
            # "Check this off my workout": ask, rather than guess. A short
            # answer next ("pull ups") is taken as the item.
            chosen, why = await _which(service, checklist)
            if chosen is None:
                return fail(why)
            left = [i["text"] for i in chosen["items"] if bool(i["done"]) != bool(done)]
            if not left:
                return ok(chosen, f"Everything on **{chosen['title']}** is already "
                                  f"{'checked off' if done else 'unchecked'}.")
            return ok(chosen, f"{WHICH_ONE}{chosen['title']}**: {', '.join(left[:20])}"
                              + ("…" if len(left) > 20 else ""))
        if checklist:
            chosen, why = await _which(service, checklist)
            if chosen is not None:
                found = service.find_item(chosen, item)
                matches = [{"checklist": chosen, "item": found}] if found else []
            else:
                # The list's name didn't match, but the item may say which
                # list was meant: if it's on exactly one, that's the one.
                matches = await service.find_item_anywhere(item)
                if len(matches) != 1:
                    return fail(why)
        else:
            matches = await service.find_item_anywhere(item)
        if not matches:
            return fail(f"I couldn't find “{item}” on {('**' + checklist + '**') if checklist else 'any checklist'}.")
        if len(matches) > 1:
            names = ", ".join(m["checklist"]["title"] for m in matches)
            return fail(f"“{item}” is on more than one checklist ({names}). Which one?")
        target = matches[0]
        updated = await service.set_done(target["checklist"]["id"], target["item"]["id"], bool(done))
        left = sum(1 for i in updated["items"] if not i["done"])
        state = "Checked off" if done else "Unchecked"
        tail = " That's everything!" if done and left == 0 else f" {left} left on **{updated['title']}**."
        return ok(updated, f"{state} {target['item']['text']}.{tail}")

    @registry.add(
        "remove_from_checklist",
        "Delete an item from a checklist altogether, only when asked to remove or delete it: "
        "'remove bread from my grocery list'. Scratching, crossing or ticking an item off is check_off, not this.",
        {"type": "object", "properties": {"item": {"type": "string"}, "checklist": {"type": "string"}},
         "required": ["item"]},
        category="checklist list remove take off delete item",
    )
    async def remove_from_checklist(ctx, item: str, checklist: str = ""):
        service = service_of(ctx)
        if service is None:
            return fail("Checklists aren't available.")
        chosen, why = await _which(service, checklist)
        if chosen is None:
            return fail(why)
        found = service.find_item(chosen, item)
        if found is None:
            return fail(f"“{item}” isn't on **{chosen['title']}**.")
        await service.remove_item(chosen["id"], found["id"])
        return ok({"removed": found["text"]}, f"Took {found['text']} off **{chosen['title']}**.")

    @registry.add(
        "auto_reset_checklist",
        "Untick a checklist by itself on chosen days, in the morning: 'reset my workout list every Monday, "
        "Wednesday and Friday', 'auto reset my workout on weekdays at 6am'. With no days, says when it "
        "resets; stop=true stops it.",
        {"type": "object", "properties": {
            "checklist": {"type": "string"},
            "days": {"type": "string", "description": "The days, in the owner's words"},
            "at": {"type": "string", "description": "A time, in the owner's words (default 5am)"},
            "stop": {"type": "boolean"},
        }},
        permission="tasks.create",
        category="checklist reset auto automatic untick days morning gym workout schedule every",
    )
    async def auto_reset_checklist(ctx, checklist: str = "", days: str = "", at: str = "", stop: bool = False):
        service, scheduler = service_of(ctx), ctx.get("scheduler")
        if service is None or scheduler is None:
            return fail("Checklists can't reset by themselves here.")
        chosen, why = await _which(service, checklist)
        if chosen is None:
            return fail(why)
        name = f"Checklist reset: {chosen['title']}"
        existing = [s for s in await scheduler.list() if s.get("name") == name]
        if stop:
            for schedule in existing:
                await scheduler.delete(schedule["id"])
            return ok({"checklist": chosen["title"]},
                      f"**{chosen['title']}** won't reset by itself any more." if existing
                      else f"**{chosen['title']}** wasn't resetting by itself.")
        wanted = days_of(days)
        if not wanted:
            if not existing:
                return ok({"checklist": chosen["title"]},
                          f"**{chosen['title']}** doesn't reset by itself. Say “reset my {chosen['title'].lower()} "
                          f"list every Monday, Wednesday and Friday” to make it.")
            parts = (existing[0].get("cron") or "").split()
            said = existing[0].get("cron", "")
            if len(parts) == 5 and parts[0].isdigit() and parts[1].isdigit():
                said = (f"{nice_days(sorted(int(d) for d in parts[4].split(',') if d.isdigit()))} "
                        f"at {int(parts[1]):02d}:{int(parts[0]):02d}")
            return ok(existing[0], f"**{chosen['title']}** resets by itself {said}.")
        hour, minute = time_of(at or days) or (5, 0)
        for schedule in existing:                      # the new days replace the old ones
            await scheduler.delete(schedule["id"])
        await scheduler.create(
            name=name, kind="cron", cron=f"{minute} {hour} * * {','.join(str(d) for d in wanted)}",
            action={"kind": "run_tool", "tool": "reset_checklist",
                    "arguments": {"checklist": chosen["title"], "mode": "uncheck"}})
        when = f"{nice_days(wanted)} at {hour:02d}:{minute:02d}"
        return ok({"checklist": chosen["title"], "days": wanted, "hour": hour, "minute": minute},
                  f"**{chosen['title']}** will untick itself {when}. Say “stop auto resetting my "
                  f"{chosen['title'].lower()} list” to stop it.")

    @registry.add(
        "reset_checklist",
        "Untick everything on a checklist so it can be used again ('reset my workout list'), or "
        "remove the ticked items ('clear the checked ones from my grocery list').",
        {"type": "object", "properties": {
            "checklist": {"type": "string"},
            "mode": {"type": "string", "enum": ["uncheck", "clear_checked"]},
        }},
        category="checklist list reset uncheck clear checked",
    )
    async def reset_checklist(ctx, checklist: str = "", mode: str = "uncheck"):
        service = service_of(ctx)
        if service is None:
            return fail("Checklists aren't available.")
        chosen, why = await _which(service, checklist)
        if chosen is None:
            return fail(why)
        if mode == "clear_checked":
            updated = await service.clear_checked(chosen["id"])
            gone = len(chosen["items"]) - len(updated["items"])
            return ok(updated, f"Cleared {gone} checked item{'s' if gone != 1 else ''} from **{updated['title']}**.")
        updated = await service.uncheck_all(chosen["id"])
        return ok(updated, f"Everything on **{updated['title']}** is unchecked again.")

    @registry.add(
        "delete_checklist",
        "Delete a whole checklist: 'delete my packing list'. Asks first.",
        {"type": "object", "properties": {"checklist": {"type": "string"}}, "required": ["checklist"]},
        risk="high",                   # asks, as it says
        confirm_summary=lambda args: f"Delete the checklist “{args.get('checklist', '')}” and everything on it",
        category="checklist list delete remove",
    )
    async def delete_checklist(ctx, checklist: str):
        service = service_of(ctx)
        if service is None:
            return fail("Checklists aren't available.")
        chosen, why = await _which(service, checklist)
        if chosen is None:
            return fail(why)
        await service.delete(chosen["id"])
        return ok({"deleted": chosen["title"]}, f"Deleted **{chosen['title']}**.")
