"""2.0 Command Center (spec section 18): one overview page with a live tile per part,
the Security Center (see and act), and the Models screen (see and pick)."""
from __future__ import annotations


import pytest

from backend.ai import specialists
from backend.services import command_center as cc_module
from backend.services.command_center import ORDER, CommandCenter, choose, models_view


class Ollama:
    def __init__(self, running=True):
        self.running = running
        self.overrides_set = {}
        self.installed = ["gemma4:12b", "qwen2.5:latest", "qwen2.5-coder:14b", "gemma3:latest", "deepseek-r1:latest"]

    async def available(self):
        return self.running

    async def models(self):
        return list(self.installed)

    async def loaded(self):
        return [{"model": "gemma4:12b", "vram_gb": 10.9, "size_gb": 11.2, "until": ""}]

    async def resolve_for(self, purpose):
        return self.overrides_set.get(purpose) or {"coding": "qwen2.5-coder:14b", "vision": "gemma3:latest"}.get(
            purpose, "gemma4:12b")

    async def routing_table(self):
        return {p: await self.resolve_for(p) for p in ("conversation", "fast", "reasoning", "coding", "vision")}

    def overrides(self):
        return {}

    def set_override(self, purpose, model):
        if model:
            self.overrides_set[purpose] = model
        else:
            self.overrides_set.pop(purpose, None)


class Orchestrator:
    def __init__(self, ollama):
        self.providers = {"ollama": ollama} if ollama else {}
        self.state = "idle"

    def _provider_order(self):
        return ["ollama"]


class Guardian:
    def __init__(self, locked=False, week=None):
        self.locked, self.week = locked, week or {}

    async def status(self):
        return {"locked": self.locked, "reason": "too many risky actions" if self.locked else "",
                "since": "2026-12-05T20:00:00+00:00" if self.locked else "", "ai": True, "week": self.week}


class Health:
    def __init__(self, overall="online", checks=None):
        self.overall, self.checks = overall, checks or {}

    def last(self):
        return {"overall": self.overall, "checks": self.checks}


class Metrics:
    def latest(self):
        return {"cpu": 12.5, "mem": 61.0, "disk": 87.0}


class Broken:
    async def stats(self):
        raise RuntimeError("the agents table is locked")


@pytest.fixture
def services(db, settings_store, activity):
    ollama = Ollama()
    return {"db": db, "settings_store": settings_store, "activity": activity, "orchestrator": Orchestrator(ollama),
            "guardian": Guardian(), "health": Health(), "metrics": Metrics()}


async def test_every_part_gets_a_tile_in_order(services):
    view = await CommandCenter(services).overview()
    assert [t["key"] for t in view["tiles"]] == list(ORDER)
    assert len(view["tiles"]) == 14, "the spec's 13 parts plus backups"
    for tile in view["tiles"]:
        assert tile["title"] and tile["panel"] and tile["value"], tile
        assert tile["tone"] in ("ok", "warn", "bad", "unknown")


async def test_tiles_are_read_from_the_parts(services):
    tiles = {t["key"]: t for t in (await CommandCenter(services).overview())["tiles"]}
    assert tiles["ai"]["value"] == "gemma4:12b" and "10.9 GB" in tiles["ai"]["detail"]
    assert tiles["system"]["value"] == "CPU 12.5% · RAM 61.0% · disk 87.0%"
    assert tiles["security"]["value"] == "All clear" and tiles["security"]["tone"] == "ok"
    assert "maths deepseek-r1" in tiles["models"]["detail"], "the model that answers: the built-in one isn't here"
    assert tiles["memory"]["value"] == "0 things remembered"
    assert tiles["models"]["panel"] == "models" and tiles["backups"]["panel"] == "system"


async def test_a_part_that_is_missing_or_broken_says_so(services):
    services["agent_orchestrator"] = Broken()
    tiles = {t["key"]: t for t in (await CommandCenter(services).overview())["tiles"]}
    assert tiles["agents"]["tone"] == "unknown" and tiles["agents"]["value"] == "Couldn't be read"
    assert "locked" in tiles["agents"]["detail"]
    assert tiles["backups"]["value"] == "Not running"
    assert tiles["remote"]["tone"] == "unknown", "no number is made up for a part that isn't there"


