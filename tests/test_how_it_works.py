"""2.5: the diagram of how JARVIS works, for showing to people who have never used it."""
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools.how_it_works_tools import how_said
from backend.ai.tools.checklist_tools import checklist_said
from backend.services import how_it_works as how
from backend.services.how_it_works import ANY_COPY, STEPS, facts_now, in_words, picture, spoken

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                                reason="needs node and an installed frontend (npm install --prefix frontend)")

HOME = {**ANY_COPY, "ai": "here", "hearing": "here", "voice": "online", "tools": 463}
CLOUD = {**HOME, "ai": "online", "ai_name": "OpenAI", "hearing": "browser"}
QUIET = {**HOME, "voice": "off", "memory": False, "asks": False, "wake_word": False}


def step(shown, key):
    return next(s for s in shown["steps"] if s["id"] == key)


# -- asking for it --------------------------------------------------------------
@pytest.mark.parametrize("said", [
    "how do you work?", "How does JARVIS work", "hey jarvis, show me how you work", "show my friends how you work",
    "show my mum and dad how jarvis works", "show regular people a diagram of how you work",
    "can you show people how you work please", "draw a picture of how JARVIS works", "explain to my mum how you work",
    "what happens when I ask you something?", "show us how you actually work", "give me a simple diagram of how you work",
    "open how JARVIS works", "open how it works", "explain yourself", "Jarvis, explain yourself to my mum", "show them how you work"])
def test_it_opens_when_asked_how_jarvis_works(said):
    assert how_said(said) == ("show_how_it_works", {})


@pytest.mark.parametrize("said", [
    "how does a car work", "how do you work out a percentage", "show me how my reminders code works", "how do you work with Spotify",
    "show me how it works", "how did you work that out", "what happens when I ask for a refund", "draw a diagram of how a car works",
    "show me a diagram", "how does the weather work", ""])
def test_other_questions_are_left_alone(said):
    assert how_said(said) is None


async def test_it_is_reached_without_the_ai():
    from backend.ai.tools.assist_phrases import assist_said

    assert await assist_said("show my friends how you work", None) == ("show_how_it_works", {})


# -- what it says ------------------------------------------------------------------
def test_the_steps_are_in_order_and_in_everyday_words():
    for facts in (ANY_COPY, HOME, CLOUD, QUIET):
        shown = picture(facts)
        assert tuple(s["id"] for s in shown["steps"]) == STEPS
        assert [s["number"] for s in shown["steps"]] == [1, 2, 3, 4, 5, 6]
        everything = json.dumps(shown)
        # Words that mean nothing to somebody who has never used it.
        for jargon in ("LLM", "API", "backend", "Ollama", "token", "prompt", "local model", "permission", "query", "Whisper",
                       "TTS", "server", "None", "confirmation"):
            assert jargon not in everything, jargon
        assert all(s["title"] and s["short"] and s["detail"].endswith(".") for s in shown["steps"])


def test_where_the_ai_runs_is_said_as_it_is():
    here, online = step(picture(HOME), "understand"), step(picture(CLOUD), "understand")
    assert here["online"] is None and "your words stay here" in here["detail"]
    assert online["online"]["short"] == "OpenAI" and "That AI, from OpenAI, runs on a company's computers, so your words are sent there" in online["detail"]
    assert "stay here" not in online["detail"]
    # What it remembers goes along to an online AI: that's said too.
    assert "sent to the online AI" in picture(CLOUD)["memory"]["detail"]
    assert "online AI" not in picture(HOME)["memory"]["detail"]
    assert "thinking" in picture(CLOUD)["sums_up"] and "thinking" not in picture(HOME)["sums_up"]
    assert "What it remembers goes along" in picture(CLOUD)["sums_up"] and "goes along" not in picture(HOME)["sums_up"]
    assert "goes along" not in picture({**CLOUD, "memory": False})["sums_up"]


