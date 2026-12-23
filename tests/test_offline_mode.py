"""Offline mode (3.0, the owner's list 37). The connection is pretend (forced up or down): nothing is probed."""
from __future__ import annotations

from backend.ai.tools.offline_tools import offline_said
from backend.services.offline import Offline


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class PretendNotes:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", **more):
        self.made.append((title, body))
        return {}


class PretendOrchestrator:
    def __init__(self, offline):
        self.offline, self.asked = offline, []

    async def chat(self, message, conversation_id=None, source="text", **more):
        self.asked.append((message, conversation_id, source))
        yield {"type": "start", "conversation_id": conversation_id or "cnv_new"}
        yield {"type": "final", "text": f"Here's the answer to {message}."}


def _service():
    notes = PretendNotes()
    services = {"notifications": notes}
    offline = Offline(services, clock=Clock())
    services["orchestrator"] = PretendOrchestrator(offline)
    return offline, services, notes


def test_only_what_needs_the_internet_is_refused():
    offline, _, _ = _service()
    offline.forced = False
    note = offline.begin_turn()
    assert offline.refuses("set_timer", "timers.manage") is None
    said = offline.refuses("web_search", "web.search")
    assert said.startswith("The internet is down right now") and "forget what's waiting" in said
    assert note["missed"] == ["web_search"]
    offline.forced = True
    assert offline.refuses("web_search", "web.search") is None


async def test_the_question_waits_and_is_answered_when_its_back():
    offline, services, notes = _service()
    offline.forced = False
    note = offline.begin_turn()
    offline.refuses("news_now", "web.search")
    assert offline.end_turn(note, "what's the news?", "cnv_1", "conversation", "text")
    assert offline.status()["waiting"] == ["what's the news?"]
    assert "The internet is down" in offline.answer() and "“what's the news?”" in offline.answer()
    # A reply that needed nothing from the internet doesn't wait.
    assert not offline.end_turn(offline.begin_turn(), "set a timer", "cnv_1", "conversation", "text")
    offline.forced = True
    answered = await offline.answer_waiting()
    assert answered == [{"asked": "what's the news?", "answer": "Here's the answer to what's the news?."}]
    assert services["orchestrator"].asked == [("what's the news?", "cnv_1", "offline_queue")]
    assert notes.made[0][0] == "Back online: “what's the news?”" and offline.waiting == []


async def test_down_again_it_keeps_waiting_and_can_be_forgotten():
    offline, _, notes = _service()
    offline.forced = False
    for question in ("weather in Paris", "news about SpaceX", "weather in Paris"):
        note = offline.begin_turn()
        offline.refuses("web_search", "web.search")
        offline.end_turn(note, question, "", "conversation", "voice")
    assert [w["message"] for w in offline.waiting] == ["news about SpaceX", "weather in Paris"], "no repeats"
    assert await offline.answer_waiting() == [] and len(offline.waiting) == 2 and notes.made == []
    assert offline.forget() == 2 and offline.waiting == []


def test_background_and_its_own_replies_dont_wait():
    offline, _, _ = _service()
    offline.forced = False
    for purpose, source in (("background", "text"), ("conversation", "offline_queue")):
        note = offline.begin_turn()
        offline.refuses("web_fetch", "web.fetch")
        assert not offline.end_turn(note, "something", "", purpose, source)


def test_said_instantly():
    for said in ("is the internet down?", "are we offline", "what still works offline?", "do we have internet",
                 "what can you do without the internet"):
        assert offline_said(said) == ("offline_status", {"action": "status"}), said
    assert offline_said("forget what's waiting") == ("offline_status", {"action": "forget"})
    assert offline_said("take JARVIS offline") is None and offline_said("turn off the wifi") is None


async def test_the_registry_asks_before_the_internet():
    from backend.ai.tools.registry import ToolContext, ToolRegistry, ok

    offline, _, _ = _service()
    offline.forced = False
    registry = ToolRegistry(ToolContext(offline=offline))

    @registry.add("pretend_search", "A pretend web search.", {"type": "object", "properties": {}},
                  permission="web.search")
    async def pretend_search(ctx):
        return ok({}, "searched")

    result = await registry.dispatch("pretend_search", {})
    assert not result.ok and result.message.startswith("The internet is down right now")
    offline.forced = True
    assert (await registry.dispatch("pretend_search", {})).ok


async def test_it_stops_like_the_other_watchers():
    # The container awaits every service's stop (container.stop): a plain function there logged an error each time.
    import inspect

    from backend.services.offline import Offline

    assert inspect.iscoroutinefunction(Offline.stop)
