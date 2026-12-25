"""Requests with more than one thing in them, and wishes that aren't orders.

**Steps.** "Look at Best Buy PCs, find the best ones under 2,000. Once you are
done, email the results to Sam" is two jobs. Handed to the model whole, the
small local model searched, answered, and stopped: the email was never sent
and nothing said so. Here a request is split where the owner chained one job
onto another ("then", "once you're done", "after that", ". Email ...", "and
send ..."), each step is done in order, and each step that names a command is
checked off only when that command really ran. A step that still hasn't run
at the end is said plainly ("Not done: ..."), never dropped.

Splitting is deliberately conservative: "remind me to call Mum and email Dad"
is one reminder, "eggs, milk and bread" is one list, "if it rains then remind
me" is one condition.

**Wishes.** "It's getting annoying having to open Discord every time" isn't an
order to open Discord. It's a problem JARVIS might solve -- so it offers one
specific thing it can do, and waits for a yes.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# A job word starting a step: what the owner asks JARVIS to do.
ACTION = (r"(?:e-?mail|send|text|message|dm|forward|reply|remind|tell|save|add|put|note|log|open|launch|close|"
          r"play|pause|skip|resume|start|stop|set|turn|switch|make|create|build|write|draft|schedule|book|"
          r"call|post|share|delete|remove|move|copy|rename|check|read|summari[sz]e|research|look\s+(?:up|into|at)|"
          r"find|search|show|list|download|install|run|translate|convert|calculate|plan|order|mute|unmute|lock|"
          r"clear|reset|mark|tick|uncheck|organi[sz]e|tidy|compare|go|"
          # 3.0 (the owner, 2026-12-24, "activate the virtual desk and use my hand as the mouse" did only the desk):
          # these start a job of their own too. "Use" only as the hand, not "...and use bullet points".
          r"activate|deactivate|enable|disable|use\s+(?:my\s+hands?|my\s+fingers?|the\s+hand\s+track(?:ing|er)))")

# Strong joins: always a new step (unless inside a condition).
_STRONG = re.compile(
    r"(?:[,.;!]\s*|\s+)(?:and\s+)?(?:"
    r"then|after\s+that|afterwards|next|"
    r"once\s+(?:you(?:'re|\s+are|'ve|\s+have)\s+)?(?:done|finished)(?:\s+with\s+(?:that|it))?|"
    r"when\s+(?:you(?:'re|\s+are|'ve|\s+have)\s+)?(?:done|finished)(?:\s+with\s+(?:that|it))?|"
    r"also"
    r")\s*,?\s+", re.I)
# Weak joins: a new step only when a job word follows. Not a bare comma: "look at
# Best Buy PCs, find the best ones" is one job.
_WEAK = re.compile(r"(?:,?\s+and\s+|[.!;]\s+)(?=(?:please\s+)?" + ACTION + r"\b)", re.I)
# Openers whose own words may contain "and" or "then": the whole thing is one request.
_ONE_PIECE = re.compile(r"^\s*(?:please\s+)?(?:remind\s+me|tell\s+me\s+to|i\s+need\s+to|i\s+have\s+to|"
                        r"i've\s+got\s+to|note|idea|brain\s+dump|to-?do|todo)\b", re.I)
# A list's items may be joined by "and" ("add butter and eggs to my list"); only
# a strong join ("..., then remind me") starts another job.
_LIST_PIECE = re.compile(r"^\s*(?:please\s+)?(?:make\s+(?:a|my|me\s+a)\s+[\w ]{0,30}?list|add\s+.+?\s+to\s+(?:my|the)\s+"
                         r"[\w ]{0,30}?list)\b", re.I)
# "In the test pad, put Ada in the Name box and press Say hello": one job in one
# app, done by looking and acting until it's finished -- not two requests.
_APP_JOB = re.compile(r"^\s*(?:please\s+)?(?:(?:in|on|using)\s+(?:my\s+|the\s+)?[\w.&'+-]+(?:\s+[\w.&'+-]+){0,3},"
                      r"|use\s+(?:my\s+|the\s+)?(?:[\w.&'+-]+\s+){0,3}[\w.&'+-]+\s+to\b)", re.I)
# "Split my workout into leg day, arm day, chest and back, and add some more": one job.
_SPLIT_JOB = re.compile(r"\b(?:split|divide|break\s+up|separate)\b.+\binto\b", re.I)
_CONDITION = re.compile(r"\b(?:if|unless|whenever|every\s+time)\b", re.I)
# "Get my agents to find what's slowing my PC and look up fixes": one job for the agents, whose
# Core splits it itself. Split here, the first half went to the wrong command and no agent saw it.
_TEAM_JOB = re.compile(
    r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)*(?:get|have|ask|let|tell|use|send|put)\s+(?:my|the|your|all\s+the)\s+"
    r"agents\s+(?:to\s+|on\s+|onto\s+|work(?:ing)?\s+on\s+|together\s+(?:to|on)\s+)?(?P<job>.{6,})$"
    r"|^\s*(?:hey\s+|ok\s+)?(?:my\s+)?agents\s*[,:]\s*(?P<job2>.{6,})$", re.I)
_AGENT_NAMES = {"developer": "developer", "dev": "developer", "coder": "developer", "coding": "developer",
                "research": "research", "researcher": "research", "computer": "computer", "pc": "computer",
                "memory": "memory", "manager": "manager", "planner": "manager", "core": "core"}
_ONE_AGENT_JOB = re.compile(
    r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)*(?:get|have|ask|let|tell|use|send|put)\s+(?:my|the|your)\s+"
    r"(?P<agent>" + "|".join(_AGENT_NAMES) + r")\s+agent\s+(?:to\s+|on\s+|onto\s+|work(?:ing)?\s+on\s+)?"
    r"(?P<job>.{6,})$", re.I)


def agent_job(message: str) -> Optional[Tuple[str, str]]:
    """("team", job) or (agent, job) when the request is addressed to JARVIS's agents, else None."""
    text = " ".join((message or "").split()).rstrip(" .!")
    one = _ONE_AGENT_JOB.match(text)
    if one:
        return _AGENT_NAMES[one.group("agent").lower()], one.group("job").strip(" :,")
    team = _TEAM_JOB.match(text)
    if team:
        return "team", (team.group("job") or team.group("job2") or "").strip(" :,")
    return None
