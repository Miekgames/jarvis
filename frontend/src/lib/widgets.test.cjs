/**
 * Cases for the widget grid on the screen: the core is never covered at any window size, nothing overlaps, what's
 * kept isn't changed by a small window, dragging and resizing make room, and a phone has its own places.
 *
 * node widgets.test.cjs <path-to-compiled-widgets.js>
 */
const assert = require('assert');
const path = require('path');
const W = require(path.resolve(process.argv[2]));

let passed = 0;
function check(name, fn) {
  try { fn(); passed += 1; }
  catch (error) { console.error(`FAIL: ${name}\n  ${error.message}`); process.exitCode = 1; }
}

const card = (id, x, y, w, h, extra = {}) => ({ id, kind: 'note', title: id, named: false, settings: {}, x, y, w, h,
                                                min_w: 2, min_h: 1, small: null, ...extra });

/** A window the way the page measures it: the sizes are the ones in styles/widgets.css and HudCore.tsx. */
function screen(width, height, extra = {}) {
  const phone = width < W.SMALL_UNDER;
  const top = width <= 1024 ? 136 : 102;
  const side = phone ? 11 : 50;
  return { area: { left: side, top, width: width - 2 * side, height: height - top - 154 }, viewport: { width, height },
           coreSize: Math.min(height * 0.52, width * 0.52, 520), strip: 0, ...extra };
}

const WINDOWS = [[1641, 1355], [1920, 1080], [1280, 800], [1366, 768], [1024, 768], [820, 1180], [768, 1024], [2560, 1440],
                 [390, 844], [430, 932], [360, 740]];

const all = (places) => Object.entries(places);
function nothingTouches(places, grid, where) {
  const list = all(places);
  list.forEach(([a, box], i) => {
    assert.ok(W.clear(box, grid), `${a} is on the core or off the screen at ${where}: ${JSON.stringify(box)}`);
    list.slice(i + 1).forEach(([b, other]) => assert.ok(!W.overlap(box, other), `${a} and ${b} overlap at ${where}`));
  });
}

/** The core's middle, in pixels, against a card's: worked out here on its own, not with the module's `clear`. */
function coversCore(box, s, grid) {
  const at = W.pixels(box, grid, 0);
  const cx = s.viewport.width / 2, cy = s.viewport.height * 0.47, r = s.coreSize / 2 * 0.84;
  const left = s.area.left + at.left, top = s.area.top + at.top;
  const dx = Math.max(left - cx, 0, cx - (left + at.width)), dy = Math.max(top - cy, 0, cy - (top + at.height));
  return dx * dx + dy * dy < r * r;
}

check('a dozen cards: never on the core, never on each other, at any window size', () => {
  const cards = [card('a', 9, 0, 3, 2), card('b', 9, 2, 3, 2), card('c', 9, 4, 3, 4, { min_h: 2 }), card('d', 0, 0, 3, 3),
                 card('e', 0, 3, 4, 3), card('f', 3, 0, 1, 1, { min_w: 1 }), card('g', 8, 0, 1, 2, { min_w: 1 }),
                 card('h', 0, 6, 2, 2), card('i', 5, 0, 2, 1), card('j', 0, 20, 3, 2), card('k', 9, 14, 3, 4), card('l', 4, 5, 4, 3)];
  for (const [w, h] of WINDOWS) {
    const s = screen(w, h);
    const grid = W.gridFor(s);
    const { places, left } = W.arrange(cards, grid);
    nothingTouches(places, grid, `${w}x${h}`);
    for (const [id, box] of all(places)) assert.ok(!coversCore(box, s, grid), `${id} covers the core at ${w}x${h}`);
    assert.equal(all(places).length + left.length, cards.length, 'every card is either shown or offered another way');
  }
});

check('its own place is used when it is free, and one that is not there finds the nearest', () => {
  const grid = W.gridFor(screen(1280, 800));
  assert.equal(grid.rows, 8);
  const cards = [card('right', 9, 1, 3, 2), card('low', 9, 12, 3, 2), card('middle', 5, 3, 2, 2)];
  const { places } = W.arrange(cards, grid);
  assert.deepEqual(places.right, { x: 9, y: 1, w: 3, h: 2 });
  assert.deepEqual(places.low, { x: 9, y: 6, w: 3, h: 2 }, 'as low as this window goes');
  assert.ok(places.middle.x + 2 <= 4 || places.middle.x >= 8);
  // A taller window has it where it was put.
  assert.deepEqual(W.arrange(cards, W.gridFor(screen(1641, 1355))).places.low, { x: 9, y: 12, w: 3, h: 2 });
});