def test_where_a_voice_goes_is_said_as_it_is():
    assert "isn't sent anywhere" in step(picture(HOME), "hear")["detail"] and step(picture(HOME), "hear")["online"] is None
    browser = step(picture(CLOUD), "hear")
    assert "sending the sound" in browser["detail"] and browser["online"]
    assert "Microsoft" in step(picture(HOME), "answer")["detail"]
    assert step(picture(QUIET), "answer")["online"] is None and step(picture(QUIET), "answer")["short"] == "On the screen"


def test_nothing_uses_the_internet_only_when_that_is_true():
    assert picture({**QUIET})["sums_up"].startswith("Everything happens on this PC, except")
    assert not picture(HOME)["sums_up"].startswith("Everything")
    assert "its voice" in picture(HOME)["sums_up"]


def test_switched_off_things_are_said_to_be_off():
    shown = picture(QUIET)
    assert shown["memory"]["on"] is False and "switched off" in shown["memory"]["detail"]
    assert "deleting a file" not in step(shown, "check")["detail"]       # it doesn't ask about that here
    assert "Sending an email always waits" in step(shown, "check")["detail"]
    assert "Say its name" not in step(shown, "you")["detail"]
    asleep = step(picture({**HOME, "ai_up": False}), "understand")["detail"]
    assert "isn't answering right now" in asleep


# -- a request, followed through --------------------------------------------------------
def test_there_is_a_button_for_it_where_people_look():
    """In About, in Settings and, in the copy that has one, on the first-run screen."""
    there = {"panels/SelfPanel.tsx": True, "Panels.tsx": True, "SetupScreen.tsx": False}
    for name, must in there.items():
        file = ROOT / "frontend" / "src" / "components" / name
        if must or file.exists():
            text = file.read_text(encoding="utf-8")
            assert "setPanel('howitworks')" in text and "How JARVIS works" in text, name


def test_deleting_everything_stops_at_the_check():
    stopped = {e["id"]: e for e in picture(HOME)["examples"]}["delete"]
    assert stopped["stops"] and stopped["waits"] == ["check"] and stopped["skips"] == ["do"] and not stopped["off"]
    assert "stops here" in stopped["steps"]["check"] and "Nothing is deleted" in stopped["steps"]["do"]
    assert "trash" in stopped["note"]                                  # delete_file moves things there: ai/tools/file_tools.py
    from backend.ai.tools import build_registry

    tool = build_registry({}).get("delete_file")
    assert str(tool.risk) == "high" and "recoverable trash" in tool.description and tool.permission == "files.delete"
    # Where asking first is off, it isn't said to ask.
    loose = {e["id"]: e for e in picture(QUIET)["examples"]}["delete"]
    assert not loose["stops"] and loose["waits"] == [] and loose["skips"] == [] and "wouldn't wait" in loose["steps"]["check"]
    # And where the switch is off, that's what stops it.
    off = {e["id"]: e for e in picture({**HOME, "allowed": {"delete": False}})["examples"]}["delete"]
    assert off["off"] and not off["stops"] and "asks for a yes" in off["note"]


def test_the_switches_are_only_there_when_they_are():
    """The owner's own copy has everything allowed and no switches: the picture mustn't promise them."""
    assert "on/off switch" in step(picture(HOME), "check")["detail"]
    allowed = step(picture({**HOME, "switches": False}), "check")["detail"]
    assert "switch" not in allowed and "has allowed them" in allowed and "wait for a yes first" in allowed


def test_more_detail_says_only_what_is_counted():
    rich = picture({**HOME, "ask_first": 49, "requests": 300, "groups": [["files and folders", 47], ["email", 9]], "sealed": True})
    assert "49 of its 463 tools wait for a yes." in step(rich, "check")["more"]
    assert "Among them: 47 for files and folders and 9 for email." in step(rich, "do")["more"]
    assert "locked with a key" in rich["memory"]["more"][0] and "locked" not in picture(HOME)["memory"]["more"][0]
    assert [n["value"] for n in rich["numbers"]] == [463, 49, 300]
    plain = picture(ANY_COPY)
    assert plain["numbers"] == [] and all(s["more"] for s in plain["steps"]) and "0 " not in json.dumps([s["more"] for s in plain["steps"]])
    assert not any("wake" in line or "its name" in line for line in step(picture(QUIET), "hear")["more"])


