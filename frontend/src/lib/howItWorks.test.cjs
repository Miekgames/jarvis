/**
 * Cases for the drawing of how JARVIS works: nothing runs out of its box or over another one, every line of a
 * request is there for the dot to travel, and the saved picture stands on its own.
 *
 * node howItWorks.test.cjs <path-to-compiled-howItWorks.cjs> <pictures.json>
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');

const D = require(path.resolve(process.argv[2]));
const pictures = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));      // {name: picture}
let passed = 0;
function check(name, fn) {
  try { fn(); passed += 1; }
  catch (error) { console.error(`FAIL: ${name}\n  ${error.message}`); process.exitCode = 1; }
}

const PAINT = D.PRINTED;
const flat = (shapes, out = []) => {
  for (const shape of shapes) {
    if (typeof shape === 'string') continue;
    out.push(shape);
    flat(shape[2] ?? [], out);
  }
  return out;
};
/** Wider than Segoe UI really is, so a line that fits here fits on the screen. */
const wide = (text, size) => text.length * size * 0.53;
const parts = (drawing) => drawing.shapes.filter(([tag, a]) => tag === 'g' && a['data-step']);

for (const [name, picture] of Object.entries(pictures)) {
  for (const tall of [false, true]) {
    const how = `${name}, ${tall ? 'phone' : 'computer'}`;

    check(`${how}: the words stay in their boxes`, () => {
      const drawing = D.draw(picture, tall, PAINT);
      let boxes = 0;
      for (const [, attributes, inside] of parts(drawing)) {
        const box = inside.find(([tag]) => tag === 'rect');
        if (!box) continue;                                // the person is a circle, with the words beside it
        boxes += 1;
        const { x, y, width, height } = box[1];
        for (const [tag, a, text] of inside) {
          if (tag !== 'text') continue;
          const end = a['text-anchor'] === 'end' ? a.x : a.x + wide(text[0], a['font-size']);
          assert.ok(a.x >= x && end <= x + width + 2, `${attributes['data-step']}: “${text[0]}” ends at ${end}, the box at ${x + width}`);
          assert.ok(a.y - a['font-size'] * 0.8 >= y && a.y + 2 <= y + height, `${attributes['data-step']}: “${text[0]}” at ${a.y}, the box ${y} to ${y + height}`);
        }
      }
      assert.strictEqual(boxes, 6 + picture.steps.filter((s) => s.online).length);
    });

    check(`${how}: no box is over another, and all of it is in the picture`, () => {
      const drawing = D.draw(picture, tall, PAINT);
      const boxes = parts(drawing).map(([, , inside]) => inside.find(([tag]) => tag === 'rect')).filter(Boolean).map(([, a]) => a);
      boxes.forEach((a, i) => {
        assert.ok(a.x >= 0 && a.y >= 0 && a.x + a.width <= drawing.width && a.y + a.height <= drawing.height);
        boxes.slice(i + 1).forEach((b) => {
          const apart = a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y;
          assert.ok(apart, `${JSON.stringify(a)} and ${JSON.stringify(b)}`);
        });
      });
    });

    check(`${how}: every request can be followed along the lines`, () => {
      const order = picture.steps.map((s) => s.id);
      const { routes } = D.draw(picture, tall, PAINT);
      for (const example of picture.examples) {
        const way = order.flatMap((id) => D.wayTo(example, id, order));
        for (const { route } of way) assert.ok(routes[route], `${example.id}: no line ${route}`);
        assert.deepStrictEqual(way.filter((w) => !w.back && !w.route.endsWith('-online')).map((w) => w.route),
                               order.slice(1).map((id, i) => `${order[i]}-${id}`));
        // To the internet and back, only where this request uses it.
        assert.deepStrictEqual(way.filter((w) => w.back).map((w) => w.route), example.online.map((id) => `${id}-online`));
      }
      assert.ok(routes['answer-you']);
    });
  }
}

const any = Object.values(pictures)[0];

check('the step being talked about stands out, and one that is not needed is faded and says so', () => {
  const question = any.examples.find((e) => e.id === 'question');
  const drawing = D.draw(any, false, PAINT, { at: 'understand', example: question });
  const cards = parts(drawing).filter(([, a]) => 'data-on' in a);
  assert.deepStrictEqual(cards.filter(([, a]) => a['data-on'] === 1).map(([, a]) => a['data-step']), ['understand']);
  const skipped = cards.find(([, a]) => a['data-step'] === 'do');
  assert.ok(skipped[1].opacity < 1);
  assert.ok(D.asText(skipped).includes('not needed this time'));
});