# Refers to what an earlier step found: "email the results", "send it to Sam".
_REFERS_BACK = re.compile(r"\b(?:it(?!'s|\s+is|\s+(?:going\s+to\s+|gonna\s+|supposed\s+to\s+)?(?:be\s+)?"
                          r"(?:rain|snow|storm|hail|drizzl|sunny|cloudy|windy|cold|hot|warm|freezing|wet)\w*)|them|that|those|this|these|the\s+(?:results?|findings?|list|answer|summary|"
                          r"report|links?|info(?:rmation)?|details|best\s+ones?|ones?|picks?))\b", re.I)


# "Go through my email, and check for anything from Apple": where to look, then what to look for -- one
# request. Split, the second half ran on its own and the 3D print check answered it.
_LOOK_IN = re.compile(r"^(?:please\s+)?(?:go\s+(?:through|into|over|to|on)|look\s+(?:through|in|into|at|over)|check|"
                      r"search|scan|open|read|pull\s+up|dig\s+through|comb\s+through|skim|bring\s+up)\b", re.I)
_LOOK_FOR = re.compile(r"^(?:please\s+)?(?:tell\s+me|let\s+me\s+know|show\s+me|give\s+me|see\s+(?:if|whether|what|when|how)|"
                       r"check\s+(?:for|if|whether|on|that)|find|look\s+for|search\s+(?:for|it)|write|type|list|"
                       r"read\s+me|count|how\s+(?:many|much|long))\b", re.I)
# "...and show me before sending": how the step before it is done, never a step of its own.
_HOLD_BACK = re.compile(r"^(?:please\s+)?(?:(?:show|let)\s+me\s+(?:see\s+)?(?:it\s+|them\s+|the\s+draft\s+)?(?:first|before)|"
                        r"(?:but\s+)?(?:don'?t|do\s+not|never)\s+send|wait\s+(?:for\s+me\s+)?before\s+sending|"
                        r"(?:just\s+)?(?:keep\s+it\s+(?:as\s+)?a\s+draft|draft\s+(?:it\s+)?only))\b", re.I)
