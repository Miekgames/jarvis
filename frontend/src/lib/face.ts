/** 3.0 (59): the speaking face's shape, kept apart from the screen so it can be checked in node. */

export type Pt = [number, number];
export const TAU = Math.PI * 2;

function arc(cx: number, cy: number, rx: number, ry: number, from: number, to: number, n: number): Pt[] {
  return Array.from({ length: n }, (_, i) => {
    const a = from + ((to - from) * i) / Math.max(1, n - 1);
    return [cx + Math.cos(a) * rx, cy + Math.sin(a) * ry];
  });
}

function line(points: Pt[], n: number): Pt[] {
  const out: Pt[] = [];
  for (let i = 0; i < n; i += 1) {
    const t = (i / Math.max(1, n - 1)) * (points.length - 1);
    const k = Math.min(points.length - 2, Math.floor(t));
    const f = t - k;
    out.push([points[k][0] + (points[k + 1][0] - points[k][0]) * f, points[k][1] + (points[k + 1][1] - points[k][1]) * f]);
  }
  return out;
}

/** Where every dot of the face belongs for a given mouth opening, eye opening and glance. */
export function faceShape(open: number, eye: number, look: Pt, brow: number): { pts: Pt[]; bright: number } {
  const jaw = open * 0.07;
  const head = arc(0, 0.02, 0.6, 0.8, 0, TAU, 64).map(([x, y]): Pt => [x, y > 0.3 ? y + jaw * ((y - 0.3) / 0.52) : y]);
  const brows = [
    ...line([[-0.46, -0.3 - brow], [-0.3, -0.38 - brow], [-0.12, -0.34 - brow]], 9),
    ...line([[0.12, -0.34 - brow], [0.3, -0.38 - brow], [0.46, -0.3 - brow]], 9),
  ];
  const eyeRy = 0.065 * eye;
  const eyes = [
    ...arc(-0.27, -0.17, 0.13, eyeRy, 0, TAU, 16),
    ...arc(0.27, -0.17, 0.13, eyeRy, 0, TAU, 16),
  ];
  const pupils: Pt[] = eye > 0.3 ? [
    ...arc(-0.27 + look[0], -0.17 + look[1], 0.03, 0.03 * eye, 0, TAU, 5),
    ...arc(0.27 + look[0], -0.17 + look[1], 0.03, 0.03 * eye, 0, TAU, 5),
  ] : [];
  const nose = line([[0.0, -0.1], [-0.05, 0.13], [0.0, 0.17], [0.06, 0.14]], 9);
  const wide = 0.24 - open * 0.05;
  const upper = line([[-wide, 0.4], [-wide / 2, 0.37 - open * 0.03], [0, 0.38 - open * 0.035], [wide / 2, 0.37 - open * 0.03], [wide, 0.4]], 15);
  const lower = line([[-wide, 0.4], [-wide / 2, 0.43 + open * 0.17], [0, 0.44 + open * 0.2], [wide / 2, 0.43 + open * 0.17], [wide, 0.4]], 15);
  const features = [...brows, ...eyes, ...pupils, ...nose, ...upper, ...lower];
  return { pts: [...features, ...head], bright: features.length };
}

/** The mouth follows the voice's loudness: it opens fast and closes a little slower, like speech. */
export function mouthFollow(open: number, level: number): number {
  const want = Math.min(1, Math.max(0, level));
  return open + (want - open) * (want > open ? 0.55 : 0.25);
}

/** "on": always there; "talking": only while JARVIS speaks; anything else: off (the hexagon). */
export function faceShown(mode: unknown, state: string): boolean {
  if (state === 'sleep' || state === 'offline') return false;
  if (mode === 'on') return true;
  return mode === 'talking' && state === 'speaking';
}
