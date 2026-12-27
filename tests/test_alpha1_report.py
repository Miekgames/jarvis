"""The tester's hand-test of 3.0.0-alpha1 (2026-12-23): the twelve bugs, the words that went to the AI, and the
smaller things. Nothing here reaches the internet, the real mouse, the camera, the microphone or the real folders."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Store:
    def __init__(self, **kept):
        self.kept = dict(kept)

    async def get(self, key, default=None):
        return self.kept.get(key, default)

    def get_cached(self, key, default=None):
        return self.kept.get(key, default)

    async def set(self, key, value, **_):
        self.kept[key] = value

    async def patch(self, key, updates, **_):
        self.kept[key] = {**(self.kept.get(key) or {}), **updates}
        return self.kept[key]


@pytest.fixture(autouse=True)
def _fresh_security_context():
    from backend.security import context as security_context

    request = security_context._REQUEST.set(None)
    origin = security_context._ORIGIN.set({})
    yield
    security_context._REQUEST.reset(request)
    security_context._ORIGIN.reset(origin)


# -- 1. the globe closes offline; opening offline opens with a note; the last orbits are kept ---------------------------
def test_closing_the_globe_needs_no_internet(monkeypatch):
    from backend.ai.tools import globe_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core import events

    for said in ("close the globe", "exit god's eye view", "Orion, close god's eye view"):
        assert globe_tools.globe_said(said) == ("close_gods_eye_view", {})
    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    registry = ToolRegistry(ToolContext(settings_store=Store()))
    globe_tools.register(registry)
    tool = registry.get("close_gods_eye_view")
    assert tool.permission in ("", None)                  # nothing to refuse while the internet's down
    result = _run(tool.handler(registry.context))
    assert result.ok and published[-1] == ("globe.close", {})


def test_opening_the_globe_offline_isnt_held_back():
    from backend.services.offline import Offline

    offline = Offline({})
    offline.forced = False                                # the internet is down
    assert offline.refuses("gods_eye_view", "web.fetch") is None
    assert offline.refuses("weather", "web.fetch")        # the rest still waits for the connection


def test_the_globe_keeps_the_last_satellite_orbits(tmp_path):
    from backend.services import gods_eye as ge

    iss = {"OBJECT_NAME": "ISS (ZARYA)", "OBJECT_ID": "1998-067A", "EPOCH": "2026-12-23T06:03:40.942080",
           "MEAN_MOTION": 15.49963127, "ECCENTRICITY": 0.00067087, "INCLINATION": 51.6325, "RA_OF_ASC_NODE": 84.3206,
           "ARG_OF_PERICENTER": 158.3556, "MEAN_ANOMALY": 201.7718, "CLASSIFICATION_TYPE": "U", "NORAD_CAT_ID": 25544}
    now = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)
    keep = tmp_path / "globe-orbits.json"
    up = {"on": True}

    async def fetch(url):
        if not up["on"]:
            raise RuntimeError("down")
        return [iss]

    first = ge.GodsEye(Store(), fetch=fetch, clock=lambda: now, keep=keep)
    seen = _run(first.satellites())
    assert seen["satellites"] and keep.is_file() and not seen["saved_at"]
    up["on"] = False                                       # a fresh start with CelesTrak out of reach
    later = ge.GodsEye(Store(), fetch=fetch, clock=lambda: now, keep=keep)
    again = _run(later.satellites())
    assert again["satellites"][0]["name"] == "ISS (ZARYA)"
    assert again["saved_at"] and "saved on this PC" in again["about"]
    keep.unlink()
    with pytest.raises(ge.GodsEyeError):
        _run(ge.GodsEye(Store(), fetch=fetch, clock=lambda: now, keep=keep).satellites())


# -- 2. the connection check asks through the proxy when the plain way is blocked ---------------------------------------
def test_a_blocked_dns_port_isnt_offline(monkeypatch):
    import socket
    import urllib.error
    import urllib.request

    from backend.systemmon import metrics

    def blocked(*_a, **_k):
        raise OSError("blocked")

    asked = []

    class Opener:
        def __init__(self, answer):
            self.answer = answer

        def open(self, request, timeout=0):
            asked.append(request.full_url)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: Opener(Answer()))
    assert metrics.web_reachable(1.0) is True and asked[0].startswith("https://")
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda *_: Opener(urllib.error.HTTPError("u", 403, "no", {}, None)))
    assert metrics.web_reachable(1.0) is True               # it answered, so the internet is there
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: Opener(OSError("no route")))
    assert metrics.web_reachable(1.0) is False
    source = (ROOT / "backend/systemmon/metrics.py").read_text(encoding="utf-8")
    assert "return web_reachable(timeout)" in source and "ProxyHandler()" in source


# -- 3. "back to normal" puts back whatever is on ------------------------------------------------------------------------
def test_back_to_normal_after_a_style(monkeypatch):
    """Ultron mode answered "back to normal" until 3.0; the personality styles do now."""
    from backend.ai.tools import personality_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.services import personality as styles

    assert personality_tools.style_said("back to normal") == ("style", "usual")
    store = Store(personality={**styles.STYLES["coach"]["set"]} if "coach" in styles.STYLES else {"tone": "playful"})
    registry = ToolRegistry(ToolContext(settings_store=store))
    personality_tools.register(registry)
    tool = registry.get("personality_style")
    result = _run(tool.handler(registry.context, style="usual"))
    assert result.ok and "Ultron" not in result.message
    assert styles.style_of(store.kept["personality"]) == "usual"
    again = _run(tool.handler(registry.context, style="usual"))
    assert "already" in again.message


# -- 4. "reset your personality" ------------------------------------------------------------------------------------------
def test_resetting_the_personality(monkeypatch):
    from backend.ai.tools import control_tools
    from backend.services import personality as styles

    monkeypatch.setattr(control_tools, "_CHANGES", [])
    store = Store(personality={"description": "a pirate", "tone": "playful"})
    done, said = _run(control_tools.set_personality_text(store, ""))
    assert done and "“”" not in said and "undo" in said
    assert styles.style_of(store.kept["personality"]) == "usual" and not store.kept["personality"]["description"]
    assert control_tools.last_change()["before"]["description"] == "a pirate"       # "undo that" puts both back
    done, said = _run(control_tools.set_personality_text(store, ""))
    assert done and "already my usual self" in said


# -- 5. holiday theme names aren't settings ------------------------------------------------------------------------------
@pytest.mark.parametrize("said", ["turn off holiday themes", "switch to the halloween theme",
                                  "turn on the valentine's theme", "use the halloween theme"])
def test_holiday_theme_words_arent_settings(said):
    from backend.ai.tools.control_tools import plain_setting

    assert plain_setting(said) is None


@pytest.mark.parametrize("said,action", [("switch to the halloween theme", "preview"), ("halloween theme", "preview"),
                                         ("turn on the halloween theme", "preview"),
                                         ("turn off the halloween theme", "preview"),
                                         ("turn off holiday themes", None)])
def test_holiday_theme_words_go_to_holiday_themes(said, action):
    from backend.ai.tools.upkeep_tools import upkeep_said

    found = upkeep_said(said)
    assert found is not None and found[0] == "holiday_theme"
    if action:
        assert found[1]["action"] == action


def test_the_cyan_theme_is_the_blue_one_and_arc_reactor_is_orion():
    """3.0: ORION is red, so "cyan" picks the blue theme (Abyss); the old Arc Reactor name means ORION's own."""
    from backend.ai.tools import control_tools
    from backend.ai.tools.control_tools import plain_setting

    store = Store(theme={})
    found = plain_setting("switch to the cyan theme")
    assert found is not None
    done, said = _run(control_tools.apply(store, *found))
    assert done and "Abyss" in said
    found = plain_setting("switch to the arc reactor theme")
    assert found is not None
    done, said = _run(control_tools.apply(store, *found))
    assert done and "orion" in said.lower()


