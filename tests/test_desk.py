"""3.0 the virtual desk: the camera watches for a pinch, a circle menu of the owner's choices opens round the hand,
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
    assert on["ok"] and on["on"] and "pinch" in on["message"]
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
    assert on.ok and on.message.startswith("The virtual desk is on: pinch to open your menu")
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


# -- the screen: the pinch, the ring, and keeping the camera on the PC ---------------------------------------
@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_a_pinch_opens_the_ring_and_resting_on_a_choice_picks_it(tmp_path):
    out = tmp_path / "desk.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/desk.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True,
                           shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    script = r"""
const m = require(process.argv[1]);
// A hand in the camera's picture: wrist below the middle knuckle; thumb and index tips 'gap' hand-sizes apart.
function hand(x, y, gap) {
  const pts = Array.from({length: 21}, () => ({x, y}));
  pts[0] = {x, y: y + 0.2}; pts[9] = {x, y};
  pts[4] = {x: x - gap * 0.1, y: y - 0.1}; pts[8] = {x: x + gap * 0.1, y: y - 0.1};
  return pts;
}
const W = 1000, H = 800, n = 4, radius = 120;
let s = m.START, t = 0;
const log = [];
function go(h, ms) { t += ms; s = m.step(s, {hand: h, now: t, w: W, h: H, n, radius}); log.push([s.phase, s.hover, s.picked]); }
go(hand(0.5, 0.5, 1), 66);                       // an open hand: nothing
go(hand(0.5, 0.5, 0.1), 66);                     // pinch
go(hand(0.5, 0.5, 0.1), 66);
go(hand(0.5, 0.5, 0.1), 66);
const early = s.phase;
go(hand(0.5, 0.5, 0.1), 66);                     // held long enough: the ring opens
const center = s.center;
// Choice 1 is to the right on the screen; the picture is a mirror, so the hand moves to the camera's left.
const dx = 130 / W * (1 - 2 * m.MARGIN);
for (let i = 0; i < 9; i++) go(hand(0.5 - dx, 0.5, 0.6), 66);
const picked = log.filter(l => l[2] >= 0).map(l => l[2]);
const after = s.phase;
for (let i = 0; i < 12; i++) go(hand(0.5 - dx, 0.5, 1), 66);    // let go: back to waiting
// The hand goes away with the ring open: it closes.
go(hand(0.5, 0.5, 0.1), 66); go(hand(0.5, 0.5, 0.1), 200);
const opened = s.phase;
go(null, 300); const stillOpen = s.phase; go(null, 1300); const lost = s.phase;
// Moving far off closes it too.
go(hand(0.5, 0.5, 0.1), 66); go(hand(0.5, 0.5, 0.1), 200); go(hand(0.05, 0.05, 0.1), 66); const far = s.phase;
console.log(JSON.stringify({early, center, picked, after, rest: s.phase, opened, stillOpen, lost, far,
  layout: m.layout(4, 100), at: [m.itemAt({x:0,y:0},{x:0,y:-100},4,100), m.itemAt({x:0,y:0},{x:100,y:0},4,100),
  m.itemAt({x:0,y:0},{x:0,y:100},4,100), m.itemAt({x:0,y:0},{x:-100,y:0},4,100), m.itemAt({x:0,y:0},{x:10,y:0},4,100),
  m.itemAt({x:0,y:0},{x:300,y:0},4,100)], edge: m.placed({x: 5, y: 790}, W, H, radius)}));
"""
    ran = subprocess.run(["node", "-e", script, str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout)
    assert seen["early"] == "pinching" and seen["center"]["x"] == 500
    assert seen["picked"] == [1] and seen["after"] == "cooling" and seen["rest"] == "idle"
    assert seen["opened"] == "open" and seen["stillOpen"] == "open" and seen["lost"] == "idle"
    assert seen["far"] == "idle"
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
    assert "if (!on || hidden || !video) return;" in desk                    # off, or the page hidden: no camera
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
    assert "api.post('/spotify/control', { action })" in desk_screen and "setInterval" not in desk_screen
    assert "useEffect(() => { if (!on) setMusic(false); }, [on]);" in desk_screen