# "What's the weather tomorrow and what's on my calendar": two questions, each answered.
_QUESTION = (r"(?:what(?:'?s|\s+is|\s+are|\s+about|\s+time|\s+day|\s+date)|how(?:'?s|\s+is|\s+are|\s+many|\s+much|\s+long)|"
             r"when(?:'?s|\s+is|\s+are)|"
             r"where(?:'s|\s+is|\s+are)|who(?:'s|\s+is)|is\s+there|are\s+there|do\s+i\s+have|have\s+i\s+got)\b")
_QUESTION_JOIN = re.compile(r",?\s+and\s+(?=" + _QUESTION + ")", re.I)
# "What's on my calendar today and is it going to rain": a yes/no question is a whole question too (2.1.1).
_ASKS = (r"(?:what|how|when|where|who|which|why)\b|(?:is|are|was|were|will|would|can|could|should)\s+(?:it|i|we|you|"
         r"there|they|he|she|my|your|our|the|this|that|any)\b|(?:do|does|did)\s+(?:i|we|you|they|he|she|it|my|your|our)\b")
_AND_ASKS = re.compile(r",?\s+and\s+(?=" + _ASKS + ")", re.I)


def holds_back(text: str) -> bool:
    """The request says not to send yet: "...and show me before sending"."""
    return any(_HOLD_BACK.match(part) for part in re.split(r",?\s+(?:and|but)\s+|[,;]\s*", text or "") if part)


# Commands that send something out of the PC. "...and show me before sending" takes them away for that request.
SENDING_TOOLS = frozenset({
    "send_email", "send_mail_reply", "send_draft", "discord_notify", "discord_send_project", "send_photo", "send_file_to_device",
    "send_screenshot", "send_images_to_phone", "send_built_app_to_device", "send_project_overnight",
})
DRAFT_ONLY = ("The owner wants to see it before anything goes out. Write it as a draft only (draft_message never "
              "sends) and show it to them in full. Don't send, post or forward anything, and never say it was sent.")


