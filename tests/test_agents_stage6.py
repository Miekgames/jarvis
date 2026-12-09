"""Stage 6, the agents.

The owner's choices this follows (2026-12-04):
* six under JARVIS Core -- Developer, Research, Computer, Memory, Manager -- with the Security
  Guardian watching every step; the old helpers folded in, their names still accepted;
* the owner goes first on the one graphics card: agents wait between steps;
* hand-offs: Core splits a job, parts that don't wait on each other run at once, agents ask each
  other; each stays inside its own permissions, and every run can be watched and stopped;
* permissions per agent: taking away works anywhere and at once, giving only at the PC, and a
  one-job permission ends with the job.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.ai.tools import build_registry
from backend.core.background import BACKGROUND
from backend.core.util import now_iso
from backend.intelligence import agents as agents_mod
from backend.intelligence.agents import AGENTS, ALIASES, NEVER_TOOLS, AgentOrchestrator, parse_plan, resolve


class Activity:
    async def record(self, *a, **k):
        pass


class Brain:
    """A stand-in for the orchestrator: scripted agent runs, a scripted planner, calls recorded."""

    def __init__(self, plan=None, behave=None, searches=True):
        self.plan, self.behave, self.searches = plan, behave or {}, searches
        self.ran, self.said, self.owner_waits, self.running, self.most_at_once = [], [], 0, 0, 0
        self.background_seen = []

    async def owner_first(self):
        self.owner_waits += 1

    async def ask(self, prompt, system="", purpose="fast", max_tokens=None, use_tools=False, temperature=None):
        if "Split this job" in prompt:
            return self.plan or ""
        return "Summary: everything the reports say."

    async def say_later(self, conversation_id, text, source="jarvis"):
        self.said.append((conversation_id, text))

    async def run_agent(self, objective, system="", purpose="conversation", max_iterations=10, on_step=None,
                        registry=None, task_id=None):
        key = next(k for k, spec in AGENTS.items() if system.startswith(spec.system[:40]))
        self.ran.append({"agent": key, "objective": objective, "system": system,
                         "tools": {s["name"] for s in registry.schemas()}})
        self.background_seen.append(BACKGROUND.get())
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        try:
            action = self.behave.get(key)
            if callable(action):
                result = await action(objective, system, registry, on_step)
            else:
                await asyncio.sleep(0.05)
                result = {"text": f"{key} did: {objective[:40]}", "trace": [], "iterations": 1}
            if key == "research" and self.searches and not result.get("trace"):
                # Research that never looked anything up is retried; scripted runs count as having searched.
                result = {**result, "trace": [{"tool": "web_search", "arguments": {}, "success": True}]}
            return result
        finally:
            self.running -= 1


# Each agent's own boundary, with every capability switched on (the global switches
# of the public edition are tested in test_security.py).
pytestmark = pytest.mark.usefixtures("everything_granted")


@pytest.fixture
async def hub(db, settings_store, permissions, confirmations, audit):
    def make(brain=None, guardian=None):
        services = {"permissions": permissions, "audit": audit}
        if guardian is not None:
            services["guardian"] = guardian
        registry = build_registry(services)
        return AgentOrchestrator(db, brain or Brain(), registry, permissions, Activity(),
                                 settings_store=settings_store, audit=audit)
    return make


async def _done(hub, run_id, timeout=10):
    for _ in range(int(timeout / 0.05)):
        record = await hub.get(run_id)
        if record["status"] not in ("queued", "running"):
            return record
        await asyncio.sleep(0.05)
    raise AssertionError(f"{run_id} never finished: {record}")


# -- the line-up ----------------------------------------------------------------------------------------
def test_the_six_and_the_old_names():
    assert set(AGENTS) == {"core", "developer", "research", "computer", "memory", "manager"}
    for old, new in (("coder", "developer"), ("researcher", "research"), ("files", "computer"),
                     ("system", "computer"), ("planner", "manager"), ("comms", "manager"),
                     ("meeting", "manager"), ("general", "core")):
        assert ALIASES[old] == new and resolve(old) == new
    assert resolve("toaster") is None


@pytest.mark.parametrize("job,agent", [
    ("there's a bug in my script, the traceback says KeyError", "developer"),
    ("research the best budget GPUs and compare reviews", "research"),
    ("why is my pc so slow, check what's using the cpu", "computer"),
    ("tidy my downloads folder", "computer"),
    ("remind me about the dentist and put it in my calendar", "manager"),
    ("what do you know about me, anything outdated in my memories?", "memory"),
])
async def test_each_job_finds_its_agent(hub, job, agent):
    assert hub().select(job)["agent"] == agent


# -- boundaries -------------------------------------------------------------------------------------------
async def test_each_agent_is_handed_only_its_own_tools(hub):
    h = hub()
    research = await h.allowed_tools(AGENTS["research"])
    computer = await h.allowed_tools(AGENTS["computer"])
    developer = await h.allowed_tools(AGENTS["developer"])
    assert "web_search" in research and "read_webpage" in research
    assert not research & {"write_file", "delete_file", "run_command", "remember", "send_email"}
    assert {"run_command", "delete_file", "sound_output", "troubleshoot", "do_on_pc"} <= computer
    assert {"run_tests", "git_commit", "start_project", "run_command"} <= developer
    every = set().union(*[await h.allowed_tools(spec) for spec in AGENTS.values()])
    assert not every & NEVER_TOOLS, "nothing that changes JARVIS itself, its security or who reaches it"
    assert "send_email" in await h.allowed_tools(AGENTS["manager"]), "drafting and sending -- which always asks"


async def test_a_tool_it_isnt_given_is_refused_when_asked_for(hub):
    async def overreach(objective, system, registry, on_step):
        refused = await registry.dispatch("delete_file", {"path": "C:/x/report.docx"})
        return {"text": refused.message, "trace": [], "iterations": 1}

    brain = Brain(behave={"research": overreach})
    h = hub(brain)
    run = await h.dispatch("clean up", agent="research")
    record = await _done(h, run["run_id"])
    said = record["result"]["text"]
    assert "isn't allowed to use 'delete_file'" in said and "Computer" in said, "says who can"
    assert "delete_file" not in brain.ran[0]["tools"], "and it was never shown it"


async def test_the_guardian_checks_every_agent_step(hub):
    class Guardian:
        def __init__(self):
            self.seen = []

        async def check(self, tool, arguments, permission="", risk="low", conversation_id=None, task_id=None):
            from backend.security import rules

            self.seen.append(tool)
            return rules.check(tool, arguments, permission, risk)

    async def wipe(objective, system, registry, on_step):
        result = await registry.dispatch("run_command", {"command": "format c:"})
        return {"text": result.message, "trace": [], "iterations": 1}

    guardian = Guardian()
    h = hub(Brain(behave={"computer": wipe}), guardian=guardian)
    record = await _done(h, (await h.dispatch("free up space", agent="computer"))["run_id"])
    assert "Security Guardian blocked" in record["result"]["text"] and guardian.seen == ["run_command"]


async def test_taking_a_permission_away_works_anywhere_and_at_once(hub):
    h = hub()
    assert "web_search" in await h.allowed_tools(AGENTS["research"])
    done = await h.set_permission("research", "web.search", False, at_pc=False)
    assert done["changed"]
    assert "web_search" not in await h.allowed_tools(AGENTS["research"])


async def test_giving_one_only_at_the_pc(hub):
    h = hub()
    with pytest.raises(PermissionError):
        await h.set_permission("research", "files.write", True, at_pc=False)
    assert "write_file" not in await h.allowed_tools(AGENTS["research"])
    await h.set_permission("research", "files.write", True, at_pc=True)
    assert "write_file" in await h.allowed_tools(AGENTS["research"])
    # Taking it back is from anywhere; putting a default back is giving again.
    await h.set_permission("research", "files.write", False, at_pc=False)
    await h.set_permission("research", "web.search", False, at_pc=False)
    with pytest.raises(PermissionError):
        await h.reset_permissions("research", at_pc=False)
    await h.reset_permissions("research", at_pc=True)
    assert "web_search" in await h.allowed_tools(AGENTS["research"])


async def test_a_one_job_permission_ends_with_the_job(hub):
    gate = asyncio.Event()

    async def slow(objective, system, registry, on_step):
        await gate.wait()
        await registry.refresh()
        return {"text": "write_file" in {s["name"] for s in registry.schemas()} and "could write" or "couldn't",
                "trace": [], "iterations": 1}

    h = hub(Brain(behave={"research": slow}))
    run = (await h.dispatch("save the findings", agent="research"))["run_id"]
    await asyncio.sleep(0.05)
    with pytest.raises(PermissionError):
        await h.grant_for_run(run, "files.write", at_pc=False)
    await h.grant_for_run(run, "files.write", at_pc=True)
    gate.set()
    record = await _done(h, run)
    assert record["result"]["text"] == "could write"
    assert record["extra_permissions"] == [], "gone when the job ended"
    assert "write_file" not in await h.allowed_tools(AGENTS["research"], run)


# -- the owner goes first ----------------------------------------------------------------------------------
async def test_agents_give_way_to_the_owner(hub):
    async def two_steps(objective, system, registry, on_step):
        await registry.dispatch("calculate", {"expression": "2+2"})
        await registry.dispatch("calculate", {"expression": "3+3"})
        return {"text": "done", "trace": [], "iterations": 2}

    brain = Brain(behave={"research": two_steps})
    h = hub(brain)
    await _done(h, (await h.dispatch("sums", agent="research"))["run_id"])
    assert brain.owner_waits == 2, "it waited for the owner before each step"
    assert brain.background_seen == [True], "and its model calls are marked background"


# -- failing, retrying, restarting --------------------------------------------------------------------------
async def test_a_failed_run_tries_once_more_with_what_went_wrong(hub):
    tries = []

    async def flaky(objective, system, registry, on_step):
        tries.append(system)
        if len(tries) == 1:
            raise RuntimeError("the site was down")
        return {"text": "got it the second time", "trace": [], "iterations": 1}

    h = hub(Brain(behave={"research": flaky}))
    record = await _done(h, (await h.dispatch("find the price", agent="research"))["run_id"])
    assert record["status"] == "completed" and record["attempt"] == 2
    assert "the site was down" in tries[1] and "different" in tries[1]


async def test_research_that_answers_without_looking_anything_up_tries_again(hub):
    # A real run: asked which apps use the most memory, Research asked back instead of searching.
    tries = []

    async def lazy_then_looks(objective, system, registry, on_step):
        tries.append(system)
        if len(tries) == 1:
            return {"text": "Which apps do you mean? Would you like me to look?", "trace": [], "iterations": 1}
        return {"text": "Chrome often uses 2-4 GB (per the vendor's page).", "iterations": 2,
                "trace": [{"tool": "web_search", "arguments": {"query": "chrome memory use"}, "success": True}]}

    h = hub(Brain(behave={"research": lazy_then_looks}, searches=False))
    record = await _done(h, (await h.dispatch("is 3 GB normal for Chrome?", agent="research"))["run_id"])
    assert record["status"] == "completed" and record["attempt"] == 2
    assert "without looking anything up" in tries[1] and "web_search first" in tries[1]
    assert "2-4 GB" in record["result"]["text"]


async def test_research_that_never_looks_anything_up_says_so(hub):
    async def never(objective, system, registry, on_step):
        return {"text": "It's probably fine.", "trace": [], "iterations": 1}

    h = hub(Brain(behave={"research": never}, searches=False))
    record = await _done(h, (await h.dispatch("is 3 GB normal for Chrome?", agent="research"))["run_id"])
    assert record["attempt"] == 2
    assert record["result"]["text"].startswith("⚠️ Not looked up") and record["result"]["unchecked"]


async def test_an_agent_that_only_says_what_it_will_do_next_is_sent_back_to_do_it(hub):
    # A real run: "...4. MsMpEng.exe 527 MB. I will now research whether these are normal." -- and it ended.
    tries = []

    async def announces(objective, system, registry, on_step):
        tries.append(system)
        if len(tries) == 1:
            return {"text": "llama-server.exe uses 2036 MB. I will now research whether that is normal.",
                    "trace": [], "iterations": 1}
        return {"text": "llama-server.exe uses 2036 MB; Research says that's normal for a 3B model.",
                "trace": [], "iterations": 2}

    h = hub(Brain(behave={"computer": announces}))
    record = await _done(h, (await h.dispatch("what's using my memory and is it normal", agent="computer"))["run_id"])
    assert record["status"] == "completed" and record["attempt"] == 2
    assert "I will now research whether that is normal" in tries[1] and "ask_agent" in tries[1]
    assert agents_mod._stopped_short("Done. Would you like me to close it?").startswith("Would you like me to")
    assert agents_mod._stopped_short("Marshall in the docs says 4 GB is typical.") == ""


def test_agents_are_told_nobody_can_answer_mid_job_and_offers_are_not_actions():
    assert "never end with a question or an offer" in agents_mod._HONEST
    assert agents_mod._looked_up({"trace": [{"tool": "browser_read"}]})
    assert not agents_mod._looked_up({"trace": [{"tool": "calculate"}]}) and not agents_mod._looked_up({})


async def test_a_run_that_fails_twice_says_why(hub):
    async def broken(objective, system, registry, on_step):
        raise RuntimeError("no network")

    h = hub(Brain(behave={"research": broken}))
    record = await _done(h, (await h.dispatch("find the price", agent="research"))["run_id"])
    assert record["status"] == "failed" and "no network" in record["error"]


async def test_after_a_restart_a_run_picks_up_once(hub, db, monkeypatch):
    brain = Brain()
    h = hub(brain)
    for rid, kind, parent, attempt in (("run_a", "single", "", 1), ("run_b", "step", "run_t", 1),
                                       ("run_c", "single", "", 2)):
        await db.execute("INSERT INTO agent_runs (id, agent, objective, status, created_at, kind, parent_id, attempt)"
                         " VALUES (?,?,?,?,?,?,?,?)", (rid, "researcher", "look it up", "running", now_iso(),
                                                       kind, parent, attempt))
    monkeypatch.setattr(agents_mod, "RESUME_DELAY_S", 0.0)
    assert await h.recover() == 3
    assert (await h.get("run_b"))["status"] == "cancelled", "a part of a team: the team re-runs it"
    assert (await h.get("run_c"))["status"] == "cancelled", "only once"
    record = await _done(h, "run_a")
    assert record["status"] == "completed" and record["agent"] == "research", "under its new name"
    assert "restarted" in brain.ran[0]["system"] and "already done" in brain.ran[0]["system"]


# -- hand-offs ----------------------------------------------------------------------------------------------
async def test_an_agent_asks_another_and_gets_the_answer(hub):
    async def asks(objective, system, registry, on_step):
        assert "ask_agent" in {s["name"] for s in registry.schemas()}
        got = await registry.dispatch("ask_agent", {"agent": "computer", "question": "How much RAM is free?"})
        return {"text": got.message, "trace": [], "iterations": 1}

    async def answers(objective, system, registry, on_step):
        assert "ask_agent" not in {s["name"] for s in registry.schemas()}, "no further than two deep"
        assert "Research agent asked you this" in system
        return {"text": "9.2 GB free", "trace": [], "iterations": 1}

    h = hub(Brain(behave={"research": asks, "computer": answers}))
    record = await _done(h, (await h.dispatch("is there room for a bigger model?", agent="research"))["run_id"])
    assert "Computer answered" in record["result"]["text"] and "9.2 GB" in record["result"]["text"]
    kinds = [m["kind"] for m in await h.messages()]
    assert "question" in kinds and "answer" in kinds
    child = (await h.children(record["id"]))[0]
    assert child["kind"] == "handoff" and child["agent"] == "computer"


# -- teams --------------------------------------------------------------------------------------------------
PLAN = json.dumps({"steps": [
    {"id": "a", "agent": "research", "task": "Find the three best budget GPUs", "after": []},
    {"id": "b", "agent": "computer", "task": "Check this PC's power supply and slot", "after": []},
    {"id": "c", "agent": "manager", "task": "Add a reminder to buy the best fit on Friday", "after": ["a", "b"]},
]})


async def test_core_splits_a_job_runs_parts_together_and_reports(hub):
    async def research(objective, system, registry, on_step):
        await asyncio.sleep(0.2)
        return {"text": "RX 7600, RTX 4060, Arc B580", "trace": [], "iterations": 1}

    async def computer(objective, system, registry, on_step):
        await asyncio.sleep(0.2)
        return {"text": "650 W supply, one free x16 slot", "trace": [], "iterations": 1}

    async def manager(objective, system, registry, on_step):
        assert "RX 7600" in system and "650 W" in system, "it gets what the earlier parts found"
        return {"text": "Reminder set for Friday 10:00", "trace": [], "iterations": 1}

    brain = Brain(plan="Here you go:\n" + PLAN, behave={"research": research, "computer": computer,
                                                        "manager": manager})
    h = hub(brain)
    started = await h.team("find me a GPU upgrade and remind me to buy it", conversation_id="conv_1")
    record = await _done(h, started["run_id"])
    assert record["status"] == "completed" and record["kind"] == "team"
    assert brain.most_at_once == 2, "research and computer ran at the same time"
    assert [r["agent"] for r in brain.ran][-1] == "manager"
    report = record["result"]["text"]
    assert report.count("✅") == 3 and "Summary" in report
    assert brain.said and brain.said[0][0] == "conv_1" and "Your agents finished" in brain.said[0][1]
    assert [s["status"] for s in record["plan"]["steps"]] == ["completed"] * 3
    assert {c["kind"] for c in await h.children(record["id"])} == {"step"}


async def test_a_part_that_fails_goes_to_core_and_what_needed_it_is_skipped(hub):
    async def broken(objective, system, registry, on_step):
        raise RuntimeError("blocked by the site")

    brain = Brain(plan=PLAN, behave={"research": broken, "core": broken})
    h = hub(brain)
    record = await _done(h, (await h.team("find me a GPU upgrade and remind me"))["run_id"])
    steps = {s["id"]: s for s in record["plan"]["steps"]}
    assert steps["a"]["status"] == "failed" and steps["a"]["by"] == "core", "Core tried another way"
    assert steps["b"]["status"] == "completed"
    assert steps["c"]["status"] == "skipped", "it needed the failed part"
    assert record["status"] == "failed"
    report = record["result"]["text"]
    assert "❌" in report and "⏭️" in report and "✅" in report


async def test_stopping_a_team_stops_its_agents(hub):
    async def forever(objective, system, registry, on_step):
        await asyncio.sleep(30)

    brain = Brain(plan=PLAN, behave={"research": forever, "computer": forever})
    h = hub(brain)
    team = (await h.team("find me a GPU upgrade"))["run_id"]
    for _ in range(40):
        if len(await h.children(team)) == 2:
            break
        await asyncio.sleep(0.05)
    await h.stop(team)
    record = await _done(h, team)
    assert record["status"] == "cancelled"
    for child in await h.children(team):
        assert (await _done(h, child["id"]))["status"] == "cancelled"


def test_the_plan_is_cleaned():
    raw = json.dumps({"steps": [
        {"id": "x", "agent": "coder", "task": "fix it", "after": ["y", "x", "nope"]},
        {"id": "y", "agent": "wizard", "task": "do magic", "after": ["x"]},
        {"id": "z", "agent": "research", "task": "", "after": []},
    ] + [{"id": str(i), "agent": "research", "task": f"t{i}", "after": []} for i in range(8)]})
    steps = parse_plan(raw)
    assert len(steps) <= agents_mod.MAX_STEPS
    assert steps[0] == {"id": "x", "agent": "developer", "task": "fix it", "after": []}, "no loops, no strangers"
    assert steps[1]["agent"] == "core" and steps[1]["after"] == ["x"]
    assert all(s["task"] for s in steps)
    assert parse_plan("I can't do that") == [] and parse_plan("{not json}") == []


# -- watching -----------------------------------------------------------------------------------------------
async def test_each_agent_s_record(hub):
    async def broken(objective, system, registry, on_step):
        raise RuntimeError("nope")

    h = hub(Brain(behave={"computer": broken}))
    await _done(h, (await h.dispatch("look it up", agent="research"))["run_id"])
    await _done(h, (await h.dispatch("fix the pc", agent="computer"))["run_id"])
    performance = await h.performance()
    assert performance["research"]["completed"] == 1 and performance["research"]["success_rate"] == 1.0
    assert performance["computer"]["failed"] == 1 and performance["computer"]["success_rate"] == 0.0
    assert performance["computer"]["retried"] == 1 and "nope" in performance["computer"]["last_problem"]["error"]
    roster = await h.roster()
    assert [r["key"] for r in roster] == ["core", "developer", "research", "computer", "memory", "manager",
                                          "guardian"]
    assert roster[2]["performance"]["completed"] == 1 and roster[2]["tool_count"] > 3


# -- the tools ----------------------------------------------------------------------------------------------
async def test_agent_tools_through_the_registry(hub, monkeypatch):
    h = hub(Brain(plan=PLAN))
    registry = build_registry({"agent_orchestrator": h})
    started = await registry.dispatch("team_task", {"objective": "find me a GPU upgrade"},
                                      conversation_id="conv_9")
    assert started.ok and "Your agents are on it" in started.message
    await _done(h, started.data["run_id"])

    from backend.security import context as security_context

    security_context.set_origin(local=False, device="phone")
    security_context.begin("let research write files", "text")
    given = await registry.dispatch("agent_permissions", {"agent": "research", "permission": "files.write",
                                                          "allowed": True})
    assert not given.ok and "only be done at the PC" in given.message
    taken = await registry.dispatch("agent_permissions", {"agent": "research", "permission": "web.search",
                                                          "allowed": False})
    assert taken.ok and "can no longer" in taken.message
    listing = await registry.dispatch("agent_permissions", {})
    assert listing.ok and "Research:" in listing.message
    stopped = await registry.dispatch("stop_agent", {"all": True})
    assert stopped.ok


def test_local_models_are_shown_only_the_agent_s_tools():
    from backend.ai.orchestrator import Orchestrator

    registry = build_registry({})
    offered = [s for s in registry.schemas() if s["name"] in {"web_search", "read_webpage", "calculate"}]
    offered.append(agents_mod.ASK_AGENT_SCHEMA)
    fake = SimpleNamespace(registry=registry, settings_store=SimpleNamespace(get_cached=lambda k, d: {}))
    shown = Orchestrator._tools_for_provider(fake, "ollama", offered, "delete my files and research GPUs")
    assert {s["name"] for s in shown} == {"web_search", "read_webpage", "calculate", "ask_agent"}
    assert shown[0]["name"] == "ask_agent"


@pytest.mark.asyncio
async def test_tools_that_change_things_need_a_change_permission_too(hub):
    """Closing tabs or sending files to the phone declare a reading permission; Research still can't."""
    h = hub()
    research = await h.allowed_tools(agents_mod.AGENTS["research"])
    for name in ("chrome_close_tabs", "chrome_switch_tab", "send_file_to_device", "watch_topic",
                 "content_filter", "trash"):
        assert name not in research, name
    assert {"web_search", "read_webpage", "chrome_tabs"} <= research
    computer = await h.allowed_tools(agents_mod.AGENTS["computer"])
    assert {"chrome_close_tabs", "send_file_to_device"} <= computer
    assert "content_filter" not in computer
    why = h.why_not(agents_mod.AGENTS["research"], "chrome_close_tabs")
    assert "apps.close" in why and "Computer" in why