# -- 6. "what theme is on?" during a preview -----------------------------------------------------------------------------
def test_a_preview_is_said_to_be_a_preview():
    from backend.services.holidays import Holidays

    now = datetime(2026, 12, 23, 18, 0).astimezone()
    holidays = Holidays(Store(), clock=lambda: now)
    _run(holidays.preview("halloween"))
    said = _run(holidays.say())
    assert "previewing the Halloween theme" in said and "more minute" in said
    assert "Halloween theme today" not in said


# -- 7. "my city is Springfield" with the place search out of reach --------------------------------------------------------
def test_an_unreachable_place_search_isnt_no_such_place():
    from backend.ai.tools import getting_started_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.services.weather import WeatherService

    class Down:
        async def get(self, *_a, **_k):
            raise OSError("no route to host")

    service = WeatherService(None, Store())
    service._http = lambda: Down()
    registry = ToolRegistry(ToolContext(weather=service, settings_store=Store()))
    getting_started_tools.register(registry)
    result = _run(registry.get("weather_place").handler(registry.context, place="Springfield"))
    assert not result.ok and "couldn't reach the place search" in result.message
    assert "couldn't find" not in result.message


# -- 8. the file finder says what it looked for -------------------------------------------------------------------------
def test_the_file_finder_doesnt_echo_the_sentence():
    from backend.services.file_finder import said_about

    said = said_about({"asked": "find the tax return pdf from last week", "words": ["tax", "return"], "items": [],
                       "kind": "pdf", "when": "last week"})
    assert said == "I couldn't find a file called “tax return” (PDFs from last week)."
    said = said_about({"asked": "any pdfs from yesterday", "words": [], "items": [], "kind": "pdf", "when": "yesterday"})
    assert said == "I couldn't find any PDFs from yesterday."


