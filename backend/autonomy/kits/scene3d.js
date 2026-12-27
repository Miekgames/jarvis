/* ORION 3D kit -- real 3D scenes in WebGL2 with no libraries, for games and simulations.
 *
 * Load it with <script src="lib/scene3d.js"></script> before your own scripts. It works from any folder, offline.
 * Everything is on the global Scene3D. Units are metres; +Y is up; a yaw of 0 faces +Z.
 *
 *   const E = Scene3D.create(canvas, { time: 'night' | 'dusk' | 'day', fog: 0.012 })
 *   E.add(obj)                         put an object in the scene (or group.add(child) for parts that move together)
 *   E.loop(function (dt, t) { ... })   called every frame before drawing (dt in seconds)
 *   E.camera = { pos: [x,y,z], target: [x,y,z], fov: 60 }      Scene3D.chase(E, obj, { dist: 7, height: 2.5 })
 *
 *   Objects: Scene3D.object(geometry, material) -> { pos: [x,y,z], rot: [pitch, yaw, roll], scale: [x,y,z],
 *            visible, add(child) };  Scene3D.group() is an object with no shape of its own.
 *   Shapes:  Scene3D.shape.box(w,h,d) .cylinder(r,h,sides) .sphere(r) .plane(w,d) .rock(size, seed)
 *            .extrude([[x,y], ...] outline, depth)   (outline in the XY plane, extruded along Z)
 *   Material: Scene3D.material({ color: '#88aaff', rough: 0.5, metal: 0, emissive: '#ffcc66', glow: 1,
 *            opacity: 1, map: texture, emissiveMap: texture })
 *   Textures: Scene3D.texture(function (ctx, w, h) { ...draw... }, 256, 256)
 *
 *   Lights:  E.spot({ pos, dir, color, intensity, range, angle, beam: 0.35, glow: true, parent })
 *            E.point({ pos, color, intensity, range, glow, parent })     (parent: an object -- pos/dir are then
 *            relative to it and follow it). beam > 0 draws the visible cone of light through the air.
 *   Particles: E.emitter({ kind: 'smoke' | 'fire' | 'spark', pos, parent, rate, size, life, rise, spread,
 *            light: true }) -> set .rate any time (e.g. tyre smoke = slip * 80), .burst(n)
 *   Water:   E.water({ x, z, w, d, y })  -- a reflecting surface (a lake, a puddle). Everything above it shows in it.
 *
 *   Ready-made: Scene3D.build.car(E, { color, style: 'sport' | 'sedan', plate: 'AB12 CDE', stripe }) -> a car (body,
 *                                                         glass, wing, number plate, wheels, headlights with beams,
 *                                                         tail lights); .wheels[i].spin / .steer, .lights
 *               Scene3D.build.building(E, { w, d, h, x, z, seed })  -> a building with lit windows
 *               Scene3D.build.road(E, [[x,z], ...], { width, closed, kerbs, wet }) -> a track: .length,
 *                                    .at(s) -> { pos, dir, right, yaw }, .nearest([x,y,z]) -> { s, offset (+ right),
 *                                    pos, onRoad }
 *               Scene3D.build.lamp(E, { x, z, h, yaw })  -> a street lamp with a real light and beam
 *               Scene3D.build.rock(E, { x, z, size, seed })  -> a rock (on the road or beside it)
 *               Scene3D.build.ground(E, { size, color })
 *               Scene3D.build.circuit(E, { seed, size: 220, width: 13, wet }) -> a race track (as road) that never
 *                                    crosses itself, with a chequered start line and a gantry: .grid(i) -> { x, z, yaw }
 *                                    where car i starts; .startLights.set(n) (0..5 red lights) and .startLights.go()
 *               Scene3D.build.city(E, track, { seed, tall: 40, rocks: 10, puddles: 6, fires: 3, lake: true })
 *                                 -> a night city along the track: buildings with lit windows, street lamps with beams,
 *                                    rocks, puddles, burning barrels with smoke, a harbour reflecting it all
 *   Scene3D.minimap(canvas2d, track, [{ x, z, color }])   draw a minimap of the track and the cars (each frame;
 *                                    pass null for the canvas and it makes its own in the corner)
 *
 *   Scene3D.inventory() says what is really in the scene (beams, emitters by kind, waters, rocks, lit windows,
 *   cars, frames drawn) -- ORION's checks read it, so it must never be faked.
 */
