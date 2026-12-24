"""Listening for the answer when JARVIS ends with a question (2.1, item 8).

JARVIS asked a question and the owner still had to say "Jarvis" before answering. Now a reply that ends
with a question opens the microphone for the answer by itself -- only after the whole reply was said, never
over a pause, at most three times in a row, and it closes quietly if nothing is said.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from backend.voice import follow_up as fu
from backend.voice import hotword as hw

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


# -- is it a question ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said", [
    "Want me to add it to your calendar?",
    "I found two. Which one did you mean?",
    "Want me to **add it**? 🙂",
    "That's 2:30 in the afternoon, right?",
    "Shall I call it “Lunch?”",
    "Should I send it to [Sam](mailto:sam@example.com)?",
])
def test_a_question_at_the_end(said):
    assert fu.ends_with_question(said)


@pytest.mark.parametrize("said", [
    "Done.", "", "Should I? I'll check anyway.", "Added it to your calendar. The rest is on the screen.",
    "What's on your calendar: lunch at 1.", "🙂",
])
def test_not_a_question_at_the_end(said):
    assert not fu.ends_with_question(said)


def test_on_unless_switched_off():
    assert fu.follow_up_on({}) and fu.follow_up_on({"follow_up": True}) and not fu.follow_up_on({"follow_up": False})


# -- waiting longer for an answer to start ---------------------------------------------------------------------------
def test_an_answer_gets_longer_to_start():
    quiet = np.zeros(hw.FRAME, dtype=np.int16)
    frames = int(4.0 / (hw.FRAME / hw.SAMPLE_RATE))            # four seconds of silence
    command = hw.SpeechBoundary()
    answer = hw.SpeechBoundary(lead_in=fu.LEAD_IN_S)
    said_command = [command.feed(quiet) for _ in range(frames)]
    said_answer = [answer.feed(quiet) for _ in range(frames)]
    assert "nothing" in said_command, "a command still has to start within three seconds"
    assert set(said_answer) == {"waiting"}, "an answer can take longer to start"


# -- the hotword service -----------------------------------------------------------------------------------------------
def _service(voice_settings=None):
    store = SimpleNamespace(get_cached=lambda key, default=None: dict(voice_settings or {}) if key == "voice" else default)
    service = hw.HotwordService(SimpleNamespace(), store, voice=None, activity=None)
    service._capture_commands = True
    service._thread = SimpleNamespace(is_alive=lambda: True)
    return service


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(fu, "SETTLE_S", 0.0)


async def test_a_question_opens_the_microphone(no_wait):
    service = _service()
    result = await service.follow_up("Want me to add it to your calendar?")
    assert result["ok"] and result["follow_up"]
    assert service._capture_requested and service._follow_up_requested and service._follow_ups == 1


async def test_no_question_no_listening(no_wait):
    service = _service()
    service._follow_ups = 2
    result = await service.follow_up("Added it.")
    assert not result["ok"] and not service._capture_requested
    assert service._follow_ups == 0, "a reply that asks nothing starts the count again"


async def test_switched_off_it_waits_for_the_wake_word(no_wait):
    service = _service({"follow_up": False})
    assert not (await service.follow_up("Want me to add it?"))["ok"] and not service._capture_requested


async def test_never_over_a_pause(no_wait):
    held = _service()
    held._held_until = hw.UNTIL_TOLD
    assert "paused" in (await held.follow_up("Want me to add it?"))["reason"] and not held._capture_requested
    in_a_call = _service()
    in_a_call._auto_reason = "in a call"
    assert "in a call" in (await in_a_call.follow_up("Want me to add it?"))["reason"]
    assert not in_a_call._capture_requested
    off = _service()
    off._capture_commands = False
    assert not (await off.follow_up("Want me to add it?"))["ok"]


async def test_three_in_a_row_at_most(no_wait):
    service = _service()
    for _ in range(fu.MAX_IN_A_ROW):
        assert (await service.follow_up("And then?"))["ok"]
        service._capture_requested = service._follow_up_requested = False      # the capture loop took it
    result = await service.follow_up("And then?")
    assert not result["ok"] and "3 answers in a row" in result["reason"]
    service.reset_follow_ups()                                                  # the wake word, or the button
    assert (await service.follow_up("And then?"))["ok"]


async def test_the_button_still_overrides_and_starts_the_count_again():
    service = _service()
    service._follow_ups = 3
    service._suspended_until = 10 ** 12
    assert (await service.listen_now())["ok"]
    assert service._follow_ups == 0 and service._suspended_until == 0.0 and not service._follow_up_requested


def test_no_answer_closes_quietly(monkeypatch):
    service = _service()
    missed = []
    service.on_missed = missed.append
    service._publish_command("", "", missed="nothing was said after the question")
    assert missed == ["nothing was said after the question"]          # the PC plays the closing tone for this
    from backend.voice.pc_speaker import PcSpeaker
    speaker = PcSpeaker.__new__(PcSpeaker)
    monkeypatch.setattr(PcSpeaker, "enabled", property(lambda self: True))     # put back after the test
    assert speaker.missed(missed[0]) == "closing", "the closing tone, not “sorry”"


def test_a_spoken_command_is_remembered_for_a_page_reading_the_reply():
    service = _service()
    assert not service.heard_lately()
    service._publish_command("what's on tomorrow", "")
    assert service.heard_lately()


# -- after the PC answers out loud ---------------------------------------------------------------------------------------
class _Orchestrator:
    def __init__(self, reply):
        self.reply = reply

    def is_echo(self, text, source):
        return False

    async def current_conversation(self):
        return "c1"

    async def chat(self, text, conversation_id=None, source=""):
        yield {"type": "final", "text": self.reply}


class _Speaker:
    def __init__(self, finished=True):
        self.finished = finished
        self.last_spoken = ""

    async def say(self, text):
        self.last_spoken = text
        return self.finished


class _Hotword:
    def __init__(self):
        self.after = []

    async def follow_up(self, spoken, voice_settings=None):
        self.after.append(spoken)
        return {"ok": True}


async def _answer(reply, finished=True):
    from backend.container import Container

    hotword = _Hotword()
    parts = {"orchestrator": _Orchestrator(reply), "pc_speaker": _Speaker(finished), "hotword": hotword}
    await Container._run_spoken_command(SimpleNamespace(get=lambda name, default=None: parts.get(name, default)), "hi")
    return hotword.after


async def test_after_the_reply_it_listens_if_it_asked():
    assert await _answer("Want me to add it to your calendar?") == ["Want me to add it to your calendar?"]


async def test_a_reply_cut_short_isnt_followed_up():
    assert await _answer("Want me to add it?", finished=False) == [""], "talked over: nothing to answer"


# -- the switches -----------------------------------------------------------------------------------------------------
def test_the_switch_is_on_by_default_and_can_be_said():
    from backend.ai.tools.control_tools import SETTINGS
    from backend.db.settings_store import DEFAULTS

    assert DEFAULTS["voice"]["follow_up"] is True
    assert SETTINGS["listening for my answer"][:2] == ("voice", "follow_up")
    panel = (FRONTEND / "src" / "components" / "panels" / "VoicePanel.tsx").read_text(encoding="utf-8")
    assert "When I ask you a question, listen for the answer" in panel and "flip('follow_up')" in panel


def test_the_page_follows_the_same_rule():
    """The page's twin of ends_with_question, and a follow-up wake that skips the echo window."""
    page = (FRONTEND / "src" / "lib" / "voice.ts").read_text(encoding="utf-8")
    bar = (FRONTEND / "src" / "components" / "CommandBar.tsx").read_text(encoding="utf-8")
    assert "export function endsWithQuestion" in page and "FOLLOW_UPS_IN_A_ROW = 3" in page
    assert "if (detail.follow_up)" in bar and "voice.lastSpeakInterrupted" in bar


