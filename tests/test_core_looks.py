"""v3 ideas 57, 59 and 60: the brain view, the speaking face and the hologram home look.
What lights the brain view is real (the orchestrator's "brain.recalled", never what was recalled); the face's mouth
follows JARVIS's own voice level; the hologram look is a setting the owner picks. Run in node where it's drawn."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
    reason="needs node and an installed frontend (npm install --prefix frontend)")


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _bundle(tmp_path: Path, module: str) -> Path:
    out = tmp_path / f"{module}.cjs"
    built = subprocess.run(["npx", "esbuild", f"src/lib/{module}.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True, timeout=120, shell=True)
    assert built.returncode == 0, built.stderr
    return out


def _node(script: str, module: Path) -> dict:
    ran = subprocess.run(["node", "-e", script, str(module)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


class _Store:
    def __init__(self):
        self.kept = {}

    async def set(self, name, value, actor=""):
        self.kept[name] = value


def _registry(store=None):
    from backend.ai.tools import brain_view_tools, face_tools, home_look_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(settings_store=store))
    for module in (brain_view_tools, face_tools, home_look_tools):
        module.register(registry)
    return registry


# -- 57 the brain view -------------------------------------------------------------------------------------------

def test_the_brain_view_phrases_leave_the_second_brain_alone():
    from backend.ai.tools.brain_view_tools import brain_view_said

    for said in ("brain view", "Jarvis, show me your brain map", "open the brain view please",
                 "show me what your brain is doing"):
        assert brain_view_said(said) == ("brain_view", {"open": True}), said
    assert brain_view_said("hide the brain view") == ("brain_view", {"open": False})
    for said in ("show me your brain", "brain dump: buy milk", "what's in my second brain"):
        assert brain_view_said(said) is None, said           # those are the second brain's (the owner's notes)


def test_the_brain_view_opens_by_the_bus(monkeypatch):
    from backend.core import events

    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    registry = _registry()
    assert _run(registry.get("brain_view").handler(registry.context, open=True)).ok
    assert published == [("brainview.open", {"open": True})]


def test_remembering_is_lit_by_what_really_happened_and_says_only_where_from():
    text = (ROOT / "backend/ai/orchestrator.py").read_text(encoding="utf-8")
    assert 'bus.publish("brain.recalled", {"from": remembered}, source="memory")' in text
    for where in ('["memories"] if memory_block', 'remembered.append("documents")', 'remembered.append("notes")',
                  'remembered.append("earlier talks")'):
        assert where in text, where
    hushed = text.index("if show_mode.hushed(self.settings_store):")
    assert hushed < text.index('remembered: List[str] = ["memories"]')       # show mode returns before any of it
    screen = (ROOT / "frontend/src/components/BrainView.tsx").read_text(encoding="utf-8")
    assert "state === 'thinking'" in screen and "state === 'speaking'" in screen and "camera || desk" in screen
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'brain.recalled':" in store and "case 'brainview.open':" in store


# -- 59 the speaking face ----------------------------------------------------------------------------------------

def test_the_face_phrases_and_setting():
    from backend.ai.tools.face_tools import face_said

    wanted = {"show your face": "on", "Jarvis, show me your face": "on", "turn on the speaking face": "on",
              "show your face when you talk": "talking", "use your face only while you're speaking": "talking",
              "hide your face": "off", "bring back the hexagon": "off"}
    for said, mode in wanted.items():
        assert face_said(said) == ("speaking_face", {"mode": mode}), said
    for said in ("show me my face", "face the facts", "what's on my face"):
        assert face_said(said) is None, said
    store = _Store()
    registry = _registry(store)
    assert _run(registry.get("speaking_face").handler(registry.context, mode="talking")).ok
    assert store.kept == {"speaking_face": "talking"}
    assert not _run(registry.get("speaking_face").handler(registry.context, mode="sideways")).ok


@needs_node
def test_the_mouth_opens_with_the_voice_and_the_eyes_blink(tmp_path):
    module = _bundle(tmp_path, "face")
    got = _node("""
