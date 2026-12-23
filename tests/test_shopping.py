"""3.0 ordering from trusted shops: on its own only inside the owner's limits (switched on and allowed, a trusted
shop, the limited card, the caps), otherwise it asks; every order waits out the undo window and can be cancelled;
everything is logged; a lockdown stops it; only the last 4 digits of a card are ever kept. Only the practice shop
and pretend plugin shops are used: nothing is ever really ordered."""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools import shopping_tools
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.ai.tools.shopping_tools import shopping_said
from backend.core.permissions import Risk
from backend.security.rules import ASK, ALLOW, rule_money
from backend.services import plugins as plugins_module
from backend.services import shopping as shopping_module
from backend.services.shopping import PracticeShop, Shopping, money

ROOT = Path(__file__).resolve().parents[1]


class Store:
    def __init__(self):
        self.data = {}

    async def get(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    async def set(self, key, value, actor="user"):
        self.data[key] = copy.deepcopy(value)


class Audit:
    def __init__(self):
        self.records = []

    async def record(self, action, subject="", detail=None, result="ok", **_):
        self.records.append((action, result, detail or {}))


class Notes:
    def __init__(self):
        self.made = []

    async def create(self, **note):
        self.made.append(note)


class Permissions:
    def __init__(self, on=True):
        self.on = on

    def allowed(self, key):
        return self.on if key == "shopping.alone" else True


class Gate:
    """Holds the undo window open until the test lets it go."""

    def __init__(self):
        self.waits = []
        self._go = None

    @property
    def go(self):
        if self._go is None:                     # made inside the running loop (Python 3.9)
            self._go = asyncio.Event()
        return self._go

    async def __call__(self, seconds):
        self.waits.append(seconds)
        await self.go.wait()


@pytest.fixture
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(shopping_module.bus, "publish", lambda name, data=None, **_: seen.append((name, data)))
    return seen


def world(tmp_path, allowed=True, plugins=None):
    services = {"settings_store": Store(), "audit": Audit(), "notifications": Notes(),
                "permissions": Permissions(allowed)}
    if plugins is not None:
        services["plugins"] = plugins
    shopping = Shopping(services, SimpleNamespace(DATA_DIR=tmp_path))
    shopping._sleep = Gate()
    services["shopping"] = shopping
    return shopping, services


async def set_up(shopping, **more):
    done, said = await shopping.configure({"trusted": ["practice"], "card": {"label": "Shopping card", "last4": "4242"},
                                           "per_order": 20, "per_month": 50, **more})
    assert done, said
    done, said = await shopping.configure({"alone": True})
    assert done and "on its own now" in said


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


# -- the words -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, tool, arguments", [
    ("order coffee pods from the practice shop", "shop_order", {"shop": "the practice shop", "item": "coffee pods"}),
    ("Jarvis, could you order 2 packs of paper towels from practice shop please", "shop_order",
     {"shop": "practice shop", "item": "paper towels", "quantity": "2"}),
    ("buy some dish soap from the practice shop", "shop_order", {"item": "dish soap", "quantity": "some"}),
    ("order more coffee pods", "shop_order", {"shop": "", "item": "coffee pods"}),
    ("reorder printer paper", "shop_order", {"item": "printer paper"}),
    ("cancel that order", "shop_cancel", {}), ("don’t order that", "shop_cancel", {}),
    ("never mind the order", "shop_cancel", {}),
    ("what have you ordered lately?", "shop_orders", {}), ("show my orders", "shop_orders", {}),
    ("stop ordering on your own", "shop_alone", {"on": False}), ("no more ordering", "shop_alone", {"on": False}),
])
def test_the_words(tmp_path, said, tool, arguments):
    shopping, _ = world(tmp_path)
    found = shopping_said(said, shopping)
    assert found is not None and found[0] == tool
    for key, value in arguments.items():
        assert found[1][key] == value


@pytest.mark.parametrize("said", ["order the list by date", "put these in order", "order a pizza from Luigi's",
                                  "buy a house from the bank", "in order to win", "cancel my meeting",
                                  "what's the order of the planets", "sort my files in order"])
def test_words_that_are_not_ordering(tmp_path, said):
    shopping, _ = world(tmp_path)
    assert shopping_said(said, shopping) is None


# -- the limits ---------------------------------------------------------------------------------------------
async def test_out_of_the_box_every_order_asks(tmp_path, events):
    shopping, _ = world(tmp_path)
    plan, _ = await shopping.plan("practice shop", "coffee pods")
    assert plan["why"] == ["ordering on its own is off", "Practice shop isn't one of your trusted shops",
                           "no limited card is set"]
    assert (await shopping.config())["alone"] is False


