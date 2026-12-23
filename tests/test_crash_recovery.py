"""Crash recovery (3.0, the owner's list 36). A temp data folder and a pretend clock and boot time."""
from __future__ import annotations

from backend.ai.tools.crash_tools import crash_said
from backend.services.crash_recovery import CrashRecovery


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_a_clean_stop_leaves_nothing_to_say(tmp_path):
    clock = Clock()
    first = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 3600)
    assert first.begin_run() is None and (tmp_path / "running.json").exists()
    first.clean_stop()
    assert not (tmp_path / "running.json").exists()
    second = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 3600)
    assert second.begin_run() is None and second.notice() is None
    assert second.answer().startswith("No: the last time I stopped, it was a clean stop.")


def test_a_crash_mid_reply_is_said_and_picked_up(tmp_path):
    clock = Clock()
    first = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 3600)
    first.begin_run()
    token = first.begin("what's a good name for a goldfish", None, "text", "conversation")
    first.update(token, "cnv_1")
    first.begin("tidy the memory", None, "system", "background")          # not the owner's question
    clock.now += 90                                                          # ...and then it died, no clean stop
    again = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 7200)     # the PC kept running
    found = again.begin_run()
    assert found is not None and found["pc_restarted"] is False
    notice = again.notice()
    assert notice["title"] == "JARVIS restarted after stopping unexpectedly"
    assert "“what's a good name for a goldfish”" in notice["body"] and "pick up where you left off" in notice["body"]
    assert again.answer().startswith("Yes: I stopped unexpectedly around")
    assert again.again("what's the weather") is None
    turn = again.again("Pick up where you left off.")
    assert turn["message"] == "what's a good name for a goldfish" and turn["conversation_id"] == "cnv_1"
    assert again.again("pick up where you left off") is None, "only once"


def test_the_pc_restarting_isnt_called_a_crash(tmp_path):
    clock = Clock()
    first = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 3600)
    first.begin_run()
    clock.now += 600
    later = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 60)       # the PC started after the last beat
    later.begin_run()
    assert later.last["pc_restarted"] and later.notice() is None
    assert later.answer().startswith("No, the PC restarted")


def test_a_question_too_old_isnt_picked_up(tmp_path):
    clock = Clock()
    first = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 3600)
    first.begin_run()
    first.begin("plan my week", "cnv_2", "text", "conversation")
    clock.now += 2 * 24 * 3600
    later = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 4 * 24 * 3600)
    later.begin_run()
    assert later.again("pick up where you left off") is None


def test_asked_instantly():
    for said in ("did you crash?", "Jarvis, why did you restart?", "were you down earlier", "did you just crash"):
        assert crash_said(said) == ("restart_info", {}), said
    assert crash_said("my game crashed") is None and crash_said("restart the PC") is None


async def test_the_tool(tmp_path):
    from backend.ai.tools import crash_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    clock = Clock()
    crash = CrashRecovery(tmp_path, clock=clock, booted=clock.now - 3600)
    crash.begin_run()
    registry = ToolRegistry(ToolContext(crash_recovery=crash))
    crash_tools.register(registry)
    result = await registry.get("restart_info").handler(registry.context)
    assert result.ok and result.data["crashed"] is False and "clean stop" in result.message