const f = require(process.argv[1]);
const lowLip = (open) => { const s = f.faceShape(open, 1, [0, 0], 0); return Math.max(...s.pts.slice(0, s.bright).map((p) => p[1])); };
const eyeSpan = (eye) => { const s = f.faceShape(0, eye, [0, 0], 0); const ys = s.pts.slice(18, 34).map((p) => p[1]); return Math.max(...ys) - Math.min(...ys); };
let open = 0; const rising = []; for (let i = 0; i < 6; i++) { open = f.mouthFollow(open, 0.9); rising.push(open); }
let closing = open; for (let i = 0; i < 12; i++) closing = f.mouthFollow(closing, 0);
console.log(JSON.stringify({
  shut: lowLip(0), wide: lowLip(1), open: eyeSpan(1), blink: eyeSpan(0.1), rising, closing,
  capped: f.mouthFollow(0, 5),
  shown: [f.faceShown('on', 'idle'), f.faceShown('talking', 'idle'), f.faceShown('talking', 'speaking'),
          f.faceShown('on', 'sleep'), f.faceShown('off', 'speaking'), f.faceShown(undefined, 'speaking')],
}));
""", module)
    assert got["wide"] > got["shut"] + 0.15                      # a loud syllable drops the lower lip
    assert got["blink"] < got["open"] * 0.2                      # a blink nearly shuts the eyes
    assert all(b > a for a, b in zip(got["rising"], got["rising"][1:])) and got["rising"][-1] < 0.9 + 1e-9
    assert got["closing"] < 0.05 and got["capped"] <= 0.55 + 1e-9
    assert got["shown"] == [True, False, True, False, False, False]


def test_the_face_reads_the_real_voice_level():
    face = (ROOT / "frontend/src/components/SpeakingFace.tsx").read_text(encoding="utf-8")
    assert "mouthFollow(open, speaking ? s.amplitude : 0)" in face
    commands = (ROOT / "frontend/src/components/CommandBar.tsx").read_text(encoding="utf-8")
    assert "voice.setAmplitudeCallback((level) => setAmplitude(level))" in commands     # the real audio level
    core = (ROOT / "frontend/src/components/HudCore.tsx").read_text(encoding="utf-8")
    assert "<SpeakingFace shown={faceShown(faceMode, state)} />" in core


# -- 60 the hologram home look -----------------------------------------------------------------------------------

def test_the_hologram_phrases_and_setting():
    from backend.ai.tools.home_look_tools import look_said

    for said in ("switch to the hologram home screen", "Jarvis, use the hologram look", "home screen hologram",
                 "show me the hologram"):
        assert look_said(said) == ("home_look", {"look": "hologram"}), said
    for said in ("back to the rings", "go back to the normal home screen", "turn off the hologram"):
        assert look_said(said) == ("home_look", {"look": "rings"}), said
    for said in ("show me a hologram of a cat", "what's a hologram"):
        assert look_said(said) is None, said
    store = _Store()
    registry = _registry(store)
    assert _run(registry.get("home_look").handler(registry.context, look="hologram")).ok
    assert store.kept == {"home_look": "hologram"}


@needs_node
def test_the_sphere_is_a_ball_that_turns_faster_while_thinking(tmp_path):
    module = _bundle(tmp_path, "holo")
    got = _node("""
