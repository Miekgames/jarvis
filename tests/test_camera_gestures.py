"""3.0, idea 5: camera mode's hand gestures, run with pretend hands (never a camera)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

# A hand: 21 points, 0..1 of the picture (y grows down). Each finger is a straight line from its knuckle; "out"
# fingers run far from the wrist, "curled" ones fold back towards it.
HANDS = r"""
function hand(kind, x0 = 0.5, y0 = 0.6) {
  const p = Array.from({length: 21}, () => ({x: x0, y: y0}));
  p[0] = {x: x0, y: y0 + 0.2};                              // wrist
  const knuckles = {5: -0.06, 9: -0.02, 13: 0.02, 17: 0.06};
  for (const [k, dx] of Object.entries(knuckles)) p[+k] = {x: x0 + dx, y: y0};
  p[9] = {x: x0 - 0.02, y: y0};
  const out = (k) => { const b = p[k]; p[k+1] = {x: b.x, y: b.y - 0.05}; p[k+2] = {x: b.x, y: b.y - 0.09}; p[k+3] = {x: b.x, y: b.y - 0.13}; };
  const curl = (k) => { const b = p[k]; p[k+1] = {x: b.x, y: b.y - 0.04}; p[k+2] = {x: b.x, y: b.y + 0.0}; p[k+3] = {x: b.x, y: b.y + 0.05}; };
  const fingers = {point: [1,0,0,0], open: [1,1,1,1], thumbs: [0,0,0,0], fist: [0,0,0,0], two: [1,1,0,0]}[kind];
  [5, 9, 13, 17].forEach((k, i) => (fingers[i] ? out : curl)(k));
  // The thumb: out to the side for an open hand, up for a thumbs up, tucked in for the rest.
  if (kind === 'open') { p[1] = {x: x0 - 0.1, y: y0 + 0.12}; p[2] = {x: x0 - 0.15, y: y0 + 0.08}; p[3] = {x: x0 - 0.19, y: y0 + 0.04}; p[4] = {x: x0 - 0.23, y: y0}; }
  else if (kind === 'thumbs') { p[1] = {x: x0 - 0.08, y: y0 + 0.05}; p[2] = {x: x0 - 0.1, y: y0 - 0.03}; p[3] = {x: x0 - 0.1, y: y0 - 0.1}; p[4] = {x: x0 - 0.1, y: y0 - 0.17}; }
  else { p[1] = {x: x0 - 0.05, y: y0 + 0.12}; p[2] = {x: x0 - 0.05, y: y0 + 0.06}; p[3] = {x: x0 - 0.04, y: y0 + 0.03}; p[4] = {x: x0 - 0.03, y: y0 + 0.02}; }
  return p;
}
"""


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_a_held_point_a_thumbs_up_and_an_open_hand(tmp_path):
    out = tmp_path / "gestures.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/gestures.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True,
                           shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    script = HANDS + r"""
const m = require(process.argv[1]);
const poses = ['point', 'open', 'thumbs', 'fist', 'two'].map(k => [k, m.poseOf(hand(k))]);
let s = m.GESTURE_START, t = 0;
const fired = [];
function go(h, ms) { t += ms; s = m.gestureStep(s, h, t); if (s.firedNow !== 'none') fired.push([s.firedNow, t]); }
// A point held still: it fires once, after POINT_MS, and not again while it's held.
for (let i = 0; i < 30; i++) go(hand('point'), 100);
const afterPoint = fired.slice();
const aim = m.aimOf(hand('point'));
// A point that wanders never fires.
s = m.GESTURE_START; fired.length = 0;
for (let i = 0; i < 30; i++) go(hand('point', 0.2 + (i % 2) * 0.2), 100);
const wandering = fired.slice();
// A thumbs up straight after a point waits out the cool-down; then fires.
s = m.GESTURE_START; fired.length = 0;
for (let i = 0; i < 12; i++) go(hand('point'), 100);
for (let i = 0; i < 40; i++) go(hand('thumbs'), 100);
const thumbs = fired.map(f => f[0]);
// An open hand, then gone, then open again: fires twice (a new pose each time).
s = m.GESTURE_START; fired.length = 0; t += 10000;
for (let i = 0; i < 12; i++) go(hand('open'), 100);
for (let i = 0; i < 5; i++) go(null, 100);
t += 3000;
for (let i = 0; i < 12; i++) go(hand('open'), 100);
const open = fired.map(f => f[0]);
// No hand, or half a hand: nothing.
const none = [m.poseOf(null), m.poseOf(hand('point').slice(0, 10))];
console.log(JSON.stringify({poses, afterPoint, aim, wandering, thumbs, open, none, held: s.held}));
"""
    ran = subprocess.run(["node", "-e", script, str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout)
    assert dict(seen["poses"]) == {"point": "point", "open": "open", "thumbs": "thumbs", "fist": "none", "two": "none"}
    assert [f[0] for f in seen["afterPoint"]] == ["point"] and seen["afterPoint"][0][1] >= 900
    assert seen["aim"]["y"] < 0.6 - 0.13, "a point is aimed past the fingertip, along the finger"
    assert seen["wandering"] == []
    assert seen["thumbs"] == ["point", "thumbs"]
    assert seen["open"] == ["open", "open"]
    assert seen["none"] == ["none", "none"]


async def test_a_thumbs_up_with_nothing_pointed_at_says_how(monkeypatch):
    # The thumbs up says "look up what I'm pointing at": with nothing tapped, pointed at or talked about, JARVIS
    # says how, rather than the model guessing. A plain "look it up" with nothing pointed out still goes on to the
    # chat (it may be about something said).
    from backend.ai.tools.camera_tools import camera_said
    from backend.services import camera_mode
    from backend.services.camera_mode import CameraMode

    camera = CameraMode.__new__(CameraMode)
    camera.on, camera.pending, camera.talked_about = True, None, ""
    monkeypatch.setattr(camera_mode, "CURRENT", camera)
    assert camera_said("look up what I'm pointing at") == ("camera_learn_more", {"thing": ""})
    assert camera_said("look it up") is None
    said = await CameraMode.learn_more(camera, "")
    assert said["ok"] is False and "Point at it and hold still" in said["message"]
    camera.talked_about = "Keychron K2"
    assert camera_said("Look up what I pointed at.") == ("camera_learn_more", {"thing": "Keychron K2"})
    camera.pending = {"name": "a coffee mug", "at": __import__("time").time()}
    assert camera_said("look up what I'm pointing at") == ("camera_learn_more", {"thing": "a coffee mug"})


# -- 3.0: easier to track (the owner, 2026-12-23: "the hand tracking didnt really detect my hand that well") --------
def _bundle(tmp_path, source):
    out = tmp_path / (Path(source).stem + ".cjs")
    built = subprocess.run(["npx", "esbuild", source, "--bundle", "--format=cjs", "--platform=node", f"--outfile={out}"],
                           cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    return out


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_easier_to_hold_a_missed_look_a_loose_point_two_hands_and_the_3d_hand(tmp_path):
    out = _bundle(tmp_path, "src/lib/gestures.ts")
    script = HANDS + r"""
