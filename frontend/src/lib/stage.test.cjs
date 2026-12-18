/**
 * Cases for the screen's states, with a fake clock: idle -> working -> dashboard -> idle, job cards built
 * only from the job's own events, finished cards leaving, chips, and the card's small readouts.
 *
 * node stage.test.cjs <path-to-compiled-stage.js>
 */
const assert = require('assert');
const path = require('path');
const S = require(path.resolve(process.argv[2]));

let passed = 0;
function check(name, fn) {
  try { fn(); passed += 1; }
  catch (error) { console.error(`FAIL: ${name}\n  ${error.message}`); process.exitCode = 1; }
}

const T0 = Date.parse('2026-12-17T21:30:00Z');
const task = (extra = {}) => ({ id: 't1', name: 'Researching: the state of VR', type: 'long_research',
                                status: 'running', progress: 0.02, current_step: 'Starting research agent',
                                created_at: new Date(T0).toISOString(), started_at: new Date(T0).toISOString(),
                                ...extra });
const ev = (type, data) => ({ type, data });
const board = { id: 'b1', title: 'state of VR', kind: 'research', task_id: 't1',
                panels: [{ id: 'p1', kind: 'text', header: 'RESEARCH // THE ANSWER', title: 'The answer', body: 'x' }] };

/** Plays events through the reducer the way the store does, returning the jobs after each. */
function play(events, start = []) {
  return events.reduce((works, [type, data, at]) => S.reduceWork(works, ev(type, data), at), start);
}

check('nothing going on: idle, core in the middle', () => {
  assert.strictEqual(S.stageMode([], null, T0), 'idle');
  assert.strictEqual(S.corePlace('idle', false), 'center');
});

check('a job starting: working, core to the corner, a card with its name', () => {
  const works = play([['task.started', task(), T0 + 500]]);
  assert.strictEqual(works.length, 1);
  const [w] = works;
  assert.strictEqual(w.kind, 'RESEARCH');
  assert.strictEqual(w.title, 'the state of VR');
  assert.strictEqual(w.step, 'Starting research agent');
  assert.strictEqual(w.state, 'active');
  assert.strictEqual(w.startedAt, T0);
  assert.deepStrictEqual(w.counts, { blocks: null, sources: null }, 'no counts until the job reports them');
  assert.strictEqual(S.stageMode(works, null, T0 + 500), 'working');
  assert.strictEqual(S.corePlace('working', false), 'corner');
});

check('progress updates the step, the bar and the live counts', () => {
  let works = play([['task.started', task(), T0]]);
  works = play([['task.progress', { id: 't1', progress: 0.3, current_step: 'Reading roadtovr.com',
                                    counts: { blocks: 3, sources: 5 } }, T0 + 4000]], works);
  assert.strictEqual(works[0].step, 'Reading roadtovr.com');
  assert.strictEqual(works[0].progress, 0.3);
  assert.deepStrictEqual(works[0].counts, { blocks: 3, sources: 5 });
  works = play([['task.progress', { id: 't1', progress: 0.4, current_step: 'Searching: VR sales' }, T0 + 6000]], works);
  assert.deepStrictEqual(works[0].counts, { blocks: 3, sources: 5 }, 'a progress with no counts keeps the last ones');
});

check('counts that are not real numbers are ignored', () => {
  let works = play([['task.started', task(), T0]]);
  works = play([['task.progress', { id: 't1', progress: 0.2, counts: { blocks: -1, sources: 'lots' } }, T0 + 1]], works);
  assert.deepStrictEqual(works[0].counts, { blocks: null, sources: null });
});

check('progress for a job never seen is not invented into a card', () => {
  assert.deepStrictEqual(play([['task.progress', { id: 'other', progress: 0.5 }, T0]]), []);
  assert.deepStrictEqual(play([['task.completed', { id: 'other' }, T0]]), []);
});

check('a queued job gets no card until it runs', () => {
  assert.deepStrictEqual(play([['task.created', task({ status: 'queued' }), T0]]), []);
  assert.strictEqual(play([['task.created', task(), T0]]).length, 1);
});

