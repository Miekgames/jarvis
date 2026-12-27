"""3.0, from the owner's camera tests (2026-12-26): a playing card to name, a fidget spinner to watch -- "tell me
when the fidget spinner stops" -- and the things that went wrong while trying: a held point asked three questions
that were said over each other, the microphone took ORION's own voice as the answer, the wake word's command
waited behind the room's chatter, and reading every program on the PC held everything up."""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from backend.services import camera_mode
from backend.services.camera_mode import _the, _you, watch_kind
from tests.test_v22_camera import JPEG, _camera, _Vision, clock, events  # noqa: F401  (fixtures)


_REAL_MONOTONIC = time.monotonic        # before the clock fixture swaps it: waiting for a still needs real time


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _on(service):
    _run(service.start())
    return service


# -- what to watch for -----------------------------------------------------------------------------------------
def test_what_kind_of_watch_it_is():
    assert watch_kind("stops") == watch_kind("stops spinning") == watch_kind("comes to a stop") == "stops"
    assert watch_kind("finishes") == watch_kind("isn't spinning any more") == "stops"
    assert watch_kind("starts moving") == watch_kind("starts to spin") == "moves"
    assert watch_kind("I'm holding up three fingers") == "sees"
    assert _the("fidget spinner") == "the fidget spinner" and _the("my mug") == "my mug" and _the("it") == "it"
    assert _you("I'm holding up my card") == "you're holding up your card"


def test_the_words_go_to_watching_and_card_questions_to_asking(events, clock):
    from backend.ai.tools.camera_tools import camera_said

    service = _on(_camera()[0])
    camera_mode.CURRENT = service
    try:
        assert camera_said("Tell me when the fidget spinner stops.") == (
            "camera_watch", {"thing": "fidget spinner", "until": "stops"})
        assert camera_said("Orion, let me know when it stops spinning") == (
            "camera_watch", {"thing": "it", "until": "stops spinning"})
        assert camera_said("stop watching the fidget spinner") == ("camera_watch", {"stop": True})
        assert camera_said("What card is this?") == ("camera_ask", {"question": "What card is this"})
        assert camera_said("what kind of card am I holding") == ("camera_ask", {"question": "what kind of card am I holding"})
        assert camera_said("tell me when my pizza is ready") is None        # not movement: the model decides
        for asked in ("What is the card in view, the playing card?", "identify the card on my table",
                      "what card is on my table", "do you see the spinner"):
            assert camera_said(asked)[0] == "camera_ask", asked                 # never left to a guess
        assert camera_said("what time is it") is None
    finally:
        camera_mode.CURRENT = None


# -- watching movement: the screen sees it, ORION says it ----------------------------------------------------------
def test_tell_me_when_the_fidget_spinner_stops(events, clock):
    service, orchestrator = _camera()
    _on(service)
    service.in_view = [{"name": "fidget spinner", "where": "middle", "box": [40.0, 40.0, 60.0, 60.0]}]
    events.clear()
    result = _run(service.watch("fidget spinner", "stops"))
    assert result["ok"] and result["kind"] == "stops"
    assert result["message"] == "Okay, I'll tell you when the fidget spinner stops."
    kind, data = events[-1]
    assert kind == "camera.watch" and data["kind"] == "stops" and data["id"] == result["id"]
    assert data["box"] == [34.0, 34.0, 66.0, 66.0]                 # a little bigger than the spinner: it wobbles

    said = _run(service.watch_seen(result["id"], "stopped"))
    assert said == {"ok": True, "message": "The fidget spinner stopped."}
    assert ("conv1", "assistant", "The fidget spinner stopped.") in orchestrator.saved
    spoken = [d for k, d in events if k == "conversation.message"]
    assert spoken and spoken[-1]["speak"] is True and spoken[-1]["answer"] is False     # nothing to answer
    assert ("camera.watch_end", {"id": result["id"], "screen": service.screen}) in events
    assert _run(service.watch_seen(result["id"], "stopped"))["ok"] is False             # said once