# -- 9. backups by folder name, and what's backed up ---------------------------------------------------------------------
def test_backing_up_the_orion_folder_every_night():
    from backend.ai.tools.upkeep_tools import upkeep_said
    from backend.services.folder_backups import named_folder

    tool, args = upkeep_said("back up my ORION folder every night")
    assert tool == "folder_backups" and args["action"] == "add" and named_folder(args["path"]) == ROOT
    assert named_folder("orion folder") == ROOT
    assert named_folder("my documents folder") == Path.home() / "Documents"
    assert named_folder("the tax stuff") is None
    for said in ("what backups do I have?", "list my backups", "which folders do you back up"):
        assert upkeep_said(said) == ("folder_backups", {"action": "status"}), said


def test_the_backup_status_says_what_and_when(monkeypatch, tmp_path):
    from backend.ai.tools import upkeep_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.core import util
    from backend.services.folder_backups import FolderBackups

    monkeypatch.setitem(util._CLOCK, "format", "12")
    backups = FolderBackups(Store())
    folder = tmp_path / "work"
    folder.mkdir()
    registry = ToolRegistry(ToolContext(folder_backups=backups, settings_store=Store()))
    upkeep_tools.register(registry)
    tool = registry.get("folder_backups")
    nothing = _run(tool.handler(registry.context, action="status"))
    assert "No folders are backed up yet" in nothing.message
    _run(backups.add(str(folder)))
    status = _run(tool.handler(registry.context, action="status"))
    assert str(folder) in status.message and "every night at" in status.message and "None has run yet" in status.message
    assert not re.search(r"\b\d\d:\d\d\b", status.message)          # 12-hour


# -- 10. the add-on's name leaves the verb out ---------------------------------------------------------------------------
@pytest.mark.parametrize("ask,name", [("adds a habit tracker", "habit-tracker"),
                                      ("tells me the moon phase", "moon-phase"),
                                      ("converts recipes to metric", "recipes-metric")])
def test_add_on_names(ask, name):
    from backend.services.addon_builder import name_for

    assert name_for(ask) == name


# -- 11. the add-on question waits ten minutes, and says so when it runs out ---------------------------------------------
def test_the_add_on_question_waits_long_enough(monkeypatch):
    from backend.ai.tools import addon_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    class Builder:
        job = None

        def busy(self):
            return False

    asked, now = {}, [100.0]

    class Confirm:
        async def request(self, **kw):
            asked.update(kw)
            now[0] += kw["timeout"]                          # nobody answered
            return False

    monkeypatch.setattr(addon_tools.time, "monotonic", lambda: now[0])
    registry = ToolRegistry(ToolContext(addon_builder=Builder(), confirmations=Confirm()))
    addon_tools.register(registry)
    tool = registry.get("build_addon")
    assert tool.timeout > addon_tools.ASK_FOR_S >= 600          # not cut off at 120 s
    result = _run(tool.handler(registry.context, ask="adds a habit tracker"))
    assert asked["timeout"] == addon_tools.ASK_FOR_S
    assert not result.ok and "10 minutes without an answer" in result.message


# -- 12. "highlight the keyboard" with nothing made out ------------------------------------------------------------------
def test_highlight_with_nothing_seen_says_why(monkeypatch):
    from backend.services import camera_mode

    monkeypatch.setattr(camera_mode, "CURRENT", None)
    mode = camera_mode.CameraMode({})
    monkeypatch.setattr(camera_mode, "CURRENT", None)
    mode.on, mode.in_view, mode.problem = True, [], "there's no vision model on this PC"
    said = _run(mode.highlight("keyboard"))
    assert not said["ok"] and "I don't see" not in said["message"] and "no vision model" in said["message"]


