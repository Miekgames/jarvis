"""3.0, the owner's ideas 83-90 ("Add all 8"): the audio switcher, the screen recorder, read it to me, tab control,
phone alerts on the PC, the Downloads cleaner, quick search and live scores.

Nothing here touches the real PC: no real sound devices, Bluetooth, screen, browser, Downloads folder,
notifications or network. Every one of them is a stand-in.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools.registry import ToolContext, ToolRegistry

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _tools(module, **services):
    registry = ToolRegistry(ToolContext(**services))
    module.register(registry)
    return registry


async def _call(registry, name, **args):
    return await registry.get(name).handler(registry.context, **args)


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class Store:
    def __init__(self, **kept):
        self.kept = dict(kept)

    async def get(self, key, default=None):
        return self.kept.get(key, default)

    async def set(self, key, value, **_):
        self.kept[key] = value


class Asks:
    def __init__(self, answer: bool):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


# ===================================================================================================================
# 89: quick search
# ===================================================================================================================
@pytest.mark.parametrize("said,site,words", [
    ("search YouTube for lo-fi beats", "youtube", "lo-fi beats"),
    ("Jarvis, look up air fryers on Amazon", "amazon", "air fryers"),
    ("search wikipedia for the roman empire", "wikipedia", "the roman empire"),
    ("google the weather in Rome", "google", "the weather in Rome"),
    ("youtube how to tie a tie", "youtube", "how to tie a tie"),
    ("do a reddit search for mechanical keyboards", "reddit", "mechanical keyboards"),
    ("search github for markdown editors please", "github", "markdown editors"),
])
def test_quick_search_words(said, site, words):
    from backend.ai.tools.quick_search_tools import quick_search_said

    assert quick_search_said(said) == ("quick_search", {"site": site, "words": words})


@pytest.mark.parametrize("said", ["search youtube for lofi in your browser", "google it", "search for flights to denver",
                                  "youtube", "what's on youtube"])
def test_not_quick_search(said):
    from backend.ai.tools.quick_search_tools import quick_search_said

    assert quick_search_said(said) is None


def test_quick_search_opens_the_results_in_the_owners_browser():
    from backend.ai.tools import quick_search_tools as q

    assert q.results_address("youtube", "lo-fi  beats") == "https://www.youtube.com/results?search_query=lo-fi+beats"
    assert q.results_address("google maps", "pizza near me") == "https://www.google.com/maps/search/pizza%20near%20me"
    assert q.results_address("myspace", "x") is None
    opened = []
    registry = _tools(q, open_site=lambda url: (opened.append(url), {"ok": True})[1])
    done = _run(_call(registry, "quick_search", site="amazon", words="wall decor"))
    assert done.ok and opened == ["https://www.amazon.com/s?k=wall+decor"]
    assert "Amazon results for “wall decor” are open" in done.message
    failed = _run(_call(_tools(q, open_site=lambda url: {"ok": False, "message": "No browser."}), "quick_search",
                        site="youtube", words="x"))
    assert not failed.ok and failed.message == "No browser."
    # before the old "search Amazon for ..." (JARVIS's own browser), which "... in your browser" still reaches
    source = _read("backend/ai/tools/assist_phrases.py")
    assert source.index("quick_search_said, ") < source.index("browser_said,")


# ===================================================================================================================
# 83: the audio switcher
# ===================================================================================================================
@pytest.fixture
def sound(monkeypatch):
    from backend.services import peripherals as p

    state = {"outputs": ["Speakers (Realtek(R) Audio)"], "default": "Speakers (Realtek(R) Audio)",
             "paired": [{"name": "Beats Studio Pro", "connected": False}], "connected": [], "switched": []}

    async def sound_devices(flow="output"):
        return {"devices": [{"name": n, "id": n, "default": n == state["default"]} for n in state["outputs"]],
                "default": state["default"]}

    async def bluetooth_devices():
        return state["paired"]

    async def set_sound_device(name, flow="output"):
        chosen = p.best_match(name, state["outputs"])
        if chosen is None:
            raise LookupError(f"There's no output device like “{name}”.")
        state["default"] = chosen
        state["switched"].append(chosen)
        return {"device": chosen, "switched": True, "flow": flow}

    async def bluetooth_connect(name, connect=True):
        chosen = p.best_match(name, [d["name"] for d in state["paired"]])
        if chosen is None:
            raise LookupError(f"No paired Bluetooth device like “{name}”.")
        state["connected"].append(chosen)
        state["outputs"].append(f"Headphones ({chosen})")          # Windows adds its speaker once it's connected
        return {"device": chosen, "connected": True, "changed": True, "audio": True}

    real_sleep = asyncio.sleep

    async def quick(_s):
        await real_sleep(0)

    from backend.ai.tools import sound_words

    monkeypatch.setitem(sound_words._SEEN, "at", -1e9)              # nothing kept from another test
    for name, fake in (("sound_devices", sound_devices), ("bluetooth_devices", bluetooth_devices),
                       ("set_sound_device", set_sound_device), ("bluetooth_connect", bluetooth_connect)):
        monkeypatch.setattr(p, name, fake)
    monkeypatch.setattr(asyncio, "sleep", quick)
    return state


@pytest.mark.parametrize("said,device", [
    ("switch to my beats", "beats"), ("Jarvis, switch to my Beats please", "Beats"),
    ("switch the sound to my headphones", "headphones"), ("play it through the speakers", "speakers"),
    ("use my beats for sound", "beats"), ("move the audio to my speakers", "speakers"),
])
def test_audio_switch_words(sound, said, device):
    from backend.ai.tools.sound_words import sound_match

    assert _run(sound_match(said)) == ("sound_output", {"device": device})


@pytest.mark.parametrize("said", ["switch to my work profile", "switch to the halloween theme", "move it to the left",
                                  "put it on my calendar", "play music on spotify", "switch to dark mode"])
def test_not_audio(sound, said):
    from backend.ai.tools.sound_words import sound_match

    assert _run(sound_match(said)) is None


def test_headphone_words_need_no_lookup(monkeypatch):
    from backend.ai.tools import sound_words
    from backend.services import peripherals as p

    async def never(*_a, **_k):
        raise AssertionError("looked the devices up")

    monkeypatch.setattr(p, "sound_devices", never)
    monkeypatch.setattr(p, "bluetooth_devices", never)
    assert _run(sound_words.sound_match("switch to my headphones")) == ("sound_output", {"device": "headphones"})
    assert _run(sound_words.sound_match("switch to the soundbar")) == ("sound_output", {"device": "soundbar"})


def test_where_the_sound_is(sound):
    from backend.ai.tools.sound_words import sound_match

    assert _run(sound_match("what am I playing through?")) == ("sound_output", {})


def test_a_paired_headset_is_connected_then_used(sound):
    from backend.ai.tools import computer_tools

    registry = _tools(computer_tools)
    done = _run(_call(registry, "sound_output", device="beats"))
    assert done.ok, done.message
    assert sound["connected"] == ["Beats Studio Pro"] and sound["default"] == "Headphones (Beats Studio Pro)"
    assert "Now playing through Headphones (Beats Studio Pro)" in done.message
    nothing = _run(_call(registry, "sound_output", device="airpods"))
    assert not nothing.ok and "no output device like" in nothing.message       # the honest "not found", unchanged


# ===================================================================================================================
# 87: phone alerts on the PC
# ===================================================================================================================
class Reader:
    def __init__(self, running=True):
        self.running, self.started = running, 0

    async def start(self):
        self.started += 1
        return {"running": self.running, "detail": "The 'Read desktop notifications' permission is off."}


def test_phone_alerts(monkeypatch):
    from backend.core import events
    from backend.services.phone_alerts import PhoneAlerts, from_phone

    assert from_phone("Phone Link") and from_phone("Your Phone") and not from_phone("Discord")
    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    store, reader = Store(), Reader()
    alerts = PhoneAlerts(store, reader)
    seen = SimpleNamespace(data={"app": "Phone Link", "title": "Sam", "body": "On my way"})
    _run(alerts._seen(seen))
    assert published == []                                          # off until turned on
    done = _run(alerts.turn(True))
    assert done["on"] and done["reading"] and store.kept["phone_alerts"] is True and reader.started == 1
    _run(alerts._seen(seen))
    _run(alerts._seen(SimpleNamespace(data={"app": "Discord", "title": "x", "body": "y"})))
    assert published == [("phone.alert", {"title": "Sam", "body": "On my way"})]
    off = _run(alerts.turn(False))
    assert not off["on"] and store.kept["phone_alerts"] is False
    honest = _run(PhoneAlerts(Store(), Reader(running=False)).turn(True))
    assert not honest["reading"] and "can't read this PC's notifications yet" in honest["said"]


@pytest.mark.parametrize("said,on", [("show my phone notifications on the screen", True),
                                     ("turn on phone alerts", True), ("stop showing my phone notifications", False),
                                     ("turn off phone notifications", False)])
def test_phone_alert_words(said, on):
    from backend.ai.tools.phone_alert_tools import phone_alert_said

    assert phone_alert_said(said) == ("phone_alerts", {"on": on})


def test_phone_alerts_pop_up_on_the_pc_only():
    store = _read("frontend/src/state/store.ts")
    case = store[store.index("case 'phone.alert':"):]
    case = case[:case.index("break;\n    }")]
    assert "JarvisNative" in case and "notify(" in case                # a toast, and not inside the iPhone app
    assert "phone_alerts" in _read("backend/container.py")


# ===================================================================================================================
# 88: the Downloads cleaner
# ===================================================================================================================
def _downloads(tmp_path: Path, now: float):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    old = now - 3 * 86400
    for name in ("photo.jpg", "report.pdf", "setup.exe", "song.mp3", "mystery.xyz", ".hidden.png", "~$draft.docx"):
        (folder / name).write_text("x", encoding="utf-8")
        os.utime(folder / name, (old, old))
    (folder / "big.zip.crdownload").write_text("x", encoding="utf-8")
    (folder / "new.png").write_text("x", encoding="utf-8")         # today's: left alone
    (folder / "Images").mkdir()
    (folder / "Images" / "photo.jpg").write_text("already here", encoding="utf-8")
    return folder


def test_downloads_sorted_and_put_back(tmp_path):
    from backend.services.downloads_tidy import DownloadsTidy

    now = time.time()
    folder = _downloads(tmp_path, now)
    store = Store()
    tidy = DownloadsTidy(store, folder=folder, keep=tmp_path / "last.json", now_s=lambda: now)
    planned = {(p.name, kind) for p, kind in tidy.plan()}
    assert planned == {("photo.jpg", "Images"), ("report.pdf", "Documents"), ("setup.exe", "Installers"),
                       ("song.mp3", "Audio")}
    done = _run(tidy.tidy())
    assert done["moved"] == 4 and not done["failed"]
    assert (folder / "Images" / "photo (2).jpg").exists()           # never over a file that's already there
    assert (folder / "Images" / "photo.jpg").read_text(encoding="utf-8") == "already here"
    assert (folder / "Installers" / "setup.exe").exists() and (folder / "mystery.xyz").exists()
    assert (folder / "new.png").exists() and (folder / "big.zip.crdownload").exists()
    assert store.kept["downloads_tidy"]["last"]["moved"] == 4
    back = _run(tidy.undo())
    assert back == {"back": 4, "left": 0, "none": False}
    assert all((folder / n).exists() for n in ("photo.jpg", "report.pdf", "setup.exe", "song.mp3"))
    assert not (folder / "Installers").exists() and (folder / "Images" / "photo.jpg").exists()
    assert _run(tidy.undo())["none"]


def test_downloads_weekly(tmp_path):
    from backend.services.downloads_tidy import DownloadsTidy

    now = time.time()
    folder = _downloads(tmp_path, now)
    moment = {"at": datetime(2026, 12, 27, 10, 5)}                   # a Sunday, just after 10 AM
    store = Store()
    tidy = DownloadsTidy(store, folder=folder, keep=tmp_path / "last.json", clock=lambda: moment["at"], now_s=lambda: now)
    assert not _run(tidy.tick())                                    # off until turned on
    _run(tidy.set(on=True))
    assert _run(tidy.tick()) and store.kept["downloads_tidy"]["last"]["why"] == "weekly"
    assert not _run(tidy.tick())                                    # once that day
    moment["at"] = datetime(2026, 12, 28, 10, 5)                     # Monday
    tidy._fired = ""
    assert not _run(tidy.tick())


@pytest.mark.parametrize("said,action", [("tidy my downloads every week", "on"), ("sort my downloads folder weekly", "on"),
                                         ("clean up my downloads", "now"), ("undo the downloads clean-up", "undo"),
                                         ("stop tidying my downloads", "off"), ("is the downloads cleaner on", "status")])
def test_downloads_words(said, action):
    from backend.ai.tools.downloads_tidy_tools import tidy_said

    assert tidy_said(said) == ("tidy_downloads", {"action": action})
    source = _read("backend/ai/tools/assist_phrases.py")
    assert source.index("tidy_said, loop_said") > 0                 # before "every week" makes it a repeating task


def test_downloads_tool_asks_first(tmp_path):
    from backend.ai.tools import downloads_tidy_tools
    from backend.services.downloads_tidy import DownloadsTidy

    now = time.time()
    folder = _downloads(tmp_path, now)
    tidy = DownloadsTidy(Store(), folder=folder, keep=tmp_path / "last.json", now_s=lambda: now)
    no = Asks(False)
    refused = _run(_call(_tools(downloads_tidy_tools, downloads_tidy=tidy, confirmations=no), "tidy_downloads",
                         action="now"))
    assert not refused.ok and (folder / "photo.jpg").exists() and "Sort 4 files" in no.asked[0]["summary"]
    done = _run(_call(_tools(downloads_tidy_tools, downloads_tidy=tidy, confirmations=Asks(True)), "tidy_downloads",
                      action="now"))
    assert done.ok and "sorted 4 files" in done.message and not (folder / "photo.jpg").exists()
    on = _run(_call(_tools(downloads_tidy_tools, downloads_tidy=tidy), "tidy_downloads", action="on"))
    assert on.ok and "Sundays at 10:00 AM" in on.message


# ===================================================================================================================
# 85: read it to me
# ===================================================================================================================
ARTICLE = ("Home\nNews\nSign in\n" + "\n".join(
    f"Paragraph {n} of the story goes on for a while, with enough words in it to be prose." for n in range(30))
    + "\nShare\nCookie settings\n")


class Extension:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    async def ask(self, op, **args):
        self.asked.append((op, args))
        answer = self.answers.get(op)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.mark.parametrize("said,args", [("read it to me", {}), ("read this article out loud", {}),
                                       ("Jarvis, read me the page I'm on", {}),
                                       ("read example.com/story to me", {"address": "example.com/story"})])
def test_read_words(said, args):
    from backend.ai.tools.read_aloud_tools import read_said

    assert read_said(said) == ("read_aloud", args)


def test_read_it_to_me(monkeypatch):
    from backend.ai.tools import read_aloud_tools as r
    from backend.core import events

    text = r.readable(ARTICLE)
    assert "Sign in" not in text and "Cookie settings" not in text and text.count("Paragraph") == 30
    parts = r.parts_of(text)
    assert len(parts) > 1 and all(len(p) <= r.PART_CHARS + 120 for p in parts)
    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    page = {"title": "The story", "url": "https://example.com/story", "text": ARTICLE}
    done = _run(_call(_tools(r, browser_extension=Extension({"page_text": page})), "read_aloud"))
    assert done.ok and done.message.startswith("📖 Reading “The story” out loud")
    kind, data = published[-1]
    assert kind == "read.aloud" and data["parts"] == parts and data["title"] == "The story"
    gone = _run(_call(_tools(r, browser_extension=Extension({"page_text": ConnectionError("no")})), "read_aloud"))
    assert not gone.ok and "extension isn't connected" in gone.message
    short = _run(_call(_tools(r, browser_extension=Extension({"page_text": {"title": "x", "text": "Hi."}})), "read_aloud"))
    assert not short.ok and "isn't an article" in short.message


def test_reading_happens_on_the_screen_that_asked():
    bar = _read("frontend/src/components/CommandBar.tsx")
    assert "'jarvis:read-aloud'" in bar and "isReadingNote(last.text)" in bar and "voice.lastSpeakInterrupted" in bar
    store = _read("frontend/src/state/store.ts")
    case = store[store.index("case 'read.aloud':"):]
    assert "forThisScreen(event.data?.screen)" in case[:300]


# ===================================================================================================================
# 86: tab control
# ===================================================================================================================
@pytest.mark.parametrize("said,tool,args", [
    ("close my YouTube tabs", "chrome_close_tabs", {"match": "YouTube"}),
    ("close all my reddit tabs", "chrome_close_tabs", {"match": "reddit"}),
    ("reopen what I closed", "chrome_reopen_tab", {"count": 1}),
    ("bring back the last 3 tabs", "chrome_reopen_tab", {"count": 3}),
    ("reopen the tab I just closed", "chrome_reopen_tab", {"count": 1}),
    ("undo close tab", "chrome_reopen_tab", {"count": 1}),
])
def test_tab_words(said, tool, args):
    from backend.ai.tools.tab_words import tab_said

    assert tab_said(said) == (tool, args)


@pytest.mark.parametrize("said", ["close all tabs", "close the tab", "close this tab", "close my tabs"])
def test_not_a_tab_name(said):
    from backend.ai.tools.tab_words import tab_said

    assert tab_said(said) is None


def test_reopen():
    from backend.ai.tools import computer_tools

    extension = Extension({"reopen": {"reopened": 1, "tabs": [{"title": "Lo-fi beats - YouTube", "url": "u"}]}})
    done = _run(_call(_tools(computer_tools, browser_extension=extension), "chrome_reopen_tab", count=1))
    assert done.ok and done.message == "Reopened “Lo-fi beats - YouTube”." and extension.asked == [("reopen", {"count": 1})]
    old = Extension({"reopen": RuntimeError("Unknown request.")})
    stale = _run(_call(_tools(computer_tools, browser_extension=old), "chrome_reopen_tab"))
    assert not stale.ok and "needs updating" in stale.message
    none = _run(_call(_tools(computer_tools, browser_extension=Extension({"reopen": {"reopened": 0, "tabs": []}})),
                      "chrome_reopen_tab"))
    assert none.ok and "nothing closed recently" in none.message
    manifest = json.loads(_read("extensions/chrome/manifest.json"))
    assert "sessions" in manifest["permissions"] and manifest["version"] == "1.3.0"
    assert 'op === "reopen"' in _read("extensions/chrome/background.js")


# ===================================================================================================================
# 84: the screen recorder
# ===================================================================================================================
@pytest.mark.parametrize("said,action", [("record my screen", "start"), ("start recording my screen", "start"),
                                         ("screen record", "start"), ("stop recording", "stop"),
                                         ("stop the screen recording", "stop"), ("Jarvis, end the recording", "stop")])
def test_recording_words(said, action):
    from backend.ai.tools.screen_record_tools import record_said

    assert record_said(said) == ("screen_record", {"action": action})


def test_recording_a_stand_in_screen(tmp_path, monkeypatch):
    pytest.importorskip("av")
    from PIL import Image

    from backend.ai.tools import screen_record_tools
    from backend.core import events
    from backend.services.screen_recorder import ScreenRecorder

    published = []
    monkeypatch.setattr(events.bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    shade = {"n": 0}

    def grab():                                                     # never the real screen
        shade["n"] += 1
        return Image.new("RGB", (65, 49), (shade["n"] * 9 % 255, 40, 90))

    recorder = ScreenRecorder(folder=tmp_path / "rec", grab=grab, fps=10, check=lambda: "")
    registry = _tools(screen_record_tools, screen_recorder=recorder)

    async def go():
        started = await _call(registry, "screen_record", action="start")
        again = await _call(registry, "screen_record", action="start")
        await asyncio.sleep(0.6)
        stopped = await _call(registry, "screen_record", action="stop")
        return started, again, stopped

    started, again, stopped = _run(go())
    assert started.ok and "Recording your screen" in started.message and "already" in again.message
    assert stopped.ok and "Saved the recording" in stopped.message, stopped.message
    clips = list((tmp_path / "rec").glob("Screen *.mp4"))
    assert len(clips) == 1 and clips[0].stat().st_size > 0 and not list((tmp_path / "rec").glob("*.part.mp4"))
    assert stopped.data["frames"] >= 2
    assert [d["on"] for k, d in published if k == "recording.state"] == [True, False]


def test_recording_says_why_it_cant(tmp_path):
    from backend.ai.tools import screen_record_tools
    from backend.services.screen_recorder import ScreenRecorder

    recorder = ScreenRecorder(folder=tmp_path, grab=lambda: None, check=lambda: "Recording the screen needs PyAV.")
    done = _run(_call(_tools(screen_record_tools, screen_recorder=recorder), "screen_record", action="start"))
    assert not done.ok and done.message == "Recording the screen needs PyAV."
    idle = _run(_call(_tools(screen_record_tools, screen_recorder=recorder), "screen_record", action="stop"))
    assert idle.ok and idle.message == "I'm not recording the screen."
    assert "rec-pill" in _read("frontend/src/App.tsx") and "case 'recording.state':" in _read("frontend/src/state/store.ts")


# ===================================================================================================================
# 90: live scores
# ===================================================================================================================
def test_scores_widget():
    from backend.services import widgets

    assert "scores" in widgets.KINDS
    for words in ("scores", "live scores", "scoreboard", "sports scores", "a scores widget"):
        assert widgets.kind_of(words) == "scores", words
    kinds = _read("frontend/src/components/Widgets/kinds/index.ts")
    assert "scores: ScoresWidget" in kinds
    widget = _read("frontend/src/components/Widgets/kinds/Scores.tsx")
    assert "api.get<{ teams: Team[] }>('/sports')" in widget and "'jarvis:sports'" in widget
    assert "window.dispatchEvent(new Event('jarvis:sports'))" in _read("frontend/src/state/store.ts")
