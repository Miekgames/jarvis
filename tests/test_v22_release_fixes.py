"""Three fixes from a test run of 2.1.1 (2026-12-17): the version number, a missing Chromium said plainly,
and no invalid-escape warnings (Python 3.12+ shows them as SyntaxWarning)."""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

from backend import __version__
from backend.ai.tools.self_tools import whats_new
from backend.services import packaging

ROOT = Path(__file__).resolve().parents[1]


def test_the_backend_and_the_screen_say_the_same_version():
    package = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert package["version"] == __version__
    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["version"] == lock["packages"][""]["version"] == __version__
    assert tuple(int(n) for n in __version__.split(".")[:2]) >= (2, 2)


def test_whats_new_has_a_list_for_this_version():
    new = whats_new(ROOT, __version__)
    assert new.startswith("New in JARVIS " + ".".join(__version__.split(".")[:2]) + ":")
    assert "Memory across days" in new and "Room memory" in new and "The look" in new        # 3.0


class _Chromium:
    def __init__(self, error):
        self.error = error

    async def launch(self, **_):
        raise self.error


class _Playwright:
    def __init__(self, error):
        self.chromium = _Chromium(error)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


def _without_chromium(monkeypatch, error):
    import playwright.async_api

    monkeypatch.setattr(playwright.async_api, "async_playwright", lambda: _Playwright(error))


@pytest.mark.asyncio
async def test_a_missing_chromium_is_said_plainly(tmp_path, monkeypatch):
    raw = ("BrowserType.launch: Executable doesn't exist at C:\\ms-playwright\\chromium-1\\chrome-win\\chrome.exe\n"
           "Looks like Playwright was just installed or updated. Please run: playwright install")
    _without_chromium(monkeypatch, Exception(raw))
    checked = await packaging.check_installable(tmp_path)
    assert checked == {"installable": False, "service_worker": False, "manifest": False, "icons": False,
                       "offline": False, "problems": [packaging.NO_BROWSER]}
    assert "start.bat" in packaging.NO_BROWSER and "Executable" not in packaging.NO_BROWSER


@pytest.mark.asyncio
async def test_other_launch_errors_are_not_called_a_missing_browser(tmp_path, monkeypatch):
    _without_chromium(monkeypatch, RuntimeError("something else broke"))
    with pytest.raises(RuntimeError, match="something else broke"):
        await packaging.check_installable(tmp_path)


def test_no_invalid_escape_sequences():
    """'\\s' in a plain string is a SyntaxWarning on Python 3.12+ (a DeprecationWarning before)."""
    bad = []
    for folder in ("backend", "tests", "scripts"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                try:
                    compile(path.read_text(encoding="utf-8"), str(path), "exec")
                except (SyntaxError, SyntaxWarning, DeprecationWarning) as exc:
                    bad.append(f"{path.relative_to(ROOT)}: {exc}")
    assert not bad, bad
