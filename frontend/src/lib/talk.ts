/**
 * Talk mode: a spoken conversation that works in any browser, phones included.
 *
 * The browser's own speech recognition is missing or unreliable on phones
 * (an iPhone home-screen app has none at all). This records what you say
 * with the microphone, notices when you stop talking, and has JARVIS's own
 * Whisper -- on the PC, not a cloud service -- write it down. The reply is
 * spoken, and then it listens again: a conversation, not a button per line.
 *
 * Phones only allow the microphone on an https page; `secureOrWhy` says so
 * plainly instead of failing silently.
 */
import { api } from './api';

export interface ListenOptions {
  /** Give up if nothing is said for this long. */
  waitMs?: number;
  /** A pause this long ends what you're saying. */
  silenceMs?: number;
  /** The longest single thing you can say. */
  maxMs?: number;
  onLevel?: (level: number) => void;
  /** Stop early (talk mode switched off): what was said is dropped. */
  stopped?: () => boolean;
  /** They tapped again because they've finished: what was said is kept. */
  finished?: () => boolean;
  /** This browser won't say how loud it is, so it can't tell when they stop: they have to tap. */
  onNoMeter?: () => void;
  /** Already talking (they spoke over JARVIS): don't wait to start, and don't learn their voice as the room's noise. */
  primed?: boolean;
}

/**
 * The JARVIS iPhone app (ios/, 2.0 stage 8) records natively: iOS won't give a
 * plain-http page the microphone, but it gives the app one.
 */
interface NativeListen {
  listenOnce: (options: { waitMs: number; silenceMs: number; maxMs: number },
               onLevel: (level: number) => void) => Promise<{ base64: string; mime?: string } | null>;
  stopListening: () => void;
  /** App 1.1 on: stop, and keep what was said. */
  finishListening?: () => void;
}

function native(): NativeListen | null {
  const bridge = (window as any).JarvisNative;
  return bridge && typeof bridge.listenOnce === 'function' ? bridge as NativeListen : null;
}

/** Can this screen record at all (a browser's own recorder, or the iPhone app's)? */
export function canRecord(): boolean {
  return !!native() || (!!(window as any).MediaRecorder && !!navigator.mediaDevices?.getUserMedia);
}

async function listenNatively(bridge: NativeListen, options: ListenOptions): Promise<Blob | null> {
  const { waitMs = 9000, silenceMs = 1100, maxMs = 30000, onLevel, stopped, finished } = options;
  const watch = window.setInterval(() => {
    if (stopped?.()) bridge.stopListening();
    else if (finished?.()) bridge.finishListening?.();            // an older app waits for the pause instead
  }, 150);
  try {
    const got = await bridge.listenOnce({ waitMs, silenceMs, maxMs },
                                        (level) => onLevel?.(Math.min(1.5, level * 12)));
    if (!got?.base64) return null;
    const raw = atob(got.base64);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
    return new Blob([bytes], { type: got.mime || 'audio/mp4' });
  } finally {
    window.clearInterval(watch);
    onLevel?.(0);
  }
}

/** A phone or tablet: something held, with no mouse. */
export function isHandheld(): boolean {
  return !!native() || !!window.matchMedia?.('(pointer: coarse)').matches;
}

export function secureOrWhy(): string {
  if (window.isSecureContext || native()) return '';
  return 'Phones only allow the microphone on an https address, and this page is plain http. '
       + 'On your computer, say “set up https for my phone” (it needs HTTPS Certificates turned '
       + 'on in your Tailscale admin console first), then open the https address it gives you. '
       + 'Until then, Discord calls and voice messages work from the phone.';
}

function mimeType(): string {
  const options = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
  return options.find((type) => (window as any).MediaRecorder?.isTypeSupported?.(type)) ?? '';
}

let stream: MediaStream | null = null;

export async function microphone(): Promise<MediaStream> {
  if (stream && stream.getAudioTracks().some((t) => t.readyState === 'live')) return stream;
  stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  return stream;
}

