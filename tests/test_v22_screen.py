"""2.2 on screen: the sidebar folded into groups, and more life in the animations.

From the owner: condense the sidebar and remove what isn't needed (the wallpaper maker went; its image maker
stays), and add more animations -- distinct states, a small celebration when a job finishes, hover and click
feedback -- smooth on a low-end PC, with a setting to reduce motion. Removing a menu item mustn't break the
voice command for it.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"


def _read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


# -- the sidebar ------------------------------------------------------------------------------------------------
def test_the_sidebar_is_six_folding_groups():
    sidebar = _read("components/Sidebar.tsx")
    titles = re.findall(r"^\s{4}title: '([^']+)'", sidebar, re.M)
    assert titles == ["Today", "Work", "Make", "You", "Around you", "System"]
    # Each heading folds its group, and says whether it's open.
    assert 'className="sidebar__item sidebar__group-toggle"' in sidebar and "aria-expanded={shown}" in sidebar
    # Remembered between visits, Today open the first time, and the group with the open screen never hidden.
    assert "'jarvis.sidebar.open'" in sidebar and "new Set(['Today'])" in sidebar
    assert "const shown = here || openGroups.has(group.title);" in sidebar
    # A folded group still shows that something inside wants attention.
    assert "A closed group still shows what wants attention inside it." in sidebar


def test_nothing_in_the_menu_was_lost_but_the_wallpaper_maker():
    sidebar = _read("components/Sidebar.tsx")
    keys = re.findall(r"\{ key: '([a-z0-9]+)', label:", sidebar)
    assert len(keys) == len(set(keys)), "each screen once"
    # 3.0: what connects moved to its own Add-ons group (tests/test_addons_menu.py).
    keys += re.findall(r"\{ id: '[a-z-]+', label: '(?:[^'\\]|\\.)+', panel: '([a-z0-9]+)'", sidebar)
    for kept in ("command", "brain", "calendar", "reminders", "email", "tasks", "agents", "away", "research",
                 "developer", "apps", "selfedit", "images", "models3d", "documents", "mypages", "checklists",
                 "countdowns", "you", "memory", "goals", "history", "activity", "assist", "everyday", "directions",
                 "devices", "remote", "discord", "system", "security", "models", "voice", "automations", "skills",
                 "integrations", "plugins", "self", "settings", "notifications"):
        assert kept in keys, kept
    assert "workshop" not in keys and "wallpapers" not in keys


def test_every_menu_screen_still_opens_by_voice():
    from backend.ai.tools.ui_tools import PANELS, which_panel

    sidebar = _read("components/Sidebar.tsx")
    for key in re.findall(r"\{ key: '([a-z0-9]+)', label:", sidebar):
        assert key in PANELS, key
    # The old names still land somewhere sensible.
    assert which_panel("open the workshop") == "images"
    assert which_panel("open wallpapers") == "images"


# -- the "done" moment ------------------------------------------------------------------------------------------
def test_a_job_done_has_its_own_look_in_the_particles():
    field = _read("gl/ParticleField.ts")
    assert "| 'working' | 'done' | 'error'" in field
    assert re.search(r"^\s+done:\s+\{ energy:", field, re.M), "a profile of its own"
    assert "celebrate(ms = 1500)" in field
    # Back to whatever it was doing afterwards, and never while asleep or offline.
    assert "this.target = { ...PROFILES[this.state] }" in field
    assert "if (this.state === 'sleep' || this.state === 'offline') return;" in field
    stage = _read("components/ParticleStage.tsx")
    assert "window.addEventListener('jarvis:done', onDone)" in stage
    assert "window.removeEventListener('jarvis:done', onDone)" in stage


def test_what_sets_off_the_done_moment():
    store = _read("state/store.ts")
    assert "if (event.done) window.dispatchEvent(new CustomEvent('jarvis:done'));" in store
    assert store.count("new CustomEvent('jarvis:done')") >= 3     # a reply, a task, a goal
    assert "done?: boolean;" in _read("lib/api.ts")


def test_the_celebration_is_small_cheap_and_respects_reduced_motion():
    burst = _read("components/DoneBurst.tsx")
    assert "if (reduced || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;" in burst
    assert "now - last.current < 2500" in burst, "never a light show"
    assert "setShown(0), 1300" in burst, "gone in about a second"
    assert "<DoneBurst />" in _read("App.tsx")
    css = _read("styles/global.css")
    block = css[css.index(".done-burst {"):css.index("@keyframes done-draw")]
    # Transform and opacity only: cheap on a slow PC (no layout, no blur of the page).
    animated = re.findall(r"@keyframes done-(?:ring|check) \{(.*?)\n\}", css, re.S)
    assert animated and all(set(re.findall(r"([a-z-]+):", a)) <= {"opacity", "transform"} for a in animated)
    assert "pointer-events: none" in block
    assert "html.reduce-motion .done-burst { display: none; }" in css


def test_the_reduce_motion_setting_calms_the_whole_screen():
    app = _read("App.tsx")
    assert "root.classList.toggle('reduce-motion', !!theme.reduced_motion);" in app
    css = _read("styles/global.css")
    rule = css[css.index("html.reduce-motion *, html.reduce-motion *::before"):]
    assert "animation-duration: 0.01ms !important" in rule and "transition-duration: 0.01ms !important" in rule
    # And the setting is the one already in Settings, and the voice command.
    assert "patch('theme', { reduced_motion: v })" in _read("components/Panels.tsx")


def test_buttons_and_menu_items_answer_a_press():
    css = _read("styles/global.css")
    assert ".btn:active:not(:disabled) { transform: scale(0.97); }" in css
    assert ".sidebar__item:active {" in css and ".sidebar__item:hover:not(.sidebar__group-toggle)" in css


# -- the backend says when something got done -------------------------------------------------------------------
def test_only_real_actions_count_as_done():
    from backend.ai.orchestrator import DOING_PERMISSIONS, did_something
    from backend.ai.tools import build_registry

    registry = build_registry({})
    ok, failed = SimpleNamespace(ok=True), SimpleNamespace(ok=False)
    assert did_something(registry, "set_reminder", ok)
    assert did_something(registry, "plan_my_time", ok)
    assert not did_something(registry, "set_reminder", failed), "not when it didn't work"
    for lookup in ("get_weather", "open_panel", "recall", "my_images", "image_options"):
        if registry.get(lookup) is not None:
            assert not did_something(registry, lookup, ok), lookup
    assert not did_something(registry, "no_such_tool", ok)
    assert "media.control" not in DOING_PERMISSIONS and "system.control" not in DOING_PERMISSIONS


@pytest.mark.parametrize("path", ["backend/ai/orchestrator.py"])
def test_both_kinds_of_reply_carry_the_done_flag(path):
    source = (ROOT / path).read_text(encoding="utf-8")
    assert '"links": links, "done": finished_job,' in source            # said plainly (3.0: and "quiet" for "be quiet")
    assert '"links": turn_links[:3], "done": turn_acted}' in source      # worked out by the model
    assert "finished_job = acted or len(step_done) >= 2" in source       # a job of several steps