async def test_inside_the_limits_it_goes_without_asking(tmp_path, events):
    shopping, services = world(tmp_path)
    await set_up(shopping)
    plan, _ = await shopping.plan("the practice shop", "coffee pods", "two")
    assert plan["why"] == [] and plan["total"] == 1498 and plan["card_last4"] == "4242" and plan["pretend"]
    done, said = await shopping.hold(plan["id"])
    assert done and said.startswith("Ordering 2 × coffee pods from Practice shop for $14.98 on the card ending 4242 in "
                                    "1 minute. Say “cancel that order”") and "nothing is really bought" in said
    held = shopping.held()
    assert len(held) == 1 and held[0]["status"] == "held" and held[0]["asked"] is False
    assert events[-1][0] == "shopping.held" and events[-1][1]["until"]
    await settle()
    assert shopping._sleep.waits == [60]
    shopping._sleep.go.set()                                 # the undo window ends
    await settle()
    order = shopping.log()[0]
    assert order["status"] == "placed" and order["number"].startswith("PRACTICE-")
    assert [r[0] for r in services["audit"].records][-2:] == ["shopping.order.held", "shopping.order.placed"]
    assert services["notifications"].made[-1]["title"] == "Ordered 2 × coffee pods"
    assert events[-1][0] == "shopping.done"
    assert shopping.spent_this_month("USD") == 1498


@pytest.mark.parametrize("change, words", [
    ({"trusted": []}, "Practice shop isn't one of your trusted shops"),
    ({"card": {"label": "Other", "last4": "1111"}}, "would charge the card ending 4242, not your limited card"),
    ({"per_order": 5}, "over your per-order limit ($5.00)"),
    ({"currency": "EUR"}, "priced in USD, and your limits are in EUR"),
])
async def test_outside_any_limit_it_asks_and_says_why(tmp_path, events, monkeypatch, change, words):
    shopping, _ = world(tmp_path)
    await set_up(shopping)
    if "card" in change or "currency" in change:
        monkeypatch.setattr(PracticeShop, "quote", _charging("4242"))         # a shop that prices in USD
    await shopping.configure(change)
    plan, _ = await shopping.plan("practice", "coffee pods", 2)
    assert any(words in why for why in plan["why"]), plan["why"]
    assert "It needs your OK because" in shopping.asking(plan) and "you can cancel it" in shopping.asking(plan)


def _charging(last4):
    async def quote(self, item, quantity, currency):
        found = self.find(item)
        return {"item": found, "each": 749, "total": 749 * quantity, "currency": "USD", "card_last4": last4,
                "ref": ""}, ""
    return quote


async def test_the_monthly_cap_counts_waiting_and_placed_orders(tmp_path, events):
    shopping, _ = world(tmp_path)
    await set_up(shopping, per_order=20, per_month=30)
    for _ in range(2):
        plan, _ = await shopping.plan("practice", "trash bags", 2)       # $18.98 each time
        if not plan["why"]:
            await shopping.hold(plan["id"])
    plan, _ = await shopping.plan("practice", "trash bags", 2)
    assert any("past your monthly limit ($30.00; $18.98 so far)" in why for why in plan["why"])


async def test_without_the_permission_it_never_goes_alone(tmp_path, events):
    shopping, _ = world(tmp_path, allowed=False)
    done, said = await shopping.configure({"alone": True})
    assert not done and "“Order on its own” permission" in said
    await shopping.configure({"trusted": ["practice"], "card": {"label": "c", "last4": "4242"}})
    plan, _ = await shopping.plan("practice", "pens")
    assert "the “Order on its own” permission is off" in plan["why"]


async def test_only_the_last_four_digits_are_ever_kept(tmp_path, events):
    shopping, services = world(tmp_path)
    fake_number = "4111" + " 1111 " + "1111 " + "1111"
    done, said = await shopping.configure({"card": {"label": "Mine", "last4": fake_number}})
    assert not done and "never keeps a card number" in said
    assert "1111 1111" not in json.dumps(services["settings_store"].data)
    assert not (await shopping.configure({"card": {"label": "Mine", "last4": "12a4"}}))[0]
    assert (await shopping.configure({"card": {"label": "Mine", "last4": "4242"}}))[0]


async def test_cancel_in_the_undo_window_reaches_nothing(tmp_path, events, monkeypatch):
    shopping, services = world(tmp_path)
    await set_up(shopping)
    placed = []
    monkeypatch.setattr(PracticeShop, "order", lambda self, plan: placed.append(plan) or (True, "X"))
    plan, _ = await shopping.plan("practice", "pens")
    await shopping.hold(plan["id"])
    done, said = await shopping.cancel()
    assert done and said == "Cancelled: pens from Practice shop won't be ordered."
    shopping._sleep.go.set()
    await settle()
    assert placed == [] and shopping.log()[0]["status"] == "cancelled"
    assert services["audit"].records[-1][0] == "shopping.order.cancelled"
    done, said = await shopping.cancel()
    assert not done and "nothing to cancel" in said