async def test_the_counts_come_from_the_tools_there_are():
    from backend.ai.tools import build_registry

    registry = build_registry({})
    facts = await facts_now({**services(), "registry": registry})
    assert facts["tools"] == len(registry.names()) and 20 < facts["ask_first"] < facts["tools"]
    assert 100 < facts["requests"] <= facts["tools"] and len(facts["groups"]) == 5 and facts["groups"][0][1] >= facts["groups"][-1][1]
    from backend.core import permissions

    assert facts["switches"] is (not permissions.ALL_GRANTED)


def test_the_examples_are_what_really_happens():
    from backend.ai.tools.registry import ALWAYS_ASK
    from backend.services.live_lookup import needs_live_lookup

    by = {e["id"]: e for e in how.EXAMPLES}
    # "Knows it by heart": matched without the AI.
    assert checklist_said(by["list"]["say"]) == (by["list"]["tool"], {"items": ["milk"], "checklist": "shopping"})
    assert not by["list"]["ai"] and all(by[k]["ai"] for k in ("weather", "email", "question", "delete"))
    # "Nothing goes out until somebody says yes", whatever the settings are.
    assert by["email"]["tool"] in ALWAYS_ASK
    # Answered from what the AI learned: nothing is looked up.
    assert not needs_live_lookup(by["question"]["say"])


def test_an_example_uses_the_internet_where_this_copy_does():
    home = {e["id"]: e for e in picture(HOME)["examples"]}
    assert home["list"]["online"] == ["answer"]                            # only the voice
    assert home["weather"]["online"] == ["do", "answer"]
    assert home["question"]["skips"] == ["do"] and home["email"]["waits"] == ["check"]
    cloud = {e["id"]: e for e in picture(CLOUD)["examples"]}
    assert cloud["list"]["online"] == ["hear", "answer"]                   # no AI needed, so nothing is sent to it
    assert cloud["question"]["online"] == ["hear", "understand", "answer"]
    for shown in (picture(HOME), picture(CLOUD), picture(QUIET)):
        there = {s["id"] for s in shown["steps"] if s["online"]}
        for example in shown["examples"]:
            assert set(example["online"]) <= there and set(example["steps"]) == set(STEPS)


def test_an_example_that_would_not_work_here_says_so():
    shown = picture({**HOME, "allowed": {"weather": False, "email": True}, "email": False})
    by = {e["id"]: e for e in shown["examples"]}
    assert "email account" in by["email"]["note"] and not by["list"]["note"]
    # It stops at the check, all the way through: nothing on the way may say it goes ahead.
    weather = by["weather"]
    assert "switched off here" in weather["steps"]["check"] and "goes ahead" not in json.dumps(weather)
    assert weather["off"] and not by["list"]["off"] and weather["skips"] == ["do"] and "do" not in weather["online"] and "degrees" not in weather["steps"]["answer"]
    assert "switch it on" in weather["note"]
    mail = {e["id"]: e for e in picture({**HOME, "allowed": {"email": False}})["examples"]}["email"]
    assert mail["waits"] == [] and "yes" not in mail["steps"]["check"]
    assert [e["id"] for e in picture(HOME)["examples"] if e["note"]] == ["delete"]


# -- the facts ---------------------------------------------------------------------------
def services(**changes):
    class Store:
        async def get(self, key, default=None):
            return {"voice": changes.get("voice_settings", {"enabled": True, "tts_engine": "edge"})}.get(key, default)

        def get_cached(self, key, default=None):
            return default

    class Voice:
        async def _packages(self, quick=False):
            return True, changes.get("whisper", True)

    class Confirmations:
        async def needs_confirmation(self, risk):
            return changes.get("asks", True)

    class Memory:
        async def enabled(self):
            return changes.get("memory", True)

    tools = {"add_to_checklist": "", "weather": "web.fetch", "send_email": "email.send"}
    return {
        "orchestrator": changes.get("orchestrator") or SimpleNamespace(_provider_order=lambda: ["ollama"], _provider_health={"ollama": True}),
        "settings_store": Store(), "voice": Voice(), "confirmations": Confirmations(), "memory": Memory(),
        "hotword": SimpleNamespace(status=lambda: {"running": changes.get("wake", False), "local_commands": True}),
        "registry": SimpleNamespace(names=lambda: ["a"] * 12, get=lambda n: SimpleNamespace(permission=tools[n]) if n in tools else None),
        "permissions": SimpleNamespace(allowed=lambda key: key not in changes.get("off", ())),
        "email": SimpleNamespace(connected=changes.get("email", False), address="sam@example.com"),
    }


