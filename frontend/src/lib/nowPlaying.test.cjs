const assert = require('node:assert');
const { atNow, isOver, shouldAsk, isOld } = require(process.argv[2]);

const song = { playing: true, at: 170, length: 200 };
const t = 1_000_000_000;
assert.equal(atNow(song, t, t + 10_000), 180);
assert.equal(atNow({ ...song, playing: false }, t, t + 10_000), 170);
assert.equal(isOver(song, t, t + 30_000), false);
assert.equal(isOver(song, t, t + 31_000), true);
assert.equal(isOver({ ...song, playing: false }, t, t + 99_000), false);      // paused never ends
assert.equal(isOver({ ...song, length: 0 }, t, t + 99_000), false);           // a live stream has no end

assert.equal(shouldAsk(song, t, t + 30_000, 0, true), false);                  // still playing
assert.equal(shouldAsk(song, t, t + 31_000, 0, true), true);                   // over: ask
assert.equal(shouldAsk(song, t, t + 32_000, t + 31_000, true), false);         // once
assert.equal(shouldAsk(song, t, t + 31_000, 0, false), false);                 // not while nobody looks
assert.equal(shouldAsk(null, t, t + 31_000, 0, true), false);
// Spotify still names the song that ended: no asking over and over.
assert.equal(shouldAsk({ ...song, at: 200 }, t + 31_500, t + 40_000, t + 31_000, true), false);
// The same song again (on repeat), or the next one: its own ask when it ends.
assert.equal(shouldAsk({ ...song, at: 1 }, t + 31_500, t + 31_500 + 201_000, t + 31_000, true), true);
assert.equal(shouldAsk({ ...song, at: 199 }, t + 31_500, t + 34_000, t + 31_000, true), false);   // too soon after the last

assert.equal(isOld(t, t + 5_000), false);
assert.equal(isOld(t, t + 60_000), true);
console.log('ok');
