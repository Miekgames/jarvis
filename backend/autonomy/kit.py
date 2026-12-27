"""The learning lab: "make a simulation where an AI learns to parallel park", built properly by the local coder.

The owner (2026-12-25): "if claude had hit its limit, and it had to use the local coder the local coder would
make that". A small local model asked for a whole learning simulation in one go writes a page that animates a
car into a space and calls it learning -- or a neural network that never trains. So the hard part is not left to
it: kits/learning_lab.js is a tested engine (small neural networks, a population, scoring, breeding, the page with
its speed, chart and saved best brain), and the model writes only the world -- the car, the space, what the car
senses and how it's scored -- following a complete world that is known to learn.

Then it is proved, not claimed: the page is opened in a real browser with the network cut, whole generations are
run, and a version is kept only if its scores really climb.
"""
from __future__ import annotations

import asyncio
import html
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

KITS = Path(__file__).with_name("kits")
ENGINE = KITS / "learning_lab.js"
ENGINE_NAME = "lab.js"
WORLDS = {
    "parking": (KITS / "worlds" / "parking.js", "AI learns to parallel park"),
    "landing": (KITS / "worlds" / "landing.js", "AI learns to land a rocket"),
}

# "an AI has to learn to park", "cars learn to drive", "teach a robot to walk", "with a genetic algorithm" --
# a learner near a learning word. Not "a quiz app to help me learn about cars": nothing there learns by trying.
_LEARNER = (r"(?:ai|a\.i\.|agents?|bots?|cars?|robots?|creatures?|rockets?|drones?|computer|birds?|snakes?|"
            r"neural\s+net(?:work)?s?|networks?)")
_LEARN_WORD = (r"(?:learn(?:s|ing|ed)?|train(?:s|ed|ing)?|evolv(?:e|es|ing)|"
               r"(?:teach(?:es|ing)?|taught)\s+(?:it|them)sel(?:f|ves))")
_FORWARD = re.compile(rf"\b{_LEARNER}\b(?:\W+\w+){{0,4}}?\W+{_LEARN_WORD}\b", re.I)
_BACKWARD = re.compile(rf"\b(?:teach(?:es|ing)?|train(?:s|ing)?|evolv(?:e|es|ing))\s+(?:a|an|the|my|some)?\s*"
                       rf"(?:\w+\s+){{0,2}}?{_LEARNER}\b", re.I)
_METHOD = re.compile(r"\b(?:neuro-?evolution|genetic\s+algorithm|reinforcement\s+learning|self-?learning|"
                     r"self-?driving)\b", re.I)
_WORLD_WORDS = {
    "parking": re.compile(r"\b(?:park(?:s|ing)?|car|cars|drive|drives|driving|vehicle|truck|garage|steer|road|"
                          r"traffic|race|racing|track|lane)\b", re.I),
    "landing": re.compile(r"\b(?:rocket|land(?:s|ing)?|lander|fly|flies|flying|drone|spaceship|space\s*ship|"
                          r"thrust|hover|moon|mars)\b", re.I),
}
_NEEDS = ("reset", "sense", "act", "score", "draw")
_FORBIDDEN = re.compile(r"\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|\bimport\s|\brequire\s*\(|https?://|"
                        r"</script|\bLab\s*=|Lab\.start\s*\(|new\s+Lab\.Population|localStorage", re.I)
MAX_WORLD_CHARS = 20000
CHECK_GENERATIONS = 30
CHECK_TIMEOUT_S = 90.0


def wants_learning(prompt: str) -> bool:
    """Whether a build is "an AI learns to ...": something learning by trying, not a scripted animation."""
    text = prompt or ""
    return bool(_FORWARD.search(text) or _BACKWARD.search(text) or _METHOD.search(text))


def closest_world(prompt: str) -> tuple:
    """(name, matched): the reference world nearest the request, and whether the request is really about it."""
    for name, words in _WORLD_WORDS.items():
        if words.search(prompt or ""):
            return name, True
    return "parking", False


