"""The new screen (the UI pass after 2.2): its states and the time-of-day mood, run in node with a fake clock.

frontend/src/lib/stage.ts decides idle / working / dashboard and builds the job cards from the jobs' own
events; frontend/src/lib/mood.ts is how each mood looks and how the screen fades between them. The
cases live next to them (stage.test.cjs, mood.test.cjs); these tests compile the modules and run them.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
SRC = FRONTEND / "src"

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
    reason="needs node and an installed frontend (npm install --prefix frontend)")


def _run(tmp_path: Path, module: str) -> str:
    out = tmp_path / f"{module}.cjs"
    built = subprocess.run(
        ["npx", "esbuild", f"src/lib/{module}.ts", "--bundle", "--format=cjs", "--platform=node", f"--outfile={out}"],
        cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    ran = subprocess.run(["node", str(SRC / "lib" / f"{module}.test.cjs"), str(out)],
                         capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    return ran.stdout


def _css(rule: str) -> str:
    css = (SRC / "styles" / "global.css").read_text(encoding="utf-8")
    return css[css.index(rule):].split("}", 1)[0]


def test_the_particles_are_part_of_the_main_look():
    """2.3, the owner: "bring back the particle effect" -- they only showed in the classic look."""
    app = (SRC / "App.tsx").read_text(encoding="utf-8")
    assert re.search(r"^\s+<ParticleStage />$", app, re.M), "shown whatever the look"
    assert "{look === 'core' && !authRequired && <HudCore />}" in app
    assert "opacity: 0.4" in _css("html.look-core:has(.core--corner) .stage"), "they step back behind results"
    assert "display: none" in _css("html.look-core.camera-mode .stage")


def test_red_is_the_colour():
    """3.0, the owner: "we are rebranding jarvis to be named orion. everything will change from blue to red,
    including the effects ... remove ultron mode". (Until then: blue, with red only for Ultron mode.)"""
    css = (SRC / "styles" / "global.css").read_text(encoding="utf-8")
    plain, over = (tuple(int(n) for n in re.search(r"--core-rgb: (\d+), (\d+), (\d+)", css[css.index(at):]).groups())
                   for at in (":root {\n  --core-rgb" if ":root {\n  --core-rgb" in css else ":root {\r\n  --core-rgb", "html:root { --core-rgb"))
    assert plain[0] > plain[2] + 100, f"the core is red, not {plain}"
    assert over[0] > over[2] + 100, f"all of it, not {over}"
    assert "ultron" not in css.lower().replace("with red for ultron mode", "")
    assert "255, 42, 85" not in css, "the old pink-red is gone"
    assert "var(--ok)" in _css(".camera-view__dot")


@needs_node
def test_no_skill_turns_the_screen_red(tmp_path):
    """A red skill ("debug an error") shows as pink or orange: red is ORION's own, so the change shows."""
    out = tmp_path / "colours.cjs"
    built = subprocess.run(
        ["npx", "esbuild", "src/state/skillColours.ts", "--bundle", "--format=cjs", "--platform=node", f"--outfile={out}"],
        cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    colours = {c.lower() for path in (ROOT / "backend" / "skills" / "bundled").rglob("SKILL.md")
               for c in re.findall(r'^color:\s*"(#[0-9a-fA-F]{6})"', path.read_text(encoding="utf-8"), re.M)} | {"#ff0000", "#cc1010"}
    assert len(colours) > 10
    code = ("const m=require(process.argv[1]);console.log(JSON.stringify(JSON.parse(process.argv[2])"
            ".map(c=>[c,m.paletteFor(c)]).concat([['orion',m.basePalette({})]])))")
    import colorsys
    import json

    ran = subprocess.run(["node", "-e", code, str(out), json.dumps(sorted(colours))], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr

    def red(value: str) -> bool:
        r, g, b = (int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
        hue, _, strength = colorsys.rgb_to_hls(r, g, b)
        return strength > 0.3 and (hue * 360 >= 338 or hue * 360 < 20)

    for colour, palette in json.loads(ran.stdout):
        shown = [palette["accent"], palette["accent_secondary"], palette["particle_near"]]
        if colour == "orion":
            assert red(shown[0]) and red(shown[2])
        else:
            assert not any(red(c) for c in shown), f"{colour} shows as {shown}"


@needs_node
def test_the_screen_switches_between_idle_working_and_results(tmp_path):
    assert int(re.search(r"(\d+) passed", _run(tmp_path, "stage")).group(1)) >= 20


@needs_node
def test_the_mood_looks_and_fades_with_a_fake_clock(tmp_path):
    assert int(re.search(r"(\d+) passed", _run(tmp_path, "mood")).group(1)) >= 12


def _read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def test_the_core_respects_reduced_motion():
    core = _read("components/HudCore.tsx")
    assert "prefers-reduced-motion" in core and "reduced_motion" in core
    css = _read("styles/global.css")
    block = css[css.index("The UI pass after 2.2"):]
    assert "@media (prefers-reduced-motion: reduce)" in block
    assert "html.reduce-motion .core *" in block


def test_the_core_waits_for_the_start_up_screen_and_comes_apart_on_sleep():
    core = _read("components/HudCore.tsx")
    assert "bootOver" in core and "'dismiss'" in core
    assert "bootOver: true" in _read("components/BootSequence.tsx")


def test_the_top_bar_buttons_are_real():
    """Each button calls something that exists; none is only for show."""
    bar = _read("components/TopBar.tsx")
    for call in ("setPanel('history')", "tidyBoard", "clearView", "'/camera/stop' : '/camera/start'",
                 "'/assist/screen_watch'", "enumerateDevices"):
        assert call in bar, call
    routes = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "backend" / "api").glob("*.py"))
    for path in ('"/camera/start"', '"/camera/stop"', '"/assist/screen_watch"', '"/stage/board/clear"'):
        assert path in routes, path
    # TIDY and CLEAR VIEW are greyed out when there's nothing to tidy or clear.
    assert "disabled={!board || boardTidy}" in bar and "disabled={!canClear}" in bar


def test_the_chosen_camera_is_used_and_falls_back_when_gone():
    camera = _read("components/CameraMode.tsx")
    assert "deviceId: { exact: source }" in camera
    assert "OverconstrainedError" in camera


def test_the_video_panel_is_muted_and_private():
    board = _read("components/Dashboard.tsx")
    assert "youtube-nocookie.com/embed/" in board and "mute=1" in board and "autoplay=1" in board


def test_counts_with_no_number_show_a_dash_not_a_guess():
    card = _read("components/WorkCard.tsx")
    assert "value === null ? '—'" in card