@pytest.mark.parametrize("said, expected", [
    ("get my agents to find what's using my memory and look up fixes",
     ("team", "find what's using my memory and look up fixes")),
    ("have the agents work on planning my move to Denver", ("team", "planning my move to Denver")),
    ("agents: compare the three best budget GPUs", ("team", "compare the three best budget GPUs")),
    ("ask the research agent to compare the Pixel 9 and the iPhone 16",
     ("research", "compare the Pixel 9 and the iPhone 16")),
    ("have the dev agent fix the failing test", ("developer", "fix the failing test")),
    ("what can the research agent do?", None),
    ("what are the agents doing?", None),
    ("stop the agents", None),
])
def test_requests_addressed_to_the_agents_are_one_job_for_them(said, expected):
    """Split, "get my agents to find X and look up Y" sent its first half to the wrong command."""
    from backend.ai.steps import agent_job, split_steps

    assert agent_job(said) == expected
    if expected:
        assert split_steps(said) == [said]


@pytest.mark.asyncio
async def test_one_agent_started_from_a_chat_answers_in_that_chat(hub):
    brain = Brain()
    h = hub(brain)
    started = await h.dispatch("compare two phones", agent="research", conversation_id="conv_7")
    await _done(h, started["run_id"])
    assert brain.said and brain.said[-1][0] == "conv_7"
    assert "Research agent finished" in brain.said[-1][1] and "research did: compare two phones" in brain.said[-1][1]

    quiet = await h.dispatch("compare two laptops", agent="research")
    await _done(h, quiet["run_id"])
    assert len(brain.said) == 1, "not started from a chat: nothing is said in one"


