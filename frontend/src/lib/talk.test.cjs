// Run by tests/test_phone_mic.py against the real talk.ts (bundled): when someone has started and stopped
// talking, and listenOnce with a browser that will and won't say how loud it is.
const assert = require('assert');

global.window = global;
window.location = { origin: 'http://x', hostname: 'x', protocol: 'http:' };
window.isSecureContext = true;

// Two sentences said by a computer voice in a quiet room, as the microphone's level every 60 ms.
const SAID = {
  long: { end: 5070, levels: [.035, .072, .061, .109, .111, .076, .033, .073, .083, .011, .025, .016, .017, .095, .124, .091, .013, .049, .011, .08, .082, .01, .064, .049, .005, .013, .057, .051, .1, .092, .084, .071, .013, .048, .006, .046, .081, .094, .054, .037, .032, .004, .004, .004, .004, .004, .004, .004, .012, .079, .032, .037, .059, .034, .015, .062, .097, .085, .011, .008, .06, .042, .047, .059, .011, .033, .005, .058, .045, .1, .068, .037, .056, .068, .102, .015, .049, .058, .037, .046, .05, .018, .036, .007, .005, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004] },
  short: { end: 807, levels: [.004, .004, .004, .006, .067, .11, .071, .008, .017, .065, .09, .048, .005, .006, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004, .004] },
};

let contextState = 'running';
const level = { now: 0 };
class FakeContext {
  constructor() { this.state = contextState === 'running' ? 'running' : 'suspended'; }
  resume() { return Promise.resolve(); }
  close() { this.state = 'closed'; return Promise.resolve(); }
  createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
  createGain() { return { gain: { value: 1 }, connect() {}, disconnect() {} }; }
  createAnalyser() {
    return { fftSize: 0, connect() {}, disconnect() {}, getFloatTimeDomainData: (a) => a.fill(level.now) };
  }
}
window.AudioContext = FakeContext;
class FakeRecorder {
  static isTypeSupported(type) { return type === 'audio/mp4'; }
  constructor(_stream, options) { this.mimeType = options?.mimeType ?? ''; }
  start() { this.timer = setInterval(() => this.ondataavailable({ data: new Blob(['sound']) }), 50); }
  stop() { clearInterval(this.timer); setTimeout(() => this.onstop(), 0); }
}
window.MediaRecorder = FakeRecorder;
const track = { readyState: 'live', stop() { this.readyState = 'ended'; } };
Object.defineProperty(globalThis, 'navigator', {
  configurable: true,
  value: { mediaDevices: { getUserMedia: async () => { track.readyState = 'live'; return { getAudioTracks: () => [track], getTracks: () => [track] }; } } },
});

const { SpeechWatch, listenOnce, releaseMicrophone, wakeAudio } = require(process.argv[2]);

function heard(levels, primed = false, limits = { waitMs: 9000, silenceMs: 1100, maxMs: 30000 }) {
  const watch = new SpeechWatch(limits, primed);
  for (let i = 0; i < levels.length; i += 1) {
    const state = watch.feed(levels[i], 1000 + i * 60);
    if (state !== 'listening') return [state, i * 60];
  }
  return ['listening', levels.length * 60];
}
const quiet = (n, by = 0.003) => Array.from({ length: n }, (_, i) => by + (i % 3) * 0.0005);

(async () => {
  for (const [name, { end, levels }] of Object.entries(SAID)) {
    for (const wait of [0, 4, 40]) {           // straight away, a quarter of a second, two and a half seconds
      const [state, at] = heard([...quiet(wait), ...levels, ...quiet(40)]);
      assert.strictEqual(state, 'done', `${name} after ${wait}`);
      assert.ok(at > end + wait * 60 - 200, `${name} cut off at ${at}`);
      assert.ok(at < end + wait * 60 + 1800, `${name} only ended at ${at}`);
    }
  }
  // The same two, said at an eighth of that loudness: someone across the room, or the phone on the table (2.5.1).
  for (const [name, { end, levels }] of Object.entries(SAID)) {
    for (const wait of [0, 40]) {
      const soft = levels.map((l) => Math.max(0.0015, l / 8));
      const [state, at] = heard([...quiet(wait, 0.001), ...soft, ...quiet(40, 0.001)]);
      assert.strictEqual(state, 'done', `${name}, softly, after ${wait}`);
      assert.ok(at > end + wait * 60 - 400, `${name}, softly, cut off at ${at}`);
    }
  }
  // Someone moving about at the level a soft voice has doesn't keep it open after a normal one.
  const rustle = Array.from({ length: 60 }, (_, i) => (i % 5 ? 0.003 : 0.009));
  assert.ok(heard([...SAID.short.levels.slice(0, 13), ...rustle])[1] < 3200);
  assert.strictEqual(heard(quiet(200))[0], 'nothing');
  assert.strictEqual(heard(quiet(200, 0.03))[0], 'nothing');                        // a fan
  assert.strictEqual(heard([0.2, 0.1, ...quiet(200)])[0], 'nothing');                // the tap on the button
  assert.strictEqual(heard(quiet(30), true)[0], 'done');                              // already talking
  const on = Array.from({ length: 700 }, (_, i) => (i % 4 ? 0.1 : 0.01));
  assert.deepStrictEqual(heard(on)[0], 'done');                                       // the longest it can be

  // A browser that gives levels: ends by itself at the pause.
  wakeAudio();
  level.now = 0.002;
  const talking = setTimeout(() => { level.now = 0.2; }, 250);
  const pausing = setTimeout(() => { level.now = 0.002; }, 900);
  const got = await listenOnce({ silenceMs: 300, waitMs: 3000 });
  clearTimeout(talking); clearTimeout(pausing);
  assert.ok(got && got.size > 0 && got.type === 'audio/mp4');

  // Nobody talks: nothing is sent.
  assert.strictEqual(await listenOnce({ waitMs: 300 }), null);
  releaseMicrophone();
  assert.strictEqual(track.readyState, 'ended');

  // An iPhone that keeps the meter asleep: it says so, and a second tap sends what was said.
  contextState = 'suspended';
  let told = false;
  let tapped = false;
  setTimeout(() => { tapped = true; }, 1300);
  const kept = await listenOnce({ onNoMeter: () => { told = true; }, finished: () => tapped });
  assert.ok(told && kept && kept.size > 0);
  // Switched off instead: dropped.
  assert.strictEqual(await listenOnce({ stopped: () => true }), null);
  releaseMicrophone();

  // The iPhone app: its own recorder, finished by the second tap where the app knows how.
  let finish;
  window.JarvisNative = {
    listenOnce: () => new Promise((resolve) => { finish = () => resolve({ base64: 'c291bmQ=', mime: 'audio/mp4' }); }),
    stopListening() {}, finishListening() { finish(); },
  };
  const app = await listenOnce({ finished: () => true });
  assert.strictEqual(app.size, 5);
  console.log('passed');
  process.exit(0);
})().catch((error) => { console.error(error); process.exit(1); });