const m = require(process.argv[1]);
let s = m.GESTURE_START, t = 0;
const fired = [];
function go(h, ms) { t += ms; s = m.gestureStep(s, h, t); if (s.firedNow !== 'none') fired.push(s.firedNow); }
// A held point the tracker misses for a look, then misreads for one, still fires -- once.
for (let i = 0; i < 5; i++) go(hand('point'), 100);
go(null, 100); go(hand('fist'), 100);
for (let i = 0; i < 10; i++) go(hand('point'), 100);
const blip = fired.slice();
// Gone for longer than a blip, it starts its hold again (so 1.5 s of pointing in all doesn't fire).
s = m.GESTURE_START; fired.length = 0; t += 10000;
for (let i = 0; i < 5; i++) go(hand('point'), 100);
for (let i = 0; i < 5; i++) go(null, 100);
for (let i = 0; i < 5; i++) go(hand('point'), 100);
const gone = fired.slice();
const seen = [m.gestureStep(m.GESTURE_START, null, 1).seen, m.gestureStep(m.GESTURE_START, hand('fist'), 1).seen];
// The other three only half curled still make a point.
const loose = hand('point');
for (const k of [9, 13, 17]) { const b = loose[k]; loose[k+1] = {x: b.x, y: b.y - 0.05}; loose[k+2] = {x: b.x, y: b.y - 0.07}; loose[k+3] = {x: b.x, y: b.y - 0.06}; }
// A finger pointed at the camera looks short in the picture; the tracker's 3D hand shows it's out.
const flat = hand('point').map(p => ({...p}));
for (const j of [6, 7, 8]) flat[j] = {...flat[5]};
const world = flat.map(p => ({x: p.x, y: p.y, z: 0}));
world[6] = {...world[5], z: -0.04}; world[7] = {...world[5], z: -0.09}; world[8] = {...world[5], z: -0.15};
console.log(JSON.stringify({blip, gone, seen, loose: m.poseOf(loose), toward: [m.poseOf(flat), m.poseOf(flat, world)],
  pick: [m.pickHand([hand('fist'), hand('point')]), m.pickHand([hand('open', 0.3), hand('point', 0.7)], undefined, 'point'),
         m.pickHand([hand('fist')]), m.pickHand([])]}));
"""
    ran = subprocess.run(["node", "-e", script, str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout)
    assert seen["blip"] == ["point"] and seen["gone"] == []
    assert seen["seen"] == [False, True]
    assert seen["loose"] == "point"
    assert seen["toward"] == ["none", "point"]
    assert seen["pick"] == [1, 1, 0, -1]


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_a_dim_picture_is_brightened_for_the_tracker_only(tmp_path):
    out = _bundle(tmp_path, "src/lib/light.ts")
    ran = subprocess.run(["node", "-e", "const m = require(process.argv[1]); console.log(JSON.stringify("
                          "[150, 80, 79, 60, 20, NaN].map(m.gainFor)))", str(out)], capture_output=True, text=True,
                         timeout=60)
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout) == [1, 1, 1.52, 2, 2.4, 1]
    light = (FRONTEND / "src/lib/light.ts").read_text(encoding="utf-8")
    assert "fetch" not in light and "api" not in light                   # the picture never leaves the screen


def test_the_tracker_is_looser_and_both_screens_use_the_light():
    hands = (FRONTEND / "src/lib/hands.ts").read_text(encoding="utf-8")
    assert "export const FIND = 0.4;" in hands and "minHandDetectionConfidence: FIND" in hands
    assert "numHands: most" in hands
    camera = (FRONTEND / "src/components/CameraMode.tsx").read_text(encoding="utf-8")
    desk = (FRONTEND / "src/components/VirtualDesk.tsx").read_text(encoding="utf-8")
    assert "handTracker(2)" in camera and "pickHand(found.landmarks, found.worldLandmarks, state.pose)" in camera
    assert "hands.detectForVideo(light(video, now), now)" in camera and "hands.detectForVideo(light(video, now), now)" in desk
    assert "I see your hand" in camera
    # The hand's cursor clicks things on this page only, by what's under it: nothing is sent anywhere.
    assert "document.elementFromPoint(at.x, at.y)" in desk and "press(under.el)" in desk
