"""Automations from a plain sentence.

"When I open Spotify, set the volume to 30%", "every weekday at 8, tell me
the weather", "whenever I start playing a game, switch to gaming mode",
"when the internet drops, tell me", "when a file lands in my Downloads,
tell me", "when my CPU goes over 90%, tell me what's using it".

The sentence is read into a trigger and an action by rules, not guessed by
the model, and the owner sees exactly what was understood -- "When Spotify
opens → set the volume to 30%" -- before anything is saved. An action that
isn't one of the built-in ones runs as if the owner had said it ("tell me
the weather"), so anything JARVIS understands can be automated, and the
answer arrives as a notification.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_WHEN = r"(?:when(?:ever)?|each\s+time|every\s+time|if)"


@dataclass
class Plan:
    name: str
    says: str                                   # what was understood, in words
    kind: str                                   # "automation" | "schedule"
    trigger: Dict[str, Any] = field(default_factory=dict)
    conditions: List[Dict[str, Any]] = field(default_factory=list)
    actions: List[Dict[str, Any]] = field(default_factory=list)
    schedule: Dict[str, Any] = field(default_factory=dict)
    watch_folder: str = ""
    cooldown: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in ("name", "says", "kind", "trigger", "conditions", "actions",
                                               "schedule", "watch_folder", "cooldown")}


def _clean(text: str) -> str:
    text = " ".join((text or "").strip().rstrip(".!").replace("’", "'").split())
    text = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", text, flags=re.I)
    text = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:make|create|set\s+up|add)\s+(?:me\s+)?"
                  r"(?:an?\s+)?(?:new\s+)?(?:automation|rule|routine)\s*(?::|that|so\s+that|where|to)?\s*", "", text, flags=re.I)
    return text.strip()


def _folder(words: str) -> str:
    words = words.strip().strip('"')
    home = Path.home()
    named = {"downloads": home / "Downloads", "desktop": home / "Desktop", "documents": home / "Documents",
             "pictures": home / "Pictures", "music": home / "Music", "videos": home / "Videos"}
    key = re.sub(r"^(?:my|the)\s+", "", words.lower()).replace(" folder", "").strip()
    if key in named:
        return str(named[key])
    if re.match(r"^[a-z]:\\", words, re.I) and Path(words).is_dir():
        return words
    return ""


def trigger_of(text: str) -> Optional[Dict[str, Any]]:
    """{trigger, conditions, says, watch_folder?} for the 'when ...' part."""
    t = text.strip().lower()
    m = re.fullmatch(r"i\s+(?:open|start|launch|run)\s+(?:up\s+)?(?P<app>[\w .&'+-]{2,40})", t)
    if m:
        app = m.group("app").strip()
        return {"trigger": {"kind": "event", "event": "app.launched"},
                "conditions": [{"kind": "field", "field": "app", "op": "contains", "value": app.replace(" ", "")}],
                "says": f"When {app.title()} opens"}
    m = re.fullmatch(r"(?P<app>[\w .&'+-]{2,40}?)\s+(?:opens|starts|launches)", t)
    if m:
        app = m.group("app").strip()
        return {"trigger": {"kind": "event", "event": "app.launched"},
                "conditions": [{"kind": "field", "field": "app", "op": "contains", "value": app.replace(" ", "")}],
                "says": f"When {app.title()} opens"}
    m = re.fullmatch(r"(?:i\s+close\s+(?P<app1>[\w .&'+-]{2,40})|(?P<app2>[\w .&'+-]{2,40}?)\s+(?:closes|quits|exits))", t)
    if m:
        app = (m.group("app1") or m.group("app2")).strip()
        return {"trigger": {"kind": "event", "event": "app.closed"},
                "conditions": [{"kind": "field", "field": "app", "op": "contains", "value": app.replace(" ", "")}],
                "says": f"When {app.title()} closes"}
    m = re.fullmatch(r"(?P<app>[\w .&'+-]{2,40}?)\s+crash(?:es)?", t)
    if m:
        app = m.group("app").strip()
        cond = [] if app in ("an app", "any app", "something", "a program") else \
            [{"kind": "field", "field": "app", "op": "contains", "value": app.replace(" ", "")}]
        return {"trigger": {"kind": "event", "event": "app.crashed"}, "conditions": cond,
                "says": f"When {app} crashes"}
    if re.fullmatch(r"i\s+(?:go\s+idle|step\s+away|walk\s+away|leave(?:\s+(?:my|the)\s+(?:pc|computer|desk))?|am\s+away|go\s+afk)", t):
        return {"trigger": {"kind": "event", "event": "awareness.idle"}, "conditions": [], "says": "When you step away"}
    if re.fullmatch(r"i\s+(?:come\s+back|get\s+back|return|am\s+back)(?:\s+to\s+(?:my|the)\s+(?:pc|computer|desk))?", t):
        return {"trigger": {"kind": "event", "event": "awareness.active"}, "conditions": [], "says": "When you come back"}
    if re.fullmatch(r"i\s+first\s+(?:use|get\s+on|sit\s+down\s+at|start|turn\s+on|log\s+(?:in|on)(?:\s*to)?)\s+(?:my|the)\s+"
                    r"(?:pc|computer|desktop|laptop)(?:\s+(?:each|every)\s+(?:day|morning)|\s+in\s+the\s+mornings?)?", t):
        return {"trigger": {"kind": "event", "event": "awareness.first_today"}, "conditions": [],
                "says": "The first time you're at the PC each day"}
    if re.fullmatch(r"i\s+start\s+(?:playing(?:\s+a\s+game)?|a\s+game|gaming)", t):
        return {"trigger": {"kind": "event", "event": "gaming.started"}, "conditions": [], "says": "When you start a game"}
    if re.fullmatch(r"i\s+(?:stop|finish|quit)\s+(?:playing|gaming|a\s+game)", t):
        return {"trigger": {"kind": "event", "event": "gaming.ended"}, "conditions": [], "says": "When you stop playing"}
    if re.fullmatch(r"(?:the\s+)?(?:internet|wi-?fi|network|connection)\s+(?:goes\s+down|drops|disconnects|cuts\s+out|is\s+down)", t):
        return {"trigger": {"kind": "event", "event": "network.offline"}, "conditions": [], "says": "When the internet drops"}
    if re.fullmatch(r"(?:the\s+)?(?:internet|wi-?fi|network|connection)\s+(?:comes\s+back|is\s+back|reconnects)", t):
        return {"trigger": {"kind": "event", "event": "network.online"}, "conditions": [], "says": "When the internet comes back"}
    m = re.fullmatch(r"(?:a|any)\s+(?:new\s+)?file\s+(?:is\s+added|appears|lands|is\s+saved|arrives|shows\s+up)\s+"
                     r"(?:in|to|on)\s+(?P<folder>.+)", t)
    if m:
        folder = _folder(text.strip()[m.start("folder"):])
        if not folder:
            return None
        return {"trigger": {"kind": "event", "event": "file.changed"},
                "conditions": [{"kind": "field", "field": "folder", "op": "eq", "value": folder}],
                "says": f"When a file appears in {Path(folder).name}", "watch_folder": folder}
    m = re.fullmatch(r"(?:my\s+|the\s+)?(?P<metric>cpu|memory|ram|gpu)(?:\s+(?:use|usage|load))?\s+(?:goes|is|gets)\s+"
                     r"(?:above|over|past|higher\s+than)\s+(?P<n>\d{1,3})\s*%?", t)
    if m:
        metric = {"ram": "mem", "memory": "mem"}.get(m.group("metric"), m.group("metric"))
        return {"trigger": {"kind": "metric", "metric": metric, "op": "above", "value": int(m.group("n"))},
                "conditions": [], "says": f"When {m.group('metric').upper()} goes over {m.group('n')}%", "cooldown": 900}
    if re.fullmatch(r"(?:a|my|any)\s+(?:task|research|project|job|build)\s+(?:finishes|is\s+done|completes|ends)", t):
        return {"trigger": {"kind": "event", "event": "task.completed"}, "conditions": [], "says": "When a task finishes"}
    return None


def action_of(text: str) -> Optional[Dict[str, Any]]:
    """{action, says} for the 'do ...' part."""
    t = " ".join(text.strip().rstrip(".!").split())
    low = t.lower()
    m = re.fullmatch(r"(?:set|turn|put)\s+(?:the\s+)?volume\s+(?:to|at)\s+(?P<n>\d{1,3})\s*%?", low)
    if m:
        n = max(0, min(100, int(m.group("n"))))
        return {"action": {"kind": "run_tool", "tool": "volume_control", "arguments": {"action": "set", "amount": n}},
                "says": f"set the volume to {n}%"}
    if re.fullmatch(r"(?:mute|silence)(?:\s+(?:the\s+)?(?:volume|sound|audio|pc|computer))?", low):
        return {"action": {"kind": "run_tool", "tool": "volume_control", "arguments": {"action": "mute"}},
                "says": "mute the sound"}
    m = re.fullmatch(r"(?:switch|go|change|turn)\s+(?:to|on|into)\s+(?P<mode>\w+)\s+mode", low)
    if m:
        return {"action": {"kind": "set_mode", "mode": m.group("mode")}, "says": f"switch to {m.group('mode')} mode"}
    m = re.fullmatch(r"(?:open|launch|start)\s+(?P<app>[\w .&'+-]{2,40})", t, re.I)
    if m and not re.match(r"(?:a|the|my)\s+(?:timer|reminder|focus|research)", m.group("app"), re.I):
        return {"action": {"kind": "launch_app", "name": m.group("app").strip()}, "says": f"open {m.group('app').strip()}"}
    m = re.fullmatch(r"(?:say|announce)\s+(?P<words>.+)", t, re.I)
    if m:
        return {"action": {"kind": "speak", "text": m.group("words")}, "says": f"say “{m.group('words')}”"}
    m = re.fullmatch(r"(?:remind|notify|alert|ping)\s+me(?:\s+(?:to|that|about))?\s+(?P<words>.+)|tell\s+me\s+(?:to|that)\s+(?P<words2>.+)",
                     t, re.I)
    if m:
        words = m.group("words") or m.group("words2")
        return {"action": {"kind": "notify", "title": "Automation", "body": words[:1].upper() + words[1:],
                           "priority": "normal", "desktop": True},
                "says": f"notify you: “{words}”"}
    if re.fullmatch(r"(?:tell|notify|alert|ping|let)\s+me(?:\s+know)?", low):
        return {"action": {"kind": "notify", "title": "Automation", "body": "{event}", "priority": "normal",
                           "desktop": True}, "says": "tell you"}
    if len(t) >= 4:
        # Anything else JARVIS understands, as if the owner said it.
        return {"action": {"kind": "command", "text": t}, "says": f"do “{t}” and tell you the answer"}
    return None


def parse(sentence: str) -> Optional[Plan]:
    """The automation a sentence describes, or None if it doesn't describe one."""
    from ..scheduler.phrases import parse as parse_time

    text = _clean(sentence)
    if not text:
        return None
    text, ask_first = _asks_first(text)
    plan = _parse(text, parse_time)
    if plan is None or not ask_first:
        return plan
    # "..., but ask me first": an approval step (Discord and the screen) before it does anything.
    first = plan.actions[0] if plan.actions else {}
    doing = (first.get("text") if first.get("kind") == "command" else "") or plan.says.split(" → ", 1)[-1]
    approve = {"kind": "approve", "question": f"{doing[:1].upper()}{doing[1:]} now?"}
    plan.actions = [approve, *plan.actions]
    plan.says = f"{plan.says} (after asking you)"
    plan.name = plan.says[:80]
    return plan


