/**
 * Cases for the 3D model viewer's maths: reading JARVIS's own GLB files, and the orbit camera.
 *
 * node mesh3d.test.cjs <path-to-compiled-mesh3d.js> <folder of GLB files + expected.json>
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const mesh3d = require(path.resolve(process.argv[2]));
const folder = path.resolve(process.argv[3]);

let passed = 0;
function check(name, fn) {
  try { fn(); passed += 1; }
  catch (error) { console.error(`FAIL: ${name}\n  ${error.message}`); process.exitCode = 1; }
}
const close = (a, b, eps = 1e-4) => Math.abs(a - b) <= eps;
const bytes = (file) => {
  const data = fs.readFileSync(path.join(folder, file));
  return data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength);
};

// -- GLB files written by services/models3d.py ------------------------------------------------
const expected = JSON.parse(fs.readFileSync(path.join(folder, 'expected.json'), 'utf8'));
for (const [file, want] of Object.entries(expected)) {
  check(`${file}: reads`, () => {
    const mesh = mesh3d.readGlb(bytes(file));
    assert.strictEqual(mesh.triangles, want.triangles);
    assert.strictEqual(mesh.parts.length, want.colours.length);
    for (let k = 0; k < 3; k += 1) {
      assert.ok(close(mesh.min[k], want.min[k], 1e-3), `min ${mesh.min} vs ${want.min}`);
      assert.ok(close(mesh.max[k], want.max[k], 1e-3), `max ${mesh.max} vs ${want.max}`);
    }
    mesh.parts.forEach((part, i) => {
      part.colour.forEach((c, k) => assert.ok(close(c, want.colours[i][k], 0.01), `colour ${part.colour} vs ${want.colours[i]}`));
      for (let v = 0; v < part.normals.length; v += 3) {
        const length = Math.hypot(part.normals[v], part.normals[v + 1], part.normals[v + 2]);
        assert.ok(close(length, 1, 1e-3), `normal length ${length}`);
      }
    });
  });
}

check('not a GLB: says so', () => {
  assert.throws(() => mesh3d.readGlb(new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]).buffer),
    /glTF 2/);
});
check('cut short: says so', () => {
  const whole = bytes(Object.keys(expected)[0]);
  assert.throws(() => mesh3d.readGlb(whole.slice(0, whole.byteLength - 100)), /cut short|no geometry/);
});

// -- the camera ---------------------------------------------------------------------------------
check('eye: yaw 0, pitch 0 is straight out along +z', () => {
  const eye = mesh3d.orbitEye([0, 1, 0], 5, 0, 0);
  assert.ok(close(eye[0], 0) && close(eye[1], 1) && close(eye[2], 5), String(eye));
});
check('eye: pitch up raises the camera', () => {
  const eye = mesh3d.orbitEye([0, 0, 0], 2, 0, Math.PI / 2);
  assert.ok(close(eye[1], 2), String(eye));
});
check('the target lands in the middle of the screen, in front', () => {
  const target = [0.3, 0.5, -0.2];
  for (const [yaw, pitch] of [[0, 0], [1, 0.4], [-2.5, 1.2], [3, -0.1]]) {
    const view = mesh3d.lookAt(mesh3d.orbitEye(target, 4, yaw, pitch), target);
    const both = mesh3d.multiply(mesh3d.perspective(0.8, 1.5, 0.1, 100), view);
    const [x, y, z] = mesh3d.project(both, target);
    assert.ok(close(x, 0) && close(y, 0), `${yaw},${pitch}: ${x},${y}`);
    assert.ok(z > -1 && z < 1, `depth ${z}`);
  }
});
check('up stays up on screen', () => {
  const view = mesh3d.lookAt(mesh3d.orbitEye([0, 0, 0], 4, 0.7, 0.3), [0, 0, 0]);
  const both = mesh3d.multiply(mesh3d.perspective(0.8, 1, 0.1, 100), view);
  assert.ok(mesh3d.project(both, [0, 1, 0])[1] > 0.05);
});
check('nearer is smaller depth', () => {
  const view = mesh3d.lookAt([0, 0, 5], [0, 0, 0]);
  const both = mesh3d.multiply(mesh3d.perspective(0.8, 1, 0.1, 100), view);
  assert.ok(mesh3d.project(both, [0, 0, 1])[2] < mesh3d.project(both, [0, 0, -1])[2]);
});
check('fit: the whole box is on screen from any side', () => {
  const min = [-0.3, 0, -1.2], max = [0.3, 0.6, 1.2];
  const middle = min.map((v, k) => (v + max[k]) / 2);
  for (const aspect of [0.6, 1, 1.8]) {
    const distance = mesh3d.fitDistance(min, max, 0.8, aspect);
    for (let yaw = 0; yaw < 6.3; yaw += 0.7) {
      const view = mesh3d.lookAt(mesh3d.orbitEye(middle, distance, yaw, 0.35), middle);
      const both = mesh3d.multiply(mesh3d.perspective(0.8, aspect, distance / 100, distance * 4), view);
      for (const corner of [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [1, 0, 1], [0, 1, 1], [1, 1, 1]]) {
        const p = corner.map((c, k) => (c ? max[k] : min[k]));
        const [x, y] = mesh3d.project(both, p);
        assert.ok(Math.abs(x) <= 1 && Math.abs(y) <= 1, `aspect ${aspect} yaw ${yaw}: ${x},${y}`);
      }
    }
  }
});

console.log(`${passed} passed`);
