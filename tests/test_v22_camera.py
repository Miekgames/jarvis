"""2.2 camera mode: ORION looks through the camera with you and asks about what it sees.

From the owner: a new mode, like sleep mode -- the live camera fills the screen, the particles move to a
corner, and when ORION is curious about something it asks ("what's that rectangle in the middle?" for a
keyboard); it can pull live info and videos about a thing. The camera, the vision model and the web are all
stand-ins here: nothing real is opened, looked at or searched.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import camera_mode
from backend.services.camera_mode import CameraMode, is_product, key_of, parse_things, youtube_id

ROOT = Path(__file__).resolve().parents[1]
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
SEES = "keyboard | middle | flat black rectangle\nperson | left | someone sitting\nmug | bottom left | white round cup"


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class _Vision:
    def __init__(self, answer=SEES, fail=None):
        self.answer, self.fail, self.calls = answer, fail, []

    async def describe_frame(self, data, prompt, allow_cloud=False, media_type="image/jpeg", max_tokens=300):
        self.calls.append({"bytes": len(data), "allow_cloud": allow_cloud, "media_type": media_type,
                           "prompt": prompt})
        if self.fail:
            raise RuntimeError(self.fail)
        return self.answer


class _Permissions:
    def __init__(self, camera=True):
        self.camera = camera

    def allowed(self, key):
        return self.camera if key == "camera.view" else True


class _Orchestrator:
    active_conversation_id = "conv1"

    def __init__(self):
        self.saved = []

    async def _save_message(self, conversation_id, role, text, blocks):
        self.saved.append((conversation_id, role, text))
        return "m1"


class _Store:
    def __init__(self, data=None):
        self.data = data or {}

    def get_cached(self, key, default=None):
        return self.data.get(key, default)


class _Web:
    def __init__(self, results=None, videos=None):
        self.queries = []
        self.results = results if results is not None else [
            {"title": "Keychron K2 review", "url": "https://www.example.com/k2",
             "snippet": "The Keychron K2 is a compact wireless mechanical keyboard. It works with Mac and Windows."},
            {"title": "K2 on YouTube", "url": "https://www.youtube.com/watch?v=abcdefghijk", "snippet": ""}]
        self.found_videos = videos if videos is not None else [
            {"title": "K2 unboxing", "url": "https://youtu.be/ABCDEFGHIJK", "snippet": ""},
            {"title": "Not a video", "url": "https://www.example.org/x", "snippet": ""}]

    async def search(self, query, limit=6):
        self.queries.append(query)
        return self.found_videos if "youtube" in query else self.results


@pytest.fixture()
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(camera_mode.bus, "publish", lambda kind, data, source="": seen.append((kind, data)))
    return seen


@pytest.fixture()
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(camera_mode.time, "monotonic", fake)
    return fake


def _camera(vision=None, camera_allowed=True, web=None, store=None):
    orchestrator = _Orchestrator()
    service = CameraMode({"vision": vision or _Vision(), "permissions": _Permissions(camera_allowed),
                          "orchestrator": orchestrator, "web": web or _Web(), "settings_store": store or _Store()})
    return service, orchestrator


# -- reading what the vision model saw ---------------------------------------------------------------------------
def test_reading_the_vision_models_lines():
    text = ("Here's what I see:\n1. keyboard | middle | flat black rectangle\n- **mug** | bottom left | white cup\n"
            "name | where | looks\nA sentence with no bars.\n* lamp | top right")
    assert [{k: t[k] for k in ("name", "where", "looks")} for t in parse_things(text)] == [
        {"name": "keyboard", "where": "middle", "looks": "flat black rectangle"},
        {"name": "mug", "where": "bottom left", "looks": "white cup"},
        {"name": "lamp", "where": "top right", "looks": ""}]
    assert key_of("Keyboards") == key_of("a black keyboard") == "keyboard"
    assert key_of("glass") == "glass"


def test_a_thing_known_by_its_name():
    assert is_product("Logitech MX Master 3 mouse") and not is_product("keyboard")


def test_youtube_links_from_search_results():
    assert youtube_id("https://www.youtube.com/watch?v=abcdefghijk&t=3") == "abcdefghijk"
    assert youtube_id("https://youtu.be/ABCDEFGHIJK") == "ABCDEFGHIJK"
    assert youtube_id("https://m.youtube.com/shorts/abcdefghij_") == "abcdefghij_"
    assert youtube_id("https://www.example.com/watch?v=abcdefghijk") == ""
    assert youtube_id("https://www.youtube.com/watch?v=short") == ""


# -- on and off ---------------------------------------------------------------------------------------------------
def test_it_needs_its_permission(events, clock):
    camera, _ = _camera(camera_allowed=False)
    result = _run(camera.start())
    assert not result["ok"] and "Permissions" in result["message"] and not camera.on
    assert events == []


def test_on_and_off_like_sleep_mode(events, clock):
    camera, _ = _camera()
    started = _run(camera.start())
    assert started["ok"] and camera.on and "stop camera mode" in started["message"]
    # 3.0: it names the screen it opens on ("" here: no screen asked and no hub to pick one).
    assert events[-1] == ("camera.mode", {"on": True, "look_every_s": camera_mode.LOOK_EVERY_S, "screen": ""})
    camera.talked_about = "mug"
    again = _run(camera.start())
    assert again["message"] == "Camera mode is already on." and camera.talked_about == "mug", "said twice: nothing forgotten"
    camera.problem = "no vision model"
    stopped = _run(camera.stop())
    assert stopped["ok"] and not camera.on and "released" in stopped["message"] and camera.problem == ""
    assert events[-1][0] == "camera.mode" and events[-1][1]["on"] is False
    assert camera.talked_about == "" and camera.in_view == [] and camera.pending is None, "nothing kept"


# -- looking, without asking --------------------------------------------------------------------------------------
def test_it_never_asks_about_what_it_sees(events, clock):
    """The owner, 2.5.1: "remove the fact that orion asks questions about whats on my desk"."""
    vision = _Vision()
    camera, orchestrator = _camera(vision)
    started = _run(camera.start())
    assert "ask" not in started["message"] and "?" not in started["message"]
    for _ in range(40):                                # ten minutes of looking, new things coming into view
        clock.now += 15
        vision.answer = f"gadget {_} | middle | flat black rectangle\nLogitech MX Master {_} mouse | right | grey"
        seen = _run(camera.look(JPEG))
        assert seen["ok"] and len(seen["in_view"]) == 2 and "asked" not in seen
    assert orchestrator.saved == [] and camera.pending is None
    assert {kind for kind, _ in events} == {"camera.mode"}, "nothing said, nothing outlined"
    assert "Don't ask about those things" in camera.context_line(), "nor in the middle of an answer"
    assert all(call["allow_cloud"] is False and call["media_type"] == "image/jpeg" for call in vision.calls)


def test_stills_too_close_together_are_skipped(events, clock):
    vision = _Vision()
    camera, _ = _camera(vision)
    _run(camera.start())
    _run(camera.look(JPEG))
    clock.now += 1
    assert _run(camera.look(JPEG))["skipped"] is True
    assert len(vision.calls) == 1


def test_only_pictures_and_only_while_on(events, clock):
    camera, _ = _camera()
    assert _run(camera.look(JPEG))["on"] is False, "off: nothing is looked at"
    _run(camera.start())
    assert not _run(camera.look(b"not a picture"))["ok"]
    assert not _run(camera.look(b"\xff\xd8\xff" + b"0" * (camera_mode.MAX_FRAME_BYTES + 1)))["ok"]


def test_a_vision_problem_is_said_honestly(events, clock):
    camera, _ = _camera(_Vision(fail="Camera mode needs a local vision model (ollama pull gemma3)."))
    _run(camera.start())
    result = _run(camera.look(JPEG))
    assert not result["ok"] and result["on"] and "ollama pull gemma3" in result["message"]
    assert camera.on, "a problem doesn't end the mode"


def test_a_cloud_model_only_when_allowed(events, clock):
    vision = _Vision()
    camera, _ = _camera(vision, store=_Store({"camera": {"cloud": True}}))
    _run(camera.start())
    _run(camera.look(JPEG))
    assert vision.calls[-1]["allow_cloud"] is True


def test_never_left_on_by_accident(events, clock):
    camera, _ = _camera()
    _run(camera.start())
    clock.now += camera_mode.STALE_S + 1
    status = _run(camera.status())
    assert status["on"] is False and not camera.on


def test_turning_the_permission_off_ends_it(events, clock):
    camera, _ = _camera()
    _run(camera.start())
    camera.services["permissions"].camera = False
    assert _run(camera.look(JPEG))["on"] is False and not camera.on


def test_frames_are_never_written_anywhere():
    source = (ROOT / "backend/services/camera_mode.py").read_text(encoding="utf-8")
    for writes in ("write_bytes", "write_text", "open(", "imwrite", ".save("):
        assert writes not in source, writes
    vision = (ROOT / "backend/intelligence/vision.py").read_text(encoding="utf-8")
    frame = vision[vision.index("async def describe_frame"):vision.index("async def _local_choice")]
    assert "write" not in frame and "screenshot" not in frame


# -- learning more ----------------------------------------------------------------------------------------------
def test_learning_more_finds_what_it_is_and_videos(events, clock):
    web = _Web()
    camera, _ = _camera(web=web)
    _run(camera.start())
    result = _run(camera.learn_more("Keychron K2"))
    assert result["ok"] and web.queries == ["Keychron K2", "Keychron K2 site:youtube.com"]
    assert [v["id"] for v in result["videos"]] == ["ABCDEFGHIJK", "abcdefghijk"]
    assert result["videos"][0]["thumb"] == "https://i.ytimg.com/vi/ABCDEFGHIJK/mqdefault.jpg"
    assert [p["url"] for p in result["pages"]] == ["https://www.example.com/k2"], "videos aren't listed as pages"
    assert result["message"].startswith("A Keychron K2 -- nice. From example.com: The Keychron K2 is a compact")
    assert "2 videos beside the camera" in result["message"]
    assert ("camera.info", {k: result[k] for k in ("thing", "pages", "videos")}) in events
    assert camera.talked_about == "Keychron K2"


def test_videos_come_from_a_video_search(events, clock):
    class _VideoWeb(_Web):
        async def videos(self, query, limit=8):
            self.queries.append(("videos", query))
            return [{"title": "Beginner's guide", "url": "https://www.youtube.com/watch?v=BWQFUPm6XE0", "source": "YouTube"},
                    {"title": "Elsewhere", "url": "https://www.tiktok.com/@someone/video/1", "source": "TikTok"},
                    {"title": "Best of 2026", "url": "https://www.youtube.com/watch?v=_fthGXcfN34", "source": "YouTube"}]

    web = _VideoWeb()
    camera, _ = _camera(web=web)
    _run(camera.start())
    result = _run(camera.learn_more("mechanical keyboard"))
    assert web.queries == ["mechanical keyboard", ("videos", "mechanical keyboard")]
    assert [v["id"] for v in result["videos"]][:2] == ["BWQFUPm6XE0", "_fthGXcfN34"], "only videos that can play here"


def test_when_the_video_search_finds_nothing_youtube_is_searched(events, clock):
    class _NoVideos(_Web):
        async def videos(self, query, limit=8):
            self.queries.append(("videos", query))
            raise RuntimeError("Video search failed: No results found.")

    web = _NoVideos()
    camera, _ = _camera(web=web)
    _run(camera.start())
    result = _run(camera.learn_more("Keychron K2"))
    assert web.queries == ["Keychron K2", ("videos", "Keychron K2"), "Keychron K2 site:youtube.com"]
    assert [v["id"] for v in result["videos"]] == ["ABCDEFGHIJK", "abcdefghijk"]


def test_the_web_service_video_search(monkeypatch):
    import sys as _sys
    from types import ModuleType

    from backend.services.web import WebService

    class _Engine:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def videos(self, query, region, safesearch, max_results):
            assert query == "mechanical keyboard" and max_results == 5
            return [{"title": "Guide", "content": "https://www.youtube.com/watch?v=BWQFUPm6XE0",
                     "publisher": "YouTube", "description": "How they work"}]

    fake = ModuleType("ddgs")
    fake.DDGS = _Engine
    monkeypatch.setitem(_sys.modules, "ddgs", fake)
    web = WebService(SimpleNamespace(SEARCH_REGION="us-en"))
    found = _run(web.videos("mechanical keyboard", 5))
    assert found == [{"title": "Guide", "url": "https://www.youtube.com/watch?v=BWQFUPm6XE0",
                      "source": "YouTube", "snippet": "How they work"}]


def test_nothing_found_is_said_plainly(events, clock):
    camera, _ = _camera(web=_Web(results=[], videos=[]))
    _run(camera.start())
    assert _run(camera.learn_more("mystery gadget"))["message"] == "I couldn't find anything about mystery gadget."


# -- saying it ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, expected", [
    ("activate camera mode", ("camera_mode", {"on": True})),
    ("Orion, camera mode", ("camera_mode", {"on": True})),
    ("turn on camera mode please", ("camera_mode", {"on": True})),
    ("look through my camera", ("camera_mode", {"on": True})),
    ("stop camera mode", ("camera_mode", {"on": False})),
    ("turn off the camera", ("camera_mode", {"on": False})),
    ("exit camera mode", ("camera_mode", {"on": False})),
])
def test_saying_camera_mode(said, expected):
    from backend.ai.tools.camera_tools import camera_said

    assert camera_said(said) == expected


def test_asking_about_what_was_pointed_out(events, clock):
    from backend.ai.tools.camera_tools import camera_said

    vision = _Vision()
    camera, _ = _camera(vision)
    assert camera_said("it's my Keychron K2") is None, "not in camera mode: just words"
    _run(camera.start())
    clock.now += 10
    _run(camera.look(JPEG))
    assert "keyboard, flat black rectangle, middle" in camera.context_line(), "so “what's that black thing?” can be answered"
    assert camera_said("look it up") is None, "nothing pointed out yet"
    _run(camera.highlight("the mug"))
    assert camera_said("look it up") == ("camera_learn_more", {"thing": "mug"})
    vision.answer = "A keyboard."
    _run(camera.point(JPEG, [10, 10, 40, 40]))
    assert camera_said("it's a Keychron K2") == ("camera_learn_more", {"thing": "Keychron K2"})
    assert camera_said("look it up") == ("camera_learn_more", {"thing": "keyboard"})
    assert camera_said("yes") is None, "nothing was asked"
    line = camera.context_line()
    assert "Camera mode is on" in line and "Is that a keyboard at the top left? If so, I can look it up." in line
    assert "camera_learn_more" in line
    camera.pending, camera.talked_about = None, ""      # nothing pointed out: only plain look-ups and "it's my …"
    assert camera_said("look up mechanical keyboards") == ("camera_learn_more", {"thing": "mechanical keyboards"})
    assert camera_said("show me videos of the Keychron K2") == ("camera_learn_more", {"thing": "Keychron K2"})
    assert camera_said("it's my mechanical keyboard") == ("camera_learn_more", {"thing": "mechanical keyboard"})
    assert camera_said("that's a great idea") is None and camera_said("tell me about it") is None
    _run(camera.stop())
    assert camera_said("look up mechanical keyboards") is None, "not in camera mode: an ordinary search"
    assert camera.context_line() == "" and camera_mode.context_line() == ""


def test_the_tools(events, clock):
    from backend.ai.tools import build_registry

    camera, _ = _camera()
    screens = SimpleNamespace(client_count=0)                  # a number on the real hub, not a method
    registry = build_registry({"camera": camera, "hub": screens})
    tool = registry.get("camera_mode")
    assert tool.permission == "camera.view"
    nobody = _run(tool.handler(registry.context, on=True))
    assert not nobody.ok and "screen open" in nobody.message
    screens.client_count = 1
    assert _run(tool.handler(registry.context, on=True)).ok and camera.on
    assert _run(tool.handler(registry.context, on=False)).ok and not camera.on
    assert registry.get("camera_learn_more").permission == "web.search"


def test_the_public_edition_asks_before_the_camera():
    from backend.core.permissions import REGISTRY

    camera = [p for p in REGISTRY if p.key == "camera.view"]
    assert camera and camera[0].default is False and camera[0].risk == "medium"


# -- the vision model for a camera still ------------------------------------------------------------------------
class _Provider:
    def __init__(self, local=True):
        self.local, self.sent = local, []

    async def available(self):
        return True

    async def vision_model(self):
        return "gemma3" if self.local else None

    async def complete(self, messages, system, tools, model, max_tokens, temperature):
        self.sent.append(messages)
        return SimpleNamespace(text="keyboard | middle | flat black rectangle")


def _vision(providers, local_only=False):
    from backend.intelligence.vision import VisionService as Vision

    class _Settings:
        async def get(self, key, default=None):
            return {"privacy_mode": False, "cloud_ai": True} if key == "privacy" else default

    orchestrator = SimpleNamespace(providers=providers, spending=None, model_for=lambda _: "cloud-vision",
                                   _record_usage=lambda *a, **k: asyncio.sleep(0))
    return Vision(None, SimpleNamespace(local_only=local_only, ANTHROPIC_API_KEY=""), _Settings(), orchestrator, None)


def test_a_still_is_looked_at_by_the_local_model():
    ollama = _Provider()
    text = _run(_vision({"ollama": ollama}).describe_frame(JPEG, "what's here?"))
    assert text.startswith("keyboard")
    image = ollama.sent[0][0]["content"][0]
    assert image["type"] == "image" and image["source"]["media_type"] == "image/jpeg"


def test_no_local_model_and_no_cloud_says_how_to_fix_it():
    with pytest.raises(RuntimeError) as told:
        _run(_vision({}).describe_frame(JPEG, "what's here?"))
    assert "ollama pull gemma3" in str(told.value) and "Settings" in str(told.value)


# -- on screen ----------------------------------------------------------------------------------------------------
def _src(rel):
    return (ROOT / "frontend/src" / rel).read_text(encoding="utf-8")


def test_the_screen_takes_over_and_lets_go():
    view = _src("components/CameraMode.tsx")
    # The feed fills the screen; the particles go to a corner.
    assert "root.classList.toggle('camera-mode', cameraOn);" in view
    css = _src("styles/global.css")
    assert "html.camera-mode .stage {" in css and ".camera-view { position: fixed; inset: 0;" in css
    # A still every few seconds, small, never video; skipped while the last is being looked at or hidden.
    assert "canvas.toDataURL('image/jpeg', 0.7)" in view and "const width = 640;" in view
    assert "sendingRef.current || document.hidden" in view
    # The camera is let go of whenever the mode ends.
    assert view.count("getTracks().forEach((track) => track.stop())") >= 3
    # Clear that it's on, and one press to stop.
    assert "Camera on" in view and "Stop camera mode" in view
    # It comes when the mode is on (or was, before a reload), and stays to let the camera go.
    app = _src("App.tsx")
    assert "<Camera />" in app and "<CameraMode needed={on} />" in app and "api.get<{ on: boolean; screen?: string }>('/camera/status')" in app


def test_the_screen_hears_about_camera_mode():
    store = _src("state/store.ts")
    assert "case 'camera.mode':" in store and "case 'camera.info':" in store
    assert "if (event.data.speak && !via && !more) window.dispatchEvent(new CustomEvent('orion:speak'" in store
    assert "cameraOn: false" in store
    panels = _src("components/Panels.tsx")
    assert "Let a cloud model see the camera" in panels and "patch('camera', { cloud: v })" in panels


# -- highlighting (the owner: "make it able to highlight things", "you can say highlight it too") ------------------
from backend.services.camera_mode import box_from_text, box_from_where  # noqa: E402

BOXED = ("keyboard | middle | flat black rectangle | 25,45,75,70\n"
         "mug | bottom left | white round cup | 0.05, 0.70, 0.22, 0.95\n"
         "lamp | top right | tall silver lamp")


def test_boxes_from_the_vision_model_or_a_rough_region():
    things = parse_things(BOXED)
    assert things[0]["box"] == [25.0, 45.0, 75.0, 70.0] and things[0]["rough"] is False and things[0]["key"] == "keyboard"
    assert things[1]["box"] == [5.0, 70.0, 22.0, 95.0], "fractions are read as fractions"
    assert things[2]["rough"] is True and things[2]["box"] == box_from_where("top right") == [58.0, 0.0, 100.0, 42.0]
    assert box_from_text("100, 200, 500, 900") == [10.0, 20.0, 50.0, 90.0], "the 0-1000 scale some models use"
    assert box_from_text("50,50,50,50") is None and box_from_text("12, 40") is None and box_from_text("") is None
    assert box_from_where("middle") == [28.0, 28.0, 72.0, 72.0] and box_from_where("bottom left")[:2] == [0.0, 58.0]
    assert "left,top,right,bottom" in camera_mode.PROMPT


def _highlights(events):
    return [data for kind, data in events if kind == "camera.highlight"]


def test_an_outline_and_where_things_are(events, clock):
    camera, _ = _camera(_Vision(BOXED))
    _run(camera.start())
    clock.now += 10
    seen = _run(camera.look(JPEG))
    assert _highlights(events) == [], "only when something is pointed out"
    _run(camera.highlight("the keyboard"))
    outline = _highlights(events)[-1]
    assert outline["items"] == [{"key": "keyboard", "label": "keyboard", "box": [25.0, 45.0, 75.0, 70.0], "rough": False}]
    assert outline["ttl_s"] == camera_mode.HIGHLIGHT_S
    assert seen["in_view"][0]["key"] == "keyboard" and seen["in_view"][0]["box"], "the screen moves outlines with these"


def test_saying_highlight_it(events, clock):
    camera, _ = _camera(_Vision(BOXED))
    _run(camera.start())
    clock.now += 10
    _run(camera.look(JPEG))
    _run(camera.highlight("the keyboard"))
    it = _run(camera.highlight("it"))
    assert it["ok"] and it["message"] == "There -- the keyboard." and it["items"][0]["key"] == "keyboard"
    named = _run(camera.highlight("the mug"))
    assert named["ok"] and named["items"][0]["box"] == [5.0, 70.0, 22.0, 95.0] and named["items"][0]["label"] == "mug"
    assert _run(camera.highlight("that"))["items"][0]["key"] == "mug", "'that' is what was talked about last"
    missing = _run(camera.highlight("the banana"))
    assert not missing["ok"] and "I don't see a banana" in missing["message"] and "keyboard" in missing["message"]


def test_highlight_it_with_nothing_talked_about_is_a_best_guess(events, clock):
    camera, _ = _camera(_Vision("person | left | someone\nmug | bottom left | white cup | 5,70,22,95"))
    _run(camera.start())
    assert not _run(camera.highlight("it"))["ok"], "nothing seen yet: said plainly"
    _run(camera.look(JPEG))
    guess = _run(camera.highlight("this"))
    assert guess["guess"] is True and guess["message"] == "My best guess is this one. It looks like a mug."
    assert guess["items"][0]["label"] == "mug", "never a person first"


def test_learning_more_outlines_the_thing(events, clock):
    camera, _ = _camera(_Vision(BOXED))
    _run(camera.start())
    clock.now += 10
    _run(camera.look(JPEG))
    _run(camera.highlight("the keyboard"))
    _run(camera.learn_more("Keychron K2"))         # "it's my Keychron K2"
    assert _highlights(events)[-1]["items"][0] == {"key": "keyboard", "label": "Keychron K2",
                                                   "box": [25.0, 45.0, 75.0, 70.0], "rough": False}
    assert _run(camera.highlight("it"))["ok"]


def test_a_tap_on_the_feed(events, clock):
    vision = _Vision("A coffee mug.")
    camera, orchestrator = _camera(vision)
    assert not _run(camera.point(JPEG, [10, 10, 40, 40]))["ok"], "only while it's on"
    _run(camera.start())
    told = _run(camera.point(JPEG, [10, 10, 40, 40]))
    asked = "Is that a coffee mug at the top left? If so, I can look it up."      # 3.0: asked, where it is
    assert told["ok"] and told["name"] == "coffee mug" and told["message"] == asked
    assert vision.calls[-1]["prompt"] == camera_mode.POINT_PROMPT
    assert _highlights(events)[-1]["items"][0]["box"] == [10.0, 10.0, 40.0, 40.0]
    assert orchestrator.saved[-1][2] == asked, "said, and kept in the conversation"
    assert camera.pending["name"] == "coffee mug", "so 'look it up' works next"
    vision.answer = "Logitech MX Master 3"
    camera.pending["asked"] -= camera_mode.POINT_GAP_S + 1     # 3.0: a point just after a question is the same one
    assert _run(camera.point(JPEG, [40, 40, 60, 60]))["message"] == \
        "Is that a Logitech MX Master 3 in the middle? If so, I can look it up."
    assert not _run(camera.point(b"nope", [10, 10, 40, 40]))["ok"]


@pytest.mark.parametrize("said, thing", [
    ("highlight it", "it"), ("highlight that", "that"), ("highlight this", "this"),
    ("highlight the keyboard", "the keyboard"), ("can you outline the mug for me", "the mug"),
    ("point out my Keychron K2", "my Keychron K2"), ("circle that please", "that"),
])
def test_saying_highlight(events, clock, said, thing):
    from backend.ai.tools.camera_tools import camera_said

    camera, _ = _camera()
    assert camera_said(said) is None, "not in camera mode: just words"
    _run(camera.start())
    assert camera_said(said) == ("camera_highlight", {"thing": thing})


def test_the_highlight_tool(events, clock):
    from backend.ai.tools import build_registry

    camera, _ = _camera(_Vision(BOXED))
    registry = build_registry({"camera": camera})
    tool = registry.get("camera_highlight")
    assert tool.permission == "camera.view"
    assert not _run(tool.handler(registry.context, thing="keyboard")).ok, "camera mode off"
    _run(camera.start())
    _run(camera.look(JPEG))
    done = _run(tool.handler(registry.context, thing="keyboard"))
    assert done.ok and done.message == "There -- the keyboard."


def test_the_whole_picture_is_shown_not_cropped():
    """The owner, 2026-12-23: "the camera is a bit zoomed in". The feed was cropped to fill the window; now all of
    it shows, and outlines, taps and gestures are placed on the picture where it really is."""
    css = _src("styles/global.css")
    assert ".camera-view__feed { width: 100%; height: 100%; object-fit: contain; display: block; }" in css
    view = _src("components/CameraMode.tsx")
    assert "const scale = Math.min(box.width / vw, box.height / vh);" in view
    assert "Math.max(box.width / vw" not in view


def test_the_screen_draws_highlights_and_taps():
    view = _src("components/CameraMode.tsx")
    assert "addEventListener('orion:camera-highlight'" in view and "'/camera/point'" in view
    assert "object-fit: cover" in view or "pictureRect" in view
    assert "['--mark' as string]: mark.colour" in view, "each its own colour"
    assert "camera-view__mark--rough" in view and "camera-view__mark--fading" in view
    assert "case 'camera.highlight':" in _src("state/store.ts")
    css = _src("styles/global.css")
    assert ".camera-view__mark {" in css and "html.reduce-motion .camera-view__mark" in css


# -- 3.0, idea 5: camera mode is its own button again, with gestures -------------------------------------------------------
def test_camera_mode_has_its_own_button_beside_the_desk():
    from pathlib import Path

    top = (Path(__file__).resolve().parents[1] / "frontend/src/components/TopBar.tsx").read_text(encoding="utf-8")
    camera = top.index("onClick={() => void toggleCamera()}")
    desk = top.index("onClick={() => void toggleDesk()}")
    assert camera < desk and "{desk && (" in top[camera:desk + 200], "Camera always; Desk beside it on a PC"
    assert "{desk ? (" not in top, "the desk no longer takes the camera's place"


def test_gestures_are_the_owners_and_stay_on_the_screen():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "frontend/src"
    camera = (src / "components/CameraMode.tsx").read_text(encoding="utf-8")
    rules = (src / "lib/gestures.ts").read_text(encoding="utf-8")
    # A held point is the same as a tap; a thumbs up says "look it up"; an open hand clears -- nothing by itself.
    assert "if (state.firedNow === 'point' && state.at) void lookAt(state.at.x, state.at.y);" in camera
    assert "void send('look up what I’m pointing at', 'camera');" in camera
    assert "setMarks({});" in camera and "useStore.setState({ cameraInfo: null });" in camera
    # The tracker runs only while camera mode and gestures are on, and lets go when either goes off.
    assert "if (!cameraOn || !gestures) {" in camera and "hands?.close();" in camera
    # A switch on the screen, remembered on this screen; a phone taps instead.
    assert "rememberGestures(!gestures);" in camera and "(pointer: coarse)" in rules
    assert "export const POINT_MS = 900;" in rules and "export const COOL_MS = 2500;" in rules


# -- 3.0, idea 5: "Is that a mug in the middle? If so, I can look it up." -- then it listens ---------------------------
@pytest.mark.parametrize("box, said", [
    ([40, 40, 60, 60], "in the middle"), ([5, 40, 25, 60], "on the left"), ([75, 40, 95, 60], "on the right"),
    ([40, 5, 60, 25], "at the top"), ([40, 75, 60, 95], "at the bottom"), ([5, 5, 25, 25], "at the top left"),
    ([75, 75, 95, 95], "at the bottom right"),
])
def test_where_in_the_picture(box, said):
    assert camera_mode.place_of(box) == said


def test_the_question_reads_right():
    assert camera_mode.asking_about("mug", "in the middle") == "Is that a mug in the middle? If so, I can look it up."
    assert camera_mode.asking_about("apple", "on the left").startswith("Is that an apple on the left?")
    assert camera_mode.asking_about("headphones", "on the right") == \
        "Are those headphones on the right? If so, I can look them up."
    assert camera_mode.asking_about("glass", "at the top").startswith("Is that a glass")
    assert camera_mode.asking_about("my Keychron K2", "in the middle").startswith("Is that my Keychron K2 in")


def test_the_answer_to_it(events, clock):
    from backend.ai.tools.camera_tools import camera_answer

    vision = _Vision("A coffee mug.")
    camera, _ = _camera(vision)
    _run(camera.start())
    assert camera_answer("yes") is None, "nothing asked yet: \"yes\" is for something else"
    told = _run(camera.point(JPEG, [40, 40, 60, 60]))
    said = [d for kind, d in events if kind == "conversation.message"][-1]
    assert said["text"] == told["message"] and said["speak"] and said["answer"], "said out loud, and listened after"
    for yes in ("yes", "Yeah.", "yep, look it up", "yes please", "that's right", "go ahead", "Orion, yes"):
        assert camera_answer(yes) == ("camera_learn_more", {"thing": "coffee mug"}), yes
    assert camera_answer("no, it's a pencil cup") == ("camera_learn_more", {"thing": "pencil cup"})
    assert camera_answer("nope, that's my travel mug") == ("camera_learn_more", {"thing": "travel mug"})
    assert camera_answer("no thanks") == ("camera_answer", {"say": "Okay.", "then": "close"})
    assert camera_answer("what time is it") is None and camera_answer("stop camera mode") is None
    assert camera_answer("no") == ("camera_answer", {"say": "Okay. What is it?", "then": "what"})
    camera.answered("what")
    assert camera_answer("a pencil cup") == ("camera_learn_more", {"thing": "pencil cup"}), "the answer to “what is it?”"
    assert camera_answer("stop camera mode") is None, "a command still works"
    camera.answered("close")
    assert camera_answer("yes") is None and camera_answer("a pencil cup") is None, "closed"
    # Two minutes on, "yes" is about something else.
    _run(camera.point(JPEG, [40, 40, 60, 60]))
    camera.pending["asked"] -= camera_mode.ASK_S + 1
    assert camera_answer("yes") is None


def test_it_never_asks_by_itself(events, clock):
    # 2.5.1 still stands: looking around asks nothing; only what the owner points at or taps gets the question.
    camera, _ = _camera(_Vision(SEES))
    _run(camera.start())
    clock.now += 10
    _run(camera.look(JPEG))
    assert not [d for kind, d in events if kind == "conversation.message"], "nothing said about what it sees"
    assert camera.pending is None and not camera.question_waiting()


def test_the_screens_and_the_pc_listen_after_it(monkeypatch):
    from pathlib import Path

    from backend.voice import follow_up

    question = "Is that a coffee mug in the middle? If so, I can look it up."
    assert not follow_up.ends_with_question(question), "its last sentence isn't a question..."
    follow_up.ask_for_answer(question)
    assert follow_up.answer_wanted(question) and follow_up.answer_wanted(question.replace("?", "? "))
    assert not follow_up.answer_wanted("Okay.") and not follow_up.answer_wanted("It's noon.")
    monkeypatch.setattr(follow_up.time, "time", lambda: 10 ** 10)
    assert not follow_up.answer_wanted(question), "only for a minute"
    root = Path(__file__).resolve().parents[1]
    routes = (root / "backend/api/ai_routes.py").read_text(encoding="utf-8")
    assert "asked = answer_wanted(said)" in routes and "hotword.follow_up(said, asked=asked)" in routes
    hotword = (root / "backend/voice/hotword.py").read_text(encoding="utf-8")
    assert "if not asked and not wants_answer(spoken):" in hotword
    bar = (root / "frontend/src/components/CommandBar.tsx").read_text(encoding="utf-8")
    assert "(!wanted && !wantsAnswer(clean))" in bar and "(!lastInputWasSpokenRef.current && !wanted)" in bar
    store = (root / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "if (event.data.speak && event.data.answer && !via && !more) {" in store


async def test_the_pc_listens_after_it_without_a_question_mark(monkeypatch):
    from backend.voice.hotword import HotwordService

    heard = []
    service = HotwordService.__new__(HotwordService)
    service.settings_store = None
    service.reset_follow_ups = lambda: heard.append("reset")

    async def listen_now(follow_up=False):
        heard.append(("listen", follow_up))
        return {"ok": True}
    service.listen_now = listen_now
    monkeypatch.setattr("backend.voice.follow_up.SETTLE_S", 0)
    # 3.0: a question mark anywhere is listened after now; a plain reply still isn't.
    await service.follow_up("That's a mug in the middle. It's white.", {})
    assert heard == ["reset"], "a plain reply with no question and no offer isn't followed"
    await service.follow_up("Is that a mug in the middle? If so, I can look it up.", {}, asked=True)
    assert heard[-1] == ("listen", True)


async def test_yes_goes_to_the_look_up_before_anything_else(monkeypatch, events, clock):
    from backend.ai.orchestrator import Orchestrator

    camera, _ = _camera(_Vision("A coffee mug."))
    await camera.start()
    await camera.point(JPEG, [40, 40, 60, 60])
    looked = []

    class Registry:
        context = None

        def get(self, name):
            return name

        async def dispatch(self, tool, arguments, conversation_id=None):
            looked.append((tool, arguments))
            return SimpleNamespace(ok=True, message="A coffee mug: here's what I found.", data={})
    orch = Orchestrator.__new__(Orchestrator)
    orch.registry = Registry()
    orch._last_tool = {}
    monkeypatch.setattr("backend.ai.orchestrator._keep_extras", lambda *a, **k: None)
    assert await orch._plain_camera_answer("yes", "c1") == "A coffee mug: here's what I found."
    assert looked == [("camera_learn_more", {"thing": "coffee mug"})]
    await camera.point(JPEG, [40, 40, 60, 60])
    assert await orch._plain_camera_answer("no", "c1") == "Okay. What is it?"
    assert camera.pending.get("what_at") and await orch._plain_camera_answer("a pencil cup", "c1")
    assert looked[-1] == ("camera_learn_more", {"thing": "pencil cup"})


# -- 3.0: questions about what's in front of the camera (the owner's, 2026-12-23) ----------------------------------------
def test_a_question_is_answered_by_the_vision_model_from_the_newest_still(events, clock):
    vision = _Vision()
    camera, _ = _camera(vision)
    assert _run(camera.ask("what am I holding?"))["message"].startswith("Camera mode isn't on")
    _run(camera.start())
    assert "haven't had a picture" in _run(camera.ask("what am I holding?"))["message"]
    _run(camera.look(JPEG))
    vision.answer = "  A silver Dell XPS laptop,\n with a black keyboard. "
    clock.now += 1
    done = _run(camera.ask("what kind of laptop am I holding up?"))
    assert done == {"ok": True, "message": "A silver Dell XPS laptop, with a black keyboard."}
    asked = vision.calls[-1]
    assert "what kind of laptop am I holding up?" in asked["prompt"] and "Don't describe the rest" in asked["prompt"]
    assert asked["allow_cloud"] is False                       # local unless the owner let a cloud model see
    clock.now += camera_mode.STILL_FRESH_S + 1
    assert "haven't had a picture" in _run(camera.ask("and now?"))["message"]       # an old still isn't used
    _run(camera.stop())
    assert camera._still == b""                                # kept in memory only while camera mode is on


def test_a_still_skipped_for_looking_is_still_the_one_a_question_uses(events, clock):
    vision = _Vision()
    camera, _ = _camera(vision)
    _run(camera.start())
    _run(camera.look(JPEG))
    newer = b"\x89PNG\r\n\x1a\n" + b"\x01" * 50
    clock.now += 0.5                                           # too soon to look at again
    assert _run(camera.look(newer)).get("skipped")
    _run(camera.ask("what am I pointing at?"))
    assert vision.calls[-1]["bytes"] == len(newer) and vision.calls[-1]["media_type"] == "image/png"


def test_a_question_says_why_when_it_cant_look(events, clock):
    camera, _ = _camera(_Vision())
    _run(camera.start())
    _run(camera.look(JPEG))
    camera.services["vision"] = _Vision(fail="Ollama is busy")
    assert _run(camera.ask("what do you see?")) == {"ok": False, "message": "I couldn't look just now: Ollama is busy"}
    camera.services["vision"] = _Vision(answer="   ")
    assert "couldn't make it out" in _run(camera.ask("what do you see?"))["message"]
    camera.services["permissions"] = _Permissions(camera=False)
    assert _run(camera.ask("what do you see?"))["message"] == "The Camera mode permission is off." and not camera.on


@pytest.mark.parametrize("said", ["what am i pointing at?", "what kind of laptop am i holding up?", "what do you see?",
                                  "what am I holding", "what's this thing I'm holding", "what is in my hand",
                                  "how many fingers am I holding up?", "can you see my mug?", "what colour is this",
                                  "what does this say?", "Orion, what am I wearing right now?", "can you tell me what you see"])
def test_questions_about_the_picture_go_to_the_camera_while_its_on(said, events, monkeypatch):
    from backend.ai.tools.camera_tools import camera_said

    camera, _ = _camera()
    monkeypatch.setattr(camera_mode, "CURRENT", camera)
    assert camera_said(said) is None                           # off: not the camera's
    _run(camera.start())
    tool, arguments = camera_said(said)
    assert tool == "camera_ask" and arguments["question"]


@pytest.mark.parametrize("said", ["what am I doing tomorrow", "where are my keys", "what's the weather", "what's this",
                                  "read it to me", "what time is it"])
def test_other_questions_arent_the_cameras(said, events, monkeypatch):
    from backend.ai.tools.camera_tools import camera_said

    camera, _ = _camera()
    monkeypatch.setattr(camera_mode, "CURRENT", camera)
    _run(camera.start())
    assert camera_said(said) is None


@pytest.mark.parametrize("said", ["deactivate camera mode", "delete camera mode.", "de-activate the camera mode",
                                  "turn camera mode off", "shut off the camera", "please stop camera mode"])
def test_more_ways_to_turn_camera_mode_off(said):
    from backend.ai.tools.camera_tools import camera_said

    assert camera_said(said) == ("camera_mode", {"on": False})


def test_the_camera_question_tool_needs_the_camera_permission():
    from backend.ai.tools import build_registry

    tool = build_registry({}).get("camera_ask")
    assert tool is not None and tool.permission == "camera.view"
