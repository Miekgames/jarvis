"""Stage 7: phone web apps and Windows apps.

The owner's app types (2026-12-05): phone web apps, native iPhone apps, Windows desktop apps and games.
A phone web app is checked in a real browser (service worker, manifest, icons, offline); a Windows app is
started once before it's called done. The PyInstaller run itself takes a minute, so it's tried by hand
(see the stage 7 report); here the pieces around it are tested.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from backend.services import packaging

PAGE = ("<!doctype html><html><head><title>Tip Calculator</title></head><body><h1>Tips</h1>"
        "<button onclick=\"document.getElementById('o').textContent='10.00'\">Tip</button><p id=o></p>"
        "<script src='app.js'></script></body></html>")


def _skip_without_chromium(checked):
    """These two need JARVIS's own browser (Playwright's Chromium); without it the check says so plainly."""
    if checked["problems"] == [packaging.NO_BROWSER]:
        pytest.skip("JARVIS's own browser (Playwright's Chromium) isn't installed here")


def _web(root: Path) -> Path:
    app = root / "tip-calculator"
    app.mkdir()
    (app / "index.html").write_text(PAGE)
    (app / "app.js").write_text("console.log('ready');\n")
    return app


@pytest.mark.asyncio
async def test_a_web_app_becomes_installable_and_works_offline(tmp_path):
    app = _web(tmp_path)
    done = packaging.make_installable(app)
    assert done["added"] == ["icon-192.png", "icon-512.png", "manifest.webmanifest", "sw.js", "index.html (links)"]
    manifest = json.loads((app / "manifest.webmanifest").read_text())
    assert manifest["name"] == "Tip Calculator" and manifest["display"] == "standalone"
    sw = (app / "sw.js").read_text()
    assert '"app.js"' in sw and '"index.html"' in sw, "its own files are kept for offline"

    again = packaging.make_installable(app)
    assert again["added"] == [], "a second time adds nothing"
    page = (app / "index.html").read_text()
    assert page.count('rel="manifest"') == 1 and page.count("serviceWorker.register") == 1

    checked = await packaging.check_installable(app)
    _skip_without_chromium(checked)
    assert checked == {"installable": True, "service_worker": True, "manifest": True, "icons": True,
                       "offline": True, "problems": []}


@pytest.mark.asyncio
async def test_what_a_project_already_has_is_kept_and_a_broken_one_is_reported(tmp_path):
    app = _web(tmp_path)
    (app / "sw.js").write_text("// the owner's own service worker\n")
    (app / "index.html").write_text(PAGE.replace("</head>", '<link rel="manifest" href="app.json"></head>'))
    done = packaging.make_installable(app)
    assert "sw.js" not in done["added"] and "manifest.webmanifest" not in done["added"]
    assert (app / "sw.js").read_text() == "// the owner's own service worker\n"
    checked = await packaging.check_installable(app)
    _skip_without_chromium(checked)
    assert not checked["installable"] and "the manifest didn't load" in checked["problems"], \
        "app.json doesn't exist: said, not hidden"


def test_a_vite_app_gets_its_files_in_public(tmp_path):
    app = _web(tmp_path)
    (app / "package.json").write_text(json.dumps({"scripts": {"build": "tsc && vite build"}}))
    done = packaging.make_installable(app)
    assert done["vite"] and (app / "public" / "sw.js").is_file() and (app / "public" / "icon-512.png").is_file()
    assert not (app / "sw.js").exists()


def test_the_entry_file_and_window_kind_are_found(tmp_path):
    game = tmp_path / "snake-20261205-1200"
    game.mkdir()
    (game / "snake.py").write_text("import pygame\n\nif __name__ == '__main__':\n    pass\n")
    (game / "test_snake.py").write_text("if __name__ == '__main__':\n    pass\n")
    assert packaging.python_entry(game) == game / "snake.py"
    assert packaging._GUI.search((game / "snake.py").read_text())
    assert not packaging._GUI.search("import json\nprint('pygame is fun')\n")
    (game / "main.py").write_text("print('hi')\n")
    assert packaging.python_entry(game) == game / "main.py", "main.py first"


def test_the_web_launcher_serves_its_page(tmp_path):
    """The launcher packaged into a web app's .exe, run as plain Python: its self-check serves index.html."""
    work = tmp_path / "launcher"
    (work / "site").mkdir(parents=True)
    (work / "site" / "index.html").write_text(PAGE)
    launcher = work / "launcher.py"
    launcher.write_text(packaging.LAUNCHER.replace("__NAME__", "Tip Calculator").replace("__PORT__", "0"))
    result = tmp_path / "check.txt"
    subprocess.run([sys.executable, str(launcher), "--self-check", str(result)], check=True, timeout=60)
    said = result.read_text()
    assert said.startswith(f"ok 200 {len(PAGE.encode())} edge="), said


def test_the_pyinstaller_runner_only_skips_the_enum34_check():
    source = packaging.RUNNER
    assert 'if name == "enum34"' in source and "PackageNotFoundError(name)" in source
    assert "return _real(name)" in source, "every other package is looked up as normal"


@pytest.mark.asyncio
async def test_the_packaged_app_is_left_out_of_snapshots(tmp_path):
    from backend.services.snapshots import Snapshots

    app = _web(tmp_path)
    (app / "release").mkdir()
    (app / "release" / "Tip Calculator.exe").write_bytes(b"MZ" + b"\0" * 1000)
    snap = await Snapshots().take(app, "with a release")
    assert snap["files"] == 2, "index.html and app.js; the .exe is rebuilt, never snapshotted"
