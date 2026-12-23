"""3.0, the owner's list 79 (quick maths and conversions), 71 (dictate anywhere), 72 (explain what's highlighted)
and 73 (clip that). Everything is pretend: no real window is typed into, no key is pressed, no registry is read."""
import asyncio

from backend.ai.tools import clip_tools, dictation_tools, quick_math_tools
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.security import context as security_context
from backend.services import quick_math
from backend.services.dictation import Dictation, owner_speaking
from backend.services.game_clips import TURN_ON, GameClips
import pytest

@pytest.fixture(autouse=True)
def _fresh_security_context():
    """These tests set who is asking (backend/security/context.py) outside any task; put it back afterwards, so a
    later file doesn't inherit a phone's or Discord's request."""
    request = security_context._REQUEST.set(None)
    origin = security_context._ORIGIN.set({})
    yield
    security_context._REQUEST.reset(request)
    security_context._ORIGIN.reset(origin)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# -- 79: quick maths ------------------------------------------------------------------------------------------
def test_conversions_go_straight_to_the_converters():
    assert quick_math_tools.quick_math_said("how many km in 5 miles") == \
        ("convert_units", {"amount": 5.0, "from_unit": "miles", "to_unit": "km"})
    assert quick_math_tools.quick_math_said("convert 10 pounds to kg")[0] == "convert_units"
    assert quick_math_tools.quick_math_said("how many cups in a gallon") == \
        ("convert_units", {"amount": 1.0, "from_unit": "gallon", "to_unit": "cups"})
    tool, args = quick_math_tools.quick_math_said("$20 in euros")
    assert tool == "convert_currency" and args["amount"] == 20.0 and args["from_currency"] == "USD"


def test_quick_answers_are_exact():
    assert quick_math.answer("what's the square root of 144")["answer"] == "The square root of 144 is 12."
    assert quick_math.answer("cube root of 27")["value"] == 3.0
    assert quick_math.answer("what is 12 squared")["value"] == 144.0
    assert quick_math.answer("20% tip on 45")["answer"] == "A 20% tip on 45.00 is 9.00, so 54.00 in all."
    assert quick_math.answer("30% off 80")["value"] == 56.0
    assert quick_math.answer("half of 37")["value"] == 18.5
    assert quick_math.answer("double 21")["value"] == 42.0


def test_what_isnt_maths_is_left_alone():
    for said in ("what's 17 times 23", "remind me in 5 minutes", "set a timer for 5 minutes", "play 22 by Taylor Swift",
                 "what's the weather in 5 days", "open 7zip"):
        assert quick_math_tools.quick_math_said(said) is None, said


def test_a_huge_power_is_refused_not_worked_out():
    from backend.ai.tools import web_tools

    registry = ToolRegistry(ToolContext())
    web_tools.register(registry)
    huge = _run(registry.get("calculate").handler(registry.context, expression="9 ** 9 ** 9"))
    fine = _run(registry.get("calculate").handler(registry.context, expression="2 ** 10"))
    assert not huge.ok and "too big" in huge.message
    assert fine.ok and fine.data["result"] == 1024


# -- 71: dictation -----------------------------------------------------------------------------------------------
class Window:
    def __init__(self, title, process="notepad", handle=1):
        self.title, self.process, self.handle = title, process, handle

    def describe(self):
        return {"title": self.title, "process": self.process}


class Apps:
    """Pretend app control: remembers what it would have typed."""

    def __init__(self, front, others=(), terminal=False):
        self.front, self.others, self.terminal, self.typed = front, list(others), terminal, []

    def available(self):
        return {"ok": True}

    async def foreground(self):
        return self.front

    async def windows(self):
        return [self.front] + self.others

    async def type_here(self, window, text):
        self.typed.append((window.title, text))
        return {"typed": len(text), "into": "the text box", **window.describe()}

    def is_terminal(self, window):
        return self.terminal


