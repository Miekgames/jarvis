"""News on request (3.0, the owner's list 31): "what's the news?", "headlines", "news about SpaceX".

Headlines straight from a news search (the same one "news_search" uses): titles and sources as they were
published, newest first, nothing written by the model. "What's new for me?" (about_tools) stays the one for
news on what the owner is into.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from ...core.util import parse_iso
from .registry import ToolRegistry, fail, ok

logger = logging.getLogger("jarvis.news")

# The general headlines: one from each, so it isn't five takes on one story.
SECTIONS = (("World", "world news"), ("Nation", "national news"), ("Business", "business news"),
            ("Tech", "technology news"), ("Science", "science news"), ("Sports", "sports news"))
MAX_AGE = timedelta(days=2)
_COMMON = {"the", "and", "for", "with", "from", "about", "new", "latest", "news", "today", "this", "that", "what"}

_GENERAL = re.compile(
    r"(?:what(?:'s|\s+is)\s+(?:the\s+)?(?:latest\s+|top\s+|big\s+)?news(?:\s+today|\s+right\s+now|\s+this\s+morning)?"
    r"|what(?:'s|\s+is)\s+(?:going\s+on|happening)\s+in\s+the\s+(?:world|news)(?:\s+today)?"
    r"|what(?:'s|\s+is)\s+(?:new\s+)?in\s+the\s+news(?:\s+today)?|anything\s+in\s+the\s+news(?:\s+today)?|any\s+news(?:\s+today)?"
    r"|(?:give\s+me\s+|read\s+me\s+|tell\s+me\s+|show\s+me\s+)?(?:the\s+)?(?:news|(?:top\s+|latest\s+|today'?s\s+|the\s+day'?s\s+)?(?:headlines|news))"
    r"(?:\s+(?:today|for\s+today|right\s+now|please))?)", re.I)
_TOPIC = re.compile(
    r"(?:what(?:'s|\s+is)\s+(?:the\s+)?(?:latest\s+)?news\s+(?:on|about|with|from)"
    r"|(?:is\s+there\s+)?(?:any\s+)?(?:latest\s+|recent\s+|new\s+)?news\s+(?:on|about|from)"
    r"|(?:give\s+me\s+|show\s+me\s+|read\s+me\s+)?(?:the\s+)?(?:latest\s+)?(?:headlines|news)\s+(?:on|about|from)"
    r"|what(?:'s|\s+is)\s+the\s+latest\s+(?:on|about|with))\s+(?P<topic>[\w][\w .,'&+-]{1,60})", re.I)
# "the latest on my download" is the download's, not the news.
_NOT_NEWS = re.compile(r"(?:my|our|your|this|that|it|(?:download|update|print|order|package|build|task|timer)s?)\b", re.I)


def news_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?.!").split())
    said = re.sub(r"^(?:hey\s+)?jarvis,?\s+|,?\s+(?:please|jarvis)$", "", said, flags=re.I)
    if _GENERAL.fullmatch(said):
        return "news_now", {}
    found = _TOPIC.fullmatch(said)
    if found:
        topic = found.group("topic").strip(" ,.'")
        topic = re.sub(r"^the\s+", "", topic, flags=re.I)
        topic = re.sub(r"\s+(?:today|right\s+now|this\s+week)$", "", topic, flags=re.I)
        if topic and not _NOT_NEWS.match(topic):
            return "news_now", {"topic": topic}
    return None


def _fresh(item: Dict[str, Any], now: datetime) -> bool:
    when = parse_iso(str(item.get("date") or ""))
    if when is None:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return now - when <= MAX_AGE


def _ago(item: Dict[str, Any], now: datetime) -> str:
    when = parse_iso(str(item.get("date") or ""))
    if when is None:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    minutes = max(0, int((now - when).total_seconds() // 60))
    if minutes < 60:
        return f"{max(1, minutes)} min ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} days ago"


def _key(title: str) -> str:
    return re.sub(r"\W+", "", title.lower())[:50]


async def headlines(web, topic: str = "", most: int = 5, now: Optional[datetime] = None) -> Dict[str, Any]:
    """{"items": [{title, url, source, ago, section}], "failed": bool}. Only https links, newest stories only."""
    now = now or datetime.now(timezone.utc)
    if topic:
        asks = [("", topic)]
    else:
        asks = list(SECTIONS)

    async def look(query: str) -> Tuple[List[Dict[str, Any]], bool]:
        try:
            return await asyncio.wait_for(web.news(query, 10), timeout=20), False
        except Exception:
            logger.info("news search didn't answer", exc_info=True)
            return [], True

    found = await asyncio.gather(*(look(query) for _, query in asks))
    words = {w for w in re.findall(r"\w+", topic.lower())
             if (len(w) > 2 or any(c.isdigit() for c in w)) and w not in _COMMON} if topic else set()
    seen, items = set(), []
    for (section, _), (results, _failed) in zip(asks, found):
        taken = 0
        for result in results:
            title = " ".join(str(result.get("title") or "").split())[:160]
            url = str(result.get("url") or "")
            if not title or not url.startswith("https://") or not _fresh(result, now):
                continue
            if words and not words & set(re.findall(r"\w+", f"{title} {result.get('snippet', '')}".lower())):
                continue
            key = _key(title)
            if key in seen:
                continue
            seen.add(key)
            items.append({"title": title, "url": url, "section": section, "ago": _ago(result, now),
                          "source": " ".join(str(result.get("source") or "").split())[:40]})
            taken += 1
            if taken >= (most if topic else 1):
                break
    return {"items": items[:most], "failed": all(failed for _, failed in found)}


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "news_now",
        "The latest headlines, read out with their sources: with no topic, one top story from each of world, "
        "national, business, tech, science and sports; with a topic, the newest stories on it. Use for "
        "'what's the news?', 'headlines', 'news about SpaceX', 'what's the latest on the election'. Not for news on "
        "the owner's own interests (that's new_for_me).",
        {"type": "object", "properties": {"topic": {"type": "string", "description": "What the news should be about; "
                                                                                     "empty for the top headlines"}}},
        permission="web.search",
        risk=Risk.LOW,
        category="news headlines latest today world",
        timeout=60.0,
    )
    async def news_now(ctx, topic: str = ""):
        web = ctx.get("web")
        if web is None:
            return fail("News isn't available in this build.")
        topic = " ".join((topic or "").split())[:80]
        found = await headlines(web, topic)
        if not found["items"]:
            if found["failed"]:
                return fail("I couldn't reach the news just now. Try again in a minute.")
            return ok({"items": []}, f"I couldn't find any news about {topic} from the last two days." if topic
                      else "I couldn't find any headlines from the last two days.")
        lines = []
        for item in found["items"]:
            label = f"{item['section']}: " if item["section"] else ""
            more = ", ".join(bit for bit in (item["source"], item["ago"]) if bit)
            lines.append(f"- {label}{item['title']}" + (f" ({more})" if more else ""))
        head = f"The latest on {topic}:" if topic else "Top headlines:"
        tail = "Say “news about …” for more on one." if not topic else ""
        links = [{"label": item["title"][:57], "url": item["url"]} for item in found["items"][:3]]
        return ok({"items": found["items"], "topic": topic}, "\n".join([head] + lines + ([tail] if tail else [])),
                  links=links)


__all__ = ["register", "news_said", "headlines"]
