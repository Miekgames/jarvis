/* ORION vehicle kit -- realistic car physics for driving and racing games, with no libraries.
 *
 * <script src="lib/vehicle.js"></script>, then:
 *   const car = Vehicle.create({ x: 0, z: 0, yaw: 0 })      // yaw 0 faces +Z (the same as the 3D kit)
 *   car.update(dt, { throttle: 0..1, brake: 0..1, steer: -1 (left) .. 1 (right), handbrake: false }, grip)
 *        grip: how much the surface holds, 1 = dry tarmac, 0.75 wet, 0.55 grass, 0.35 ice -- per call
 *   car.x, car.z, car.yaw          where it is and which way it faces (metres, radians)
 *   car.speed (m/s, + forwards), car.kmh, car.rpm, car.gear (-1 reverse, 1..6), car.steerAngle (radians, in
 *   the same sense as yaw: set the front wheels' yaw to it)
 *   car.slip (0..1: how much the tyres are sliding -- use it for tyre smoke and squeal), car.wheelTurn (radians,
 *   for spinning the wheels), car.pitch and car.roll (body lean from braking, accelerating and cornering)
 *   car.hit(nx, nz, energyLoss)    bounce off a wall whose normal is (nx, nz)
 *
 * Racing (track = Scene3D.build.road(...)):
 *   const ai = Vehicle.driver(car, track, { skill: 0.85, lane: -2 })   // a rival: car.update(dt, ai.controls(), grip)
 *   const race = Vehicle.race(track, [{ car: player, name: 'You' }, { car: rival, name: 'Rossi' }], { laps: 3 })
 *   race.start(); race.update(dt) every frame -> race.time, race.finished, race.standings() (leader first),
 *   race.entry(player) -> { lap, position, lapTimes, best, done, finishTime }
 *   Vehicle.collide([player, rival, ...])   cars bump off each other instead of driving through
 *
 * What makes it realistic: a tyre model (lateral force rises with slip angle, then falls off past the peak, so cars
 * understeer, oversteer and drift), weight moving forward under braking and back under power, an engine torque
 * curve with a six-speed gearbox that shifts by itself, the drive limited by grip (wheelspin), aerodynamic drag
 * and rolling resistance, and a handbrake that locks the rear wheels.
 */