def without_sending(tools: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    """The tool list with nothing that sends: for a request that says to show it first."""
    if tools is None:
        return None
    return [t for t in tools if not (isinstance(t, dict) and t.get("name") in SENDING_TOOLS)]


_OPENED = re.compile(r"^(?:open|launch|start|run|go\s+to|pull\s+up|bring\s+up|switch\s+to)\s+(?:up\s+)?(?:the\s+|my\s+)?"
                     r"(?P<where>[\w.' -]{2,40}?)(?:\s+(?:app|website|site|page|window))?$", re.I)
_TYPED = re.compile(r"^(?:write|type|put|enter|paste)\b|^(?:search(?:\s+for)?|look\s+up|look\s+for|find)\b", re.I)
_SITES = re.compile(r"\.|\b(?:youtube|google|amazon|ebay|reddit|wikipedia|netflix|twitch|spotify|github|bing|duckduckgo)\b", re.I)


def with_context(step: str, done: Sequence[Tuple[str, str]]) -> str:
    """A later step, with what the earlier ones set up: after "open notepad", "write hello world" is "write
    hello world in notepad"; after "go to youtube", "search for lofi" is "search for lofi on youtube". A step
    that already says where is left alone."""
    if not done or not _TYPED.match(step or "") or re.search(r"\b(?:in|on|into|at)\s+(?:the\s+|my\s+)?\w", step):
        return step
    opened = _OPENED.match(done[-1][0].strip(" .!?"))
    if opened is None:
        return step
    where = opened.group("where").strip()
    return f"{step} {'on' if _SITES.search(where) else 'in'} {where}"


def _together(steps: List[str]) -> List[str]:
    """Rejoin halves that are one request: where to look and what to look for, or a step and how it's done."""
    joined: List[str] = []
    for step in steps:
        if joined and (_HOLD_BACK.match(step) or (
                _LOOK_IN.match(joined[-1]) and _LOOK_FOR.match(step) and len(joined[-1].split()) <= 9)):
            joined[-1] = f"{joined[-1]} and {step}"
        else:
            joined.append(step)
    return joined


def _pieces(text: str, pattern: "re.Pattern") -> List[str]:
    return [piece.strip(" ,.;") for piece in pattern.split(text) if piece and piece.strip(" ,.;")]


# "What's the weather tomorrow and my calendar": two things asked for by name, each its own step,
# with the time said once ("tomorrow") going to the ones it fits.
_THINGS = {
    "weather": ("what's the weather", True), "forecast": ("what's the weather", True),
    "calendar": ("what's on my calendar", True), "schedule": ("what's on my calendar", True),
    "agenda": ("what's on my calendar", True), "meetings": ("what meetings do I have", True),
    "appointments": ("what's on my calendar", True), "plans": ("what's on my calendar", True),
    "email": ("any new emails", False), "emails": ("any new emails", False), "inbox": ("any new emails", False),
    "mail": ("any new emails", False), "messages": ("any new messages", False),
    "reminders": ("what are my reminders", True), "tasks": ("what's on my plate", True),
    "to-do list": ("what's on my to-do list", False), "todo list": ("what's on my to-do list", False),
    "to do list": ("what's on my to-do list", False), "news": ("what's the news", False),
    "headlines": ("what's the news", False), "notifications": ("any notifications", False),
    "countdowns": ("show my countdowns", False), "goals": ("how are my goals going", False),
}
_THING = "|".join(sorted((re.escape(t) for t in _THINGS), key=len, reverse=True))
_WHEN = (r"(?:today|tonight|tomorrow(?:\s+(?:morning|afternoon|evening|night))?|this\s+(?:morning|afternoon|evening|"
         r"week|weekend)|next\s+week|on\s+(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:for|on)\s+(?:today|tomorrow|"
         r"the\s+week|the\s+weekend))")
_BARE_THING = re.compile(rf"(?:(?P<asked>what(?:'?s|\s+is|\s+are)\s+)?(?:on\s+)?(?:my|the|today'?s|tomorrow'?s)\s+)?"
                         rf"(?P<thing>{_THING})(?:\s+(?P<when>{_WHEN}))?", re.I)
_THINGS_LEAD = re.compile(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:(?:what(?:'?s|\s+is|\s+are)|how(?:'?s|\s+is|\s+are)|"
                          r"tell\s+me|give\s+me|show\s+me|read\s+me|get\s+me|check|read|show)\s+)?(?:about\s+)?", re.I)


def _things_asked(text: str) -> Optional[List[str]]:
    """ "what's the weather tomorrow and my calendar" -> ["what's the weather tomorrow",
    "what's on my calendar tomorrow"]; None unless every part is one of _THINGS."""
    body = text[_THINGS_LEAD.match(text).end():].strip(" ?.!")
    parts = [p.strip(" ?.!,") for p in re.split(r"\s*,\s*(?:and\s+)?(?:also\s+)?|\s+and\s+(?:also\s+)?|\s+plus\s+", body)
             if p.strip(" ?.!,")]
    if len(parts) < 2:
        return None
    found = []
    for part in parts:
        m = _BARE_THING.fullmatch(part)
        if m is None:
            return None
        found.append((m.group("thing").lower(), (m.group("when") or "").strip(), bool(m.group("asked"))))
    times = {when.lower() for _, when, _ in found if when}
    shared = next((when for _, when, _ in found if when), "") if len(times) == 1 else ""
    steps: List[str] = []
    earlier = ""
    for thing, when, asked in found:
        words, timed = _THINGS[thing]
        said_here = when
        # "...and my calendar" takes the time said once; "...and what's on my calendar", asked on its own, takes
        # the day an earlier question named (2.1.1: it went to today's calendar after "the weather tomorrow").
        when = when or ((earlier if asked else shared) if timed else "")
        earlier = earlier or said_here
        step = f"{words} {when}".strip()
        if step not in steps:
            steps.append(step)
    return steps if len(steps) > 1 else None


def split_steps(message: str) -> List[str]:
    """The jobs in a request, in order. One job: a list of one."""
    text = " ".join((message or "").split())
    things = _things_asked(text) if text else None
    if things:
        return things
    if not text or len(text.split()) < 5:
        return [text] if text else []
    if agent_job(text) is not None:
        return [text]
    from ..services.chains import understood as makes_routine

    if makes_routine(text) is not None:
        return [text]                   # "when I say set up for homework, open ... and ...": one routine, its steps in it
    if _ONE_PIECE.match(text):
        # "remind me to call Mum and email Dad": one reminder. Only an explicit
        # "once you're done / after that" starts another job.
        strong_only = re.compile(r"(?:[,.;!]\s*|\s+)(?:and\s+)?(?:after\s+that|afterwards|once\s+(?:you(?:'re|"
                                 r"\s+are)\s+)?done|when\s+(?:you(?:'re|\s+are)\s+)?done)\s*,?\s+", re.I)
        steps = _pieces(text, strong_only)
    elif _LIST_PIECE.match(text) or _APP_JOB.match(text) or _SPLIT_JOB.search(text):
        steps = _pieces(text, _STRONG)
    else:
        steps = []
        for piece in _pieces(text, _STRONG):
            for part in _pieces(piece, _WEAK):
                for asked in (_pieces(part, _QUESTION_JOIN) if re.match(_QUESTION, part, re.I) else [part]):
                    steps += _whole_questions(asked)
        steps = _together(steps)
    # A condition keeps its "then": "if it rains then remind me" is one thing.
    if _CONDITION.search(text) and re.search(r"\bthen\b", text, re.I):
        steps = [text]
    # Never leave a scrap: a piece that isn't a job or a question of its own
    # (or is a single word) joins the one before.
    merged: List[str] = []
    for step in steps:
        if merged and (len(step.split()) < 2 or not re.match(r"(?:please\s+)?" + ACTION + r"\b", step, re.I)
                       and not re.match(r"(?:what|who|when|where|how|which|why|is|are|was|were|will|would|should|"
                                        r"can|could|do|does|did)\b", step, re.I)):
            merged[-1] = f"{merged[-1]}, {step}"
        else:
            merged.append(step)
    return merged or [text]


def _whole_questions(part: str) -> List[str]:
    """Questions joined by "and", each whole (three words or more) and the later one not about the earlier one's
    answer: one step each. "...and is it going to rain" is its own; "...and is it worth it" isn't."""
    if not re.match(_ASKS, part, re.I):
        return [part]
    for m in _AND_ASKS.finditer(part):
        left, right = part[:m.start()].strip(" ,"), part[m.end():].strip(" ,")
        if len(left.split()) >= 3 and len(right.split()) >= 3 and not refers_back(right):
            return [left] + _whole_questions(right)
    return [part]


def refers_back(step: str) -> bool:
    """This step uses what an earlier one found."""
    return bool(_REFERS_BACK.search(step or ""))


# Steps that can be checked off: one of these tools has to have really run.
# Only the unmistakable ones -- a step not listed here is the model's to judge.
_CHECKABLE: List[Tuple[Tuple[str, ...], "re.Pattern"]] = [(tools, re.compile(pattern, re.I)) for tools, pattern in (
    (("send_email", "send_mail_reply"), r"^(?:please\s+)?(?:e-?mail|mail)\b.*\bto\b|^(?:please\s+)?send\b.*\bby\s+e-?mail\b"
                                        r"|^(?:please\s+)?(?:e-?mail)\s+(?:me|it|them|the)\b"),
    (("send_file_to_device", "send_photo", "send_screenshot", "discord_send_project"),
     r"^(?:please\s+)?send\b.*\bto\s+my\s+(?:phone|laptop|computer|pc|discord)\b"),
    (("send_screenshot", "take_screenshot"), r"^(?:please\s+)?(?:send\s+me\s+|take\s+)a\s+screenshot\b"),
    (("schedule_notification", "start_loop", "timer"), r"^(?:please\s+)?remind\s+me\b"),
    (("timer",), r"^(?:please\s+)?set\s+a\s+timer\b"),
    (("add_to_checklist", "make_checklist"), r"^(?:please\s+)?(?:add|put)\b.*\bto\s+(?:my|the)\s+[\w ]{2,30}?list\b"),
    (("make_checklist",), r"^(?:please\s+)?make\s+(?:a|me\s+a)\s+[\w ]{2,30}?list\b"),
    (("check_off",), r"^(?:please\s+)?(?:check|tick|mark|cross)\s+off\b"),
    (("calendar_create",), r"^(?:please\s+)?(?:add|put|schedule|book)\b.*\b(?:calendar|meeting|appointment)\b"),
    (("remember",), r"^(?:please\s+)?remember\s+(?:that\s+)?\w"),
    (("launch_app", "browser_open", "chrome_open"), r"^(?:please\s+)?(?:open|launch|start\s+up)\s+(?!a\b|an\b|the\s+door)\w"),
    (("close_app",), r"^(?:please\s+)?(?:close|quit|exit)\s+\w"),
    (("volume_control",), r"\bvolume\b"),
    (("spotify_play", "media_control"), r"^(?:please\s+)?play\s+(?:my|some|the)\b"),
    (("research_topic", "deep_research", "quick_research"), r"^(?:please\s+)?research\b"),
    (("discord_call",), r"^(?:please\s+)?call\s+me\b"),
    (("start_workout",), r"\btime\s+to\s+work\s*out\b|^(?:please\s+)?start\s+(?:my\s+|a\s+)?workout\b"),
    (("app_click",), r"^(?:please\s+)?click\b"),
    (("app_type",), r"^(?:please\s+)?type\b.*\binto\b"),
)]


def expected_tools(step: str, available: Optional[Sequence[str]] = None) -> Set[str]:
    """The commands this step plainly asks for: one of them really running checks it off.
    None: the step is the model's to judge (an answer, an explanation), and isn't checked."""
    wanted: Set[str] = set()
    for tools, pattern in _CHECKABLE:
        if pattern.search((step or "").strip()):
            wanted |= set(tools)
    if available is not None:
        wanted &= set(available)
    return wanted


def plan_context(steps: List[str], done: List[Tuple[str, str]], now: str) -> str:
    """What the model is told when the owner asked for several things: the whole
    plan, but only one step to do now. Given them all at once, the small model
    skipped the search and went straight to emailing nothing."""
    lines = ["The owner asked for these steps, in this order:"]
    lines += [f"{n}. {step}" for n, step in enumerate(steps, 1)]
    if done:
        lines.append("Already done:")
        lines += [f"- {step} -> {result}" for step, result in done]
    lines.append(f"Do ONLY this step now: “{now}”. The next step comes after it. Never say a step is done "
                 "unless its tool really ran.")
    return "\n".join(lines)


NEXT_STEP = ("Now the next step: “{step}”.{tool} Use what you found above. Reply in one or two sentences about "
             "this step only -- don't repeat what you already said.")


STEP_CHECK = ("You haven't done this part of what the owner asked yet: “{step}”. Do it now with the {tools} "
              "tool, using what you found above. If you can't, say plainly why. Then reply in one short "
              "sentence about that step only -- don't repeat what you already said.")

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_PROMISED = re.compile(r"\byou(?:'ll|\s+will|\s+should)\s+(?:now\s+)?(?:receive|get|see|find)\b|\b(?:on\s+its\s+way|"
                       r"been\s+sent|is\s+sent|went\s+out)\b"
                       r"|\bi(?:'ve|\s+have|\s+just)?\s+(?:also\s+|now\s+|already\s+|just\s+|gone\s+ahead\s+and\s+)?"
                       r"(?:sent|emailed|e-mailed|forwarded|messaged|texted|shared|added|set\s+up|created|saved|"
                       r"scheduled|opened|played|started|called|booked|ordered)\b", re.I)
_STOP = {"the", "and", "with", "that", "this", "them", "from", "your", "into", "once", "done", "results", "about",
         "then", "please", "when", "have", "what"}


def drop_false_claims(text: str, undone_steps: Sequence[str], claims) -> str:
    """The reply without its sentences saying an undone step happened: "I've also
    sent the details to sam@..." when no email was ever sent. `claims(sentence)`
    says whether a sentence claims an action."""
    keys = set()
    for step in undone_steps:
        keys |= {w.strip(".") for w in re.findall(r"[\w.@+-]+", step.lower()) if len(w) > 3 and w not in _STOP}
        if re.search(r"\be-?mail", step, re.I):
            keys |= {"email", "emailed", "inbox", "sent"}
    if not keys:
        return text
    kept_lines = []
    for line in (text or "").split("\n"):
        kept = []
        for sentence in _SENTENCE.split(line):
            words = {w.strip(".") for w in re.findall(r"[\w.@+-]+", sentence.lower())}
            if (claims(sentence) or _PROMISED.search(sentence)) and words & keys:
                continue
            kept.append(sentence)
        if kept or not line.strip():
            kept_lines.append(" ".join(kept))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept_lines)).strip()