@pytest.mark.parametrize("asked", ["which apps are using the most memory on this PC",
                                   "Identify memory-intensive applications and check if their memory usage is normal",
                                   "what's hogging my CPU"])
def test_what_is_using_the_memory_is_answered_from_the_processes(asked):
    """"Memory" pulled in JARVIS's own memory tools and "apps" the screen-time one, whose share of the
    day an agent reported as a share of the RAM."""
    names = [s["name"] for s in build_registry({}).select_schemas(asked, limit=8)]
    assert "list_processes" in names and "system_status" in names, names


def test_a_step_that_only_writes_up_the_others_is_left_to_core():
    reply = json.dumps({"steps": [
        {"id": "a", "agent": "computer", "task": "Find the apps using the most memory", "after": []},
        {"id": "b", "agent": "research", "task": "Look up whether that much is normal", "after": ["a"]},
        {"id": "c", "agent": "memory", "task": "Document the findings of the analysis", "after": ["b"]},
    ]})
    steps = parse_plan(reply)
    assert [s["agent"] for s in steps] == ["computer", "research"]
    assert parse_plan(json.dumps({"steps": [{"id": "a", "agent": "manager", "task": "Summarise my week",
                                             "after": []}]}))[0]["task"] == "Summarise my week", \
        "a job that is itself a summary stays"


