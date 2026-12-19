"""Draws docs/how-jarvis-works.svg, the picture of how JARVIS works that the guides show.

    python scripts/draw_how_it_works.py

The same words (backend/services/how_it_works.py) and the same drawing (frontend/src/lib/howItWorks.ts) as the screen
JARVIS opens for "show me how you work", with no particular setup. tests/test_how_it_works.py checks it's up to date.
Needs node and an installed frontend.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PICTURE = ROOT / "docs" / "how-jarvis-works.svg"


def compiled(folder: Path) -> Path:
    """lib/howItWorks.ts as something node can load."""
    out = Path(folder) / "howItWorks.cjs"
    npx = shutil.which("npx") or "npx"
    done = subprocess.run([npx, "esbuild", "src/lib/howItWorks.ts", "--bundle", "--format=cjs", "--platform=node",
                           f"--outfile={out}"], cwd=ROOT / "frontend", capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise RuntimeError(done.stderr)
    return out


def drawn(folder: Path) -> str:
    sys.path.insert(0, str(ROOT))
    from backend.services.how_it_works import ANY_COPY, picture

    words = Path(folder) / "picture.json"
    words.write_text(json.dumps(picture(ANY_COPY)), encoding="utf-8")
    script = ("const d = require(process.argv[1]); const p = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));"
              "process.stdout.write(d.poster(p));")
    done = subprocess.run(["node", "-e", script, str(compiled(folder)), str(words)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    if done.returncode:
        raise RuntimeError(done.stderr)
    return done.stdout


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        PICTURE.write_bytes(drawn(Path(folder)).encode("utf-8"))
    print(f"drew {PICTURE}")
