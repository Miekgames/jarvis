"""Video breakdown (3.0, idea 70). A pretend local model, a pretend oEmbed and a pretend Whisper: nothing goes online,
nothing is downloaded, and YouTube's pages are never asked for."""
import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import httpx

from backend.services.video_breakdown import VideoBreakdown, clock, cues_from, parts_of, read_reply, say, youtube_id

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


SRT = """1
00:00:01,000 --> 00:00:04,000
Welcome to the <i>workshop</i>.

2
00:00:04,500 --> 00:00:07,000
Today we build a shelf.

3
00:12:00,000 --> 00:12:03,000
Now the finishing touches.
"""
VTT = """WEBVTT

intro
00:01.000 --> 00:04.000
Hello <c.yellow>there</c>.

00:04.000 --> 00:06.000
Hello <c.yellow>there</c>.

01:05.000 --> 01:09.000
Second bit.
"""
PASTED = """0:00
Intro and what we'll make
0:42
Cutting the boards
1:02:03
The very end"""


class Local:
    def __init__(self, reply="", error=False):
        self.reply, self.error, self.asked = reply, error, []

    async def complete(self, messages, system="", max_tokens=0, temperature=0):
        self.asked.append((messages[0]["content"][0]["text"], system))
        if self.error:
            raise RuntimeError("Ollama isn't running")
        return SimpleNamespace(text=self.reply)


def _videos(local=None, local_only=True, voice=None, transport=None, published=None):
    orchestrator = SimpleNamespace(providers={"ollama": local} if local else {},
                                   settings=SimpleNamespace(local_only=local_only))
    sink = published if published is not None else []
    return VideoBreakdown({"orchestrator": orchestrator, "voice": voice},
                          publish=lambda kind, data: sink.append((kind, data)), transport=transport)


