"""News on request (3.0, the owner's list 31). The news search is pretend: nothing goes online."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.ai.tools import news_tools
from backend.ai.tools.news_tools import headlines, news_said
from backend.ai.tools.registry import ToolContext, ToolRegistry

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)


def _at(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).isoformat()


class PretendWeb:
    def __init__(self, answers=None, broken=False):
        self.answers, self.broken, self.asked = answers or {}, broken, []

    async def news(self, query, max_results=8):
        self.asked.append(query)
        if self.broken:
            raise RuntimeError("News search failed: rate limited")
        return self.answers.get(query, [])


def _story(title, hours=1.0, source="Wire", url=None, snippet=""):
    return {"title": title, "url": url or "https://example.com/" + title.lower().replace(" ", "-")[:30],
            "source": source, "date": _at(hours), "snippet": snippet}


def test_said_instantly():
    for said in ("what's the news?", "what's the latest news today", "headlines", "give me today's headlines",
                 "what's in the news", "any news today?", "what's new in the news", "orion, the news please"):
        assert news_said(said) == ("news_now", {}), said
    assert news_said("news about SpaceX") == ("news_now", {"topic": "SpaceX"})
    assert news_said("what's the latest on the election?") == ("news_now", {"topic": "election"})
    assert news_said("any news on the Bears today") == ("news_now", {"topic": "Bears"})
    assert news_said("what's the latest on my download") is None
    assert news_said("what's the latest on the update") is None
    assert news_said("what's new for me") is None, "that one is the owner's own interests"
    assert news_said("write a news article about cats") is None


async def test_the_top_headlines_are_one_per_section_newest_only():
    web = PretendWeb({
        "world news": [_story("Old story", hours=80), _story("Summit ends with a deal", 2, "Reuters")],
        "national news": [_story("Summit ends with a deal", 1, "AP"), _story("Storm closes highways", 3, "AP")],
        "business news": [_story("Markets rise", 0.5, "CNBC", url="http://insecure.example.com/x"),
                          _story("Markets rise again", 0.2, "CNBC")],
        "technology news": [_story("New phone announced", 5)],
    })
    found = await headlines(web, now=NOW)
    titles = [(i["section"], i["title"]) for i in found["items"]]
    assert titles == [("World", "Summit ends with a deal"), ("Nation", "Storm closes highways"),
                      ("Business", "Markets rise again"), ("Tech", "New phone announced")]
    assert found["items"][0]["ago"] == "2 h ago" and found["items"][2]["ago"] == "12 min ago"


async def test_a_topic_keeps_only_stories_about_it():
    web = PretendWeb({"SpaceX": [_story("SpaceX launches Starship", 1), _story("Weather this weekend", 1),
                                 _story("Rocket lands", 2, snippet="SpaceX booster caught")]})
    found = await headlines(web, "SpaceX", now=NOW)
    assert [i["title"] for i in found["items"]] == ["SpaceX launches Starship", "Rocket lands"]
    assert all(i["section"] == "" for i in found["items"])


async def test_the_tool_reads_them_out_and_says_when_it_cant():
    # The tool reads "the last two days" off the real clock, so this story is dated by it (a fixed date
    # stopped passing three days after it was written).
    fresh = dict(_story("SpaceX launches Starship", 0.1, "Reuters"),
                 date=(datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat())
    web = PretendWeb({"SpaceX": [fresh]})
    registry = ToolRegistry(ToolContext(web=web))
    news_tools.register(registry)
    result = await registry.get("news_now").handler(registry.context, topic="SpaceX")
    assert result.ok and result.message.startswith("The latest on SpaceX:\n- SpaceX launches Starship (Reuters,")
    assert result.meta["links"][0]["url"].startswith("https://")
    none = await registry.get("news_now").handler(registry.context, topic="Quasars")
    assert none.ok and "couldn't find any news about Quasars" in none.message
    registry.context = ToolContext(web=PretendWeb(broken=True))
    down = await registry.get("news_now").handler(registry.context)
    assert not down.ok and "couldn't reach the news" in down.message
