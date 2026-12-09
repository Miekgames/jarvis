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
from typing import Dict, List, Optional, Sequence, Set, Tuple

# A job word starting a step: what the owner asks JARVIS to do.
ACTION = (r"(?:e-?mail|send|text|message|dm|forward|reply|remind|tell|save|add|put|note|log|open|launch|close|"
          r"play|pause|skip|resume|start|stop|set|turn|switch|make|create|build|write|draft|schedule|book|"
          r"call|post|share|delete|remove|move|copy|rename|check|read|summari[sz]e|research|look\s+(?:up|into|at)|"
          r"find|search|show|list|download|install|run|translate|convert|calculate|plan|order|mute|unmute|lock|"
          r"clear|reset|mark|tick|uncheck|organi[sz]e|tidy|compare|go)")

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
_REFERS_BACK = re.compile(r"\b(?:it(?!'s|\s+is)|them|that|those|this|these|the\s+(?:results?|findings?|list|answer|summary|"
                          r"report|links?|info(?:rmation)?|details|best\s+ones?|ones?|picks?))\b", re.I)


def _pieces(text: str, pattern: "re.Pattern") -> List[str]:
    return [piece.strip(" ,.;") for piece in pattern.split(text) if piece and piece.strip(" ,.;")]


def split_steps(message: str) -> List[str]:
    """The jobs in a request, in order. One job: a list of one."""
    text = " ".join((message or "").split())
    if not text or len(text.split()) < 5:
        return [text] if text else []
    if agent_job(text) is not None:
        return [text]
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
            steps += _pieces(piece, _WEAK)
    # A condition keeps its "then": "if it rains then remind me" is one thing.
    if _CONDITION.search(text) and re.search(r"\bthen\b", text, re.I):
        steps = [text]
    # Never leave a scrap: a piece that isn't a job or a question of its own
    # (or is a single word) joins the one before.
    merged: List[str] = []
    for step in steps:
        if merged and (len(step.split()) < 2 or not re.match(r"(?:please\s+)?" + ACTION + r"\b", step, re.I)
                       and not re.match(r"(?:what|who|when|where|how|which|is|are|can|could|do|does)\b", step, re.I)):
            merged[-1] = f"{merged[-1]}, {step}"
        else:
            merged.append(step)
    return merged or [text]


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