def test_the_phone_listens_for_the_answer_its_own_way():
    """2.1 (second list): in a browser without speech recognition -- a phone -- the follow-up used the
    browser's recognition anyway and heard nothing. It now listens the way the microphone button does there."""
    bar = (FRONTEND / "src" / "components" / "CommandBar.tsx").read_text(encoding="utf-8")
    follow = bar[bar.index("followUpsRef.current += 1;"):]
    follow = follow[:follow.index("}, 400);")]
    assert "atPcRef.current && voice.recognitionSupported" in follow
    assert "talkRef.current?.(true)" in follow
    assert "useEffect(() => { talkRef.current = talk; }, [talk]);" in bar
    panel = (FRONTEND / "src" / "components" / "panels" / "VoicePanel.tsx").read_text(encoding="utf-8")
    assert "flip('follow_up')" in panel and "listen for the answer" in panel     # the on/off switch


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend (npm install --prefix frontend)")
def test_the_page_reads_questions_like_the_pc(tmp_path):
    built = subprocess.run(
        ["npx", "esbuild", "src/lib/voice.ts", "--bundle", "--format=cjs", "--platform=node",
         f"--outfile={tmp_path / 'voice.cjs'}"],
        cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    script = tmp_path / "check.cjs"
    cases = ["Want me to add it to your calendar?", "Done.", "Should I? I'll check anyway.", "Want me to **add it**? 🙂",
             "Shall I call it “Lunch?”", ""]
    script.write_text(
        "global.window = global; global.navigator = { userAgent: 'node' };\n"
        f"const v = require({str(tmp_path / 'voice.cjs')!r});\n"
        f"const cases = {cases!r};\n"
        "console.log(JSON.stringify(cases.map((c) => v.endsWithQuestion(c))));\n", encoding="utf-8")
    ran = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    import json
    assert json.loads(ran.stdout.strip().splitlines()[-1]) == [fu.ends_with_question(c) for c in cases]


# -- 3.0: a question mark anywhere, or an offer ----------------------------------------------------------------
# The owner, 2026-12-23: "make it detect if theres a question mark or if it says it can do something if i want, if any
# of these show up, it autolistens after the question" -- for "I can set a reminder for you if you want."
@pytest.mark.parametrize("said", [
    "I can set a reminder for you if you want.",
    "If you’d like, I can add it to your calendar.",
    "I could text Sam for you.",
    "Just say the word and I'll start it.",
    "Should I? I'll check anyway.",                                  # a question mark anywhere now
    "Do you have any questions about it？",                          # the full-width one
    "Let me know if you want the long version.",
    "I'd be happy to look that up.",
])
def test_listens_after_a_question_mark_or_an_offer(said):
    assert fu.wants_answer(said)


@pytest.mark.parametrize("said", [
    "Done.", "", "Let me know if you need anything else.", "I can see three windows open.",
    "I can’t find that file.", "Here it is: https://example.com/search?q=cats", "I've added it to your calendar.",
])
def test_no_listening_after_a_plain_reply(said):
    assert not fu.wants_answer(said)


def test_both_the_pc_and_the_page_use_it():
    hotword = (ROOT / "backend" / "voice" / "hotword.py").read_text(encoding="utf-8")
    assert "if not asked and not wants_answer(spoken):" in hotword
    page = (FRONTEND / "src" / "lib" / "voice.ts").read_text(encoding="utf-8")
    bar = (FRONTEND / "src" / "components" / "CommandBar.tsx").read_text(encoding="utf-8")
    assert "export function wantsAnswer" in page and "(!wanted && !wantsAnswer(clean))" in bar


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend (npm install --prefix frontend)")
def test_the_page_hears_offers_like_the_pc(tmp_path):
    built = subprocess.run(
        ["npx", "esbuild", "src/lib/voice.ts", "--bundle", "--format=cjs", "--platform=node",
         f"--outfile={tmp_path / 'voice.cjs'}"],
        cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    cases = ["I can set a reminder for you if you want.", "If you’d like, I can add it.", "Should I? I'll check anyway.",
             "Do you have any questions about it？", "Let me know if you need anything else.", "I can see three windows.",
             "I can’t find that file.", "Here it is: https://example.com/search?q=cats", "Just say the word.", "Done.", ""]
    script = tmp_path / "check.cjs"
    script.write_text(
        "global.window = global; global.navigator = { userAgent: 'node' };\n"
        f"const v = require({str(tmp_path / 'voice.cjs')!r});\n"
        f"const cases = {cases!r};\n"
        "console.log(JSON.stringify(cases.map((c) => v.wantsAnswer(c))));\n", encoding="utf-8")
    ran = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert ran.returncode == 0, ran.stdout + ran.stderr
    import json
    assert json.loads(ran.stdout.strip().splitlines()[-1]) == [fu.wants_answer(c) for c in cases]


class _Presence:
    def __init__(self):
        self.holds, self.seen = 0, []

    def hold(self):
        self.holds += 1

    def release(self):
        self.holds -= 1


async def test_a_spoken_reply_keeps_the_monitor_on_until_its_said():
    from backend.container import Container

    presence = _Presence()

    class Speaker(_Speaker):
        async def say(self, text):
            presence.seen.append(presence.holds)      # still held while it's being said
            return await super().say(text)

    parts = {"orchestrator": _Orchestrator("Going to sleep."), "pc_speaker": Speaker(), "hotword": _Hotword(),
             "presence": presence}
    await Container._run_spoken_command(SimpleNamespace(get=lambda name, default=None: parts.get(name, default)), "sleep")
    assert presence.seen == [1] and presence.holds == 0


async def test_the_monitor_is_let_go_even_when_the_reply_fails():
    from backend.container import Container

    presence = _Presence()

    class Broken(_Orchestrator):
        async def chat(self, text, conversation_id=None, source=""):
            raise RuntimeError("the AI fell over")
            yield {}

    parts = {"orchestrator": Broken(""), "pc_speaker": _Speaker(), "hotword": _Hotword(), "presence": presence}
    with pytest.raises(RuntimeError):
        await Container._run_spoken_command(SimpleNamespace(get=lambda name, default=None: parts.get(name, default)), "x")
    assert presence.holds == 0
