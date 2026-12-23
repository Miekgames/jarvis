"""Window layouts (3.0, the owner's list 33). The windows and screens are pretend: nothing on the PC moves."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from backend.ai.tools.window_layout_tools import layout_said
from backend.services.window_layouts import SPOTS, WindowLayouts, box_of, box_on, spot_name

SCREENS = [(0, 0, 1920, 1040), (1920, 0, 3840, 1040)]          # two screens, taskbar off the bottom


@dataclass
class Win:
    handle: int
    title: str
    process: str
    pid: int = 1


class PretendApps:
    def __init__(self, windows):
        self.open = list(windows)

    async def windows(self):
        return list(self.open)


class PretendDesk:
    def __init__(self, rects, screens=SCREENS):
        self.rects, self.screens, self.states, self.calls = dict(rects), screens, {}, []

    def monitors(self):
        return list(self.screens)

    def rect(self, handle):
        return self.rects[handle]

    def state(self, handle):
        return self.states.get(handle, "normal")

    def place(self, handle, left, top, width, height):
        self.calls.append(("place", handle, left, top, width, height))
        self.rects[handle] = (left, top, left + width, top + height)
        self.states[handle] = "normal"

    def maximize(self, handle):
        self.calls.append(("max", handle))
        self.states[handle] = "max"

    def minimize(self, handle):
        self.calls.append(("min", handle))
        self.states[handle] = "min"


async def _instant(seconds):
    return None


@pytest.fixture()
def desk_and_layouts(settings_store):
    chrome, code = Win(1, "News - Google Chrome", "chrome"), Win(2, "main.py - Visual Studio Code", "Code")
    apps = PretendApps([chrome, code])
    desk = PretendDesk({1: (100, 100, 900, 700), 2: (200, 150, 1200, 900)})
    launched = []

    def launch(name):
        launched.append(name)
        if name == "Spotify":
            apps.open.append(Win(3, "Spotify Premium", "Spotify"))
            desk.rects[3] = (10, 10, 500, 500)
            return {"ok": True, "message": "Opened Spotify."}
        return {"ok": False, "message": f"I couldn't find {name}."}

    services = {"settings_store": settings_store, "apps_ui": apps}
    return desk, WindowLayouts(services, desk=desk, launch=launch, sleep=_instant), apps, launched


def test_boxes_and_spots():
    assert box_on(SCREENS[0], SPOTS["left"]) == (0, 0, 960, 1040)
    assert box_on(SCREENS[1], SPOTS["top-right"]) == (2880, 0, 960, 520)
    assert box_of((960, 0, 1920, 1040), SCREENS[0]) == (0.5, 0.0, 1.0, 1.0)
    assert spot_name((0.49, 0.0, 1.0, 0.98)) == "right"


def test_said_instantly():
    assert layout_said("put Chrome on the left") == ("snap_window", {"app": "Chrome", "spot": "left", "screen": ""})
    assert layout_said("move Spotify to the top right corner")[1]["spot"] == "top-right"
    assert layout_said("move Discord to my other screen") == (
        "snap_window", {"app": "Discord", "spot": "", "screen": "my other screen"})
    assert layout_said("VS Code and Chrome side by side") == ("side_by_side", {"first": "VS Code", "second": "Chrome"})
    assert layout_said("save this layout as coding") == ("window_layout", {"action": "save", "name": "coding"})
    assert layout_said("set up my coding layout") == ("window_layout", {"action": "restore", "name": "coding"})
    assert layout_said("put them back") == ("windows_put_back", {})
    assert layout_said("put the window back") == ("windows_put_back", {})
    assert layout_said("put it back") is None, "that one brings back what was forgotten (restore_memory)"
    # JARVIS's own cards, and "it" (the AI knows what that is), aren't window moves.
    assert layout_said("move the clock to the left") is None and layout_said("put the weather widget on the right") is None
    assert layout_said("move it to the left") is None


async def test_snap_and_put_back(desk_and_layouts):
    desk, layouts, _, _ = desk_and_layouts
    done = await layouts.snap("chrome", "left")
    assert done == {"app": "Chrome", "spot": "left", "screen": 1, "screens": 2}
    assert desk.rects[1] == (0, 0, 960, 1040)
    moved = await layouts.snap("vs code", "", "my other screen")
    assert moved["screen"] == 2 and desk.rects[2][0] >= 1920, "the same place, on the other screen"
    assert await layouts.put_back() == 1 and desk.rects[2] == (200, 150, 1200, 900)
    with pytest.raises(LookupError, match="no Discord window"):
        await layouts.snap("Discord", "right")


async def test_side_by_side(desk_and_layouts):
    desk, layouts, _, _ = desk_and_layouts
    done = await layouts.side_by_side("VS Code", "the browser")
    assert done == {"left": "VS Code", "right": "Chrome"}
    assert desk.rects[2] == (0, 0, 960, 1040) and desk.rects[1] == (960, 0, 1920, 1040)


async def test_save_and_set_up_a_layout_opening_whats_missing(desk_and_layouts, settings_store):
    desk, layouts, apps, launched = desk_and_layouts
    await layouts.side_by_side("chrome", "code")
    desk.states[2] = "max"
    apps.open.append(Win(3, "Spotify Premium", "Spotify"))
    desk.rects[3] = (2880, 520, 3840, 1040)                       # bottom right of the second screen
    saved = await layouts.save("Coding")
    assert saved["name"] == "coding" and [w["app"] for w in saved["windows"]] == ["chrome", "code", "spotify"]
    assert saved["windows"][1]["box"] == list(SPOTS["full"]) and saved["windows"][2]["screen"] == 1
    # Later: windows moved about, Spotify closed.
    desk.rects.update({1: (300, 300, 700, 700), 2: (50, 50, 600, 600)})
    desk.states[2] = "normal"
    apps.open = [w for w in apps.open if w.process != "Spotify"]
    done = await layouts.restore("coding layout")
    assert launched == ["Spotify"] and done["opened"] == ["Spotify"] and done["missing"] == []
    assert desk.rects[1] == (0, 0, 960, 1040) and desk.states[2] == "max"
    assert desk.rects[3] == (2880, 520, 3840, 1040)
    assert [p["spot"] for p in done["placed"]] == ["left", "full", "bottom-right"]
    with pytest.raises(LookupError, match="Yours: coding"):
        await layouts.restore("gaming")
    assert await layouts.delete("coding") and await layouts.all() == {}


async def test_an_app_that_wont_open_is_said(desk_and_layouts, settings_store):
    desk, layouts, apps, launched = desk_and_layouts
    apps.open.append(Win(4, "Obsidian", "Obsidian"))
    desk.rects[4] = (0, 0, 960, 1040)
    await layouts.save("notes")
    apps.open = [w for w in apps.open if w.process != "Obsidian"]
    done = await layouts.restore("notes")
    assert launched == ["Obsidian"] and done["missing"] == ["Obsidian"]


async def test_the_tool_replies(desk_and_layouts):
    from backend.ai.tools import window_layout_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    _, layouts, _, _ = desk_and_layouts
    registry = ToolRegistry(ToolContext(window_layouts=layouts))
    window_layout_tools.register(registry)
    snapped = await registry.get("snap_window").handler(registry.context, app="Chrome", spot="right")
    assert snapped.ok and snapped.message == "Chrome is on the right. Say “put the window back” to undo."
    saved = await registry.get("window_layout").handler(registry.context, action="save", name="work")
    assert saved.ok and saved.message.startswith("Saved your work layout: Chrome and VS Code.")
    listed = await registry.get("window_layout").handler(registry.context, action="list")
    assert listed.message == "Your layouts: work."
    back = await registry.get("windows_put_back").handler(registry.context)
    assert back.ok


async def test_a_card_on_jarvis_screen_goes_first():
    from backend.ai.tools.assist_phrases import assist_said

    class Shelf:
        async def find(self, what):
            return {"id": "w1", "kind": "music"} if "music" in what else None

    class Context:
        def get(self, name, default=None):
            return Shelf() if name == "widgets" else default

    took = await assist_said("move the music player to the right", Context())
    assert took == ("change_widget", {"widget": "music player", "move": "right"})
    assert await assist_said("put Chrome on the left", Context()) == (
        "snap_window", {"app": "Chrome", "spot": "left", "screen": ""})
