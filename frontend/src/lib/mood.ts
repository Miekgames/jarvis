/**
 * The time-of-day mood on screen: how fast the core's rings turn, how bright it glows, how slowly it
 * breathes, how lazily the particles drift and how gently cards come in.
 *
 * The mood itself comes from the PC (GET /api/mood: the PC's clock, or the one the owner holds); this only
 * turns it into motion, and fades from one mood to the next over about a minute so nothing jumps. While
 * JARVIS speaks, the glow and the ring speed follow the voice in every mood.
 *
 * Pure, with the clock passed in, so tests/test_stage_screen.py runs it under node with a fake clock.
 */
export type Mood = 'morning' | 'day' | 'evening' | 'night';

export const MOODS: Mood[] = ['morning', 'day', 'evening', 'night'];

export interface MoodLook {
  /** Ring speed, 1 = normal. */
  spin: number;
  /** Glow strength, 1 = normal. */
  glow: number;
  /** Seconds per breath of the glow. */
  breathS: number;
  /** How fast the particles drift, 1 = normal. */
  particles: number;
  /** How long a card or panel takes to come in. */
  entranceMs: number;
  /** 0-1: the top of the ring dims like a heavy eyelid (late at night, while idle). */
  droop: number;
}

export const LOOKS: Record<Mood, MoodLook> = {
  morning: { spin: 1.35, glow: 1.15, breathS: 3.0, particles: 1.3, entranceMs: 420, droop: 0 },
  day: { spin: 1.0, glow: 1.0, breathS: 3.5, particles: 1.0, entranceMs: 560, droop: 0 },
  evening: { spin: 0.8, glow: 0.85, breathS: 4.2, particles: 0.75, entranceMs: 700, droop: 0 },
  night: { spin: 0.45, glow: 0.55, breathS: 6.0, particles: 0.4, entranceMs: 1000, droop: 0.55 },
};

/** The look with the mood turned off. */
export const NEUTRAL: MoodLook = LOOKS.day;

/** How long one mood takes to fade into the next. */
export const FADE_MS = 60_000;

export function isMood(value: unknown): value is Mood {
  return typeof value === 'string' && (MOODS as string[]).includes(value);
}

export function lookFor(mood: Mood | null | undefined): MoodLook {
  return mood && LOOKS[mood] ? LOOKS[mood] : NEUTRAL;
}

/** Part way from one look to another (t from 0 to 1). */
export function mix(a: MoodLook, b: MoodLook, t: number): MoodLook {
  const k = Math.max(0, Math.min(1, t));
  const at = (x: number, y: number) => x + (y - x) * k;
  return {
    spin: at(a.spin, b.spin), glow: at(a.glow, b.glow), breathS: at(a.breathS, b.breathS),
    particles: at(a.particles, b.particles), entranceMs: at(a.entranceMs, b.entranceMs), droop: at(a.droop, b.droop),
  };
}

/** Smooth start and end for the fade. */
function ease(t: number): number {
  const k = Math.max(0, Math.min(1, t));
  return k * k * (3 - 2 * k);
}

/**
 * Fades between moods: from wherever the look is when the mood changes, to the new mood, over FADE_MS.
 * The first mood it's given is taken at once (a page that opens at night starts sleepy).
 */
export class MoodFader {
  private from: MoodLook = NEUTRAL;
  private to: MoodLook = NEUTRAL;
  private since = 0;
  private mood: Mood | null = null;
  private started = false;
  private moving = false;

  constructor(private readonly now: () => number = () => Date.now(), private readonly fadeMs = FADE_MS) {}

  get target(): Mood | null {
    return this.mood;
  }

  set(mood: Mood | null): void {
    if (this.started && mood === this.mood) return;
    const next = lookFor(mood);
    if (!this.started) {
      this.from = next;
      this.to = next;
      this.started = true;
      this.moving = false;
    } else {
      this.from = this.look();
      this.to = next;
      this.moving = true;
    }
    this.mood = mood;
    this.since = this.now();
  }

  look(): MoodLook {
    const t = this.fadeMs <= 0 ? 1 : (this.now() - this.since) / this.fadeMs;
    return mix(this.from, this.to, ease(t));
  }

  /** Whether it's still part way between two moods. */
  fading(): boolean {
    return this.moving && this.fadeMs > 0 && this.now() - this.since < this.fadeMs;
  }
}

/** The look while speaking: the glow and the ring speed follow the voice (amplitude 0 to about 1.5). */
export function withVoice(look: MoodLook, amplitude: number): MoodLook {
  const level = Math.max(0, Math.min(1.5, amplitude || 0));
  return { ...look, glow: look.glow * (1 + 0.85 * level), spin: look.spin * (1 + 1.4 * level), droop: level > 0.05 ? 0 : look.droop };
}

/** The browser's own voice for a mood (the server voice gets the same from the PC). */
export function browserVoice(mood: Mood | null | undefined): { rate: number; pitch: number; volume: number } {
  switch (mood) {
    case 'morning': return { rate: 1.06, pitch: 1.04, volume: 1 };
    case 'evening': return { rate: 0.96, pitch: 0.98, volume: 0.95 };
    case 'night': return { rate: 0.88, pitch: 0.9, volume: 0.82 };
    default: return { rate: 1, pitch: 1, volume: 1 };
  }
}
