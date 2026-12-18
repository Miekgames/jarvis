"""Turning a project into something to install: a phone web app, or a Windows .exe.

The owner's app types (2026-12-05): phone web apps, native iPhone apps,
Windows desktop apps and games. This is the phone-web-app and Windows parts
(the iPhone build is the stage 8 shell's job, sharing its GitHub builder).

Phone web app ("make it installable"): a manifest, icons, and a service
worker that keeps it working offline are added -- never replacing ones the
project already has -- and then it's checked in a real browser over http:
the service worker must take control, the manifest and icons must load, and
the page must still open with the network off.

Windows app ("make it an exe"):
  * a Python app is packaged with PyInstaller, one file;
  * a web app gets a small launcher that serves its files on this PC and opens
    them in Microsoft Edge's app mode (its own window, no address bar), on a
    fixed port so its saved data (high scores, settings) survives restarts;
  * the .exe is then started and watched: it has to start and keep running
    (or, for the web launcher, serve its page) before it's called done.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import html
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("jarvis.packaging")

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_GUI = re.compile(r"^\s*(?:import|from)\s+(tkinter|pygame|PyQt[56]|PySide[26]|kivy|arcade|pyglet|wx|customtkinter"
                  r"|flet|dearpygui)\b", re.M)


class PackagingError(Exception):
    """Why it couldn't be done, in words for the owner."""


def _title(index: Path, folder: Path) -> str:
    try:
        found = re.search(r"<title>(.*?)</title>", index.read_text(encoding="utf-8", errors="ignore"), re.I | re.S)
    except OSError:
        found = None
    if found and found.group(1).strip():
        return html.unescape(found.group(1).strip())[:45]
    name = re.sub(r"-\d{8}-\d{4}$", "", folder.name)
    return re.sub(r"[-_]+", " ", name).strip().title() or "App"


def _vite(folder: Path) -> bool:
    try:
        scripts = json.loads((folder / "package.json").read_text(encoding="utf-8")).get("scripts") or {}
    except (OSError, ValueError):
        return False
    return "vite" in (scripts.get("build") or "")


# ======================================================================================================
# phone web app
# ======================================================================================================
SW = """// Added by JARVIS: keeps this app working offline. The network comes first, so changes show
// straight away; what was fetched is kept for when there's no connection.
const VERSION = '__VERSION__';
const FILES = __FILES__;
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  if (e.request.method !== 'GET' || new URL(e.request.url).origin !== location.origin) return;
  e.respondWith(fetch(e.request).then((res) => {
    if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(e.request, copy)); }
    return res;
  }).catch(() => caches.match(e.request, { ignoreSearch: true }).then((hit) => hit || caches.match('./'))));
});
"""
REGISTER = ("<script>if ('serviceWorker' in navigator) { window.addEventListener('load', () => "
            "navigator.serviceWorker.register('sw.js')); }</script>")


def _icon(path: Path, size: int, letter: str, colour: str) -> None:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (size, size), colour)
    draw = ImageDraw.Draw(image)
    font = None
    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, int(size * 0.55))
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    box = draw.textbbox((0, 0), letter, font=font)
    draw.text(((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1]), letter,
              fill="white", font=font)
    image.save(path, "PNG")


