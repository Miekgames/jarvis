/** 3.0 (the owner's list 60): the hologram home look's sphere, kept apart from the screen so it can be checked in
 *  node. Dots spread evenly over a ball (a Fibonacci spiral), turned and tilted, then drawn flat. */

export type Dot3 = [number, number, number];
export interface Drawn { x: number; y: number; depth: number }

/** n dots evenly over a ball of radius 1. */
export function spherePoints(n: number): Dot3[] {
  const golden = Math.PI * (3 - Math.sqrt(5));
  return Array.from({ length: n }, (_, i) => {
    const y = 1 - (2 * (i + 0.5)) / n;
    const r = Math.sqrt(1 - y * y);
    const a = i * golden;
    return [Math.cos(a) * r, y, Math.sin(a) * r];
  });
}

/** Turned by `spin` round the upright axis and tipped by `tilt` towards the viewer; depth 0 (back) to 1 (front). */
export function turn(dots: Dot3[], spin: number, tilt: number): Drawn[] {
  const cs = Math.cos(spin), ss = Math.sin(spin), ct = Math.cos(tilt), st = Math.sin(tilt);
  return dots.map(([x, y, z]) => {
    const x1 = x * cs + z * ss;
    const z1 = -x * ss + z * cs;
    const y2 = y * ct - z1 * st;
    const z2 = y * st + z1 * ct;
    return { x: x1, y: y2, depth: (z2 + 1) / 2 };
  });
}

/** How fast the sphere turns (radians a second): calm when idle, quicker while thinking or working. */
export function spinSpeed(state: string): number {
  if (state === 'thinking' || state === 'working') return 0.9;
  if (state === 'speaking' || state === 'listening') return 0.4;
  return state === 'sleep' || state === 'offline' ? 0 : 0.18;
}

/** The background swirl's thin rings (gl/shaders.ts, RING_VERT; uScale 1.42 in gl/ParticleField.ts): ring n's
 *  radius in CSS pixels on a swirl canvas this size. They're centred on the core, measured on the shorter side. */
export const SWIRL_SCALE = 1.42;
export function swirlRing(n: number, width: number, height: number): number {
  return (0.10 + n * 0.052) * SWIRL_SCALE * (Math.min(width, height) / 2);
}

/** The ball's radius (CSS pixels): centred on the core, just inside the swirl's second ring -- and always inside the
 *  core's own thin ring (radius 110 of 400), so the rings stay round it. Without the swirl, a quarter of the core. */
export function ballRadius(swirlWidth: number, swirlHeight: number, coreSize: number): number {
  if (!(swirlWidth > 0 && swirlHeight > 0)) return coreSize * 0.25;
  return Math.min(coreSize * 0.25, swirlRing(1, swirlWidth, swirlHeight) * 0.9);
}

export const LOOKS = ['rings', 'hologram'] as const;
export type HomeLook = typeof LOOKS[number];
export function homeLook(value: unknown): HomeLook {
  return value === 'hologram' ? 'hologram' : 'rings';
}