def engine_into(folder: Path) -> Path:
    """Put the engine beside the page; it's never rewritten by the model."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ENGINE_NAME
    target.write_text(ENGINE.read_text(encoding="utf-8"), encoding="utf-8")
    return target


def reference(name: str) -> str:
    return WORLDS[name][0].read_text(encoding="utf-8")


def world_prompt(task: str, name: str, rejected: str = "") -> str:
    title = WORLDS[name][1]
    prompt = (
        f"Build this: {task}\n\n"
        "It runs on ORION's learning lab: a tested engine (lab.js, already on the page) that does the "
        "learning. A population of agents, each with its own small neural network, tries the task; each is "
        "scored; the best are bred into the next generation, so the score climbs as they learn. You write only "
        "the world: one JavaScript object, `const world = {...}`, that says what is being learned.\n\n"
        "The world has: title, inputs, outputs, population, steps, dt, hidden, width, height, and\n"
        "- reset(agent, random): put the agent at the start (random() gives every agent in a generation the "
        "same numbers, so they all face the same start)\n"
        "- sense(agent): an array of exactly `inputs` numbers, each roughly between -1 and 1 (divide distances "
        "and speeds by their largest sensible value)\n"
        "- act(agent, outputs, dt): move the agent by its outputs (each between -1 and 1) and mark it crashed "
        "if it hits something\n"
        "- done(agent): true once it crashed or finished; solved(agent): true when it really did the task\n"
        "- score(agent): higher is better\n"
        "- draw(ctx, agents, best, info): draw the world on the canvas, every agent faintly and `best` clearly\n"
        "Helpers already there: Lab.geom.corners, edges, overlap, ray, angleDiff, local, clamp and "
        "Lab.draw.poly, car, rays.\n\n"
        "The score is everything. It must reward getting closer to doing the task, not only doing it, or "
        "nothing is ever learned. Give a big bonus for really doing it, a penalty for crashing, and end an "
        "agent's turn when it crashes or finishes. Nothing may be scripted: what an agent does comes only from "
        "its outputs.\n\n"
        f"Here is a complete world that is known to learn, for “{title}”. Follow its shape closely:\n"
        f"```js\n{reference(name)}```\n\n"
        f"Now write the complete world for: {task}\n"
        "Reply with one ```js block that starts with `const world = {` and nothing else: no HTML, no "
        "<script> tags, no lab code, no network, no saving."
    )
    if rejected:
        prompt += f"\n\nYour previous world was rejected because {rejected}. Write it again without that problem."
    return prompt


_FENCE = re.compile(r"```(?:js|javascript)?[ \t]*\n(.*?)```", re.S | re.I)


def extract_world(reply: str) -> Optional[str]:
    """The world out of a reply: the fenced block that defines it, else the text from `const world`."""
    text = reply or ""
    for block in _FENCE.findall(text):
        if re.search(r"\bconst\s+world\s*=", block):
            return block.strip() + "\n"
    found = re.search(r"\bconst\s+world\s*=", text)
    if not found:
        return None
    rest = text[found.start():]
    end = rest.rfind("};")
    return (rest[:end + 2] if end > 0 else rest).strip() + "\n"


def world_problem(world: Optional[str]) -> Optional[str]:
    """Why a world can't be used as it is, or None."""
    if not world:
        return "there was no `const world = {...}` in the reply"
    if len(world) > MAX_WORLD_CHARS:
        return f"it was {len(world) // 1000} KB, far bigger than a world needs"
    missing = [name for name in _NEEDS if not re.search(rf"\b{name}\s*(?:\(|:)", world)]
    if missing:
        return "it had no " + ", ".join(missing)
    if not re.search(r"\binputs\s*:\s*\d+", world) or not re.search(r"\boutputs\s*:\s*\d+", world):
        return "it didn't say how many inputs and outputs the agents have, as numbers"
    bad = _FORBIDDEN.search(world)
    if bad:
        return f"it used “{bad.group(0).strip()}”, which a world must not (no network, no lab code, no saving)"
    if world.count("{") != world.count("}"):
        return "its braces don't balance, so it was cut off or broken"
    return None


def title_of(world: str, task: str) -> str:
    found = re.search(r"\btitle\s*:\s*(['\"`])(.{3,80}?)\1", world or "")
    if found:
        return found.group(2)
    words = re.sub(r"^(?:please\s+)?(?:build|make|create|write|code)\s+(?:me\s+)?(?:an?\s+)?", "", task or "",
                   flags=re.I).strip()
    return (words[:1].upper() + words[1:80]) or "Learning simulation"


def page(world: str, task: str) -> str:
    """The whole page: the engine from its own file, the world, and the start."""
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{html.escape(title_of(world, task))}</title>\n</head>\n<body>\n"
        f"<!-- The learning engine is lab.js beside this page (ORION's learning lab). This page is the world. -->\n"
        f"<script src=\"{ENGINE_NAME}\"></script>\n<script>\n{world.rstrip()}\n\nLab.start(world);\n</script>\n"
        "</body>\n</html>\n"
    )


def is_kit_page(document: str) -> bool:
    return f'src="{ENGINE_NAME}"' in (document or "") and "Lab.start(world)" in (document or "")


