"""3D files from this PC (3.0, idea 66): STL (binary and text), OBJ and GLB read in the browser, never uploaded.

The readers are frontend/src/lib/mesh3d.ts, bundled with esbuild and run in node here."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

CHECKS = r"""
const m = require(process.argv[1]);
const enc = (s) => new TextEncoder().encode(s).buffer;
const out = {};
const tri = [[0, 0, 0], [10, 0, 0], [0, 20, 30]];
// a binary STL: 80-byte header, a count, then 50 bytes a triangle
const bin = new ArrayBuffer(84 + 50 * 2);
const v = new DataView(bin);
v.setUint32(80, 2, true);
for (let t = 0; t < 2; t += 1) {
  tri.forEach((p, k) => p.forEach((n, a) => v.setFloat32(84 + t * 50 + 12 + k * 12 + a * 4, n, true)));
}
const b = m.readModelFile('part.STL', bin);
out.binary = { triangles: b.triangles, min: Array.from(b.min), max: Array.from(b.max) };
const text = 'solid cube\n facet normal 0 0 1\n  outer loop\n   vertex 0 0 0\n   vertex 10 0 0\n   vertex 0 20 30\n  endloop\n endfacet\nendsolid';
const a = m.readModelFile('part.stl', enc(text));
out.ascii = { triangles: a.triangles, max: Array.from(a.max), normals: a.parts[0].normals.length };
const obj = 'v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\nf -4/1/1 -3/2/2 -2/3/3\n';
const o = m.readModelFile('box.obj', enc(obj));
out.obj = { triangles: o.triangles, max: Array.from(o.max) };
const fails = {};
for (const [name, buffer] of [['x.obj', enc('v 0 0 0\nf 1 2 3\n')], ['x.stl', enc('not a model')],
                              ['x.obj', enc('# nothing\n')], ['x.png', enc('...')], ['x.glb', enc('nope')]]) {
  try { m.readModelFile(name, buffer); fails[name + buffer.byteLength] = 'read'; }
  catch (e) { fails[name + buffer.byteLength] = e.message; }
}
const big = { byteLength: m.MOST_BYTES + 1 };
try { m.readModelFile('huge.stl', big); fails.big = 'read'; } catch (e) { fails.big = e.message; }
out.fails = fails;
process.stdout.write(JSON.stringify(out));
"""


def test_the_readers(tmp_path):
    out = tmp_path / "mesh3d.cjs"
    built = subprocess.run(["npx", "esbuild", "src/lib/mesh3d.ts", "--bundle", "--format=cjs", "--platform=node",
                            f"--outfile={out}"], cwd=FRONTEND, capture_output=True, text=True, timeout=120, shell=True)
    assert built.returncode == 0, built.stderr
    ran = subprocess.run(["node", "-e", CHECKS, str(out)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stderr
    got = json.loads(ran.stdout)
    # STL is Z up in millimetres: 10 mm wide, 30 mm tall, 20 mm deep becomes metres, Y up.
    assert got["binary"]["triangles"] == 2
    assert [round(n, 6) for n in got["binary"]["min"]] == [0, 0, -0.02] and [round(n, 6) for n in got["binary"]["max"]] == [0.01, 0.03, 0]
    assert got["ascii"]["triangles"] == 1 and [round(n, 6) for n in got["ascii"]["max"]] == [0.01, 0.03, 0]
    assert got["ascii"]["normals"] == 9
    assert got["obj"] == {"triangles": 3, "max": [1, 1, 0]}, "a square cut in two, and a face by negative corners"
    fails = got["fails"]
    assert "corners it doesn’t have" in fails["x.obj16"]
    assert "isn’t an STL file" in fails["x.stl11"]
    assert "no triangles" in fails["x.obj10"]
    assert "STL, OBJ and GLB" in fails["x.png3"]
    assert fails["x.glb4"] != "read"
    assert "too big" in fails["big"]


def test_the_panel_reads_it_here():
    panel = (FRONTEND / "src/components/panels/Models3DPanel.tsx").read_text(encoding="utf-8")
    assert "<FileOnThisPc />" in panel and 'accept=".stl,.obj,.glb"' in panel
    assert "readModelFile(file.name, await file.arrayBuffer())" in panel
    assert "isn&rsquo;t sent anywhere" in panel
    picker = panel[panel.index("function FileOnThisPc"):]
    assert "api." not in picker and "fetch(" not in picker, "a file from the PC is never sent to JARVIS"
    assert "source?: () => Promise<Mesh>" in panel and "if (trouble && source)" in panel