# -- words that went to the AI ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,means", [
    ("set a timer for 5 minutes", ("timer", {"action": "start", "minutes": 5.0})),
    ("10 minute timer", ("timer", {"action": "start", "minutes": 10.0})),
    ("set a pasta timer for 10 minutes", ("timer", {"action": "start", "minutes": 10.0, "label": "Pasta"})),
    ("set a timer for half an hour", ("timer", {"action": "start", "minutes": 30.0})),
    ("what timers do I have?", ("timer", {"action": "list"})),
    ("cancel the timer", ("timer", {"action": "stop"})),
    ("countdown to christmas", ("add_countdown", {"event": "christmas"})),
    ("how many days until christmas?", ("how_long_until", {"event": "christmas"})),
    ("how long until my birthday", ("how_long_until", {"event": "my birthday"})),
    ("what countdowns do I have", ("list_countdowns", {})),
    ("turn on gaming mode", ("set_mode", {"mode": "gaming"})),
    ("turn off gaming mode", ("set_mode", {"mode": "normal"})),
    ("turn on double clap", ("wake_launch", {"action": "claps_on"})),
    ("double clap off", ("wake_launch", {"action": "claps_off"})),
    ("remember that my locker code is 1234", ("remember", {"value": "The owner's locker code is 1234",
                                                           "category": "general"})),
    ("what alarms do I have", ("wake_alarm", {"action": "status"})),
    ("how's my PC doing", ("system_status", {"detail": "summary"})),
    ("what's my cpu usage", ("system_status", {"detail": "summary"})),
    ("check for updates", ("check_updates", {})),
    ("is there an update", ("check_orion_update", {})),
    ("what's the weather", ("weather", {})),
    ("what's the weather in Springfield", ("weather", {"location": "Springfield"})),
    ("is it going to rain tomorrow", ("weather", {"include_forecast": True})),
])
def test_everyday_words(said, means):
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said(said) == means


@pytest.mark.parametrize("said", ["remember that?", "remember to buy milk", "turn on the lights", "what time is it",
                                  "stop", "how's it going", "add a countdown widget for christmas",
                                  "how long to get to the airport?"])
def test_everyday_words_leave_the_rest(said):
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said(said) is None


def test_everyday_words_come_last():
    source = (ROOT / "backend/ai/tools/assist_phrases.py").read_text(encoding="utf-8")
    assert "device_said, system_said, everyday_said):" in source


@pytest.mark.parametrize("said,means", [
    ("turn on live tv", ("tv_channels", {"action": "show"})),
    ("watch live TV", ("tv_channels", {"action": "show"})),
    ("watch Dune", ("watch_title", {"title": "Dune"})),
    ("put on The Office on Netflix", ("watch_title", {"title": "The Office"})),
])
def test_tv_words(said, means):
    from backend.ai.tools.live_tv_tools import tv_said

    assert tv_said(said) == means


@pytest.mark.parametrize("said", ["watch my back", "watch this", "watch out", "watch the oven", "watch it"])
def test_watch_words_that_arent_titles(said):
    from backend.ai.tools.live_tv_tools import tv_said

    found = tv_said(said)
    assert found is None or found[0] != "watch_title"


def test_a_plain_stop_with_nothing_going_on(monkeypatch):
    from backend.ai import orchestrator
    from backend.core import events

    published = []
    monkeypatch.setattr(orchestrator.bus, "publish", lambda kind, data=None, source="": published.append(kind))
    me = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
    me.registry = None
    assert _run(me._plain_nothing_to_stop("never mind")) == "Okay."
    assert _run(me._plain_nothing_to_stop("cancel")) == "Okay."
    assert published == [events.Events.SPEAKING_STOP] * 2
    assert _run(me._plain_nothing_to_stop("stop the timer")) is None
    assert _run(me._plain_nothing_to_stop("stop")) is None          # may mean the music: the model, as before

    class Wake:
        ringing = {"since": None}
        stopped = []

        async def stop(self, why="up"):
            self.stopped.append(why)
            self.ringing = None
            return True

    wake = Wake()
    me.registry = type("R", (), {"context": {"wake_routine": wake}})()
    assert _run(me._plain_nothing_to_stop("stop")) == "Alarm off." and wake.stopped == ["said"]


