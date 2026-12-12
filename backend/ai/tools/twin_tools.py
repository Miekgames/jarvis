"""Tools for the You page (2.0 stage 10): what JARVIS has learned about the owner."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ...core.permissions import Risk
from ...core.util import truncate
from .registry import ToolRegistry, fail, ok

_SOURCE_WORDS = {
    "commands": ("command", "chat", "what i ask", "what i say", "conversation"),
    "apps": ("app", "program", "window"),
    "projects": ("project", "file", "folder", "code"),
    "calendar": ("calendar", "event", "meeting", "schedule"),
    "email": ("email", "e-mail", "mail", "inbox"),
}


def _source_of(words: str) -> Optional[str]:
    said = (words or "").lower()
    if said in _SOURCE_WORDS:
        return said
    for key, markers in _SOURCE_WORDS.items():
        if any(marker in said for marker in markers):
            return key
    return None


_FILLER = {"the", "that", "when", "and", "you", "your", "about", "usually", "with", "for", "this", "what",
           "from", "have", "has", "was", "are", "its", "into", "than", "then", "them", "they", "like", "just",
           "really", "mostly", "last", "weeks", "often", "forget", "delete", "remove", "thing", "something"}


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in _FILLER}


def _matches(items: List[Dict[str, Any]], wanted: str) -> List[Dict[str, Any]]:
    words = _words(wanted)
    if not words:
        return []
    scored = []
    for item in items:
        score = len(words & (_words(item["text"]) | _words(item["learned"])))
        if score:
            scored.append((score, item))
    if not scored:
        return []
    best = max(score for score, _ in scored)
    return [item for score, item in scored if score == best]


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "about_me",
        "What JARVIS has learned about the owner on their You page: the apps they use and when, what they "
        "ask often, their projects, calendar and email rhythms, each with where it came from; plus questions "
        "waiting for an answer and the rules they said yes to. Use for 'what have you learned about me', "
        "'what are my habits', 'what do you know about my routine'.",
        {"type": "object", "properties": {}},
        category="awareness",
    )
    async def about_me(ctx):
        twin = ctx.get("twin")
        if twin is None:
            return fail("The You page isn't running.")
        profile = await twin.profile()
        lines: List[str] = []
        about = ctx.get("about_you")
        told = await about.told() if about is not None else []
        if told:
            lines += ["You told me:", *(f"- {fact}" for fact in told), "", "What I've noticed:"]
        elif about is not None:
            lines.append("You haven't told me about yourself yet: say “get to know me” and I'll ask.")
        for source in profile["sources"]:
            if not source["learning"]:
                lines.append(f"{source['label']}: learning is switched off.")
                continue
            for item in source["items"][:6]:
                mark = " (your words)" if item["corrected"] else ""
                lines.append(f"{source['label']}: {item['text']}{mark}")
        if not any(source["items"] for source in profile["sources"]):
            lines.append("Nothing learned yet: it takes a few days of use. The You page shows it as it comes in.")
        for question in profile["questions"][:3]:
            lines.append(f"Waiting for your answer: {question['noticed']} {question['ask']}")
        for rule in profile["rules"]:
            lines.append(f"Rule you said yes to: {rule['says']}")
        return ok({"sources": [{"label": s["label"], "learning": s["learning"],
                                "items": [{"text": i["text"], "from": i["evidence"]} for i in s["items"]]}
                               for s in profile["sources"]],
                   "told": told, "questions": profile["questions"], "rules": profile["rules"]},
                  "\n".join(lines))

    @registry.add(
        "change_about_me",
        "Change what JARVIS has learned about the owner. action 'forget' deletes a learned item for good "
        "(say which, in the owner's words, as `what`); 'correct' replaces an item with the owner's own words "
        "(`what` names it, `text` is the correction); 'stop_learning' / 'start_learning' switch off or on a "
        "whole kind of learning (`what` is commands, apps, projects, calendar or email; switching off also "
        "forgets what it learned).",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["forget", "correct", "stop_learning", "start_learning"]},
            "what": {"type": "string", "description": "Which item (in the owner's words), or which kind of learning"},
            "text": {"type": "string", "description": "For correct: what's actually true, in the owner's words"},
        }, "required": ["action", "what"]},
        permission="memory.write",
        risk=Risk.LOW,
        category="awareness",
    )
    async def change_about_me(ctx, action: str, what: str, text: str = ""):
        twin = ctx.get("twin")
        if twin is None:
            return fail("The You page isn't running.")
        if action in ("stop_learning", "start_learning"):
            source = _source_of(what)
            if source is None:
                return fail("Which kind of learning: commands and chats, apps, projects and files, calendar, or email?")
            on = action == "start_learning"
            result = await twin.configure(learning={source: on})
            from ...intelligence.twin import SOURCES
            label = SOURCES[source]["label"].lower()
            if on:
                return ok(result, f"I'll learn from {label} again. Anything you deleted stays deleted.")
            return ok(result, f"I've stopped learning from {label} and forgotten what I'd learned from it "
                              f"({result.get('forgotten', 0)} item(s)). Rules you said yes to stay until you undo them.")

        profile = await twin.profile()
        items = [i for s in profile["sources"] for i in s["items"]]
        found = _matches(items, what)
        if not found:
            return fail(f"I couldn't find anything learned about “{truncate(what, 60)}”. "
                        "The You page lists everything.")
        if len(found) > 1:
            listed = "; ".join(f"“{truncate(i['text'], 70)}”" for i in found[:4])
            return fail(f"That matches more than one thing: {listed}. Which one?")
        item = found[0]
        if action == "forget":
            await twin.delete(item["id"])
            return ok({"deleted": item["id"]}, f"Forgotten, and I won't learn it again: “{truncate(item['text'], 90)}”.")
        if action == "correct":
            if not (text or "").strip():
                return fail("What should it say instead?")
            view = await twin.correct(item["id"], text)
            return ok(view, f"Corrected. It now says: “{truncate(view['text'], 120)}”.")
        return fail(f"Unknown action '{action}'.")