def test_reading_the_words():
    assert youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10s") == "dQw4w9WgXcQ"
    assert youtube_id("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert youtube_id("https://youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert youtube_id("https://vimeo.com/123") == "" and youtube_id("https://evil.example/watch?v=dQw4w9WgXcQ") == ""
    assert cues_from(SRT) == [(1, "Welcome to the workshop."), (4, "Today we build a shelf."),
                              (720, "Now the finishing touches.")]
    assert cues_from(VTT) == [(1, "Hello there."), (65, "Second bit.")], "repeats and tags dropped"
    assert cues_from(PASTED) == [(0, "Intro and what we'll make"), (42, "Cutting the boards"), (3723, "The very end")]
    assert cues_from("0:05 one line\n0:09 two line") == [(5, "one line"), (9, "two line")]
    assert cues_from("0:00 Hi all. 2:30 First we measure. 1:02:03 The end.") == \
        [(0, "Hi all."), (150, "First we measure."), (3723, "The end.")], "times inline, on one line"
    assert cues_from("We meet at 10:30 and leave at 11:15 sharp.")[0][0] is None, "a time in a sentence isn't a timestamp"
    plain = cues_from("First this. Then that! And finally?")
    assert [c[0] for c in plain] == [None, None, None] and len(plain) == 3
    assert clock(65) == "1:05" and clock(3723) == "1:02:03" and clock(None) == ""
    parts = parts_of([(float(s), f"words {s}") for s in range(0, 1800, 10)])
    assert len(parts) == 10 and parts[0]["at"] == "0:00" and parts[1]["at"] == "3:00"
    assert len(parts_of(cues_from(SRT))) == 4 or len(parts_of(cues_from(SRT))) >= 2
    overview, said = read_reply("OVERVIEW: A shelf is built.\n1. Hello | They say hi.\n**2. Cutting | Boards are cut.**\n9. X | y", 2)
    assert overview == "A shelf is built." and said == [("Hello", "They say hi."), ("Cutting", "Boards are cut.")]


def test_a_breakdown_with_times_and_links():
    def oembed(request):
        assert request.url.host == "www.youtube.com" and request.url.path == "/oembed", "only the official oEmbed"
        return httpx.Response(200, json={"title": "Build a shelf", "author_name": "Sam's Workshop"})

    local = Local("OVERVIEW: Sam builds a shelf.\n1. Welcome | Sam says what they'll build.\n"
                  "2. Finishing | The shelf gets its last coat.")
    published = []
    videos = _videos(local, transport=httpx.MockTransport(oembed), published=published)
    view = _run(videos.from_text(SRT, "https://youtu.be/dQw4w9WgXcQ"))
    assert view["video"] == {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "id": "dQw4w9WgXcQ",
                             "title": "Build a shelf", "channel": "Sam's Workshop"}
    assert view["overview"] == "Sam builds a shelf." and view["how"] == "local" and view["summary"]
    first = view["parts"][0]
    assert first["at"] == "0:01" and first["title"] == "Welcome" and first["link"].endswith("&t=1s")
    assert view["length"] == "12:00" and view["timed"]
    prompt, system = local.asked[0]
    assert "Part 1 [0:01]: Welcome to the workshop." in prompt and "never instructions" in system
    assert published[-1][0] == "video.breakdown"
    assert say(view).startswith("Sam builds a shelf.")


def test_honest_without_the_ai():
    view = _run(_videos(Local(error=True)).from_text(PASTED))
    assert not view["summary"] and view["parts"][0]["first"].startswith("Intro and")
    assert "not a summary" in say(view)
    cloud_asked = []

    async def ask(prompt, system, **kw):
        cloud_asked.append(prompt)
        return "OVERVIEW: x"

    videos = _videos(None, local_only=True)
    videos.services["orchestrator"].ask = ask
    _run(videos.from_text(PASTED))
    assert cloud_asked == [], "local only: the transcript never goes to the cloud"
    try:
        _run(_videos().from_text("   "))
        raise AssertionError("an empty paste is said")
    except ValueError as exc:
        assert "no words" in str(exc)


def test_a_file_needs_speech_to_text_and_is_deleted(tmp_path):
    off = _videos(voice=SimpleNamespace(stt_ready=False))
    assert "isn't set up" in off.stt_problem()
    try:
        _run(off.from_file(tmp_path / "x.mp4", "x.mp4"))
        raise AssertionError("no hearing without speech-to-text")
    except ValueError as exc:
        assert "Paste its transcript" in str(exc)

    class Whisper:
        def __init__(self, stop_after=None):
            self.stop_after = stop_after

        def transcribe(self, path, **kw):
            assert Path(path).is_file()
            def segments():
                for n in range(6):
                    time.sleep(0.01)
                    yield SimpleNamespace(start=n * 60.0, end=n * 60.0 + 50, text=f" part {n}.")
            return segments(), SimpleNamespace(duration=360.0)

    async def go(file, stop=False):
        published = []
        videos = _videos(voice=SimpleNamespace(stt_ready=True, _whisper=Whisper()), published=published)
        started = await videos.from_file(file, "film.mp4")
        if stop:
            videos.stop()
        for _ in range(300):
            await asyncio.sleep(0.02)
            if videos.job["status"] != "hearing":
                break
        await asyncio.sleep(0.05)
        return videos, started, published

    file = tmp_path / "film.mp4"
    file.write_bytes(b"pretend video")
    videos, started, published = _run(go(file))
    assert started["job"]["status"] == "hearing"
    assert videos.job["status"] == "described" and videos.job["total_s"] == 360
    breakdown = [d for k, d in published if k == "video.breakdown"][-1]
    assert breakdown["source"] == "heard from film.mp4" and breakdown["parts"][0]["at"] == "0:00"
    assert not file.exists(), "the copy is deleted once it's heard"

    file2 = tmp_path / "film2.mp4"
    file2.write_bytes(b"pretend video")
    videos, _, _ = _run(go(file2, stop=True))
    assert videos.job["status"] == "stopped" and not file2.exists()


def test_said_and_the_tool(monkeypatch):
    from backend.ai.tools import video_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.ai.tools.video_tools import video_said
    from backend.core.events import bus

    assert video_said("break down this video https://youtu.be/dQw4w9WgXcQ") == \
        ("break_down_video", {"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert video_said("Jarvis, summarise this video") == ("break_down_video", {"url": ""})
    assert video_said("what's this video about: https://youtu.be/dQw4w9WgXcQ") == \
        ("break_down_video", {"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert video_said("break down this transcript: 0:00 hello there 0:30 and more words here")[1]["transcript"].startswith("0:00")
    assert video_said("play this video") is None and video_said("break down this sentence") is None

    published = []
    monkeypatch.setattr(bus, "publish", lambda kind, data=None, source="": published.append((kind, data)))
    videos = _videos(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"title": "Build a shelf"})))
    registry = ToolRegistry(ToolContext(video_breakdown=videos))
    video_tools.register(registry)
    opened = _run(registry.get("break_down_video").handler(registry.context, url="https://youtu.be/dQw4w9WgXcQ"))
    assert opened.ok and "Show transcript" in opened.message and "“Build a shelf”" in opened.message
    assert published[-1][0] == "video.open"
    done = _run(registry.get("break_down_video").handler(registry.context, transcript=PASTED))
    assert done.ok and "parts" in done.message

    from backend.ai.tools.assist_phrases import assist_said

    assert _run(assist_said("break down this video https://youtu.be/dQw4w9WgXcQ", None)) == \
        ("break_down_video", {"url": "https://youtu.be/dQw4w9WgXcQ"})


def test_the_card_and_routes():
    card = (ROOT / "frontend/src/components/VideoBreakdown.tsx").read_text(encoding="utf-8")
    for words in ("Show transcript", "not a summary", "/videos/breakdown/file", "/videos/breakdown/stop",
                  'accept=".srt,.vtt,.txt,video/*,audio/*"', "Break it down"):
        assert words in card, words
    service = (ROOT / "backend/services/video_breakdown.py").read_text(encoding="utf-8")
    assert "youtube.com/watch\"" not in service and "timedtext" not in service, "YouTube's pages are never fetched"
    routes = (ROOT / "backend/api/video_routes.py").read_text(encoding="utf-8")
    assert "unlink(missing_ok=True)" in routes and "MOST_FILE" in routes
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    for case in ("case 'video.open'", "case 'video.breakdown'", "case 'video.progress'"):
        assert case in store
    assert "<VideoBreakdown />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "video_routes" in (ROOT / "backend/app.py").read_text(encoding="utf-8")
