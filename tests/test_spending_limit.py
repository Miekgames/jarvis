"""2.1 item 29: every AI priced (not just Claude), and an optional monthly spending limit."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.ai import pricing
from backend.ai.spending import Spending, month_start
from backend.ai.tools.spending_tools import spending_said


@pytest.mark.parametrize("provider,model,basis", [
    ("anthropic", "claude-sonnet-5-5", "published"), ("openai", "gpt-4o-mini", "published"),
    ("gemini", "models/gemini-3-flash-preview", "published"), ("groq", "openai/gpt-oss-120b", "published"),
    ("mistral", "mistral-large-latest", "published"), ("xai", "grok-4.7", "published"),
    ("deepseek", "deepseek-flash", "published"),
    # No longer on the providers' price lists (2.1, checked Dec 16): the last list price, as an estimate.
    ("gemini", "models/gemini-2.5-flash", "estimated"), ("groq", "llama-3.3-70b-versatile", "estimated"),
    ("xai", "grok-4", "estimated"), ("deepseek", "deepseek-chat", "estimated"),
    ("together", "meta-llama/Llama-3.3-70B-Instruct-Turbo", "estimated"),
    ("openrouter", "anthropic/claude-opus-4.5", "estimated"), ("openai", "gpt-9-turbo", "estimated"),
    ("cloud", "gpt-4.1", "published"),
])
def test_every_cloud_provider_is_priced(provider, model, basis):
    cost, found = pricing.cost(provider, model, 1_000_000, 1_000_000)
    assert cost > 0 and found == basis


def test_local_is_free_and_an_unknown_server_isnt_guessed():
    assert pricing.cost("ollama", "qwen3:8b", 5_000_000, 5_000_000) == (0.0, "free")
    assert pricing.cost("local_server", "anything", 10, 10) == (0.0, "free")
    assert pricing.cost("custom", "my-own-model", 10, 10) == (0.0, "unknown")
    assert pricing.cost("openrouter", "meta-llama/llama-3.3-70b-instruct:free", 10, 10)[0] == 0.0


def test_the_longest_name_wins_and_the_owners_price_wins_over_all():
    assert pricing.price_for("anthropic", "claude-opus-4-5-20251101")[0] == (5.00, 25.00)
    assert pricing.price_for("anthropic", "claude-opus-4-1")[0] == (15.00, 75.00)
    assert pricing.price_for("openai", "gpt-4o-mini-2024")[0] == (0.15, 0.60)
    mine = {"my-own-model": {"in": 1, "out": 2}}
    assert pricing.cost("custom", "my-own-model", 1_000_000, 1_000_000, mine) == (3.0, "yours")


class _Settings:
    def __init__(self):
        self.data = {}

    def get_cached(self, key, default=None):
        return self.data.get(key, default)

    async def get(self, key, default=None):
        return self.data.get(key, default)

    async def set(self, key, value, actor="user"):
        self.data[key] = value
        return value


class _Notes:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        self.made.append((title, priority))


@pytest.fixture
def spending(db):
    return Spending(db, _Settings(), _Notes())


async def _use(db, provider, model, tokens_in, tokens_out, when=None):
    when = when or datetime.now(timezone.utc)
    await db.execute("INSERT INTO usage (ts, provider, model, tokens_in, tokens_out, cost, purpose, latency_ms, ok)"
                     " VALUES (?,?,?,?,?,?,?,?,?)", (when.isoformat(), provider, model, tokens_in, tokens_out, 0.0,
                                                    "chat", 10, 1))


async def test_this_month_adds_up_every_provider_and_skips_last_month(db, spending):
    await _use(db, "openai", "gpt-4o", 1_000_000, 0)                              # $2.50
    await _use(db, "cloud", "gemini-2.5-flash", 0, 1_000_000)                     # $2.50, an old "cloud" row
    await _use(db, "ollama", "qwen3:8b", 9_000_000, 9_000_000)                    # free
    before = datetime.fromisoformat(month_start()) - timedelta(hours=1)
    await _use(db, "openai", "gpt-4o", 50_000_000, 0, when=before)                # last month: not counted
    status = await spending.status()
    assert status["spent"] == pytest.approx(5.0) and status["limit"] is None and not status["over"]
    assert {r["provider"] for r in status["by_model"]} == {"openai", "gemini", "ollama"}


async def test_the_limit_warns_then_holds_the_cloud_back(db, spending):
    await spending.set_limit(10)
    await spending.refresh()
    assert not spending.over()
    await spending.record("openai", "gpt-4o", 3_400_000, 0)                       # $8.50: 85%
    assert spending.notifications.made == [("AI spending is at 80% of the limit", "normal")]
    await spending.record("openai", "gpt-4o", 1_000_000, 0)                       # $11.00: over
    assert spending.over()
    assert spending.notifications.made[-1] == ("Monthly AI limit reached", "high")
    await spending.record("openai", "gpt-4o", 1_000_000, 0)
    assert len(spending.notifications.made) == 2                                  # told once a month
    await spending.set_limit(None)
    assert not spending.over()


async def test_a_new_month_starts_from_nothing(db):
    clock = {"now": datetime(2026, 12, 31, 23, 0).astimezone()}
    spending = Spending(db, _Settings(), None, clock=lambda: clock["now"])
    await spending.set_limit(1)
    await spending.record("anthropic", "claude-sonnet-5", 1_000_000, 0)           # $3
    assert spending.over()
    clock["now"] = datetime(2027, 1, 1, 0, 30).astimezone()
    assert not spending.over() and spending.spent() == 0.0


def test_over_the_limit_only_local_models_answer():
    from types import SimpleNamespace

    from backend.ai.orchestrator import Orchestrator

    over = {"value": False}
    fake = SimpleNamespace(
        settings=SimpleNamespace(local_only=False),
        settings_store=SimpleNamespace(get_cached=lambda key, default=None: {}),
        providers={"anthropic": object(), "ollama": object()},
        spending=SimpleNamespace(over=lambda: over["value"]),
        _local_server=lambda: None, _cloud=lambda: None,
    )
    order = Orchestrator._provider_order(fake)
    assert "anthropic" in order
    over["value"] = True
    assert Orchestrator._provider_order(fake) == ["ollama"]


@pytest.mark.parametrize("said,expected", [
    ("how much have I spent on AI this month", ("ai_spending", {})),
    ("what's my AI spending", ("ai_spending", {})),
    ("set my AI spending limit to $20", ("set_ai_spending_limit", {"amount": 20.0})),
    ("Jarvis, set a monthly limit of 15 dollars on AI", ("set_ai_spending_limit", {"amount": 15.0})),
    ("don't let me spend more than 7.50 a month on AI", ("set_ai_spending_limit", {"amount": 7.5})),
    ("remove my AI spending limit", ("set_ai_spending_limit", {"amount": 0})),
])
def test_what_is_said(said, expected):
    assert spending_said(said) == expected


@pytest.mark.parametrize("said", ["how much did I spend on groceries", "set a timer for 20 minutes",
                                  "what's the speed limit here", "set my volume to 20"])
def test_other_things_are_left_alone(said):
    assert spending_said(said) is None


async def test_raising_or_removing_the_limit_asks_but_lowering_does_not(spending):
    from backend.ai.tools import registry as reg
    from backend.ai.tools import spending_tools

    registry = reg.ToolRegistry(reg.ToolContext(spending=spending))
    spending_tools.register(registry)
    tool = registry.get("set_ai_spending_limit")
    assert tool.risk_for(registry.context, {"amount": 20}) == reg.Risk.LOW        # a first limit
    await spending.set_limit(20)
    assert tool.risk_for(registry.context, {"amount": 10}) == reg.Risk.LOW        # lower
    assert tool.risk_for(registry.context, {"amount": 50}) == reg.Risk.HIGH       # higher
    assert tool.risk_for(registry.context, {"amount": 0}) == reg.Risk.HIGH        # none
    assert "Remove the monthly AI spending limit" in tool.confirm_summary({"amount": 0})
    result = await tool.handler(registry.context, amount=10)
    assert result.ok and spending.limit() == 10.0 and "$10.00" in result.message
    words = await registry.get("ai_spending").handler(registry.context)
    assert words.ok and "of your **$10.00** limit" in words.message


def test_the_screen_shows_it_and_the_api_is_there():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    panels = (root / "frontend/src/components/Panels.tsx").read_text(encoding="utf-8")
    assert "<Spending />" in panels and "'/ai/spending'" in panels and "no_limit: true" in panels
    routes = (root / "backend/api/ai_routes.py").read_text(encoding="utf-8")
    assert '@router.get("/ai/spending"' in routes and '@router.put("/ai/spending"' in routes


def test_each_reply_carries_what_it_cost():
    """2.1 (second list): the X-ray under a reply shows its real cost, priced like the monthly total."""
    from types import SimpleNamespace

    from backend.ai.telemetry import ReplyTelemetry

    cloud = ReplyTelemetry()
    for _ in range(2):                                        # a tool call and the answer: two model calls
        cloud.add(SimpleNamespace(usage={"input_tokens": 1000, "output_tokens": 200}, provider="anthropic",
                                  model="claude-sonnet-5-5"), 0.0021)
    assert cloud.finish()["cost_usd"] == pytest.approx(0.0042)
    local = ReplyTelemetry()
    local.add(SimpleNamespace(usage={"input_tokens": 900, "output_tokens": 90}, provider="ollama", model="qwen3:8b"), 0.0)
    assert local.finish()["cost_usd"] == 0.0
    unpriced = ReplyTelemetry()
    unpriced.add(SimpleNamespace(usage={}, provider="ollama", model="x"))
    assert unpriced.finish()["cost_usd"] is None
    page = (Path(__file__).resolve().parents[1] / "frontend" / "src" / "components" / "Conversation.tsx").read_text(
        encoding="utf-8")
    assert "telemetry?.held" in page and "rows.push(['Cost'" in page


def test_the_chat_says_once_when_the_limit_kept_the_cloud_out():
    from types import SimpleNamespace

    from backend.ai.orchestrator import Orchestrator

    settings = _Settings()
    settings.data["spending"] = {"monthly_limit": 5}
    spending = Spending(None, settings, None, clock=lambda: datetime(2026, 12, 16, 12, 0))
    spending._spent, spending._month = 5.25, "2026-12"
    privacy = {}
    fake = SimpleNamespace(settings=SimpleNamespace(local_only=False),
                           settings_store=SimpleNamespace(get_cached=lambda key, default=None: privacy if key == "privacy"
                                                          else settings.data.get(key, default)),
                           providers={"anthropic": object(), "ollama": object()}, spending=spending)
    fake._held_by_limit = lambda: Orchestrator._held_by_limit(fake)
    note = Orchestrator._held_note(fake, "chat-1")
    assert "$5.00" in note and "local model answered" in note and "January 1" in note
    assert Orchestrator._held_note(fake, "chat-1") == ""                  # once in a conversation
    assert Orchestrator._held_note(fake, "chat-2") != ""                  # a new one hears it too
    privacy["cloud_ai"] = False                                           # their own choice: nothing to explain
    assert Orchestrator._held_note(fake, "chat-3") == ""


# -- 2.1, second list: the prices checked against the providers' own pages, and saying when they're old ----
def test_the_prices_read_on_the_providers_pages():
    assert pricing.price_for("anthropic", "claude-sonnet-5-5")[0] == (2.00, 10.00)    # not $3 / $15
    assert pricing.price_for("anthropic", "claude-opus-5-5")[0] == (4.00, 20.00)
    assert pricing.price_for("anthropic", "claude-haiku-5-5")[0] == (0.10, 0.50)
    assert pricing.price_for("anthropic", "claude-fable-5-2")[0] == (8.00, 40.00)
    assert pricing.price_for("openai", "gpt-5.4-mini")[0] == (0.75, 4.50)
    assert pricing.price_for("xai", "grok-4.20-0309-reasoning")[0] == (1.25, 2.50)     # not grok-4's $3 / $15
    assert pricing.price_for("mistral", "mistral-large-2411") == ((2.00, 6.00), "estimated")


def test_a_long_prompt_and_a_dated_price_change(monkeypatch):
    short = pricing.cost("anthropic", "claude-haiku-5-5", 100_000, 0)[0]
    long = pricing.cost("anthropic", "claude-haiku-5-5", 100_001, 0)[0]
    assert short == pytest.approx(0.01) and long == pytest.approx(100_001 / 1e6 * 0.50)
    from datetime import date

    monkeypatch.setattr(pricing, "_today", lambda: date(2026, 12, 31))
    assert pricing.price_for("gemini", "gemini-3.8-flash")[0] == (0.75, 3.75)
    monkeypatch.setattr(pricing, "_today", lambda: date(2027, 1, 1))
    assert pricing.price_for("gemini", "gemini-3.8-flash")[0] == (1.50, 7.50)


def test_jarvis_says_once_when_its_price_table_is_over_90_days_old(db):
    settings, notes = _Settings(), _Notes()
    clock = {"now": datetime(2027, 3, 1, 12, 0)}                    # 75 days after the check: fine
    spending = Spending(db, settings, notes, clock=lambda: clock["now"])
    assert spending.prices_note() == "" and _run_quiet(spending.tell_if_prices_old([])) is False
    clock["now"] = datetime(2027, 3, 20, 12, 0)                     # 94 days: old
    note = spending.prices_note()
    assert "94 days ago" in note and "December 16, 2026" in note
    assert _run_quiet(spending.tell_if_prices_old([])) is False      # only local AI used, no limit: not worth a ping
    settings.data["spending"] = {"monthly_limit": 10}
    assert _run_quiet(spending.tell_if_prices_old([])) is True
    assert notes.made[-1][0] == "JARVIS's AI prices are over 90 days old"
    assert _run_quiet(spending.tell_if_prices_old([])) is False      # once per price table
    status = _run_quiet(spending.status())
    assert status["prices_old"] and status["prices_age_days"] == 94 and status["prices_checked"] == "2026-12-16"


def _run_quiet(coro):
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
