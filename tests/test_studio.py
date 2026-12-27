"""3.0: the local coder's studio -- big apps as several files, on ORION's tested kits.

The owner: "go ham on the local coder, it should be as good, if not better than claude code" / "like with you i can
literally create a realistic racing simulator i want the local code to be able to do that", with the bar "lights that
actually beam, smoke, fire, water reflections, rocks on the road, lights in windows, and the car actually look like a
car". The model here is scripted; the browser is real (offline), so what's checked is what a person would see.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.autonomy import studio as studio_module
from backend.autonomy.session import AutonomySession, Job
from backend.autonomy.studio import Studio, code_problem, criteria_for, extract_code, kits_for, outline, wants_studio

SETTINGS = SimpleNamespace(OLLAMA_NUM_CTX=16384)
RACING = "make a realistic 3D racing simulator with fire, smoke, rocks, lit windows and water reflections"

PLAN = json.dumps({"title": "Night Racer", "files": [
    {"name": "js/world.js", "does": "the night scene", "defines": "World.build(E) -> road"},
    {"name": "js/player.js", "does": "the player's car and controls", "defines": "Player.create(E)"},
    {"name": "../escape.js", "does": "a bad name", "defines": "nothing"},
    {"name": "js/main.js", "does": "starts it", "defines": "nothing"},
]})
WORLD = """// The night scene: ground, road, a building, fire, smoke and a rock.
const World = {
  build: function (E) {
    Scene3D.build.ground(E, {});
    const road = Scene3D.build.road(E, [[0, 0], [60, 0], [90, 40], [40, 80], [-20, 40]], { width: 12 });
    Scene3D.build.building(E, { x: 20, z: -25, w: 12, d: 10, h: 20, seed: 2 });
    E.emitter({ kind: 'fire', pos: [10, 0.2, 9], rate: 40 });
    E.emitter({ kind: 'smoke', pos: [10, 1.4, 9], rate: 12 });
    Scene3D.build.rock(E, { x: 15, z: 3, size: 0.8, seed: 3 });
    return road;
  }
};
"""
PLAYER = """// The player's car: the kit's car model driven by the kit's physics.
const Player = {
  create: function (E) {
    const body = Scene3D.build.car(E, { color: '#2a6fdb' });
    const phys = Vehicle.create({ x: 5, z: 0, yaw: Math.PI / 2 });
    const keys = {};
    window.addEventListener('keydown', function (e) { keys[e.code] = true; });
    window.addEventListener('keyup', function (e) { keys[e.code] = false; });
    return {
      body: body, phys: phys,
      update: function (dt) {
        phys.update(dt, { throttle: keys.ArrowUp || keys.KeyW ? 1 : 0, brake: keys.ArrowDown ? 1 : 0,
                          steer: (keys.ArrowRight ? 1 : 0) - (keys.ArrowLeft ? 1 : 0) }, 1);
        body.pos = [phys.x, 0, phys.z]; body.rot = [phys.pitch, phys.yaw, phys.roll];
      }
    };
  }
};
"""
MAIN = """// Starts everything.
const E = Scene3D.create(document.getElementById('view'), { time: 'night' });
World.build(E);
const player = Player.create(E);
E.loop(function (dt) {
  player.update(dt);
  Scene3D.chase(E, player.body, {});
  document.getElementById('hud').textContent = Math.round(player.phys.kmh) + ' km/h';
});
"""
CSS = "#hud{position:fixed;top:12px;left:12px;font-size:28px}\n"


def js(code):
    return f"Here it is:\n```javascript\n{code}```"


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []
        self.settings = SETTINGS

    async def ask(self, prompt, system="", purpose="fast", max_tokens=None, use_tools=False, temperature=None,
                  until=None):
        self.prompts.append(prompt)
        return self.replies.pop(0) if self.replies else ""


def _session(tmp_path, prompt=RACING) -> AutonomySession:
    session = AutonomySession(prompt, 60, 60, tmp_path / "work", settings=SETTINGS)
    session.started_at = datetime.now(timezone.utc)
    session.workspace.mkdir(parents=True, exist_ok=True)
    session.mode = "build"
    return session


def _job(session, title="A first working version") -> Job:
    job = Job(title=title)
    session.jobs.append(job)
    return job


needs_browser = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node for the syntax check")


# -- choosing it --------------------------------------------------------------------------------------------------------
def test_big_apps_go_to_the_studio_and_small_ones_dont():
    assert wants_studio("make a realistic 3D racing simulator")
    assert kits_for("make a realistic 3D racing simulator") == ["scene3d", "vehicle"]
    assert kits_for("make a flight simulator") == ["scene3d"]
    for small in ("build me a counter app", "make a car maintenance tracker", "make a simulation of the solar system "
                  "with gravity", "a tool to back up my google drive", "a city weather app", "a realistic budget"):
        assert not wants_studio(small), small
    assert not wants_studio("make a simulation where an ai has to learn to parallel park"), "the learning lab's"


def test_what_the_owner_asked_to_see_becomes_a_checklist():
    asked = ("make a realistic 3D racing simulator where I can see headlights that actually beam, smoke, fire, water "
             "reflections, rocks on the road, lights in the windows of buildings, and the car actually looks like a car")
    assert [name for name, _, _ in criteria_for(asked)] == [
        "lights that beam", "smoke", "fire", "water reflections", "rocks", "lights in windows",
        "a car that looks like a car"]
    assert criteria_for("build me a counter app") == []


# -- reading what the model sends ----------------------------------------------------------------------------------------
def test_a_file_is_taken_from_its_block_and_a_cut_off_one_is_not():
    assert extract_code(js("const a = 1;\n")) == "const a = 1;\n"
    assert extract_code("```javascript\nconst a = 1;\nfunction b() {") is None


@pytest.mark.parametrize("code, said", [
    ("import { x } from './x.js';\n" + "const y = 1;\n" * 5, "import/export"),
    ("function draw() {\n  // ... rest of the drawing code\n}\n" + "const y = 1;\n" * 3, "placeholder"),
    ("const img = 'https://cdn.example.com/three.js';\n" + "const y = 1;\n" * 3, "network"),
])
def test_a_file_that_cant_work_is_refused(code, said):
    assert said in code_problem("js/a.js", code)


def test_a_file_that_comes_back_at_half_its_size_is_refused():
    assert "half its size" in code_problem("js/a.js", "const a = 1;\n" * 10, "const a = 1;\n" * 40)


def test_the_outline_shows_what_a_file_defines():
    text = outline("js/player.js", PLAYER)
    assert "const Player" in text and "create: function (E)" in text


# -- the first version, in a real browser --------------------------------------------------------------------------------
@needs_browser
async def test_the_first_version_is_planned_written_opened_and_checked(tmp_path):
    session = _session(tmp_path)
    studio = Studio(Scripted(PLAN, js(WORLD), js(PLAYER), js(MAIN), f"```css\n{CSS}```"), session)
    assert await studio.first_version(_job(session))

    work = session.workspace
    assert studio.order() == ["js/world.js", "js/player.js", "js/main.js"], "bad names dropped, main.js last"
    assert (work / "lib" / "scene3d.js").exists() and (work / "lib" / "vehicle.js").exists()
    html = (work / "index.html").read_text(encoding="utf-8")
    assert html.index("lib/scene3d.js") < html.index("js/world.js") < html.index("js/main.js")
    assert session.artifact == "index.html" and session.app["tested"]
    scene = session.app["scene"]
    assert scene["cars"] == 1 and scene["beams"] >= 2 and scene["rocks"] == 1 and scene["litWindows"] > 0
    assert scene["particlesByKind"].get("fire") and scene["particlesByKind"].get("smoke")
    # Asked for and not there: worked on next, by name.
    assert session.app["missing"] == ["water reflections"]
    assert session.next_job.title.startswith("Add water reflections") and session.next_job.source == "owner"
    assert (work / "preview.png").exists()
    step = session.steps[-1]
    assert step["kept"] and "in the scene:" in step["detail"] and "1 car" in step["detail"]


@needs_browser
async def test_a_file_that_throws_is_sent_back_with_its_error_and_line(tmp_path):
    broken = MAIN.replace("World.build(E);", "Wrld.build(E);")
    model = Scripted(PLAN, js(WORLD), js(PLAYER), js(broken), f"```css\n{CSS}```", js(MAIN))
    session = _session(tmp_path)
    studio = Studio(model, session)
    assert await studio.first_version(_job(session))
    fix_prompt = model.prompts[-1]
    assert "Wrld is not defined" in fix_prompt and "js/main.js line 2" in fix_prompt and "Wrld.build(E);" in fix_prompt
    assert "World.build(E);" in (session.workspace / "js" / "main.js").read_text(encoding="utf-8")


@needs_browser
async def test_one_that_never_opens_is_not_called_an_app(tmp_path):
    broken = MAIN.replace("World.build(E);", "Wrld.build(E);")
    model = Scripted(PLAN, js(WORLD), js(PLAYER), js(broken), f"```css\n{CSS}```", *[js(broken)] * 6)
    session = _session(tmp_path)
    assert not await Studio(model, session).first_version(_job(session))
    assert not session.artifact
    assert "still fails when opened" in session.steps[-1]["detail"]


async def test_a_plan_that_isnt_one_is_retried_then_refused(tmp_path):
    session = _session(tmp_path)
    model = Scripted("Sure! I'd build a racing game.", "[]", '{"files": [{"name": "game.py"}]}')
    assert not await Studio(model, session).first_version(_job(session))
    assert "no usable plan" in session.steps[-1]["detail"]


# -- changes ----------------------------------------------------------------------------------------------------------------
@needs_browser
async def test_a_change_names_its_files_and_is_kept_when_it_works(tmp_path):
    session = _session(tmp_path)
    with_water = WORLD.replace("    return road;", "    E.water({ x: 30, z: -12, w: 30, d: 10 });\n    return road;")
    model = Scripted(PLAN, js(WORLD), js(PLAYER), js(MAIN), f"```css\n{CSS}```",
                     json.dumps({"change": ["js/world.js"], "new": []}), js(with_water))
    studio = Studio(model, session)
    assert await studio.first_version(_job(session))
    job = session.next_job
    assert await studio.improve(job)
    assert "E.water" in (session.workspace / "js" / "world.js").read_text(encoding="utf-8")
    assert session.app["missing"] == [] and "now in it: water reflections" in session.steps[-1]["detail"]


@needs_browser
async def test_a_change_that_takes_away_what_was_asked_for_is_refused(tmp_path):
    session = _session(tmp_path)
    no_fire = WORLD.replace("    E.emitter({ kind: 'fire', pos: [10, 0.2, 9], rate: 40 });\n", "")
    model = Scripted(PLAN, js(WORLD), js(PLAYER), js(MAIN), f"```css\n{CSS}```",
                     json.dumps({"change": ["js/world.js"]}), js(no_fire), json.dumps({"change": ["js/world.js"]}),
                     js(no_fire))
    studio = Studio(model, session)
    assert await studio.first_version(_job(session))
    assert not await studio.improve(_job(session, "make the road wider"))
    assert "took away what was asked for: fire" in session.steps[-1]["detail"]
    assert "kind: 'fire'" in (session.workspace / "js" / "world.js").read_text(encoding="utf-8"), "on disk: unchanged"


# -- the kits themselves ------------------------------------------------------------------------------------------------------
@needs_browser
def test_the_car_physics_behave_like_a_car(tmp_path):
    import subprocess

    script = tmp_path / "drive.js"
    script.write_text("""