def make_installable(folder: Path) -> Dict[str, Any]:
    """Add what a phone needs to install the app. Returns what was added and what was already there."""
    folder = Path(folder)
    index = folder / "index.html"
    if not index.is_file():
        raise PackagingError(f"{folder.name} has no index.html, so it isn't a web app.")
    static = folder / "public" if _vite(folder) else folder
    static.mkdir(exist_ok=True)
    page = original = index.read_text(encoding="utf-8")
    title = _title(index, folder)
    colour_found = re.search(r"""<meta\s+name=["']theme-color["']\s+content=["'](#[0-9a-fA-F]{3,8})""", page)
    colour = colour_found.group(1) if colour_found else "#1f6feb"
    added: List[str] = []
    kept: List[str] = []

    for size in (192, 512):
        icon = static / f"icon-{size}.png"
        if icon.exists():
            kept.append(icon.name)
        else:
            _icon(icon, size, (title[:1] or "A").upper(), colour)
            added.append(icon.name)

    linked = re.search(r"""<link[^>]+rel=["']manifest["'][^>]*>""", page, re.I)
    if linked:
        kept.append("manifest (already linked)")
    else:
        manifest = {"name": title, "short_name": title[:12], "start_url": "./", "scope": "./",
                    "display": "standalone", "background_color": "#ffffff", "theme_color": colour,
                    "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
                              {"src": "icon-512.png", "sizes": "512x512", "type": "image/png",
                               "purpose": "any maskable"}]}
        (static / "manifest.webmanifest").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        added.append("manifest.webmanifest")

    if (static / "sw.js").exists() or "serviceWorker" in page:
        kept.append("service worker")
    else:
        files = ["./"]
        if static == folder:
            from .pages import collect

            files += [p.relative_to(folder).as_posix() for p in collect(folder)
                      if p.stat().st_size < 5 * 1024 * 1024 and p.name != "sw.js"]
        sw = SW.replace("__VERSION__", "jarvis-" + datetime.now().strftime("%Y%m%d-%H%M%S")).replace(
            "__FILES__", json.dumps(sorted(set(files))))
        (static / "sw.js").write_text(sw, encoding="utf-8")
        added.append("sw.js")

    head = []
    if not linked:
        head.append('<link rel="manifest" href="manifest.webmanifest">')
    if not colour_found:
        head.append(f'<meta name="theme-color" content="{colour}">')
    if "apple-touch-icon" not in page:
        head.append('<link rel="apple-touch-icon" href="icon-192.png">')
    if "apple-mobile-web-app-capable" not in page:
        head.append('<meta name="apple-mobile-web-app-capable" content="yes">')
    if 'name="viewport"' not in page and "name='viewport'" not in page:
        head.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    if head:
        if not re.search(r"</head>", page, re.I):
            raise PackagingError("index.html has no </head>, so I couldn't add the app's details safely.")
        page = re.sub(r"</head>", "  " + "\n  ".join(head) + "\n</head>", page, count=1, flags=re.I)
    if "serviceWorker" not in page:
        page = (re.sub(r"</body>", REGISTER + "\n</body>", page, count=1, flags=re.I)
                if re.search(r"</body>", page, re.I) else page + "\n" + REGISTER + "\n")
    if page != original:
        index.write_text(page, encoding="utf-8")
        added.append("index.html (links)")
    return {"added": added, "kept": kept, "title": title, "vite": static != folder}


def _serve(root: Path):
    import http.server

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    Handler.extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                              ".webmanifest": "application/manifest+json", ".js": "text/javascript"}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


NO_BROWSER = ("JARVIS's own browser isn't installed yet, so this check couldn't run. start.bat downloads it; "
              "to get it now, run: python -m playwright install chromium")


def browser_missing(exc: BaseException) -> bool:
    """Playwright's launch error when its Chromium was never downloaded ("Executable doesn't exist at ...")."""
    return "Executable doesn't exist" in str(exc)


async def check_installable(root: Path) -> Dict[str, Any]:
    """In a real browser over http: the service worker takes control, the manifest and its icons load,
    and the page still opens offline."""
    from playwright.async_api import async_playwright

    server = _serve(root)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    problems: List[str] = []
    found = {"service_worker": False, "manifest": False, "icons": False, "offline": False}
    try:
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(headless=True)
            except Exception as exc:
                if browser_missing(exc):      # said plainly, not Playwright's raw box of text
                    return {"installable": False, **found, "problems": [NO_BROWSER]}
                raise
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(url, wait_until="load", timeout=20000)
            ready = await page.evaluate("""async () => {
                if (!('serviceWorker' in navigator)) return false;
                const r = await Promise.race([navigator.serviceWorker.ready,
                                              new Promise((ok) => setTimeout(() => ok(null), 10000))]);
                return !!(r && r.active);
            }""")
            found["service_worker"] = bool(ready)
            manifest = await page.evaluate("""async () => {
                const link = document.querySelector('link[rel="manifest"]');
                if (!link) return null;
                try { const r = await fetch(link.href); return r.ok ? await r.json() : null; } catch (e) { return null; }
            }""")
            if manifest and manifest.get("name") and manifest.get("start_url"):
                found["manifest"] = True
                sizes = []
                for icon in manifest.get("icons") or []:
                    ok = await page.evaluate("async (src) => { try { const r = await fetch(new URL(src, "
                                             "document.querySelector('link[rel=\"manifest\"]').href)); "
                                             "return r.ok; } catch (e) { return false; } }", icon.get("src", ""))
                    if ok:
                        sizes.append(icon.get("sizes", ""))
                found["icons"] = "192x192" in sizes and "512x512" in sizes
            if found["service_worker"]:
                await page.reload(wait_until="load")          # now controlled, so the files are cached
                await context.set_offline(True)
                try:
                    response = await page.reload(wait_until="load", timeout=15000)
                    text = (await page.inner_text("body")).strip()
                    found["offline"] = bool(response and response.ok and text)
                except Exception as exc:
                    problems.append(f"offline it didn't open ({type(exc).__name__})")
                await context.set_offline(False)
            await browser.close()
    finally:
        server.shutdown()
    for key, what in (("service_worker", "the service worker didn't start"), ("manifest", "the manifest didn't load"),
                      ("icons", "the 192 and 512 icons didn't both load"),
                      ("offline", "it didn't open with the network off")):
        if not found[key] and what not in problems:
            problems.append(what)
    return {"installable": not problems, **found, "problems": problems}