(function (root) {
  'use strict';
  const G = 9.81;
  const DEFAULTS = {
    mass: 1300, inertia: 2000, wheelbase: 2.65, cgFront: 1.25, cgHeight: 0.5, wheelRadius: 0.34, track: 1.6,
    gears: [3.4, 2.2, 1.55, 1.2, 0.98, 0.82], reverse: 3.2, finalDrive: 3.7, efficiency: 0.88,
    idleRpm: 900, redline: 7200, shiftUp: 6600, shiftDown: 2600,
    peakTorque: 420, peakRpm: 4600,              // Nm at rpm
    brakeForce: 14000, handbrakeForce: 5000, drag: 0.36, frontalArea: 2.2, rolling: 12.8,
    cornerStiffFront: 9.5, cornerStiffRear: 10.5, tyreMu: 1.15, maxSteer: 0.6, steerSpeed: 2.6,
    stability: 0.7,                               // stability control, as real cars have: 0 = off (drift cars), 1 = strong
    traction: 0,                                  // traction control (0..1): less power while the rear tyres are already sliding
  };
  function torqueAt(c, rpm) {                    // a smooth curve: rising to the peak, falling towards the redline
    const x = rpm / c.peakRpm;
    const t = x < 1 ? 0.55 + 0.45 * Math.sin(x * Math.PI / 2) : 1 - 0.35 * Math.pow((rpm - c.peakRpm) / (c.redline - c.peakRpm), 2);
    return Math.max(0, c.peakTorque * t);
  }
  function tyre(slipAngle, load, mu, stiff) {   // Pacejka-style: B, C shape the curve; mu * load is the most it can give
    const B = stiff, C = 1.45;
    return mu * load * Math.sin(C * Math.atan(B * slipAngle));
  }

  function create(o) {
    o = o || {};
    const c = Object.assign({}, DEFAULTS, o);
    const car = {
      x: o.x || 0, z: o.z || 0, yaw: o.yaw || 0,
      vx: 0, vz: 0,              // velocity in the world
      yawRate: 0, speed: 0, kmh: 0, rpm: c.idleRpm, gear: 1, steerAngle: 0, slip: 0, wheelTurn: 0,
      pitch: 0, roll: 0, accel: 0, lateralG: 0, spec: c,
      update: function (dt, input, grip) { step(car, c, dt, input || {}, grip == null ? 1 : grip); },
      hit: function (nx, nz, loss) {
        const vn = car.vx * nx + car.vz * nz;
        if (vn >= 0) return;
        const k = 1 + (loss == null ? 0.35 : 1 - loss);
        car.vx -= k * vn * nx; car.vz -= k * vn * nz;
        car.vx *= 0.8; car.vz *= 0.8; car.yawRate *= 0.5;
      },
    };
    return car;
  }

  function step(car, c, dt, input, grip) {
    const n = Math.max(1, Math.ceil(dt / 0.004));
    for (let k = 0; k < n; k++) sub(car, c, dt / n, input, grip);
    car.kmh = car.speed * 3.6;
  }
  function sub(car, c, dt, input, grip) {
    const sin = Math.sin(car.yaw), cos = Math.cos(car.yaw);
    // velocity in the car's frame: forward (along the nose) and sideways (to its right)
    let vf = car.vx * sin + car.vz * cos;
    let vs = car.vx * cos - car.vz * sin;
    const throttle = Math.max(0, Math.min(1, input.throttle || 0)), brake = Math.max(0, Math.min(1, input.brake || 0));
    // steering: eased, and less lock at speed (as a real driver would use)
    const steerLock = c.maxSteer / (1 + Math.abs(vf) / 28);
    const want = -Math.max(-1, Math.min(1, input.steer || 0)) * steerLock;     // +1 steers right (yaw goes down)
    car.steerAngle += Math.max(-c.steerSpeed * dt, Math.min(c.steerSpeed * dt, want - car.steerAngle));

    // gearbox: automatic; reverse when stopped and braking is held
    const L = c.wheelbase, a = c.cgFront, b = L - a, m = c.mass;
    if (car.gear > 0 && Math.abs(vf) < 0.3 && brake > 0.1 && throttle === 0) car.gear = -1;
    else if (car.gear < 0 && Math.abs(vf) < 0.3 && throttle > 0.1 && brake === 0) car.gear = 1;
    // in reverse the brake pedal drives backwards and the accelerator brakes, as in most driving games
    const pedal = car.gear < 0 ? brake : throttle, stopping = car.gear < 0 ? throttle : brake;
    const ratio = (car.gear < 0 ? c.reverse : c.gears[car.gear - 1]) * c.finalDrive;
    const wheelRpm = Math.abs(vf) / c.wheelRadius * 60 / (2 * Math.PI);
    car.rpm = Math.max(c.idleRpm, Math.min(c.redline, wheelRpm * ratio));
    if (car.gear > 0) {
      if (car.rpm > c.shiftUp && car.gear < c.gears.length) car.gear++;
      else if (car.rpm < c.shiftDown && car.gear > 1) car.gear--;
    }

    // weight on each axle, moving with acceleration
    const loadF = Math.max(0.2 * m * G, m * G * b / L - m * car.accel * c.cgHeight / L);
    const loadR = Math.max(0.2 * m * G, m * G * a / L + m * car.accel * c.cgHeight / L);
    const mu = c.tyreMu * grip;

    // tyre slip angles and the sideways forces they make
    const speedF = Math.max(Math.abs(vf), 1.5);
    const sign = vf >= 0 ? 1 : -1;
    const slipF = Math.atan2(vs + car.yawRate * a, speedF) - car.steerAngle * sign;
    const slipR = Math.atan2(vs - car.yawRate * b, speedF);
    let rearMu = mu;
    if (input.handbrake) rearMu *= 0.45;
    let latF = -tyre(slipF, loadF, mu, c.cornerStiffFront);
    let latR = -tyre(slipR, loadR, rearMu, c.cornerStiffRear);

    // drive and brakes, limited by what the rear tyres can hold
    const engine = car.gear < 0 ? -torqueAt(c, car.rpm) : torqueAt(c, car.rpm);
    let drive = pedal * engine * ratio * c.efficiency / c.wheelRadius;
    if (car.rpm >= c.redline - 10 && car.gear > 0) drive *= 0.2;           // the limiter
    const gripR = rearMu * loadR;
    if (c.traction > 0 && car.gear > 0) {             // traction control: keep the rear tyres turning, not spinning
      const peak = 1.85 / c.cornerStiffRear, sliding = Math.min(1, Math.abs(slipR) / peak);
      const cap = gripR * (0.95 - 0.55 * c.traction * sliding * sliding);
      if (Math.abs(drive) > cap) drive = Math.sign(drive) * cap;
    }
    let spin = 0;
    if (Math.abs(drive) > gripR) { spin = Math.min(1, (Math.abs(drive) - gripR) / gripR); drive = Math.sign(drive) * gripR * 0.9; }
    // the friction circle: drive or braking at the limit leaves less for cornering
    latR *= Math.sqrt(Math.max(0, 1 - Math.min(0.95, (drive / Math.max(gripR, 1)) ** 2)));
    let brakeF = stopping * c.brakeForce * (vf > 0.2 ? 1 : vf < -0.2 ? -1 : 0);
    if (input.handbrake) brakeF += c.handbrakeForce * (vf > 0.2 ? 1 : vf < -0.2 ? -1 : 0);
    const maxBrake = mu * m * G;
    let lock = 0;
    if (Math.abs(brakeF) > maxBrake) { lock = Math.min(1, (Math.abs(brakeF) - maxBrake) / maxBrake); brakeF = Math.sign(brakeF) * maxBrake; }
    // braking uses up grip too (the friction circle), shared front/rear by the weight on each, as brake balance does
    if (brakeF) {
      const used = Math.min(0.92, Math.abs(brakeF) / Math.max(1, mu * (loadF + loadR)));
      const left = Math.sqrt(1 - used * used);
      latF *= left; latR *= left;
    }
    const resist = -c.rolling * vf - 0.5 * 1.2 * c.drag * c.frontalArea * vf * Math.abs(vf);

    // forces in the car frame -> accelerations
    const forward = drive - brakeF + resist - latF * Math.sin(car.steerAngle);
    const side = latR + latF * Math.cos(car.steerAngle);
    const torque = latF * Math.cos(car.steerAngle) * a - latR * b;
    let af = forward / m + vs * car.yawRate;
    const as = side / m - vf * car.yawRate;
    car.yawRate += torque / c.inertia * dt;
    // stability control: when the rear steps out (yawing faster than the front wheels ask for), pull the yaw back
    // towards what the steering asks for and scrub a little speed -- what ESC does in a real car
    if (c.stability > 0 && Math.abs(vf) > 4) {
      const wanted = vf * Math.tan(car.steerAngle) / L, limit = mu * G / Math.abs(vf);
      const target = Math.max(-limit, Math.min(limit, wanted)), excess = car.yawRate - target;
      if (Math.abs(excess) > 0.08 && Math.sign(excess) === Math.sign(car.yawRate)) {
        const k = Math.min(1, c.stability * 30 * dt);
        car.yawRate -= excess * k;
        vs *= 1 - 0.5 * k;
        vf -= Math.sign(vf) * Math.min(Math.abs(vf), 3 * c.stability * dt);   // it brakes, about 0.2 g
      }
    }
    vf += af * dt; vs += as * dt;
    // standing still: no creeping, no spinning on the spot
    if (Math.abs(vf) < 0.3 && pedal === 0 && (stopping > 0 || input.handbrake || Math.abs(vf) < 0.05)) {
      vf = 0; vs *= 0.9; car.yawRate *= 0.9; af = 0;
    }
    if (Math.abs(vf) < 1.5) car.yawRate *= 0.96;
    car.accel += (forward / m - car.accel) * Math.min(1, dt * 8);   // along the car, for weight transfer
    car.vx = vf * sin + vs * cos;
    car.vz = vf * cos - vs * sin;
    car.yaw += car.yawRate * dt;
    car.x += car.vx * dt; car.z += car.vz * dt;
    car.speed = vf;
    car.lateralG = side / m / G;                 // what the driver feels
    // sliding: a tyre past the angle where it grips best, wheelspin, locked brakes
    const peakF = 1.85 / c.cornerStiffFront, peakR = 1.85 / c.cornerStiffRear;
    const past = Math.max((Math.abs(slipF) - peakF) / peakF, (Math.abs(slipR) - peakR) / peakR);
    const sliding = Math.abs(vf) > 2 ? Math.max(0, Math.min(1, past)) : 0;
    car.slip = Math.max(sliding, spin * 0.9, lock * 0.8);
    car.wheelTurn += vf / c.wheelRadius * dt * (1 + spin * 2);
    car.pitch += ((-car.accel / G) * 0.04 - car.pitch) * Math.min(1, dt * 6);
    car.roll += ((car.lateralG) * 0.05 - car.roll) * Math.min(1, dt * 6);
  }

  // -- racing: an AI driver, the race itself (laps, positions, times), cars bumping into each other -------------------
  function wrap(a) { while (a > Math.PI) a -= 2 * Math.PI; while (a < -Math.PI) a += 2 * Math.PI; return a; }
  function driver(car, track, o) {
    o = o || {};
    const d = { skill: o.skill == null ? 0.8 : o.skill, lane: o.lane || 0, car: car, track: track };
    d.controls = function () {
      const here = track.nearest([car.x, 0, car.z]), v = car.speed, c = car.spec;
      // steering: aim at a point on the line ahead (pure pursuit), turned into the wheel the car has at this speed
      const look = Math.max(6, Math.abs(v) * 0.6);
      const aim = track.at(here.s + look), tx = aim.pos[0] + aim.right[0] * d.lane, tz = aim.pos[2] + aim.right[2] * d.lane;
      const alpha = wrap(Math.atan2(tx - car.x, tz - car.z) - car.yaw);
      const wheel = Math.atan2(2 * c.wheelbase * Math.sin(alpha), Math.hypot(tx - car.x, tz - car.z));
      const lock = c.maxSteer / (1 + Math.abs(v) / 28);
      // speed: for each bend ahead, the fastest it can be taken (v = sqrt(grip * g * r)), and so the fastest it can
      // be going now to still brake down to that in time
      const grip = c.tyreMu * (0.5 + 0.26 * d.skill), decel = 0.5 * c.tyreMu * G;
      let target = 20 + 52 * d.skill;
      for (let ahead = 4; ahead < 40 + v * v / (2 * decel); ahead += 5) {
        const a = track.at(here.s + ahead - 4), b = track.at(here.s + ahead + 4);
        const turn = Math.abs(wrap(b.yaw - a.yaw)) / 8;                      // 1 / radius
        if (turn < 1e-4) continue;
        const corner = Math.sqrt(grip * G / turn);
        target = Math.min(target, Math.sqrt(corner * corner + 2 * decel * Math.max(0, ahead - 6)));
      }
      const lost = Math.abs(here.offset) > track.width / 2 + 2 || Math.abs(alpha) > 1.2;
      if (lost) target = Math.min(target, 7);                                  // off the line or spun: slow, rejoin
      return { steer: Math.max(-1, Math.min(1, -wheel / lock)),
               throttle: v < target ? (lost ? 0.45 : 1) : v < target + 1 ? 0.25 : 0,
               brake: v > target + 0.8 ? Math.min(1, (v - target) / 2) : 0, handbrake: false };
    };
    return d;
  }
  function race(track, entries, o) {
    o = o || {};
    const R = { laps: o.laps || 3, time: 0, started: false, finished: false, entries: [] };
    entries.forEach(function (e, i) {
      const car = e.car || e, n = track.nearest([car.x, 0, car.z]);
      R.entries.push({ name: e.name || 'Car ' + (i + 1), car: car, lap: 0, last: n.s, progress: n.s - track.length,
                       lapStart: 0, lapTimes: [], best: null, done: false, finishTime: null, position: i + 1 });
    });
    R.update = function (dt) {
      if (!R.started || R.finished) return;
      R.time += dt;
      R.entries.forEach(function (e) {
        if (e.done) return;
        const n = track.nearest([e.car.x, 0, e.car.z]), ds = n.s - e.last;
        if (ds < -track.length / 2) {                        // over the line, forwards
          if (e.lap > 0) { const t = R.time - e.lapStart; e.lapTimes.push(t); e.best = e.best == null ? t : Math.min(e.best, t); }
          e.lap++; e.lapStart = R.time;
          if (e.lap > R.laps) { e.done = true; e.finishTime = R.time; e.lap = R.laps; }
        } else if (ds > track.length / 2) e.lap--;          // back over it
        e.last = n.s;
        e.progress = e.done ? 1e9 - e.finishTime : (e.lap - 1) * track.length + n.s;
      });
      R.standings().forEach(function (e, i) { e.position = i + 1; });
      R.finished = R.entries.every(function (e) { return e.done; }) || !!(o.untilFirst && R.entries.some(function (e) { return e.done; }));
    };
    R.start = function () { R.started = true; };
    R.standings = function () { return R.entries.slice().sort(function (a, b) { return b.progress - a.progress; }); };
    R.entry = function (car) { return R.entries.find(function (e) { return e.car === car; }); };
    return R;
  }
  function collide(cars, radius) {
    radius = radius || 1.15;
    for (let i = 0; i < cars.length; i++) for (let j = i + 1; j < cars.length; j++) {
      const a = cars[i], b = cars[j], dx = b.x - a.x, dz = b.z - a.z, dd = Math.hypot(dx, dz), min = radius * 2;
      if (dd > 0.001 && dd < min) {
        const nx = dx / dd, nz = dz / dd, push = (min - dd) / 2;
        a.x -= nx * push; a.z -= nz * push; b.x += nx * push; b.z += nz * push;
        const rel = (b.vx - a.vx) * nx + (b.vz - a.vz) * nz;
        if (rel < 0) { const k = -rel * 0.6; a.vx -= nx * k; a.vz -= nz * k; b.vx += nx * k; b.vz += nz * k; }
        if (a.onHit) a.onHit(b, -rel); if (b.onHit) b.onHit(a, -rel);
      }
    }
  }

  const Vehicle = { create: create, driver: driver, race: race, collide: collide, defaults: DEFAULTS, version: 2 };
  root.Vehicle = Vehicle;
  if (typeof module !== 'undefined' && module.exports) module.exports = Vehicle;
})(typeof window !== 'undefined' ? window : globalThis);
