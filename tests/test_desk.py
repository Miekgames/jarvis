"""3.0 the virtual desk: the camera watches for a closed hand, a circle menu of the owner's choices opens round the hand,
and moving onto one picks it. The tracking is on the PC's screen; JARVIS keeps the menu and the on/off."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools import desk_tools
from backend.ai.tools.desk_tools import desk_said
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.services import desk as desk_rules
from backend.services.desk import Desk

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"


class Store:
    def __init__(self):
        self.values = {}

    def get_cached(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value, actor=""):
        self.values[key] = json.loads(json.dumps(value))


class Audit:
    def __init__(self):
        self.rows = []

    async def record(self, event, subject="", detail=None, result="ok", **_):
        self.rows.append((event, subject, detail or {}))


class Permissions:
    def __init__(self, camera=True):
        self.camera = camera

    def allowed(self, key):
        return self.camera if key == "camera.view" else True

    def require(self, key):
        from backend.core.permissions import PermissionDenied

        if not self.allowed(key):
            raise PermissionDenied(key)


@pytest.fixture
def sent(monkeypatch):
    events = []
    monkeypatch.setattr(desk_rules.bus, "publish",
                        lambda name, data, **_: events.append((name, data)) if name.startswith("desk.") else None)
    return events


def world(screens=1, camera=True):
    services = {"settings_store": Store(), "audit": Audit(), "permissions": Permissions(camera),
                "hub": SimpleNamespace(client_count=screens)}
    services["desk"] = Desk(services)
    registry = ToolRegistry(ToolContext(**services))
    desk_tools.register(registry)
    return services, registry


# -- the words --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, wanted", [
    ("turn on the virtual desk", ("desk_mode", {"on": True})),
    ("Jarvis, start hand tracking please", ("desk_mode", {"on": True})),
    ("watch my hands", ("desk_mode", {"on": True})),
    ("desk mode on", ("desk_mode", {"on": True})),
    ("stop watching my hands.", ("desk_mode", {"on": False})),
    ("turn off the virtual desk", ("desk_mode", {"on": False})),
    ("what's on my desk menu?", ("desk_menu", {})),
    ("show me my desk menu", ("desk_menu", {})),
    ("add play my study playlist to my desk menu", ("desk_menu_add", {"say": "play my study playlist"})),
    ("put “what's the weather” on my desk menu as Weather", ("desk_menu_add", {"say": "what's the weather",
                                                                              "label": "Weather"})),
    ("take weather off my desk menu", ("desk_menu_remove", {"label": "weather"})),
    ("put back my desk menu", ("desk_menu_reset", {})),
])
def test_the_words(said, wanted):
    assert desk_said(said) == wanted


@pytest.mark.parametrize("said", ["what's on my desk", "turn on the desk lamp", "activate camera mode",
                                  "clean my desk", "what's on my desktop", "open the desk drawer"])
def test_other_words_arent_the_desk(said):
    assert desk_said(said) is None


async def test_they_reach_it_before_the_rest():
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said("turn on the virtual desk", None) == ("desk_mode", {"on": True})
    assert await assist_said("stop watching my hands", None) == ("desk_mode", {"on": False})
    assert (await assist_said("activate camera mode", None))[0] == "camera_mode"      # camera mode is still there


# -- the menu ---------------------------------------------------------------------------------------------------
async def test_the_usual_menu_and_changing_it(sent):
    services, _ = world()
    desk = services["desk"]
    assert desk.menu() == desk_rules.DEFAULT_MENU and desk.menu() is not desk_rules.DEFAULT_MENU
    assert [item["label"] for item in desk.menu()] == ["Time", "Today", "My plate", "Clear", "Look", "Music"]
    added = await desk.add("play my study playlist", "Study")
    assert added["item"] == {"label": "Study", "say": "play my study playlist"} and len(added["menu"]) == 7
    assert sent[-1] == ("desk.menu", {"menu": added["menu"]})
    assert services["audit"].rows[-1][0] == "desk.menu" and "Study" in services["audit"].rows[-1][2]["labels"]
    with pytest.raises(ValueError, match="two “study” choices"):
        await desk.add("something else", "study")
    labelled = await desk.add("what's the date")
    assert labelled["item"]["label"] == "What's the date"
    removed = await desk.remove("my plate")
    assert removed["item"]["label"] == "My plate" and "My plate" not in [i["label"] for i in desk.menu()]
    assert (await desk.remove("what time is it"))["item"]["label"] == "Time"          # by its words too
    with pytest.raises(ValueError, match="isn't on the desk menu"):
        await desk.remove("kazoo")
    assert await desk.reset() == desk_rules.DEFAULT_MENU


async def test_a_full_menu_and_the_last_choice(sent):
    services, _ = world()
    desk = services["desk"]
    await desk.set_menu([{"label": f"N{i}", "say": f"say {i}"} for i in range(desk_rules.MAX_ITEMS)])
    with pytest.raises(ValueError, match="full"):
        await desk.add("one more")
    await desk.set_menu([{"label": "Only", "say": "what time is it"}])
    with pytest.raises(ValueError, match="needs at least one"):
        await desk.remove("only")


@pytest.mark.parametrize("menu, problem", [
    ([], "at least one"),
    ("time", "a list"),
    ([{"label": f"N{i}", "say": f"say {i}"} for i in range(9)], "up to 8"),
    ([{"label": "Empty", "say": " "}], "needs the words"),
    ([{"label": "x" * 25, "say": "what time is it"}], "long label"),
    ([{"label": "Long", "say": "x" * 121}], "says too much"),
    ([{"label": "A", "say": "one"}, {"label": "a", "say": "two"}], "two “a” choices"),
    (["what time is it"], "a label and the words"),
])
def test_a_bad_menu_says_why(menu, problem):
    with pytest.raises(ValueError, match=problem):
        desk_rules.checked(menu)


def test_a_saved_menu_is_tidied_and_a_broken_one_ignored():
    assert desk_rules.checked([{"label": "  Study ", "say": " play  my study\nplaylist "}]) == \
        [{"label": "Study", "say": "play my study playlist"}]
    assert desk_rules.label_for("what's on my calendar for the rest of the week") == "What's on my calendar"
    services, _ = world()
    services["settings_store"].values["desk"] = {"menu": [{"label": "", "say": ""}]}
    assert services["desk"].menu() == desk_rules.DEFAULT_MENU


# -- on and off -------------------------------------------------------------------------------------------------
async def test_on_and_off_tell_the_screens_and_are_written_down(sent):
    services, _ = world()
    on = await services["desk"].turn(True, via="screen")
    assert on["ok"] and on["on"] and "close your hand" in on["message"]
    off = await services["desk"].turn(False, via="said")
    assert off["ok"] and off["message"] == "The virtual desk is off, and the camera's let go."
    assert sent == [("desk.mode", {"on": True}), ("desk.mode", {"on": False})]
    assert [(e, d) for e, _s, d in services["audit"].rows] == [("desk.on", {"via": "screen"}), ("desk.off", {"via": "said"})]


async def test_the_camera_permission_covers_it(sent):
    services, _ = world(camera=False)
    refused = await services["desk"].turn(True)
    assert not refused["ok"] and "“Camera mode” is off in Permissions" in refused["message"] and sent == []
    assert (await services["desk"].turn(False))["ok"]                              # off always works
    from backend.core.permissions import REGISTRY

    camera = next(p for p in REGISTRY if p.key == "camera.view")
    assert "virtual desk" in camera.description


async def test_the_commands(sent):
    _, registry = world()
    on = await registry.dispatch("desk_mode", {"on": True})
    assert on.ok and on.message.startswith("The virtual desk is on: close your hand to open your menu")
    assert registry.get("desk_mode").permission == "camera.view"
    listed = await registry.dispatch("desk_menu", {})
    assert listed.ok and listed.message.startswith("Your desk menu: **Time** (“what time is it”); **Today**")
    added = await registry.dispatch("desk_menu_add", {"say": "play my study playlist", "label": "Study"})
    assert added.ok and added.message == "Added **Study** to your desk menu: picking it says “play my study playlist”."
    removed = await registry.dispatch("desk_menu_remove", {"label": "study"})
    assert removed.ok and removed.message == "Took **Study** off your desk menu."
    missing = await registry.dispatch("desk_menu_remove", {"label": "kazoo"})
    assert not missing.ok and "isn't on the desk menu" in missing.message
    reset = await registry.dispatch("desk_menu_reset", {})
    assert reset.ok and "the usual choices again" in reset.message


async def test_it_needs_the_screen_on_the_pc(sent):
    _, registry = world(screens=0)
    refused = await registry.dispatch("desk_mode", {"on": True})
    assert not refused.ok and "needs the JARVIS screen open on the PC" in refused.message and sent == []
    assert (await registry.dispatch("desk_mode", {"on": False})).ok


async def test_the_usual_choices_need_no_model():
    """Each usual choice is answered by JARVIS itself, so the desk works with the model busy or off."""
    from backend.ai.orchestrator import _TIME_NOW
    from backend.ai.tools.assist_phrases import assist_said

    wanted = {"what time is it": None, "what's on my calendar today": "calendar_view", "what's on my plate": "open_loops",
              "clear the view": "screen_view", "activate camera mode": "camera_mode",
              "music controls": "the screen"}           # 3.0: the screen's own music player, no words sent
    assert [item["say"] for item in desk_rules.DEFAULT_MENU] == list(wanted)
    assert _TIME_NOW.fullmatch("what time is it")                         # answered as small talk, from the clock
    for say, tool in wanted.items():
        if tool and tool != "the screen":
            assert (await assist_said(say, None))[0] == tool, say


# -- the screen: the closed hand, the ring, and keeping the camera on the PC ---------------------------------------
@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_a_closed_hand_opens_the_ring_and_resting_on_a_choice_picks_it(tmp_path):
    out = tmp_path / "desk.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/desk.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True,
                           shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    script = r"""