export function releaseMicrophone() {
  native()?.stopListening();
  stream?.getTracks().forEach((track) => track.stop());
  stream = null;
  if (audio && audio.state !== 'closed') void audio.close().catch(() => undefined);
  audio = null;
}

/**
 * Has someone started talking, and have they finished? Told the microphone's level about 16 times a second.
 *
 * The room's own noise is the quiet end of the last three seconds, so talking the moment the button is
 * pressed still counts: it used to be the loudest of the first half second, and whoever spoke straight away
 * was taken for the room and never heard.
 *
 * How loud counts as talking goes by the person (2.5.1): a seventh of how loud they've been, so someone
 * speaking softly, or with the phone on the table, is heard, and the end of a loud sentence is still the end.
 */
export class SpeechWatch {
  private recent: number[] = [];
  private voiced: boolean[] = [];
  private started = 0;
  private spokeAt = 0;
  private lastVoice = 0;

  constructor(private readonly limits: { waitMs: number; silenceMs: number; maxMs: number }, private readonly primed = false) {}

  get spoke() { return this.spokeAt > 0; }

  feed(level: number, now: number): 'listening' | 'done' | 'nothing' {
    if (!this.started) {
      this.started = now;
      if (this.primed) { this.spokeAt = now; this.lastVoice = now; }
    }
    this.recent.push(level);
    if (this.recent.length > 50) this.recent.shift();
    const sorted = [...this.recent].sort((a, b) => a - b);
    const room = sorted[Math.floor(sorted.length * 0.1)];
    const loud = sorted[Math.floor(sorted.length * 0.9)];
    const voice = level > Math.max(0.005, room * 2.5, loud * 0.15);
    this.voiced.push(voice);
    if (this.voiced.length > 8) this.voiced.shift();
    // Three of the last eight: a word, not the tap on the button.
    if (!this.spokeAt && this.voiced.filter(Boolean).length >= 3) { this.spokeAt = now; this.lastVoice = now; }
    if (voice && this.spokeAt) this.lastVoice = now;
    if (!this.spokeAt) return now - this.started > this.limits.waitMs ? 'nothing' : 'listening';
    return now - this.lastVoice > this.limits.silenceMs || now - this.spokeAt > this.limits.maxMs ? 'done' : 'listening';
  }
}

/**
 * The one audio context used to hear how loud it is. An iPhone only lets it run when it was made in the tap
 * itself, so `wakeAudio` is called first thing; made later it stays asleep and hears silence for ever.
 */
let audio: AudioContext | null = null;

export function wakeAudio(): void {
  if (native()) return;
  const Ctx = window.AudioContext ?? (window as any).webkitAudioContext;
  if (!Ctx) return;
  if (!audio || audio.state === 'closed') audio = new Ctx();
  void audio!.resume().catch(() => { /* tried again once the microphone is open */ });
}

/** A level meter on the microphone, or null when this browser won't run one. */
async function meter(source: MediaStream): Promise<{ level: () => number; stop: () => void } | null> {
  wakeAudio();
  const context = audio;
  if (!context) return null;
  await Promise.race([context.resume().catch(() => undefined), new Promise((r) => window.setTimeout(r, 700))]);
  if (context.state !== 'running') return null;
  const input = context.createMediaStreamSource(source);
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  const silent = context.createGain();
  silent.gain.value = 0;                           // Safari only runs what leads to the speakers
  input.connect(analyser);
  analyser.connect(silent);
  silent.connect(context.destination);
  const samples = new Float32Array(analyser.fftSize);
  return {
    level: () => {
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (let i = 0; i < samples.length; i += 1) sum += samples[i] * samples[i];
      return Math.sqrt(sum / samples.length);
    },
    stop: () => { input.disconnect(); analyser.disconnect(); silent.disconnect(); },
  };
}