def test_a_spinner_that_never_moved_and_one_that_never_stopped(events, clock):
    service, _ = _camera()
    _on(service)
    first = _run(service.watch("spinner", "stops"))
    assert "doesn't look like it's moving" in _run(service.watch_seen(first["id"], "still"))["message"]
    second = _run(service.watch("spinner", "stops"))
    assert "for ten minutes" in _run(service.watch_seen(second["id"], "timeout"))["message"]
    third = _run(service.watch("it", "stops"))
    assert _run(service.unwatch())["message"] == "Okay, I've stopped watching."
    assert _run(service.watch_seen(third["id"], "stopped"))["ok"] is False


def test_it_starts_moving_and_it_after_pointing(events, clock):
    service, _ = _camera()
    _on(service)
    service.talked_about = "fidget spinner"
    result = _run(service.watch("it", "starts moving"))
    assert result["message"] == "Okay, I'll tell you when the fidget spinner starts moving."
    assert _run(service.watch_seen(result["id"], "moved"))["message"] == "The fidget spinner is moving."


def test_watching_needs_camera_mode_and_ends_with_it(events, clock):
    service, _ = _camera()
    assert _run(service.watch("spinner", "stops"))["ok"] is False
    _on(service)
    result = _run(service.watch("spinner", "stops"))
    _run(service.stop())
    assert ("camera.watch_end", {"id": result["id"], "screen": ""}) in events or any(
        k == "camera.watch_end" and d["id"] == result["id"] for k, d in events)
    assert service.watching is None


def test_anything_else_is_checked_on_the_stills(events, clock):
    vision = _Vision(answer="no")
    service, _ = _camera(vision=vision)
    _on(service)
    result = _run(service.watch("", "I'm holding up three fingers"))
    assert result["kind"] == "sees" and result["message"] == ("Okay, I'll keep looking and tell you when you're "
                                                              "holding up three fingers.")
    assert not any(k == "camera.watch" for k, _ in events)         # nothing for the screen to do
    _run(service.look(JPEG))
    assert "Is this true in the picture right now: you're holding up three fingers?" in vision.calls[-1]["prompt"]
    assert service.watching is not None
    vision.answer = "Yes."
    clock.now += camera_mode.WATCH_LOOK_GAP_S + 1
    _run(service.look(JPEG))
    assert service.watching is None
    assert any(k == "conversation.message" and d["text"] == "Now: you're holding up three fingers." for k, d in events)


# -- naming a card: a sharp still taken when asked -----------------------------------------------------------------
def test_a_question_uses_a_sharp_still_taken_now(events, clock, monkeypatch):
    vision = _Vision(answer="That's the seven of hearts.")
    service, _ = _camera(vision=vision)
    _on(service)
    monkeypatch.setattr(camera_mode.time, "monotonic", _REAL_MONOTONIC)
    _run(service.look(JPEG))                                    # the small one, for looking around
    sharp = b"\xff\xd8\xff\xe0" + b"\x01" * 5000

    def screen_answers(kind, data, source=""):
        events.append((kind, data))
        if kind == "camera.snap":                                 # the screen sends a sharp one straight away
            asyncio.get_event_loop().call_soon(lambda: asyncio.ensure_future(service.look(sharp, snap=True)))

    monkeypatch.setattr(camera_mode.bus, "publish", screen_answers)
    looks_before = len(vision.calls)
    answer = _run(service.ask("what card is this"))
    assert answer == {"ok": True, "message": "That's the seven of hearts."}
    assert vision.calls[-1]["bytes"] == len(sharp)            # no box came back: the whole sharp still
    assert len(vision.calls) == looks_before + 2                # where it is, then the question -- not looked over too
    assert "Find the thing they're asking about" in vision.calls[-2]["prompt"]
    assert "playing card" in vision.calls[-1]["prompt"] and "rank and suit" in vision.calls[-1]["prompt"]


def test_without_a_fresh_still_the_newest_one_does(events, clock, monkeypatch):
    vision = _Vision(answer="A playing card.")
    service, _ = _camera(vision=vision)
    _on(service)
    monkeypatch.setattr(camera_mode.time, "monotonic", _REAL_MONOTONIC)
    _run(service.look(JPEG))
    monkeypatch.setattr(camera_mode, "SNAP_WAIT_S", 0.2)
    assert _run(service.ask("what card is this"))["ok"] is True