check('one that had its own place keeps it, whichever was added first', () => {
  const grid = W.gridFor(screen(1280, 800));
  // "lost" is older, but its place is below this window: it doesn't push "mine" out of the place it has.
  const { places } = W.arrange([card('lost', 9, 14, 3, 2), card('mine', 9, 6, 3, 2)], grid);
  assert.deepEqual(places.mine, { x: 9, y: 6, w: 3, h: 2 });
  assert.ok(!W.overlap(places.lost, places.mine));
});

check('no room: shrunk to its smallest first, then listed', () => {
  const grid = W.gridFor(screen(1280, 800));
  const many = Array.from({ length: 14 }, (_, i) => card(`n${i}`, 9, 0, 4, 3, { min_h: 2 }));
  const { places, left } = W.arrange(many, grid);
  nothingTouches(places, grid, '1280x800');
  assert.ok(left.length > 0 && all(places).length >= 6, `${all(places).length} shown`);
  assert.ok(all(places).some(([, b]) => b.w === 2 && b.h === 2), 'some are at their smallest');
});

check('a suggestion card on the screen: the widgets keep off it', () => {
  const s = screen(1280, 800, { others: [{ left: 32, top: 500, width: 310, height: 180 }] });
  const grid = W.gridFor(s);
  const { places } = W.arrange([card('note', 0, 5, 3, 3)], grid);
  const at = W.pixels(places.note, grid);
  assert.ok(s.area.top + at.top + at.height <= 500 || s.area.left + at.left >= 342, JSON.stringify(at));
});

check('the timers above the core push a card in the middle up or away', () => {
  const bare = W.gridFor(screen(1641, 1355));
  assert.ok(W.clear({ x: 4, y: 3, w: 4, h: 1 }, bare));
  assert.ok(!W.clear({ x: 4, y: 3, w: 4, h: 1 }, W.gridFor(screen(1641, 1355, { strip: 80 }))));
});

check('dragging one onto another: that one makes room, and both stay put when the page opens again', () => {
  const grid = W.gridFor(screen(1280, 800));
  const cards = [card('a', 9, 0, 3, 2), card('b', 9, 2, 3, 2), card('c', 0, 0, 3, 2)];
  const { places } = W.arrange(cards, grid);
  const moved = W.drop(cards, places, 'c', { x: 9, y: 1, w: 3, h: 2 }, grid);
  assert.deepEqual(moved[0], { id: 'c', x: 9, y: 1, w: 3, h: 2 });
  assert.deepEqual(moved.slice(1).map((m) => m.id).sort(), ['a', 'b']);
  const kept = cards.map((c) => ({ ...c, ...(moved.find((m) => m.id === c.id) || {}) }));
  const again = W.arrange(kept, grid).places;
  for (const m of moved) assert.deepEqual(again[m.id], { x: m.x, y: m.y, w: m.w, h: m.h });
  nothingTouches(again, grid, 'after the drag');
});

check('dropping where another belongs (it only shows elsewhere here) settles that one too', () => {
  const grid = W.gridFor(screen(1280, 800, { others: [{ left: 930, top: 90, width: 340, height: 140 }] }));
  const cards = [card('a', 9, 0, 3, 2), card('b', 0, 0, 3, 2)];
  const { places } = W.arrange(cards, grid);
  assert.notDeepEqual(places.a, { x: 9, y: 0, w: 3, h: 2 }, 'something else is there now');
  const open = W.gridFor(screen(1280, 800));
  const moved = W.drop(cards, places, 'b', { x: 9, y: 0, w: 3, h: 2 }, open);
  const kept = cards.map((c) => ({ ...c, ...(moved.find((m) => m.id === c.id) || {}) }));
  assert.deepEqual(W.arrange(kept, open).places.b, { x: 9, y: 0, w: 3, h: 2 });
});

check('never dropped on the core, and never refused without leaving things as they were', () => {
  const s = screen(1641, 1355);
  const grid = W.gridFor(s);
  const c = card('a', 9, 0, 3, 2);
  for (let x = -3; x < 14; x += 1) {
    for (let y = -3; y < 26; y += 1) {
      const at = W.aim(c, { x, y, w: 3, h: 2 }, grid);
      assert.ok(at && W.clear(at, grid) && !coversCore(at, s, grid), `aimed at ${x},${y}`);
    }
  }
  assert.equal(W.drop([c], { a: c }, 'a', { x: 5, y: 8, w: 3, h: 2 }, grid), null);
});

check('a card keeps between its smallest and a third of the screen', () => {
  const grid = W.gridFor(screen(1641, 1355));
  const c = card('a', 9, 0, 3, 2, { min_w: 3, min_h: 2 });
  assert.deepEqual(W.fits(c, 0, 0, grid), [3, 2]);
  const [w, h] = W.fits(c, 99, 99, grid);
  assert.ok(w <= W.MAX_W && h <= W.MAX_H && w * h <= W.MAX_CELLS, `${w}x${h}`);
});