const h = require(process.argv[1]);
const dots = h.spherePoints(380);
const radii = dots.map(([x, y, z]) => Math.hypot(x, y, z));
const turned = h.turn(dots, 1.2, 0.38);
console.log(JSON.stringify({
  n: dots.length, rmin: Math.min(...radii), rmax: Math.max(...radii),
  xs: [Math.min(...turned.map((d) => d.x)), Math.max(...turned.map((d) => d.x))],
  depth: [Math.min(...turned.map((d) => d.depth)), Math.max(...turned.map((d) => d.depth))],
  north: dots.filter(([, y]) => y > 0).length,
  speeds: ['idle', 'thinking', 'working', 'speaking', 'sleep'].map(h.spinSpeed),
  looks: [h.homeLook('hologram'), h.homeLook('rings'), h.homeLook(undefined), h.homeLook('sparkles')],
}));
""", module)
    assert got["n"] == 380 and got["rmin"] > 0.999 and got["rmax"] < 1.001
    assert abs(got["north"] - 190) <= 1                           # spread evenly, top and bottom
    assert got["xs"][0] < -0.95 and got["xs"][1] > 0.95 and got["depth"][0] < 0.05 and got["depth"][1] > 0.95
    idle, thinking, working, speaking, sleep = got["speeds"]
    assert thinking > speaking > idle > sleep == 0 and working == thinking
    assert got["looks"] == ["hologram", "rings", "rings", "rings"]


def test_no_tiles_under_the_sphere_and_it_sits_in_the_middle():
    """The owner's choice (2026-12-23): no time and weather boxes under the ball, and the ball in the middle of the
    background's circles, just inside the second one."""
    sphere = (ROOT / "frontend/src/components/HoloSphere.tsx").read_text(encoding="utf-8")
    assert "core__tile" not in sphere and "/widgets/weather" not in sphere
    assert "cx = size / 2, cy = size / 2" in sphere and "ballRadius(swirl[0], swirl[1], w)" in sphere
    core = (ROOT / "frontend/src/components/HudCore.tsx").read_text(encoding="utf-8")
    assert "<HoloSphere />" in core
    css = (ROOT / "frontend/src/styles/global.css").read_text(encoding="utf-8")
    assert "core__tile" not in css
    # The rings from the opening stay on every look, the hologram's too: no look hides them.
    import re
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if not re.search(r"opacity:\s*0\s*(;|$)", body.strip()):
            continue
        for selector in selectors.split(","):
            hides_a_ring = re.search(r"\.core__layer--(dial|thick|thin)\s*$", selector.strip())
            assert not ("core--" in selector and hides_a_ring), selector.strip()
    # The rings the ball is measured against are the swirl's own: same sizes, same scale.
    shaders = (ROOT / "frontend/src/gl/shaders.ts").read_text(encoding="utf-8")
    field = (ROOT / "frontend/src/gl/ParticleField.ts").read_text(encoding="utf-8")
    assert "float baseRadius = 0.10 + ring * 0.052;" in shaders and "gl.uniform1f(u('uScale'), 1.42);" in field


@needs_node
def test_the_ball_fits_just_inside_the_second_ring(tmp_path):
    module = _bundle(tmp_path, "holo")
    got = _node("""
const h = require(process.argv[1]);
console.log(JSON.stringify({
  rings: [0, 1, 2].map((n) => h.swirlRing(n, 1641, 1355)),
  ball: h.ballRadius(1641, 1355, 520),
  phone: [h.swirlRing(1, 390, 844), h.ballRadius(390, 844, 203)],
  small: [h.swirlRing(1, 1280, 650), h.ballRadius(1280, 650, 338)],
  none: h.ballRadius(0, 0, 520),
}));
""", module)
    first, second, third = got["rings"]
    assert round(second) == 146 and first < got["ball"] < second, "between the first circle and the second"
    assert got["ball"] > second * 0.85
    for ring, ball in (got["phone"], got["small"]):
        assert ring * 0.85 < ball < ring
    assert got["none"] == 130
    assert got["ball"] < 520 * 110 / 400, "inside the core's thin ring, so the rings stay round it"


def test_everyday_words_reach_them_without_the_model():
    from backend.ai.tools.assist_phrases import assist_said

    assert _run(assist_said("brain view", None)) == ("brain_view", {"open": True})
    assert _run(assist_said("show your face", None)) == ("speaking_face", {"mode": "on"})
    assert _run(assist_said("switch to the hologram home screen", None)) == ("home_look", {"look": "hologram"})