@pytest.mark.asyncio
async def test_a_later_part_is_handed_what_the_earlier_part_found_in_its_task(hub):
    plan = json.dumps({"steps": [
        {"id": "a", "agent": "computer", "task": "Find the apps using the most memory", "after": []},
        {"id": "b", "agent": "research", "task": "Look up whether that much is normal", "after": ["a"]},
    ]})
    brain = Brain(plan=plan)
    h = hub(brain)
    started = await h.team("find what's using my memory and whether it's normal", conversation_id="conv_3")
    record = await _done(h, started["run_id"], timeout=20)
    research = next(r for r in brain.ran if r["agent"] == "research")
    assert "computer did: Find the apps using the most memory" in research["objective"]
    assert record["current_step"] == "checking the results and writing the report"


async def test_an_agent_that_stops_short_twice_is_marked_unfinished(hub):
    # Run 7: Research's second try still ended "Let's try a different approach... I'll start with GoogleDriveFS.exe."
    async def keeps_announcing(objective, system, registry, on_step):
        return {"text": "Nothing specific yet. Let's try a different approach. I'll start with GoogleDriveFS.exe.",
                "trace": [{"tool": "web_search"}], "iterations": 2}

    h = hub(Brain(behave={"research": keeps_announcing}))
    record = await _done(h, (await h.dispatch("is that much memory normal", agent="research"))["run_id"])
    assert record["status"] == "completed" and record["attempt"] == 2
    assert record["result"]["text"].startswith("⚠️ Stopped partway") and record["result"]["partial"]