check('paused and resumed', () => {
  let works = play([['task.started', task(), T0], ['task.paused', { id: 't1' }, T0 + 10]]);
  assert.strictEqual(works[0].state, 'paused');
  works = play([['task.resumed', task({ progress: 0.5 }), T0 + 20]], works);
  assert.strictEqual(works[0].state, 'active');
});

check('done: the card says so, lingers a moment, then goes and the core returns', () => {
  const end = T0 + 60_000;
  const works = play([['task.started', task(), T0], ['task.completed', task({ status: 'completed' }), end]]);
  assert.strictEqual(works[0].state, 'done');
  assert.strictEqual(works[0].progress, 1);
  assert.strictEqual(S.stageMode(works, null, end + 1000), 'working', 'still showing "done" for a moment');
  assert.strictEqual(S.stageMode(works, null, end + S.LINGER_MS + 1), 'idle');
  assert.deepStrictEqual(S.prune(works, end + S.LINGER_MS + 1), []);
});

check('failed and stopped say which', () => {
  const failed = play([['task.started', task(), T0], ['task.failed', { id: 't1', error: 'no internet' }, T0 + 5]]);
  assert.strictEqual(failed[0].state, 'failed');
  assert.strictEqual(failed[0].step, 'Failed: no internet');
  const stopped = play([['task.started', task(), T0], ['task.cancelled', { id: 't1' }, T0 + 5]]);
  assert.strictEqual(stopped[0].step, 'Stopped');
});

check('results arriving: dashboard, core stays in the corner', () => {
  const works = play([['task.started', task(), T0], ['task.completed', task(), T0 + 1000]]);
  assert.strictEqual(S.stageMode(works, board, T0 + 1500), 'dashboard');
  assert.strictEqual(S.stageMode([], board, T0 + 99_999), 'dashboard', 'the board stays until cleared');
  assert.strictEqual(S.corePlace('dashboard', false), 'corner');
});

check('an empty board is not a dashboard', () => {
  assert.strictEqual(S.stageMode([], { ...board, panels: [] }, T0), 'idle');
});

check('CLEAR VIEW: board gone and cards chipped -> idle, core back in the middle', () => {
  const works = play([['task.started', task(), T0]]);
  const chipped = works.map((w) => w.id);
  const shown = works.filter((w) => !chipped.includes(w.id));
  assert.strictEqual(S.stageMode(shown, null, T0 + 10), 'idle');
  assert.strictEqual(S.corePlace(S.stageMode(shown, null, T0 + 10), false), 'center');
});

check('the camera keeps the core in the corner even when idle', () => {
  assert.strictEqual(S.corePlace('idle', true), 'corner');
});

check('quick research shows a card from its own progress, then finishes', () => {
  let works = play([['research.progress', { id: 'res_1', question: 'best budget 3D printers', step: 'Searching: best budget 3D printers',
                                            progress: 0.1, counts: { blocks: 0, sources: 0 } }, T0]]);
  assert.strictEqual(works[0].kind, 'RESEARCH');
  assert.strictEqual(works[0].title, 'best budget 3D printers');
  assert.deepStrictEqual(works[0].counts, { blocks: 0, sources: 0 });
  works = play([['research.completed', { id: 'res_1', sources: 7 }, T0 + 30_000]], works);
  assert.strictEqual(works[0].state, 'done');
  assert.strictEqual(works[0].counts.sources, 7);
});

check('quick research that goes quiet is dropped after a while (it has no "failed" if the page missed it)', () => {
  const works = play([['research.progress', { id: 'res_2', question: 'x', step: 'Reading a.com', progress: 0.3 }, T0]]);
  assert.strictEqual(S.prune(works, T0 + S.STALE_MS - 1).length, 1);
  assert.strictEqual(S.prune(works, T0 + S.STALE_MS + 1).length, 0);
});

check('a long job is never dropped for going quiet', () => {
  const works = play([['task.started', task(), T0]]);
  assert.strictEqual(S.prune(works, T0 + 10 * S.STALE_MS).length, 1);
});

