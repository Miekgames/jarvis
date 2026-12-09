/**
 * Cases for following a route: where a fix is on it, the next turn, when each
 * turn is announced, off-route distances, and the words said.
 *
 * node navmath.test.cjs <path-to-compiled-navmath.js>
 */
const assert = require('assert');
const path = require('path');
const nav = require(path.resolve(process.argv[2]));

let passed = 0;
function check(name, fn) {
  try { fn(); passed += 1; }
  catch (error) { console.error(`FAIL: ${name}\n  ${error.message}`); process.exitCode = 1; }
}

// An L-shaped route: 1 km north, then 1 km east. ~0.009 deg of latitude is 1 km.
const north = 1000 / 111195;
const east = 1000 / (111195 * Math.cos((52 * Math.PI) / 180));
const A = [52, 13], B = [52 + north, 13], C = [52 + north, 13 + east];
const route = {
  start: { name: 'Start', label: 'Start', lat: A[0], lon: A[1] },
  end: { name: 'the station', label: 'the station', lat: C[0], lon: C[1] },
  distance: 2000, duration: 240, distance_text: '2.0 km', duration_text: 'about 4 minutes',
  geometry: [A, [52 + north / 2, 13], B, [52 + north, 13 + east / 2], C],
  steps: [
    { instruction: 'Head north on First Street', type: 'depart', modifier: '', road: 'First Street', distance: 1000, duration: 120, location: A },
    { instruction: 'Turn right onto Second Street', type: 'turn', modifier: 'right', road: 'Second Street', distance: 1000, duration: 120, location: B },
    { instruction: 'You have arrived', type: 'arrive', modifier: '', road: '', distance: 0, duration: 0, location: C },
  ],
};
const prepared = nav.prepare(route);
const near = (a, b, tolerance) => assert.ok(Math.abs(a - b) <= tolerance, `${a} is not within ${tolerance} of ${b}`);

check('distances along the path', () => {
  near(prepared.total, 2000, 2);
  near(prepared.stepAt[0], 0, 0.5);
  near(prepared.stepAt[1], 1000, 1);
  near(prepared.stepAt[2], 2000, 2);
});

check('a fix on the road is on the route', () => {
  const at = nav.locate(prepared, [52 + north * 0.3, 13]);
  near(at.along, 300, 2);
  near(at.off, 0, 0.5);
});

check('a fix beside the road is that far off it', () => {
  const at = nav.locate(prepared, [52 + north * 0.5, 13 + east * 0.08]);   // ~80 m east of the first leg
  near(at.off, 80, 2);
  near(at.along, 500, 2);
});

check('the next turn is the one still ahead', () => {
  assert.strictEqual(nav.nextStep(prepared, 10), 1);
  assert.strictEqual(nav.nextStep(prepared, 990), 1);
  assert.strictEqual(nav.nextStep(prepared, 1010), 2);
  assert.strictEqual(nav.nextStep(prepared, 2000), 2);
});

check('a hint keeps the search near the last place', () => {
  const at = nav.locate(prepared, [52 + north, 13 + east * 0.5], 2);
  near(at.along, 1500, 3);
});

check('off-route limit grows with poor accuracy, within bounds', () => {
  assert.strictEqual(nav.offLimit(5), 45);
  assert.strictEqual(nav.offLimit(50), 75);
  assert.strictEqual(nav.offLimit(500), 120);
  assert.strictEqual(nav.offLimit(NaN), 45);
});

check('each turn is announced far, near and at it, once each', () => {
  const done = new Set();
  assert.strictEqual(nav.announcement(prepared, 1, 900, 12, done, 'metric'), null);
  assert.deepStrictEqual(nav.announcement(prepared, 1, 780, 12, done, 'metric'),
    { key: '1:far', text: 'In 800 metres, turn right onto Second Street.' });
  assert.strictEqual(nav.announcement(prepared, 1, 700, 12, done, 'metric'), null);
  assert.deepStrictEqual(nav.announcement(prepared, 1, 190, 12, done, 'metric'),
    { key: '1:near', text: 'In 200 metres, turn right onto Second Street.' });
  assert.deepStrictEqual(nav.announcement(prepared, 1, 30, 12, done, 'metric'),
    { key: '1:now', text: 'Turn right onto Second Street.' });
  assert.strictEqual(nav.announcement(prepared, 1, 10, 12, done, 'metric'), null);
});