# -- one point, one question ---------------------------------------------------------------------------------------
def test_a_held_point_asks_one_question_not_three(events, clock):
    vision = _Vision(answer="fidget spinner")
    service, _ = _camera(vision=vision)
    _on(service)
    first = _run(service.point(JPEG, [30, 30, 60, 60]))
    assert first["ok"] and first["message"].startswith("Is that a fidget spinner")
    again = _run(service.point(JPEG, [31, 30, 61, 60]))
    assert again == {"ok": True, "on": True, "busy": True, "message": ""}
    asked = [d for k, d in events if k == "conversation.message"]
    assert len(asked) == 1
    service.pending["asked"] -= camera_mode.POINT_GAP_S + 1      # a while later, a new point is a new question
    assert _run(service.point(JPEG, [30, 30, 60, 60]))["message"].startswith("Is that")


# -- the microphone and ORION's own voice --------------------------------------------------------------------------
class _Speaking:
    speaking = True


def test_no_listening_for_an_answer_while_orion_is_still_talking(monkeypatch):
    from backend.voice import follow_up
    from tests.test_hotword import _service

    monkeypatch.setattr(follow_up, "SETTLE_S", 0.0)
    service = _service(voice=_Speaking())
    started = []

    async def listen_now(follow_up=False):
        started.append(follow_up)
        return {"ok": True}

    service.listen_now = listen_now
    result = _run(service.follow_up("Is that a keyboard on the right? If so, I can look it up.", {}, asked=True))
    assert result == {"ok": False, "reason": "ORION is still talking"} and started == []


# -- commands before the room's chatter ----------------------------------------------------------------------------
def test_a_command_is_written_down_before_the_name_spotters_look(monkeypatch):
    from backend.voice.service import VoiceService

    voice = VoiceService.__new__(VoiceService)
    voice._stt_lock, voice._commands_waiting = threading.Lock(), 0
    voice.extra_words = []
    calls = []
    gate = threading.Event()

    class _Model:
        def transcribe(self, samples, **_):
            calls.append(samples)
            if samples == "command":
                gate.wait(2)
            return ([type("S", (), {"text": samples})()], None)

    async def get():
        return _Model()

    voice._get_whisper = get

    async def both():
        command = asyncio.ensure_future(voice.transcribe_samples("command"))
        await asyncio.sleep(0.1)
        spotter = await voice.transcribe_samples("room chatter", background=True)
        gate.set()
        return await command, spotter

    command, spotter = _run(both())
    assert command == "command" and spotter == ""           # the spotter stepped aside, it didn't queue
    assert calls == ["command"]
    assert _run(voice.transcribe_samples("orion", background=True)) == "orion"       # and looks again after


# -- game detection doesn't hold everything up ---------------------------------------------------------------------
def test_game_detection_runs_off_the_loop_and_is_remembered(monkeypatch):
    from backend.intelligence import gaming

    looked = []
    monkeypatch.setattr(gaming, "_looks_like_a_game", lambda name: looked.append(name) or name == "game.exe")
    monkeypatch.setattr(gaming, "_GAME_LOOKS", {})
    main = threading.get_ident()
    threads = []
    real = gaming._looks_like_a_game
    monkeypatch.setattr(gaming, "_looks_like_a_game", lambda name: threads.append(threading.get_ident()) or real(name))
    assert _run(gaming._looks_like_a_game_soon("game.exe")) is True
    assert _run(gaming._looks_like_a_game_soon("game.exe")) is True
    assert _run(gaming._looks_like_a_game_soon("notepad.exe")) is False
    assert looked == ["game.exe", "notepad.exe"]                # remembered, not read again
    assert threads and main not in threads


# -- reading a small card: where it is, then that part, bigger -----------------------------------------------------
def _picture():
    import io
    from PIL import Image

    image = Image.new("RGB", (1280, 720), (20, 20, 20))
    for x in range(600, 680):                                    # a small white "card" in the middle
        for y in range(330, 440):
            image.putpixel((x, y), (250, 250, 250))
    out = io.BytesIO()
    image.save(out, format="JPEG")
    return out.getvalue()