async def test_after_it_went_cancel_says_so_honestly(tmp_path, events):
    shopping, _ = world(tmp_path)
    await set_up(shopping)
    plan, _ = await shopping.plan("practice", "pens")
    await shopping.hold(plan["id"])
    shopping._sleep.go.set()
    await settle()
    done, said = await shopping.cancel()
    assert not done and "already gone to the shop: cancel it with the shop itself" in said


async def test_a_shop_that_fails_is_reported_not_claimed(tmp_path, events, monkeypatch):
    shopping, services = world(tmp_path)
    await set_up(shopping)

    async def broken(self, plan):
        return False, "out of stock"
    monkeypatch.setattr(PracticeShop, "order", broken)
    plan, _ = await shopping.plan("practice", "pens")
    await shopping.hold(plan["id"])
    shopping._sleep.go.set()
    await settle()
    order = shopping.log()[0]
    assert order["status"] == "failed" and order["note"] == "out of stock" and not order["number"]
    assert services["notifications"].made[-1]["title"] == "Pens wasn't ordered"


async def test_a_lockdown_cancels_waiting_orders_and_stops_ordering(tmp_path, events):
    shopping, _ = world(tmp_path)
    await set_up(shopping)
    plan, _ = await shopping.plan("practice", "pens")
    await shopping.hold(plan["id"])
    assert await shopping.lockdown("locked") == "ordering on its own"
    assert shopping.held() == [] and (await shopping.config())["alone"] is False
    assert shopping.log()[0]["note"] == "cancelled (lockdown)"


async def test_stopping_jarvis_never_sends_a_half_waited_order(tmp_path, events):
    shopping, _ = world(tmp_path)
    await set_up(shopping)
    plan, _ = await shopping.plan("practice", "pens")
    await shopping.hold(plan["id"])
    await shopping.close()
    assert shopping.log()[0]["status"] == "cancelled" and "JARVIS stopped" in shopping.log()[0]["note"]


async def test_order_more_uses_the_shop_it_came_from(tmp_path, events):
    shopping, _ = world(tmp_path)
    await set_up(shopping)
    plan, problem = await shopping.plan("", "coffee pods")
    assert plan is not None and plan["shop"] == "practice", problem        # the only trusted shop
    await shopping.configure({"trusted": []})
    plan, problem = await shopping.plan("", "coffee pods")
    assert plan is None and problem.startswith("From which shop?")


async def test_a_price_is_only_good_once(tmp_path, events):
    shopping, _ = world(tmp_path)
    await set_up(shopping)
    plan, _ = await shopping.plan("practice", "pens")
    assert (await shopping.hold(plan["id"]))[0]
    assert not (await shopping.hold(plan["id"]))[0]
    assert not (await shopping.hold("plan_made_up"))[0]


def test_money():
    assert money(1498) == "$14.98" and money(5, "EUR") == "€0.05" and money(100, "JPY") == "1.00 JPY"


# -- the Guardian and the commands ------------------------------------------------------------------------------
def test_the_guardian_only_lets_cleared_orders_through():
    assert rule_money("shop_order", {"cleared": True}).action == ALLOW
    for arguments in ({}, {"cleared": False}, {"cleared": "true"}, {"cleared": 1}):
        assert rule_money("shop_order", arguments).action == ASK
    assert rule_money("buy_now", {}).action == ASK and rule_money("checkout", {"cleared": True}).action == ASK


async def test_the_commands_ask_outside_the_limits_and_not_inside(tmp_path, events):
    shopping, services = world(tmp_path)
    registry = ToolRegistry(ToolContext(**services))
    shopping_tools.register(registry)
    tool = registry.get("shop_order")
    prepared = await tool.prepare(registry.context, {"shop": "practice", "item": "pens", "cleared": True,
                                                    "plan_id": "plan_made_up"})
    assert prepared["cleared"] is False, "a request can't say it's cleared"
    assert prepared["plan_id"] != "plan_made_up"
    assert tool.risk_for(registry.context, prepared) == Risk.HIGH
    assert tool.confirm_summary(prepared).startswith("Order pens from Practice shop for $4.25? It needs your OK")
    await set_up(shopping)
    prepared = await tool.prepare(registry.context, {"shop": "practice", "item": "pens"})
    assert prepared["cleared"] is True and tool.risk_for(registry.context, prepared) == Risk.LOW
    result = await registry.dispatch("shop_order", {"shop": "practice shop", "item": "pens"})
    assert result.ok and "Say “cancel that order”" in result.message
    cancelled = await registry.dispatch("shop_cancel", {})
    assert cancelled.ok
    orders = await registry.dispatch("shop_orders", {})
    assert "pens from Practice shop, $4.25: cancelled" in orders.message
    off = await registry.dispatch("shop_alone", {"on": False})
    assert off.ok and (await shopping.config())["alone"] is False
    assert registry.get("shop_alone").risk_for(None, {"on": True}) == Risk.HIGH
    unknown = await registry.dispatch("shop_order", {"shop": "practice", "item": "a yacht"})
    assert not unknown.ok and "has no “a yacht”" in unknown.message