const m = require(process.argv[1]);
// A hand in the camera's picture: the wrist below the knuckles, each finger straight up from its knuckle or curled
// back down towards the wrist. `fingers` says which are out, index..little.
function hand(x, y, fingers) {
  const p = Array.from({length: 21}, () => ({x, y}));
  p[0] = {x, y: y + 0.2};
  [[5, -0.06], [9, -0.02], [13, 0.02], [17, 0.06]].forEach(([k, dx], i) => {
    const fx = x + dx;
    p[k] = {x: fx, y};
    if (fingers[i]) { p[k+1] = {x: fx, y: y - 0.05}; p[k+2] = {x: fx, y: y - 0.09}; p[k+3] = {x: fx, y: y - 0.13}; }
    else { p[k+1] = {x: fx, y: y - 0.04}; p[k+2] = {x: fx, y}; p[k+3] = {x: fx, y: y + 0.05}; }
  });
  return p;
}
const OPEN = [1, 1, 1, 1], FIST = [0, 0, 0, 0], POINT = [1, 0, 0, 0];
const W = 1000, H = 800, n = 4, radius = 120;
let s = m.START, t = 0;
const log = [];
function go(h, ms) { t += ms; s = m.step(s, {hand: h, now: t, w: W, h: H, n, radius}); log.push([s.phase, s.hover, s.picked]); }
go(hand(0.5, 0.5, OPEN), 66);                    // an open hand: nothing
go(hand(0.5, 0.5, POINT), 66);                   // nor a pointing one
const pointing = s.phase;
go(hand(0.5, 0.5, FIST), 66);                    // a closed hand
go(hand(0.5, 0.5, FIST), 66);
go(hand(0.5, 0.5, FIST), 66);
const early = s.phase;
go(hand(0.5, 0.5, FIST), 66);                    // held long enough: the ring opens
const center = s.center;
// Choice 1 is to the right on the screen; the picture is a mirror, so the hand moves to the camera's left.
const dx = 130 / W * (1 - 2 * m.MARGIN);
for (let i = 0; i < 9; i++) go(hand(0.5 - dx, 0.5, OPEN), 66);
const picked = log.filter(l => l[2] >= 0).map(l => l[2]);
const after = s.phase;
for (let i = 0; i < 12; i++) go(hand(0.5 - dx, 0.5, OPEN), 66);  // the hand opens: back to waiting
// The hand goes away with the ring open: it closes.
go(hand(0.5, 0.5, FIST), 66); go(hand(0.5, 0.5, FIST), 200);
const opened = s.phase;
go(null, 300); const stillOpen = s.phase; go(null, 1300); const lost = s.phase;
// Moving far off closes it too.
go(hand(0.5, 0.5, FIST), 66); go(hand(0.5, 0.5, FIST), 200); go(hand(0.05, 0.05, FIST), 66); const far = s.phase;
// Fingers pointed straight at the camera look short in the picture (a closed hand, read flat), but the tracker's
// 3D hand shows them out: not closed.
const flat = hand(0.5, 0.5, OPEN).map(p => ({...p}));
for (const k of [5, 9, 13, 17]) for (const j of [1, 2, 3]) flat[k + j] = {...flat[k]};
const deep = flat.map(p => ({x: p.x, y: p.y, z: 0}));
for (const k of [5, 9, 13, 17]) { deep[k+1] = {...deep[k], z: -0.04}; deep[k+2] = {...deep[k], z: -0.09}; deep[k+3] = {...deep[k], z: -0.15}; }
const flatClosed = [m.gripOf(flat).open < m.CLOSE_ON, m.gripOf(flat, deep).open < m.CLOSE_ON];
// The hand is a cursor too: closed over a button (the screen names it), held for PRESS_MS, it clicks it, once.
s = m.START; t += 5000;
const clicks = [];
function over(h, ms, target) { t += ms; s = m.step(s, {hand: h, now: t, w: W, h: H, n, radius, target}); if (s.click) clicks.push(s.click); }
over(hand(0.5, 0.5, OPEN), 66, 'camera');
over(hand(0.5, 0.5, FIST), 66, 'camera');
const pressing = s.phase;
for (let i = 0; i < 8; i++) over(hand(0.5, 0.5, FIST), 66, 'camera');
const clicked = clicks.slice(), afterClick = s.phase;
for (let i = 0; i < 12; i++) over(hand(0.5, 0.5, OPEN), 66, 'camera');
// Moving off it before then lets it go; and a hand dragged onto a button already closed clicks nothing.
over(hand(0.5, 0.5, FIST), 66, 'camera'); over(hand(0.5, 0.5, FIST), 66, null);
for (let i = 0; i < 8; i++) over(hand(0.5, 0.5, FIST), 66, 'widgets');
const dragged = clicks.length, draggedPhase = s.phase;
const cur = m.cursorOf(hand(0.5, 0.5, OPEN), W, H);
console.log(JSON.stringify({pressing, clicked, afterClick, dragged, draggedPhase, cur, pointing, flatClosed, early, center, picked, after, rest: s.phase, opened, stillOpen, lost, far,
  layout: m.layout(4, 100), at: [m.itemAt({x:0,y:0},{x:0,y:-100},4,100), m.itemAt({x:0,y:0},{x:100,y:0},4,100),
  m.itemAt({x:0,y:0},{x:0,y:100},4,100), m.itemAt({x:0,y:0},{x:-100,y:0},4,100), m.itemAt({x:0,y:0},{x:10,y:0},4,100),
  m.itemAt({x:0,y:0},{x:300,y:0},4,100)], edge: m.placed({x: 5, y: 790}, W, H, radius)}));