_DIDNT = re.compile(r"\b(?:couldn'?t|can'?t|cannot|didn'?t|wasn'?t\s+able|not\s+able|failed|isn'?t\s+(?:connected|set\s+up|"
                    r"available|running)|no\s+\w+\s+(?:is|was)\s+found|sorry)\b", re.I)


def wrap_up(done: Sequence[Tuple[str, str]]) -> str:
    """2.2: the short summary after a job of several steps ("do A, B and C"): how many got done.
    Each step's own reply already says what it did; this says whether that was all of it."""
    if len(done) < 2:
        return ""
    failed = sum(1 for _, reply in done if _DIDNT.search(reply or ""))
    if not failed:
        return f"\n\nThat's all {len(done)} done." if len(done) > 2 else "\n\nBoth done."
    worked = len(done) - failed
    return (f"\n\n{worked} of {len(done)} done; the one that didn't work says why above." if failed == 1
            else f"\n\n{worked} of {len(done)} done; the others say why above.")


def not_done_note(undone: List[Tuple[str, str]]) -> str:
    """Said at the end for steps that never ran."""
    if not undone:
        return ""
    return "\n\n" + "\n".join(f"⚠️ Not done: “{step}”" + (f" — {why}" if why else "") for step, why in undone)


# -- wishes ---------------------------------------------------------------------------------
_WISH = re.compile(
    r"\b(?:it'?s\s+(?:getting\s+|so\s+|really\s+|kind\s+of\s+|kinda\s+)?(?:annoying|a\s+pain|tedious|frustrating|"
    r"tiring|a\s+hassle)|i\s+(?:hate|keep)\s+having\s+to|i\s+(?:always|keep)\s+forget(?:ting)?\s+to|"
    r"i\s+wish\s+(?:you|i|it|there\s+was)|it\s+would\s+be\s+(?:nice|great|cool|good)\s+if|"
    r"(?:every\s*time|each\s+time)\s+i\s+have\s+to|i'?m\s+(?:sick|tired)\s+of)\b", re.I)