# -- shop plugins --------------------------------------------------------------------------------------------------
class FakePlugins:
    def __init__(self, card="4242", total=3.5, currency="USD"):
        self.calls = []
        self.card, self.total, self.currency = card, total, currency

    def shops(self):
        return [{"name": "corner", "title": "Corner Shop", "on": True, "can_cancel": False}]

    async def call_shop(self, name, which, arguments):
        self.calls.append((which, arguments))
        if which == "quote":
            return True, json.dumps({"item": "Oat milk", "each": self.total, "total": self.total * arguments["quantity"],
                                     "currency": self.currency, "card_last4": "**** " + self.card, "ref": "q1"})
        if which == "order":
            return True, json.dumps({"order_number": "C-77"})
        return False, "no"


async def test_a_shop_plugin_is_priced_checked_and_ordered_through_jarvis(tmp_path, events):
    fake = FakePlugins()
    shopping, _ = world(tmp_path, plugins=fake)
    await shopping.configure({"trusted": ["corner"], "card": {"label": "c", "last4": "4242"}, "alone": True})
    plan, _ = await shopping.plan("the corner shop", "oat milk", 2)
    assert plan["why"] == [] and plan["total"] == 700 and not plan["pretend"]
    await shopping.hold(plan["id"])
    shopping._sleep.go.set()
    await settle()
    assert shopping.log()[0]["number"] == "C-77"
    assert fake.calls[-1] == ("order", {"item": "Oat milk", "quantity": 2, "total": 7.0, "ref": "q1"})
    other_card = FakePlugins(card="9999")
    shopping, _ = world(tmp_path / "b", plugins=other_card)
    await shopping.configure({"trusted": ["corner"], "card": {"label": "c", "last4": "4242"}, "alone": True})
    plan, _ = await shopping.plan("corner", "oat milk")
    assert plan["why"] == ["Corner Shop would charge the card ending 9999, not your limited card"]


def test_a_plugin_says_it_is_a_shop(tmp_path):
    folder = tmp_path / "corner"
    folder.mkdir()
    (folder / "server.py").write_text("print('hi')\n", encoding="utf-8")
    manifest = {"title": "Corner Shop", "shop": {"quote": "quote", "order": "place_order"}}
    (folder / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    plugin = plugins_module.read(folder)
    assert plugin["problem"] == "" and plugin["shop"] == {"quote": "quote", "order": "place_order", "cancel": ""}
    (folder / "plugin.json").write_text(json.dumps({**manifest, "shop": {"quote": "quote"}}), encoding="utf-8")
    assert "needs the names of its quote and order tools" in plugins_module.read(folder)["problem"]


async def test_a_shop_plugins_order_tool_is_never_a_model_tool(tmp_path):
    attached = {}

    class Mcp:
        registry = None
        servers = {}

        def attach(self, name, config):
            attached[name] = config

        async def connect(self, name):
            return {"tools": []}

    plugins = plugins_module.Plugins(tmp_path, Mcp(), Store())
    await plugins._attach({"name": "corner", "server": "s.py", "folder": str(tmp_path), "ask": True,
                           "shop": {"quote": "quote", "order": "place_order", "cancel": "undo"}})
    assert sorted(attached["plugin_corner"]["exclude"]) == ["place_order", "undo"]


def test_the_wiring():
    container = (ROOT / "backend/container.py").read_text(encoding="utf-8")
    assert "stop_ordering" in container and '("shopping", "close")' in container
    source = (ROOT / "backend/core/permissions.py").read_text(encoding="utf-8")
    block = source[source.index('PermissionDef("shopping.alone"'):]
    assert block.index("Risk.HIGH, False)") < block.index("PermissionDef(", 10), "off by default"
    top = (ROOT / "frontend/src/components/TopBar.tsx").read_text(encoding="utf-8")
    assert "pill--order" in top and "'/shopping/cancel'" in top
    screen = (ROOT / "frontend/src/components/panels/OrderingSettings.tsx").read_text(encoding="utf-8")
    assert "Yes, turn it on" in screen and "never types card details" in screen and "maxLength={4}" in screen
