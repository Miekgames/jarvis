"""v3 ideas 16-17: the JARVIS look on the phone (nothing overlapping) and the install-to-home-screen card."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend" / "src"
CSS = (SRC / "styles" / "global.css").read_text(encoding="utf-8")


def test_extra_lines_move_the_buttons_down():
    rail = (SRC / "components" / "StatusRail.tsx").read_text(encoding="utf-8")
    for line in ("MODE", "SEEING", "LINK LOST"):
        start = rail.index(f">{line}")
        assert "rail__line--extra" in rail[rail.rfind("<div", 0, start):start], line
    assert 'className="rail__line rail__line--extra" title="JARVIS is noting what changes on screen' in rail
    assert "top: calc(var(--safe-top) + 6.2rem + var(--rail-extra));" in CSS
    assert ":root { --stage-top: calc(var(--safe-top) + 8.5rem + var(--badge) + var(--rail-extra)); }" in CSS
    assert "html:has(.rail--top-left .rail__line--extra) { --rail-extra: 1.3rem; }" in CSS
    assert ":root { --rail-extra: 0rem; }" in CSS
    # On a phone the PC's front window isn't shown, and doesn't take a line.
    phone = CSS[CSS.index(":root { --rail-extra: 0rem; }"):]
    assert ".rail__line--seeing { display: none; }" in phone[:600]
    assert "html:has(.rail--top-left .rail__line--seeing) { --rail-extra: 0rem; }" in phone[:600]


def test_a_phone_on_its_side():
    side = CSS[CSS.index("@media (max-height: 520px) and (max-width: 1024px)"):][:400]
    assert ".quick-buttons { display: none; }" in side and ".morning-card, .install-card { bottom: 5.4rem;" in side


def test_the_install_card():
    card = (SRC / "components" / "InstallPrompt.tsx").read_text(encoding="utf-8")
    assert "'beforeinstallprompt'" in card and "event.preventDefault()" in card and "await event.prompt()" in card
    assert "'appinstalled'" in card and "Add to Home Screen" in card and "Don’t ask again" in card
    assert "if (!onPhone() || installed() || localStorage.getItem(OFF) === '1') return;" in card
    assert "(display-mode: standalone)" in card and "JarvisNative" in card
    assert re.search(r"const BUSY = '[^']*\.morning-card[^']*\.share-card", card)   # waits for the other cards
    assert "offer.current = null;" in card                                   # the browser asks once
    assert "{!quiet && <InstallPrompt />}" in (SRC / "App.tsx").read_text(encoding="utf-8")
