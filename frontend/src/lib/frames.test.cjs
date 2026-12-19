/**
 * Cases for the shared clock, with a made-up monitor: how often it draws at each speed, that a busy moment
 * doesn't change its mind, and that the style sheet's endless animations follow it.
 *
 * node frames.test.cjs <path-to-compiled-frames.js>
 */
const assert = require('assert');
const path = require('path');

// A monitor: `run` lets `n` refreshes pass, `gap` milliseconds apart.
let waiting = null;
let clock = 1000;
let asked = 0;
global.requestAnimationFrame = (fn) => { waiting = fn; asked += 1; return asked; };
global.performance = { now: () => clock };
const run = (n, gap) => {
  for (let i = 0; i < n; i += 1) {
    clock += typeof gap === 'function' ? gap(i) : gap;
    const fn = waiting; waiting = null;
    if (fn) fn(clock);
  }
};

const F = require(path.resolve(process.argv[2]));
let passed = 0;
function check(name, fn) {
  try { fn(); passed += 1; }
  catch (error) { console.error(`FAIL: ${name}\n  ${error.message}`); process.exitCode = 1; }
}

check('every monitor gets 55 to 110 a second, and a 60 Hz one all 60', () => {
  for (const [hz, nth] of [[30, 1], [60, 1], [75, 1], [90, 1], [100, 1], [120, 2], [144, 2], [165, 3], [240, 4], [360, 6]]) {
    assert.strictEqual(F.everyNth(hz), nth, `${hz} Hz`);
    assert.strictEqual(F.everyNth(hz * 0.996), nth, `just under ${hz} Hz`);
  }
  assert.strictEqual(F.everyNth(NaN), 1);
});

check('missed refreshes do not look like a slower monitor', () => {
  const gaps = Array.from({ length: 40 }, (_, i) => (i % 2 ? 6.06 : 12.12));
  assert.ok(Math.abs(F.refreshRate(gaps) - 165) < 1);
  assert.strictEqual(F.refreshRate([]), 60);
});

check('a 165 Hz monitor is drawn 55 times a second, evenly', () => {
  const at = [];
  const stop = F.onFrame((now) => at.push(now));
  run(100, 1000 / 165);
  at.length = 0;
  run(165, 1000 / 165);
  assert.strictEqual(at.length, 55);
  const steps = at.slice(1).map((t, i) => t - at[i]);
  assert.ok(Math.max(...steps) - Math.min(...steps) < 0.01, 'uneven');
  stop();
});

check('nothing is asked of the browser once nothing is moving', () => {
  run(3, 6);
  const before = asked;
  run(20, 6);
  assert.strictEqual(asked, before);
  assert.strictEqual(waiting, null);
});

check('one that fails stops, the others carry on', () => {
  const quiet = console.error; console.error = () => {};
  let good = 0;
  const stopBad = F.onFrame(() => { throw new Error('boom'); });
  const stop = F.onFrame(() => { good += 1; });
  run(60, 16.7);
  console.error = quiet;
  assert.ok(good > 15, String(good));
  stop(); stopBad(); run(2, 16.7);
});

check('endless animations follow the clock, short ones are left alone', () => {
  const made = (iterations) => ({
    playState: 'running', currentTime: 500, effect: { getTiming: () => ({ iterations }) },
    pause() { this.playState = 'paused'; }, play() { this.playState = 'running'; },
  });
  const [falling, sliding] = [made(Infinity), made(1)];
  let started = null;
  const page = { getAnimations: () => [falling, sliding], addEventListener: (_n, fn) => { started = fn; }, removeEventListener: () => { started = null; } };
  const stop = F.paceAnimations(page);
  assert.strictEqual(falling.playState, 'paused');
  assert.strictEqual(sliding.playState, 'running');
  const from = clock;
  run(60, 16);
  assert.ok(Math.abs(falling.currentTime - (500 + clock - from)) < 50, 'kept its place and its speed');
  // One that starts later joins; one whose element is gone is let go.
  const late = made(Infinity);
  started({ target: { getAnimations: () => [late] } });
  assert.strictEqual(late.playState, 'paused');
  falling.playState = 'idle'; const where = falling.currentTime;
  run(6, 16);
  assert.strictEqual(falling.currentTime, where);
  stop();
  assert.strictEqual(late.playState, 'running');
  assert.strictEqual(started, null);
});

console.log(`${passed} checks passed`);
