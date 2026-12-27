/**
 * 3.0 sound effects and ambient sound (the owner: "more sound effects, and ambient sounds, like notification swoosh
 * in but its like subtle").
 *
 * Everything is made here with the Web Audio API -- filtered noise and soft sine tones -- so there's nothing to
 * download, nothing to decode, and nothing that can fail to load. All of it is quiet on purpose: effects peak far
 * below ORION's voice, and the ambient bed sits under everything and ducks away whenever ORION is listening (the
 * PC's microphone mustn't hear it) or talking.
 *
 * The choices are this screen's own (localStorage): a phone and the PC don't have to sound the same.
 */

export type Effect = 'swoosh' | 'unswoosh' | 'pop' | 'send' | 'done' | 'failed' | 'open' | 'close' | 'attention'
  | 'power-up' | 'power-down';

export interface SoundSettings {
  effects: boolean;
  ambient: boolean;
  volume: number;      // 0..1, for both
}

const KEY = 'orion.sounds';
const PC = typeof location !== 'undefined' && /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
// Ambient sound starts on only at the PC itself; elsewhere (a phone in a pocket) it's there to switch on.
const DEFAULTS: SoundSettings = { effects: true, ambient: PC, volume: 0.6 };

export function soundSettings(): SoundSettings {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || '{}');
    return { ...DEFAULTS, ...saved, volume: Math.max(0, Math.min(1, Number(saved.volume ?? DEFAULTS.volume))) };
  } catch {
    return { ...DEFAULTS };
  }
}

export function saveSoundSettings(next: Partial<SoundSettings>): SoundSettings {
  const merged = { ...soundSettings(), ...next };
  try { localStorage.setItem(KEY, JSON.stringify(merged)); } catch { /* private mode: this visit only */ }
  window.dispatchEvent(new CustomEvent('orion:sounds-changed', { detail: merged }));
  return merged;
}

let context: AudioContext | null = null;
let master: GainNode | null = null;
let noise: AudioBuffer | null = null;

function audio(): AudioContext | null {
  if (context && context.state !== 'closed') return context;
  const Ctx = window.AudioContext ?? (window as any).webkitAudioContext;
  if (!Ctx) return null;
  try {
    context = new Ctx();
    master = context.createGain();
    master.gain.value = 1;
    master.connect(context.destination);
  } catch {
    context = null;
  }
  return context;
}

/** Browsers only let sound start after a tap or key: the first one wakes this up. */
export function unlockSounds(): void {
  const ctx = audio();
  if (ctx && ctx.state === 'suspended') void ctx.resume().catch(() => undefined);
}

function noiseBuffer(ctx: AudioContext): AudioBuffer {
  if (noise && noise.sampleRate === ctx.sampleRate) return noise;
  const length = ctx.sampleRate * 2;
  noise = ctx.createBuffer(1, length, ctx.sampleRate);
  const data = noise.getChannelData(0);
  let last = 0;
  for (let i = 0; i < length; i += 1) {          // brownish noise: soft, no hiss
    last = (last + 0.02 * (Math.random() * 2 - 1)) / 1.02;
    data[i] = last * 3.5;
  }
  return noise;
}

/** A breath of filtered noise whose pitch sweeps from `from` to `to` Hz: the swoosh. */
function whoosh(ctx: AudioContext, at: number, length: number, from: number, to: number, peak: number) {
  const source = ctx.createBufferSource();
  source.buffer = noiseBuffer(ctx);
  const band = ctx.createBiquadFilter();
  band.type = 'bandpass';
  band.Q.value = 1.4;
  band.frequency.setValueAtTime(from, at);
  band.frequency.exponentialRampToValueAtTime(to, at + length);
  const gain = ctx.createGain();
  gain.gain.setValueAtTime(0.0001, at);
  gain.gain.exponentialRampToValueAtTime(peak, at + length * 0.45);
  gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
  source.connect(band).connect(gain).connect(master!);
  source.start(at, Math.random() * 1.5);
  source.stop(at + length + 0.05);
}

