"""Getting to know the owner (2.0.3) -- tools and phrases. The interview itself is services/about_you.py.

  "get to know me"   "ask me something"                  the questions, one at a time
  "start my day"     "open my usual things"              what they open first, and the morning brief
  "what's new for me?"                                   headlines on what they're into
  "when I first get on my PC, open Discord and Spotify"  changes what opens, and when
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from ...services.about_you import BY_KEY, AboutError, _and, site_in
from .registry import ToolRegistry, fail, ok

_TOPICS = [key for key in BY_KEY if key != "opens_when"]
_ADD_TO = {"interests", "food", "people", "goals", "anything", "days", "teams", "opens"}

_PC = r"(?:my|the)\s+(?:pc|computer|desktop|laptop)"
_DAILY = r"(?:\s+(?:each|every)\s+(?:day|morning)|\s+in\s+the\s+mornings?|\s+for\s+the\s+day)?"
_PHRASES: Tuple[Tuple[str, Dict[str, Any], "re.Pattern"], ...] = tuple((tool, args, re.compile(pattern, re.I)) for tool, args, pattern in (
    ("start_my_day", {}, r"(?:let's\s+)?start\s+(?:my|the)\s+day(?:\s+(?:off|now))?|time\s+to\s+start\s+(?:my|the)\s+day"),
    ("start_my_day", {"brief": False}, r"open\s+(?:up\s+)?(?:all\s+)?(?:(?:of\s+)?my\s+usual(?:s|\s+(?:things|stuff|apps|programs|sites))?"
                                       r"|(?:everything|what|the\s+(?:things|stuff|apps))\s+i\s+(?:usually|normally|always)\s+open(?:\s+first)?)"),
    ("new_for_me", {}, r"(?:what(?:'s|\s+is)|is\s+there\s+anything|anything|is\s+anything)\s+(?:new|interesting)\s+(?:for\s+me|(?:that\s+)?i(?:'d|\s+would)\s+(?:like|care\s+about))"
                       r"(?:\s+(?:today|right\s+now))?|(?:show\s+me\s+|give\s+me\s+|read\s+me\s+)?(?:my\s+news|news\s+for\s+me|news\s+i(?:'d|\s+would)\s+like|the\s+news\s+for\s+me)"
                       r"(?:\s+(?:today|please))?|anything\s+interesting(?:\s+(?:today|going\s+on|happening))?"),
    ("about_me", {}, r"what\s+(?:do\s+you\s+know|have\s+i\s+told\s+you|have\s+you\s+(?:learned|learnt))\s+about\s+(?:me|myself)(?:\s+so\s+far)?|"
                     r"how\s+well\s+do\s+you\s+know\s+me|tell\s+me\s+(?:what\s+you\s+know\s+)?about\s+(?:me|myself)"),
))
_OPEN_FIRST = tuple(re.compile(p, re.I) for p in (
    r"(?:from\s+now\s+on,?\s+)?(?:when|whenever|the\s+first\s+time)\s+i\s+(?:first\s+)?(?:get\s+on|use|start(?:\s+up)?|sit\s+down\s+at|turn\s+on|log\s+(?:on|in)(?:\s*to)?|"
    r"open(?:\s+up)?)\s+" + _PC + _DAILY + r",?\s+(?:please\s+|you\s+should\s+)?open\s+(?P<what>.{2,160})",
    r"(?:from\s+now\s+on,?\s+)?open\s+(?P<what>.{2,160}?)\s+(?:when|whenever|the\s+first\s+time)\s+i\s+first\s+(?:get\s+on|use|start|sit\s+down\s+at|turn\s+on|log\s+(?:on|in)(?:\s*to)?)\s+"
    + _PC + _DAILY,
    r"(?:change|set)\s+what\s+(?:you|i)\s+open\s+first\s+to\s+(?P<what>.{2,160})",
))


_FAVOURITE = re.compile(r"my\s+favou?rite\s+(?P<what>[\w' -]{2,40}?)\s+(?:is|are)\s+(?P<which>[^,;?]{2,80})", re.I)


def without_the_old(before: str, text: str) -> str:
    """What they said before, less the favourite this one replaces ("my favourite colour is green", then blue)."""
    new = _FAVOURITE.search(text or "")
    if new is None:
        return before

    def about(found) -> str:
        return re.sub(r"s$", "", " ".join(found.group("what").lower().replace("color", "colour").split()))

    kept = []
    for part in before.split("; "):
        old = _FAVOURITE.search(part)
        if old is None or about(old) != about(new):
            kept.append(part)
    return "; ".join(kept)


def about_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?)?", "", said, flags=re.I)
    said = re.sub(r"(?:,?\s+(?:please|jarvis))?[\s?.!]*$", "", said, flags=re.I)
    # "My favourite colour is green, remember that": the last two words ask for what telling does anyway.
    said = re.sub(r"[\s,;.?!]+(?:(?:and\s+)?(?:please\s+)?(?:remember|don't\s+forget|keep|note)\s+(?:that|this|it)(?:\s+for\s+(?:me|later))?)$", "", said, flags=re.I)
    if not said or len(said) > 260:
        return None
    for tool, arguments, pattern in _PHRASES:
        if pattern.fullmatch(said):
            return tool, dict(arguments)
    for pattern in _OPEN_FIRST:
        found = pattern.fullmatch(said)
        if found:
            return "tell_about_me", {"topic": "opens", "text": found.group("what"), "when": "first", "replace": True}
    # "My favourite colour is green" is telling: read as a question, it got a page about JARVIS itself.
    if _FAVOURITE.fullmatch(said) and not re.search(r"\b(?:is|are)\s+(?:too|so|not|never|always)\b", said, re.I):
        return "tell_about_me", {"topic": "anything", "text": said}
    return None


def register(registry: ToolRegistry) -> None:

    def _about(ctx):
        about = ctx.get("about_you")
        if about is None:
            raise AboutError("Getting to know you isn't available here.")
        return about

    @registry.add(
        "get_to_know_me",
        "Start (or carry on) getting to know the owner: JARVIS asks a few quick questions, one at a time, and sets things "
        "up from the answers. For 'get to know me', 'ask me about myself'.",
        {"type": "object", "properties": {}},
        permission="memory.write",
        category="get to know me about me questions interview learn interests profile",
        timeout=60.0,
    )
    async def get_to_know_me(ctx):
        try:
            asked = await _about(ctx).begin(ctx.get("conversation_id"))
        except AboutError as exc:
            return fail(str(exc))
        return ok({"asking": True}, asked)

    @registry.add(
        "tell_about_me",
        "Save something the owner says about themselves to their You page, and set up what it's for: name (what to call "
        "them), interests, days (their normal day), opens (apps and sites they open first on the PC), start (when their day "
        "starts: moves the morning brief), news (topics for the morning brief), teams (sports teams), food, people (and "
        "birthdays), goals, style (concise, balanced or detailed answers), anything. Adds to what's there unless replace is true.",
        {"type": "object", "properties": {
            "topic": {"type": "string", "enum": _TOPICS},
            "text": {"type": "string", "description": "What they said, in their words"},
            "when": {"type": "string", "description": "For opens: 'first' (first time at the PC each day), 'asked', or a time like 08:30"},
            "replace": {"type": "boolean", "description": "Instead of adding to what they said before"},
        }, "required": ["topic", "text"]},
        permission="memory.write",
        category="about me interests hobbies like into food allergic vegetarian sister brother birthday call me name open first",
        timeout=60.0,
    )
    async def tell_about_me(ctx, topic: str, text: str, when: str = "", replace: bool = False):
        try:
            about = _about(ctx)
            if topic not in _TOPICS:
                return fail("I can keep: " + ", ".join(_TOPICS) + ".")
            before = next((q["answer"] for q in (await about.overview())["questions"] if q["key"] == topic), "")
            before = without_the_old(before, text)
            if before and before != "none" and topic in _ADD_TO and not replace and topic != "teams":
                joiner = ", " if topic in ("interests", "opens") else "; "
                text = before if text.strip().lower() in before.lower() else before + joiner + text.strip()
            done = await about.answer(topic, text, via="chat")
            says = done["says"]
            if topic == "opens" and when and done["answer"] != "none":
                says = (await about.answer("opens_when", when, via="chat"))["says"]
        except AboutError as exc:
            return fail(str(exc))
        return ok({"topic": topic, "saved": done["answer"]}, f"{says} It's on your You page.")

    @registry.add(
        "forget_about_me",
        "Delete something the owner told JARVIS about themselves (a topic from their You page, or everything) and undo what it "
        "set up: 'forget my interests', 'forget everything I told you about me'.",
        {"type": "object", "properties": {"topic": {"type": "string", "enum": [*_TOPICS, "everything"]}}, "required": ["topic"]},
        permission="memory.write",
        risk=Risk.HIGH,                    # can't be undone: asks
        confirm_summary=lambda a: ("Forget everything you told me about yourself, and undo what it set up?" if a.get("topic") == "everything"
                                   else f"Forget “{BY_KEY[a['topic']].label if a.get('topic') in BY_KEY else a.get('topic')}” and undo what it set up?"),
        category="forget delete about me interests profile",
    )
    async def forget_about_me(ctx, topic: str):
        try:
            about = _about(ctx)
            return ok({"topic": topic}, await (about.forget_all() if topic == "everything" else about.forget(topic)))
        except AboutError as exc:
            return fail(str(exc))

    @registry.add(
        "open_site",
        "Open a website in the owner's own browser on the PC, e.g. 'youtube.com'.",
        {"type": "object", "properties": {"address": {"type": "string", "description": "The site, e.g. youtube.com"}},
         "required": ["address"]},
        permission="apps.launch",
        category="open website site browser address",
    )
    async def open_site(ctx, address: str):
        from ...services.web_safety import blocked_url
        from ...systemmon.apps import shared_launcher

        url = site_in(address or "")
        if not url:
            return fail(f"“{(address or '')[:80]}” isn't a website address I can open.")
        if blocked_url(url):
            return fail("That site is blocked by JARVIS's content filter.")
        result = await asyncio.get_event_loop().run_in_executor(None, shared_launcher().open_site, url)
        return ok(result, result["message"]) if result["ok"] else fail(result["message"])

    @registry.add(
        "start_my_day",
        "Open the apps and sites the owner opens first, on the PC, and give their morning brief: 'start my day'. With brief "
        "false it only opens them: 'open my usual things'.",
        {"type": "object", "properties": {"brief": {"type": "boolean"}}},
        category="start my day morning usual apps open first routine",
        timeout=150.0,
    )
    async def start_my_day(ctx, brief: bool = True):
        try:
            usuals = await _about(ctx).usuals()
        except AboutError as exc:
            return fail(str(exc))
        opened, failed = [], []
        for item in usuals:
            tool, arguments = (("launch_app", {"name": item["name"]}) if item["kind"] == "app"
                               else ("open_site", {"address": item["url"]}))
            result = await registry.dispatch(tool, arguments, conversation_id=ctx.get("conversation_id"))
            (opened if result.ok else failed).append(item["name"] if result.ok else f"{item['name']} ({result.message})")
        parts = []
        if opened:
            parts.append(f"Opened {_and(opened)} on the PC.")
        if failed:
            parts.append("Couldn't open " + "; ".join(failed) + ".")
        if not usuals:
            parts.append("I don't know what you open first yet. Say “when I first get on my PC, open Discord and Spotify”, or “get to "
                         "know me”.")
        brain = ctx.get("brain")
        if brief and brain is not None:
            parts.append(await brain.morning())
        data = {"opened": opened, "failed": failed}
        return fail("\n\n".join(parts), data) if not opened and not (brief and brain is not None) else ok(data, "\n\n".join(parts))

    @registry.add(
        "new_for_me",
        "News on what the owner is into (their interests and news topics): 'what's new for me?', 'anything interesting today?'.",
        {"type": "object", "properties": {}},
        permission="web.search",
        category="news for me new interesting interests today",
        timeout=60.0,
    )
    async def new_for_me(ctx):
        try:
            about = _about(ctx)
        except AboutError as exc:
            return fail(str(exc))
        topics = (await about.topics())[:5]
        if not topics:
            return ok({"topics": []}, "I don't know what you're into yet. Say “get to know me” and I'll ask.")
        found = await about.headlines(topics, each=2)
        blocks, links = [], []
        for item in found:
            if not item["items"]:
                continue
            blocks.append(f"**{item['topic'][0].upper() + item['topic'][1:]}**\n" + "\n".join(
                f"- {n['title']}" + (f" ({n['source']})" if n["source"] else "") for n in item["items"]))
            links.append({"label": item["items"][0]["title"][:57], "url": item["items"][0]["url"]})
        if not blocks:
            return fail("I couldn't reach the news just now." if any(f["failed"] for f in found)
                        else f"Nothing new on {_and(topics)} that I can find.")
        return ok({"headlines": found}, "\n\n".join(blocks), links=links[:3])


__all__ = ["register", "about_said"]