class Awareness:
    previous = {"app": "notepad", "title": "notes.txt - Notepad"}


def _owner():
    security_context.set_origin(local=True)
    security_context.begin("type this", source="text")


def test_only_the_owner_dictates():
    security_context.set_origin(local=True)
    security_context.begin("x", source="text")
    assert owner_speaking()
    for source in ("discord", "texts", "automation", "connector"):
        security_context.begin("x", source=source)
        assert not owner_speaking(), source
    security_context.set_origin(local=False)
    security_context.begin("x", source="text")
    assert not owner_speaking(), "another device needs the control permission"


def test_type_this_types_the_words_and_never_presses_enter():
    async def go():
        _owner()
        apps = Apps(Window("notes.txt - Notepad"))
        registry = ToolRegistry(ToolContext(dictation=Dictation(apps, Awareness())))
        dictation_tools.register(registry)
        said = dictation_tools.dictation_said("type this: see you at six", None)
        assert said == ("dictate", {"text": "see you at six"})
        done = await registry.get("dictate").handler(registry.context, **said[1])
        await registry.get("dictate").handler(registry.context, text="line one\nline two")   # no Enter, ever
        return apps, done
    apps, done = _run(go())
    assert done.ok and "notes.txt" in done.message
    assert apps.typed == [("notes.txt - Notepad", "see you at six"), ("notes.txt - Notepad", "line one line two")]


def test_with_jarvis_in_front_the_window_before_gets_the_words():
    async def go():
        _owner()
        notes = Window("notes.txt - Notepad", handle=2)
        apps = Apps(Window("JARVIS - Google Chrome", "chrome"), [notes])
        dictation = Dictation(apps, Awareness())
        window, why = await dictation.target()
        return window, why
    window, why = _run(go())
    assert window is not None and window.title == "notes.txt - Notepad", why


def test_password_managers_and_banking_are_off_limits():
    async def go():
        _owner()
        apps = Apps(Window("1Password", "1password"))
        return await Dictation(apps, Awareness()).target()
    window, why = _run(go())
    assert window is None and "off limits" in why


def test_continuous_dictation_types_everything_until_stop():
    async def go():
        _owner()
        apps = Apps(Window("draft - Notepad"))
        dictation = Dictation(apps, Awareness())
        registry = ToolRegistry(ToolContext(dictation=dictation))
        dictation_tools.register(registry)
        start = dictation_tools.dictation_said("start dictating", dictation)
        await registry.get("dictate").handler(registry.context, **start[1])
        first = dictation_tools.dictation_said("Dear Sam", dictation)
        second = dictation_tools.dictation_said("what's the weather", dictation)      # typed, not obeyed
        r1 = await registry.get("dictate").handler(registry.context, **first[1])
        await registry.get("dictate").handler(registry.context, **second[1])
        stop = dictation_tools.dictation_said("stop dictating", dictation)
        r3 = await registry.get(stop[0]).handler(registry.context)
        after = dictation_tools.dictation_said("what's the weather", dictation)
        return apps, r1, stop, r3, after
    apps, r1, stop, r3, after = _run(go())
    assert [t for _, t in apps.typed] == ["Dear Sam", " what's the weather"]
    assert r1.meta.get("quiet") is True, "while dictating, JARVIS doesn't talk over it"
    assert stop[0] == "stop_dictating" and "Stopped" in r3.message
    assert after is None


def test_a_terminal_asks_first():
    class No:
        async def request(self, tool, summary, **kw):
            self.summary = summary
            return False

    async def go():
        _owner()
        apps = Apps(Window("PowerShell", "powershell"), terminal=True)
        no = No()
        registry = ToolRegistry(ToolContext(dictation=Dictation(apps, Awareness()), confirmations=no))
        dictation_tools.register(registry)
        done = await registry.get("dictate").handler(registry.context, text="del *")
        return apps, done, no
    apps, done, no = _run(go())
    assert not done.ok and apps.typed == [] and "terminal" in no.summary


