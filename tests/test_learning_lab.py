"""3.0: "make a simulation where an AI has to learn to parallel park" is built properly by the local coder.

The owner: "if claude had hit its limit, and it had to use the local coder the local coder would make that".
The learning lab (backend/autonomy/kit.py + kits/learning_lab.js) does the learning; the local model writes only
the world; and a version is kept only if whole generations, run in a real browser, show it learning.

Nothing here calls a real model, Claude Code or the network.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.autonomy import builder as builder_module
from backend.autonomy import kit
from backend.autonomy.builder import Builder, Smoke, Target, wants_a_build
from backend.autonomy.session import AutonomySession, Job

SETTINGS = SimpleNamespace(OLLAMA_NUM_CTX=16384)
PARKING = "make a simulation where an ai has to learn to parallel park"


# ===========================================================================
# telling it apart
# ===========================================================================
@pytest.mark.parametrize("prompt", [
    PARKING,
    "make an ai that learns to park a car",
    "build a simulation where cars learn to drive around a track",
    "create a neural network that learns to land a rocket",
    "make a game where the computer teaches itself to play, with a genetic algorithm",
])
def test_learning_requests_are_builds_on_the_lab(prompt):
    assert kit.wants_learning(prompt)
    assert wants_a_build(prompt)


@pytest.mark.parametrize("prompt", [
    "make a simulation of the solar system",
    "build an animation of a bouncing ball",
    "make a demo of a todo list",
])
def test_simulations_without_learning_are_builds_but_not_on_the_lab(prompt):
    assert wants_a_build(prompt)
    assert not kit.wants_learning(prompt)


@pytest.mark.parametrize("prompt", [
    "what did you learn today",
    "how do I teach my dog to sit",
    "tell me about machine learning",
])
def test_talk_about_learning_is_not_a_build(prompt):
    assert not wants_a_build(prompt)


def test_the_closest_world_follows_the_request():
    assert kit.closest_world(PARKING) == ("parking", True)
    assert kit.closest_world("an ai learns to land a rocket on the moon") == ("landing", True)
    assert kit.closest_world("an ai learns to balance a pole")[1] is False


# ===========================================================================
# the world the model writes
# ===========================================================================
def test_the_world_is_taken_out_of_the_reply():
    reply = "Here it is:\n```js\n" + kit.reference("parking") + "```\nEnjoy!"
    world = kit.extract_world(reply)
    assert "const world = {" in world and "Enjoy" not in world
    assert kit.world_problem(world) is None


@pytest.mark.parametrize("bad, why", [
    ("", "no `const world"),
    ("const world = { title: 'x', inputs: 2, outputs: 1, reset(a) {}, sense(a) { return [0, 0]; } };",
     "it had no act, score, draw"),
    (kit.reference("parking").replace("title:", "x: fetch('http://example.com'),\n  title:"), "fetch("),
    (kit.reference("parking").replace("title:", "save: () => localStorage.setItem('a', 1),\n  title:"),
     "localStorage"),
    (kit.reference("parking").replace("inputs: 12", "inputs: SENSORS"), "inputs and outputs"),
    (kit.reference("parking").rstrip().rstrip("};"), "braces"),
])
def test_a_world_that_cannot_work_is_refused_with_a_reason(bad, why):
    problem = kit.world_problem(kit.extract_world(bad) if bad else None)
    assert problem and why in problem


def test_the_page_loads_the_engine_from_its_own_file():
    page = kit.page(kit.reference("parking"), PARKING)
    assert '<script src="lab.js"></script>' in page and "Lab.start(world);" in page
    assert "<title>AI learns to parallel park</title>" in page
    assert kit.is_kit_page(page)
    # The engine itself is never pasted into the page.
    assert "function Population" not in page


def test_the_prompt_gives_the_model_a_working_world_and_asks_only_for_the_world():
    prompt = kit.world_prompt(PARKING, "parking")
    assert kit.reference("parking") in prompt
    assert "only the world" in prompt and "Nothing may be scripted" in prompt
    again = kit.world_prompt(PARKING, "parking", rejected="it didn't learn")
    assert "rejected because it didn't learn" in again


def test_the_engine_has_no_network_and_no_libraries():
    engine = kit.ENGINE.read_text(encoding="utf-8")
    assert not re.search(r"fetch\(|XMLHttpRequest|WebSocket|https?://|import\s|require\(", engine)
    for name in ("parking", "landing"):
        assert kit.world_problem(kit.reference(name)) is None, name


# ===========================================================================
# it really learns (in Node, with nothing drawn)
# ===========================================================================
_NODE = shutil.which("node")
_HARNESS = r"""
const fs = require('fs');
const Lab = require(process.argv[2]);
globalThis.Lab = Lab;
const world = new Function('Lab', fs.readFileSync(process.argv[3], 'utf8') + '\n;return world;')(Lab);
const pop = new Lab.Population(world, 20261225);
for (let g = 0; g < Number(process.argv[4]); g++) pop.runGeneration();
console.log(JSON.stringify({ history: pop.history, solvedAt: pop.solvedAt }));
"""


@pytest.mark.skipif(not _NODE, reason="Node is not installed")
@pytest.mark.parametrize("name", ["parking", "landing"])
def test_the_reference_worlds_really_learn(tmp_path, name):
    harness = tmp_path / "run.js"
    harness.write_text(_HARNESS, encoding="utf-8")
    done = subprocess.run([_NODE, str(harness), str(kit.ENGINE), str(kit.WORLDS[name][0]), "40"],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    learning = kit.Learning(ran=True, history=result["history"], solved_at=result["solvedAt"])
    assert learning.learned
    # Not luck: an agent really did it (parked, or landed), within 40 generations.
    assert result["solvedAt"] and result["solvedAt"] <= 40
    first, last = result["history"][0]["average"], result["history"][-1]["average"]
    assert last > first


def test_no_rise_is_not_called_learning():
    flat = [{"generation": i + 1, "best": 10.0, "average": 5.0, "solved": 0} for i in range(30)]
    learning = kit.Learning(ran=True, history=flat)
    assert not learning.learned
    assert "didn't learn" in learning.refusal()
    assert kit.Learning(ran=False, detail="no browser").refusal() is None


# ===========================================================================
# in a real browser, offline
# ===========================================================================
def _browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not _browser_available(), reason="Playwright's Chromium is not installed")


def _kit_page(folder: Path, world: str) -> Path:
    kit.engine_into(folder)
    page = folder / "index.html"
    page.write_text(kit.page(world, PARKING), encoding="utf-8")
    return page


@needs_browser
@pytest.mark.asyncio
async def test_the_browser_check_sees_the_parking_world_learn(tmp_path):
    learned = await kit.learning_check(_kit_page(tmp_path, kit.reference("parking")))
    assert learned.ran and not learned.error
    assert learned.learned and learned.refusal() is None
    assert "it learned" in learned.evidence()


@needs_browser
@pytest.mark.asyncio
async def test_a_world_that_never_learns_is_refused(tmp_path):
    # Moves, draws and scores -- but the score ignores what the agent did.
    world = kit.reference("parking")
    world = re.sub(r"score\(agent\) \{.*?\n  \},\n", "score(agent) {\n    return 1;\n  },\n", world, flags=re.S)
    learned = await kit.learning_check(_kit_page(tmp_path, world))
    assert learned.ran and not learned.learned
    assert "didn't learn" in learned.refusal()


@needs_browser
@pytest.mark.asyncio
async def test_a_world_that_throws_is_refused(tmp_path):
    world = kit.reference("parking").replace("const [ahead, side]", "missingThing();\n    const [ahead, side]")
    learned = await kit.learning_check(_kit_page(tmp_path, world))
    assert learned.ran and learned.error
    assert "error while learning" in learned.refusal()


# ===========================================================================
# the local coder's builder
# ===========================================================================
class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []
        self.settings = SETTINGS

    async def ask(self, prompt, system="", purpose="fast", max_tokens=None, use_tools=False, temperature=None):
        self.prompts.append(prompt)
        return self.replies.pop(0) if self.replies else ""


def _session(tmp_path, prompt=PARKING) -> AutonomySession:
    session = AutonomySession(prompt, 60, 60, tmp_path / "work", settings=SETTINGS)
    session.started_at = datetime.now(timezone.utc)
    session.workspace.mkdir(parents=True, exist_ok=True)
    session.mode = "build"
    return session


def _job(session) -> Job:
    job = Job(title="A first working version")
    session.jobs.append(job)
    return job


@pytest.fixture
def fake_browser(monkeypatch):
    """Every page opens; a page learns unless its score is a constant."""
    async def smoke(path, shot=None):
        if shot is not None:
            Path(shot).write_bytes(b"\x89PNG fake")
        return Smoke(tested=True, ok=True, detail="opened", inventory=["Pause"], controls=["Pause"])

    async def learning(path, generations=kit.CHECK_GENERATIONS):
        text = Path(path).read_text(encoding="utf-8")
        assert (Path(path).parent / "lab.js").exists(), "the engine must sit beside the page being checked"
        if "return 1;" in text:
            flat = [{"generation": i + 1, "best": 1, "average": 1, "solved": 0} for i in range(30)]
            return kit.Learning(ran=True, history=flat)
        rising = [{"generation": i + 1, "best": i * 10.0, "average": i * 5.0, "solved": 0} for i in range(30)]
        return kit.Learning(ran=True, history=rising, solved_at=17)

    monkeypatch.setattr(builder_module, "smoke_test", smoke)
    monkeypatch.setattr(kit, "learning_check", learning)


@pytest.mark.asyncio
async def test_the_local_coder_writes_the_world_and_the_lab_does_the_learning(tmp_path, fake_browser):
    session = _session(tmp_path)
    model = Scripted("```js\n" + kit.reference("parking") + "```")
    builder = Builder(model, session, Target("index.html", "html"))

    assert await builder.first_version(_job(session))
    page = (session.workspace / "index.html").read_text(encoding="utf-8")
    assert kit.is_kit_page(page)
    assert (session.workspace / "lab.js").read_text(encoding="utf-8") == kit.ENGINE.read_text(encoding="utf-8")
    # The model was asked for the world only, with a working one to follow.
    assert "only the world" in model.prompts[0] and kit.reference("parking") in model.prompts[0]
    assert session.app["learning"]["checked"] and session.app["learning"]["solved_at"] == 17
    assert "it learned" in session.steps[-1]["detail"]


@pytest.mark.asyncio
async def test_a_world_that_does_not_learn_is_sent_back_with_the_reason(tmp_path, fake_browser):
    flat = re.sub(r"score\(agent\) \{.*?\n  \},\n", "score(agent) {\n    return 1;\n  },\n",
                  kit.reference("parking"), flags=re.S)
    session = _session(tmp_path)
    model = Scripted("```js\n" + flat + "```", "```js\n" + kit.reference("parking") + "```")
    builder = Builder(model, session, Target("index.html", "html"))

    assert await builder.first_version(_job(session))
    assert "didn't learn" in model.prompts[1]
    assert "return 1;" not in (session.workspace / "index.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_when_no_world_works_the_tested_one_is_used_and_the_report_says_so(tmp_path, fake_browser):
    session = _session(tmp_path)
    builder = Builder(Scripted("I can't do that.", "nope", "still no"), session, Target("index.html", "html"))

    assert await builder.first_version(_job(session))
    assert kit.reference("parking").strip() in (session.workspace / "index.html").read_text(encoding="utf-8")
    assert any("tested parking world" in remark for remark in session.remarks)


@pytest.mark.asyncio
async def test_something_new_with_no_reference_is_not_passed_off_as_built(tmp_path, fake_browser):
    session = _session(tmp_path, "make an ai that learns to balance a pole")
    builder = Builder(Scripted("no", "no", "no"), session, Target("index.html", "html"))

    assert not await builder.first_version(_job(session))
    assert not (session.workspace / "index.html").exists()


@pytest.mark.asyncio
async def test_later_changes_keep_the_engine_out_of_the_page(tmp_path, fake_browser):
    session = _session(tmp_path)
    builder = Builder(Scripted("```js\n" + kit.reference("parking") + "```"), session, Target("index.html", "html"))
    assert await builder.first_version(_job(session))

    better = kit.page(kit.reference("parking").replace("population: 100", "population: 120"), PARKING)
    better = better.replace("Lab.start(world);", "world.note = 'more cars';\nLab.start(world);")
    model = Scripted("```html\n" + better + "```")
    builder.orchestrator = model
    job = Job(title="More cars each generation")
    session.jobs.append(job)
    await builder.improve(job, "more cars each generation", feature=False)
    assert kit.CHANGE_NOTE in model.prompts[0]


def _slow_or_never(monkeypatch):
    """The first version does it by generation 17. A page marked SLOWER only does it after the 30-generation
    check (generation 35); one marked NEVER never does, though its average still rises."""
    calls = []

    async def learning(path, generations=kit.CHECK_GENERATIONS):
        text = Path(path).read_text(encoding="utf-8")
        calls.append(generations)
        rising = [{"generation": i + 1, "best": i * 10.0, "average": i * 5.0, "solved": 0}
                  for i in range(generations)]
        if "NEVER" in text:
            return kit.Learning(ran=True, history=rising)
        if "SLOWER" in text:
            return kit.Learning(ran=True, history=rising, solved_at=35 if generations > 35 else 0)
        return kit.Learning(ran=True, history=rising, solved_at=17)

    monkeypatch.setattr(kit, "learning_check", learning)
    return calls


async def _change(builder, session, marker):
    page = kit.page(kit.reference("parking").replace("population: 100", f"population: 100 /* {marker} */"),
                    PARKING)
    builder.orchestrator = Scripted("```html\n" + page + "```")
    job = Job(title=f"A change ({marker})")
    session.jobs.append(job)
    await builder.improve(job, "a change", feature=False)
    return (session.workspace / "index.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_a_change_that_stops_it_doing_it_is_refused(tmp_path, fake_browser, monkeypatch):
    """A rising average isn't enough: the last version parked within the check, so a change after which
    none parks -- even given twice as long -- isn't kept."""
    session = _session(tmp_path)
    builder = Builder(Scripted("```js\n" + kit.reference("parking") + "```"), session, Target("index.html", "html"))
    assert await builder.first_version(_job(session))
    calls = _slow_or_never(monkeypatch)

    page = await _change(builder, session, "NEVER")
    assert "NEVER" not in page, "the version that parks stays"
    assert calls == [kit.CHECK_GENERATIONS, kit.CHECK_GENERATIONS * 2], "looked twice as long before refusing"
    sent_back = " ".join(builder.orchestrator.prompts[1:])
    assert "it stopped doing it" in sent_back and "generation 17" in sent_back, "the model is told why"


@pytest.mark.asyncio
async def test_a_change_that_only_learns_slower_is_kept(tmp_path, fake_browser, monkeypatch):
    session = _session(tmp_path)
    builder = Builder(Scripted("```js\n" + kit.reference("parking") + "```"), session, Target("index.html", "html"))
    assert await builder.first_version(_job(session))
    _slow_or_never(monkeypatch)

    page = await _change(builder, session, "SLOWER")
    assert "SLOWER" in page
    assert session.app["learning"]["solved_at"] == 35, "the longer check's numbers are the ones reported"


@needs_browser
@pytest.mark.asyncio
async def test_the_whole_first_version_in_a_real_browser(tmp_path):
    """No stand-ins: the page is opened offline, its buttons pressed, and its generations run."""
    session = _session(tmp_path)
    builder = Builder(Scripted("```js\n" + kit.reference("parking") + "```"), session, Target("index.html", "html"))

    assert await builder.first_version(_job(session))
    assert session.app["tested"] and session.app["learning"]["checked"]
    assert session.app["learning"]["generations"] >= kit.CHECK_GENERATIONS
    assert {"Pause", "Start over"} <= set(builder.controls) or "Start over" in " ".join(builder.inventory)