async def test_a_slow_part_cant_hold_up_the_page(services, monkeypatch):
    import asyncio

    class Slow:
        async def stats(self):
            await asyncio.sleep(5)

    monkeypatch.setattr(cc_module, "PART_SECONDS", 0.2)
    services["agent_orchestrator"] = Slow()
    tiles = {t["key"]: t for t in (await CommandCenter(services).overview())["tiles"]}
    assert tiles["agents"]["value"] == "Didn't answer in time"


async def test_lockdown_and_problems_need_attention(services):
    services["guardian"] = Guardian(locked=True)
    services["health"] = Health("degraded", {"tasks": {"status": "offline"}})
    view = await CommandCenter(services).overview()
    tiles = {t["key"]: t for t in view["tiles"]}
    assert tiles["security"]["value"] == "LOCKED DOWN" and tiles["security"]["tone"] == "bad"
    assert "too many risky actions" in tiles["security"]["detail"]
    assert tiles["system"]["tone"] == "warn" and "tasks down" in tiles["system"]["detail"]
    assert "security" in view["attention"] and "system" in view["attention"]


async def test_nobody_looking_isnt_a_fault(services):
    services["health"] = Health("degraded", {"realtime": {"status": "degraded"}, "tasks": {"status": "online"}})
    tiles = {t["key"]: t for t in (await CommandCenter(services).overview())["tiles"]}
    assert tiles["system"]["tone"] == "ok" and tiles["system"]["detail"] == "Health: every part working"
    services["health"] = Health("degraded", {"wake_word": {"status": "degraded"}})
    tiles = {t["key"]: t for t in (await CommandCenter(services).overview())["tiles"]}
    assert tiles["system"]["tone"] == "warn" and tiles["system"]["detail"] == "Health: wake word degraded"


async def test_blocked_actions_this_week_show(services):
    services["guardian"] = Guardian(week={"blocked": 2, "asked": 5})
    tiles = {t["key"]: t for t in (await CommandCenter(services).overview())["tiles"]}
    assert tiles["security"]["detail"].startswith("2 blocked · 5 asked first this week")
    assert tiles["security"]["tone"] == "warn"


async def test_ollama_off_is_bad_when_nothing_else_can_answer(services):
    services["orchestrator"].providers["ollama"].running = False
    tiles = {t["key"]: t for t in (await CommandCenter(services).overview())["tiles"]}
    assert tiles["ai"]["value"] == "Ollama is off" and tiles["ai"]["tone"] == "bad"
    assert tiles["models"]["value"] == "Ollama is off", "not '0 models installed'"


def test_times_read_naturally():
    from datetime import datetime

    from backend.services.command_center import _short_time

    now = datetime(2026, 12, 5, 16, 0).astimezone()
    assert _short_time(datetime(2026, 12, 5, 15, 35).astimezone().isoformat(), now) == "today 15:35"
    assert _short_time(datetime(2026, 12, 4, 9, 10).astimezone().isoformat(), now) == "yesterday 09:10"
    assert _short_time(datetime(2026, 12, 1, 18, 0).astimezone().isoformat(), now) == "Tue 1 Dec 18:00"
    assert _short_time("", now) == ""


# ---------------------------------------------------------------------------
# the Models screen
# ---------------------------------------------------------------------------
async def test_the_models_screen_shows_what_does_what(services):
    view = await models_view(services)
    assert view["running"] and view["loaded"][0]["vram_gb"] == 10.9
    routes = {r["purpose"]: r for r in view["routing"]}
    assert routes["conversation"]["model"] == "gemma4:12b" and routes["conversation"]["how"] == "automatic"
    experts = {r["purpose"]: r for r in view["specialists"]}
    # The model that really answers: the built-in maths model isn't installed in this fake, the next best is.
    assert experts["specialist:maths"]["model"] == "deepseek-r1:latest" and experts["specialist:maths"]["installed"]
    assert experts["specialist:maths"]["default"] == specialists.MATHS_MODEL
    assert experts["specialist:physics"]["installed"] is False
    assert experts["specialist:physics"]["instead"] == "the science model (deepseek-r1:latest)"
    assert experts["specialist:health"]["installed"] is False, "medgemma isn't installed in this fake"