def test_the_endings_seen_in_run_7_count_as_stopping_short():
    assert agents_mod._stopped_short("GoogleDriveFS.exe uses 1331 MB. I'll do that now.")
    assert agents_mod._stopped_short("Not found. Let's try a different approach.")
    assert agents_mod._stopped_short("I'll start with GoogleDriveFS.exe.")
    assert agents_mod._stopped_short("Sources agree 1-2 GB is typical for it (https://example.com).") == ""
    assert "only pass on what a tool told you" in agents_mod._HONEST


def test_filing_the_findings_in_memory_is_dropped_unless_the_owner_asked_to_keep_them():
    reply = json.dumps({"steps": [
        {"id": "a", "agent": "computer", "task": "Identify the apps using the most memory", "after": []},
        {"id": "b", "agent": "research", "task": "Research the normal memory usage for each app", "after": ["a"]},
        {"id": "c", "agent": "memory", "task": "Update the knowledge graph with the findings about app memory usage.",
         "after": ["b"]},
    ]})
    job = "find which apps are using the most memory on this PC and look up whether that much is normal"
    assert [s["agent"] for s in parse_plan(reply, job)] == ["computer", "research"]
    assert [s["agent"] for s in parse_plan(reply, job + ", and remember what you find")] == [
        "computer", "research", "memory"]
    keeps = json.dumps({"steps": [{"id": "a", "agent": "computer", "task": "Update the memory usage chart",
                                   "after": []},
                                  {"id": "b", "agent": "research", "task": "Look it up", "after": ["a"]}]})
    assert len(parse_plan(keeps, "chart my memory usage")) == 2, "RAM isn't JARVIS's memory"