@pytest.mark.parametrize("said,means", [("how's my battery", ("device_batteries", {})),
                                        ("show my devices batteries", ("device_batteries", {})),
                                        ("show all my device batteries", ("device_batteries", {}))])
def test_battery_words(said, means):
    from backend.ai.tools.battery_tools import battery_said

    assert battery_said(said) == means


def test_the_double_clap_words_work(monkeypatch):
    from backend.ai.tools import wake_up_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    class WakeUp:
        def __init__(self):
            self.clap_only = None

        async def set_clap_only(self, on):
            self.clap_only = on
            return {"wake_launch": False, "clap_only": on}

    service = WakeUp()
    registry = ToolRegistry(ToolContext(wake_up=service))
    wake_up_tools.register(registry)
    result = _run(registry.get("wake_launch").handler(registry.context, action="claps_on"))
    assert result.ok and service.clap_only is True and "two claps" in result.message
    assert "turn on wake up Orion" in result.message             # it only works with waking-while-closed on


# -- the smaller things -------------------------------------------------------------------------------------------------
def test_replies_use_the_owners_clock(monkeypatch):
    from backend.core import util

    monkeypatch.setitem(util._CLOCK, "format", "12")
    moment = datetime(2026, 12, 23, 14, 30)
    assert util.day_clock(moment) == "Wed, Dec 23, 2:30 PM"
    from backend.ai.tools.email_tools import _when as email_when  # noqa: F401  (still imports)

    for rel in ("backend/ai/prompt.py", "backend/ai/tools/device_tools.py", "backend/ai/tools/dev_tools.py",
                "backend/ai/tools/email_tools.py", "backend/ai/tools/knowledge_tools.py",
                "backend/intelligence/resolver.py", "backend/services/days.py",
                "backend/services/notes.py", "backend/voice/hotword.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert '%H:%M"' not in text and "%H:%M'" not in text and "%H:%M today" not in text, rel
    planning = (ROOT / "backend/intelligence/planning.py").read_text(encoding="utf-8")
    assert "strftime('%H:%M')" not in planning                     # what's said; the plan's own data stays 24-hour


def test_dates_read_the_usual_way():
    from backend.services.brain import _long_day

    assert _long_day(datetime(2026, 12, 23)) == "Wednesday, December 23"
    assert "%A %d %B" not in (ROOT / "backend/services/brain.py").read_text(encoding="utf-8")


def test_santa_keeps_his_capital():
    from backend.ai.tools.widget_tools import built_in

    names = built_in()
    assert "Santa tracker" in names and "next event" in names


def test_no_test_search_at_start():
    from backend.integrations.connectors import SearchIntegration

    class Web:
        last_search = None

        async def search(self, *_a, **_k):
            raise AssertionError("no search just to check")

    probe = SearchIntegration.__new__(SearchIntegration)
    probe.web = Web()
    assert _run(probe.probe())["status"] == "connected"
    probe.web.last_search = False
    assert _run(probe.probe())["status"] == "error"


def test_the_wake_word_spotter_is_left_out_where_it_cant_install():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r'^openwakeword>=0\.6\.0; platform_system != "Linux" or python_version < "3\.12"', text, re.M)


def test_what_can_i_say_is_the_help():
    from backend.services.help import help_said

    assert help_said("what can I say?") == ""


# -- the setup check covers 3.0's needs ---------------------------------------------------------------------------------
def test_the_setup_check_covers_seeing_claude_code_and_ships(monkeypatch):
    from types import SimpleNamespace

    from backend.autonomy import claude_code
    from backend.services import setup_check

    class Ollama:
        def __init__(self, vision):
            self.vision = vision

        async def vision_model(self):
            return self.vision

    class Eye:
        def __init__(self, key):
            self.key = key

        async def has_ship_key(self):
            return self.key

    def looked(vision, claude, key):
        monkeypatch.setattr(claude_code, "find_claude", lambda: claude)     # never the real PATH or AppData
        services = {"settings_store": Store(), "orchestrator": SimpleNamespace(providers={"ollama": Ollama(vision)}),
                    "addon_builder": object(), "gods_eye": Eye(key)}
        items = [i for i in _run(setup_check.look(services))["items"] if i["id"] in ("seeing", "claude_code", "ships")]
        return {i["id"]: i for i in items}

    found = looked(None, None, False)
    assert [found[k]["state"] for k in ("seeing", "claude_code", "ships")] == ["off"] * 3
    assert "qwen2.5vl" in found["seeing"]["how"] and "never signs in" in found["claude_code"]["how"]
    found = looked("qwen2.5vl:7b", Path("claude.exe"), True)
    assert [found[k]["state"] for k in ("seeing", "claude_code", "ships")] == ["ok"] * 3
    assert "signed in to it yourself" in found["claude_code"]["say"]                 # not claimed


