/**
 * Cases for the time-of-day mood on screen, with a fake clock: each mood's look, the minute-long fade
 * between them, the voice pushing the glow and spin, and the browser voice late at night.
 *
 * node mood.test.cjs <path-to-compiled-mood.js>
 */
const assert = require('assert');
const path = require('path');
const { MOODS, LOOKS, NEUTRAL, FADE_MS, isMood, lookFor, mix, MoodFader, withVoice, browserVoice } =
  require(path.resolve(process.argv[2]));

let passed = 0;
function check(name, fn) {
  try { fn(); passed += 1; }
  catch (error) { console.error(`FAIL: ${name}\n  ${error.message}`); process.exitCode = 1; }
}
const near = (a, b, why) => assert.ok(Math.abs(a - b) < 1e-6, `${why}: ${a} != ${b}`);

/** A clock that only moves when told to. */
function fakeClock(start = 1_000_000) {
  let now = start;
  return { now: () => now, wait: (ms) => { now += ms; } };
}

check('four moods, and only those', () => {
  assert.deepStrictEqual(MOODS, ['morning', 'day', 'evening', 'night']);
  for (const m of MOODS) assert.ok(isMood(m));
  for (const bad of ['', 'noon', null, undefined, 3, 'Night']) assert.ok(!isMood(bad), String(bad));
});

check('morning is quicker and brighter than day, night slower and dimmer', () => {
  const { morning, day, evening, night } = LOOKS;
  assert.ok(morning.spin > day.spin && day.spin > evening.spin && evening.spin > night.spin);
  assert.ok(morning.glow > day.glow && day.glow > evening.glow && evening.glow > night.glow);
  assert.ok(morning.breathS < day.breathS && day.breathS < evening.breathS && evening.breathS < night.breathS,
            'breathing slows through the day');
  assert.ok(night.particles < day.particles, 'lazier particles at night');
  assert.ok(night.entranceMs > day.entranceMs && morning.entranceMs < day.entranceMs, 'gentler entrances at night');
});

check('only night droops', () => {
  assert.ok(LOOKS.night.droop > 0);
  for (const m of ['morning', 'day', 'evening']) assert.strictEqual(LOOKS[m].droop, 0, m);
});

check('mood off (or unknown) looks like day', () => {
  assert.deepStrictEqual(lookFor(null), NEUTRAL);
  assert.deepStrictEqual(lookFor(undefined), NEUTRAL);
  assert.deepStrictEqual(lookFor('night'), LOOKS.night);
});

check('mix goes from one look to the other', () => {
  near(mix(LOOKS.day, LOOKS.night, 0).spin, LOOKS.day.spin, 'start');
  near(mix(LOOKS.day, LOOKS.night, 1).spin, LOOKS.night.spin, 'end');
  near(mix(LOOKS.day, LOOKS.night, 0.5).glow, (LOOKS.day.glow + LOOKS.night.glow) / 2, 'half way');
});

check('the first mood the PC reports is taken at once', () => {
  const clock = fakeClock();
  const fader = new MoodFader(clock.now);
  fader.set('night');
  assert.deepStrictEqual(fader.look(), LOOKS.night);
  assert.ok(!fader.fading());
});

check('a change of mood fades over about a minute', () => {
  assert.strictEqual(FADE_MS, 60_000);
  const clock = fakeClock();
  const fader = new MoodFader(clock.now);
  fader.set('evening');
  fader.set('night');
  near(fader.look().spin, LOOKS.evening.spin, 'nothing jumps at the change');
  assert.ok(fader.fading());
  clock.wait(30_000);
  const half = fader.look();
  assert.ok(half.spin < LOOKS.evening.spin && half.spin > LOOKS.night.spin, 'part way at half a minute');
  assert.ok(half.droop > 0 && half.droop < LOOKS.night.droop, 'the droop comes in slowly');
  clock.wait(30_001);
  assert.deepStrictEqual(fader.look(), LOOKS.night);
  assert.ok(!fader.fading());
});

check('the fade is gentle at both ends (no jolt when it starts or settles)', () => {
  const clock = fakeClock();
  const fader = new MoodFader(clock.now);
  fader.set('morning');
  fader.set('night');
  const at = (ms) => { const c = fakeClock(); const f = new MoodFader(c.now); f.set('morning'); f.set('night'); c.wait(ms); return f.look().spin; };
  const total = LOOKS.morning.spin - LOOKS.night.spin;
  assert.ok((LOOKS.morning.spin - at(3_000)) / total < 0.05, 'barely moved after 3 s');
  assert.ok((at(57_000) - LOOKS.night.spin) / total < 0.05, 'nearly there at 57 s');
});

check('changing mood again mid-fade starts from where it is', () => {
  const clock = fakeClock();
  const fader = new MoodFader(clock.now);
  fader.set('day');
  fader.set('night');
  clock.wait(30_000);
  const midway = fader.look().spin;
  fader.set('morning');
  near(fader.look().spin, midway, 'no jump back to day');
  clock.wait(60_000);
  assert.deepStrictEqual(fader.look(), LOOKS.morning);
});

check('setting the same mood again changes nothing', () => {
  const clock = fakeClock();
  const fader = new MoodFader(clock.now);
  fader.set('night');
  clock.wait(10_000);
  fader.set('night');
  assert.ok(!fader.fading());
});

check('turning the mood off fades back to the plain look', () => {
  const clock = fakeClock();
  const fader = new MoodFader(clock.now);
  fader.set('night');
  fader.set(null);
  clock.wait(FADE_MS);
  assert.deepStrictEqual(fader.look(), NEUTRAL);
});

check('while speaking the glow and the spin follow the voice', () => {
  const quiet = withVoice(LOOKS.day, 0);
  assert.deepStrictEqual(quiet, LOOKS.day);
  const loud = withVoice(LOOKS.day, 1);
  const louder = withVoice(LOOKS.day, 1.4);
  assert.ok(loud.glow > LOOKS.day.glow && louder.glow > loud.glow);
  assert.ok(loud.spin > LOOKS.day.spin && louder.spin > loud.spin);
});

check('the eyelid lifts while it speaks, even at night', () => {
  assert.strictEqual(withVoice(LOOKS.night, 0.6).droop, 0);
  assert.strictEqual(withVoice(LOOKS.night, 0).droop, LOOKS.night.droop);
});

check('the browser voice is slower, lower and quieter at night', () => {
  const day = browserVoice('day');
  const night = browserVoice('night');
  assert.deepStrictEqual(browserVoice(null), day, 'off sounds like day');
  assert.ok(night.rate < day.rate && night.pitch < day.pitch && night.volume < day.volume);
  assert.ok(night.volume > 0.5, 'still clearly heard');
  assert.ok(browserVoice('morning').rate >= day.rate);
});

console.log(`${passed} passed`);