const V = require(process.argv[2]);
const out = {};
let c = V.create(), t = 0;
while (c.kmh < 100 && t < 30) { c.update(1/60, { throttle: 1 }); t += 1/60; }
out.zeroTo100 = t;
for (let k = 0; k < 1800; k++) c.update(1/60, { throttle: 1 });
out.top = c.kmh;
let b = 0; while (c.speed > 0.1 && b < 30) { c.update(1/60, { brake: 1 }); b += 1/60; }
out.stop = b;
function maxG(grip) { const d = V.create(); for (let k = 0; k < 600; k++) d.update(1/60, { throttle: d.kmh < 80 ? 1 : 0.3 }, grip);
  let g = 0; for (let k = 0; k < 240; k++) { d.update(1/60, { throttle: 0.3, steer: 0.5 }, grip); g = Math.max(g, Math.abs(d.lateralG)); } return g; }
out.dry = maxG(1); out.wet = maxG(0.75); out.ice = maxG(0.35);
const r = V.create(); const y = r.yaw; for (let k = 0; k < 300; k++) r.update(1/60, { throttle: 0.5, steer: 1 });
out.rightTurn = r.yaw - y;
console.log(JSON.stringify(out));
""", encoding="utf-8")
    kit = Path(studio_module.KIT_DIR / "vehicle.js")
    got = json.loads(subprocess.run(["node", str(script), str(kit)], capture_output=True, text=True, timeout=60).stdout)
    assert 3 < got["zeroTo100"] < 9 and 180 < got["top"] < 300
    assert got["stop"] < 9, "about 1 g of braking"
    assert 0.8 < got["dry"] < 1.4 and got["ice"] < got["wet"] < got["dry"]
    assert got["rightTurn"] < 0, "steer +1 turns right"


# -- the same bar for Claude Code -------------------------------------------------------------------------------------------
def test_both_coders_get_the_same_3d_brief_and_claude_code_gets_the_kit(tmp_path):
    from backend.autonomy.brief import brief_for
    from backend.autonomy.studio import kits_into

    brief = brief_for(RACING)
    assert brief.kind == "3d" and "lib/scene3d.js and lib/vehicle.js" in brief.approach
    assert any("fire" in item and "water reflections" in item for item in brief.done)
    assert "screenshots" in brief.proof and "say plainly if anything is missing" in brief.proof
    assert brief_for("make a simulation of the solar system with gravity").kind == "simulation"
    assert kits_into(tmp_path, ["scene3d", "vehicle"]) == ["lib/scene3d.js", "lib/vehicle.js"]
    (tmp_path / "lib" / "scene3d.js").write_text("// changed by the coder", encoding="utf-8")
    assert kits_into(tmp_path, ["scene3d"]) == [], "a kit already there is never overwritten"
    assert (tmp_path / "lib" / "scene3d.js").read_text(encoding="utf-8") == "// changed by the coder"


# -- the racing kit: rivals, the race, the city ------------------------------------------------------------------------------
TRACK_JS = """
const V = require(process.argv[2]);
function track(points, width) {          // the same shape as Scene3D.build.road's track: at(s), nearest(p)
  const pts = points.map(q => [q[0], 0, q[1]]), count = pts.length, dist = [0];
  for (let k = 1; k < count; k++) dist.push(dist[k-1] + Math.hypot(pts[k][0]-pts[k-1][0], pts[k][2]-pts[k-1][2]));
  const length = dist[count-1] + Math.hypot(pts[0][0]-pts[count-1][0], pts[0][2]-pts[count-1][2]);
  const norm = a => { const l = Math.hypot(a[0], a[2]) || 1; return [a[0]/l, 0, a[2]/l]; };
  const dirAt = k => norm([pts[(k+1)%count][0]-pts[(k-1+count)%count][0], 0, pts[(k+1)%count][2]-pts[(k-1+count)%count][2]]);
  return { length, width, at(s) { s = ((s % length) + length) % length; let k = 0; while (k < count-1 && dist[k+1] < s) k++;
      const a = pts[k], b = pts[(k+1)%count], seg = (k+1 < count ? dist[k+1] : length) - dist[k] || 1, t = (s-dist[k])/seg;
      const dir = norm([b[0]-a[0], 0, b[2]-a[2]]);
      return { pos: [a[0]+(b[0]-a[0])*t, 0, a[2]+(b[2]-a[2])*t], dir, right: [-dir[2], 0, dir[0]], yaw: Math.atan2(dir[0], dir[2]) }; },
    nearest(p) { let best = 0, bd = Infinity; for (let k = 0; k < count; k++) { const dd = (pts[k][0]-p[0])**2 + (pts[k][2]-p[2])**2; if (dd < bd) { bd = dd; best = k; } }
      const d = dirAt(best), right = [-d[2], 0, d[0]], off = (p[0]-pts[best][0])*right[0] + (p[2]-pts[best][2])*right[2];
      return { s: dist[best], offset: off, pos: pts[best], onRoad: Math.abs(off) <= width/2 }; } };
}
const P = [];                            // 200 m straights, a 30 m bend and an 18 m hairpin
for (let x = 0; x <= 200; x += 2) P.push([x, 0]);
for (let a = -Math.PI/2; a <= Math.PI/2; a += 0.05) P.push([200 + 30*Math.cos(a), 30 + 30*Math.sin(a)]);
for (let x = 200; x >= 0; x -= 2) P.push([x, 60]);
for (let a = Math.PI/2; a <= 3*Math.PI/2; a += 0.08) P.push([18*Math.cos(a), 42 + 18*Math.sin(a)]);
for (let z = 22; z > 0; z -= 2) P.push([0, z]);
const T = track(P, 12);
"""


def _node(tmp_path, body: str) -> dict:
    import subprocess

    script = tmp_path / "race.js"
    script.write_text(TRACK_JS + body, encoding="utf-8")
    run = subprocess.run(["node", str(script), str(studio_module.KIT_DIR / "vehicle.js")], capture_output=True,
                         text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-800:]
    return json.loads(run.stdout)


@needs_browser
def test_rivals_drive_the_track_and_the_race_keeps_count(tmp_path):
    got = _node(tmp_path, """