check('a step that is switched off says that, not that it was not needed', () => {
  const question = any.examples.find((e) => e.id === 'question');
  const says = D.draw(any, false, PAINT, { at: 'check', example: { ...question, off: true } }).shapes.map(D.asText).join('');
  assert.ok(says.includes('switched off here') && !says.includes('not needed'));
});

check('a request that is stopped at the check says so on the steps after it', () => {
  const remove = any.examples.find((e) => e.id === 'delete');
  const says = D.draw(any, false, PAINT, { at: 'check', example: remove }).shapes.map(D.asText).join('');
  assert.ok(says.includes('stopped before this') && says.includes('waits for a yes') && !says.includes('not needed'));
});

check('reading it out: all of it, from where you are, or the request being followed', () => {
  const all = D.aloud(any, null, null);
  assert.deepStrictEqual(all.map((p) => p.at), [null, 'you', 'hear', 'understand', 'check', 'do', 'answer', 'memory', null]);
  assert.strictEqual(all[0].text, any.lead);
  assert.deepStrictEqual(D.aloud(any, null, 'check').map((p) => p.at), ['check', 'do', 'answer', 'memory', null]);
  const email = any.examples.find((e) => e.id === 'email');
  assert.deepStrictEqual(D.aloud(any, email, 'you').map((p) => p.text), any.steps.map((s) => email.steps[s.id]));
});

check('the page is one file that needs nothing else', () => {
  const html = D.page({ ...any, lead: 'Ask <it> & see' });
  assert.ok(html.startsWith('<!doctype html>') && html.trimEnd().endsWith('</html>'));
  assert.ok(html.includes('Ask &lt;it&gt; &amp; see') && !html.includes('undefined') && !html.includes('NaN'));
  assert.ok(!/<script|<link|<img|<image|href=|src=|url\(|@import|var\(|class="how/.test(html));
  assert.strictEqual((html.match(/<svg/g) || []).length, 2);                     // one for a computer, one for a phone
  for (const step of any.steps) assert.ok(html.includes(`<h2>${step.title}</h2>`), step.title);
  // The simple version only.
  for (const step of any.steps) for (const line of step.more) assert.ok(!html.includes(line.slice(0, 30)), line);
});

check('waiting for a yes is written on the step that waits', () => {
  const email = any.examples.find((e) => e.id === 'email');
  const at = (step) => D.draw(any, false, PAINT, { at: step, example: email }).shapes.map(D.asText).join('');
  assert.ok(at('check').includes('waits for a yes'));
  assert.ok(!at('do').includes('waits for a yes'));
});

check('words are kept up long enough to be read out', () => {
  assert.ok(D.readingTime('Yes.') >= 3500);
  const long = any.examples.find((e) => e.id === 'email').steps.check;
  // About three words a second is a comfortable reading-aloud speed.
  assert.ok(D.readingTime(long) >= (long.split(' ').length / 3.3) * 1000);
});

check('lines break between words and lose none', () => {
  const text = 'A program on this PC turns the sound into written words';
  assert.strictEqual(D.wrap(text, 120, 14).join(' '), text);
  assert.ok(D.wrap(text, 120, 14).every((line) => line.length <= Math.floor(120 / (14 * 0.53))));
  assert.deepStrictEqual(D.wrap('', 100, 14), []);
});

check('the saved picture stands on its own', () => {
  const svg = D.poster({ ...any, lead: 'Ask <it> & see "this"' });
  assert.ok(svg.startsWith('<svg xmlns="http://www.w3.org/2000/svg"') && svg.trimEnd().endsWith('</svg>'));
  assert.ok(svg.includes('Ask &lt;it&gt; &amp; see &quot;this&quot;'));
  // Nothing that needs this page: its colours, its classes, or anything from the internet.
  assert.ok(!/var\(|class=|data-step|href|url\(|<script|<image/.test(svg));
  assert.ok(!svg.includes('undefined') && !svg.includes('NaN'));
  for (const step of any.steps) assert.ok(svg.includes(`>${step.title}</text>`), step.title);
});

console.log(`${passed} passed`);