/** Record one thing said: starts when you speak, ends when you pause (or tap again). Null if nothing was said. */
export async function listenOnce(options: ListenOptions = {}): Promise<Blob | null> {
  const bridge = native();
  if (bridge) return listenNatively(bridge, options);
  const { waitMs = 9000, silenceMs = 1100, maxMs = 30000, onLevel, stopped, finished, onNoMeter, primed = false } = options;
  const source = await microphone();
  const type = mimeType();
  const recorder = new MediaRecorder(source, type ? { mimeType: type } : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
  recorder.start(250);
  const ear = await meter(source);
  if (!ear) onNoMeter?.();                          // can't tell when they stop: until they tap, or the longest it can be

  const started = Date.now();
  const watch = new SpeechWatch({ waitMs, silenceMs, maxMs }, primed);
  const result = await new Promise<boolean>((resolve) => {
    const tick = () => {
      if (stopped?.()) return resolve(false);
      const now = Date.now();
      if (finished?.()) return resolve(now - started > 300);
      if (ear) {
        const level = ear.level();
        onLevel?.(Math.min(1.5, level * 12));
        const heard = watch.feed(level, now);
        if (heard !== 'listening') return resolve(heard === 'done');
      } else if (now - started > maxMs) return resolve(true);
      window.setTimeout(tick, 60);
    };
    tick();
  });

  await new Promise<void>((done) => { recorder.onstop = () => done(); recorder.stop(); });
  onLevel?.(0);
  ear?.stop();
  if (!result || !chunks.length) return null;
  return new Blob(chunks, { type: recorder.mimeType || type || 'audio/webm' });
}

/** What was said, written down by JARVIS's Whisper on the PC. */
export async function transcribe(audio: Blob): Promise<string> {
  const extension = audio.type.includes('mp4') ? 'mp4' : audio.type.includes('ogg') ? 'ogg' : 'webm';
  const response = await api.raw('/voice/transcribe', {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': `speech.${extension}` },
    body: audio,
  });
  if (!response.ok) throw new Error((await response.text()).slice(0, 200) || 'Transcription failed.');
  const body = await response.json();
  return String(body.text ?? '').trim();
}

/** Said to end a conversation rather than to JARVIS. */
export function endsTalk(text: string): boolean {
  return /^(?:(?:ok(?:ay)?|thanks?|thank\s+you)[,.]?\s+)?(?:stop\s+(?:listening|talking)|that'?s\s+(?:all|it)|goodbye|bye|i'?m\s+done|end\s+(?:the\s+)?conversation)[.!]?$/i
    .test(text.trim());
}

/**
 * While JARVIS is answering in talk mode: has the owner started talking over it? (2.0)
 *
 * The microphone is opened with echo cancellation, which takes most of JARVIS's own
 * voice back out. What's left is judged against the level heard in the first moments
 * of the reply, and only a voice that keeps going (about 0.4 s) counts: a cough, a
 * door or a word of agreement doesn't cut it off. The iPhone app records natively and
 * has no live level here, so it isn't offered there.
 */
export async function waitForBargeIn(options: { speaking: () => boolean; stopped?: () => boolean }): Promise<boolean> {
  if (native()) return false;
  const ear = await meter(await microphone());
  if (!ear) return false;
  const started = Date.now();
  let floor = 0.01;
  let voicedSince = 0;
  let lastVoiced = 0;
  try {
    return await new Promise<boolean>((resolve) => {
      const tick = () => {
        if (options.stopped?.() || !options.speaking()) { resolve(false); return; }
        const level = ear.level();
        const now = Date.now();
        if (now - started < 700) {
          floor = Math.max(floor, level);               // JARVIS's own voice, as it leaks back
        } else if (level > Math.max(0.045, floor * 2.5)) {
          if (!voicedSince || now - lastVoiced > 150) voicedSince = now;
          lastVoiced = now;
          if (now - voicedSince >= 400) { resolve(true); return; }
        }
        window.setTimeout(tick, 50);
      };
      tick();
    });
  } finally {
    ear.stop();
  }
}