const cars = [0.6, 0.85, 1.0].map((skill, i) => { const g = T.at(T.length - 6 - i * 8), lane = (i % 2) * 3 - 1.5;
  const c = V.create({ x: g.pos[0] + g.right[0] * lane, z: g.pos[2] + g.right[2] * lane, yaw: g.yaw });
  return { car: c, ai: V.driver(c, T, { skill, lane: (i % 2) * 2 - 1 }), name: 'Rival ' + i }; });
const race = V.race(T, cars.map(c => ({ car: c.car, name: c.name })), { laps: 3 });
let off = 0, frames = 0;
for (let t = 0; t < 2 && !race.finished; t += 1/60) race.update(1/60);          // not started: nothing counts
const before = race.time;
race.start();
for (let t = 0; t < 400 && !race.finished; t += 1/60) {
  cars.forEach(c => { const n = T.nearest([c.car.x, 0, c.car.z]); c.car.update(1/60, c.ai.controls(), n.onRoad ? 1 : 0.55);
                      frames++; if (!n.onRoad) off++; });
  V.collide(cars.map(c => c.car));
  race.update(1/60);
}
const st = race.standings();
console.log(JSON.stringify({ before, finished: race.finished, time: race.time, off: off / frames,
  laps: st.map(e => e.lapTimes.length), positions: st.map(e => e.position), done: st.map(e => e.done),
  order: st.map(e => e.finishTime) }));
