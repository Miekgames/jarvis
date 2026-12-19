"""Install everything JARVIS needs, into the Python that runs this script.

start.bat (and JARVIS.bat) run it before every start. It does real work only
when something changed: the first run, or an update that brought a new
requirements list. Otherwise it returns at once.

    python scripts/install.py           install what's missing or changed
    python scripts/install.py --force   run every step again
    python scripts/install.py --check   say what's installed; change nothing

Required, and start.bat stops with the reason if it fails:
  - the packages in requirements.txt

Best effort, and each says plainly when it didn't work:
  - the Discord voice-call extras (requirements-voice.txt)
  - the Chromium that JARVIS's own browser drives (Playwright's download)

Asked first, never done silently:
  - Node.js, only when the interface isn't built and npm is missing
  - Ollama (the local AI), and a local model to go with it (gigabytes)
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
STAMP = ROOT / ".install-stamp.json"
REQUIRED = ROOT / "requirements.txt"
VOICE = ROOT / "requirements-voice.txt"
DIST = ROOT / "frontend" / "dist" / "index.html"
# Bump to make every existing install run all of its steps again.
STEPS_VERSION = 1
# The local model offered when Ollama has none yet: what JARVIS is tuned on.
LOCAL_MODEL, LOCAL_MODEL_SIZE = "qwen2.5", "about 4.7 GB"


def say(message: str = "") -> None:
    print(f"  {message}" if message else "", flush=True)


def ask(question: str) -> bool:
    """Yes only when someone at the keyboard says so; a window nobody watches says no."""
    try:
        if sys.stdin is None or not sys.stdin.isatty():
            return False
        return input(f"  {question} [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def fingerprint() -> str:
    digest = hashlib.sha256(str(STEPS_VERSION).encode())
    for path in (REQUIRED, VOICE):
        if path.exists():
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


def load_stamp() -> Dict:
    try:
        data = json.loads(STAMP.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_stamp(data: Dict) -> None:
    try:
        STAMP.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError as exc:
        say(f"!  Couldn't record the install ({exc}); it will be checked again next start.")


def run(command: List[str]) -> bool:
    try:
        return subprocess.run(command, cwd=ROOT).returncode == 0
    except OSError as exc:
        say(f"!  Couldn't run {command[0]}: {exc}")
        return False


def pip_install(requirements: Path) -> bool:
    return run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                "-r", str(requirements)])


# -- what's already here ------------------------------------------------------
def _browsers_folder() -> Path:
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    if custom and custom != "0":
        return Path(custom)
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def chromium_present(exact: bool = True) -> bool:
    """Whether the Chromium this Playwright drives is on disk.

    Each Playwright version needs its own Chromium build, so after an update
    an older download doesn't count: `exact` asks Playwright which folders it
    needs (a dry run, nothing downloaded). Without it, any Chromium will do,
    which is quick enough for every start.
    """
    if exact:
        try:
            out = subprocess.run([sys.executable, "-m", "playwright", "install", "--dry-run", "chromium"],
                                 capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired):
            out = None
        if out is not None and out.returncode == 0:
            places = [line.split(":", 1)[1].strip() for line in out.stdout.splitlines()
                      if line.strip().lower().startswith("install location:")]
            wanted = [Path(p) for p in places if Path(p).name.startswith("chromium")]
            if wanted:
                return all(p.is_dir() for p in wanted)
    folder = _browsers_folder()
    return folder.is_dir() and any(folder.glob("chromium-*"))


def playwright_importable() -> bool:
    import importlib.util

    return importlib.util.find_spec("playwright") is not None


def ollama_exe() -> Optional[str]:
    found = shutil.which("ollama")
    if found:
        return found
    if sys.platform == "win32":
        guess = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        if guess.exists():
            return str(guess)
    return None


def ollama_models(exe: str) -> Optional[List[str]]:
    """The local models, or None when Ollama isn't running to say."""
    try:
        out = subprocess.run([exe, "list"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return [line.split()[0] for line in out.stdout.splitlines()[1:] if line.strip()]


def winget() -> Optional[str]:
    return shutil.which("winget") if sys.platform == "win32" else None


# -- the steps ----------------------------------------------------------------
def install_packages() -> bool:
    say("Installing JARVIS's Python packages (the first time takes a few minutes)...")
    if not pip_install(REQUIRED):
        say("x  The required packages didn't install - see pip's messages above.")
        say("   Check your internet connection, then start JARVIS again.")
        return False
    say("OK  Python packages installed")
    if VOICE.exists():
        if pip_install(VOICE):
            say("OK  Discord voice-call extras installed")
        else:
            say("!  The Discord voice-call extras didn't install; calls won't work, everything else will.")
    return True


def install_browser(force: bool) -> None:
    if not playwright_importable():
        say("!  Playwright isn't installed, so JARVIS's own browser won't work.")
        return
    if chromium_present() and not force:
        return
    say("Fetching the browser JARVIS drives (Chromium, about 170 MB)...")
    if run([sys.executable, "-m", "playwright", "install", "chromium"]):
        say("OK  Browser ready")
    else:
        say("!  The browser download didn't finish; JARVIS's own browser won't work until it does.")
        say(f"   To try again: {Path(sys.executable).name} -m playwright install chromium")


def check_node() -> None:
    """Only matters when the interface has to be built here."""
    if DIST.exists() or shutil.which("npm"):
        return
    say("The interface isn't built here, and building it needs Node.js, which isn't installed.")
    tool = winget()
    if tool and ask("Install Node.js (LTS) now with winget?"):
        if run([tool, "install", "-e", "--id", "OpenJS.NodeJS.LTS"]):
            say("OK  Node.js installed. Close this window and start JARVIS again so it's found.")
        else:
            say("!  winget didn't install Node.js; get it from https://nodejs.org")
    else:
        say("   Install Node.js 18+ from https://nodejs.org, then start JARVIS again.")


def check_local_ai(stamp: Dict) -> None:
    """Ollama is optional: JARVIS also runs on a cloud AI with your own key."""
    asked = stamp.setdefault("asked", {})
    exe = ollama_exe()
    if exe is None:
        if asked.get("ollama"):
            return
        say("Local AI: Ollama isn't installed. JARVIS can run on it (free, private, on this PC)")
        say("or on a cloud AI with your own API key, which the app helps you set up.")
        tool = winget()
        asked["ollama"] = True
        if tool and ask("Install Ollama now with winget?"):
            if run([tool, "install", "-e", "--id", "Ollama.Ollama"]):
                say("OK  Ollama installed.")
                exe = ollama_exe()
            else:
                say("!  winget didn't install Ollama; get it from https://ollama.com")
                return
        else:
            say("   Later: https://ollama.com (or: winget install Ollama.Ollama)")
            return
    if exe is None:
        say("   Ollama will be found once this window is closed and JARVIS is started again.")
        return
    models = ollama_models(exe)
    if models is None:
        say("Local AI: Ollama is installed but not running - start Ollama to use local models.")
        return
    if models:
        say(f"OK  Local AI: Ollama with {len(models)} model(s)")
        return
    if asked.get("model"):
        return
    asked["model"] = True
    say(f"Local AI: Ollama has no models yet. JARVIS works best with {LOCAL_MODEL} ({LOCAL_MODEL_SIZE}).")
    if ask(f"Download {LOCAL_MODEL} now?"):
        if run([exe, "pull", LOCAL_MODEL]):
            say(f"OK  {LOCAL_MODEL} downloaded")
        else:
            say(f"!  The download didn't finish. To try again: ollama pull {LOCAL_MODEL}")
    else:
        say(f"   Later: ollama pull {LOCAL_MODEL}")


def make_exe() -> None:
    """JARVIS.exe, made here on this PC (scripts/build_exe.py). JARVIS works without it."""
    if sys.platform != "win32":
        return
    import importlib.util

    try:
        spec = importlib.util.spec_from_file_location("jarvis_build_exe", str(ROOT / "scripts" / "build_exe.py"))
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        done = builder.build()
        if done.startswith("Made"):
            say(f"OK  {done}: double-click it to open JARVIS")
    except Exception as exc:
        say(f"!  JARVIS.exe couldn't be made ({exc}). Start JARVIS with start.bat instead; nothing else needs it.")


def report() -> None:
    import importlib.util

    def has(name: str) -> str:
        return "yes" if importlib.util.find_spec(name) is not None else "no"

    exe = ollama_exe()
    models = ollama_models(exe) if exe else None
    say(f"Python            {sys.version.split()[0]} at {sys.executable}")
    say(f"Core packages     {has('fastapi')}")
    say(f"Other apps (UIA)  {has('comtypes') if sys.platform == 'win32' else 'Windows only'}")
    say(f"Own browser       {has('playwright')}, Chromium {'yes' if chromium_present() else 'no'}")
    say(f"Discord calls     {has('nacl')}")
    say(f"Speech            {has('faster_whisper')} (recognition), {has('edge_tts')} (voices)")
    say(f"Interface built   {'yes' if DIST.exists() else 'no'}, npm {'yes' if shutil.which('npm') else 'no'}")
    if sys.platform == "win32":
        say(f"JARVIS.exe        {'yes' if (ROOT / 'JARVIS.exe').exists() else 'no - the next start makes it'}")
    say(f"Ollama            {'not installed' if not exe else ('not running' if models is None else f'{len(models)} model(s)')}")
    stamp = load_stamp()
    current = stamp.get("installed", {}).get(sys.executable) == fingerprint()
    say(f"Up to date        {'yes' if current else 'no - the next start installs'}")


def main(argv: List[str]) -> int:
    if "--check" in argv:
        report()
        return 0
    force = "--force" in argv
    stamp = load_stamp()
    installed = stamp.setdefault("installed", {})
    wanted = fingerprint()
    if installed.get(sys.executable) == wanted and not force:
        # Nothing changed; only put back a browser that was deleted.
        if playwright_importable() and not chromium_present(exact=False):
            install_browser(force=False)
        make_exe()
        return 0
    say()
    if not install_packages():
        return 1
    install_browser(force)
    check_node()
    check_local_ai(stamp)
    make_exe()
    installed[sys.executable] = wanted
    save_stamp(stamp)
    say("OK  Everything JARVIS needs is installed")
    say()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