/** A soft sine note with a quick rise and a gentle fade. */
function note(ctx: AudioContext, at: number, frequency: number, length: number, peak: number, glideTo?: number) {
  const tone = ctx.createOscillator();
  tone.type = 'sine';
  tone.frequency.setValueAtTime(frequency, at);
  if (glideTo) tone.frequency.exponentialRampToValueAtTime(glideTo, at + length);
  const gain = ctx.createGain();
  gain.gain.setValueAtTime(0.0001, at);
  gain.gain.exponentialRampToValueAtTime(peak, at + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
  tone.connect(gain).connect(master!);
  tone.start(at);
  tone.stop(at + length + 0.05);
}

const lastPlayed: Partial<Record<Effect, number>> = {};

/** Plays one effect, if effects are on here. The same effect twice within a moment is one. */
export function play(effect: Effect): void {
  const settings = soundSettings();
  if (!settings.effects || settings.volume <= 0 || document.hidden) return;
  const now = Date.now();
  if (now - (lastPlayed[effect] ?? 0) < 250) return;
  lastPlayed[effect] = now;
  const ctx = audio();
  if (!ctx || ctx.state !== 'running' || !master) return;
  const v = settings.volume;
  const at = ctx.currentTime + 0.01;
  switch (effect) {
    case 'swoosh':        // a notice slides in
      whoosh(ctx, at, 0.32, 380, 2400, 0.26 * v);
      break;
    case 'unswoosh':      // and goes
      whoosh(ctx, at, 0.26, 1800, 420, 0.15 * v);
      break;
    case 'pop':           // a reply arrives
      note(ctx, at, 880, 0.12, 0.045 * v, 1180);
      break;
    case 'send':          // what you said is on its way
      whoosh(ctx, at, 0.18, 700, 3000, 0.2 * v);
      break;
    case 'done':          // a task finished
      note(ctx, at, 784, 0.22, 0.045 * v);
      note(ctx, at + 0.11, 1175, 0.34, 0.04 * v);
      break;
    case 'failed':        // a task didn't
      note(ctx, at, 330, 0.3, 0.04 * v, 247);
      break;
    case 'open':          // a panel opens
      whoosh(ctx, at, 0.16, 900, 2200, 0.13 * v);
      note(ctx, at + 0.02, 1320, 0.06, 0.012 * v);
      break;
    case 'close':
      whoosh(ctx, at, 0.14, 1600, 600, 0.1 * v);
      break;
    case 'attention':     // ORION needs your OK
      note(ctx, at, 988, 0.12, 0.04 * v);
      note(ctx, at + 0.16, 988, 0.16, 0.035 * v);
      break;
    case 'power-up':      // camera mode on
      note(ctx, at, 220, 0.55, 0.03 * v, 660);
      whoosh(ctx, at + 0.05, 0.5, 300, 2600, 0.16 * v);
      break;
    case 'power-down':
      note(ctx, at, 520, 0.45, 0.025 * v, 180);
      break;
  }
}

// -- the ambient bed ----------------------------------------------------------------------------------------------
let bed: { gain: GainNode; stop: () => void } | null = null;
let ducked = false;
const AMBIENT_LEVEL = 0.009;      // under everything: a room tone, not music

function bedLevel(): number {
  const settings = soundSettings();
  return ducked ? 0.0001 : Math.max(0.0001, AMBIENT_LEVEL * settings.volume);
}

/** The ambient bed on or off, following the setting (and whether there's sound at all yet). */
export function ambient(on: boolean): void {
  const ctx = audio();
  if (!on || !soundSettings().ambient) {
    if (bed && ctx) {
      const old = bed;
      bed = null;
      old.gain.gain.cancelScheduledValues(ctx.currentTime);
      old.gain.gain.setTargetAtTime(0.0001, ctx.currentTime, 0.6);
      window.setTimeout(old.stop, 3000);
    }
    return;
  }
  if (bed || !ctx || ctx.state !== 'running' || !master) return;
  const gain = ctx.createGain();
  gain.gain.value = 0.0001;
  gain.connect(master);
  // A low, slowly breathing hum: two soft tones a fifth apart, a little apart from each other, and a filtered hush.
  const tones = [55, 82.4, 110.3].map((frequency, i) => {
    const tone = ctx.createOscillator();
    tone.type = 'sine';
    tone.frequency.value = frequency;
    tone.detune.value = (i - 1) * 4;
    const level = ctx.createGain();
    level.gain.value = i === 2 ? 0.25 : 0.6;
    tone.connect(level).connect(gain);
    tone.start();
    return tone;
  });
  const hush = ctx.createBufferSource();
  hush.buffer = noiseBuffer(ctx);
  hush.loop = true;
  const low = ctx.createBiquadFilter();
  low.type = 'lowpass';
  low.frequency.value = 320;
  const hushLevel = ctx.createGain();
  hushLevel.gain.value = 0.5;
  hush.connect(low).connect(hushLevel).connect(gain);
  hush.start();
  const breath = ctx.createOscillator();         // the whole bed swells and settles, about every twelve seconds
  breath.frequency.value = 0.08;
  const depth = ctx.createGain();
  depth.gain.value = 0.25;
  breath.connect(depth).connect(hushLevel.gain);
  breath.start();
  gain.gain.setTargetAtTime(bedLevel(), ctx.currentTime, 2.5);     // fades in over a few seconds
  bed = {
    gain,
    stop: () => {
      [...tones, breath].forEach((node) => { try { node.stop(); } catch { /* already */ } });
      try { hush.stop(); } catch { /* already */ }
      gain.disconnect();
    },
  };
}

/** While ORION listens or talks the bed steps out of the way, and back afterwards. */
export function duckAmbient(down: boolean): void {
  ducked = down;
  const ctx = context;
  if (!bed || !ctx) return;
  bed.gain.gain.cancelScheduledValues(ctx.currentTime);
  bed.gain.gain.setTargetAtTime(bedLevel(), ctx.currentTime, down ? 0.08 : 1.2);
}
