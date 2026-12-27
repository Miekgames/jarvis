"""The local coder's studio: big apps, made of several files (3.0).

The owner (2026-12-26): "go ham on the local coder, it should be as good, if not better than claude code" and "like
with you i can literally create a realistic racing simulator i want the local code to be able to do that" -- with
the bar "lights that actually beam, smoke, fire, water reflections, rocks on the road, lights in windows, and the
car actually look like a car".

The single-file builder (builder.py) rewrites the whole app for every change, so the app can never be bigger than
the model can write in one reply (about 23 KB at a 16K context). Here the app is several files instead, each small
enough for the model to write well, the way a person (or Claude Code) would lay it out:

1. **Plan**: the model lays out the files -- what each does and the names it defines -- in load order.
2. **Kits**: ORION's tested building blocks go in lib/ first -- the 3D engine (lights with beams, smoke, fire,
   reflecting water, rocks, lit buildings, a real car model) and realistic car physics -- so the model builds the
   game on them instead of re-inventing a renderer it would get wrong. It's told exactly what they offer.
3. **Write**: each file in turn, shown the plan and what the files before it define. Each is syntax-checked.
4. **Look**: the whole thing is opened in a real browser, offline: errors are traced to the file and line that
   threw, the keys are held down to see that it responds, and the 3D kit's own inventory says what is really in
   the scene. A file that throws is sent back with its error until it doesn't.
5. **Grow**: each later change names the files it touches, rewrites only those, and is kept only if the app still
   opens cleanly and nothing that was asked for (beams, smoke ...) went missing. What was asked for and isn't there
   yet is worked on first.

The runner drives it exactly as it drives the single-file builder (first_version / improve / fix).
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .builder import (BUILD_TEMPERATURE, CHARS_PER_TOKEN, DEFAULT_NUM_CTX, PREVIEW, Outcome, Target, Trial,
                      _on_fresh_loop, diff_stats, outside_addresses, try_out)
from .session import HIDDEN, adopt_hidden

logger = logging.getLogger("orion.autonomy.studio")

__all__ = ["Studio", "wants_studio", "kits_for", "criteria_for", "look", "Look"]

KIT_DIR = Path(__file__).resolve().parent / "kits"
KITS: Dict[str, Dict[str, Any]] = {
    "scene3d": {"file": "scene3d.js", "global": "Scene3D", "when": re.compile(
        r"\b3d\b|three.?d|racing|\brace\s*(?:game|track|cars?)\b|\bracer\b|\bdriving\b|"
        r"\bdrive\s+(?:a|the|around|my)\s+(?!folder|files?)|flight\s*sim\w*|open.?world|first.?person|\bfps\b|"
        r"headlights?|realistic\b.{0,40}\b(?:sim\w*|game|world|scene)", re.I)},
    "vehicle": {"file": "vehicle.js", "global": "Vehicle", "when": re.compile(
        r"racing|\brace\b|\bracer\b|driv|\bcars?\b|kart|rally|drift|traffic|vehicle|truck", re.I)},
}
# What the owner asked to see, and how the 3D kit's inventory proves it's there (never the model's word for it).
CRITERIA: List[Tuple[re.Pattern, str, Callable[[Dict[str, Any]], bool], str]] = [
    (re.compile(r"beam|headlight|light\s*rays?|spot\s*lights?", re.I), "lights that beam",
     lambda inv: inv.get("beams", 0) > 0, "lights with visible beams: E.spot({ ..., beam: 0.3 }) (car headlights "
     "from Scene3D.build.car already have them; street lamps: Scene3D.build.lamp)"),
    (re.compile(r"smoke", re.I), "smoke",
     lambda inv: (inv.get("emitters") or {}).get("smoke", 0) > 0 and (inv.get("particlesByKind") or {}).get("smoke", 0) > 0,
     "smoke that can be seen: E.emitter({ kind: 'smoke', pos, rate: 15 }) -- e.g. from a fire, and tyre smoke from the "
     "car with its rate set from the physics' slip"),
    (re.compile(r"\bfire|flames?", re.I), "fire",
     lambda inv: (inv.get("emitters") or {}).get("fire", 0) > 0 and (inv.get("particlesByKind") or {}).get("fire", 0) > 0,
     "fire: E.emitter({ kind: 'fire', pos, rate: 40 }) -- burning barrels or a burning wreck by the road"),
    (re.compile(r"water|reflect|puddle|lake|river", re.I), "water reflections",
     lambda inv: inv.get("waters", 0) > 0, "reflecting water: Scene3D.build.city puts puddles and a harbour in; or "
     "E.water({ x, z, w, d })"),
    (re.compile(r"\brocks?\b|boulders?|stones?", re.I), "rocks",
     lambda inv: inv.get("rocks", 0) > 0, "rocks on and beside the road: Scene3D.build.city puts them in; or "
     "Scene3D.build.rock(E, { x, z, size, seed })"),
    (re.compile(r"windows?", re.I), "lights in windows",
     lambda inv: inv.get("litWindows", 0) > 0, "buildings with lit windows: Scene3D.build.city lines the track with "
     "them; or Scene3D.build.building(E, { x, z, w, d, h, seed })"),
    (re.compile(r"\bcars?\b|vehicle", re.I), "a car that looks like a car",
     lambda inv: inv.get("cars", 0) > 0, "the car built with Scene3D.build.car(E, { color })"),
]
# The kits used together, in a few lines: a 14B model follows a pattern far more reliably than an API description.
EXAMPLE = """// A tiny example of the kits working together (yours is several files and far richer):
const E = Scene3D.create(document.getElementById('view'), { time: 'night', fog: 0.01 });
Scene3D.build.ground(E, {});
const track = Scene3D.build.circuit(E, { seed: 4, size: 200, wet: true });   // a circuit that never crosses itself
Scene3D.build.city(E, track, { seed: 9 });       // buildings with lit windows, lamps, rocks, puddles, fires, a harbour
const body = Scene3D.build.car(E, { color: '#1d5fd6' });
const start = track.grid(0), car = Vehicle.create(start);
const rivalBody = Scene3D.build.car(E, { color: '#d63a1d' }), rival = Vehicle.create(track.grid(1));
const ai = Vehicle.driver(rival, track, { skill: 0.85 });
const race = Vehicle.race(track, [{ car: car, name: 'You' }, { car: rival, name: 'Rival' }], { laps: 3 });
const tyreSmoke = E.emitter({ kind: 'smoke', parent: body, pos: [0, 0.2, -1.4], rate: 0, size: 0.8 });
const keys = {};
addEventListener('keydown', (e) => { keys[e.code] = true; });
addEventListener('keyup', (e) => { keys[e.code] = false; });
const map = document.createElement('canvas');                 // a minimap in the corner
map.width = 180; map.height = 140; map.style.cssText = 'position:fixed;right:12px;bottom:12px';
document.body.appendChild(map);
let lights = 0, clock = 0;
E.loop(function (dt) {
  clock += dt;                                                // the start: five red lights, then go
  if (!race.started) { lights = Math.min(5, Math.floor(clock)); track.startLights.set(lights); if (clock > 6) { track.startLights.go(); race.start(); } }
  const grip = (c) => track.nearest([c.x, 0, c.z]).onRoad ? 1 : 0.55;
  if (race.started) {
    car.update(dt, { throttle: keys.ArrowUp || keys.KeyW ? 1 : 0, brake: keys.ArrowDown || keys.KeyS ? 1 : 0,
                     steer: (keys.ArrowRight || keys.KeyD ? 1 : 0) - (keys.ArrowLeft || keys.KeyA ? 1 : 0),
                     handbrake: !!keys.Space }, grip(car));
    rival.update(dt, ai.controls(), grip(rival));
    Vehicle.collide([car, rival]);
    race.update(dt);
  }
  [[body, car], [rivalBody, rival]].forEach(([b, c]) => {
    b.pos = [c.x, 0, c.z]; b.rot = [c.pitch, c.yaw, c.roll];
    b.wheels.forEach((w) => { w.spin = c.wheelTurn; w.steer = c.steerAngle; });
  });
  tyreSmoke.rate = car.slip * 80;
  Scene3D.chase(E, body, { dist: 7, height: 2.6 });
  const me = race.entry(car);
  document.getElementById('hud').textContent = Math.round(car.kmh) + ' km/h  lap ' + Math.max(1, me.lap) + '/' + race.laps + '  P' + me.position;
  Scene3D.minimap(map, track, [{ x: rival.x, z: rival.z, color: '#f44' }, { x: car.x, z: car.z, color: '#4af' }]);
});
"""
_BIG = re.compile(r"\b(?:multi.?file|several files|many files)\b", re.I)

FILE_MAX = 14000                   # a file the model can still rewrite whole, with room for the rest of the prompt
MAX_FILES = 10
LOOK_TIMEOUT_S = 75.0
FIX_ROUNDS = 5
MAX_TOKENS_FILE = 5200


def kits_into(folder: Path, names: List[str]) -> List[str]:
    """Put the named kits in folder/lib (for Claude Code, which works in the project folder). What was put there."""
    done = []
    for name in names:
        target = Path(folder) / "lib" / KITS[name]["file"]
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(KIT_DIR / KITS[name]["file"], target)
            done.append(f"lib/{KITS[name]['file']}")
    return done


def kits_for(prompt: str) -> List[str]:
    """The kits a request needs: the 3D kit for a 3D world, and the car physics only on top of it (a "car
    maintenance tracker" is not a driving game)."""
    if not KITS["scene3d"]["when"].search(prompt or ""):
        return []
    return ["scene3d"] + (["vehicle"] if KITS["vehicle"]["when"].search(prompt or "") else [])


def wants_studio(prompt: str) -> bool:
    """Big apps go to the studio: anything 3D, realistic, a simulator, a driving game -- not "an AI learns to ..."
    (the learning lab does those)."""
    from .kit import wants_learning

    if wants_learning(prompt or ""):
        return False
    return bool(kits_for(prompt)) or bool(_BIG.search(prompt or ""))


def criteria_for(prompt: str) -> List[Tuple[str, Callable[[Dict[str, Any]], bool], str]]:
    found = [(name, test, how) for pattern, name, test, how in CRITERIA if pattern.search(prompt or "")]
    return found if "scene3d" in kits_for(prompt) else []


def kit_doc(name: str) -> str:
    """The comment at the top of a kit: what it offers and how to call it -- all the model needs to use it."""
    text = (KIT_DIR / KITS[name]["file"]).read_text(encoding="utf-8")
    m = re.match(r"\s*/\*(.*?)\*/", text, re.S)
    lines = [re.sub(r"^\s*\* ?", "", line) for line in (m.group(1) if m else "").splitlines()]
    return f"lib/{KITS[name]['file']} (global {KITS[name]['global']}):\n" + "\n".join(lines).strip()


def outline(name: str, code: str, limit: int = 40) -> str:
    """The names a file defines, with the comment just above each: how other files may use it."""
    out: List[str] = []
    lines = code.splitlines()
    for k, line in enumerate(lines):
        if re.match(r"(?:function\s+\w+|(?:const|let|var|class)\s+\w+|window\.\w+\s*=|\w+\.prototype\.\w+\s*=|"
                    r"\s{2}(?:async\s+)?\w+\s*\([^)]*\)\s*\{|\s{2}\w+\s*:\s*(?:async\s+)?function)", line):
            prev = lines[k - 1].strip() if k else ""
            if prev.startswith(("//", "/**", "*")) and len(out) < limit * 2:
                out.append(prev[:140])
            out.append(line.rstrip()[:160].rstrip("{ ") + (" ..." if line.rstrip().endswith("{") else ""))
        if len(out) >= limit:
            out.append("...")
            break
    return f"{name}:\n" + ("\n".join(out) if out else "(defines nothing at the top level)")


def extract_code(reply: str) -> Optional[str]:
    """The file in a reply: its longest fenced block (or the reply itself when it's plainly code)."""
    blocks = re.findall(r"```[\w+-]*[ \t]*\n(.*?)```", reply or "", re.S)
    if blocks:
        return max(blocks, key=len).strip() + "\n"
    opened = re.search(r"```[\w+-]*[ \t]*\n(.*)$", reply or "", re.S)
    if opened:
        return None                                   # cut off before the end
    text = (reply or "").strip()
    if re.match(r"(?:/[/*]|'use strict'|\"use strict\"|function|const|let|var|class|\(function|window\.)", text):
        return text + "\n"
    return None


def parse_json(reply: str) -> Optional[Any]:
    text = (reply or "").strip()
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        return None
    for end in range(len(text), start, -1):
        if text[end - 1] in "}]":
            try:
                return json.loads(text[start:end])
            except ValueError:
                continue
    return None


_ELIDED = re.compile(r"(?://|/\*)\s*(?:\.\.\.|…|rest of|same as before|unchanged|existing code|todo|your code)",
                     re.I)


def code_problem(name: str, code: str, before: str = "") -> Optional[str]:
    if not code or len(code.strip()) < 40:
        return f"`{name}` came back empty"
    if name.endswith(".js") and re.match(r"\s*<(?:!doctype|html|head|body|div|script|style)\b", code, re.I):
        return (f"`{name}` came back as an HTML page. It has to be JavaScript only: index.html is fixed, so make "
                "any elements you need from the script (document.createElement, then appendChild)")
    if re.search(r"^\s*(?:import\s|export\s)", code, re.M):
        return f"`{name}` uses import/export, which doesn't work from a folder: plain scripts only"
    if _ELIDED.search(code):
        return f"`{name}` left part of itself out behind a placeholder comment instead of writing it"
    outside = outside_addresses(code)
    if outside:
        return f"`{name}` loads something from the network ({outside[0][:60]}); it has to work offline"
    if before and len(code) < len(before) * 0.55:
        return f"`{name}` came back at half its size: parts of it were dropped"
    if len(code.encode("utf-8")) > FILE_MAX * 1.6:
        return f"`{name}` is too long ({len(code) // 1000} KB) to keep changing safely: split it into two files"
    return None


PAGE_IDS = ("view", "hud", "menu")              # what the index.html the studio writes has, and nothing else
_LOOKUP = re.compile(r"""getElementById\(\s*['"`]([\w-]+)['"`]\s*\)|querySelector(?:All)?\(\s*['"`]#([\w-]+)['"`]""")
_MADE_ID = re.compile(r"""\.id\s*=\s*['"`]([\w-]+)['"`]|\bid\s*=\s*\\?['"]([\w-]+)\\?['"]|setAttribute\(\s*['"`]id['"`]\s*,\s*['"`]([\w-]+)""")


def missing_elements(files: Dict[str, str]) -> Dict[str, List[str]]:
    """Ids each script looks up that nothing makes: not on the page and not created by any script. File -> ids."""
    made = set(PAGE_IDS)
    for name, code in files.items():
        if name.endswith((".js", ".html")):
            made.update(g for m in _MADE_ID.finditer(code) for g in m.groups() if g)
    out: Dict[str, List[str]] = {}
    for name, code in files.items():
        if name.endswith(".js") and not name.startswith("lib/"):
            wanted = [g for m in _LOOKUP.finditer(code) for g in m.groups() if g]
            gone = sorted({w for w in wanted if w not in made})
            if gone:
                out[name] = gone
    return out


def page_note(files: Dict[str, str], name: str = "") -> str:
    """For the coder: the page's only elements, and the ids its scripts look up that don't exist."""
    gone = missing_elements(files)
    if name:
        gone = {name: gone[name]} if name in gone else {}
    if not gone:
        return ""
    lines = [f"`{n}` looks up " + ", ".join("#" + i for i in ids) for n, ids in gone.items()]
    return ("\nThe page has only <canvas id=\"view\">, <div id=\"hud\"> and <div id=\"menu\"> (index.html is fixed "
            "and can't be changed), and #hud and #menu start empty. " + "; ".join(lines) + ", which don't exist, so "
            "getElementById gives null. Create those elements from the script (document.createElement, set .id, then "
            "append them to #hud or #menu) before using them.")


def name_note(message: str, name: str, files: Dict[str, str], order: List[str]) -> str:
    """For "x is not defined": where x is made, if anywhere, and whether that file loads too late for `name`."""
    found = re.search(r"\b([A-Za-z_$][\w$]*) is not defined", message or "")
    if not found:
        return ""
    word = re.escape(found.group(1))
    made = re.compile(rf"\b(?:function\s+{word}\s*\(|(?:let|const|var|class)\s+{word}\b)|window\.{word}\s*=(?!=)")
    makers = [n for n in order if n in files and n != name and made.search(files[n])]
    word = found.group(1)
    if not makers:
        if name in files and made.search(files[name]):
            return ""
        return (f"\nNo file defines `{word}`. Define it in `{name}` (or in the file it belongs to), or stop "
                "using it.")
    maker = makers[0]
    if name in order and maker in order and order.index(maker) > order.index(name):
        return (f"\n`{word}` is defined in `{maker}`, which loads after `{name}`, so code that runs while "
                f"`{name}` loads can't use it yet. Use it only from code that runs later (from a function called "
                "once the page has loaded, or from main.js, which loads last), or remove that call if main.js "
                "already makes it.")
    return ""


async def syntax_error(path: Path) -> Optional[str]:
    """`node --check`, when Node is here: a syntax error caught before the browser is even opened."""
    node = shutil.which("node")
    if not node:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(node, "--check", str(path), stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
    except (OSError, asyncio.TimeoutError):
        return None
    if proc.returncode == 0:
        return None
    text = out.decode("utf-8", "replace")
    line = re.search(r":(\d+)\s*\n", text)
    said = next((t for t in text.splitlines() if "Error" in t), text.strip().splitlines()[-1] if text.strip() else "")
    return f"{said.strip()[:200]}" + (f" (line {line.group(1)})" if line else "")


# -- looking at it in a browser ------------------------------------------------------------------------------------------
@dataclass
class Look:
    ran: bool = False
    errors: List[Dict[str, Any]] = field(default_factory=list)      # {message, file, line}
    moved: Optional[bool] = None                                    # did the picture change while keys were held
    inventory: Dict[str, Any] = field(default_factory=dict)         # the 3D kit's account of the scene
    rendered: bool = True
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.ran and not self.errors and self.rendered

    def summary(self) -> str:
        if not self.ran:
            return self.detail or "it couldn't be opened"
        if self.errors:
            e = self.errors[0]
            where = f" ({e['file']} line {e['line']})" if e.get("file") else ""
            more = len(self.errors) - 1
            return e["message"] + where + (f" (and {more} more)" if more > 0 else "")
        if not self.rendered:
            return "the page showed nothing"
        return "opened without errors" + ("; the picture moved when the keys were held" if self.moved else "")


_FRAME = re.compile(r"(?:file:///|/)[^\s()]*?/((?:js|lib|src)/[\w.-]+\.js|[\w.-]+\.js):(\d+)(?::\d+)?")


def _where(text: str) -> Tuple[str, int]:
    for m in _FRAME.finditer(text or ""):
        if not m.group(1).startswith("lib/"):
            return m.group(1), int(m.group(2))
    m = _FRAME.search(text or "")
    return (m.group(1), int(m.group(2))) if m else ("", 0)


async def _look(folder: Path, shot: Optional[Path]) -> Look:
    from playwright.async_api import async_playwright

    found = Look(ran=True)

    def note(message: str, file: str = "", line: int = 0) -> None:
        message = " ".join(str(message).split())[:240]
        if message and not any(e["message"] == message for e in found.errors):
            found.errors.append({"message": message, "file": file, "line": line})

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=[
            "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 720})

            async def gate(route) -> None:
                url = route.request.url
                if url.startswith(("file:", "data:", "blob:", "about:")):
                    await route.continue_()
                else:
                    note(f"it tried to load {url[:90]} from the network")
                    await route.abort()

            await page.route("**/*", gate)

            def on_error(error) -> None:
                stack = getattr(error, "stack", "") or ""
                file, line = _where(stack)
                note(getattr(error, "message", "") or str(error), file, line)

            def on_console(message) -> None:
                if message.type != "error":
                    return
                text = message.text or ""
                location = getattr(message, "location", None) or {}
                url = location.get("url", "") if isinstance(location, dict) else ""
                # The kit catches what an app's own code throws in its frame loop and logs it with the stack: the
                # app's file in that stack is the one to fix, not the kit's line that logged it (run 2: twenty
                # minutes of "fixing js/main.js" for a mistake in js/scene.js).
                file, line = _where(text)
                if not file or file.startswith("lib/"):
                    file, line = _where(f"{url}:{location.get('lineNumber', 0) + 1 if isinstance(location, dict) else 0}"
                                        if url else text)
                note(text, file, line)

            page.on("pageerror", on_error)
            page.on("console", on_console)
            page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            await page.goto((folder / "index.html").as_uri(), wait_until="load", timeout=20000)
            await page.wait_for_timeout(1800)
            before = await page.screenshot()
            try:                                              # start it the way a player would
                await page.mouse.click(640, 360)
                for key in ("Enter", "Space"):
                    await page.keyboard.press(key)
                    await page.wait_for_timeout(150)
                await page.keyboard.down("ArrowUp"); await page.keyboard.down("KeyW")
                await page.wait_for_timeout(1500)
                # A race may start with a countdown: keep the accelerator down for up to 7 seconds more, until the
                # player's car is seen to move (the 3D kit says how far it has gone).
                for _ in range(7):
                    travel = await page.evaluate("window.Scene3D && Scene3D.inventory ? Scene3D.inventory().playerTravel : -1")
                    if travel is None or travel < 0 or travel > 1:
                        break
                    await page.wait_for_timeout(1000)
                await page.keyboard.down("ArrowLeft"); await page.keyboard.down("KeyA")
                await page.wait_for_timeout(600)
                for key in ("ArrowLeft", "KeyA", "ArrowUp", "KeyW"):
                    await page.keyboard.up(key)
                await page.wait_for_timeout(400)
            except Exception as exc:
                note(f"it stopped responding to the keyboard ({str(exc)[:80]})")
            after = await page.screenshot()
            found.moved = _changed(before, after)
            found.rendered = _not_blank(after)
            try:
                found.inventory = await asyncio.wait_for(page.evaluate(
                    "window.Scene3D && Scene3D.inventory ? Scene3D.inventory() : null"), 10) or {}
            except Exception:
                found.inventory = {}
            travel = found.inventory.get("playerTravel", -1)
            if isinstance(travel, (int, float)) and travel >= 0:
                found.moved = travel > 1          # the car itself, not a flickering fire, is what has to move
            if found.inventory.get("error"):
                note("the 3D view stopped: " + str(found.inventory["error"]))
            if shot is not None:
                shot.write_bytes(after)
        except Exception as exc:
            text = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
            note("the page never finished loading, which usually means a loop that never ends"
                 if "Timeout" in text else f"the browser couldn't open it: {text}")
        finally:
            try:
                await browser.close()
            except Exception:
                pass
    return found


def _changed(a: bytes, b: bytes) -> bool:
    try:
        from PIL import Image, ImageChops

        x, y = Image.open(io.BytesIO(a)).convert("L"), Image.open(io.BytesIO(b)).convert("L")
        diff = ImageChops.difference(x, y).point(lambda v: 255 if v > 12 else 0)
        return (diff.histogram()[255] / (x.size[0] * x.size[1])) > 0.01
    except Exception:
        return a != b


def _not_blank(png: bytes) -> bool:
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(png)).convert("L")
        lo, hi = img.getextrema()
        return hi - lo > 8
    except Exception:
        return True


async def look(folder: Path, shot: Optional[Path] = None) -> Look:
    """Open the app in a real browser, offline, play it for a few seconds, and say what happened."""
    try:
        import playwright.async_api  # noqa: F401
    except ImportError:
        return Look(ran=False, detail="Playwright isn't installed")

    def run() -> Look:
        try:
            return _on_fresh_loop(lambda: _look(folder, shot), LOOK_TIMEOUT_S)
        except asyncio.TimeoutError:
            return Look(ran=True, errors=[{"message": "the page hung the browser", "file": "", "line": 0}])

    try:
        return await asyncio.wait_for(asyncio.to_thread(run), timeout=LOOK_TIMEOUT_S + 20)
    except Exception as exc:
        return Look(ran=False, detail=f"the browser check couldn't run ({str(exc)[:120]})")


# -- the studio ----------------------------------------------------------------------------------------------------------
_SYSTEM = ("You are an expert JavaScript game and graphics programmer. You write complete, working, well-organised "
           "code that runs in a browser from a folder, offline: plain <script> files (no modules, no import/export, no "
           "libraries except ORION's kits, which are given). Never leave placeholders, TODOs or '...': every function "
           "is written in full. Use only names that exist: the kits', the earlier files', and your own.")

INDEX = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="style.css">
</head>
<body>
<canvas id="view"></canvas>
<div id="hud"></div>
<div id="menu"></div>
{scripts}
</body>
</html>
"""
BASE_CSS = ("html,body{margin:0;height:100%;overflow:hidden;background:#000;color:#e8f0ff;font-family:system-ui,"
            "sans-serif}\n#view{position:fixed;inset:0;width:100%;height:100%;display:block}\n#hud{position:fixed;"
            "inset:0;pointer-events:none}\n#menu{position:fixed;inset:0;pointer-events:none}\n#menu *{pointer-events:auto}\n")
# After the model's own CSS: an empty panel is never drawn (the first racing build had a dark box over the road).
GUARD_CSS = "\n#hud:empty,#menu:empty{display:none!important}\n"


class Studio:
    """Builds one app as several files, one tested change at a time. Same surface as builder.Builder."""

    def __init__(self, orchestrator, session, target: Optional[Target] = None, num_ctx: int = DEFAULT_NUM_CTX):
        self.orchestrator = orchestrator
        self.session = session
        self.target = Target("index.html", "html")
        self.num_ctx = int(num_ctx or DEFAULT_NUM_CTX)
        self.max_bytes = 400_000
        self.workspace = Path(session.workspace)
        self.path = self.workspace / "index.html"
        self.hidden = adopt_hidden(self.workspace)
        self.files: Dict[str, str] = {}          # the kept version: name -> code (js files and style.css)
        self.plan: List[Dict[str, str]] = []
        self.title = "App"
        self.kits = kits_for(session.prompt)
        self.criteria = criteria_for(session.prompt)
        self.version = 0
        self.durations: List[float] = []
        self.last_look: Optional[Look] = None
        self.last_smoke = None
        self.learning = None
        self.context = ""
        self.inventory: List[str] = []
        self.controls: List[str] = []

    # -- what the runner reads -------------------------------------------------------------------------------------
    @property
    def size(self) -> int:
        return sum(len(code.encode("utf-8")) for code in self.files.values())

    @property
    def full(self) -> bool:
        return self.size >= self.max_bytes

    @property
    def expected_seconds(self) -> float:
        recent = self.durations[-3:]
        return sum(recent) / len(recent) if recent else 240.0

    @property
    def current(self) -> str:
        """What the app is now, for planning features: every file's outline (the whole app wouldn't fit)."""
        return self.overview()

    def overview(self) -> str:
        parts = [f"index.html loads, in order: lib/ kits ({', '.join(self.kits) or 'none'}), then "
                 + ", ".join(self.order())]
        parts += [outline(name, self.files[name]) for name in self.order() if name in self.files]
        if self.last_look is not None and self.last_look.inventory:
            parts.append("In the scene now: " + self._seen(self.last_look.inventory))
        return "\n\n".join(parts)

    def order(self) -> List[str]:
        return [f["name"] for f in self.plan]

    # -- model calls -----------------------------------------------------------------------------------------------
    async def _ask(self, prompt: str, max_tokens: int, temperature: float = BUILD_TEMPERATURE) -> str:
        # Streamed, and stopped where the code block closes: a whole file takes the 14B model longer than the
        # 300 s one plain call may take (the first racing build lost its 3D car and its steering to that), and
        # whatever it says after the block is never used.
        return await self.orchestrator.ask(prompt, system=_SYSTEM, purpose="coding", max_tokens=max_tokens,
                                           temperature=temperature, until=_block_closed)

    def _brief(self) -> str:
        from .brief import brief_for

        text = f"We are building: {self.session.prompt}\n"
        done = brief_for(self.session.prompt).done
        if done:
            text += "What it must be:\n" + "\n".join(f"- {item}" for item in done) + "\n"
        if self.criteria:
            text += ("The owner must be able to SEE all of these:\n"
                     + "\n".join(f"- {name}: {how}" for name, _, how in self.criteria) + "\n")
        return text

    def _kit_text(self) -> str:
        if not self.kits:
            return ""
        text = ("ORION's tested kits are already in lib/ and load first. Build on them -- don't write your own "
                "renderer or physics:\n\n" + "\n\n".join(kit_doc(name) for name in self.kits) + "\n")
        if "scene3d" in self.kits and "vehicle" in self.kits:
            text += "\n```javascript\n" + EXAMPLE + "```\n"
        return text

    def _room(self, *texts: str) -> int:
        used = sum(len(t) for t in texts) / CHARS_PER_TOKEN
        return int(max(1500, min(MAX_TOKENS_FILE, self.num_ctx * 0.97 - used - 400)))

    # -- 1. the plan -----------------------------------------------------------------------------------------------
    async def _make_plan(self, rejected: str = "") -> Optional[str]:
        prompt = (self._brief() + "\n" + self._kit_text() + "\n"
                  "It's a browser app of several JavaScript files, loaded in order by index.html as plain <script> "
                  "tags (no modules), so each file can use what the files before it define. index.html is written "
                  "for you: a <canvas id=\"view\"> filling the window, with <div id=\"hud\"> and <div id=\"menu\"> "
                  "over it, both empty, and no other elements: the scripts create everything shown in the HUD and "
                  "menu (document.createElement). You also write style.css.\n\n"
                  "Plan the files. Reply with only JSON:\n"
                  '{"title": "the app\'s name", "files": [{"name": "js/<name>.js", "does": "what it is for", '
                  '"defines": "the global names it creates and the functions other files call, with their '
                  'arguments"}]}\n'
                  "Rules: 4 to 8 files; each file at most about 250 lines; a file may use only the kits and the "
                  "files before it; the last file is js/main.js, which creates everything and starts it; put the "
                  "game's controls (arrow keys and WASD) and a HUD in their own files. Plan the whole, finished "
                  "thing described above -- every point of it -- not a demo.")
        if self.context:
            prompt += "\n\n" + self.context
        if rejected:
            prompt += f"\n\nThe last plan couldn't be used: {rejected}. Plan again without that problem."
        reply = await self._ask(prompt, 1200, temperature=0.3)
        data = parse_json(reply)
        files = data.get("files") if isinstance(data, dict) else data if isinstance(data, list) else None
        if not isinstance(files, list) or not files:
            return "the reply wasn't the JSON plan asked for"
        plan, seen = [], set()
        for item in files[:MAX_FILES]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip().replace("\\", "/").lstrip("./")
            if not re.fullmatch(r"js/[a-z0-9_-]+\.js", name, re.I) or name in seen:
                continue
            seen.add(name)
            plan.append({"name": name, "does": str(item.get("does") or "")[:300],
                         "defines": str(item.get("defines") or "")[:400]})
        if len(plan) < 2:
            return "it planned fewer than two usable files (names must look like js/name.js)"
        main = next((f for f in plan if f["name"] == "js/main.js"), None)
        if main is None:
            plan.append({"name": "js/main.js", "does": "creates everything and starts the game loop", "defines": "nothing"})
        else:
            plan.remove(main)
            plan.append(main)
        self.plan = plan
        self.title = str((data or {}).get("title") or "App")[:80] if isinstance(data, dict) else "App"
        return None

    # -- 2. writing files ------------------------------------------------------------------------------------------
    def _plan_text(self) -> str:
        return "\n".join(f"- {f['name']}: {f['does']} Defines: {f['defines']}" for f in self.plan)

    def _others(self, name: str, files: Dict[str, str], upto: bool = False) -> str:
        names = self.order()
        chosen = names[:names.index(name)] if upto and name in names else [n for n in names if n != name]
        parts = []
        for other in chosen:
            if other in files:
                code = files[other]
                parts.append(f"{other} (in full):\n```javascript\n{code}```" if len(code) < 2500 else outline(other, code))
        return "\n\n".join(parts)

    async def _write(self, name: str, files: Dict[str, str], rejected: str = "") -> Tuple[Optional[str], str]:
        spec = next((f for f in self.plan if f["name"] == name), {"does": "", "defines": ""})
        prompt = (self._brief() + "\n" + self._kit_text() + "\nThe files, in the order they load:\n" + self._plan_text()
                  + "\n\n")
        earlier = self._others(name, files, upto=True)
        if earlier:
            prompt += "Already written:\n\n" + earlier + "\n\n"
        prompt += (f"Now write `{name}` in full: {spec['does']} It must define: {spec['defines']}\n"
                   "The page has only <canvas id=\"view\">, an empty <div id=\"hud\"> and an empty <div id=\"menu\">: "
                   "any other element this file uses, it creates itself (document.createElement, set .id, append).\n"
                   "Make it genuinely good -- this is the real thing, not a sketch. Reply with the whole file in one "
                   "```javascript block.")
        if rejected:
            prompt += f"\n\nThe last version of this file was refused: {rejected}. Write it again without that problem."
        reply = await self._ask(prompt, self._room(prompt))
        code = extract_code(reply)
        if code is None:
            return None, "the reply was cut off before the end of the file"
        return code, ""

    async def _css(self) -> str:
        prompt = (self._brief() + "\nThe page: a <canvas id=\"view\"> filling the window, with <div id=\"hud\"> and "
                  "<div id=\"menu\"> over it; the HUD and menu are filled in by these files:\n" + self._plan_text()
                  + "\n\nWrite style.css: a polished look for the HUD (speed, lap, time and so on) and the menu. Reply "
                  "with the whole file in one ```css block.")
        reply = await self._ask(prompt, 1500)
        code = extract_code(reply)
        return BASE_CSS + "\n" + (code or "") + GUARD_CSS

    def _index(self) -> str:
        scripts = [f"lib/{KITS[k]['file']}" for k in self.kits] + self.order()
        return INDEX.format(title=self.title.replace("<", ""), scripts="\n".join(
            f'<script src="{src}"></script>' for src in scripts))

    def _lay_out(self, folder: Path, files: Dict[str, str]) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "js").mkdir(exist_ok=True)
        if self.kits:
            (folder / "lib").mkdir(exist_ok=True)
            for k in self.kits:
                shutil.copy2(KIT_DIR / KITS[k]["file"], folder / "lib" / KITS[k]["file"])
        (folder / "index.html").write_text(self._index(), encoding="utf-8")
        for name, code in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(code, encoding="utf-8")

    async def _checked_write(self, name: str, files: Dict[str, str], scratch: Path) -> Optional[str]:
        """Write one file, syntax-checked, with two more tries given the reason. The problem, or None."""
        rejected = ""
        for _ in range(3):
            if self.session.stopping:
                return "stopped"
            code, rejected = await self._write(name, files, rejected)
            if code is None:
                continue
            problem = code_problem(name, code)
            if not problem:
                path = scratch / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(code, encoding="utf-8")
                problem = await syntax_error(path)
                problem = f"`{name}` has a syntax error: {problem}" if problem else None
            if not problem:
                files[name] = code
                return None
            rejected = problem
        return rejected

    # -- 3. looking and fixing -------------------------------------------------------------------------------------
    async def _try(self, files: Dict[str, str], shot: bool = False) -> Look:
        scratch = self.hidden / "candidate"
        if scratch.exists():
            shutil.rmtree(scratch, ignore_errors=True)
        self._lay_out(scratch, files)
        return await look(scratch, (self.hidden / "candidate.png") if shot else None)

    def _blame(self, error: Dict[str, Any], files: Dict[str, str]) -> str:
        if error.get("file") in files:
            return error["file"]
        message = error.get("message", "")
        name = re.search(r"(\w+) is not (?:defined|a function)|Cannot read properties of \w+ \(reading '(\w+)'\)", message)
        if name:
            word = name.group(1) or name.group(2)
            users = [n for n in self.order() if n in files and re.search(rf"\b{re.escape(word)}\b", files[n])]
            if name.group(1):
                # "x is not defined": the file that uses x without making it (or getting it from another file).
                made = re.compile(rf"\b(?:let|const|var|function|class)\s+{re.escape(word)}\b|"
                                  rf"\b{re.escape(word)}\s*=(?!=)|import\s*\{{[^}}]*\b{re.escape(word)}\b")
                lacking = [n for n in users if not made.search(files[n])]
                if lacking:
                    return lacking[0]
            if users:
                return users[-1] if name.group(1) else users[0]
        return "js/main.js" if "js/main.js" in files else self.order()[-1]

    async def _fix(self, files: Dict[str, str], found: Look, rounds: int = FIX_ROUNDS) -> Tuple[Dict[str, str], Look]:
        """Send the file that threw back with its error until the app opens cleanly (or the rounds run out)."""
        turned_down = ""
        for _ in range(rounds):
            if found.ok or not found.ran or self.session.stopping:
                break
            error = found.errors[0] if found.errors else {"message": "the page showed nothing", "file": "", "line": 0}
            name = self._blame(error, files)
            if re.search(r"of null|is null|null \(", error.get("message", "")) and missing_elements(files):
                name = name if name in missing_elements(files) else next(iter(missing_elements(files)))
            code = files.get(name, "")
            lines = code.splitlines()
            at = int(error.get("line") or 0)
            context = ""
            if 0 < at <= len(lines):
                context = "\nAround that line:\n" + "\n".join(
                    f"{n + 1}: {lines[n]}" for n in range(max(0, at - 4), min(len(lines), at + 3)))
            prompt = (self._brief() + "\n" + self._kit_text() + "\nThe other files:\n\n" + self._others(name, files)
                      + f"\n\nWhen the app is opened in a browser it fails: {error['message']}"
                      + (f" ({name} line {at})" if at else "") + context + page_note(files, name)
                      + name_note(error.get("message", ""), name, files, self.order())
                      + (f"\n\nYour last try was turned down: {turned_down}" if turned_down else "")
                      + f"\n\nHere is `{name}`:\n```javascript\n{code}```\n\nFind the cause and fix it, keeping "
                      "everything else working. Reply with the whole corrected file in one ```javascript block.")
            reply = await self._ask(prompt, self._room(prompt))
            fixed = extract_code(reply)
            turned_down = ("there was no ```javascript block in it" if fixed is None
                           else code_problem(name, fixed, code) or "")
            if turned_down:
                self.session.note("note", f"turned down a fix for {name}: {turned_down[:160]}")
                continue
            path = self.hidden / "candidate" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(fixed, encoding="utf-8")
            problem = await syntax_error(path)
            if problem:
                turned_down = f"it doesn't parse: {problem[:300]}"
                path.write_text(code, encoding="utf-8")
                self.session.note("note", f"turned down a fix for {name}: {turned_down[:160]}")
                continue
            trial = dict(files)
            trial[name] = fixed
            again = await self._try(trial)
            if again.ok or len(again.errors) <= len(found.errors) and again.summary() != found.summary():
                files, found = trial, again
            self.session.note("note", f"fixing {name}: {found.summary()}")
        return files, found

    # -- keeping a version -----------------------------------------------------------------------------------------
    def _seen(self, inv: Dict[str, Any]) -> str:
        bits = []
        for key, label in (("cars", "car"), ("beams", "light beam"), ("waters", "reflecting water"), ("rocks", "rock"),
                           ("buildings", "building"), ("litWindows", "lit window")):
            if inv.get(key):
                bits.append(f"{inv[key]} {label}{'s' if inv[key] != 1 else ''}")
        kinds = inv.get("particlesByKind") or {}
        for kind in ("fire", "smoke", "spark"):
            if kinds.get(kind):
                bits.append(f"{kind} ({kinds[kind]} particles)")
        return ", ".join(bits) or "nothing from the 3D kit"

    def missing(self, inv: Optional[Dict[str, Any]] = None) -> List[Tuple[str, str]]:
        inv = inv if inv is not None else (self.last_look.inventory if self.last_look else {})
        return [(name, how) for name, test, how in self.criteria if not _safe(test, inv)]

    def _keep(self, files: Dict[str, str], found: Look) -> str:
        before = "\n".join(self.files.get(n, "") for n in sorted(set(self.files) | set(files)))
        after = "\n".join(files.get(n, "") for n in sorted(set(self.files) | set(files)))
        plus, minus = diff_stats(before, after)
        first = not self.files
        self.files = dict(files)
        self.version += 1
        for stale in (self.workspace / "js").glob("*.js") if (self.workspace / "js").is_dir() else []:
            if f"js/{stale.name}" not in files:
                stale.unlink()
        self._lay_out(self.workspace, files)
        versions = self.hidden / "versions" / f"v{self.version:03d}"
        self._lay_out(versions, files)
        shot = self.hidden / "candidate.png"
        if shot.exists():
            shutil.copy2(shot, self.workspace / PREVIEW)
            self.session.preview = PREVIEW
        self.last_look = found
        lines = sum(len(code.splitlines()) for code in files.values())
        self.session.artifact = "index.html"
        self.session.app = {
            "file": "index.html", "kind": "html", "lines": lines, "bytes": self.size, "max_bytes": self.max_bytes,
            "version": self.version, "checked": "browser" if found.ran else "untested",
            "tested": found.ok, "test_detail": found.summary(), "full": self.full,
            "files": ["index.html"] + [f"lib/{KITS[k]['file']}" for k in self.kits] + list(files),
            "kits": self.kits, "scene": found.inventory, "missing": [name for name, _ in self.missing(found.inventory)],
        }
        sentence = (f"{len(files)} files, {lines} lines" if first else f"+{plus} −{minus} lines") + f" · {found.summary()}"
        if found.inventory:
            sentence += f" · in the scene: {self._seen(found.inventory)}"
        return sentence

    # -- the runner's three calls ----------------------------------------------------------------------------------
    async def first_version(self, job) -> bool:
        job.state = "doing"
        self.session.note("step", f"starting: {job.title} (several files"
                          + (f", on ORION's {' and '.join(self.kits)} kit{'s' if len(self.kits) > 1 else ''}" if self.kits else "")
                          + ")")
        started = time.monotonic()
        rejected = ""
        for _ in range(3):
            if self.session.stopping or self.session.expired:
                break
            try:
                rejected = await self._make_plan(rejected) or ""
            except Exception as exc:
                rejected = f"the model call failed ({str(exc)[:120]})"
            if not rejected:
                break
        if rejected or not self.plan:
            return self._failed(job, f"no usable plan ({rejected})")
        self.session.note("note", "the plan: " + ", ".join(self.order()))

        files: Dict[str, str] = {}
        scratch = self.hidden / "candidate"
        self._lay_out(scratch, {})
        for spec in list(self.plan):
            try:
                problem = await self._checked_write(spec["name"], files, scratch)
            except Exception as exc:
                problem = f"the model call failed ({str(exc)[:120]})"
            if problem:
                return self._failed(job, f"couldn't write {spec['name']}: {problem}")
            self.session.note("note", f"wrote {spec['name']} ({len(files[spec['name']].splitlines())} lines)")
        try:
            files["style.css"] = await self._css()
        except Exception:
            files["style.css"] = BASE_CSS

        found = await self._try(files, shot=True)
        written = files
        if not found.ran:
            self.session.note("note", f"couldn't open it in a browser: {found.detail}")
        elif not found.ok:
            files, found = await self._fix(files, found)
        if found.ran and not found.ok:
            return self._failed(job, f"it still fails when opened: {found.summary()}")
        if found.ran and files is not written:
            await self._try(files, shot=True)                # the picture of the version that's kept
        sentence = self._keep(files, found)
        self.durations.append((time.monotonic() - started) / max(1, len(self.plan)))
        self.session.record_step(job.title, True, sentence, source=job.source)
        self.session.finish_job(job, sentence, done=True)
        missing = self.missing(found.inventory)
        if found.ran and found.moved is False and "vehicle" in self.kits:
            missing = [("driving that responds to the keys", "the car must drive with the arrow keys and WASD, and the "
                        "camera must follow it; holding the up arrow for two seconds has to move it")] + missing
        if missing:
            self.session.add_owner_jobs([f"Add {name}: {how}" for name, how in missing])
            self.session.note("note", "not in it yet: " + ", ".join(name for name, _ in missing) + " -- doing those next")
        self.session.save_record()
        return True

    def _failed(self, job, reason: str) -> bool:
        self.session.record_step(job.title, False, reason, source=job.source)
        self.session.note("note", f"first version: {reason}")
        self.session.finish_job(job, reason, done=False)
        self.session.save_record()
        return False

    async def _choose(self, instruction: str) -> Tuple[List[str], List[Dict[str, str]]]:
        prompt = (self._brief() + "\nThe app now:\n" + self.overview() + f"\n\nThe change to make: {instruction}\n\n"
                  "Which files need to change? Reply with only JSON: {\"change\": [\"js/a.js\"], \"new\": "
                  "[{\"name\": \"js/b.js\", \"does\": \"...\", \"defines\": \"...\"}]} -- at most 3 files in all. "
                  "A new file loads just before js/main.js; main.js must then be among those changed to use it.")
        data = parse_json(await self._ask(prompt, 400, temperature=0.2)) or {}
        change = [n for n in (data.get("change") or []) if isinstance(n, str) and n in self.files][:3]
        new = []
        for item in (data.get("new") or [])[:2]:
            if isinstance(item, dict) and re.fullmatch(r"js/[a-z0-9_-]+\.js", str(item.get("name", "")), re.I) \
                    and item["name"] not in self.files and len(self.plan) < MAX_FILES:
                new.append({"name": item["name"], "does": str(item.get("does", ""))[:300],
                            "defines": str(item.get("defines", ""))[:400]})
        if new and "js/main.js" not in change and "js/main.js" in self.files:
            change.append("js/main.js")
        if not change and not new:
            change = ["js/main.js"] if "js/main.js" in self.files else self.order()[-1:]
        return change[:3], new

    async def _rewrite(self, name: str, files: Dict[str, str], instruction: str, rejected: str) -> Tuple[Optional[str], str]:
        code = files.get(name, "")
        prompt = (self._brief() + "\n" + self._kit_text() + "\nThe other files:\n\n" + self._others(name, files)
                  + f"\n\nHere is `{name}`:\n```javascript\n{code}```\n\nMake this change: {instruction}\n"
                  "Do it properly: it must really work and be visible in the app. Keep everything that already works. "
                  f"Reply with the whole updated `{name}` in one ```javascript block.")
        if rejected:
            prompt += f"\n\nThe last attempt was refused: {rejected}. Make the change again without that problem."
        reply = await self._ask(prompt, self._room(prompt))
        new = extract_code(reply)
        if new is None:
            return None, f"the reply for {name} was cut off before the end"
        problem = code_problem(name, new, code)
        return (None, problem) if problem else (new, "")

    async def improve(self, job, instruction: str = "", feature: bool = True,
                      has_time: Optional[Callable[[], bool]] = None, check=None, whole_task: bool = False) -> bool:
        job.state = "doing"
        self.session.note("step", f"starting: {job.title}")
        instruction = instruction or job.title
        started = time.monotonic()
        rejected = ""
        for attempt in range(2):
            if self.session.stopping or (attempt and has_time is not None and not has_time()):
                break
            try:
                outcome = await self._change(instruction, rejected, feature, check)
            except Exception as exc:
                outcome = Outcome(False, f"the model call failed ({str(exc)[:120]})")
            if outcome.kept:
                self.durations.append(time.monotonic() - started)
                self.session.record_step(job.title, True, outcome.sentence, source=job.source, plus=outcome.plus,
                                         minus=outcome.minus, fixed=outcome.fixed)
                self.session.finish_job(job, outcome.sentence, done=True)
                self.session.save_record()
                return True
            rejected = outcome.sentence
        self.durations.append(time.monotonic() - started)
        reason = rejected or "stopped before it could be tried"
        self.session.record_step(job.title, False, reason, source=job.source)
        self.session.finish_job(job, reason, done=False)
        self.session.save_record()
        return False

    async def _change(self, instruction: str, rejected: str, feature: bool, check) -> Outcome:
        """One change: the files it needs, rewritten; kept only if the app still opens cleanly and nothing asked
        for went missing. A refused change leaves the plan and the files on disk exactly as they were."""
        plan_before = list(self.plan)
        outcome = await self._try_change(instruction, rejected, check)
        if not outcome.kept:
            self.plan = plan_before
        return outcome

    async def _try_change(self, instruction: str, rejected: str, check) -> Outcome:
        change, new = await self._choose(instruction)
        files = dict(self.files)
        for spec in new:
            at = len(self.plan) - 1 if self.plan and self.plan[-1]["name"] == "js/main.js" else len(self.plan)
            self.plan.insert(at, spec)
        scratch = self.hidden / "candidate"
        self._lay_out(scratch, files)
        for spec in new:
            problem = await self._checked_write(spec["name"], files, scratch)
            if problem:
                return Outcome(False, problem)
        for name in change:
            code, problem = await self._rewrite(name, files, instruction, rejected)
            if problem:
                return Outcome(False, problem)
            path = scratch / name
            path.write_text(code, encoding="utf-8")
            err = await syntax_error(path)
            if err:
                return Outcome(False, f"`{name}` has a syntax error: {err}")
            files[name] = code
        if files == self.files:
            return Outcome(False, "nothing changed")
        found = await self._try(files, shot=True)
        written = files
        if found.ran and not found.ok:
            files, found = await self._fix(files, found, rounds=2)
            if not found.ok:
                return Outcome(False, f"it fails when opened: {found.summary()}")
        had = {name for name, _ in self.missing()}
        now_missing = {name for name, _ in self.missing(found.inventory)} if found.ran else had
        lost = sorted(now_missing - had)
        if lost:
            return Outcome(False, "it took away what was asked for: " + ", ".join(lost))
        fixed: List[str] = []
        if check is not None:
            refusal, fixed = await check(self.hidden / "candidate" / "index.html")
            if refusal:
                return Outcome(False, refusal)
        if found.ran and files is not written:
            await self._try(files, shot=True)            # the picture of the version that's kept
        gained = sorted(had - now_missing)
        sentence = self._keep(files, found)
        if gained:
            sentence += " · now in it: " + ", ".join(gained)
        return Outcome(True, sentence, fixed=fixed)

    async def fix(self, job, trial: Trial, has_time: Optional[Callable[[], bool]] = None) -> bool:
        """What a tester saw go wrong in use, put right -- checked by using it the same way again."""
        from .builder import remedies_for

        instruction = (trial.account() + "\n\nFix the problems listed, and anything else in that record that is "
                       f"clearly wrong, for this: {self.session.prompt}\nDo not add or remove features.")
        remedy = remedies_for(trial.problems)
        if remedy:
            instruction += "\n\n" + remedy

        async def check(candidate: Path):
            after = await try_out(candidate)
            if not after.ran:
                return None, []
            cured = [s for k, s in trial.problems.items() if k not in after.problems]
            caused = [s for k, s in after.problems.items() if k not in trial.problems]
            if caused:
                return f"it made something new go wrong: {caused[0]}", []
            if trial.problems and not cured:
                return f"it did not fix what the tester saw ({next(iter(trial.problems.values()))})", []
            return None, cured

        return await self.improve(job, instruction=instruction, feature=False, has_time=has_time, check=check)


def _block_closed(text: str) -> bool:
    return text.count("```") >= 2


def _safe(test: Callable[[Dict[str, Any]], bool], inv: Dict[str, Any]) -> bool:
    try:
        return bool(test(inv or {}))
    except Exception:
        return False