# "..., but ask me first" / "ask me first, then ..." / "check with me before"
_ASK_FIRST = re.compile(r"\s*,?\s*(?:but\s+|and\s+)?(?:ask|check\s+with)\s+me\s+(?:first|before(?:hand)?)\b"
                        r"\s*,?\s*(?:(?:and\s+)?then\s+)?", re.I)


def _asks_first(text: str) -> Tuple[str, bool]:
    if not _ASK_FIRST.search(text):
        return text, False
    out = _ASK_FIRST.sub(", ", text).strip(" ,")
    return re.sub(r"\s*,\s*(?:,\s*)+", ", ", out), True


def _parse(text: str, parse_time) -> Optional[Plan]:
    # "When X, do Y" / "Do Y when X"
    m = re.fullmatch(rf"{_WHEN}\s+(?P<cond>.+?)\s*,\s*(?:then\s+)?(?P<act>.+)", text, re.I) or \
        re.fullmatch(rf"(?P<act>.+?)\s+{_WHEN}\s+(?P<cond>.+)", text, re.I)
    if m:
        trigger = trigger_of(m.group("cond"))
        action = action_of(m.group("act"))
        if trigger is None or action is None:
            return None
        if trigger["trigger"].get("event") == "file.changed" and action["action"].get("body") == "{event}":
            action["action"]["body"] = "A new file arrived in " + Path(trigger.get("watch_folder", "")).name
        elif action["action"].get("body") == "{event}":
            action["action"]["body"] = trigger["says"] + "."
        says = f"{trigger['says']} → {action['says']}"
        return Plan(name=says[:80], says=says, kind="automation", trigger=trigger["trigger"],
                    conditions=trigger["conditions"], actions=[action["action"]],
                    watch_folder=trigger.get("watch_folder", ""), cooldown=trigger.get("cooldown", 60))
    # "Every weekday at 8, tell me the weather" / "Tell me the weather every weekday at 8"
    m = re.fullmatch(r"(?P<when>(?:every|each)\s+[^,]+?|daily(?:\s+at\s+[^,]+)?|weekly(?:\s+on\s+[^,]+)?)\s*,\s*(?P<act>.+)", text, re.I) or \
        re.fullmatch(r"(?P<act>.+?)\s+(?P<when>(?:every|each)\s+.+|daily(?:\s+at\s+.+)?)", text, re.I)
    if m:
        when = parse_time(m.group("when"))
        action = action_of(m.group("act"))
        if when is None or when.kind not in ("cron", "interval") or action is None:
            return None
        if action["action"].get("body") == "{event}":
            return None
        says = f"{(when.says or m.group('when')).rstrip('.')[:1].upper() + (when.says or m.group('when')).rstrip('.')[1:]} → {action['says']}"
        return Plan(name=says[:80], says=says, kind="schedule", actions=[action["action"]],
                    schedule={"kind": when.kind, "cron": when.cron, "interval_seconds": when.interval_seconds})
    return None


async def save(plan: Plan, services: Dict[str, Any]) -> Dict[str, Any]:
    """Make it real: an automation (with its folder watched) or a schedule."""
    if plan.kind == "schedule":
        scheduler = services["scheduler"]
        action = plan.actions[0] if len(plan.actions) == 1 else {"kind": "sequence", "actions": plan.actions}
        return await scheduler.create(plan.name, action, kind=plan.schedule["kind"], cron=plan.schedule.get("cron", ""),
                                      interval_seconds=plan.schedule.get("interval_seconds", 0))
    if plan.watch_folder:
        watchers = services.get("watchers")
        if watchers is not None:
            await watchers.watch_folder(plan.watch_folder)
    engine = services["automations"]
    return await engine.create(plan.name, plan.trigger, plan.actions, plan.conditions,
                               description=f"Made from: {plan.says}", cooldown=plan.cooldown)