# A note for every later change to a kit page, so the model changes the world and leaves the engine alone.
CHANGE_NOTE = (
    "This page runs on ORION's learning lab: lab.js, loaded from its own file, does the learning (the neural "
    "networks, the generations, the buttons, the chart, saving the best brain). Change only the world object "
    "and what it draws. Keep `<script src=\"lab.js\"></script>` and `Lab.start(world);` exactly as they are, and "
    "never copy the lab's code into the page. Keep the score rewarding progress towards the goal, or it stops "
    "learning."
)


@dataclass
class Learning:
    """What happened when whole generations were run in a real browser."""

    ran: bool = False
    error: str = ""
    history: List[dict] = field(default_factory=list)
    solved_at: int = 0
    detail: str = ""

    @property
    def learned(self) -> bool:
        """The average score rose clearly from the first generations to the last, or some agent did it."""
        if self.solved_at:
            return True
        if len(self.history) < 8:
            return False
        first = sum(h["average"] for h in self.history[:3]) / 3
        last = sum(h["average"] for h in self.history[-5:]) / 5
        return last - first > 0.05 * (abs(first) + abs(last)) + 1e-9

    def evidence(self) -> str:
        if not self.history:
            return ""
        h = self.history
        line = (f"it learned: the average score went from {h[0]['average']:.1f} to {h[-1]['average']:.1f} "
                f"(best {max(x['best'] for x in h):.1f}) over {len(h)} generations")
        if self.solved_at:
            line += f", and an agent first did it in generation {self.solved_at}"
        return line

    def refusal(self) -> Optional[str]:
        if not self.ran:
            return None                       # couldn't be checked: said in the report, not held against it
        if self.error:
            return f"it stopped with an error while learning: {self.error[:200]}"
        if not self.learned:
            h = self.history
            if not h:
                return "no generation finished in the browser"
            return (f"it didn't learn: over {len(h)} generations the average score went from "
                    f"{h[0]['average']:.1f} to {h[-1]['average']:.1f}. The score has to reward getting closer to "
                    "the goal, the inputs must tell an agent where the goal is, and the outputs must really move it")
        return None


async def _run(path: Path, generations: int) -> Learning:
    from playwright.async_api import async_playwright

    from .builder import stand_in_for_ollama

    errors: List[str] = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(viewport={"width": 1280, "height": 800})

            async def gate(route) -> None:
                if route.request.url.startswith(("file:", "data:", "blob:", "about:")):
                    await route.continue_()
                elif await stand_in_for_ollama(route):
                    pass
                else:
                    errors.append(f"it tried to load {route.request.url[:90]} from the network")
                    await route.abort()

            await context.route("**/*", gate)
            page_ = await context.new_page()
            page_.on("pageerror", lambda error: errors.append(" ".join(str(error).split())[:200]))
            await page_.goto(path.as_uri(), wait_until="load", timeout=15000)
            await page_.wait_for_timeout(600)
            if not await page_.evaluate("() => !!(window.__lab && window.__lab.fast)"):
                return Learning(ran=True, error=errors[0] if errors else "the lab never started on the page")
            outcome = {"history": [], "error": "", "solvedAt": 0}
            done = 0
            while done < generations:                 # a few at a time, so a slow world can't hang the check
                step = min(5, generations - done)
                outcome = await page_.evaluate(f"() => window.__lab.fast({step})")
                done += step
                if outcome.get("error"):
                    break
            return Learning(ran=True, error=outcome.get("error") or (errors[0] if errors else ""),
                            history=list(outcome.get("history") or []), solved_at=int(outcome.get("solvedAt") or 0))
        finally:
            await browser.close()


async def learning_check(path: Path, generations: int = CHECK_GENERATIONS) -> Learning:
    """Run whole generations of the page in a real browser, offline, and see whether it learns."""
    try:
        import playwright.async_api  # noqa: F401
    except ImportError:
        return Learning(ran=False, detail="Playwright is not installed")
    from .builder import _on_fresh_loop

    limit = CHECK_TIMEOUT_S * max(1.0, generations / CHECK_GENERATIONS)   # a longer check gets longer

    def in_thread() -> Learning:
        try:
            return _on_fresh_loop(lambda: _run(path, generations), limit)
        except asyncio.TimeoutError:
            return Learning(ran=True, error=f"{generations} generations took longer than {limit:.0f} "
                                            "seconds, which is far too slow to learn anything")

    try:
        return await asyncio.wait_for(asyncio.to_thread(in_thread), timeout=limit + 20)
    except asyncio.TimeoutError:
        return Learning(ran=False, detail="the learning check timed out")
    except Exception as exc:
        return Learning(ran=False, detail=f"the learning check could not run ({str(exc)[:120]})")