async def test_the_facts_are_read_from_this_copy():
    facts = await facts_now(services())
    assert facts["ai"] == "here" and facts["ai_up"] and facts["hearing"] == "browser" and facts["voice"] == "online"
    assert facts["tools"] == 12 and facts["allowed"] == {"weather": True, "email": True} and facts["email"] is False
    facts = await facts_now(services(wake=True, off=("email.send",), email=True, memory=False, asks=False,
                                     voice_settings={"enabled": False}))
    assert facts["hearing"] == "here" and facts["allowed"]["email"] is False and facts["email"] and not facts["memory"]
    assert facts["voice"] == "off" and facts["asks"] is False


async def test_an_online_ai_is_never_called_local():
    claude = SimpleNamespace(_provider_order=lambda: ["anthropic", "ollama"], _provider_health={})
    facts = await facts_now(services(orchestrator=claude))
    assert facts["ai"] == "online" and facts["ai_name"] == "Anthropic (Claude)"
    # A provider this copy has no name for is still an online one.
    other = SimpleNamespace(_provider_order=lambda: ["cloud"], _provider_health={"cloud": False})
    facts = await facts_now(services(orchestrator=other))
    assert facts["ai"] == "online" and facts["ai_up"] is False
    assert "company's computers" in step(picture(facts), "understand")["detail"]


async def test_the_online_ai_is_named_but_never_an_address_of_your_own():
    pytest.importorskip("backend.ai.cloud", reason="this copy only has local AI")
    chosen = {"provider": "openai", "model": "x"}
    orchestrator = SimpleNamespace(_provider_order=lambda: ["cloud", "ollama"], _provider_health={}, cloud_config=lambda: chosen)
    facts = await facts_now(services(orchestrator=orchestrator))
    assert facts["ai"] == "online" and facts["ai_name"] == "OpenAI"
    chosen.update(provider="custom", base_url="https://ai.example.com/v1")
    shown = await how.now(services(orchestrator=orchestrator))
    assert step(shown, "understand")["online"]["short"] == "a company's computers" and "example.com" not in json.dumps(shown)


async def test_it_still_works_with_nothing_started():
    shown = await how.now({})
    assert [s["id"] for s in shown["steps"]] == list(STEPS) and "isn't answering" in step(shown, "understand")["detail"]


async def test_nothing_about_the_owner_is_in_it():
    everything = json.dumps(await how.now(services(email=True, wake=True)))
    assert "example.com" not in everything and "@" not in everything
    assert not re.search(r"\d+\.\d+\.\d+|https?:|[A-Z]:\\\\|localhost", everything)


# -- the tool ----------------------------------------------------------------------------
def tool(**extra):
    from backend.ai.tools import how_it_works_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    registry = ToolRegistry(ToolContext(**{**services(), **extra}))
    how_it_works_tools.register(registry)
    return registry


async def test_it_opens_on_the_screen(monkeypatch):
    from backend.ai.tools import how_it_works_tools

    sent = []
    monkeypatch.setattr(how_it_works_tools.bus, "publish", lambda name, data, **_: sent.append(data) if name == "ui.open_panel" else None)
    result = await tool(hub=SimpleNamespace(client_count=1)).dispatch("show_how_it_works", {})
    assert result.ok and result.message == spoken() and sent == [{"panel": "howitworks"}]
    assert len(spoken()) < 300                                              # it's said out loud


