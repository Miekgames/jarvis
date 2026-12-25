"""3.0 (the owner, 2026-12-24: "make a addons seperate drop down, for the side bar and just condense it all into one
option, sorted, so i can acccess everything i can connect with one thing").

Everything JARVIS can be connected to is one fold-up group in the side menu, A to Z, and each opens the screen where
it's really set up -- at its own heading when it shares a screen."""
from __future__ import annotations

import re
from pathlib import Path

from backend.ai.tools.ui_tools import PANELS

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend/src"
SIDEBAR = (SRC / "components/Sidebar.tsx").read_text(encoding="utf-8")
ADDON = re.compile(r"\{ id: '([a-z-]+)', label: '((?:[^'\\]|\\.)+)', panel: '([a-z0-9]+)'"
                   r"(?:, heading: '((?:[^'\\]|\\.)+)')?, what: '((?:[^'\\]|\\.)+)' \}")


def addons():
    return [(i, label.replace("\\'", "'"), panel, (heading or "").replace("\\'", "'"), what)
            for i, label, panel, heading, what in ADDON.findall(SIDEBAR)]


def test_one_group_for_everything_that_connects_a_to_z():
    found = addons()
    assert len(found) >= 15
    labels = [label for _, label, *_ in found]
    assert labels == sorted(labels, key=str.lower), "A to Z"
    assert ").sort((a, b) => a.label.localeCompare(b.label))" in SIDEBAR
    for wanted in ("AI apps", "Calls and texts", "Discord", "Email", "GitHub", "Online", "Plug-ins", "Smart plugs",
                   "Spotify", "Siri and the share sheet", "Remote control", "Devices", "Integrations", "Calendars"):
        assert wanted in labels, wanted
    assert len({i for i, *_ in found}) == len(found)
    # A group of its own, folding and remembered like the others.
    assert "export const ADDONS_TITLE = 'Add-ons';" in SIDEBAR and "toggleGroup(ADDONS_TITLE)" in SIDEBAR
    assert "openGroups.has(ADDONS_TITLE)" in SIDEBAR


def test_the_connection_screens_moved_there_and_still_open_by_asking():
    groups = SIDEBAR.split("export const GROUPS", 1)[1].split("const OPEN_KEY", 1)[0].split("export const ADDONS", 1)[0]
    for moved in ("devices", "remote", "discord", "integrations", "plugins"):
        assert f"key: '{moved}'" not in groups, moved
        assert moved in {panel for _, _, panel, *_ in addons()}, moved
        assert moved in PANELS, moved


def test_each_opens_where_it_is_really_set_up():
    sources = "\n".join(p.read_text(encoding="utf-8") for p in (SRC / "components").rglob("*.tsx"))
    integrations = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "backend/integrations").glob("*.py"))
    for _, label, panel, heading, _ in addons():
        assert panel in PANELS, (label, panel)
        if not heading:
            continue
        shown = (f">{heading}<" in sources or f"name = \"{heading}\"" in integrations
                 or f"title\">{heading}" in sources)
        assert shown, f"{label}: no heading “{heading}” on any screen"
    # The screen stays open if it already is (setPanel would close it), and the heading is looked for once it's drawn.
    assert "if (store.panel !== addon.panel) store.setPanel(addon.panel);" in SIDEBAR
    assert "scrollIntoView(" in SIDEBAR and "classList.add('addon-here')" in SIDEBAR
    assert ".addon-here" in (SRC / "styles/global.css").read_text(encoding="utf-8")
    # Nothing it does but open a screen: no request, nothing sent.
    group = SIDEBAR.split("function openAddon", 1)[1].split("const OPEN_KEY", 1)[0]
    assert "api." not in group and ".send(" not in group