def test_someone_texting_cant_dictate():
    async def go():
        security_context.set_origin(local=True)
        security_context.begin("type this: hi", source="texts")
        apps = Apps(Window("notes.txt - Notepad"))
        registry = ToolRegistry(ToolContext(dictation=Dictation(apps, Awareness())))
        dictation_tools.register(registry)
        return apps, await registry.get("dictate").handler(registry.context, text="hi")
    apps, done = _run(go())
    assert not done.ok and apps.typed == []


# -- 72: explain what's highlighted ------------------------------------------------------------------------------
def test_explain_this_reads_the_selection_first():
    from backend.services import screen_sense

    class Highlighting(Apps):
        async def highlighted(self, window):
            return "def add(a, b):\n    return a + b"

    async def go():
        apps = Highlighting(Window("main.py - Visual Studio Code", "code"))
        return await screen_sense.read(apps, Awareness())
    seen = _run(go())
    assert seen["how"] == "selection" and "return a + b" in seen["text"]
    note = screen_sense.note(seen)
    assert "return a + b" in note


# -- 73: clip that -----------------------------------------------------------------------------------------------
def _clips(tmp_path, registry_values, processes=(), writes=True):
    pressed = []
    folder = tmp_path / "Captures"
    folder.mkdir(exist_ok=True)

    def read(key, name):
        if name == "{EDC0FE71-98D8-4F4A-B920-C8DC133CB165}" or name == "My Video":
            return str(folder)
        return registry_values.get(name)

    def press(keys):
        pressed.append(keys)
        if writes:
            (folder / "Game 2026-12-23 20-00-00.mp4").write_bytes(b"0" * 2048)

    async def no_wait(_s):
        return None

    return GameClips(read, lambda: list(processes), press, clock=lambda: 0.0, sleep=no_wait, wait_s=3), pressed, folder


def test_clip_that_presses_game_bar_and_finds_the_clip(tmp_path):
    clips, pressed, folder = _clips(tmp_path, {"HistoricalCaptureEnabled": 1, "AppCaptureEnabled": 1,
                                               "HistoricalBufferLength": 30, "HistoricalBufferLengthUnit": 1})
    done = _run(clips.clip())
    assert pressed == [["win", "alt", "g"]]
    assert done["ok"] and done["name"].endswith(".mp4") and "last 30 seconds" in done["message"]


def test_clip_that_with_nothing_recording_says_how_to_turn_it_on(tmp_path):
    clips, pressed, _ = _clips(tmp_path, {})
    done = _run(clips.clip())
    assert not done["ok"] and done["message"] == TURN_ON and pressed == []


def test_no_clip_appearing_is_said_plainly(tmp_path):
    clips, pressed, _ = _clips(tmp_path, {}, processes=["NVIDIA Overlay.exe"], writes=False)
    done = _run(clips.clip())
    assert pressed == [["alt", "f10"]] and not done["ok"] and "no clip showed up" in done["message"]


def test_clip_phrases():
    for said in ("clip that", "Jarvis, clip that", "clip it", "save the last 30 seconds", "grab a clip", "clip the last bit"):
        assert clip_tools.clip_said(said) == ("clip_that", {}), said
    for said in ("save that", "clip art", "clipboard history", "copy that"):
        assert clip_tools.clip_said(said) is None, said


def test_clip_tools_say_only_the_owner(tmp_path):
    async def go():
        security_context.set_origin(local=True)
        security_context.begin("clip that", source="discord")
        clips, pressed, _ = _clips(tmp_path, {"HistoricalCaptureEnabled": 1})
        registry = ToolRegistry(ToolContext(game_clips=clips))
        clip_tools.register(registry)
        return pressed, await registry.get("clip_that").handler(registry.context)
    pressed, done = _run(go())
    assert not done.ok and pressed == []

