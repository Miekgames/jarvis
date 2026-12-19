"""2.4.1: the screen's shared clock (frontend/src/lib/frames.ts), and requests that don't each write to the disk."""
import re
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from backend.core.util import iso, utcnow

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
SRC = FRONTEND / "src"


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend (npm install --prefix frontend)")
def test_the_shared_clock(tmp_path):
    out = tmp_path / "frames.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/frames.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True, timeout=120,
                           shell=(shutil.which("npx") or "").lower().endswith(".cmd"))
    assert built.returncode == 0, built.stderr
    ran = subprocess.run(["node", str(SRC / "lib" / "frames.test.cjs"), str(out)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr


def test_what_never_stops_moving_is_on_the_shared_clock():
    """A loop of its own would run at the monitor's full speed again."""
    for rel in ("gl/ParticleField.ts", "components/HudCore.tsx", "lib/voice.ts", "components/panels/Models3DPanel.tsx"):
        text = (SRC / rel).read_text(encoding="utf-8")
        assert "onFrame(" in text, rel
        # "assemble again" waits one frame on purpose; nothing else asks the browser itself.
        own = [line for line in text.splitlines() if re.search(r"requestAnimationFrame\(", line) and "setPhase('wake')" not in line]
        assert own == [], rel
    assert "paceAnimations()" in (SRC / "App.tsx").read_text(encoding="utf-8")


def test_the_field_asks_where_its_values_go_only_once():
    text = (SRC / "gl" / "ParticleField.ts").read_text(encoding="utf-8")
    assert text.count("getUniformLocation(") == 1


async def test_a_request_writes_its_time_down_once_a_minute(auth, db):
    token = await auth.login("test-password", ip="127.0.0.1")
    seen = "SELECT last_seen FROM sessions"
    written = []
    execute = db.execute

    async def counted(sql, params=()):
        if sql.startswith("UPDATE sessions"):
            written.append(sql)
        return await execute(sql, params)

    db.execute = counted
    for _ in range(5):
        assert (await auth.resolve(token, ip="127.0.0.1"))["token"] == token
    assert written == []
    await execute("UPDATE sessions SET last_seen = ?", (iso(utcnow() - timedelta(minutes=2)),))
    old = await db.fetch_value(seen)
    for _ in range(3):
        await auth.resolve(token, ip="127.0.0.1")
    assert len(written) == 1
    assert await db.fetch_value(seen) > old