""")
    assert got["before"] == 0, "the clock waits for the start"
    assert got["finished"] and got["time"] < 300, "three AI cars finish three laps"
    assert got["off"] < 0.05, "and stay on the road"
    assert got["laps"] == [3, 3, 3] and got["positions"] == [1, 2, 3] and all(got["done"])
    assert got["order"] == sorted(got["order"]), "standings are in finishing order"


@needs_browser
def test_braking_into_a_bend_slows_the_car_instead_of_spinning_it(tmp_path):
    got = _node(tmp_path, """
const c = V.create({ yaw: 0 }); c.vz = 22; c.speed = 22;
for (let t = 0; t < 1.0; t += 1/60) c.update(1/60, { brake: 0.8, steer: 0.4 }, 1);
console.log(JSON.stringify({ speed: c.speed, yaw: c.yaw }));
""")
    assert 5 < got["speed"] < 17, "still facing the way it's going, slowed by about 1 g of braking"
    assert -1.4 < got["yaw"] < 0, "turned right, without spinning round"


@needs_browser
async def test_the_worked_example_the_model_is_shown_really_runs(tmp_path):
    """The example in every prompt is the pattern the model copies: it must open cleanly and show the owner's whole
    list -- built from the circuit and the city in a few lines."""
    folder = tmp_path / "example"
    (folder / "lib").mkdir(parents=True)
    for name in ("scene3d.js", "vehicle.js"):
        shutil.copy2(studio_module.KIT_DIR / name, folder / "lib" / name)
    (folder / "main.js").write_text(studio_module.EXAMPLE, encoding="utf-8")
    (folder / "style.css").write_text(studio_module.BASE_CSS, encoding="utf-8")
    (folder / "index.html").write_text(studio_module.INDEX.format(title="Example", scripts="\n".join(
        f'<script src="{src}"></script>' for src in ("lib/scene3d.js", "lib/vehicle.js", "main.js"))), encoding="utf-8")
    found = await studio_module.look(folder)
    assert found.ran and found.ok, found.summary()
    inv = found.inventory
    assert all(_check(inv) for _, _, _check, _ in studio_module.CRITERIA), inv
    assert inv["cars"] == 2 and inv["buildings"] > 20 and inv["roads"] == 1


def test_the_file_that_uses_a_name_it_never_made_is_the_one_fixed():
    """Run 2: "clock is not defined" in js/scene.js, logged by the kit (so pinned on lib/scene3d.js), sent
    js/main.js -- which makes its own clock -- to be fixed for twenty minutes."""
    from backend.autonomy.studio import Studio, _where

    studio = Studio.__new__(Studio)
    studio.order = lambda: ["js/scene.js", "js/cars.js", "js/main.js"]
    files = {"js/scene.js": "function updateCars(){ clock.getDelta(); }", "js/cars.js": "export const x = 1;",
             "js/main.js": "const clock = new Clock();\nupdateCars();\nclock.tick();"}
    error = {"message": "ReferenceError: clock is not defined", "file": "lib/scene3d.js", "line": 794}
    assert studio._blame(error, files) == "js/scene.js"
    logged = ("ReferenceError: clock is not defined at updateCars (file:///M:/x/app/.orion/candidate/js/scene.js:81:5)"
              " at file:///M:/x/app/.orion/candidate/lib/scene3d.js:788:37")
    assert _where(logged) == ("js/scene.js", 81)


def test_the_coder_is_told_which_elements_its_scripts_look_for_that_the_page_lacks():
    """Run 3: hud.js wrote into #speed, #gear... on a page with only #view, #hud and #menu; its "fixes" were whole
    HTML pages in a .js file, turned down without a word, and the first version was dropped."""
    from backend.autonomy.studio import code_problem, missing_elements, page_note

    files = {"js/hud.js": "const s = document.getElementById('speed'); const h = document.getElementById('hud');\n"
                          "const g = document.querySelector('#gear');",
             "js/menu.js": "const b = document.createElement('div'); b.id = 'start'; document.getElementById('start');",
             "lib/scene3d.js": "document.getElementById('kitthing');"}
    assert missing_elements(files) == {"js/hud.js": ["gear", "speed"]}
    note = page_note(files, "js/hud.js")
    assert "#gear, #speed" in note and "createElement" in note
    assert page_note(files, "js/menu.js") == ""
    assert "HTML page" in code_problem("js/hud.js", "<!DOCTYPE html>\n<html><body><div id='speed'></div></body></html>")
    assert code_problem("index.html", "<!DOCTYPE html>\n<html><body><div id='speed'></div></body></html>") is None


def test_a_name_used_before_the_file_that_makes_it_has_loaded_is_explained():
    """Run 4: scene.js called initSounds() as it loaded; sounds.js, which makes it, loads later. Three rounds of
    "fixing js/scene.js" never knew that."""
    from backend.autonomy.studio import name_note

    order = ["js/scene.js", "js/sounds.js", "js/main.js"]
    files = {"js/scene.js": "initSounds();", "js/sounds.js": "function initSounds() {}\nwindow.initSounds = initSounds;",
             "js/main.js": "initSounds();"}
    note = name_note("ReferenceError: initSounds is not defined", "js/scene.js", files, order)
    assert "js/sounds.js" in note and "loads after" in note
    assert name_note("initSounds is not defined", "js/main.js", files, order) == ""
    lonely = name_note("ReferenceError: clock is not defined", "js/scene.js", files, order)
    assert "No file defines `clock`" in lonely
    assert name_note("TypeError: x.y is not a function", "js/scene.js", files, order) == ""