"""
    ran = subprocess.run(["node", "-e", script, str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout)
    assert seen["pointing"] == "idle" and seen["flatClosed"] == [True, False]
    assert seen["early"] == "closing" and seen["center"]["x"] == 500
    assert seen["picked"] == [1] and seen["after"] == "cooling" and seen["rest"] == "idle"
    assert seen["opened"] == "open" and seen["stillOpen"] == "open" and seen["lost"] == "idle"
    assert seen["far"] == "idle"
    assert seen["pressing"] == "pressing" and seen["clicked"] == ["camera"] and seen["afterClick"] == "cooling"
    assert seen["dragged"] == 1 and seen["draggedPhase"] == "idle" and seen["cur"]["x"] == 500
    assert seen["layout"] == [{"x": 0, "y": -100}, {"x": 100, "y": 0}, {"x": 0, "y": 100}, {"x": -100, "y": 0}]
    assert seen["at"] == [0, 1, 2, 3, -1, -1]
    assert seen["edge"] == {"x": 168, "y": 632}


def test_the_hand_tracking_is_served_by_jarvis_and_reports_nothing():
    package = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
    assert package["dependencies"]["@mediapipe/tasks-vision"] == "1.5.0"
    model = FRONTEND / "src/assets/models/hand_landmarker.task"
    assert hashlib.sha256(model.read_bytes()).hexdigest() == \
        "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"
    # The tracker is shared with camera mode's gestures (3.0, idea 5): lib/hands.ts.
    desk = (FRONTEND / "src/lib/hands.ts").read_text(encoding="utf-8")
    assert "from '../lib/hands'" in (FRONTEND / "src/components/VirtualDesk.tsx").read_text(encoding="utf-8")
    camera = (FRONTEND / "src/components/CameraMode.tsx").read_text(encoding="utf-8")
    assert "import('../lib/hands')" in camera and "googleapis" not in camera
    # Its code and model come from JARVIS, never a CDN.
    assert "vision_wasm_internal.wasm?url" in desk and "hand_landmarker.task?url" in desk
    assert "forVisionTasks" not in desk and "googleapis" not in desk.replace("odml\\.pa\\.googleapis\\.com", "")
    # MediaPipe's usage reports are taken out when it's built, and refused on the page as well.
    config = (FRONTEND / "vite.config.ts").read_text(encoding="utf-8")
    assert "const MEDIAPIPE_LOG = 'https://odml.pa.googleapis.com/v1/log'" in config
    assert "noMediapipeReports" in config and "exclude: ['@mediapipe/tasks-vision']" in config
    assert "odml\\.pa\\.googleapis\\.com" in desk and "keepLocal();" in desk
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "## MediaPipe" in notices and (ROOT / "third_party/MediaPipe-LICENSE.txt").is_file()
    assert (ROOT / "third_party/MediaPipe-NOTICE.txt").is_file()


def test_the_camera_is_let_go():
    desk = (FRONTEND / "src/components/VirtualDesk.tsx").read_text(encoding="utf-8")
    assert "if (!on || paused || !video) return;" in desk                    # off, or the page hidden: no camera
    assert "const paused = hidden && !everywhere;" in desk                   # (unless the hand is the PC's mouse)
    assert "stream?.getTracks().forEach((track) => track.stop());" in desk
    app = (FRONTEND / "src/App.tsx").read_text(encoding="utf-8")
    assert app.index("<Desk />") > app.index("{!sleeping && !authRequired && (")   # asleep: not on screen at all
    store = (FRONTEND / "src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'desk.mode':\n      if (deskCan()) {" in store              # a phone never opens its camera for it


def test_the_music_choice_is_the_screens_own_player():
    """3.0 (53's add-on): "Music" brings up the floating player; its circle presses Spotify's own controls."""
    desk_screen = (FRONTEND / "src/components/VirtualDesk.tsx").read_text(encoding="utf-8")
    assert "export const MUSIC_SAY = 'music controls';" in desk_screen
    assert {"label": "Music", "say": "music controls"} in desk_rules.DEFAULT_MENU
    for label, say in [("Back", "previous"), ("Play / Pause", "toggle"), ("Next", "next"), ("Done", "done")]:
        assert f"{{ label: '{label}', say: 'desk-music:{say}' }}" in desk_screen
    # The player doesn't poll: the only timer that repeats is the hand mouse's ticker (everyFew).
    ticker = desk_screen.index("function everyFew(")
    others = desk_screen[:ticker] + desk_screen[desk_screen.index("export function VirtualDesk()"):]
    assert "api.post('/spotify/control', { action })" in desk_screen and "setInterval" not in others
    assert "useEffect(() => { if (!on) setMusic(false); }, [on]);" in desk_screen


# -- 3.0 the hand as the mouse, in every app ("then we need to work on connecting it to all the apps i use day to day")
class Desktop:
    """A stand-in for remote/desktop.py: nothing real moves."""
    def __init__(self):
        self.pos = (0, 0)
        self.done = []

    def monitors(self):
        return [{"index": 0, "left": 0, "top": 0, "width": 1920, "height": 1080, "primary": True},
                {"index": 1, "left": 1920, "top": 0, "width": 1280, "height": 720, "primary": False}]

    def screen_bounds(self, monitor=None):
        return (0, 0, 3200, 1080)

    def cursor(self):
        return self.pos

    def move(self, x, y):
        self.pos = (x, y)
        self.done.append(("move", x, y))

    def click(self, x, y, button="left", double=False):
        self.pos = (x, y)
        self.done.append(("click", x, y))


class Allowed(Permissions):
    def __init__(self, camera=True, control=True):
        super().__init__(camera)
        self.control = control

    def allowed(self, key):
        return self.control if key == "remote.control" else super().allowed(key)


@pytest.mark.parametrize("said, wanted", [
    ("use my hand as the mouse", {"on": True, "everywhere": True}),
    ("Jarvis, use my hands as a mouse in every app", {"on": True, "everywhere": True}),
    ("control my pc with my hand", {"on": True, "everywhere": True}),
    ("control all my apps with my hands", {"on": True, "everywhere": True}),
    ("turn on the hand mouse", {"on": True, "everywhere": True}),
    ("stop using my hand as the mouse", {"on": False, "everywhere": False}),
    ("turn off the hand mouse", {"on": False, "everywhere": False}),
    ("hand mouse off", {"on": False, "everywhere": False}),
])
def test_the_hand_mouse_words(said, wanted):
    assert desk_said(said) == ("desk_mode", wanted)


@pytest.mark.parametrize("said", ["use my mouse", "where's my mouse", "my hand hurts", "move the mouse"])
def test_other_mouse_words_arent_it(said):
    assert desk_said(said) is None


async def test_the_hand_mouse_moves_the_real_pointer_only_when_its_on(sent):
    services, registry = world()
    services["permissions"] = Allowed()
    desk, pc = services["desk"], Desktop()
    off = await desk.pointer(0.5, 0.5, engage=True, desktop=pc)
    assert off["off"] and pc.done == []                                   # off: nothing moves
    on = await desk.set_everywhere(True, via="screen", screen="s-one")
    assert on["ok"] and on["everywhere"] and "hold up an open hand" in on["message"]
    assert sent == [("desk.mode", {"on": True}), ("desk.mouse", {"everywhere": True, "screen": "s-one"})]
    elsewhere = await desk.pointer(0.5, 0.5, engage=True, desktop=pc, screen="s-two")
    assert elsewhere["elsewhere"] and pc.done == []                       # only the screen that asked is the mouse
    waiting = await desk.pointer(0.5, 0.5, desktop=pc, screen="s-one")
    assert waiting["paused"] and pc.done == []                            # it starts on an open hand held up
    assert (await desk.pointer(0.5, 0.5, engage=True, desktop=pc, screen="s-one"))["ok"]
    assert pc.done == [("move", 1599, 539)]                               # 0..1 of both screens together
    await desk.pointer(0.9, 0.9, desktop=pc, screen="s-one")
    assert pc.done[-1] == ("move", 2879, 719)                             # off the smaller screen: its nearest edge
    pc.pos = (100, 100)                                                   # the real mouse, moved by hand
    taken = await desk.pointer(0.6, 0.6, desktop=pc, screen="s-one")
    assert taken["paused"] and len(pc.done) == 2
    assert (await desk.pointer(0.6, 0.6, desktop=pc, screen="s-one"))["paused"]    # until the hand starts again
    await desk.pointer(0.25, 0.5, engage=True, desktop=pc, screen="s-one")
    clicked = await desk.pointer(0.25, 0.5, click=True, desktop=pc, screen="s-one")
    assert clicked["ok"] and pc.done[-1] == ("click", 799, 539)
    rows = [(e, d) for e, _s, d in services["audit"].rows]
    assert ("desk.mouse.on", {"via": "screen"}) in rows and ("desk.click", {"x": 799, "y": 539}) in rows
    assert not any(e == "desk.move" for e, _ in rows)                     # moves aren't logged one by one; clicks are
    sent.clear()
    await desk.turn(False, via="screen")                                  # the desk off: the hand isn't the mouse
    assert not desk.everywhere and ("desk.mouse", {"everywhere": False}) in sent
    assert (await desk.pointer(0.5, 0.5, engage=True, desktop=pc, screen="s-one"))["off"]


async def test_the_hand_mouse_needs_remote_control(sent):
    services, _ = world()
    services["permissions"] = Allowed(control=False)
    refused = await services["desk"].set_everywhere(True)
    assert not refused["ok"] and "“Remote control”" in refused["message"] and sent == []
    assert not services["desk"].everywhere
    assert (await services["desk"].set_everywhere(False))["ok"]           # off always works


async def test_the_hand_mouse_said(sent):
    services, registry = world()
    on = await registry.dispatch("desk_mode", {"on": True, "everywhere": True})
    assert on.ok and on.message.startswith("Your hand is the mouse now, in every app") and services["desk"].everywhere
    off = await registry.dispatch("desk_mode", {"on": False, "everywhere": False})
    assert off.ok and "isn't the mouse any more" in off.message and not services["desk"].everywhere
    _, nobody = world(screens=0)
    assert not (await nobody.dispatch("desk_mode", {"on": True, "everywhere": True})).ok


async def test_only_the_pcs_own_screen_moves_its_mouse(sent, monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request

    from backend.api import camera_routes

    services, _ = world()
    services["permissions"] = Allowed()
    monkeypatch.setattr(camera_routes, "container", SimpleNamespace(get=lambda key: services.get(key)))

    def asked(*headers, host="127.0.0.1"):
        return Request({"type": "http", "method": "POST", "path": "/", "client": (host, 5000),
                        "headers": [(k.encode(), v.encode()) for k, v in headers]})

    for request in (asked(("x-forwarded-for", "100.64.0.9")), asked(host="100.64.0.9"),
                    asked(("tailscale-user-login", "someone"))):
        with pytest.raises(HTTPException) as refused:
            await camera_routes.desk_pointer(camera_routes.DeskPointerRequest(), request, _user={})
        assert refused.value.status_code == 403
        with pytest.raises(HTTPException):
            await camera_routes.desk_everywhere(camera_routes.DeskEverywhereRequest(on=True), request, _user={})
    here = asked(("x-jarvis-screen", "s-here"))
    turned = await camera_routes.desk_everywhere(camera_routes.DeskEverywhereRequest(on=True), here, _user={})
    assert turned["everywhere"] and services["desk"].mouse_screen == "s-here"
    status = await camera_routes.desk_status(_user={})
    assert status["everywhere"] and status["everywhere_screen"] == "s-here"
    away = await camera_routes.desk_everywhere(camera_routes.DeskEverywhereRequest(on=False),
                                               asked(("x-forwarded-for", "100.64.0.9")), _user={})
    assert not away["everywhere"]                                         # off works from anywhere
    services["permissions"] = Allowed(control=False)
    with pytest.raises(HTTPException) as refused:
        await camera_routes.desk_pointer(camera_routes.DeskPointerRequest(), here, _user={})
    assert "Remote control" in refused.value.detail


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_the_hand_mouse_starts_on_an_open_hand_and_clicks_where_it_aimed(tmp_path):
    out = tmp_path / "desk-mouse.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/desk.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True,
                           shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    script = r"""
const m = require(process.argv[1]);
function hand(x, y, fingers) {
  const p = Array.from({length: 21}, () => ({x, y}));
  p[0] = {x, y: y + 0.2};
  [[5, -0.06], [9, -0.02], [13, 0.02], [17, 0.06]].forEach(([k, dx], i) => {
    const fx = x + dx;
    p[k] = {x: fx, y};
    if (fingers[i]) { p[k+1] = {x: fx, y: y - 0.05}; p[k+2] = {x: fx, y: y - 0.09}; p[k+3] = {x: fx, y: y - 0.13}; }
    else { p[k+1] = {x: fx, y: y - 0.04}; p[k+2] = {x: fx, y}; p[k+3] = {x: fx, y: y + 0.05}; }
  });
  return p;
}
const OPEN = [1, 1, 1, 1], FIST = [0, 0, 0, 0], POINT = [1, 0, 0, 0];
const r3 = (p) => p && {x: Math.round(p.x * 1000) / 1000, y: Math.round(p.y * 1000) / 1000};
let s = m.MOUSE_START, t = 0;
function go(h, ms) { t += ms; const r = m.mouseStep(s, h, t); s = r.state;
  return {phase: s.phase, move: r3(r.move), click: r3(r.click), engage: r.engage}; }
const typing = [go(hand(0.5, 0.5, FIST), 50), go(hand(0.5, 0.5, POINT), 50)].map((r) => r.phase);
const arming = go(hand(0.5, 0.5, OPEN), 50);
const early = go(hand(0.5, 0.5, OPEN), 250);
const started = go(hand(0.5, 0.5, OPEN), 200);
const moved = go(hand(0.3, 0.5, OPEN), 50);
const closing = go(hand(0.3, 0.5, FIST), 50);
const notYet = go(hand(0.3, 0.5, FIST), 200);
const clicked = go(hand(0.3, 0.5, FIST), 150);
const held = go(hand(0.2, 0.5, FIST), 50);
const opened = go(hand(0.3, 0.5, OPEN), 50);
go(hand(0.3, 0.5, FIST), 50);
const changed = go(hand(0.3, 0.5, OPEN), 100);
const blink = go(null, 300);
const gone = go(null, 500);
go(hand(0.5, 0.5, OPEN), 50);
const lostArming = go(null, 300);
console.log(JSON.stringify({typing, arming, early, started, moved, closing, notYet, clicked, held, opened, changed,
  blink, gone, lostArming}));
"""
    ran = subprocess.run(["node", "-e", script, str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout)
    assert seen["typing"] == ["waiting", "waiting"]                      # hands on the keyboard don't take the mouse
    assert seen["arming"]["phase"] == "arming" and seen["arming"]["move"] is None
    assert seen["early"]["phase"] == "arming" and seen["early"]["move"] is None
    assert seen["started"] == {"phase": "following", "move": {"x": 0.5, "y": 0.557}, "click": None, "engage": True}
    assert seen["moved"]["move"] == {"x": 0.629, "y": 0.557}              # smoothed: part of the way to the hand
    assert seen["closing"] == {"phase": "pressing", "move": None, "click": None, "engage": False}   # holds still
    assert seen["notYet"]["click"] is None
    assert seen["clicked"]["click"] == {"x": 0.629, "y": 0.557}           # where it was aimed, not where it slid
    assert seen["held"]["move"] is None and seen["held"]["click"] is None  # still closed: no second click, no drift
    assert seen["opened"]["move"] is not None
    assert seen["changed"]["click"] is None and seen["changed"]["phase"] == "following"   # opened too soon: no click
    assert seen["blink"]["phase"] == "following" and seen["gone"]["phase"] == "waiting"
    assert seen["lostArming"]["phase"] == "waiting"


def test_the_hand_mouse_screen_keeps_watching_behind_other_apps():
    source = (FRONTEND / "src" / "components" / "VirtualDesk.tsx").read_text(encoding="utf-8")
    assert "const paused = hidden && !everywhere;" in source and "[on, paused, source]" in source
    assert "new Worker(url)" in source and "ticker.stop();" in source
    assert "everyFew(EVERY_MS, () => { if (!stopped && everywhereRef.current) tick(); });" in source
    assert "'/desk/pointer'" in source and "if (answer?.paused)" in source
    settings = (FRONTEND / "src" / "components" / "panels" / "DeskSettings.tsx").read_text(encoding="utf-8")
    assert "Use my hand as the mouse in every app" in settings and "'/desk/everywhere'" in settings