# ======================================================================================================
# Windows app
# ======================================================================================================
LAUNCHER = '''"""__NAME__: a web app in its own window. Made by JARVIS."""
import functools
import http.server
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

NAME = "__NAME__"
PORT = __PORT__
SITE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "site"


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve():
    handler = functools.partial(Quiet, directory=str(SITE))
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), handler)
    except OSError:                       # the usual port is taken: any free one (saved data won't carry over)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            path = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if path.is_file():
                return str(path)
    return shutil.which("msedge")


def main():
    server = serve()
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    if len(sys.argv) > 2 and sys.argv[1] == "--self-check":
        with urllib.request.urlopen(url + "index.html", timeout=10) as response:
            body = response.read()
        Path(sys.argv[2]).write_text("ok %d %d edge=%s" % (response.status, len(body), "yes" if edge() else "no"))
        return
    browser = edge()
    if not browser:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, "Microsoft Edge is needed to open " + NAME + ".", NAME, 0x10)
        return
    profile = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / NAME / "window"
    subprocess.run([browser, "--app=" + url, "--user-data-dir=" + str(profile), "--no-first-run",
                    "--no-default-browser-check"])
    server.shutdown()


if __name__ == "__main__":
    main()
'''


# This PC's Python has the old `enum34` backport installed (nothing needs it), and PyInstaller refuses
# to run while it's there. Its worry is the old `enum` being bundled; the standard library's comes first
# on the path, and every .exe is started afterwards to prove it runs. So PyInstaller runs with only that
# check skipped, rather than JARVIS uninstalling things from the Python it runs on.
RUNNER = '''import importlib.metadata as metadata
import sys

_real = metadata.distribution


def _distribution(name):
    if name == "enum34":
        raise metadata.PackageNotFoundError(name)
    return _real(name)


metadata.distribution = _distribution
from PyInstaller.__main__ import run  # noqa: E402

sys.exit(run())
'''


def _safe_name(text: str) -> str:
    name = re.sub(r"[^A-Za-z0-9 _-]+", "", text).strip()
    return re.sub(r"\s+", " ", name)[:40] or "App"


def python_entry(folder: Path) -> Optional[Path]:
    for name in ("main.py", "app.py", "game.py", "run.py", f"{folder.name}.py"):
        if (folder / name).is_file():
            return folder / name
    mains = [p for p in folder.glob("*.py") if "__main__" in p.read_text(encoding="utf-8", errors="ignore")
             and not p.name.startswith("test")]
    return mains[0] if len(mains) == 1 else None


async def _exec(command: List[str], cwd: Path, timeout: float = 900, env: Optional[Dict[str, str]] = None):
    process = await asyncio.create_subprocess_exec(
        *command, cwd=str(cwd), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, creationflags=_NO_WINDOW, env=env)
    try:
        out, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        raise PackagingError(f"{Path(command[0]).name} was still going after {int(timeout)} s, so it was stopped.")
    return process.returncode, out.decode("utf-8", errors="replace")


