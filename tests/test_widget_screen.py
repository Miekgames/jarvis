"""The widgets on the screen (2.4): the grid that keeps them off the core (the real module, in node), none of
them there until one is added, and their colours coming from the theme so Ultron mode turns them red."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
CSS = (FRONTEND / "src" / "styles" / "widgets.css").read_text(encoding="utf-8")
ESBUILD = FRONTEND / "node_modules" / "esbuild" / "bin" / "esbuild"

needs_node = pytest.mark.skipif(shutil.which("node") is None or not ESBUILD.exists(),
                                reason="node and the frontend's packages are needed to run its modules")


@needs_node
def test_the_grid(tmp_path):
    out = tmp_path / "widgets.cjs"
    built = subprocess.run(["node", str(ESBUILD), str(FRONTEND / "src" / "lib" / "widgets.ts"), "--bundle", "--format=cjs",
                            "--platform=node", f"--outfile={out}"], capture_output=True, text=True, timeout=60)
    assert built.returncode == 0, built.stderr
    ran = subprocess.run(["node", str(FRONTEND / "src" / "lib" / "widgets.test.cjs"), str(out)], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "widget grid checks passed" in ran.stdout


@needs_node
def test_the_music_asks_once_when_the_song_is_over(tmp_path):
    out = tmp_path / "nowPlaying.cjs"
    built = subprocess.run(["node", str(ESBUILD), str(FRONTEND / "src" / "lib" / "nowPlaying.ts"), "--bundle", "--format=cjs",
                            "--platform=node", f"--outfile={out}"], capture_output=True, text=True, timeout=120)
    assert built.returncode == 0, built.stderr
    ran = subprocess.run(["node", str(FRONTEND / "src" / "lib" / "nowPlaying.test.cjs"), str(out)], capture_output=True, text=True,
                         timeout=60)
    assert ran.returncode == 0 and "ok" in ran.stdout, ran.stderr
    music = (FRONTEND / "src" / "components" / "Widgets" / "kinds" / "Music.tsx").read_text(encoding="utf-8")
    assert "setInterval" not in music, "never on a timer: Spotify allows only so many requests"


def test_the_colours_are_the_themes():
    """Nothing in the widgets' own styles has a colour of its own but black, white and the cards' dark glass."""
    rest = re.sub(r"--card-rgb: [\d, ]+;", "", CSS)
    own = [c.lower() for c in re.findall(r"#[0-9a-fA-F]{3,8}\b", rest)] + re.findall(r"rgba?\(\s*\d[^)]*\)", rest)
    assert own and all(re.fullmatch(r"#000|#fff|rgba\(0, 0, 0, [\d.]+\)", c) for c in own), own
    glass = re.search(r"html\.ultron \{ --card-rgb: (\d+), (\d+), (\d+);", CSS)
    red, green, blue = map(int, glass.groups())
    assert red > green and red > blue
    for name in re.findall(r"rgba?\(var\((--[\w-]+)", CSS):
        assert name in {"--core-rgb", "--ice-rgb", "--card-rgb"}, name


def test_there_are_none_until_one_is_added():
    area = (FRONTEND / "src" / "components" / "Widgets" / "WidgetArea.tsx").read_text(encoding="utf-8")
    assert "widgets.length > 0 || editing" in area                       # nothing is drawn, or measured, without any
    store = (FRONTEND / "src" / "state" / "widgets.ts").read_text(encoding="utf-8")
    assert "widgets: [], removed: []" in store and "editing: false" in store


def test_every_kind_the_pc_knows_has_a_card():
    from backend.services.widgets import KINDS
    index = (FRONTEND / "src" / "components" / "Widgets" / "kinds" / "index.ts").read_text(encoding="utf-8")
    drawn = set(re.findall(r"(\w+): \w+Widget\b", index[index.index("KINDS"):]))
    assert drawn == set(KINDS)


def test_a_yes_or_no_card_stays_on_top():
    """The lists of widgets never cover JARVIS asking "are you sure"."""
    ours = max(int(z) for z in re.findall(r"z-index: (\d+)", CSS))
    everything = (FRONTEND / "src" / "styles" / "global.css").read_text(encoding="utf-8")
    confirm = re.search(r"^\.confirm-layer \{[^}]*z-index: (\d+)", everything, re.M)
    assert ours < int(confirm.group(1))


def test_the_widgets_come_back_after_camera_mode():
    """The owner, 2026-12-23: turning camera mode off left the widgets gone. The area leaves the screen in camera
    mode and comes back as a new element, so the measuring must start again with it, not stay on the old one."""
    area = (FRONTEND / "src" / "components" / "Widgets" / "WidgetArea.tsx").read_text(encoding="utf-8")
    assert "const shown = on && !cameraOn;" in area
    assert "if (!el || !shown) return;" in area and "}, [shown]);" in area
    assert "{shown && (" in area and "}, [on]);" not in area