check('jobs running when the page opens get their cards', () => {
  const tasks = [task(), task({ id: 't2', status: 'paused', name: 'Build: the site', type: 'claude_code' }),
                 task({ id: 't3', status: 'completed' }), task({ id: 't4', status: 'queued' })];
  const works = S.seedFromTasks([], tasks, T0 + 5);
  assert.deepStrictEqual(works.map((w) => [w.id, w.state, w.kind]), [['t1', 'active', 'RESEARCH'], ['t2', 'paused', 'BUILD']]);
  assert.strictEqual(S.seedFromTasks(works, tasks, T0 + 6), works, 'seeding twice adds nothing');
});

check('the big card is the newest job still going', () => {
  let works = play([['task.started', task(), T0], ['task.started', task({ id: 't2', started_at: new Date(T0 + 9000).toISOString() }), T0 + 9000]]);
  assert.strictEqual(S.primary(works).id, 't2');
  works = play([['task.completed', { id: 't2' }, T0 + 10_000]], works);
  assert.strictEqual(S.primary(works).id, 't1', 'a running job beats one that just ended');
  assert.strictEqual(S.primary([]), null);
});

check('the elapsed timer', () => {
  assert.strictEqual(S.clockText(4_200), '00:04');
  assert.strictEqual(S.clockText(12 * 60_000 + 30_000), '12:30');
  assert.strictEqual(S.clockText(3_723_000), '1:02:03');
  assert.strictEqual(S.clockText(-50), '00:00');
});

check('"added" line', () => {
  assert.strictEqual(S.addedText(5_000), 'ADDED JUST NOW');
  assert.strictEqual(S.addedText(3 * 60_000), 'ADDED 3 MIN AGO');
  assert.strictEqual(S.addedText(2 * 3_600_000), 'ADDED 2 H AGO');
});

check('the hex tag is short and the same for the same job', () => {
  assert.match(S.hexId('t1'), /^0x[0-9A-F]{4}$/);
  assert.strictEqual(S.hexId('t1'), S.hexId('t1'));
  assert.notStrictEqual(S.hexId('t1'), S.hexId('t2'));
});

check('kinds and titles', () => {
  assert.strictEqual(S.kindOf('long_research'), 'RESEARCH');
  assert.strictEqual(S.kindOf('claude_code'), 'BUILD');
  assert.strictEqual(S.kindOf('backup'), 'TASK');
  assert.strictEqual(S.titleOf('Researching: “state of VR”'), 'state of VR');
  assert.strictEqual(S.titleOf(''), 'Working');
});

check('long panel text pages between sentences, and nothing is lost', () => {
  const text = Array.from({ length: 12 }, (_, i) => `Sentence number ${i} says something useful here.`).join(' ');
  const pages = S.pageText(text, 150);
  assert.ok(pages.length > 1);
  assert.ok(pages.every((p) => p.length <= 150));
  assert.ok(pages.every((p) => /[.!?]$/.test(p)), 'each page ends at a sentence');
  assert.strictEqual(pages.join(' ').replace(/\s+/g, ' '), text);
  assert.deepStrictEqual(S.pageText('short'), ['short']);
});

check('the loose layout is small and steady; tidy is square', () => {
  const a = S.scatter(3, 'b1');
  assert.deepStrictEqual(a, S.scatter(3, 'b1'), 'the same board lands the same way every time');
  for (let i = 0; i < 20; i += 1) {
    const s = S.scatter(i, 'b1');
    assert.ok(Math.abs(s.dx) <= 18 && Math.abs(s.dy) <= 14 && Math.abs(s.rot) <= 1.8);
  }
});

check('bars are measured against the longest', () => {
  assert.deepStrictEqual(S.barScale([{ label: 'a', value: 4 }, { label: 'b', value: 2 }, { label: 'c', value: 0 }]), [1, 0.5, 0]);
  assert.deepStrictEqual(S.barScale([]), []);
});

console.log(`${passed} passed`);