async def package_desktop(folder: Path, cache: Path, log: Optional[Callable[[str], Awaitable[None]]] = None,
                          python: str = sys.executable) -> Dict[str, Any]:
    """A Windows .exe of the project in <project>/release, started once to prove it runs."""
    from .pages import Pages, site_root

    folder = Path(folder)

    async def say(line: str) -> None:
        if log is not None:
            await log(line)

    entry = python_entry(folder)
    web = None if entry else site_root(folder)
    if entry is None and web is None and (folder / "package.json").is_file():
        await Pages()._build(folder)
        web = site_root(folder)
    if entry is None and web is None:
        raise PackagingError(f"{folder.name} has neither a Python entry file (main.py) nor a web page to wrap.")
    name = _safe_name(_title(web / "index.html", folder) if web is not None else
                      re.sub(r"-\d{8}-\d{4}$", "", folder.name).replace("-", " ").title())
    work = Path(cache) / hashlib.sha1(str(folder.resolve()).lower().encode()).hexdigest()[:12]
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    release = folder / "release"
    sep = ";" if sys.platform == "win32" else ":"
    runner = work / "run_pyinstaller.py"
    runner.write_text(RUNNER, encoding="utf-8")
    command = [python, str(runner), "--onefile", "--noconfirm", "--clean", "--name", name,
               "--distpath", str(release), "--workpath", str(work / "build"), "--specpath", str(work)]
    if entry is not None:
        source = entry.read_text(encoding="utf-8", errors="ignore")
        gui = bool(_GUI.search(source))
        if gui:
            command += ["--windowed", "--disable-windowed-traceback"]
        for assets in ("assets", "images", "img", "sounds", "audio", "data", "fonts", "levels", "static",
                       "templates"):
            if (folder / assets).is_dir():
                command += ["--add-data", f"{folder / assets}{sep}{assets}"]
        command.append(str(entry))
        kind = "python"
    else:
        port = 20000 + int(hashlib.sha1(name.lower().encode()).hexdigest(), 16) % 20000
        launcher = work / "launcher.py"
        launcher.write_text(LAUNCHER.replace("__NAME__", name.replace('"', "")).replace("__PORT__", str(port)),
                            encoding="utf-8")
        command += ["--windowed", "--disable-windowed-traceback", "--add-data", f"{web}{sep}site", str(launcher)]
        kind, gui = "web", True
    await say(f"Packaging {name} with PyInstaller ({'a web app in an Edge window' if kind == 'web' else 'Python'}).")
    code, output = await _exec(command, work)
    exe = release / f"{name}.exe"
    if code != 0 or not exe.is_file():
        raise PackagingError("PyInstaller couldn't package it:\n" + output[-1200:])
    await say(f"Built {exe.name} ({exe.stat().st_size // (1024 * 1024)} MB); starting it once to check it runs.")
    check = await (_check_web_exe(exe, work) if kind == "web" else _check_python_exe(exe, entry, gui, python))
    return {"exe": str(exe), "name": name, "kind": kind, "size_mb": round(exe.stat().st_size / 1048576, 1),
            "gui": gui, **check}


async def _check_web_exe(exe: Path, work: Path) -> Dict[str, Any]:
    result = work / "self-check.txt"
    code, _ = await _exec([str(exe), "--self-check", str(result)], exe.parent, timeout=60)
    said = result.read_text(encoding="utf-8").strip() if result.is_file() else ""
    if code == 0 and said.startswith("ok 200"):
        edge = said.endswith("edge=yes")
        return {"runs": True, "how": "started it: it served its page" + (" and found Edge to open it in" if edge
                                                                            else ", but Edge wasn't found here")}
    return {"runs": False, "how": f"it didn't serve its page when started (exit code {code}, {said or 'no answer'})"}


async def _check_python_exe(exe: Path, entry: Path, gui: bool, python: str) -> Dict[str, Any]:
    """Started from its own folder (so a path that only works inside the project shows up), headless where
    the toolkit allows, minimised and without taking focus otherwise."""
    env = {**os.environ, "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy"}
    info = None
    if sys.platform == "win32":
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 7                                    # SW_SHOWMINNOACTIVE
    process = subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, startupinfo=info,
                               creationflags=0 if gui else _NO_WINDOW)
    started = time.monotonic()
    while time.monotonic() - started < 8 and process.poll() is None:
        await asyncio.sleep(0.25)
    loop = asyncio.get_running_loop()
    if process.poll() is None:
        def close() -> None:                        # off the event loop: taskkill can take a moment
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                           creationflags=_NO_WINDOW)
        await loop.run_in_executor(None, close)
        return {"runs": True, "how": "started it: it was still running after 8 seconds, then I closed it"}

    def read() -> str:                              # a child it left behind can hold the pipe open
        return (process.stdout.read() or b"").decode("utf-8", errors="replace") if process.stdout else ""
    try:
        out = await asyncio.wait_for(loop.run_in_executor(None, read), timeout=10)
    except asyncio.TimeoutError:
        out = ""
    if process.returncode == 0:
        return {"runs": True, "how": "started it: it ran and finished without an error"
                + (f" (it printed: {out.strip()[:200]})" if out.strip() else "")}
    why = out.strip()[-800:]
    if not why:                                     # a windowed .exe prints nothing: run the source the same way
        try:
            code, said = await _exec([python, str(entry)], exe.parent, timeout=20, env=env)
            why = said.strip()[-800:] if code else ""
        except PackagingError:
            why = ""
    return {"runs": False, "how": f"it stopped with exit code {process.returncode} straight away"
            + (f":\n{why}" if why else "")}
