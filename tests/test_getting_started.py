"""For somebody new (2.5): the what's-new tour, the setup check and "my city is ..."."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import __version__
from backend.ai.tools import build_registry
from backend.ai.tools.getting_started_tools import started_said
from backend.core.events import bus
from backend.services import setup_check, whats_new
from backend.services.weather import WeatherService, place_name

ROOT = Path(__file__).resolve().parents[1]
CHICAGO = {"name": "Chicago", "admin": "Illinois", "country": "United States", "latitude": 41.9, "longitude": -87.6, "timezone": "auto"}


@pytest.mark.parametrize("words, wanted", [
    ("what's new?", ("whats_new", {})), ("What’s new in this version?", ("whats_new", {})),
    ("show me what's new", ("whats_new", {})), ("what did the last update add", ("whats_new", {})),
    ("give me the tour", ("whats_new", {})), ("show me the new features", ("whats_new", {})),
    ("what's new in 2.4", ("whats_new", {"version": "2.4"})), ("Jarvis, what is new in version 2.4.1?", ("whats_new", {"version": "2.4.1"})),
    ("is everything set up?", ("check_setup", {})), ("check my setup", ("check_setup", {})),
    ("did I set everything up right?", ("check_setup", {})), ("what's left to set up", ("check_setup", {})),
    ("what's switched off?", ("check_setup", {})), ("am I all set up", ("check_setup", {})), ("is everything set up yet", ("check_setup", {})),
    ("my city is Chicago", ("weather_place", {"place": "Chicago"})), ("set my weather to Leeds, UK", ("weather_place", {"place": "Leeds, UK"})),
    ("use Portland, Oregon for my weather", ("weather_place", {"place": "Portland, Oregon"})),
])
def test_the_words(words, wanted):
    assert started_said(words) == wanted


@pytest.mark.parametrize("words", [
    "what's new for me?", "what's new in the news", "what's new with Sam", "any new emails?", "what's new with you", "is the printer set up",
    "set up my Spotify", "use Chrome", "use the red one", "what's new since your last release?", "turn off the weather", "is the oven off",
])
def test_other_things_are_left_alone(words):
    assert started_said(words) is None


async def test_they_reach_the_tools():
    """Through the same door as everything said, before the matchers that used to have these words."""
    from backend.ai.tools.assist_phrases import assist_said

    for words, tool in (("what's new?", "whats_new"), ("is everything set up?", "check_setup"), ("my city is Chicago", "weather_place"),
                        ("is everything working?", "run_diagnostics"), ("what's new for me?", "new_for_me")):
        assert (await assist_said(words, {}))[0] == tool, words


# -- the tour --------------------------------------------------------------------------------------------------
def _guide(tmp_path, text):
    (tmp_path / "docs").mkdir(exist_ok=True)
    (tmp_path / "docs" / "WHAT-JARVIS-CAN-DO.md").write_text(text, encoding="utf-8")
    return tmp_path


async def test_one_short_sentence_each_and_only_words_that_do_something(tmp_path):
    root = _guide(tmp_path, "## New in 9.1\n\n- **Show mode**: hides **your things**. And more.\n"
                            "- **The diagram**: a drawing. Press “Save as a picture”, or say “show me how you work”.\n"
                            "- **Timers**: they stay. Say “bloop the florble”.\n\n## New in 9.0\n\n- **Old**: gone.\n")
    got = await whats_new.tour(root, "9.1.0")
    assert got["version"] == "9.1" and [i["name"] for i in got["items"]] == ["Show mode", "The diagram", "Timers"]
    assert got["items"][0] == {"name": "Show mode", "what": "hides your things.", "say": ""}
    assert got["items"][1]["say"] == "show me how you work"                    # not the button's name
    assert got["items"][2]["say"] == ""                                        # nothing JARVIS has a command for
    assert await whats_new.tour(tmp_path / "nowhere", "9.1.0") == {"version": "9.1.0", "items": []}


async def test_this_versions_tour():
    """What ships: each thing has a name and one sentence short enough for the card."""
    got = await whats_new.tour(ROOT, __version__)
    assert got["items"] and got["version"] == ".".join(__version__.split(".")[:2])
    assert not [i["name"] for i in got["items"] if not i["what"] or len(i["what"]) > 260 or "**" in i["what"]]


class _Screens:
    client_count = 1


async def _said(heard, registry, tool, arguments=None):
    heard.clear()
    return await registry.dispatch(tool, arguments or {})


async def test_the_tour_opens_where_there_is_a_screen(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, **_k: opened.append((name, data)))
    short = ".".join(__version__.split(".")[:2])
    root = _guide(tmp_path, f"## New in {short}\n\n- **One**: a thing.\n- **Two**: more.\n\n## New in 1.0\n\n- **Old**: gone.\n")
    hub = _Screens()
    registry = build_registry({"hub": hub, "self_release": SimpleNamespace(root=root)})
    done = await registry.dispatch("whats_new", {})
    assert done.ok and "2 new things" in done.message and ("ui.open_panel", {"panel": "whatsnew"}) in opened
    opened.clear()
    older = await registry.dispatch("whats_new", {"version": "1.0"})          # an older list is read, not shown as this one
    assert "Old" in older.message and ("ui.open_panel", {"panel": "whatsnew"}) not in opened
    assert not (await registry.dispatch("whats_new", {"version": "7.7"})).ok
    hub.client_count = 0
    assert "**One**: a thing." in (await registry.dispatch("whats_new", {})).message


# -- is everything set up? -------------------------------------------------------------------------------------
class _Store:
    def __init__(self, **kept):
        self.kept = kept

    async def get(self, key, default=None):
        return self.kept.get(key, default)

    async def set(self, key, value, actor=""):
        self.kept[key] = value

    async def patch(self, key, changes, actor=""):
        self.kept[key] = {**(self.kept.get(key) or {}), **changes}


class _Ollama:
    host = "http://127.0.0.1:11434"
    default_model = "qwen2.5:latest"

    def __init__(self, models=("qwen2.5:latest",)):
        self.have = list(models)

    async def models(self):
        return self.have

    async def resolve_for(self, _purpose):
        return self.have[0]


def _orchestrator(up=("ollama",), models=("qwen2.5:latest",)):
    async def status():
        return {name: {"available": name in up} for name in ("anthropic", "ollama")}
    return SimpleNamespace(providers={"ollama": _Ollama(models)}, provider_status=status,
                           _provider_order=lambda: ["anthropic", "ollama"] if "anthropic" in up else ["ollama"])


def _hotword(**now):
    return SimpleNamespace(status=lambda: {"available": True, "running": True, "phase": "listening", "held": False, "auto_paused": "",
                                           "heard_anything": True, "detail": "", **now})


async def _look(**services):
    services.setdefault("settings_store", _Store(voice={"enabled": True, "wake_word_enabled": True}))
    looked = await setup_check.look(services)
    return {i["id"]: i for i in looked["items"]}, looked


async def test_the_ai(monkeypatch):
    from backend.services import local_ai

    found, _ = await _look(orchestrator=_orchestrator())
    assert found["ai"]["state"] == "ok" and "qwen2.5" in found["ai"]["say"]
    found, _ = await _look(orchestrator=_orchestrator(up=("anthropic",)))
    assert found["ai"]["state"] == "ok" and "internet" in found["ai"]["say"]
    found, _ = await _look(orchestrator=_orchestrator(models=()))
    assert found["ai"]["state"] == "problem" and "no AI model" in found["ai"]["say"]
    monkeypatch.setattr(local_ai, "programs", lambda: [["ollama", "serve"]])
    found, _ = await _look(orchestrator=_orchestrator(up=()))
    assert found["ai"]["fix"]["label"] == "Start it" and found["ai"]["_do"]["tool"] == "start_ollama"
    monkeypatch.setattr(local_ai, "programs", lambda: [])
    found, _ = await _look(orchestrator=_orchestrator(up=()))
    assert found["ai"]["state"] == "problem" and "fix" not in found["ai"] and found["ai"]["open"]["panel"] == "models"


@pytest.mark.parametrize("now, state, word", [
    ({}, "ok", "Say"), ({"running": False, "available": False}, "off", "isn't installed"),
    ({"held": True}, "off", "paused"), ({"phase": "error", "detail": "No microphone."}, "problem", "No microphone"),
    ({"heard_anything": False}, "problem", "hasn't given a sound"), ({"running": False, "auto_paused": "a call"}, "ok", "Say"),
])
async def test_the_microphone(now, state, word):
    found, _ = await _look(hotword=_hotword(**now))
    assert found["wake"]["state"] == state and word in found["wake"]["say"]


async def test_whats_off_says_how_and_the_button_goes_through_the_tool():
    store = _Store(voice={"enabled": False, "wake_word_enabled": False}, notifications={"enabled": False})
    asked = []

    async def dispatch(tool, arguments):
        asked.append((tool, arguments))
        return SimpleNamespace(ok=True, message="Done.")
    services = {"settings_store": store, "hotword": _hotword(running=False), "registry": SimpleNamespace(dispatch=dispatch)}
    found, looked = await _look(**services)
    assert [found[i]["state"] for i in ("speaking", "wake", "notifications")] == ["off"] * 3
    assert "_do" in found["wake"] and all("_do" not in i for i in setup_check.shown(looked)["items"])
    for id_, setting in (("speaking", "voice replies"), ("wake", "wake word"), ("notifications", "notifications")):
        assert (await setup_check.fix(services, id_))["ok"]
        assert asked[-1] == ("change_setting", {"setting": setting, "value": "on"})
    store.kept["voice"] = {"enabled": True}
    with pytest.raises(KeyError):                               # on since: the button that's gone does nothing
        await setup_check.fix(services, "speaking")


async def test_the_settings_it_names_are_real():
    """Each "Turn it on" changes what the line looks at."""
    from backend.ai.tools.control_tools import apply

    store = _Store(voice={"enabled": False, "wake_word_enabled": False}, notifications={"enabled": False})
    for name in ("voice replies", "wake word", "notifications"):
        assert (await apply(store, name, "on"))[0], name
    assert store.kept["voice"] == {"enabled": True, "wake_word_enabled": True} and store.kept["notifications"]["enabled"] is True


async def test_connected_or_not():
    async def yes():
        return True

    async def devices():
        return [{"id": "1"}]
    found, looked = await _look(
        email=SimpleNamespace(connected=True), spotify=SimpleNamespace(connected=yes, limited=lambda: None),
        devices=SimpleNamespace(list=devices), web_push=SimpleNamespace(devices=devices))
    assert all(found[i]["state"] == "ok" for i in ("email", "spotify", "phone")) and looked["said"].startswith("Yes, everything is set up")
    found, looked = await _look(email=SimpleNamespace(connected=False), spotify=SimpleNamespace(connected=yes, limited=lambda: {"wait": "2 hours"}))
    assert found["email"]["open"]["panel"] == "email" and found["spotify"]["state"] == "problem" and "2 hours" in found["spotify"]["say"]
    assert looked["items"][0]["id"] == "spotify" and "This needs a look: Spotify" in looked["said"]      # what's wrong comes first


async def test_one_that_cant_be_looked_at_isnt_shown():
    async def broken():
        raise RuntimeError("no")
    found, _ = await _look(spotify=SimpleNamespace(connected=broken), email=SimpleNamespace(connected=True))
    assert "spotify" not in found and "email" in found


async def test_the_switches_of_the_public_copy(monkeypatch):
    from backend.services import how_it_works

    async def listed():
        return [{"label": "Delete files", "enabled": False}, {"label": "Read files", "enabled": True}]
    permissions = SimpleNamespace(list=listed)
    monkeypatch.setattr(how_it_works, "all_granted", lambda: False)
    found, _ = await _look(permissions=permissions)
    assert found["allowed"]["state"] == "off" and "1 things" not in found["allowed"]["say"] and "delete files" in found["allowed"]["say"]
    monkeypatch.setattr(how_it_works, "all_granted", lambda: True)          # nothing to switch there
    assert "allowed" not in (await _look(permissions=permissions))[0]


async def test_in_words_without_a_screen(monkeypatch):
    opened = []
    monkeypatch.setattr(bus, "publish", lambda name, data=None, **_k: opened.append((name, data)))
    hub = _Screens()
    registry = build_registry({"hub": hub, "settings_store": _Store(voice={"enabled": False}), "email": SimpleNamespace(connected=True)})
    shown = await registry.dispatch("check_setup", {})
    assert ("ui.open_panel", {"panel": "setupcheck"}) in opened and "on the screen" in shown.message
    hub.client_count = 0
    said = (await registry.dispatch("check_setup", {})).message
    assert "– **Talking back**" in said and "✓ **Email**" in said


# -- the city ----------------------------------------------------------------------------------------------------
async def test_my_city_is_remembered_and_used():
    store = _Store()
    weather = WeatherService(SimpleNamespace(WEATHER_LOCATION=""), store)

    async def geocode(place):
        return CHICAGO if "chicago" in place.lower() else None
    weather.geocode = geocode
    found, _ = await _look(weather=weather)
    assert found["weather"]["state"] == "off" and found["weather"]["fix"]["ask"]
    assert "my city is" in (await weather.current())["message"]
    registry = build_registry({"weather": weather, "settings_store": store})
    with pytest.raises(ValueError):
        await setup_check.fix({"weather": weather, "registry": registry, "settings_store": store}, "weather", "  ")
    assert (await setup_check.fix({"weather": weather, "registry": registry, "settings_store": store}, "weather", "Chicago"))["ok"]
    assert await weather.place() == "Chicago, Illinois" and await weather._resolve_location(None) == CHICAGO
    assert (await _look(weather=weather))[0]["weather"]["state"] == "ok"
    missed = await registry.dispatch("weather_place", {"place": "Nowhereville"})
    assert not missed.ok and "couldn't find" in missed.message and await weather.place() == "Chicago, Illinois"
    assert place_name({"name": "Singapore", "admin": "", "country": "Singapore"}) == "Singapore"