async def test_picking_a_model_is_saved_and_used(services, settings_store):
    result = await choose(services, "coding", "qwen2.5:latest")
    assert result["message"] == "From now on coding uses qwen2.5:latest."
    assert (await settings_store.get("local_routing"))["coding"] == "qwen2.5:latest"
    view = await models_view(services)
    assert {r["purpose"]: r for r in view["routing"]}["coding"]["how"] == "you chose it"

    await choose(services, "coding", "")
    assert "coding" not in (await settings_store.get("local_routing"))


async def test_only_installed_models_can_be_picked(services):
    with pytest.raises(ValueError, match="isn't installed"):
        await choose(services, "coding", "llama-not-here")
    with pytest.raises(ValueError, match="isn't installed"):
        await choose(services, "specialist:maths", "llama-not-here")
    with pytest.raises(ValueError):
        await choose(services, "nonsense", "gemma4:12b")


async def test_picking_a_specialist_changes_where_its_questions_go(services, settings_store):
    result = await choose(services, "specialist:maths", "qwen2.5")
    assert result["message"] == "The maths model is now qwen2.5."
    assert specialists.model_for("maths", settings_store) == "qwen2.5:latest"
    view = await models_view(services)
    assert {r["purpose"]: r for r in view["specialists"]}["specialist:maths"]["how"] == "you chose it"

    await choose(services, "specialist:maths", "")
    assert specialists.model_for("maths", settings_store) == specialists.MATHS_MODEL, "back to the built-in one"


async def test_the_specialist_tool_asks_the_picked_model(services, settings_store, registry, monkeypatch):
    from backend.ai.tools import specialist_tools

    asked = []

    async def fake_ask(host, chosen, question, earlier=(), keep_alive=None):
        asked.append(chosen.model)
        return {"text": "4", "model": chosen.model, "seconds": 1.0, "thought_seconds": 0.0}

    monkeypatch.setattr(specialists, "ask", fake_ask)
    services["orchestrator"].providers["ollama"].host = "http://127.0.0.1:9"
    specialist_tools.register(registry)
    registry.context._services.update(orchestrator=services["orchestrator"], settings_store=settings_store)
    await choose(services, "specialist:maths", "qwen2.5")
    result = await registry.dispatch("ask_specialist", {"subject": "maths", "question": "what is 2+2"})
    assert result.ok and asked == ["qwen2.5:latest"]


def test_the_routes(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import command_routes
    from backend.api.deps import current_user

    async def fake_choose(services, purpose, model):
        if model == "missing":
            raise ValueError("missing isn't installed.")
        return {"message": f"From now on {purpose} uses {model}."}

    async def fake_view(services):
        return {"routing": [], "specialists": []}

    async def fake_overview(self):
        return {"tiles": [{"key": "ai"}], "attention": []}

    monkeypatch.setattr(cc_module, "choose", fake_choose)
    monkeypatch.setattr(cc_module, "models_view", fake_view)
    monkeypatch.setattr(cc_module.CommandCenter, "overview", fake_overview)
    app = FastAPI()
    app.include_router(command_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    client = TestClient(app)
    assert client.get("/api/command-center").json()["tiles"] == [{"key": "ai"}]
    assert client.get("/api/models").json()["routing"] == []
    picked = client.put("/api/models", json={"purpose": "coding", "model": "qwen2.5"})
    assert picked.status_code == 200 and picked.json()["message"] == "From now on coding uses qwen2.5."
    refused = client.put("/api/models", json={"purpose": "coding", "model": "missing"})
    assert refused.status_code == 400 and "isn't installed" in refused.json()["detail"]


@pytest.mark.parametrize("said, key", [
    ("command center", "command"), ("the command centre", "command"), ("dashboard", "command"),
    ("security", "security"), ("security center", "security"), ("models", "models"), ("ai status", "models"),
])
def test_saying_their_names_opens_them(said, key):
    from backend.ai.tools.ui_tools import which_panel

    assert which_panel(said, exact=True) == key


def test_help_lists_it():
    from backend.services import help as help_module

    section = next(s for s in help_module.SECTIONS if s.key == "command")
    assert {line.tool for line in section.lines} == {"open_panel", "local_models"}


async def test_the_shortcut_is_a_setting_with_a_default(settings_store):
    assert (await settings_store.get("shortcuts"))["command_center"] == "ctrl+shift+j"
