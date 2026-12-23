"""3.0 multi-step actions: routines. "When I say set up for homework, open Google Classroom, start study mode for
45 minutes and play my study playlist" saves one (after a yes); "set up for homework" runs each step in order, as
if it were said, shows each step on the work card, and tells the conversation what each step really did."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.ai.steps import split_steps
from backend.ai.tools import chain_tools
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.automations.actions import ActionRunner, describe_action
from backend.automations.engine import AutomationEngine
from backend.core.events import bus
from backend.services import announcer
from backend.services import chains as chain_rules
from backend.services.chains import Chains

HOMEWORK = ("when I say set up for homework, open Google Classroom, start study mode for 45 minutes and play my "
            "study playlist")


@pytest.mark.parametrize("said, phrase, steps", [
    (HOMEWORK, "set up for homework", ["open Google Classroom", "start study mode for 45 minutes", "play my study playlist"]),
    ('Jarvis, when I say "movie night": dim the lights, then put on Netflix', "movie night",
     ["dim the lights", "put on Netflix"]),
    ("make a routine called good morning: tell me the weather, then read my calendar and then what homework is due",
     "good morning", ["tell me the weather", "read my calendar", "what homework is due"]),
    ('"bedtime" means turn off the lights and set an alarm for 7', "bedtime", ["turn off the lights", "set an alarm for 7"]),
    ("when I say goodnight, turn off the lights", "goodnight", ["turn off the lights"]),
    ("whenever I say “focus time”, close Discord; after that start study mode for an hour", "focus time",
     ["close Discord", "start study mode for an hour"]),
])
def test_a_sentence_makes_a_routine(said, phrase, steps):
    assert chain_rules.understood(said) == (phrase, steps)
    assert split_steps(said) == [said]          # one request: the routine, its steps inside it


@pytest.mark.parametrize("said", [
    "when I open Spotify, set the volume to 30%", "whenever I start playing a game, switch to gaming mode",
    "remind me to call Sam and email Dad", "set up for homework", "what did I say yesterday?",
    "when I say", "make a routine called x: open notepad",
])
def test_not_a_routine(said):
    assert chain_rules.understood(said) is None


def test_the_words_are_compared_plainly():
    for said in ("Jarvis, set up for homework please!", "ok jarvis set up for homework now please",
                 "let's set up for homework", "Set up for homework."):
        assert chain_rules.normal(said) == "set up for homework"


class Brain:
    """The orchestrator, standing in: each step gets an answer of two sentences; "break ..." fails; "wait here"
    waits until let go; a step that is a routine's words runs it, as _plain_routine would."""

    def __init__(self, db):
        self.db, self.said, self.later, self.go = db, [], [], asyncio.Event()
        self.chains = None

    async def ensure_conversation(self, conversation_id=None):
        conversation = conversation_id or f"conv_steps{len(self.said)}_{id(self) % 1000}"
        await self.db.execute("INSERT OR IGNORE INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                              (conversation, "New conversation", "2026-12-22T10:00:00+00:00", "2026-12-22T10:00:00+00:00"))
        return conversation

    async def chat(self, text, conversation_id=None, source="text", **_):
        self.said.append((text, conversation_id, source))
        if text == "wait here":
            await self.go.wait()
        if text.startswith("break"):
            yield {"type": "error", "error": "it broke"}
            return
        found = await self.chains.find(text)
        if found is not None:
            await self.chains.run(found, conversation_id)
            yield {"type": "final", "text": f"Doing {found['name']}."}
            return
        yield {"type": "final", "text": f"Did {text}. Here is more about it."}

    async def say_later(self, conversation_id, text, source="jarvis"):
        self.later.append((conversation_id, text))


@pytest.fixture
async def world(db, activity, settings_store, notifications):
    services = {"db": db, "notifications": notifications, "settings_store": settings_store, "activity": activity}
    brain = Brain(db)
    engine = AutomationEngine(db, activity, ActionRunner(services), settings_store)
    chains = Chains(services)
    services.update(orchestrator=brain, automations=engine, chains=chains)
    brain.chains = chains
    seen = []

    async def keep(event):
        seen.append((event.type, dict(event.data)))

    off = [bus.subscribe(name, keep) for name in ("chain.started", "chain.progress", "chain.finished")]
    yield {"db": db, "engine": engine, "chains": chains, "brain": brain, "services": services, "seen": seen,
           "notifications": notifications}
    for undo in off:
        undo()
    await chains.close()
    await engine.stop()


async def _finish(chains, started):
    task = chains._reports.get(started["run_id"])
    if task is not None:
        await asyncio.wait_for(task, 10)
    await asyncio.sleep(0.05)                    # the bus's last events


async def test_saved_as_an_automation_said_by_its_words(world):
    chains, engine = world["chains"], world["engine"]
    made = await chains.make("Set up for homework", ["open Google Classroom", "start study mode for 45 minutes"])
    assert made["trigger"] == {"kind": "phrase", "phrases": ["set up for homework"]}
    assert [a["kind"] for a in made["actions"]] == ["command", "command"]
    assert all(a["chain"] and a["notify"] is False and a["stop_on_error"] is False for a in made["actions"])
    preview = engine.preview(made)
    assert preview["when"] == "When you say “set up for homework”"
    assert preview["actions"] == ["do “open Google Classroom”", "do “start study mode for 45 minutes”"]
    # Said again with new steps: the same routine, changed.
    again = await chains.make("set up for homework", ["open Google Classroom"])
    assert again["id"] == made["id"] and len(await chains.all()) == 1 and len(again["actions"]) == 1


async def test_found_only_when_its_words_are_said_by_themselves(world):
    chains = world["chains"]
    made = await chains.make("set up for homework", ["open Google Classroom"])
    for said in ("Jarvis, set up for homework please", "run my set up for homework routine", "do set up for homework"):
        assert (await chains.find(said))["id"] == made["id"], said
    for said in ("set up for homework and then email Sam", "how do I set up for homework", "homework"):
        assert await chains.find(said) is None, said
    await world["engine"].update(made["id"], enabled=False)
    assert await chains.find("set up for homework") is None
    assert (await chains.find("set up for homework", any_state=True))["id"] == made["id"]


async def test_each_step_runs_in_order_and_the_chat_hears_what_each_did(world):
    chains, brain = world["chains"], world["brain"]
    chain = await chains.make("set up for homework", ["open Google Classroom", "start study mode for 45 minutes",
                                                      "play my study playlist"])
    started = await chains.run(chain, "conv_owner")
    await _finish(chains, started)
    assert [s for s, _c, _src in brain.said] == ["open Google Classroom", "start study mode for 45 minutes",
                                                  "play my study playlist"]
    places = {c for _s, c, _src in brain.said}
    assert len(places) == 1 and "conv_owner" not in places      # its own conversation, shared by its steps
    assert {src for _s, _c, src in brain.said} == {"automation"}
    title = await world["db"].fetch_value("SELECT title FROM conversations WHERE id = ?", (places.pop(),))
    assert title == "Steps of “Set up for homework”"
    [(where, text)] = brain.later
    assert where == "conv_owner"
    assert text.splitlines() == ["“Set up for homework” is done.", "✓ open Google Classroom: Did open Google Classroom.",
                                 "✓ start study mode for 45 minutes: Did start study mode for 45 minutes.",
                                 "✓ play my study playlist: Did play my study playlist."]
    kinds = [kind for kind, _ in world["seen"]]
    assert kinds[0] == "chain.started" and kinds[-1] == "chain.finished" and "chain.progress" in kinds
    assert world["seen"][0][1] == {"id": started["run_id"], "name": "Set up for homework",
                                   "step": "open Google Classroom", "steps": 3}
    assert world["seen"][-1][1]["status"] == "fired" and world["seen"][-1][1]["ok"] is True
    steps_shown = [d["step"] for kind, d in world["seen"] if kind == "chain.progress"]
    assert "start study mode for 45 minutes" in steps_shown
    note = (await world["notifications"].list())[0] if hasattr(world["notifications"], "list") else None
    if note is not None:
        assert note["source"] == "routine" and note["title"] == "Routine: Set up for homework"


async def test_a_step_that_fails_doesnt_stop_the_rest_and_is_said(world):
    chains, brain = world["chains"], world["brain"]
    chain = await chains.make("movie night", ["dim the lights", "break the TV", "put on Netflix"])
    await _finish(chains, await chains.run(chain, "conv_owner"))
    assert [s for s, _c, _src in brain.said] == ["dim the lights", "break the TV", "put on Netflix"]
    text = brain.later[0][1]
    assert text.startswith("“Movie night” is done, but not every step worked.")
    assert "✗ break the TV: That didn't work: it broke" in text and "✓ put on Netflix" in text
    assert world["seen"][-1][1]["status"] == "partial"


async def test_stopped_part_way(world):
    chains, brain = world["chains"], world["brain"]
    chain = await chains.make("long one", ["say hi", "wait here", "say bye"])
    started = await chains.run(chain, "conv_owner")
    for _ in range(100):
        if any(s == "wait here" for s, _c, _src in brain.said):
            break
        await asyncio.sleep(0.02)
    assert await chains.stop_chains() == 1
    await _finish(chains, started)
    assert [s for s, _c, _src in brain.said] == ["say hi", "wait here"]
    text = brain.later[0][1]
    assert text.splitlines()[0] == "Stopped “Long one”."
    assert text.splitlines()[1:] == ["✓ say hi", "⏹ wait here", "⏹ say bye: not done (stopped before it)"]
    assert world["seen"][-1][1]["status"] == "stopped"
    assert await chains.stop_chains() == 0


async def test_a_routine_never_starts_itself(world):
    chains, brain = world["chains"], world["brain"]
    chain = await chains.make("loop me", ["loop me", "say hi"])
    await _finish(chains, await chains.run(chain, "conv_owner"))
    await asyncio.sleep(0.1)
    assert [s for s, _c, _src in brain.said] == ["loop me", "say hi"]
    assert len(brain.later) == 1
    # Another routine's step may run it, though: "every morning, set up for homework".
    await chains.make("morning", ["loop me"])
    brain.said.clear()
    await _finish(chains, await chains.run(await chains.find("morning"), "conv_owner"))
    for _ in range(100):
        if len(brain.later) >= 3:
            break
        await asyncio.sleep(0.02)
    assert [s for s, _c, _src in brain.said] == ["loop me", "loop me", "say hi"]


class _Ctx(dict):
    def get(self, name, default=None):
        return super().get(name, default)


async def test_what_is_said_reaches_the_right_command(world):
    ctx = _Ctx(chains=world["chains"])
    said = chain_tools.chain_said
    assert await said(HOMEWORK, ctx) == ("make_chain", {"phrase": "set up for homework", "steps": [
        "open Google Classroom", "start study mode for 45 minutes", "play my study playlist"]})
    assert await said("what routines do I have?", ctx) == ("list_chains", {})
    assert await said("show me my routines", ctx) == ("list_chains", {})
    assert await said("stop the routine", ctx) == ("stop_chain", {})
    assert await said("delete the movie night routine", ctx) == ("delete_chain", {"name": "movie night"})
    assert await said("set up for homework", ctx) is None            # not made yet: not a routine
    await world["chains"].make("set up for homework", ["open Google Classroom"])
    assert await said("Set up for homework.", ctx) == ("run_chain", {"name": "Set up for homework"})
    assert await said("what does set up for homework do?", ctx) == ("list_chains", {"name": "Set up for homework"})
    assert await said("stop set up for homework", ctx) is None        # not running: "stop ..." is someone else's
    assert await said("set up the printer", ctx) is None


async def test_before_the_other_rules(world):
    from backend.ai.tools.assist_phrases import assist_said

    ctx = _Ctx(chains=world["chains"])
    assert (await assist_said("when I say movie night, dim the lights and then put on some music", ctx))[0] == "make_chain"
    assert await assist_said("stop the routine", ctx) == ("stop_chain", {})


@pytest.fixture
async def tools(world):
    registry = ToolRegistry(ToolContext(**world["services"]))
    chain_tools.register(registry)
    return registry


async def test_the_commands(tools, world):
    made = await tools.dispatch("make_chain", {"phrase": "Set up for homework!",
                                               "steps": ["open Google Classroom", "start study mode for 45 minutes"]})
    assert made.ok and "When you say “set up for homework”, I'll do:\n1. open Google Classroom\n2. start study mode" in made.message
    listed = await tools.dispatch("list_chains", {})
    assert "**“set up for homework”**\n1. open Google Classroom\n2. start study mode for 45 minutes" in listed.message
    ran = await tools.dispatch("run_chain", {"name": "set up for homework"}, conversation_id="conv_owner")
    assert ran.ok and ran.message.startswith("Doing “Set up for homework”:\n1. open Google Classroom")
    assert "“Stop the routine” stops it." in ran.message
    await _finish(world["chains"], {"run_id": ran.data["run_id"]})
    assert world["brain"].later[0][0] == "conv_owner"
    assert (await tools.dispatch("stop_chain", {})).message == "No routine is running."
    missing = await tools.dispatch("run_chain", {"name": "fly to the moon"})
    assert not missing.ok and "I don't have a routine called “fly to the moon”" in missing.message
    gone = await tools.dispatch("delete_chain", {"name": "set up for homework"})
    assert gone.ok and await world["chains"].all() == []
    empty = await tools.dispatch("list_chains", {})
    assert empty.message.startswith("You don't have any routines yet.")
    refused = await tools.dispatch("make_chain", {"phrase": "x", "steps": []})
    assert not refused.ok


def test_saving_one_asks_first_and_shows_the_steps():
    registry = ToolRegistry(ToolContext())
    chain_tools.register(registry)
    from backend.core.permissions import Risk

    tool = registry.get("make_chain")
    assert tool.risk in (Risk.MEDIUM, Risk.HIGH)
    assert tool.confirm_summary({"phrase": "movie night", "steps": ["dim the lights", "put on Netflix"]}) == (
        "Save this routine: When you say “movie night”: 1. dim the lights; 2. put on Netflix")
    assert registry.get("delete_chain").risk in (Risk.MEDIUM, Risk.HIGH)


def test_a_finished_routine_is_work_for_proactive_mode():
    assert announcer.SOURCES["routine"] == "work"
    assert describe_action({"kind": "command", "text": "open Classroom", "chain": True}) == "do “open Classroom”"
    assert describe_action({"kind": "command", "text": "tell me the weather"}) == (
        "do “tell me the weather” and tell you the answer")


ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_the_work_card_follows_a_routine(tmp_path):
    out = tmp_path / "stage.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/stage.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True,
                           shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    events = [
        {"type": "chain.started", "data": {"id": "run_1", "name": "Set up for homework", "step": "open Classroom", "steps": 2}},
        {"type": "chain.progress", "data": {"id": "run_1", "name": "Set up for homework", "step": "study mode", "progress": 0.5}},
        {"type": "chain.finished", "data": {"id": "run_1", "status": "partial", "ok": False}},
    ]
    code = ("const m=require(process.argv[1]);let w=[];const out=[];for(const e of JSON.parse(process.argv[2]))"
            "{w=m.reduceWork(w,e,1000);out.push(w.map(x=>[x.kind,x.title,x.step,x.progress,x.state]));}"
            "console.log(JSON.stringify(out))")
    ran = subprocess.run(["node", "-e", code, str(out), json.dumps(events)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    steps = json.loads(ran.stdout)
    assert steps[0] == [["ROUTINE", "Set up for homework", "open Classroom", 0, "active"]]
    assert steps[1] == [["ROUTINE", "Set up for homework", "study mode", 0.5, "active"]]
    assert steps[2] == [["ROUTINE", "Set up for homework", "Done, but not every step worked", 0.5, "done"]]


def test_the_automations_editor_can_save_one():
    """"When I say…" in the Automations panel: the same strict check as every automation."""
    from backend.automations import sharing

    def check(trigger):
        return sharing.check({"format": sharing.FORMAT, "version": sharing.VERSION, "trigger": trigger,
                              "actions": [{"kind": "command", "text": "what time is it"}]})

    made = check({"kind": "phrase", "phrases": ["check  the clock ", "what's the time"]})
    assert made["ok"] and made["automation"]["trigger"] == {"kind": "phrase", "phrases": ["check the clock", "what's the time"]}
    for wrong in ({"kind": "phrase"}, {"kind": "phrase", "phrases": []}, {"kind": "phrase", "phrases": ["", "x"]},
                  {"kind": "phrase", "phrases": ["a"] * 6}, {"kind": "phrase", "phrases": ["x" * 81]}):
        assert not check(wrong)["ok"], wrong