(function (root) {
  'use strict';

  // -- maths --------------------------------------------------------------------------------------------------------
  const V = {
    add: (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]],
    sub: (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]],
    scale: (a, s) => [a[0] * s, a[1] * s, a[2] * s],
    dot: (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2],
    cross: (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]],
    len: (a) => Math.hypot(a[0], a[1], a[2]),
    norm: (a) => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; },
    lerp: (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t],
  };
  const M = {
    ident() { const m = new Float32Array(16); m[0] = m[5] = m[10] = m[15] = 1; return m; },
    mul(a, b) {
      const o = new Float32Array(16);
      for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
        o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
      }
      return o;
    },
    persp(fovy, aspect, n, f) {
      const m = new Float32Array(16), t = 1 / Math.tan(fovy / 2);
      m[0] = t / aspect; m[5] = t; m[10] = (f + n) / (n - f); m[11] = -1; m[14] = 2 * f * n / (n - f);
      return m;
    },
    lookAt(eye, target, up) {
      let z = V.norm(V.sub(eye, target));
      let x = V.cross(up, z);
      if (V.len(x) < 1e-6) x = V.cross([0, 0, 1], z);
      x = V.norm(x);
      const y = V.cross(z, x), m = new Float32Array(16);
      m[0] = x[0]; m[4] = x[1]; m[8] = x[2];
      m[1] = y[0]; m[5] = y[1]; m[9] = y[2];
      m[2] = z[0]; m[6] = z[1]; m[10] = z[2];
      m[12] = -V.dot(x, eye); m[13] = -V.dot(y, eye); m[14] = -V.dot(z, eye); m[15] = 1;
      return m;
    },
    /** position, rotation [pitch (X), yaw (Y), roll (Z)] applied yaw then pitch then roll, scale */
    trs(p, r, s) {
      const cy = Math.cos(r[1]), sy = Math.sin(r[1]), cx = Math.cos(r[0]), sx = Math.sin(r[0]);
      const cz = Math.cos(r[2]), sz = Math.sin(r[2]);
      // R = Ry * Rx * Rz
      const m00 = cy * cz + sy * sx * sz, m01 = -cy * sz + sy * sx * cz, m02 = sy * cx;
      const m10 = cx * sz, m11 = cx * cz, m12 = -sx;
      const m20 = -sy * cz + cy * sx * sz, m21 = sy * sz + cy * sx * cz, m22 = cy * cx;
      const m = new Float32Array(16);
      m[0] = m00 * s[0]; m[1] = m10 * s[0]; m[2] = m20 * s[0];
      m[4] = m01 * s[1]; m[5] = m11 * s[1]; m[6] = m21 * s[1];
      m[8] = m02 * s[2]; m[9] = m12 * s[2]; m[10] = m22 * s[2];
      m[12] = p[0]; m[13] = p[1]; m[14] = p[2]; m[15] = 1;
      return m;
    },
    point(m, p) { return [m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12], m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13],
                          m[2] * p[0] + m[6] * p[1] + m[10] * p[2] + m[14]]; },
    dir(m, d) { return V.norm([m[0] * d[0] + m[4] * d[1] + m[8] * d[2], m[1] * d[0] + m[5] * d[1] + m[9] * d[2],
                               m[2] * d[0] + m[6] * d[1] + m[10] * d[2]]); },
    normal(m) {                                     // inverse transpose of the upper 3x3
      const a = m[0], b = m[4], c = m[8], d = m[1], e = m[5], f = m[9], g = m[2], h = m[6], i = m[10];
      const A = e * i - f * h, B = -(d * i - f * g), C = d * h - e * g;
      const det = a * A + b * B + c * C || 1e-9;
      const o = new Float32Array(9);
      o[0] = A / det; o[1] = -(b * i - c * h) / det; o[2] = (b * f - c * e) / det;
      o[3] = B / det; o[4] = (a * i - c * g) / det; o[5] = -(a * f - c * d) / det;
      o[6] = C / det; o[7] = -(a * h - b * g) / det; o[8] = (a * e - b * d) / det;
      // that is the inverse (row-major); its transpose, column-major, is the same numbers read as columns
      return new Float32Array([o[0], o[3], o[6], o[1], o[4], o[7], o[2], o[5], o[8]]);
    },
    invert(m) {
      const inv = new Float32Array(16);
      inv[0] = m[5] * m[10] * m[15] - m[5] * m[11] * m[14] - m[9] * m[6] * m[15] + m[9] * m[7] * m[14] + m[13] * m[6] * m[11] - m[13] * m[7] * m[10];
      inv[4] = -m[4] * m[10] * m[15] + m[4] * m[11] * m[14] + m[8] * m[6] * m[15] - m[8] * m[7] * m[14] - m[12] * m[6] * m[11] + m[12] * m[7] * m[10];
      inv[8] = m[4] * m[9] * m[15] - m[4] * m[11] * m[13] - m[8] * m[5] * m[15] + m[8] * m[7] * m[13] + m[12] * m[5] * m[11] - m[12] * m[7] * m[9];
      inv[12] = -m[4] * m[9] * m[14] + m[4] * m[10] * m[13] + m[8] * m[5] * m[14] - m[8] * m[6] * m[13] - m[12] * m[5] * m[10] + m[12] * m[6] * m[9];
      inv[1] = -m[1] * m[10] * m[15] + m[1] * m[11] * m[14] + m[9] * m[2] * m[15] - m[9] * m[3] * m[14] - m[13] * m[2] * m[11] + m[13] * m[3] * m[10];
      inv[5] = m[0] * m[10] * m[15] - m[0] * m[11] * m[14] - m[8] * m[2] * m[15] + m[8] * m[3] * m[14] + m[12] * m[2] * m[11] - m[12] * m[3] * m[10];
      inv[9] = -m[0] * m[9] * m[15] + m[0] * m[11] * m[13] + m[8] * m[1] * m[15] - m[8] * m[3] * m[13] - m[12] * m[1] * m[11] + m[12] * m[3] * m[9];
      inv[13] = m[0] * m[9] * m[14] - m[0] * m[10] * m[13] - m[8] * m[1] * m[14] + m[8] * m[2] * m[13] + m[12] * m[1] * m[10] - m[12] * m[2] * m[9];
      inv[2] = m[1] * m[6] * m[15] - m[1] * m[7] * m[14] - m[5] * m[2] * m[15] + m[5] * m[3] * m[14] + m[13] * m[2] * m[7] - m[13] * m[3] * m[6];
      inv[6] = -m[0] * m[6] * m[15] + m[0] * m[7] * m[14] + m[4] * m[2] * m[15] - m[4] * m[3] * m[14] - m[12] * m[2] * m[7] + m[12] * m[3] * m[6];
      inv[10] = m[0] * m[5] * m[15] - m[0] * m[7] * m[13] - m[4] * m[1] * m[15] + m[4] * m[3] * m[13] + m[12] * m[1] * m[7] - m[12] * m[3] * m[5];
      inv[14] = -m[0] * m[5] * m[14] + m[0] * m[6] * m[13] + m[4] * m[1] * m[14] - m[4] * m[2] * m[13] - m[12] * m[1] * m[6] + m[12] * m[2] * m[5];
      inv[3] = -m[1] * m[6] * m[11] + m[1] * m[7] * m[10] + m[5] * m[2] * m[11] - m[5] * m[3] * m[10] - m[9] * m[2] * m[7] + m[9] * m[3] * m[6];
      inv[7] = m[0] * m[6] * m[11] - m[0] * m[7] * m[10] - m[4] * m[2] * m[11] + m[4] * m[3] * m[10] + m[8] * m[2] * m[7] - m[8] * m[3] * m[6];
      inv[11] = -m[0] * m[5] * m[11] + m[0] * m[7] * m[9] + m[4] * m[1] * m[11] - m[4] * m[3] * m[9] - m[8] * m[1] * m[7] + m[8] * m[3] * m[5];
      inv[15] = m[0] * m[5] * m[10] - m[0] * m[6] * m[9] - m[4] * m[1] * m[10] + m[4] * m[2] * m[9] + m[8] * m[1] * m[6] - m[8] * m[2] * m[5];
      let det = m[0] * inv[0] + m[1] * inv[4] + m[2] * inv[8] + m[3] * inv[12];
      det = det ? 1 / det : 0;
      for (let i = 0; i < 16; i++) inv[i] *= det;
      return inv;
    },
  };
  function random(seed) {                                  // the same numbers for the same seed
    let s = (seed >>> 0) || 1;
    return function () { s ^= s << 13; s ^= s >>> 17; s ^= s << 5; return ((s >>> 0) % 1e6) / 1e6; };
  }
  function color(c, fallback) {
    if (Array.isArray(c)) return c.slice(0, 3);
    if (typeof c === 'string' && /^#[0-9a-f]{3,6}$/i.test(c)) {
      let h = c.slice(1);
      if (h.length === 3) h = h.split('').map((x) => x + x).join('');
      const n = parseInt(h, 16);
      return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255].map((v) => Math.pow(v, 2.2));
    }
    return fallback ? fallback.slice() : [0.8, 0.8, 0.8];
  }

  // -- shapes ---------------------------------------------------------------------------------------------------------
  function geo() { return { p: [], n: [], uv: [], i: [] }; }
  function quad(g, a, b, c, d, n, uvs) {                    // a b c d counter-clockwise seen from the normal side
    const k = g.p.length / 3;
    [a, b, c, d].forEach((v, j) => { g.p.push(v[0], v[1], v[2]); g.n.push(n[0], n[1], n[2]); g.uv.push(uvs[j][0], uvs[j][1]); });
    g.i.push(k, k + 1, k + 2, k, k + 2, k + 3);
  }
  const shape = {
    box(w, h, d, uvScale) {
      const g = geo(), x = w / 2, y = h / 2, z = d / 2, s = uvScale || 0;
      const U = (a, b) => s ? [[0, 0], [a * s, 0], [a * s, b * s], [0, b * s]] : [[0, 0], [1, 0], [1, 1], [0, 1]];
      quad(g, [-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z], [0, 0, 1], U(w, h));
      quad(g, [x, -y, -z], [-x, -y, -z], [-x, y, -z], [x, y, -z], [0, 0, -1], U(w, h));
      quad(g, [x, -y, z], [x, -y, -z], [x, y, -z], [x, y, z], [1, 0, 0], U(d, h));
      quad(g, [-x, -y, -z], [-x, -y, z], [-x, y, z], [-x, y, -z], [-1, 0, 0], U(d, h));
      quad(g, [-x, y, z], [x, y, z], [x, y, -z], [-x, y, -z], [0, 1, 0], U(w, d));
      quad(g, [-x, -y, -z], [x, -y, -z], [x, -y, z], [-x, -y, z], [0, -1, 0], U(w, d));
      return g;
    },
    plane(w, d, uvScale) {
      const g = geo(), x = w / 2, z = d / 2, s = uvScale || 1;
      quad(g, [-x, 0, z], [x, 0, z], [x, 0, -z], [-x, 0, -z], [0, 1, 0], [[0, 0], [w * s, 0], [w * s, d * s], [0, d * s]]);
      return g;
    },
    cylinder(r, h, sides) {
      const g = geo(), n = sides || 20, y0 = -h / 2, y1 = h / 2;
      for (let k = 0; k < n; k++) {
        const a0 = k / n * Math.PI * 2, a1 = (k + 1) / n * Math.PI * 2;
        const p0 = [Math.cos(a0) * r, Math.sin(a0) * r], p1 = [Math.cos(a1) * r, Math.sin(a1) * r];
        const k0 = g.p.length / 3;                         // side, smooth normals
        g.p.push(p0[0], y0, p0[1], p1[0], y0, p1[1], p1[0], y1, p1[1], p0[0], y1, p0[1]);
        g.n.push(Math.cos(a0), 0, Math.sin(a0), Math.cos(a1), 0, Math.sin(a1), Math.cos(a1), 0, Math.sin(a1), Math.cos(a0), 0, Math.sin(a0));
        g.uv.push(k / n, 0, (k + 1) / n, 0, (k + 1) / n, 1, k / n, 1);
        g.i.push(k0, k0 + 2, k0 + 1, k0, k0 + 3, k0 + 2);
        const c = g.p.length / 3;                          // caps
        g.p.push(0, y1, 0, p0[0], y1, p0[1], p1[0], y1, p1[1], 0, y0, 0, p1[0], y0, p1[1], p0[0], y0, p0[1]);
        g.n.push(0, 1, 0, 0, 1, 0, 0, 1, 0, 0, -1, 0, 0, -1, 0, 0, -1, 0);
        g.uv.push(0.5, 0.5, 0.5 + p0[0] / r / 2, 0.5 + p0[1] / r / 2, 0.5 + p1[0] / r / 2, 0.5 + p1[1] / r / 2,
                  0.5, 0.5, 0.5 + p1[0] / r / 2, 0.5 + p1[1] / r / 2, 0.5 + p0[0] / r / 2, 0.5 + p0[1] / r / 2);
        g.i.push(c, c + 2, c + 1, c + 3, c + 5, c + 4);
      }
      return g;
    },
    sphere(r, rings) {
      const g = geo(), R = rings || 12, S = R * 2;
      for (let y = 0; y <= R; y++) for (let x = 0; x <= S; x++) {
        const t = y / R * Math.PI, f = x / S * Math.PI * 2;
        const n = [Math.sin(t) * Math.cos(f), Math.cos(t), Math.sin(t) * Math.sin(f)];
        g.p.push(n[0] * r, n[1] * r, n[2] * r); g.n.push(n[0], n[1], n[2]); g.uv.push(x / S, y / R);
      }
      for (let y = 0; y < R; y++) for (let x = 0; x < S; x++) {
        const a = y * (S + 1) + x, b = a + S + 1;
        g.i.push(a, a + 1, b, b, a + 1, b + 1);
      }
      return g;
    },
    /** A rock: a lumpy, faceted stone about `size` metres across. */
    rock(size, seed) {
      const rand = random(seed || 7), g = shape.sphere(size / 2, 5), out = geo();
      const bumps = [];
      for (let k = 0; k < 6; k++) bumps.push([rand() * 2 - 1, rand() * 2 - 1, rand() * 2 - 1, 0.15 + rand() * 0.35]);
      const pos = [];
      for (let k = 0; k < g.p.length; k += 3) {
        const v = [g.p[k], g.p[k + 1], g.p[k + 2]], d = V.norm(v);
        let f = 1;
        bumps.forEach((b) => { f += b[3] * Math.max(0, V.dot(d, V.norm(b))) ** 3 * (rand() > 0.5 ? 1 : -0.6); });
        f *= 0.85 + 0.3 * rand();
        pos.push([v[0] * f, Math.max(v[1] * f * 0.7, -size * 0.08), v[2] * f]);
      }
      for (let k = 0; k < g.i.length; k += 3) {           // faceted: one normal per triangle
        const a = pos[g.i[k]], b = pos[g.i[k + 1]], c = pos[g.i[k + 2]];
        const n = V.norm(V.cross(V.sub(c, a), V.sub(b, a)));
        const base = out.p.length / 3;
        [a, b, c].forEach((v) => { out.p.push(v[0], v[1], v[2]); out.n.push(n[0], n[1], n[2]); out.uv.push(v[0], v[2]); });
        out.i.push(base, base + 1, base + 2);
      }
      return out;
    },
    /** An outline in XY ([[x,y], ...], either winding) extruded `depth` along Z, centred. */
    extrude(outline, depth) {
      const g = geo(), z = depth / 2;
      let pts = outline.map((p) => [p[0], p[1]]);
      let area = 0;
      for (let k = 0; k < pts.length; k++) { const a = pts[k], b = pts[(k + 1) % pts.length]; area += a[0] * b[1] - b[0] * a[1]; }
      if (area < 0) pts = pts.reverse();                    // counter-clockwise
      const tris = earcut(pts);
      [[z, 1], [-z, -1]].forEach(([zz, side]) => {
        const base = g.p.length / 3;
        pts.forEach((p) => { g.p.push(p[0], p[1], zz); g.n.push(0, 0, side); g.uv.push(p[0], p[1]); });
        for (let k = 0; k < tris.length; k += 3) {
          if (side > 0) g.i.push(base + tris[k], base + tris[k + 1], base + tris[k + 2]);
          else g.i.push(base + tris[k], base + tris[k + 2], base + tris[k + 1]);
        }
      });
      for (let k = 0; k < pts.length; k++) {
        const a = pts[k], b = pts[(k + 1) % pts.length];
        const n = V.norm([b[1] - a[1], -(b[0] - a[0]), 0]);
        const L = Math.hypot(b[0] - a[0], b[1] - a[1]);
        quad(g, [a[0], a[1], -z], [b[0], b[1], -z], [b[0], b[1], z], [a[0], a[1], z], n,
             [[0, 0], [L, 0], [L, depth], [0, depth]]);
      }
      return g;
    },
  };
  function earcut(pts) {                                    // ear clipping for a simple counter-clockwise polygon
    const idx = pts.map((_, k) => k), out = [];
    const cross = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
    const inside = (p, a, b, c) => cross(a, b, p) >= 0 && cross(b, c, p) >= 0 && cross(c, a, p) >= 0;
    let guard = 0;
    while (idx.length > 3 && guard++ < 10000) {
      let cut = false;
      for (let k = 0; k < idx.length; k++) {
        const i0 = idx[(k + idx.length - 1) % idx.length], i1 = idx[k], i2 = idx[(k + 1) % idx.length];
        const a = pts[i0], b = pts[i1], c = pts[i2];
        if (cross(a, b, c) <= 1e-12) continue;
        let ear = true;
        for (const j of idx) {
          if (j === i0 || j === i1 || j === i2) continue;
          if (inside(pts[j], a, b, c)) { ear = false; break; }
        }
        if (!ear) continue;
        out.push(i0, i1, i2); idx.splice(k, 1); cut = true; break;
      }
      if (!cut) break;
    }
    if (idx.length === 3) out.push(idx[0], idx[1], idx[2]);
    return out;
  }

  // -- materials, textures, objects -----------------------------------------------------------------------------------
  function material(o) {
    o = o || {};
    const glow = o.glow == null ? 1 : o.glow;
    return { color: color(o.color, [0.7, 0.7, 0.7]), rough: o.rough == null ? 0.6 : o.rough, metal: o.metal || 0,
             emissive: o.emissive ? V.scale(color(o.emissive), glow) : [0, 0, 0], opacity: o.opacity == null ? 1 : o.opacity,
             map: o.map || null, emissiveMap: o.emissiveMap || null, unlit: !!o.unlit };
  }
  function texture(draw, w, h) {
    const c = root.document.createElement('canvas');
    c.width = w || 256; c.height = h || 256;
    draw(c.getContext('2d'), c.width, c.height);
    return { canvas: c, gl: null };
  }
  function Obj(g, mat) {
    this.geometry = g || null; this.material = mat || null; this.mesh = null;
    this.pos = [0, 0, 0]; this.rot = [0, 0, 0]; this.scale = [1, 1, 1];
    this.children = []; this.parent = null; this.visible = true; this.world = M.ident(); this.kind = '';
  }
  Obj.prototype.add = function (child) { child.parent = this; this.children.push(child); return child; };
  Obj.prototype.remove = function (child) { const k = this.children.indexOf(child); if (k >= 0) this.children.splice(k, 1); };
  function object(g, mat) { return new Obj(g, mat || material()); }
  function group() { return new Obj(null, null); }

  // -- shaders ----------------------------------------------------------------------------------------------------------
  const MAXL = 16;
  const NOISE = `
    float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
    float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.-2.*f);
      return mix(mix(hash(i), hash(i+vec2(1,0)), f.x), mix(hash(i+vec2(0,1)), hash(i+vec2(1,1)), f.x), f.y); }`;
  const TONE = `vec3 tone(vec3 c){ c = c*(2.51*c+.03)/(c*(2.43*c+.59)+.14); return pow(clamp(c,0.,1.), vec3(1./2.2)); }`;
  const STD_VS = `#version 300 es
    in vec3 aPos; in vec3 aNor; in vec2 aUv;
    uniform mat4 uModel, uViewProj; uniform mat3 uNormalMat;
    out vec3 vWorld; out vec3 vNor; out vec2 vUv;
    void main(){ vec4 w = uModel*vec4(aPos,1.); vWorld = w.xyz; vNor = uNormalMat*aNor; vUv = aUv; gl_Position = uViewProj*w; }`;
  const STD_FS = `#version 300 es
    precision highp float;
    in vec3 vWorld; in vec3 vNor; in vec2 vUv;
    uniform vec3 uColor, uEmissive, uCam, uSunDir, uSunCol, uSkyCol, uGroundCol, uFogCol;
    uniform float uRough, uMetal, uOpacity, uFog; uniform int uHasMap, uHasEmap, uUnlit, uNL;
    uniform sampler2D uMap, uEmap; uniform vec4 uClip;
    uniform vec4 uLPos[${MAXL}], uLCol[${MAXL}], uLDir[${MAXL}];
    out vec4 frag;
    ${TONE}
    void main(){
      if (dot(vec4(vWorld,1.), uClip) < 0.) discard;
      vec3 base = uColor; if (uHasMap == 1) base *= pow(texture(uMap, vUv).rgb, vec3(2.2));
      vec3 N = normalize(vNor); if (!gl_FrontFacing) N = -N;
      vec3 Vd = normalize(uCam - vWorld);
      float shin = mix(300., 6., uRough);
      vec3 spec0 = mix(vec3(.04), base, uMetal), diff = base*(1.-uMetal);
      vec3 col = diff*mix(uGroundCol, uSkyCol, N.y*.5+.5);
      float nl = max(dot(N, -uSunDir), 0.); vec3 H = normalize(Vd - uSunDir);
      col += (diff + spec0*pow(max(dot(N,H),0.),shin)*(shin+8.)/25.)*nl*uSunCol;
      for (int k = 0; k < ${MAXL}; k++){
        if (k >= uNL) break;
        vec3 L = uLPos[k].xyz - vWorld; float d = length(L); L /= max(d, 1e-4);
        float att = pow(clamp(1.-d/uLPos[k].w, 0., 1.), 2.)/(1.+.05*d*d);
        if (uLCol[k].w > -1.5) att *= smoothstep(uLCol[k].w, uLDir[k].w, dot(-L, uLDir[k].xyz));
        float nl2 = max(dot(N,L),0.); vec3 H2 = normalize(L+Vd);
        col += (diff + spec0*pow(max(dot(N,H2),0.),shin)*(shin+8.)/25.)*nl2*uLCol[k].rgb*att;
      }
      float fr = pow(1.-max(dot(N,Vd),0.), 5.); vec3 F = spec0 + (1.-spec0)*fr;
      vec3 R = reflect(-Vd, N);
      col += F*mix(uGroundCol, uSkyCol*1.5, clamp(R.y*.5+.5,0.,1.))*(1.-uRough*.85);
      vec3 em = uEmissive; if (uHasEmap == 1) em *= pow(texture(uEmap, vUv).rgb, vec3(2.2));
      col += em;
      if (uUnlit == 1) col = base + em;
      vec3 dv = vWorld - uCam; float fog = 1.-exp(-uFog*uFog*dot(dv,dv));
      col = mix(col, uFogCol, clamp(fog, 0., 1.));
      frag = vec4(tone(col), uOpacity);
    }`;
  const SKY_VS = `#version 300 es
    in vec3 aPos; out vec2 vP; void main(){ vP = aPos.xy; gl_Position = vec4(aPos.xy, .9999, 1.); }`;
  const SKY_FS = `#version 300 es
    precision highp float;
    in vec2 vP; uniform mat4 uInvVP; uniform vec3 uCam, uTop, uHorizon, uSunDir, uSunCol; uniform float uStars, uMoon;
    out vec4 frag;
    ${NOISE}
    ${TONE}
    void main(){
      vec4 a = uInvVP*vec4(vP, 1., 1.); vec3 d = normalize(a.xyz/a.w - uCam);
      float h = clamp(d.y, -.2, 1.);
      vec3 col = mix(uHorizon, uTop, pow(max(h,0.), .5));
      if (h < 0.) col = uHorizon*(1.+h*2.);
      vec3 s = -uSunDir; float sd = max(dot(d, s), 0.);
      col += uSunCol*(pow(sd, 600.)*30.*uMoon + pow(sd, 8.)*.25);
      if (uStars > 0. && d.y > 0.) {
        vec2 g = vec2(atan(d.x, d.z)*80., d.y*160.); float st = hash(floor(g));
        float tw = step(.995, st)*smoothstep(.5, .0, length(fract(g)-.5));
        col += vec3(tw*uStars*(.6+.4*hash(floor(g)+3.)));
      }
      frag = vec4(tone(col), 1.);
    }`;
  const WATER_FS = `#version 300 es
    precision highp float;
    in vec3 vWorld; in vec3 vNor; in vec2 vUv;
    uniform sampler2D uRefl; uniform mat4 uReflVP; uniform float uTime, uFog; uniform vec3 uCam, uDeep, uFogCol;
    out vec4 frag;
    ${NOISE}
    void main(){
      vec2 q = vWorld.xz;
      vec2 ripple = vec2(noise(q*1.3+uTime*.6) - noise(q*1.3-uTime*.5), noise(q.yx*1.1+uTime*.4) - noise(q.yx*1.7-uTime*.3));
      vec4 rc = uReflVP*vec4(vWorld, 1.); vec2 uv = rc.xy/rc.w*.5+.5 + ripple*.008;
      vec3 refl = texture(uRefl, clamp(uv, .001, .999)).rgb;
      vec3 Vd = normalize(uCam - vWorld);
      float fres = .35 + .65*pow(1.-max(Vd.y, 0.), 4.);
      vec3 col = mix(pow(uDeep, vec3(1./2.2)), refl, fres);
      vec3 dv = vWorld - uCam; float fog = 1.-exp(-uFog*uFog*dot(dv,dv));
      frag = vec4(mix(col, pow(uFogCol, vec3(1./2.2)), clamp(fog,0.,1.)), 1.);
    }`;
  const BEAM_VS = `#version 300 es
    in vec3 aPos; in vec3 aNor; uniform mat4 uModel, uViewProj;
    out float vZ; out vec3 vWorld; out vec3 vNor;
    void main(){ vec4 w = uModel*vec4(aPos,1.); vWorld = w.xyz; vZ = aPos.z; vNor = mat3(uModel)*aNor; gl_Position = uViewProj*w; }`;
  const BEAM_BUDGET = 24;                // beams drawn at once: the nearest to the camera
  const BEAM_FS = `#version 300 es
    precision highp float;
    in float vZ; in vec3 vWorld; in vec3 vNor; uniform vec3 uCol, uCam; uniform float uStrength; uniform vec4 uClip;
    out vec4 frag;
    void main(){
      if (dot(vec4(vWorld,1.), uClip) < 0.) discard;
      float edge = abs(dot(normalize(vNor), normalize(uCam - vWorld)));
      float a = uStrength*pow(1.-vZ, 1.6)*pow(edge, 1.5)*smoothstep(0., .08, vZ);
      frag = vec4(uCol*a, 1.);
    }`;
  const PT_VS = `#version 300 es
    in vec3 aPos; in vec3 aInfo; in vec3 aCol;
    uniform mat4 uViewProj; uniform float uScale;
    out float vLife; out float vSeed; out vec3 vCol;
    void main(){ vec4 p = uViewProj*vec4(aPos,1.); gl_Position = p;
      gl_PointSize = clamp(aInfo.x*uScale/max(p.w, .05), 1., 512.); vLife = aInfo.y; vSeed = aInfo.z; vCol = aCol; }`;
  const PT_FS = `#version 300 es
    precision highp float;
    in float vLife; in float vSeed; in vec3 vCol; uniform int uKind; uniform float uLight;
    out vec4 frag;
    ${NOISE}
    void main(){
      vec2 c = gl_PointCoord*2.-1.; float r = length(c); if (r > 1.) discard;
      float n = noise(c*2.5 + vSeed*17.);
      if (uKind == 0) {                       // smoke: soft, grey, fading as it grows
        float a = (1.-smoothstep(.15, 1., r))*(.55+.45*n)*(1.-vLife)*.55;
        frag = vec4(vCol*uLight, a);
      } else if (uKind == 1) {                // fire: hot white-yellow core, orange, dark red edges
        float heat = (1.-r)*(1.-vLife)*(.7+.5*n);
        vec3 col = mix(vec3(.5,.05,0.), vec3(1.,.55,.1), clamp(heat*1.6,0.,1.)) + vec3(1.,.85,.5)*pow(heat,3.)*1.5;
        frag = vec4(col*heat*1.4, 1.);
      } else {                                // sparks and glows
        float g = pow(1.-r, uKind == 2 ? 3. : 2.2)*(1.-vLife);
        frag = vec4(vCol*g, 1.);
      }
    }`;

  function compile(gl, vs, fs) {
    const make = (type, src) => {
      const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error('3D kit shader: ' + gl.getShaderInfoLog(s));
      return s;
    };
    const p = gl.createProgram();
    gl.attachShader(p, make(gl.VERTEX_SHADER, vs)); gl.attachShader(p, make(gl.FRAGMENT_SHADER, fs));
    gl.bindAttribLocation(p, 0, 'aPos'); gl.bindAttribLocation(p, 1, 'aNor'); gl.bindAttribLocation(p, 2, 'aUv');
    gl.bindAttribLocation(p, 1, 'aInfo'); gl.bindAttribLocation(p, 2, 'aCol');
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error('3D kit program: ' + gl.getProgramInfoLog(p));
    const u = {}, count = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
    for (let k = 0; k < count; k++) {
      const info = gl.getActiveUniform(p, k), name = info.name.replace(/\[0\]$/, '');
      u[name] = gl.getUniformLocation(p, info.name);
    }
    return { p: p, u: u };
  }

  const TIMES = {
    night: { top: [0.004, 0.008, 0.03], horizon: [0.03, 0.04, 0.08], sun: [-0.3, -0.8, 0.5], sunCol: [0.10, 0.12, 0.2],
             sky: [0.035, 0.045, 0.09], ground: [0.01, 0.01, 0.015], fog: [0.02, 0.025, 0.05], stars: 1, moon: 1 },
    dusk: { top: [0.06, 0.09, 0.25], horizon: [0.9, 0.38, 0.14], sun: [-0.7, -0.15, 0.6], sunCol: [1.6, 0.8, 0.4],
            sky: [0.25, 0.22, 0.3], ground: [0.06, 0.04, 0.03], fog: [0.35, 0.22, 0.18], stars: 0.2, moon: 0 },
    day: { top: [0.12, 0.3, 0.75], horizon: [0.6, 0.75, 0.95], sun: [-0.4, -0.85, 0.3], sunCol: [3.0, 2.8, 2.5],
           sky: [0.45, 0.55, 0.75], ground: [0.12, 0.1, 0.08], fog: [0.55, 0.65, 0.8], stars: 0, moon: 0 },
  };

  const counts = { beams: 0, lights: 0, emitters: { smoke: 0, fire: 0, spark: 0 }, waters: 0, rocks: 0, litWindows: 0,
                   cars: 0, buildings: 0, roads: 0, frames: 0, particles: 0, objects: 0 };

  // -- the engine -------------------------------------------------------------------------------------------------------
  function create(canvas, options) {
    options = options || {};
    const gl = canvas.getContext('webgl2', { antialias: true, alpha: false });
    if (!gl) throw new Error('This browser has no WebGL2, which the 3D view needs.');
    const progs = { std: compile(gl, STD_VS, STD_FS), sky: compile(gl, SKY_VS, SKY_FS),
                    water: compile(gl, STD_VS, WATER_FS), beam: compile(gl, BEAM_VS, BEAM_FS), pts: compile(gl, PT_VS, PT_FS) };
    const time = TIMES[options.time] || TIMES.night;
    const E = {
      gl: gl, canvas: canvas, root: group(), time: time, fog: options.fog == null ? 0.01 : options.fog,
      camera: { pos: [0, 5, -10], target: [0, 0, 0], fov: 60, near: 0.1, far: 2000 },
      lights: [], emitters: [], waters: [], particles: [], callbacks: [], t: 0, frames: 0, error: '',
      add: function (o) { return E.root.add(o); },
      remove: function (o) { (o.parent || E.root).remove(o); },
      loop: function (fn) { E.callbacks.push(fn); },
    };

    // buffers
    function upload(o) {
      const g = o.geometry, vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      const put = (data, loc, size) => {
        const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
        gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, gl.FLOAT, false, 0, 0);
      };
      put(g.p, 0, 3); put(g.n, 1, 3); put(g.uv, 2, 2);
      const ib = gl.createBuffer(); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ib);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint32Array(g.i), gl.STATIC_DRAW);
      gl.bindVertexArray(null);
      o.mesh = { vao: vao, count: g.i.length };
      if (o.kind === 'rock') counts.rocks++;
    }
    function tex(t) {
      if (t.gl) return t.gl;
      const tx = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tx);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, t.canvas);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
      const aniso = gl.getExtension('EXT_texture_filter_anisotropic');
      if (aniso) gl.texParameterf(gl.TEXTURE_2D, aniso.TEXTURE_MAX_ANISOTROPY_EXT, 8);
      t.gl = tx; return tx;
    }
    const sky = (function () {
      const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
      const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      gl.bindVertexArray(null); return vao;
    })();
    const cone = (function () {                              // apex at 0, axis +Z, radius 1 at z = 1, open
      const g = geo(), n = 28;
      for (let k = 0; k < n; k++) {
        const a0 = k / n * Math.PI * 2, a1 = (k + 1) / n * Math.PI * 2;
        const b0 = [Math.cos(a0), Math.sin(a0), 1], b1 = [Math.cos(a1), Math.sin(a1), 1];
        const base = g.p.length / 3;
        g.p.push(0, 0, 0, b0[0], b0[1], 1, b1[0], b1[1], 1);
        const n0 = V.norm([Math.cos(a0), Math.sin(a0), -1]), n1 = V.norm([Math.cos(a1), Math.sin(a1), -1]);
        const nm = V.norm(V.add(n0, n1));
        g.n.push(nm[0], nm[1], nm[2], n0[0], n0[1], n0[2], n1[0], n1[1], n1[2]);
        g.uv.push(0, 0, 0, 0, 0, 0); g.i.push(base, base + 1, base + 2);
      }
      const o = new Obj(g, null); upload(o); return o.mesh;
    })();
    const ptBuf = (function () {
      const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
      const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b);
      const stride = 9 * 4;
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride, 0);
      gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, stride, 12);
      gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 3, gl.FLOAT, false, stride, 24);
      gl.bindVertexArray(null); return { vao: vao, buf: b };
    })();
    let refl = null;
    function reflTarget(w, h) {
      if (refl && refl.w === w && refl.h === h) return refl;
      const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const d = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, d);
      gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, w, h);
      const f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, d);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      refl = { tex: t, fbo: f, w: w, h: h }; return refl;
    }

    // lights, particles, water
    function light(o, spot) {
      const L = { spot: spot, pos: o.pos || [0, 3, 0], dir: V.norm(o.dir || [0, -1, 0]), color: color(o.color, [1, 0.95, 0.85]),
                  intensity: o.intensity == null ? 8 : o.intensity, range: o.range || 30,
                  angle: o.angle || 0.5, inner: o.inner || (o.angle || 0.5) * 0.6, beam: o.beam || 0, glow: !!o.glow,
                  on: true, parent: o.parent || null, wpos: [0, 0, 0], wdir: [0, -1, 0] };
      E.lights.push(L); counts.lights++; if (L.beam) counts.beams++;
      return L;
    }
    E.spot = (o) => light(o || {}, true);
    E.point = (o) => light(o || {}, false);
    E.emitter = function (o) {
      o = o || {};
      const kind = o.kind === 'fire' ? 'fire' : o.kind === 'spark' ? 'spark' : 'smoke';
      const em = { kind: kind, pos: o.pos || [0, 0, 0], parent: o.parent || null, rate: o.rate == null ? 20 : o.rate,
                   size: o.size || (kind === 'fire' ? 0.9 : kind === 'spark' ? 0.12 : 1.2), life: o.life || (kind === 'smoke' ? 3 : kind === 'fire' ? 0.9 : 0.6),
                   rise: o.rise == null ? (kind === 'spark' ? 2 : 1.2) : o.rise, spread: o.spread == null ? 0.4 : o.spread,
                   color: color(o.color, kind === 'smoke' ? [0.5, 0.5, 0.52] : [1, 0.6, 0.2]), carry: 0, on: true,
                   light: null, wpos: [0, 0, 0],
                   burst: function (n) { for (let k = 0; k < n; k++) spawn(em); } };
      if (kind === 'fire' && o.light !== false) em.light = E.point({ pos: [0, 0.6, 0], color: [1, 0.5, 0.15], intensity: 6, range: 14, glow: false });
      E.emitters.push(em); counts.emitters[kind]++;
      return em;
    };
    const rnd = random(99);
    function spawn(em) {
      if (E.particles.length > 6000) return;
      const s = em.spread, up = em.kind === 'spark' ? 2 + rnd() * 3 : em.rise * (0.6 + rnd() * 0.8);
      E.particles.push({ kind: em.kind, p: [em.wpos[0] + (rnd() - 0.5) * s, em.wpos[1], em.wpos[2] + (rnd() - 0.5) * s],
                         v: [(rnd() - 0.5) * s * (em.kind === 'spark' ? 8 : 1), up, (rnd() - 0.5) * s * (em.kind === 'spark' ? 8 : 1)],
                         age: 0, life: em.life * (0.7 + rnd() * 0.6), size: em.size * (0.7 + rnd() * 0.6), seed: rnd(), col: em.color });
    }
    E.water = function (o) {
      o = o || {};
      const w = object(shape.plane(o.w || 20, o.d || 20, 0.1), material({ color: '#0a1420' }));
      w.pos = [o.x || 0, o.y == null ? 0.02 : o.y, o.z || 0]; w.kind = 'water';
      w.deep = color(o.color, [0.004, 0.012, 0.02]);
      E.waters.push(w); E.add(w); counts.waters++;
      return w;
    };

    // per frame
    function update(o, parentWorld) {
      o.world = M.mul(parentWorld, M.trs(o.pos, o.rot, o.scale));
      for (let k = 0; k < o.children.length; k++) update(o.children[k], o.world);
    }
    function collect(o, opaque, clear, waters) {
      if (!o.visible) return;
      if (o.geometry) {
        if (!o.mesh) upload(o);
        if (o.kind === 'water') waters.push(o);
        else if (o.material.opacity < 1) clear.push(o);
        else opaque.push(o);
      }
      for (let k = 0; k < o.children.length; k++) collect(o.children[k], opaque, clear, waters);
    }
    function step(dt) {
      E.t += dt;
      E.lights.forEach((L) => {
        if (L.parent) { L.wpos = M.point(L.parent.world, L.pos); L.wdir = M.dir(L.parent.world, L.dir); }
        else { L.wpos = L.pos.slice(); L.wdir = L.dir.slice(); }
      });
      E.emitters.forEach((em) => {
        em.wpos = em.parent ? M.point(em.parent.world, em.pos) : em.pos.slice();
        if (em.light) {
          em.light.pos = V.add(em.wpos, [0, 0.6, 0]); em.light.wpos = em.light.pos;
          em.light.intensity = em.on && em.rate > 0 ? 5 + 2.5 * Math.sin(E.t * 23) * Math.sin(E.t * 7.3) : 0;
        }
        if (!em.on) return;
        em.carry += em.rate * dt;
        while (em.carry >= 1) { em.carry -= 1; spawn(em); }
      });
      const keep = [];
      for (const q of E.particles) {
        q.age += dt;
        if (q.age >= q.life) continue;
        if (q.kind === 'spark') q.v[1] -= 9.8 * dt;
        else if (q.kind === 'smoke') { q.v[0] *= 0.98; q.v[2] *= 0.98; q.size += dt * 0.9; }
        else q.size *= 1 - dt * 0.6;
        q.p[0] += q.v[0] * dt; q.p[1] += q.v[1] * dt; q.p[2] += q.v[2] * dt;
        if (q.p[1] < 0.02 && q.kind === 'spark') { q.p[1] = 0.02; q.v[1] *= -0.3; }
        keep.push(q);
      }
      E.particles = keep;
      counts.particles = keep.length;
    }
    function setLights(prog, cam) {
      const active = E.lights.filter((L) => L.on && L.intensity > 0)
        .map((L) => ({ L: L, d: V.len(V.sub(L.wpos, cam.pos)) - L.range })).sort((a, b) => a.d - b.d).slice(0, MAXL);
      const pos = new Float32Array(MAXL * 4), col = new Float32Array(MAXL * 4), dir = new Float32Array(MAXL * 4);
      active.forEach((x, k) => {
        const L = x.L;
        pos.set([L.wpos[0], L.wpos[1], L.wpos[2], L.range], k * 4);
        col.set([L.color[0] * L.intensity, L.color[1] * L.intensity, L.color[2] * L.intensity, L.spot ? Math.cos(L.angle) : -2], k * 4);
        dir.set([L.wdir[0], L.wdir[1], L.wdir[2], Math.cos(L.inner)], k * 4);
      });
      gl.uniform1i(prog.u.uNL, active.length);
      if (prog.u.uLPos) { gl.uniform4fv(prog.u.uLPos, pos); gl.uniform4fv(prog.u.uLCol, col); gl.uniform4fv(prog.u.uLDir, dir); }
    }
    function drawPass(cam, vp, clip, w, h, lists, withWater) {
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.disable(gl.CULL_FACE);
      // sky
      gl.depthMask(false); gl.disable(gl.DEPTH_TEST);
      let P = progs.sky; gl.useProgram(P.p);
      gl.uniformMatrix4fv(P.u.uInvVP, false, M.invert(vp)); gl.uniform3fv(P.u.uCam, cam.pos);
      gl.uniform3fv(P.u.uTop, time.top); gl.uniform3fv(P.u.uHorizon, time.horizon);
      gl.uniform3fv(P.u.uSunDir, V.norm(time.sun)); gl.uniform3fv(P.u.uSunCol, time.sunCol);
      gl.uniform1f(P.u.uStars, time.stars); gl.uniform1f(P.u.uMoon, time.moon || 0.3);
      gl.bindVertexArray(sky); gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.enable(gl.DEPTH_TEST); gl.depthMask(true);
      // solid things
      P = progs.std; gl.useProgram(P.p);
      gl.uniformMatrix4fv(P.u.uViewProj, false, vp); gl.uniform3fv(P.u.uCam, cam.pos);
      gl.uniform3fv(P.u.uSunDir, V.norm(time.sun)); gl.uniform3fv(P.u.uSunCol, time.sunCol);
      gl.uniform3fv(P.u.uSkyCol, time.sky); gl.uniform3fv(P.u.uGroundCol, time.ground); gl.uniform3fv(P.u.uFogCol, time.fog);
      gl.uniform1f(P.u.uFog, E.fog); gl.uniform4fv(P.u.uClip, clip);
      gl.uniform1i(P.u.uMap, 0); gl.uniform1i(P.u.uEmap, 1);
      setLights(P, cam);
      const drawObj = (o) => {
        const m = o.material;
        gl.uniformMatrix4fv(P.u.uModel, false, o.world); gl.uniformMatrix3fv(P.u.uNormalMat, false, M.normal(o.world));
        gl.uniform3fv(P.u.uColor, m.color); gl.uniform3fv(P.u.uEmissive, m.emissive);
        gl.uniform1f(P.u.uRough, m.rough); gl.uniform1f(P.u.uMetal, m.metal); gl.uniform1f(P.u.uOpacity, m.opacity);
        gl.uniform1i(P.u.uUnlit, m.unlit ? 1 : 0);
        gl.uniform1i(P.u.uHasMap, m.map ? 1 : 0); gl.uniform1i(P.u.uHasEmap, m.emissiveMap ? 1 : 0);
        if (m.map) { gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex(m.map)); }
        if (m.emissiveMap) { gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, tex(m.emissiveMap)); }
        gl.bindVertexArray(o.mesh.vao); gl.drawElements(gl.TRIANGLES, o.mesh.count, gl.UNSIGNED_INT, 0);
      };
      lists.opaque.forEach(drawObj);
      // water
      if (withWater && lists.waters.length && refl) {
        const W = progs.water; gl.useProgram(W.p);
        gl.uniformMatrix4fv(W.u.uViewProj, false, vp); gl.uniformMatrix4fv(W.u.uReflVP, false, lists.reflVP);
        gl.uniform3fv(W.u.uCam, cam.pos); gl.uniform1f(W.u.uTime, E.t); gl.uniform1f(W.u.uFog, E.fog);
        gl.uniform3fv(W.u.uFogCol, time.fog);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, refl.tex); gl.uniform1i(W.u.uRefl, 0);
        lists.waters.forEach((o) => {
          gl.uniformMatrix4fv(W.u.uModel, false, o.world); gl.uniformMatrix3fv(W.u.uNormalMat, false, M.normal(o.world));
          gl.uniform3fv(W.u.uDeep, o.deep);
          gl.bindVertexArray(o.mesh.vao); gl.drawElements(gl.TRIANGLES, o.mesh.count, gl.UNSIGNED_INT, 0);
        });
        gl.useProgram(P.p);
      }
      // see-through things, far to near
      if (lists.clear.length) {
        gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
        lists.clear.map((o) => ({ o: o, d: V.len(V.sub([o.world[12], o.world[13], o.world[14]], cam.pos)) }))
          .sort((a, b) => b.d - a.d).forEach((x) => drawObj(x.o));
        gl.depthMask(true); gl.disable(gl.BLEND);
      }
      // beams of light through the air: the nearest BEAM_BUDGET only, fading with distance, and blended so that
      // many of them add up to a glow rather than to a white screen (a night city had 218, all at once)
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_COLOR); gl.depthMask(false);
      const B = progs.beam; gl.useProgram(B.p);
      gl.uniformMatrix4fv(B.u.uViewProj, false, vp); gl.uniform3fv(B.u.uCam, cam.pos); gl.uniform4fv(B.u.uClip, clip);
      gl.bindVertexArray(cone.vao);
      E.lights.filter((L) => L.spot && L.beam && L.on && L.intensity > 0)
        .map((L) => ({ L: L, d: V.len(V.sub(L.wpos, cam.pos)) }))
        .sort((a, b) => a.d - b.d).slice(0, BEAM_BUDGET).forEach(({ L, d }) => {
        const far = Math.min(1, 70 / Math.max(d, 1));
        const z = L.wdir; let x = V.cross([0, 1, 0], z); if (V.len(x) < 1e-4) x = [1, 0, 0]; x = V.norm(x);
        const y = V.cross(z, x), len = L.range * 0.8, r = Math.tan(L.angle) * len;
        const m = new Float32Array([x[0] * r, x[1] * r, x[2] * r, 0, y[0] * r, y[1] * r, y[2] * r, 0,
                                    z[0] * len, z[1] * len, z[2] * len, 0, L.wpos[0], L.wpos[1], L.wpos[2], 1]);
        gl.uniformMatrix4fv(B.u.uModel, false, m);
        gl.uniform3fv(B.u.uCol, L.color); gl.uniform1f(B.u.uStrength, L.beam * Math.min(1.5, L.intensity / 8) * far);
        gl.drawElements(gl.TRIANGLES, cone.count, gl.UNSIGNED_INT, 0);
      });
      // particles and glows
      const T = progs.pts; gl.useProgram(T.p);
      gl.uniformMatrix4fv(T.u.uViewProj, false, vp);
      gl.uniform1f(T.u.uScale, h / (2 * Math.tan(cam.fov * Math.PI / 360)));
      gl.uniform1f(T.u.uLight, 0.25 + V.len(time.sky) * 1.6);
      gl.bindVertexArray(ptBuf.vao); gl.bindBuffer(gl.ARRAY_BUFFER, ptBuf.buf);
      const drawPts = (items, kind, blend) => {
        if (!items.length) return;
        const data = new Float32Array(items.length * 9);
        items.forEach((q, k) => data.set([q.p[0], q.p[1], q.p[2], q.size, q.age / q.life, q.seed, q.col[0], q.col[1], q.col[2]], k * 9));
        gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
        gl.blendFunc(blend[0], blend[1]); gl.uniform1i(T.u.uKind, kind);
        gl.drawArrays(gl.POINTS, 0, items.length);
      };
      const smoke = E.particles.filter((q) => q.kind === 'smoke')
        .map((q) => ({ q: q, d: V.len(V.sub(q.p, cam.pos)) })).sort((a, b) => b.d - a.d).map((x) => x.q);
      drawPts(smoke, 0, [gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA]);
      drawPts(E.particles.filter((q) => q.kind === 'fire'), 1, [gl.ONE, gl.ONE]);
      drawPts(E.particles.filter((q) => q.kind === 'spark'), 2, [gl.ONE, gl.ONE]);
      const glows = E.lights.filter((L) => L.glow && L.on && L.intensity > 0).map((L) => ({
        p: L.wpos, size: 0.35 + Math.min(L.intensity, 20) * 0.025, age: 0, life: 1, seed: 0, col: V.scale(L.color, 0.8) }));
      drawPts(glows, 3, [gl.ONE, gl.ONE]);
      gl.depthMask(true); gl.disable(gl.BLEND);
    }
    function render() {
      const dpr = Math.min(root.devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.floor((canvas.clientWidth || canvas.width) * dpr));
      const h = Math.max(1, Math.floor((canvas.clientHeight || canvas.height) * dpr));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      const cam = E.camera;
      update(E.root, M.ident());
      step(0);
      const lists = { opaque: [], clear: [], waters: [], reflVP: null };
      collect(E.root, lists.opaque, lists.clear, lists.waters);
      counts.objects = lists.opaque.length + lists.clear.length + lists.waters.length;
      const proj = M.persp(cam.fov * Math.PI / 180, w / h, cam.near || 0.1, cam.far || 2000);
      if (lists.waters.length) {                            // the reflection: the scene seen from below the water
        const y = lists.waters[0].world[13];
        const eye = [cam.pos[0], 2 * y - cam.pos[1], cam.pos[2]], at = [cam.target[0], 2 * y - cam.target[1], cam.target[2]];
        const rvp = M.mul(proj, M.lookAt(eye, at, [0, 1, 0]));
        lists.reflVP = rvp;
        const t = reflTarget(Math.max(1, w >> 1), Math.max(1, h >> 1));
        gl.bindFramebuffer(gl.FRAMEBUFFER, t.fbo);
        drawPass({ pos: eye, target: at, fov: cam.fov }, rvp, [0, 1, 0, -y + 0.01], t.w, t.h,
                 { opaque: lists.opaque, clear: lists.clear, waters: [] }, false);
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      }
      const vp = M.mul(proj, M.lookAt(cam.pos, cam.target, [0, 1, 0]));
      drawPass(cam, vp, [0, 0, 0, 1], w, h, lists, true);
      E.frames++; counts.frames++;
      carObjs.forEach(function (c) { if (!c._home) c._home = c.pos.slice(); });   // where each car was when first drawn
    }
    E.render = render;
    E.step = function (dt) { update(E.root, M.ident()); step(dt); };
    let last = 0;
    function frame(now) {
      try {
        const dt = Math.min(0.05, last ? (now - last) / 1000 : 1 / 60);
        last = now;
        E.callbacks.forEach((fn) => fn(dt, E.t));
        update(E.root, M.ident());
        step(dt);
        render();
      } catch (err) {
        E.error = (err && err.message) || String(err);
        if (root.console) root.console.error(err);
        return;                                               // stopped: the error is shown, not hidden
      }
      root.requestAnimationFrame(frame);
    }
    root.requestAnimationFrame(frame);
    engines.push(E);
    return E;
  }
  const engines = [];
  const carObjs = [];

  function chase(E, obj, o) {
    o = o || {};
    const dist = o.dist || 7, height = o.height || 2.6, lag = o.lag == null ? 0.12 : o.lag;
    const yaw = obj.rot[1], p = obj.pos;
    const want = [p[0] - Math.sin(yaw) * dist, p[1] + height, p[2] - Math.cos(yaw) * dist];
    const c = E.camera;
    c.pos = V.lerp(c.pos, want, Math.min(1, 1 - Math.pow(lag, 1 / 6)));
    c.target = [p[0] + Math.sin(yaw) * 3, p[1] + 1, p[2] + Math.cos(yaw) * 3];
  }

  // -- ready-made things ------------------------------------------------------------------------------------------------
  const build = {
    ground(E, o) {
      o = o || {};
      const grass = texture(function (ctx, w, h) {
        const r = random(3);
        ctx.fillStyle = o.color || '#2c4a22'; ctx.fillRect(0, 0, w, h);
        for (let k = 0; k < 3000; k++) {
          ctx.fillStyle = 'rgba(' + (20 + r() * 40 | 0) + ',' + (50 + r() * 50 | 0) + ',' + (15 + r() * 25 | 0) + ',0.6)';
          ctx.fillRect(r() * w, r() * h, 2, 2);
        }
      }, 256, 256);
      const g = object(shape.plane(o.size || 2000, o.size || 2000, 0.25), material({ color: '#ffffff', rough: 0.95, map: grass }));
      g.pos = [0, -0.02, 0];
      E.add(g); return g;
    },
    car(E, o) {
      o = o || {};
      const car = group(); car.kind = 'car';
      const paint = material({ color: o.color || '#1d5fd6', rough: 0.25, metal: 0.6 });
      const glass = material({ color: '#0c1118', rough: 0.05, metal: 0.2, opacity: 0.85 });
      const dark = material({ color: '#111', rough: 0.9 });
      const chrome = material({ color: '#cfd3d8', rough: 0.15, metal: 1 });
      const sport = o.style !== 'sedan';
      // side outline of the body (Z forward, Y up), extruded across the width: a low sports car, or a saloon
      const outline = sport
        ? [[-2.25, 0.26], [2.2, 0.26], [2.34, 0.4], [2.28, 0.56], [1.25, 0.7], [-1.25, 0.8], [-2.12, 0.8], [-2.3, 0.5]]
        : [[-2.2, 0.28], [2.15, 0.28], [2.28, 0.5], [2.2, 0.7], [1.0, 0.86], [-1.75, 0.9], [-2.22, 0.82], [-2.3, 0.55]];
      const width = sport ? 1.9 : 1.82;
      const body = object(shape.extrude(outline, width), paint);
      body.rot = [0, -Math.PI / 2, 0];                      // outline X becomes forward Z
      car.add(body);
      const cabinLine = sport ? [[-1.3, 0.78], [0.95, 0.7], [0.1, 1.13], [-0.85, 1.15], [-1.65, 0.82]]
                              : [[-1.6, 0.88], [0.95, 0.86], [0.25, 1.33], [-1.05, 1.35], [-1.7, 0.9]];
      const cabin = object(shape.extrude(cabinLine, width - 0.22), glass);
      cabin.rot = [0, -Math.PI / 2, 0]; car.add(cabin);
      const roof = object(shape.box(width - 0.36, 0.05, sport ? 0.9 : 1.25), paint); roof.pos = [0, sport ? 1.15 : 1.36, sport ? -0.38 : -0.4]; car.add(roof);
      [-1, 1].forEach((side) => {                          // door mirrors
        const mirror = object(shape.box(0.22, 0.12, 0.1), paint); mirror.pos = [side * (width / 2 + 0.06), sport ? 0.86 : 0.95, 0.75]; car.add(mirror);
      });
      const sill = object(shape.box(width + 0.04, 0.1, 3.4), dark); sill.pos = [0, 0.3, -0.02]; car.add(sill);
      const grille = object(shape.box(1.0, 0.16, 0.04), dark); grille.pos = [0, 0.42, 2.3]; car.add(grille);
      const bumper = object(shape.box(width + 0.02, 0.12, 0.12), sport ? dark : chrome); bumper.pos = [0, 0.3, 2.24]; car.add(bumper);
      if (sport) {
        const carbon = material({ color: '#15171a', rough: 0.35, metal: 0.3 });
        [-0.62, 0.62].forEach((x) => { const post = object(shape.box(0.07, 0.28, 0.16), carbon); post.pos = [x, 0.93, -1.98]; car.add(post); });
        const wing = object(shape.box(width - 0.1, 0.05, 0.38), carbon); wing.pos = [0, 1.08, -2.02]; car.add(wing);
        [-1, 1].forEach((side) => { const plate = object(shape.box(0.04, 0.18, 0.42), carbon); plate.pos = [side * (width / 2 - 0.07), 1.06, -2.02]; car.add(plate); });
        const diffuser = object(shape.box(width - 0.3, 0.1, 0.25), carbon); diffuser.pos = [0, 0.26, -2.2]; car.add(diffuser);
        [-0.45, 0.45].forEach((x) => { const pipe = object(shape.cylinder(0.06, 0.2, 10), chrome); pipe.rot = [Math.PI / 2, 0, 0]; pipe.pos = [x, 0.3, -2.3]; car.add(pipe); });
        const stripe = object(shape.box(0.32, 0.01, 2.3), material({ color: o.stripe || '#f2f2f2', rough: 0.3 })); stripe.pos = [0, 0.705, 1.15]; stripe.rot = [-0.1, 0, 0]; car.add(stripe);
      }
      const plateTex = texture(function (ctx, tw, th) {          // the number plate
        ctx.fillStyle = '#f4f1e0'; ctx.fillRect(0, 0, tw, th); ctx.strokeStyle = '#222'; ctx.lineWidth = 4; ctx.strokeRect(2, 2, tw - 4, th - 4);
        ctx.fillStyle = '#111'; ctx.font = 'bold ' + (th * 0.62 | 0) + 'px sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(String(o.plate || 'OR 10N').slice(0, 8), tw / 2, th / 2 + 2);
      }, 256, 56);
      const plate = object(shape.box(0.52, 0.12, 0.02), material({ color: '#fff', rough: 0.5, map: plateTex, emissive: '#555', glow: 0.4 }));
      plate.pos = [0, 0.45, -2.31]; car.add(plate);
      const headMat = material({ color: '#fff', emissive: '#fff4d6', glow: 4 });
      const tailMat = material({ color: '#400', emissive: '#ff2010', glow: 3 });
      car.lights = [];
      [-0.68, 0.68].forEach((x) => {
        const h = object(shape.box(0.42, sport ? 0.08 : 0.12, 0.06), headMat); h.pos = [x, sport ? 0.54 : 0.62, sport ? 2.27 : 2.22]; car.add(h);
        const t = object(shape.box(0.46, 0.08, 0.05), tailMat); t.pos = [x, sport ? 0.68 : 0.72, -2.27]; car.add(t);
        car.lights.push(E.spot({ parent: car, pos: [x, sport ? 0.54 : 0.62, 2.38], dir: [0, -0.08, 1], color: [1, 0.95, 0.82],
                                 intensity: 26, range: 45, angle: 0.36, beam: 0.16, glow: true }));
        car.lights.push(E.point({ parent: car, pos: [x, 0.72, -2.4], color: [1, 0.1, 0.05], intensity: 1.2, range: 5, glow: true }));
      });
      car.wheels = [];
      [[-0.86, 1.35, true], [0.86, 1.35, true], [-0.86, -1.4, false], [0.86, -1.4, false]].forEach(([x, z, front]) => {
        const hub = group(); hub.pos = [x, 0.34, z]; car.add(hub);
        const spin = group(); hub.add(spin);
        const tyre = object(shape.cylinder(0.34, 0.26, 22), dark); tyre.rot = [0, 0, Math.PI / 2]; spin.add(tyre);
        const rim = object(shape.cylinder(0.22, 0.27, 10), chrome); rim.rot = [0, 0, Math.PI / 2]; spin.add(rim);
        [0, Math.PI / 3, -Math.PI / 3].forEach((a) => { const spoke = object(shape.box(0.29, 0.05, 0.4), dark); spoke.rot = [a, 0, 0]; spin.add(spoke); });   // spokes: the wheel is seen turning
        const wheel = { hub: hub, front: front, spinObj: spin, get spin() { return spin.rot[0]; },
                        set spin(a) { spin.rot[0] = a; }, get steer() { return hub.rot[1]; }, set steer(a) { if (front) hub.rot[1] = a; } };
        car.wheels.push(wheel);
      });
      const shadow = object(shape.plane(2.2, 4.8), material({ color: '#000', opacity: 0.55, unlit: true }));
      shadow.pos = [0, 0.03, 0]; car.add(shadow);
      counts.cars++; carObjs.push(car);
      E.add(car); return car;
    },
    building(E, o) {
      o = o || {};
      const w = o.w || 12, d = o.d || 12, h = o.h || 20, rand = random(o.seed || 5);
      const cols = Math.max(2, Math.round(w / 2.6)), rows = Math.max(2, Math.round(h / 3.2));
      let lit = 0;
      const windows = texture(function (ctx, tw, th) {
        ctx.fillStyle = '#000'; ctx.fillRect(0, 0, tw, th);
        const cw = tw / cols, ch = th / rows;
        for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
          if (rand() < (o.lit == null ? 0.45 : o.lit)) {
            const warm = rand();
            ctx.fillStyle = warm < 0.7 ? 'rgb(255,' + (190 + rand() * 40 | 0) + ',' + (110 + rand() * 50 | 0) + ')' : 'rgb(170,200,255)';
            ctx.fillRect(c * cw + cw * 0.2, r * ch + ch * 0.25, cw * 0.6, ch * 0.5); lit++;
          }
        }
      }, cols * 16, rows * 16);
      const facade = texture(function (ctx, tw, th) {
        ctx.fillStyle = o.color || '#3a3d44'; ctx.fillRect(0, 0, tw, th);
        const cw = tw / cols, ch = th / rows;
        ctx.fillStyle = '#15181d';
        for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) ctx.fillRect(c * cw + cw * 0.2, r * ch + ch * 0.25, cw * 0.6, ch * 0.5);
      }, cols * 16, rows * 16);
      const b = object(shape.box(w, h, d), material({ color: '#ffffff', rough: 0.8, map: facade, emissiveMap: windows, emissive: '#ffffff', glow: 2.2 }));
      b.pos = [o.x || 0, h / 2, o.z || 0]; b.rot = [0, o.yaw || 0, 0]; b.kind = 'building';
      counts.litWindows += lit * 4; counts.buildings++;
      E.add(b); return b;
    },
    lamp(E, o) {
      o = o || {};
      const h = o.h || 7, lamp = group(); lamp.pos = [o.x || 0, 0, o.z || 0]; lamp.rot = [0, o.yaw || 0, 0];
      const metal = material({ color: '#2a2d31', rough: 0.5, metal: 0.7 });
      const pole = object(shape.cylinder(0.09, h, 10), metal); pole.pos = [0, h / 2, 0]; lamp.add(pole);
      const arm = object(shape.box(0.1, 0.1, 1.6), metal); arm.pos = [0, h, 0.8]; lamp.add(arm);
      const head = object(shape.box(0.5, 0.12, 0.3), material({ color: '#fff', emissive: '#ffd9a0', glow: 5 })); head.pos = [0, h - 0.08, 1.55]; lamp.add(head);
      E.add(lamp);
      lamp.light = E.spot({ parent: lamp, pos: [0, h - 0.2, 1.55], dir: [0, -1, 0.05], color: [1, 0.78, 0.5], intensity: 14,
                            range: h * 2.4, angle: 0.75, beam: 0.14, glow: true });
      return lamp;
    },
    road(E, points, o) {
      o = o || {};
      const width = o.width || 12, closed = o.closed !== false, n = points.length;
      const P = (k) => { const q = points[closed ? (k + n) % n : Math.max(0, Math.min(n - 1, k))]; return [q[0], 0, q[1]]; };
      const samples = [];
      const per = 12;
      for (let k = 0; k < (closed ? n : n - 1); k++) {
        const p0 = P(k - 1), p1 = P(k), p2 = P(k + 1), p3 = P(k + 2);
        for (let j = 0; j < per; j++) {
          const t = j / per, t2 = t * t, t3 = t2 * t;
          samples.push([0, 2].map((c) => 0.5 * (2 * p1[c] + (-p0[c] + p2[c]) * t + (2 * p0[c] - 5 * p1[c] + 4 * p2[c] - p3[c]) * t2
                                                  + (-p0[c] + 3 * p1[c] - 3 * p2[c] + p3[c]) * t3)));
        }
      }
      if (!closed) { const q = P(n - 1); samples.push([q[0], q[2]]); }
      const pts = samples.map((q) => [q[0], 0, q[1]]), count = pts.length;
      const dist = [0];
      for (let k = 1; k < count; k++) dist.push(dist[k - 1] + V.len(V.sub(pts[k], pts[k - 1])));
      const length = dist[count - 1] + (closed ? V.len(V.sub(pts[0], pts[count - 1])) : 0);
      const dirAt = (k) => V.norm(V.sub(pts[closed ? (k + 1) % count : Math.min(count - 1, k + 1)], pts[closed ? (k - 1 + count) % count : Math.max(0, k - 1)]));
      const asphalt = texture(function (ctx, w, h) {
        const r = random(11);
        ctx.fillStyle = '#26282b'; ctx.fillRect(0, 0, w, h);
        for (let k = 0; k < 9000; k++) { const v = 25 + r() * 35 | 0; ctx.fillStyle = 'rgba(' + v + ',' + v + ',' + (v + 3) + ',0.7)'; ctx.fillRect(r() * w, r() * h, 1.5, 1.5); }
        ctx.fillStyle = '#d8d8d0'; ctx.fillRect(w * 0.03, 0, w * 0.015, h); ctx.fillRect(w * 0.955, 0, w * 0.015, h);
        ctx.fillStyle = '#e0c060'; for (let y = 0; y < h; y += h / 4) ctx.fillRect(w * 0.494, y, w * 0.012, h / 8);
      }, 256, 512);
      const g = geo(), half = width / 2, kerb = o.kerbs === false ? 0 : 1.2, k2 = geo();
      const stripes = texture(function (ctx, w, h) { for (let y = 0; y < 8; y++) { ctx.fillStyle = y % 2 ? '#e8e8e8' : '#c0302a'; ctx.fillRect(0, y * h / 8, w, h / 8); } }, 16, 128);
      for (let k = 0; k <= count - (closed ? 0 : 1); k++) {
        const i = k % count, p = pts[i], d = dirAt(i), right = [d[2], 0, -d[0]], v = (k === count ? length : dist[i]) / 24;
        const L = V.add(p, V.scale(right, -half)), R = V.add(p, V.scale(right, half));
        g.p.push(L[0], 0.01, L[2], R[0], 0.01, R[2]); g.n.push(0, 1, 0, 0, 1, 0); g.uv.push(0, v, 1, v);
        if (kerb) {
          const L2 = V.add(p, V.scale(right, -half - kerb)), R2 = V.add(p, V.scale(right, half + kerb));
          k2.p.push(L2[0], 0.04, L2[2], L[0], 0.04, L[2], R[0], 0.04, R[2], R2[0], 0.04, R2[2]);
          k2.n.push(0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0); k2.uv.push(0, v * 3, 1, v * 3, 0, v * 3, 1, v * 3);
        }
        if (k > 0) {
          const a = (k - 1) * 2; g.i.push(a, a + 2, a + 1, a + 1, a + 2, a + 3);
          if (kerb) { const b = (k - 1) * 4; k2.i.push(b, b + 4, b + 1, b + 1, b + 4, b + 5, b + 2, b + 6, b + 3, b + 3, b + 6, b + 7); }
        }
      }
      const mesh = object(g, material({ color: '#ffffff', rough: o.wet ? 0.25 : 0.85, metal: o.wet ? 0.1 : 0, map: asphalt }));
      E.add(mesh);
      if (kerb) E.add(object(k2, material({ color: '#ffffff', rough: 0.6, map: stripes })));
      counts.roads++;
      return {
        mesh: mesh, length: length, width: width, points: pts,
        at(s) {
          s = closed ? ((s % length) + length) % length : Math.max(0, Math.min(length, s));
          let k = 0; while (k < count - 1 && dist[k + 1] < s) k++;
          const a = pts[k], b = pts[(k + 1) % count], seg = (k + 1 < count ? dist[k + 1] : length) - dist[k] || 1;
          const pos = V.lerp(a, b, (s - dist[k]) / seg), dir = V.norm(V.sub(b, a));
          return { pos: pos, dir: dir, right: [-dir[2], 0, dir[0]], yaw: Math.atan2(dir[0], dir[2]) };   // right as the driver sees it
        },
        nearest(p) {
          let best = 0, bd = Infinity;
          for (let k = 0; k < count; k++) { const dd = (pts[k][0] - p[0]) ** 2 + (pts[k][2] - p[2]) ** 2; if (dd < bd) { bd = dd; best = k; } }
          const d = dirAt(best), right = [-d[2], 0, d[0]], off = V.dot(V.sub([p[0], 0, p[2]], pts[best]), right);
          return { s: dist[best], offset: off, pos: pts[best], onRoad: Math.abs(off) <= half };
        },
      };
    },
    rock(E, o) {
      o = o || {};
      const r = object(shape.rock(o.size || 1, o.seed || 1), material({ color: o.color || '#9a948a', rough: 0.9 }));
      r.pos = [o.x || 0, (o.size || 1) * 0.22, o.z || 0]; r.rot = [0, o.yaw || 0, 0]; r.kind = 'rock';
      E.add(r); return r;
    },
    /** A closed race circuit that never crosses itself: points around a centre at varying distances, smoothed. */
    circuit(E, o) {
      o = o || {};
      const rand = random(o.seed || 7), size = o.size || 220, n = o.corners || 11, pts = [];
      for (let k = 0; k < n; k++) {
        const a = (k / n) * Math.PI * 2 + (rand() - 0.5) * (Math.PI / n) * 0.8;
        const r = size * (0.55 + rand() * 0.45) * (k % 2 ? 1 : 0.92);
        pts.push([Math.cos(a) * r * 1.25, Math.sin(a) * r]);
      }
      const track = build.road(E, pts, { width: o.width || 13, wet: o.wet, kerbs: o.kerbs, closed: true });
      // the start/finish line: a chequered strip across the road at s = 0, and a gantry over it
      const s0 = track.at(0), yaw = s0.yaw, w = track.width;
      const cheq = texture(function (ctx, tw, th) { for (let y = 0; y < 2; y++) for (let x = 0; x < 16; x++) { ctx.fillStyle = (x + y) % 2 ? '#111' : '#eee'; ctx.fillRect(x * tw / 16, y * th / 2, tw / 16, th / 2); } }, 128, 16);
      const line = object(shape.plane(w, 1.6), material({ color: '#fff', rough: 0.7, map: cheq }));
      line.pos = [s0.pos[0], 0.03, s0.pos[2]]; line.rot = [0, yaw, 0]; E.add(line);
      const gantry = group(); gantry.pos = [s0.pos[0], 0, s0.pos[2]]; gantry.rot = [0, yaw, 0];
      const steel = material({ color: '#30343a', rough: 0.45, metal: 0.8 });
      [-1, 1].forEach(function (side) { const post = object(shape.box(0.5, 7, 0.5), steel); post.pos = [side * (w / 2 + 1.5), 3.5, 0]; gantry.add(post); });
      const beam = object(shape.box(w + 3.5, 0.9, 0.6), steel); beam.pos = [0, 7, 0]; gantry.add(beam);
      const lights = [];
      for (let k = 0; k < 5; k++) {
        const bulb = object(shape.sphere(0.28), material({ color: '#300', emissive: '#ff2010', glow: 0 }));
        bulb.pos = [(k - 2) * 0.9, 6.7, -0.4]; gantry.add(bulb); lights.push(bulb);
      }
      E.add(gantry);
      track.startLights = {
        /** n red lights on (0..5); go() turns them all off -- the start */
        set: function (n) { lights.forEach(function (b, k) { b.material.emissive = k < n ? [6, 0.9, 0.4] : [0, 0, 0]; b.material.color = k < n ? [1, 0.2, 0.1] : [0.2, 0, 0]; }); },
        go: function () { this.set(0); },
      };
      /** grid slot i: where the i-th car starts (two by two, behind the line) */
      track.grid = function (i) {
        const g = track.at(track.length - 8 - i * 7), side = i % 2 ? 1 : -1;
        return { x: g.pos[0] + g.right[0] * side * 2.6, z: g.pos[2] + g.right[2] * side * 2.6, yaw: g.yaw };
      };
      return track;
    },
    /** A night city around a track: buildings with lit windows, street lamps, rocks, puddles, fires with smoke, a lake. */
    city(E, track, o) {
      o = o || {};
      const rand = random(o.seed || 3), half = track.width / 2, out = { buildings: [], lamps: [], rocks: [], puddles: [], fires: [], lake: null };
      const clear = function (x, z, room) { return Math.abs(track.nearest([x, 0, z]).offset) > half + room; };
      const spacing = o.spacing || 26;
      for (let s = 0; s < track.length; s += spacing * (0.8 + rand() * 0.5)) {
        const a = track.at(s);
        [-1, 1].forEach(function (side) {
          if (rand() < (o.gaps == null ? 0.2 : o.gaps)) return;
          const w = 9 + rand() * 12, d = 9 + rand() * 10, h = 10 + rand() * (o.tall || 40), off = half + 7 + d / 2 + rand() * 6;
          const x = a.pos[0] + a.right[0] * off * side, z = a.pos[2] + a.right[2] * off * side;
          if (!clear(x, z, 5 + Math.max(w, d) / 2)) return;
          const colors = ['#3a3d44', '#4a4540', '#2f3a44', '#45403a', '#383838', '#4b4f57'];
          out.buildings.push(build.building(E, { x: x, z: z, w: w, d: d, h: h, yaw: a.yaw, seed: (rand() * 1e6) | 0,
                                                 color: colors[(rand() * colors.length) | 0], lit: 0.3 + rand() * 0.35 }));
        });
      }
      for (let s = 10, k = 0; s < track.length; s += o.lampEvery || 38, k++) {
        const a = track.at(s), side = k % 2 ? 1 : -1, off = half + 2.2;
        const x = a.pos[0] + a.right[0] * off * side, z = a.pos[2] + a.right[2] * off * side;
        out.lamps.push(build.lamp(E, { x: x, z: z, yaw: Math.atan2(-a.right[0] * side, -a.right[2] * side) }));
      }
      for (let k = 0; k < (o.rocks == null ? 10 : o.rocks); k++) {
        const a = track.at(rand() * track.length), onRoad = k % 3 === 0, side = rand() < 0.5 ? -1 : 1;
        const off = onRoad ? half - 1.5 - rand() * 2 : half + 2 + rand() * 4;
        out.rocks.push(build.rock(E, { x: a.pos[0] + a.right[0] * off * side, z: a.pos[2] + a.right[2] * off * side,
                                       size: onRoad ? 0.35 + rand() * 0.3 : 0.6 + rand() * 1.1, seed: k + 1 }));
      }
      for (let k = 0; k < (o.puddles == null ? 6 : o.puddles); k++) {
        const a = track.at((k + rand() * 0.6) / (o.puddles || 6) * track.length), off = (rand() - 0.5) * (track.width - 4);
        out.puddles.push(E.water({ x: a.pos[0] + a.right[0] * off, z: a.pos[2] + a.right[2] * off, w: 2.5 + rand() * 3, d: 3 + rand() * 4, y: 0.025 }));
      }
      for (let k = 0; k < (o.fires == null ? 3 : o.fires); k++) {
        const a = track.at((k + 0.5) / (o.fires || 3) * track.length + 20), side = k % 2 ? 1 : -1, off = half + 3.5;
        const x = a.pos[0] + a.right[0] * off * side, z = a.pos[2] + a.right[2] * off * side;
        const barrel = object(shape.cylinder(0.4, 1, 14), material({ color: '#5a2e1a', rough: 0.7, metal: 0.4 }));
        barrel.pos = [x, 0.5, z]; E.add(barrel);
        out.fires.push({ barrel: barrel, fire: E.emitter({ kind: 'fire', pos: [x, 1.05, z], rate: 45, light: true }),
                         smoke: E.emitter({ kind: 'smoke', pos: [x, 1.8, z], rate: 10 }) });
      }
      if (o.lake !== false) {                                    // a harbour beside the circuit, reflecting the city
        let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
        track.points.forEach(function (q) { minX = Math.min(minX, q[0]); maxX = Math.max(maxX, q[0]); minZ = Math.min(minZ, q[2]); maxZ = Math.max(maxZ, q[2]); });
        const wz = maxZ - minZ;
        out.lake = E.water({ x: (minX + maxX) / 2, z: maxZ + 40 + wz * 0.25, w: (maxX - minX) * 1.4, d: wz * 0.5 + 60, y: -0.15 });
      }
      return out;
    },
  };

  /** A minimap on a 2D canvas: the track's outline and a dot for each car ({ x, z, color }), north up. */
  function minimap(canvas, track, cars, o) {
    o = o || {};
    if (!canvas || typeof canvas.getContext !== 'function') {     // none given (or not a canvas): one in the corner
      if (!track._mapCanvas) {
        track._mapCanvas = root.document.createElement('canvas');
        track._mapCanvas.width = 180; track._mapCanvas.height = 140;
        track._mapCanvas.style.cssText = 'position:fixed;right:12px;bottom:12px;pointer-events:none;z-index:5';
        root.document.body.appendChild(track._mapCanvas);
      }
      canvas = track._mapCanvas;
    }
    const ctx = canvas.getContext('2d'), W = canvas.width, H = canvas.height;
    if (!track._box) {
      let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
      track.points.forEach(function (q) { minX = Math.min(minX, q[0]); maxX = Math.max(maxX, q[0]); minZ = Math.min(minZ, q[2]); maxZ = Math.max(maxZ, q[2]); });
      track._box = { minX: minX, maxX: maxX, minZ: minZ, maxZ: maxZ };
    }
    const b = track._box, pad = 8, k = Math.min((W - pad * 2) / (b.maxX - b.minX || 1), (H - pad * 2) / (b.maxZ - b.minZ || 1));
    const X = function (x) { return W - pad - (x - b.minX) * k; }, Y = function (z) { return H - pad - (z - b.minZ) * k; };
    ctx.clearRect(0, 0, W, H);
    ctx.lineWidth = Math.max(3, track.width * k); ctx.lineJoin = 'round'; ctx.strokeStyle = o.road || 'rgba(220,230,255,0.55)';
    ctx.beginPath(); track.points.forEach(function (q, i) { if (i) ctx.lineTo(X(q[0]), Y(q[2])); else ctx.moveTo(X(q[0]), Y(q[2])); });
    ctx.closePath(); ctx.stroke();
    (cars || []).forEach(function (c) { ctx.fillStyle = c.color || '#ff4040'; ctx.beginPath(); ctx.arc(X(c.x), Y(c.z), c.size || 4, 0, Math.PI * 2); ctx.fill(); });
  }

  function inventory() {
    return JSON.parse(JSON.stringify(Object.assign({}, counts, {
      error: engines.map((e) => e.error).filter(Boolean)[0] || '',
      particlesByKind: engines.reduce((o, e) => { e.particles.forEach((q) => { o[q.kind] = (o[q.kind] || 0) + 1; }); return o; }, {}),
      // how far the player's car (the one the camera is nearest) has gone since it was first drawn; -1 with no car
      playerTravel: (function () {
        const cam = engines[0] && engines[0].camera;
        if (!cam || !carObjs.length) return -1;
        let best = null, bd = Infinity;
        carObjs.forEach(function (c) { const d = V.len(V.sub(c.pos, cam.pos)); if (d < bd) { bd = d; best = c; } });
        return best._home ? Math.round(V.len(V.sub(best.pos, best._home)) * 10) / 10 : 0;
      })(),
    })));
  }

  const Scene3D = { create: create, object: object, group: group, material: material, texture: texture, shape: shape,
                    build: build, chase: chase, minimap: minimap, inventory: inventory, V: V, M: M, random: random, version: 1 };
  root.Scene3D = Scene3D;
  if (typeof module !== 'undefined' && module.exports) module.exports = Scene3D;
})(typeof window !== 'undefined' ? window : globalThis);