def wish_said(message: str) -> bool:
    """A problem or a wish, not an order: "it's annoying having to open Discord every time"."""
    text = message or ""
    return bool(_WISH.search(text)) and not re.match(r"\s*(?:please\s+)?" + ACTION + r"\b", text, re.I)


WISH_CONTEXT = ("The owner is describing a problem or a wish, not giving an order, so don't do anything yet. "
                "Offer ONE specific thing you can do about it, chosen from the things you can set up listed "
                "below, saying exactly what you'd set up, as a short yes/no question. One or two sentences. "
                "If nothing below would help, say so honestly and say what would be needed.")

# Things JARVIS can set up that solve a recurring annoyance.
_SETUP_TOOLS = ("build_automation", "create_schedule", "start_loop", "schedule_notification", "discord_notify",
                "discord_servers", "discord_call_reminders", "change_setting", "set_mode", "brain_rhythm",
                "watch_topic", "launch_app", "continue_on_phone", "auto_reset_checklist", "start_project",
                "send_file_to_device", "smart_home_control")


def wish_options(registry) -> str:
    """The setting-up commands this JARVIS really has, as ways to say them."""
    from ..services.help import SECTIONS

    lines = []
    for section in SECTIONS:
        for line in section.lines:
            if line.tool in _SETUP_TOOLS and (registry is None or registry.get(line.tool) is not None):
                lines.append(f"- “{line.say}”: {line.what}")
    return "Things you can set up:\n" + "\n".join(lines[:32]) if lines else ""