@pytest.mark.parametrize("said", ["show me how you work", "open how JARVIS works", "show me how it works"])
def test_the_shortcut_for_panels_leaves_it_to_its_own_tool(said):
    """It said "Opening How JARVIS works." and, without a screen, only that there was none. And "show me how it
    works" in the middle of a talk about something else isn't about JARVIS."""
    from backend.ai.orchestrator import Orchestrator

    for screens in (0, 1):
        hub = SimpleNamespace(client_count=screens)
        fake = SimpleNamespace(registry=SimpleNamespace(context={"hub": hub}))
        assert Orchestrator._open_or_close(fake, said) is None


async def test_without_a_screen_it_is_explained_instead(monkeypatch):
    from backend.ai.tools import how_it_works_tools

    sent = []
    monkeypatch.setattr(how_it_works_tools.bus, "publish", lambda name, data, **_: sent.append(name) if name == "ui.open_panel" else None)
    result = await tool(hub=SimpleNamespace(client_count=0)).dispatch("show_how_it_works", {})
    assert result.ok and not sent and "on your screen" not in result.message
    for title in ("1. **You ask.**", "6. **It answers.**", "**It remembers.**"):
        assert title in result.message


async def test_asked_from_discord_it_is_explained_there(monkeypatch):
    """Somebody on Discord can't see the PC's screen, so nothing opens on it either."""
    from backend.ai.tools import how_it_works_tools
    from backend.security import context as security_context

    sent = []
    monkeypatch.setattr(how_it_works_tools.bus, "publish", lambda name, data, **_: sent.append(name) if name == "ui.open_panel" else None)
    monkeypatch.setattr(security_context, "device_key", lambda: "discord")
    result = await tool(hub=SimpleNamespace(client_count=1)).dispatch("show_how_it_works", {})
    assert result.ok and not sent and "**It understands.**" in result.message and len(result.message) < 2000     # one Discord message


def test_the_words_alone_tell_the_whole_story():
    text = in_words(picture(HOME))
    assert text.count("\n") > 8 and all(s["detail"] in text for s in picture(HOME)["steps"])


def test_the_screen_knows_it_by_that_name():
    from backend.ai.tools.ui_tools import PANELS, which_panel

    assert which_panel("how it works", exact=True) == "howitworks" and which_panel("how you work", exact=True) == "howitworks"
    assert which_panel("jarvis itself", exact=True) == "self"
    assert "howitworks" in PANELS
    store = (FRONTEND / "src" / "state" / "store.ts").read_text(encoding="utf-8")
    assert "event.data.panel === 'howitworks'" in store and "panel === 'howitworks' ? { howItWorks: true }" in store
    for rel in ("components/Sidebar.tsx", "components/Palette.tsx"):
        assert "key: 'howitworks'" in (FRONTEND / "src" / rel).read_text(encoding="utf-8"), rel


def test_the_view_only_reads():
    """Following a request is only shown: the view must never send or run anything."""
    text = (FRONTEND / "src" / "components" / "HowItWorks.tsx").read_text(encoding="utf-8")
    assert re.findall(r"api\.(\w+)", text) == ["get"] and ".send(" not in text and "fetch(" not in text
    assert "requestAnimationFrame(" not in text and "onFrame(" in text


# -- the drawing ---------------------------------------------------------------------------
def _script():
    spec = importlib.util.spec_from_file_location("draw_how_it_works", ROOT / "scripts" / "draw_how_it_works.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@NEEDS_NODE
def test_the_drawing(tmp_path):
    everything_online = {**CLOUD, "ai_name": "Anthropic (Claude)", "ai_up": False}
    pictures = {"any copy": picture(ANY_COPY), "at home": picture(HOME), "online": picture(everything_online), "quiet": picture(QUIET)}
    words = tmp_path / "pictures.json"
    words.write_text(json.dumps(pictures), encoding="utf-8")
    ran = subprocess.run(["node", str(FRONTEND / "src" / "lib" / "howItWorks.test.cjs"), str(_script().compiled(tmp_path)), str(words)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr


@NEEDS_NODE
def test_the_picture_in_the_guides_is_up_to_date(tmp_path):
    script = _script()
    assert script.drawn(tmp_path) == script.PICTURE.read_bytes().decode("utf-8").replace("\r\n", "\n"), \
        "run: python scripts/draw_how_it_works.py"