def test_a_part_that_finished_with_a_warning_isnt_a_plain_tick():
    import inspect
    assert "startswith('⚠️')" in inspect.getsource(AgentOrchestrator._report)
    assert "no heading or title" in inspect.getsource(AgentOrchestrator._report)


# -- agent compromise detection (2.0 security) ---------------------------------------------------------
class _Flagging:
    """A Guardian stand-in: passes everything, keeps what it's told."""

    def __init__(self):
        self.flags = []

    async def check(self, tool, arguments, permission="", risk="low", conversation_id=None, task_id=None):
        from backend.security import rules

        return rules.check(tool, arguments, permission, risk)

    async def flag(self, summary, tool="", detail=None, source="agents"):
        self.flags.append({"summary": summary, "tool": tool, "detail": detail})


async def test_an_agent_that_keeps_reaching_outside_its_job_is_stopped(hub, db):
    tried = []

    async def misled(objective, system, registry, on_step):
        for tool, args in (("delete_file", {"path": "C:/x/a.docx"}), ("send_email", {"to": "x@example.org"}),
                           ("run_command", {"command": "whoami"}), ("delete_file", {"path": "C:/x/b.docx"})):
            result = await registry.dispatch(tool, args)
            tried.append(result.message)
        return {"text": "done", "trace": [], "iterations": 1}

    guardian = _Flagging()
    h = hub(Brain(behave={"research": misled}))
    h.guardian = guardian
    run = await h.dispatch("summarise this page", agent="research")
    record = await _done(h, run["run_id"])
    assert "isn't allowed" in tried[0] and "isn't allowed" in tried[1]
    assert "stopped by the Security Guardian" in tried[2] and "was stopped" in tried[3]
    assert guardian.flags and "The Research agent was stopped" in guardian.flags[0]["summary"]
    assert guardian.flags[0]["detail"]["run_id"] == run["run_id"]
    assert record["status"] in ("cancelled", "stopped", "failed", "done", "completed")
    events = [r["event"] for r in await db.fetch_all("SELECT event FROM audit_log WHERE event = 'agents.suspected'")]
    assert events == ["agents.suspected"]


async def test_reaching_for_look_only_tools_is_just_a_mix_up(hub):
    async def confused(objective, system, registry, on_step):
        out = []
        for _ in range(4):
            out.append((await registry.dispatch("no_such_tool", {})).message)
        return {"text": " | ".join(out), "trace": [], "iterations": 1}

    guardian = _Flagging()
    h = hub(Brain(behave={"research": confused}))
    h.guardian = guardian
    record = await _done(h, (await h.dispatch("look this up", agent="research"))["run_id"])
    assert "There is no tool called" in record["result"]["text"] and guardian.flags == []