def test_the_part_asked_about_is_cut_out_and_enlarged():
    import io
    from PIL import Image

    from backend.services.camera_picture import crop_and_enlarge

    picture = _picture()
    part = crop_and_enlarge(picture, [46.0, 45.0, 54.0, 62.0])
    with Image.open(io.BytesIO(part)) as image:
        assert max(image.size) == camera_mode.ZOOM_SIDE
        assert image.getpixel((image.size[0] // 2, image.size[1] // 2))[0] > 200     # the card is in the middle
    assert crop_and_enlarge(picture, [5.0, 5.0, 95.0, 95.0]) == picture                 # most of it already


class _Locating(_Vision):
    def __init__(self):
        super().__init__(answer="")
        self.asked = []

    async def describe_frame(self, data, prompt, allow_cloud=False, media_type="image/jpeg", max_tokens=300):
        self.calls.append({"bytes": len(data), "prompt": prompt})
        if "Find the thing" in prompt:
            return "46,45,54,62"
        self.asked.append(data)
        return "That's the ace of spades."


def test_a_card_question_reads_the_enlarged_card(events, clock, monkeypatch):
    import io
    from PIL import Image

    vision = _Locating()
    service, _ = _camera(vision=vision)
    _on(service)
    monkeypatch.setattr(camera_mode.time, "monotonic", _REAL_MONOTONIC)
    picture = _picture()
    _run(service.look(picture, snap=True))
    monkeypatch.setattr(camera_mode, "SNAP_WAIT_S", 0.1)
    assert _run(service.ask("what card is on my table"))["message"] == "That's the ace of spades."
    with Image.open(io.BytesIO(vision.asked[-1])) as image:
        assert max(image.size) == camera_mode.ZOOM_SIDE


# -- 91: it disappeared --------------------------------------------------------------------------------------------
def test_it_says_when_the_watched_thing_disappears(events, clock):
    vision = _Vision(answer="yes")
    service, _ = _camera(vision=vision)
    _on(service)
    watch = _run(service.watch("toy car", "stops"))
    clock.now += camera_mode.WATCH_GONE_GAP_S + 1
    _run(service.look(JPEG))
    assert "Is there a toy car anywhere in this camera picture?" in vision.calls[-1]["prompt"]
    vision.answer = "No."
    clock.now += camera_mode.WATCH_GONE_GAP_S + 1
    _run(service.look(JPEG))
    assert service.watching is not None                          # one no could be a blur
    clock.now += camera_mode.WATCH_GONE_GAP_S + 1
    _run(service.look(JPEG))
    assert service.watching is None
    said = [d["text"] for k, d in events if k == "conversation.message"]
    assert said[-1] == "The toy car disappeared from view, so I've stopped watching."
    assert any(k == "camera.watch_end" and d["id"] == watch["id"] for k, d in events)


def test_the_cut_out_part_is_made_in_memory_never_on_disk():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "backend/services/camera_picture.py").read_text(encoding="utf-8")
    for writes in ("write_bytes", "write_text", "open(", "imwrite", "tempfile", "NamedTemporary"):
        assert writes not in source, writes
    assert source.count(".save(") == 1 and "part.save(out," in source and "out = io.BytesIO()" in source


# -- a fast spinner is a blur, not a stop (the owner's second test, 2026-12-26) ------------------------------------
def _watching_spinner(monkeypatch, answer, box=True):
    monkeypatch.setattr(camera_mode, "SNAP_WAIT_S", 0.05)
    vision = _Vision(answer=answer)
    service, orchestrator = _camera(vision=vision)
    _on(service)
    if box:
        service.in_view = [{"name": "fidget spinner", "where": "middle", "box": [40.0, 40.0, 60.0, 60.0]}]
    watch = _run(service.watch("fidget spinner", "stops"))
    _run(service.look(JPEG, snap=True))                  # the fresh still the stop is checked on
    return service, orchestrator, vision, watch


def test_things_that_spin_in_place_are_known():
    assert camera_mode.SPINS.search("fidget spinner") and camera_mode.SPINS.search("the ceiling fan")
    assert camera_mode.SPINS.search("bike wheel") and not camera_mode.SPINS.search("toy car")
    assert not camera_mode.SPINS.search("ball")


def test_a_stop_is_checked_on_a_close_up_first(events, clock, monkeypatch):
    service, orchestrator, vision, watch = _watching_spinner(monkeypatch, "0")
    assert events[[k for k, _ in events].index("camera.watch")][1]["spin"] is True
    said = _run(service.watch_seen(watch["id"], "stopped"))
    assert said == {"ok": True, "keep_watching": True, "message": ""}           # only a blur: still spinning
    assert "How many separate arms or lobes of the fidget spinner" in vision.calls[-1]["prompt"]
    assert service.watching is not None and not orchestrator.saved              # nothing said yet
    vision.answer = "3"
    said = _run(service.watch_seen(watch["id"], "stopped"))
    assert said == {"ok": True, "message": "The fidget spinner stopped."}
    assert service.watching is None


def test_a_spinner_spinning_from_the_start_is_watched_not_dropped(events, clock, monkeypatch):
    service, orchestrator, vision, watch = _watching_spinner(monkeypatch, "1")
    assert _run(service.watch_seen(watch["id"], "still"))["keep_watching"] is True
    vision.answer = "Three."
    assert "doesn't look like it's moving" in _run(service.watch_seen(watch["id"], "still"))["message"]


def test_a_sharp_still_picture_is_believed_after_many_doubts(events, clock, monkeypatch):
    service, orchestrator, vision, watch = _watching_spinner(monkeypatch, "zero")
    for _ in range(camera_mode.WATCH_DOUBTS_TRUSTED - 1):
        assert _run(service.watch_seen(watch["id"], "stopped", sure=True))["keep_watching"] is True
    assert _run(service.watch_seen(watch["id"], "stopped"))["keep_watching"] is True        # not sure: never
    assert _run(service.watch_seen(watch["id"], "stopped", sure=True))["message"] == "The fidget spinner stopped."


def test_with_no_picture_to_check_the_screen_is_believed(events, clock, monkeypatch):
    monkeypatch.setattr(camera_mode, "SNAP_WAIT_S", 0.05)
    vision = _Vision(answer="0")
    service, _ = _camera(vision=vision)
    _on(service)
    watch = _run(service.watch("fidget spinner", "stops"))
    assert _run(service.watch_seen(watch["id"], "stopped"))["message"] == "The fidget spinner stopped."
    assert not any("arms or lobes" in c["prompt"] for c in vision.calls)


def test_something_that_doesnt_spin_is_taken_at_the_screens_word(events, clock, monkeypatch):
    monkeypatch.setattr(camera_mode, "SNAP_WAIT_S", 0.05)
    vision = _Vision(answer="0")
    service, _ = _camera(vision=vision)
    _on(service)
    watch = _run(service.watch("toy car", "stops"))
    _run(service.look(JPEG, snap=True))
    assert _run(service.watch_seen(watch["id"], "stopped"))["message"] == "The toy car stopped."
    assert not any("arms or lobes" in c["prompt"] for c in vision.calls)


def test_a_spinning_blur_isnt_called_gone_only_an_empty_spot_is(events, clock, monkeypatch):
    service, orchestrator, vision, watch = _watching_spinner(monkeypatch, "object")
    for _ in range(3):
        clock.now += camera_mode.WATCH_GONE_GAP_S + 1
        _run(service.look(JPEG))
    assert service.watching is not None
    assert vision.calls[-1]["prompt"] == camera_mode.THERE_PROMPT                 # its own spot, not "a spinner?"
    vision.answer = "Empty."
    for _ in range(2):
        clock.now += camera_mode.WATCH_GONE_GAP_S + 1
        _run(service.look(JPEG))
    assert service.watching is None
    said = [d["text"] for k, d in events if k == "conversation.message"]
    assert said[-1] == "The fidget spinner disappeared from view, so I've stopped watching."


def test_a_spinner_with_no_known_spot_is_never_called_gone(events, clock, monkeypatch):
    service, orchestrator, vision, watch = _watching_spinner(monkeypatch, "No.", box=False)
    for _ in range(3):
        clock.now += camera_mode.WATCH_GONE_GAP_S + 1
        _run(service.look(JPEG))
    assert service.watching is not None
    assert not any("anywhere in this camera picture" in c["prompt"] for c in vision.calls)


def test_the_screen_watches_sharpness_and_keeps_watching_when_told():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "frontend" / "src" / "components" / "CameraMode.tsx").read_text(
        encoding="utf-8")
    assert "sharpAgain" in source and "keep_watching" in source and "spin: !!detail.spin" in source
    assert "finish('stopped', sharpAgain)" in source