check('a turn first seen close skips the far announcement', () => {
  const done = new Set();
  assert.strictEqual(nav.announcement(prepared, 1, 150, 12, done, 'metric').key, '1:near');
  assert.ok(done.has('1:far'));
});

check('a short stretch says the turn twice, not three times', () => {
  const done = new Set();
  const said = [260, 230, 190, 120, 60, 30].map((d) => nav.announcement(prepared, 1, d, 12, done, 'metric'))
    .filter(Boolean).map((a) => a.key);
  assert.deepStrictEqual(said, ['1:near', '1:now']);
});

check('just short of a turn, only the turn itself is said', () => {
  const done = new Set();
  assert.strictEqual(nav.announcement(prepared, 1, 60, 12, done, 'metric'), null);
  assert.strictEqual(nav.announcement(prepared, 1, 40, 12, done, 'metric').key, '1:now');
});

check('arriving names the destination', () => {
  const done = new Set();
  assert.strictEqual(nav.announcement(prepared, 2, 190, 12, done, 'imperial').text,
                     'In 600 feet, you will arrive at the station.');
  assert.strictEqual(nav.announcement(prepared, 2, 20, 12, done, 'imperial').text, 'You have arrived at the station.');
});

check('fast roads announce earlier', () => {
  const done = new Set();
  assert.strictEqual(nav.announcement(prepared, 1, 1500, 30, done, 'metric').text,
                     'In 1.5 kilometres, turn right onto Second Street.');
});

check('the start is never announced as a turn', () => {
  assert.strictEqual(nav.announcement(prepared, 0, 5, 12, new Set(), 'metric'), null);
});

check('distances as shown', () => {
  assert.strictEqual(nav.shortDistance(347, 'metric'), '350 m');
  assert.strictEqual(nav.shortDistance(1234, 'metric'), '1.2 km');
  assert.strictEqual(nav.shortDistance(25000, 'metric'), '25 km');
  assert.strictEqual(nav.shortDistance(150, 'imperial'), '500 ft');
  assert.strictEqual(nav.shortDistance(1609.344 * 2.34, 'imperial'), '2.3 mi');
});

check('distances as said', () => {
  assert.strictEqual(nav.spokenDistance(320, 'metric'), '300 metres');
  assert.strictEqual(nav.spokenDistance(1000, 'metric'), '1 kilometre');
  assert.strictEqual(nav.spokenDistance(2600, 'metric'), '2.5 kilometres');
  assert.strictEqual(nav.spokenDistance(400, 'imperial'), 'a quarter of a mile');
  assert.strictEqual(nav.spokenDistance(800, 'imperial'), 'half a mile');
  assert.strictEqual(nav.spokenDistance(1609.344, 'imperial'), '1 mile');
  assert.strictEqual(nav.spokenDistance(1609.344 * 3.2, 'imperial'), '3 miles');
});

check('arrows', () => {
  assert.strictEqual(nav.arrow(route.steps[1]), '↱');
  assert.strictEqual(nav.arrow(route.steps[2]), '⚑');
  assert.strictEqual(nav.arrow({ type: 'roundabout', modifier: 'right' }), '⟳');
  assert.strictEqual(nav.arrow(undefined), '↑');
});

check('points along the path, for the simulated drive', () => {
  const p = nav.pointAlong(prepared, 1500);
  near(nav.haversine(p, [52 + north, 13 + east / 2]), 0, 2);
  assert.deepStrictEqual(nav.pointAlong(prepared, -5), A);
  assert.deepStrictEqual(nav.pointAlong(prepared, 99999), C);
});

console.log(`${passed} passed`);