# -- New Year's Eve fireworks in Christmas mode ---------------------------------------------------------------------------
@pytest.mark.skipif(__import__("shutil").which("node") is None or not (ROOT / "frontend/node_modules").exists(),
                    reason="needs node and an installed frontend")
def test_fireworks_on_new_years_eve_only_and_never_red(tmp_path):
    import json
    import shutil
    import subprocess

    out = tmp_path / "christmas.cjs"
    built = subprocess.run(["npx", "esbuild", "src/components/Christmas.tsx", "--bundle", "--format=cjs",
                            "--platform=node", f"--outfile={out}", "--log-level=warning"], cwd=ROOT / "frontend",
                           capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    script = r"""
const m = require(process.argv[1]);
let s = m.burst(200, 150, m.FIREWORK_COLOURS[1]);
const born = s.length;
let lowest = 150;
for (let i = 0; i < 20; i++) { s = m.stepSparks(s, 0.05); s.forEach(p => { lowest = Math.max(lowest, p.y); }); }
const alive = s.length;
for (let i = 0; i < 40; i++) s = m.stepSparks(s, 0.05);
console.log(JSON.stringify({eve: m.newYearsEve(new Date(2026, 11, 31, 23, 50)), day: m.newYearsEve(new Date(2026, 11, 30)),
  newYear: m.newYearsEve(new Date(2027, 0, 1)), born, alive, gone: s.length, fell: lowest > 150, colours: m.FIREWORK_COLOURS}));
"""
    ran = subprocess.run(["node", "-e", script, str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    seen = json.loads(ran.stdout.strip().splitlines()[-1])
    assert seen["eve"] and not seen["day"] and not seen["newYear"]
    assert seen["born"] == 36 and seen["alive"] > 0 and seen["gone"] == 0 and seen["fell"]
    for colour in seen["colours"]:                           # red is ORION's own colour
        r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
        assert not (r > 180 and g < 120 and b < 120), colour
    source = (ROOT / "frontend/src/components/Christmas.tsx").read_text(encoding="utf-8")
    assert "if (!still) {" in source and "if (eve && now >= nextBurst" in source     # none with reduced motion


@pytest.mark.parametrize("said,keys", [("press F11.", "f11"), ("hit enter", "enter"), ("press the space bar", "space"),
                                       ("press ctrl plus shift plus t", "ctrl+shift+t"), ("press page down", "pagedown"),
                                       ("hit the up arrow", "up"), ("press win+d for me", "win+d"), ("tap f5", "f5"),
                                       ("press alt+f4", "alt+f4")])
def test_a_key_said_plainly_is_pressed_through_pc_keys(said, keys):
    """The owner, 2026-12-20: "press F11." went to the model. pc_keys needs Remote control and asks before closing or
    deleting keys (alt+f4 here is asked about there, not pressed straight away)."""
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said(said) == ("pc_keys", {"keys": keys})


@pytest.mark.parametrize("said", ["press play", "press a", "press 7", "push the button", "press the gas", "hit me"])
def test_other_presses_arent_keys(said):
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said(said) is None


@pytest.mark.parametrize("said", ["do i have any scheduled notifications?", "what reminders do i have", "do i have any reminders",
                                  "list my reminders", "show me my reminders for tomorrow", "any reminders today?",
                                  "what notifications are scheduled", "what reminders are set"])
def test_reminders_and_scheduled_notifications_are_listed_straight_away(said):
    """The owner, 2026-12-20: "do i have any scheduled notifications?" went to the model."""
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said(said) == ("list_reminders", {})


def test_the_notifications_waiting_now_are_still_their_own():
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said("do i have any notifications") is None        # check_notifications, earlier in the list



@pytest.mark.parametrize("said,wanted", [
    ("tell me my CPU usage.", ("system_status", {"detail": "summary"})), ("My CPU usage.", ("system_status", {"detail": "summary"})),
    ("how much cpu am i using", ("system_status", {"detail": "summary"})),
    ("any new emails.", ("check_email", {})), ("Is there anything new in my email?", ("check_email", {})),
    ("What are my latest emails?", ("check_email", {})), ("did anyone email me today", ("check_email", {})),
    ("restart my pc.", ("power_control", {"action": "restart"})), ("shut down my PC.", ("power_control", {"action": "shutdown"})),
    ("Cancel the restart on my pc.", ("power_control", {"action": "cancel"})), ("cancel shutdown", ("power_control", {"action": "cancel"})),
])
def test_the_owners_everyday_words_from_the_log(said, wanted):
    """The owner's own words from the live log (2026-12-12..23) that went to the model."""
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said(said) == wanted


@pytest.mark.parametrize("said", ["is there any new emails about that order from JMF customs?", "read the email.",
                                  "my cpu", "restart now", "restart spotify", "turn off my pc screen", "restart the app"])
def test_and_what_isnt_theirs(said):
    from backend.ai.tools.everyday_phrases import everyday_said

    assert everyday_said(said) is None


async def test_cancelling_with_nothing_waiting_says_how_to_skip_the_nightly_one(registry, monkeypatch, everything_granted):
    from backend.ai.tools import system_tools
    from backend.core.permissions import Risk
    from backend.systemmon import control

    system_tools.register(registry)
    tool = registry.get("power_control")
    assert tool.risk == Risk.CRITICAL and tool.risk_for(None, {"action": "cancel"}) == Risk.LOW
    assert tool.risk_for(None, {"action": "restart"}) is None                      # a restart still asks first
    monkeypatch.setattr(control, "power", lambda action, delay=30: {"ok": False, "message": "There was no pending shutdown to cancel."})

    class _Night:
        async def status(self):
            return {"on": True, "say": "12 AM"}

    registry.context._services["night_restart"] = _Night()
    result = await registry.dispatch("power_control", {"action": "cancel"})
    assert result.ok and "No restart or shutdown is waiting" in result.message and "skip tonight's restart" in result.message


@pytest.mark.parametrize("said,wanted", [
    ("Never mind, just turn on camera mode.", ("camera_mode", {"on": True})),
    ("Stop, turn on camera mode.", ("camera_mode", {"on": True})),
    ("what are you doing? Activate the virtual desk.", ("desk_mode", {"on": True})),
    ("time for some more testing, turn on camera mode.", ("camera_mode", {"on": True})),
    ("activate sleep.", ("sleep_mode", {"action": "sleep"})),
    ("Set the weather from Celsius to Fahrenheit.", ("weather_units", {"units": "fahrenheit"})),
])
async def test_a_command_after_a_short_lead_in_and_misheard_names(said, wanted):
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said(said, {}) == wanted


@pytest.mark.parametrize("said", ["If you turn on camera mode.", "don't, turn on camera mode", "ultra",
                                  "Is that a Lego set on the left? Go ahead.", "Tell me about quantum physics. Quantum physics.",
                                  "Hi, Dad. Alright. Auto-continue in like 15 minutes. Mmm. Tight."])
async def test_a_lead_in_that_changes_it_isnt_dropped(said):
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said(said, {}) is None


def test_when_i_leave_is_still_a_routine_not_now():
    from backend.ai.tools.assist_phrases import last_command_part

    assert last_command_part("when I leave, turn off camera mode") == ""
    assert last_command_part("Never mind, just turn on camera mode.") == "turn on camera mode."


@pytest.mark.parametrize("said,checklist", [
    ("Can you check pull-downs off my checklist?", ("check_off", {"item": "pull-downs", "checklist": "", "done": True})),
    ("can you also check off chest press?", ("check_off", {"item": "chest press", "checklist": "", "done": True})),
    ("can you open my checklist?", ("show_checklists", {})),
])
def test_checklist_words_from_the_log(said, checklist):
    from backend.ai.tools.checklist_tools import checklist_said

    assert checklist_said(said) == checklist


@pytest.mark.parametrize("said,playlist", [("Play my Spotify playlist, called IDK.", "IDK"), ("play my IDK playlist", "IDK"),
                                           ("play my playlist named Road Trip", "Road Trip")])
def test_a_playlist_by_name(said, playlist):
    from backend.ai.tools.workout_tools import workout_said

    for connected in (False, True):
        assert workout_said(said, spotify=connected) == ("spotify_play", {"playlist": playlist})
