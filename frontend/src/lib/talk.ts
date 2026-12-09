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
  /** Stop early (talk mode switched off). */
  stopped?: () => boolean;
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
  const { waitMs = 9000, silenceMs = 1100, maxMs = 30000, onLevel, stopped } = options;
  const watch = window.setInterval(() => { if (stopped?.()) bridge.stopListening(); }, 150);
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
}

/** Record one thing said: starts when you speak, ends when you pause. Null if nothing was said. */
export async function listenOnce(options: ListenOptions = {}): Promise<Blob | null> {
  const bridge = native();
  if (bridge) return listenNatively(bridge, options);
  const { waitMs = 9000, silenceMs = 1100, maxMs = 30000, onLevel, stopped, primed = false } = options;
  const source = await microphone();
  const Ctx = window.AudioContext ?? (window as any).webkitAudioContext;
  const context: AudioContext = new Ctx();
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  context.createMediaStreamSource(source).connect(analyser);
  const samples = new Float32Array(analyser.fftSize);

  const type = mimeType();
  const recorder = new MediaRecorder(source, type ? { mimeType: type } : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
  recorder.start(250);

  const started = Date.now();
  let noiseFloor = 0.01;
  let spokeAt = primed ? started : 0;
  let lastVoice = primed ? started : 0;
  const result = await new Promise<boolean>((resolve) => {
    const tick = () => {
      if (stopped?.()) return resolve(false);
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (let i = 0; i < samples.length; i += 1) sum += samples[i] * samples[i];
      const level = Math.sqrt(sum / samples.length);
      onLevel?.(Math.min(1.5, level * 12));
      const now = Date.now();
      // The room's own noise, learned in the first moments, sets the bar.
      if (!spokeAt && now - started < 600) noiseFloor = Math.max(noiseFloor, level);
      const speaking = level > Math.max(0.02, noiseFloor * 2.2);
      if (speaking) {
        if (!spokeAt) spokeAt = now;
        lastVoice = now;
      }
      if (!spokeAt && now - started > waitMs) return resolve(false);
      if (spokeAt && now - lastVoice > silenceMs) return resolve(now - spokeAt > 400);
      if (spokeAt && now - spokeAt > maxMs) return resolve(true);
      window.setTimeout(tick, 60);
    };
    tick();
  });

  await new Promise<void>((done) => { recorder.onstop = () => done(); recorder.stop(); });
  onLevel?.(0);
  void context.close();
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
  const source = await microphone();
  const Ctx = window.AudioContext ?? (window as any).webkitAudioContext;
  const context: AudioContext = new Ctx();
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  context.createMediaStreamSource(source).connect(analyser);
  const samples = new Float32Array(analyser.fftSize);
  const started = Date.now();
  let floor = 0.01;
  let voicedSince = 0;
  let lastVoiced = 0;
  try {
    return await new Promise<boolean>((resolve) => {
      const tick = () => {
        if (options.stopped?.() || !options.speaking()) { resolve(false); return; }
        analyser.getFloatTimeDomainData(samples);
        let sum = 0;
        for (let i = 0; i < samples.length; i += 1) sum += samples[i] * samples[i];
        const level = Math.sqrt(sum / samples.length);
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
    void context.close();
  }
}
