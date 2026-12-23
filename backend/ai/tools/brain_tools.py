"""The second brain, by saying it.

Capture: "note: …", "idea: …", "jot this down: …", "I need to …",
"don't let me forget to …", "add … to my to-do list", "journal: …",
"brain dump: …".
Recall: "what did I say about …?", "what was that … idea?", "do I have any
notes on …?", "search my notes for …".
Open loops: "what's on my plate?", "what do I need to do?", "done with …",
"drop …".
Rhythm: "good morning" / "morning brief", "wrap up my day" ("goodnight" is the goodnight routine, routine_tools),
"weekly review", "send my morning brief at 7", "stop the evening wrap-up".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_CAPTURE: List[Tuple[str, "re.Pattern[str]"]] = [
    ("dump", re.compile(r"brain\s*dump\s*[:\-,]?\s*(?P<text>.+)", re.I | re.S)),
    ("journal", re.compile(r"(?:journal|diary|dear\s+diary|log)\s*[:\-]\s*(?P<text>.+)", re.I | re.S)),
    ("idea", re.compile(r"(?:idea|new\s+idea|app\s+idea)\s*[:\-]\s*(?P<text>.+)|(?:i\s+(?:just\s+)?had\s+an?\s+idea[:,]?\s*|idea\s+for\s+)(?P<text2>.+)", re.I | re.S)),
    ("todo", re.compile(r"(?:to-?do|task)\s*[:\-]\s*(?P<text>.+)"
                        r"|(?:add|put)\s+(?P<text2>.+?)\s+(?:to|on)\s+my\s+(?:to-?do(?:\s+list)?|todos|list\s+of\s+things\s+to\s+do)"
                        r"|(?:don'?t\s+let\s+me\s+forget|make\s+sure\s+i)\s+(?:to\s+)?(?P<text3>.+)", re.I | re.S)),
    # "I need to email the landlord", "I have to call Sam", "gotta buy milk" --
    # but not "I have a job interview..." or "I have a headache": "have" and
    # "got" are only a to-do with "to".
    ("todo_said", re.compile(r"i\s+(?:really\s+)?(?:need(?:\s+to)?|have\s+to|'ve\s+got\s+to|got\s+to|gotta)\s+"
                             r"(?P<text>(?!know\b|ask\b|understand\b|you\b|figure\s+out\s+what\b).+)", re.I | re.S)),
    ("note", re.compile(r"(?:note|quick\s+note|write\s+(?:this\s+)?down|jot\s+(?:this\s+)?down|save\s+this(?:\s+note)?|"
                        r"make\s+a\s+note(?:\s+that)?|note\s+that|take\s+a\s+note)\s*[:\-,]?\s*(?P<text>.+)", re.I | re.S)),
]
_RECALL = re.compile(
    r"what\s+(?:did|have)\s+i\s+(?:say|said|note|noted|write|written|mention|mentioned|tell\s+you|told\s+you|jot|save|saved)"
    r"(?:\s+down)?\s+(?:about|on|regarding|for)\s+(?P<q1>.+)"
    r"|what\s+was\s+(?:that|my|the)\s+(?P<q2>.+?)\s+(?:idea|note|thing|plan)(?:\s+(?:i|we)\s+(?:had|said|noted|mentioned))?(?:\s+.*)?"
    r"|(?:search|check|look\s+through)\s+my\s+(?:brain|notes|second\s+brain)\s+(?:for\s+)?(?P<q3>.+)"
    r"|ask\s+my\s+(?:brain|second\s+brain)\s*[:,]?\s*(?P<q4>.+)"
    r"|do\s+i\s+have\s+(?:any\s+)?notes?\s+(?:about|on)\s+(?P<q5>.+)"
    r"|when\s+did\s+i\s+(?:last\s+)?(?:say|mention|talk\s+about|note|write\s+about)\s+(?P<q6>.+)", re.I)
_LOOPS = re.compile(r"(?:what'?s|what\s+is)\s+on\s+my\s+plate(?:\s+(?:for\s+)?(?:today|tonight|tomorrow|this\s+week))?|what\s+(?:else\s+)?do\s+i\s+(?:have|need|still\s+(?:have|need))\s+to\s+do"
                    r"(?:\s+today)?|(?:what\s+are\s+|show\s+(?:me\s+)?|list\s+)my\s+(?:open\s+loops|to-?dos?|todos|to-?do\s+list|tasks)", re.I)
_DONE = re.compile(r"(?:i'?m\s+)?(?:done\s+with|finished|i\s+finished|i\s+did|i'?ve\s+done|completed|i\s+completed)\s+(?P<a>.+)"
                   r"|(?:mark|tick|check)\s+(?:off\s+)?(?P<b>.+?)\s+(?:as\s+)?(?:done|complete|finished)"
                   r"|(?P<c>.+?)\s+is\s+(?:done|finished|sorted|taken\s+care\s+of)", re.I)
_DROP = re.compile(r"(?:drop|forget\s+about|never\s*mind|scrap|cancel)\s+(?:the\s+)?(?:to-?do\s+)?(?P<a>.+)", re.I)
_BRIEF = [
    ("morning", re.compile(r"good\s+morning(?:\s+jarvis)?|(?:give\s+me\s+)?(?:my\s+|the\s+)?(?:morning\s+)?(?:brief|briefing|rundown)(?:\s+for\s+today)?"
                           r"|start\s+my\s+day", re.I)),
    ("evening", re.compile(r"(?:wrap\s+up|sum\s+up|recap)\s+(?:my\s+|the\s+)?day|(?:my\s+|the\s+)?evening\s+(?:wrap(?:-?up)?|recap|summary)"
                           r"|(?:give\s+me\s+)?(?:my\s+|the\s+|tonight'?s\s+)?night(?:ly)?\s+(?:recap|wrap(?:-?up)?|summary)"
                           r"|how\s+did\s+my\s+day\s+go", re.I)),
    ("weekly", re.compile(r"(?:my\s+|the\s+)?week(?:ly)?\s+(?:review|recap|summary)|review\s+my\s+week|how\s+did\s+my\s+week\s+go", re.I)),
]
_RHYTHM = re.compile(r"(?P<off>stop|turn\s+off|don'?t\s+send|cancel|disable)?\s*(?:send\s+(?:me\s+)?|turn\s+on\s+|start\s+)?(?:my\s+|the\s+)?"
                     r"(?P<which>morning\s+brief(?:ing)?|evening\s+(?:wrap(?:-?up)?|recap)|weekly\s+review)"
                     r"(?:\s+(?:at|every\s+day\s+at|each\s+day\s+at)\s+(?P<at>\d{1,2}(?::\d{2})?\s*(?:am|pm)?))?", re.I)


_GOALS = re.compile(r"(?:how\s+are|how'?s)\s+(?:my\s+)?goals?\s+(?:going|doing|coming\s+along)|how\s+am\s+i\s+doing\s+"
                    r"(?:on|with)\s+my\s+goals?|(?:show|list)\s+(?:me\s+)?my\s+goals|what\s+are\s+my\s+goals"
                    r"|my\s+goals", re.I)
_CHECKIN = re.compile(r"(?:progress|update|check[- ]?in)\s+(?:on|for)\s+(?:my\s+)?(?P<goal>.+?)(?:\s+goal)?\s*[:,\-]\s*(?P<what>.+)"
                      r"|(?P<what2>.+?)\s+(?:toward|towards|for|on)\s+my\s+(?P<goal2>.+?)\s+goal", re.I)
_MILESTONE = re.compile(r"add\s+(?:a\s+)?milestone\s+(?:to|for)\s+my\s+(?P<goal>.+?)\s+goal\s*[:,\-]\s*(?P<title>.+)", re.I)
_GOAL_STATE = re.compile(r"(?:i\s+(?:achieved|reached|hit|met|completed|finished)|i'?ve\s+(?:achieved|reached|hit|met|completed))\s+"
                         r"my\s+(?P<g1>.+?)\s+goal"
                         r"|(?P<verb>pause|resume|drop|abandon|cancel|delete)\s+my\s+(?P<g2>.+?)\s+goal", re.I)
# "I saved $300", "I read another book", "I ran 5 miles", "I'm at 9 books": progress, if a goal fits.
_PROGRESS = re.compile(r"(?:i\s+(?:just\s+)?(?:saved|put\s+away|read|ran|walked|cycled|lost|did|finished|wrote|made|earned|got|"
                       r"practi[sc]ed|studied|completed|reached)|i'?m\s+(?:now\s+)?(?:at|up\s+to)|i\s+have\s+(?:now\s+)?)\s+.+", re.I)


def goal_command(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Setting, reviewing and updating life goals, plainly worded."""
    from ...services.life_goals import goal_said

    said = " ".join(re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", (message or "").strip(), flags=re.I).split()).rstrip(".!?")
    if _GOALS.fullmatch(said):
        return "life_goals", {}
    m = _MILESTONE.fullmatch(said)
    if m:
        return "goal_milestone", {"goal": m.group("goal"), "title": m.group("title")}
    m = _GOAL_STATE.fullmatch(said)
    if m:
        if m.group("g1"):
            return "life_goal_status", {"goal": m.group("g1"), "status": "done"}
        verb = m.group("verb").lower()
        status = {"pause": "paused", "resume": "active", "drop": "dropped", "abandon": "dropped",
                  "cancel": "dropped", "delete": "dropped"}[verb]
        return "life_goal_status", {"goal": m.group("g2"), "status": status}
    m = _CHECKIN.fullmatch(said)
    if m:
        return "goal_checkin", {"goal": m.group("goal") or m.group("goal2"), "update": m.group("what") or m.group("what2")}
    found = goal_said(said)
    if found:
        return "set_life_goal", {"goal": found["title"], "horizon": found["horizon"]}
    return None


_PLAIN_WORDS = set("""learn save read run get become start finish build make write lose have do be go more better really
fluent good great new my a an the to of and for with by in on at before until within this next end year years month months
week weeks day days spring summer autumn fall winter january february march april may june july august september
october november december""".split())


def goal_word(title: str) -> str:
    """The word that names a goal when talking about it: "Spanish" for "Learn Spanish by next summer"."""
    words = [w.strip(".,!?:;\"'()") for w in (title or "").split()]
    named = [w for w in words if len(w) >= 3 and w.isalpha() and w.lower() not in _PLAIN_WORDS]
    if named:
        return max(named, key=len)
    if any(w.startswith(("$", "£", "€")) for w in words) or (words and words[0].lower() == "save"):
        return "savings"
    return (words[0] if words else "it").lower()


def progress_said(message: str) -> Optional[str]:
    """A plain progress statement ("I saved $300") -- claimed only if a goal fits it."""
    said = " ".join((message or "").strip().rstrip(".!").split())
    return said if _PROGRESS.fullmatch(said) and not said.endswith("?") else None


def classify(text: str) -> Tuple[Optional[str], str]:
    """(kind, what to keep) for a capture, or (None, text) if it isn't one."""
    said = " ".join((text or "").strip().split()) if "\n" not in (text or "") else (text or "").strip()
    for kind, pattern in _CAPTURE:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        body = next((v for k, v in m.groupdict().items() if v), "").strip()
        if not body:
            continue
        if kind == "todo_said":
            if body.endswith("?"):
                return None, text
            return "todo", body[:1].upper() + body[1:]
        return kind, body
    return None, text


def brain_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    raw = (message or "").strip()
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", raw, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    one_line = " ".join(said.split()).rstrip(".!")
    m = _RHYTHM.fullmatch(one_line.rstrip("?"))
    if m and (m.group("off") or m.group("at") or re.match(r"(?:send|turn\s+on|start)", one_line, re.I)):
        which = m.group("which").split()[0].lower()
        return "brain_rhythm", {"which": which, "on": not bool(m.group("off")), "at": (m.group("at") or "").strip()}
    for which, pattern in _BRIEF:
        if pattern.fullmatch(one_line.rstrip("?")):
            return "brain_brief", {"which": which}
    if _LOOPS.fullmatch(one_line.rstrip("?")):
        return "open_loops", {}
    goal = goal_command(one_line)
    if goal is not None:
        return goal
    m = _RECALL.fullmatch(one_line.rstrip("?"))
    if m:
        return "ask_brain", {"question": one_line}
    kind, body = classify(said)
    if kind == "dump":
        return "capture", {"text": body, "kind": "dump"}
    if kind:
        return "capture", {"text": body, "kind": kind}
    return None


def done_said(message: str) -> Optional[Tuple[str, str]]:
    """('done'|'drop', what) -- only worth claiming if an open loop matches."""
    said = " ".join(re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", (message or "").strip(), flags=re.I).split()).rstrip(".!")
    m = _DONE.fullmatch(said)
    if m:
        return "done", next(v for v in m.groupdict().values() if v)
    m = _DROP.fullmatch(said)
    if m:
        return "drop", m.group("a")
    return None


def _brain(ctx):
    return ctx.get("brain")


def register(registry: ToolRegistry) -> None:
    register_goals(registry)

    @registry.add(
        "capture",
        "Put something in the owner's second brain at once: a note, an idea, a to-do (which becomes an open "
        "loop, and a reminder if a time is said), a journal line, or a brain dump of many. 'note: …', 'idea: …', "
        "'I need to email the landlord tomorrow at 3', 'brain dump: …'.",
        {"type": "object", "properties": {
            "text": {"type": "string"},
            "kind": {"type": "string", "enum": ["note", "idea", "todo", "journal", "dump"]},
        }, "required": ["text"]},
        permission="memory.write",
        category="note notes capture idea todo to-do journal brain dump remember jot write down",
    )
    async def capture(ctx, text: str, kind: str = "note"):
        brain = _brain(ctx)
        if brain is None:
            return fail("The second brain isn't available here.")
        source = ctx.get("conversation_id") or ""
        try:
            if kind == "dump":
                made = await brain.dump(text, source)
                counts = {k: sum(1 for m in made if m["kind"] == k) for k in ("todo", "idea", "note", "journal")}
                names = {"todo": "to-do", "idea": "idea", "note": "note", "journal": "journal line"}
                said = ", ".join(f"{n} {names[k]}{'s' if n != 1 else ''}" for k, n in counts.items() if n)
                return ok({"made": made}, f"🧠 Took {len(made)} thought{'s' if len(made) != 1 else ''} out of your "
                                          f"head: {said}.")
            made = await brain.capture(text, kind, source)
        except ValueError as exc:
            return fail(str(exc))
        said = {"note": "🧠 Noted", "idea": "💡 Idea saved", "todo": "📋 Added to your plate",
                "journal": "📓 Added to today's journal"}[made["kind"]]
        extra = []
        if made.get("reminder"):
            extra.append(f"I'll remind you {made['reminder'].get('next_said', '')}".rstrip())
        if made.get("links"):
            extra.append("linked to " + ", ".join(made["links"]))
        return ok(made, f"{said}: “{made['note'].get('title') if made['kind'] != 'journal' else text[:80]}”"
                        + (f". {'; '.join(extra)}." if extra else "."))

    @registry.add(
        "ask_brain",
        "Answer from the owner's own second brain -- their notes, ideas, to-dos, lasting memories, what they've "
        "said to JARVIS before, checklists and research: 'what did I say about Sam's birthday?', 'what was that "
        "app idea?'. Says when, and where it came from.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
        category="brain recall remember what did i say notes search find idea memory past",
        timeout=180.0,
    )
    async def ask_brain(ctx, question: str):
        brain = _brain(ctx)
        if brain is None:
            return fail("The second brain isn't available here.")
        found = await brain.ask(question)
        if not found["items"]:
            return ok(found, "I don't have anything on that in your notes, to-dos, memories or past "
                             "conversations. Say “note: …” next time and it'll be there.")
        if found["answer"]:
            return ok(found, found["answer"])
        rows = [f"- ({i['when'][:10]}, {i['kind']}) {i['text'][:160]}" for i in found["items"][:6]]
        return ok(found, "From your brain:\n" + "\n".join(rows))

    @registry.add(
        "open_loops",
        "Everything the owner has said they need to do and hasn't done yet: 'what's on my plate?'.",
        {"type": "object", "properties": {}},
        category="todo to-do tasks open loops plate need to do list",
    )
    async def open_loops(ctx):
        brain = _brain(ctx)
        if brain is None:
            return fail("The second brain isn't available here.")
        loops = await brain.open_loops()
        if not loops:
            return ok({"loops": []}, "Your plate is clear. Say “I need to …” to add something.")
        from ...services.brain import _when

        rows = [f"- {l['text']}" + (f" (due {_when(l['due_at'])})" if l["due_at"] else "") for l in loops[:20]]
        return ok({"loops": loops}, f"On your plate ({len(loops)}):\n" + "\n".join(rows)
                  + "\n\nSay “done with …” when one's finished.")

    @registry.add(
        "close_loop",
        "Mark one of the owner's open to-dos done (or drop it): 'done with the landlord email', 'drop the gym one'.",
        {"type": "object", "properties": {
            "what": {"type": "string"}, "drop": {"type": "boolean"},
        }, "required": ["what"]},
        category="todo to-do done finished complete drop open loop",
    )
    async def close_loop(ctx, what: str, drop: bool = False):
        brain = _brain(ctx)
        if brain is None:
            return fail("The second brain isn't available here.")
        loop = await brain.find_loop(what)
        if loop is None:
            loops = await brain.open_loops(8)
            names = "; ".join(f"“{l['text'][:50]}”" for l in loops)
            return fail(f"Which one? On your plate: {names}." if loops else "Your plate is already clear.")
        await brain.close_loop(loop["id"], "dropped" if drop else "done")
        left = len(await brain.open_loops(200))
        return ok(loop, (f"🗑️ Dropped “{loop['text']}”." if drop else f"✅ Done: “{loop['text']}”.")
                  + (f" {left} still on your plate." if left else " Your plate is clear."))

    @registry.add(
        "brain_brief",
        "The owner's morning brief, evening wrap-up or weekly review, now: 'good morning', 'wrap up my day', "
        "'weekly review'. Built from their calendar, reminders, to-dos, loops, notes and activity.",
        {"type": "object", "properties": {"which": {"type": "string", "enum": ["morning", "evening", "weekly"]}},
         "required": ["which"]},
        category="brief briefing morning evening wrap up day week review summary good morning good night",
        timeout=120.0,
    )
    async def brain_brief(ctx, which: str = "morning"):
        brain = _brain(ctx)
        if brain is None:
            return fail("The second brain isn't available here.")
        text = await {"morning": brain.morning, "evening": brain.evening, "weekly": brain.weekly}[which]()
        return ok({"which": which}, text)

    @registry.add(
        "brain_rhythm",
        "Turn the automatic morning brief, evening wrap-up or weekly review on or off, or move its time: "
        "'send my morning brief at 7', 'stop the evening wrap-up'.",
        {"type": "object", "properties": {
            "which": {"type": "string", "enum": ["morning", "evening", "weekly"]},
            "on": {"type": "boolean"}, "at": {"type": "string", "description": "e.g. '7:30am', '21:00'"},
        }, "required": ["which"]},
        category="brief morning evening weekly schedule rhythm time turn on off",
    )
    async def brain_rhythm(ctx, which: str, on: bool = True, at: str = ""):
        brain = _brain(ctx)
        if brain is None:
            return fail("The second brain isn't available here.")
        clock = _clock_of(at) if at else ""
        if at and not clock:
            return fail(f"I couldn't read the time “{at}”.")
        if which == "weekly" and clock:
            clock = f"sun {clock}"
        item = await brain.set_rhythm(which, on, clock)
        name = {"morning": "morning brief", "evening": "evening wrap-up", "weekly": "weekly review"}[which]
        if not item["on"]:
            return ok(item, f"Stopped the {name}. Say “send my {name} at 8” to bring it back.")
        return ok(item, f"Your {name} is on, at {item['at']}" + (" on Sundays" if which == "weekly" else " every day") + ".")


def register_goals(registry: ToolRegistry) -> None:
    from ...services.life_goals import describe

    def _goals(ctx):
        return ctx.get("life_goals")

    async def _pick(ctx, words: str):
        goals = _goals(ctx)
        if goals is None:
            return None, fail("Goals aren't available here.")
        goal = await goals.find(words)
        if goal is None:
            names = "; ".join(f"“{g['title']}”" for g in await goals.all())
            return None, fail(f"Which goal? You have: {names}." if names else
                              "You haven't set any goals. Say “my goal is to … by …”.")
        return goal, None

    @registry.add(
        "set_life_goal",
        "Set a medium- or long-term personal goal: 'my goal is to save $5,000 by December', 'long-term goal: "
        "learn Spanish by next summer', 'I want to read 24 books this year'. A number in it is tracked; otherwise "
        "a few milestones are suggested.",
        {"type": "object", "properties": {
            "goal": {"type": "string"}, "horizon": {"type": "string", "enum": ["", "medium", "long"]},
            "why": {"type": "string"},
        }, "required": ["goal"]},
        category="goal goals long term medium term aim target ambition plan year",
        timeout=120.0,
    )
    async def set_life_goal(ctx, goal: str, horizon: str = "", why: str = ""):
        goals = _goals(ctx)
        if goals is None:
            return fail("Goals aren't available here.")
        try:
            made = await goals.create(goal, horizon, why)
        except ValueError as exc:
            return fail(str(exc))
        lines = [f"🎯 New {made['horizon']}-term goal: **{made['title']}**"
                 + (f", due {made['deadline']}" if made["deadline"] else " (no date; say “…by June” to give it one)")]
        word = goal_word(made["title"])
        if made["target_value"] is not None:
            unit = made["unit"]
            money = bool(unit) and unit in "$£€"
            example = f"I saved {unit}300 toward my {word} goal" if money else f"progress on {word}: 3 more {unit}".rstrip()
            lines.append(f"I'll track it as a number: 0 of {unit if money else ''}{made['target_value']:,.0f}"
                         f"{'' if money or not unit else ' ' + unit}. Tell me as you go (“{example}”).")
        elif made["milestones"]:
            lines.append("Milestones on the way:\n" + "\n".join(f"- {m['title']} (by {m['due']})" for m in made["milestones"]))
            lines.append(f"Say “progress on {word}: …” with the one you finished.")
        return ok(made, "\n".join(lines))

    @registry.add(
        "life_goals",
        "How the owner's medium- and long-term goals are going: progress, whether each is on track for its "
        "date, and the pace needed. 'how are my goals going?'.",
        {"type": "object", "properties": {}},
        category="goals progress on track how am i doing review targets",
    )
    async def life_goals(ctx):
        goals = _goals(ctx)
        if goals is None:
            return fail("Goals aren't available here.")
        items = await goals.all()
        if not items:
            return ok({"goals": []}, "No goals yet. Say “my goal is to … by …” (medium-term) or “long-term goal: …”.")
        groups = []
        for horizon in ("medium", "long"):
            rows = [describe(g) for g in items if g["horizon"] == horizon]
            if rows:
                groups.append(f"**{horizon.capitalize()}-term**\n" + "\n".join(f"- {r}" for r in rows))
        return ok({"goals": items}, "\n\n".join(groups))

    @registry.add(
        "goal_checkin",
        "Record progress on a goal: 'I saved $300 toward my savings goal', 'progress on Spanish: finished the "
        "first course', 'I'm at 9 books'. Numbers add to it (or set it, with 'I'm at'); words tick a milestone.",
        {"type": "object", "properties": {
            "goal": {"type": "string"}, "update": {"type": "string"},
        }, "required": ["update"]},
        category="goal progress update check in saved read ran milestone toward",
    )
    async def goal_checkin(ctx, update: str, goal: str = ""):
        found = None
        goals = _goals(ctx)
        if goals is not None and goal:
            found = await goals.find(goal) or await goals.find(f"{goal} {update}")
        problem = None
        if found is None:
            found, problem = await _pick(ctx, update)
        if problem:
            return problem
        done = await _goals(ctx).check_in(found["id"], update)
        said = f"Noted on **{done['title']}**"
        if done.get("ticked"):
            said += f": milestone “{done['ticked']}” done ✅"
        elif done.get("recorded_value") is None and done.get("target_value") is not None:
            said += " (I didn't see a number in that, so it's kept as a note)"
        return ok(done, f"{said}.\n{describe(done)}" + (" 🎉 Goal reached!" if done["status"] == "done" else ""))

    @registry.add(
        "goal_milestone",
        "Add a milestone to a goal: 'add a milestone to my Spanish goal: pass the A2 test'.",
        {"type": "object", "properties": {
            "goal": {"type": "string"}, "title": {"type": "string"}, "due": {"type": "string"},
        }, "required": ["goal", "title"]},
        category="goal milestone add step",
    )
    async def goal_milestone(ctx, goal: str, title: str, due: str = ""):
        found, problem = await _pick(ctx, goal)
        if problem:
            return problem
        updated = await _goals(ctx).add_milestone(found["id"], title, due)
        return ok(updated, f"Added “{title}” to **{updated['title']}**.\n{describe(updated)}")

    @registry.add(
        "life_goal_status",
        "Mark a goal achieved, or pause, resume or drop it: 'I reached my savings goal', 'pause my Spanish goal'.",
        {"type": "object", "properties": {
            "goal": {"type": "string"}, "status": {"type": "string", "enum": ["done", "paused", "active", "dropped"]},
        }, "required": ["goal", "status"]},
        category="goal achieved done reached pause resume drop",
    )
    async def life_goal_status(ctx, goal: str, status: str):
        goals = _goals(ctx)
        if goals is None:
            return fail("Goals aren't available here.")
        found = await goals.find(goal)
        if found is None and status == "active":
            for paused in await goals.all("paused"):
                if any(w in paused["title"].lower() for w in goal.lower().split() if len(w) > 3):
                    found = paused
        if found is None:
            return fail(f"I couldn't tell which goal “{goal}” is.")
        updated = await goals.set_status(found["id"], status)
        said = {"done": f"🎉 Goal reached: **{updated['title']}**.", "paused": f"Paused **{updated['title']}**.",
                "active": f"Back on: **{updated['title']}**.", "dropped": f"Dropped **{updated['title']}**."}[status]
        return ok(updated, said)


def _clock_of(text: str) -> str:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", (text or "").strip().lower())
    if not m:
        return ""
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and hour < 12:
        hour += 12
    if m.group(3) == "am" and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else ""
