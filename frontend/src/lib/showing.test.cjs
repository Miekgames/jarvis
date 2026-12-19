// node src/lib/showing.test.cjs <compiled showing.ts>   (tests/test_show_mode.py compiles and runs it)
const assert = require('assert');
const kept = {};
global.localStorage = {
  getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = v; }, removeItem: (k) => { delete kept[k]; },
};
const { showing, studying, rememberShowing, lastExchange } = require(process.argv[2]);

// Before the settings have arrived: as it was the last time.
assert.equal(showing({}), false);
rememberShowing(true);
assert.equal(showing({}), true, 'nothing private may flash by while the page loads');
assert.equal(showing({ theme: {} }), false, 'the PC says it is off');
assert.equal(showing({ show_mode: { on: true } }), true);
rememberShowing(false);
assert.equal(showing(undefined), false);
assert.equal(studying({ study: { on: true } }), true);
assert.equal(studying({}), false);

// "Show mode" and its answer stay; what was said before goes.
const now = 1_000_000;
const said = [
  { role: 'user', ts: now - 400_000, t: 'my bank' }, { role: 'jarvis', ts: now - 399_000 },
  { role: 'user', ts: now - 1_000, t: 'show mode' }, { role: 'jarvis', ts: now - 900 },
];
assert.deepEqual(lastExchange(said, now), said.slice(2));
assert.deepEqual(lastExchange(said.slice(0, 2), now), [], 'an old exchange is not the one that asked');
assert.deepEqual(lastExchange([], now), []);
console.log('ok');