check('the arrow keys step past the core instead of stopping at it', () => {
  const grid = W.gridFor(screen(1280, 800));
  const c = card('a', 8, 3, 2, 2);
  const to = W.step(c, { x: 8, y: 3, w: 2, h: 2 }, -1, 0, grid);
  assert.ok(to.x + to.w <= 4 && to.y === 3, JSON.stringify(to));
  assert.deepEqual(W.step(c, { x: 10, y: 3, w: 2, h: 2 }, 1, 0, grid), { x: 10, y: 3, w: 2, h: 2 }, 'the edge is the edge');
});

check('a phone: four columns above the core, its own places, and the rest are listed', () => {
  const s = screen(390, 844);
  const grid = W.gridFor(s);
  assert.ok(grid.small && grid.columns === 4 && grid.rows >= 2, `${grid.rows} rows`);
  const cards = [card('clock', 9, 0, 3, 2), card('weather', 9, 2, 3, 2), card('list', 9, 4, 3, 4, { min_h: 2 }),
                 card('music', 0, 0, 3, 2, { min_w: 3 })];
  const first = W.arrange(cards, grid);
  assert.deepEqual(first.places.clock, { x: 0, y: 0, w: 2, h: 2 });
  assert.deepEqual(first.places.weather, { x: 2, y: 0, w: 2, h: 2 });
  assert.deepEqual(first.places.music, { x: 0, y: 2, w: 4, h: 1 }, 'as wide as it needs, and one row');
  assert.deepEqual(first.left, ['list']);
  const moved = W.bringUp(cards, 'list', grid);
  const kept = cards.map((c) => { const m = moved.find((one) => one.id === c.id); return m ? { ...c, small: m } : c; });
  const after = W.arrange(kept, grid).places;
  assert.deepEqual({ ...after.list }, { x: 0, y: 0, w: 2, h: 2 });
  nothingTouches(after, grid, 'the phone');
});

check('the conversation fits between the cards beside it', () => {
  const s = screen(1280, 800);
  const grid = W.gridFor(s);
  assert.equal(W.talkRoom({}, grid, s.area, s.viewport).right, 1280, 'nothing beside it');
  const both = W.talkRoom({ a: { x: 9, y: 5, w: 3, h: 3 }, b: { x: 0, y: 5, w: 3, h: 3 } }, grid, s.area, s.viewport);
  const edge = s.area.left + 9 * grid.colPx;
  assert.ok(640 + both.width / 2 <= edge && both.width > 500, JSON.stringify(both));
  assert.ok(both.left > s.area.left + 2.9 * grid.colPx && both.left < s.area.left + 3 * grid.colPx, 'where the left card ends');
  assert.equal(W.talkRoom({ a: { x: 9, y: 0, w: 3, h: 2 } }, grid, s.area, s.viewport).right, 1280, 'high cards are not beside it');
});

check('pixels and cells go both ways', () => {
  const grid = W.gridFor(screen(1280, 800));
  const box = { x: 9, y: 2, w: 3, h: 2 };
  const back = W.toCells(W.pixels(box, grid), grid);
  for (const k of ['x', 'y', 'w', 'h']) assert.ok(Math.abs(back[k] - box[k]) < 1e-9);
});

check('timers count from what the PC said, not from this device\'s clock', () => {
  const pasta = { id: 't', label: 'Pasta timer', kind: 'timer', paused: false, seconds: 300, duration: 600 };
  assert.equal(W.timerText(W.secondsNow(pasta, 28_000)), '4:32');
  assert.equal(W.timerText(W.secondsNow(pasta, 999_000)), '0:00');
  assert.equal(W.secondsNow({ ...pasta, paused: true }, 99_000), 300);
  assert.equal(W.timerText(W.secondsNow({ ...pasta, kind: 'stopwatch', seconds: 3700 }, 23_000)), '1:02:03');
});

check('days and times in words', () => {
  const now = new Date(2026, 11, 18, 14, 0, 0);
  assert.equal(W.daysUntil('2026-12-25', now), 7);
  assert.equal(W.daysUntil('2026-12-18', now), 0);
  assert.equal(W.daysUntil('soon', now), null);
  const local = (d, h, m) => { const at = new Date(2026, 11, d, h, m); return at.toISOString(); };
  assert.equal(W.whenText(local(18, 14, 25), false, now), 'in 25 min');
  assert.equal(W.whenText(local(18, 19, 0), false, now), 'today 7:00 PM');
  assert.equal(W.whenText(local(19, 9, 30), false, now), 'tomorrow 9:30 AM');
  assert.equal(W.whenText(local(21, 0, 0), true, now), 'Monday');
  assert.equal(W.whenText(local(18, 13, 0), false, now), 'now');
});

console.log(`${passed} widget grid checks passed`);
