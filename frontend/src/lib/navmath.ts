/**
 * The arithmetic of following a route: where on the route a GPS fix is, how
 * far it is to the next turn, when each turn is announced, and how far off
 * the route counts as off it. No DOM and no network, so it can be checked on
 * its own (navmath.test.cjs).
 */

export type LatLon = [number, number];

export interface Place { name: string; label: string; lat: number; lon: number }

export interface NavStep {
  instruction: string;
  type: string;
  modifier: string;
  road: string;
  distance: number;
  duration: number;
  location: LatLon;
}

export interface NavRoute {
  start: Place;
  end: Place;
  distance: number;
  duration: number;
  distance_text: string;
  duration_text: string;
  geometry: LatLon[];
  steps: NavStep[];
}

export type Units = 'metric' | 'imperial';

const EARTH = 6371008.8;
const rad = (deg: number) => (deg * Math.PI) / 180;

/** Metres between two points. */
export function haversine(a: LatLon, b: LatLon): number {
  const dLat = rad(b[0] - a[0]);
  const dLon = rad(b[1] - a[1]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** The nearest point to `p` on the segment a-b: how far along it (0..1), and how far away. */
export function nearestOnSegment(p: LatLon, a: LatLon, b: LatLon): { t: number; off: number; point: LatLon } {
  // A flat projection around the segment: exact enough over a few hundred metres.
  const k = Math.cos(rad((a[0] + b[0]) / 2));
  const ax = a[1] * k, ay = a[0], bx = b[1] * k, by = b[0], px = p[1] * k, py = p[0];
  const dx = bx - ax, dy = by - ay;
  const len2 = dx * dx + dy * dy;
  let t = len2 > 0 ? ((px - ax) * dx + (py - ay) * dy) / len2 : 0;
  t = Math.max(0, Math.min(1, t));
  const point: LatLon = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  return { t, off: haversine(p, point), point };
}

export interface Prepared {
  route: NavRoute;
  /** Metres from the start to each point of the path. */
  cum: number[];
  total: number;
  /** Metres from the start to each step's turn. */
  stepAt: number[];
}

export interface Located { along: number; off: number; segment: number; point: LatLon }

function locateIn(prepared: Prepared, p: LatLon, from: number, to: number): Located {
  const path = prepared.route.geometry;
  let best: Located = { along: 0, off: Infinity, segment: 0, point: path[0] ?? p };
  for (let i = Math.max(0, from); i < Math.min(path.length - 1, to); i += 1) {
    const hit = nearestOnSegment(p, path[i], path[i + 1]);
    if (hit.off < best.off) {
      best = { along: prepared.cum[i] + (prepared.cum[i + 1] - prepared.cum[i]) * hit.t,
               off: hit.off, segment: i, point: hit.point };
    }
  }
  if (path.length === 1) best = { along: 0, off: haversine(p, path[0]), segment: 0, point: path[0] };
  return best;
}

export function prepare(route: NavRoute): Prepared {
  const path = route.geometry;
  const cum = [0];
  for (let i = 1; i < path.length; i += 1) cum.push(cum[i - 1] + haversine(path[i - 1], path[i]));
  const prepared: Prepared = { route, cum, total: cum[cum.length - 1] ?? 0, stepAt: [] };
  // Each turn's place along the path, searched forwards so a route that comes
  // back past the same corner doesn't put a later turn first.
  let from = 0;
  for (const step of route.steps) {
    const hit = locateIn(prepared, step.location, from, path.length);
    prepared.stepAt.push(hit.along);
    from = hit.segment;
  }
  return prepared;
}

/**
 * Where on the route a fix is. Looked for near where the car was last
 * (`hint`, a segment) first, so a road that passes close to a later stretch
 * of the same route doesn't make it jump ahead; anywhere when that fails.
 */
export function locate(prepared: Prepared, p: LatLon, hint = -1): Located {
  if (hint >= 0) {
    const near = locateIn(prepared, p, hint - 3, hint + 400);
    if (near.off < 60) return near;
  }
  return locateIn(prepared, p, 0, prepared.route.geometry.length);
}

/** The next turn still ahead, by index (the last step, arriving, when all are passed). */
export function nextStep(prepared: Prepared, along: number): number {
  for (let i = 1; i < prepared.stepAt.length; i += 1) {
    if (prepared.stepAt[i] > along + 3) return i;
  }
  return Math.max(0, prepared.stepAt.length - 1);
}

/** How far off the route a fix may be before it counts as off it. */
export function offLimit(accuracy: number): number {
  return Math.max(45, Math.min(120, (Number.isFinite(accuracy) ? accuracy : 30) * 1.5));
}

/** What a screen shows: '300 m', '1.2 km', '600 ft', '0.4 mi'. */
export function shortDistance(metres: number, units: Units): string {
  const m = Math.max(0, metres);
  if (units === 'imperial') {
    const miles = m / 1609.344;
    if (miles < 0.19) return `${Math.max(50, Math.round((m * 3.28084) / 50) * 50)} ft`;
    return `${miles < 10 ? miles.toFixed(1) : Math.round(miles)} mi`;
  }
  if (m < 1000) return `${Math.max(10, Math.round(m / 10) * 10)} m`;
  return `${m < 10000 ? (m / 1000).toFixed(1) : Math.round(m / 1000)} km`;
}

/** What is said aloud: '300 metres', '1.5 kilometres', '600 feet', 'half a mile'. */
export function spokenDistance(metres: number, units: Units): string {
  const m = Math.max(0, metres);
  if (units === 'imperial') {
    const miles = m / 1609.344;
    if (miles < 0.19) return `${Math.max(100, Math.round((m * 3.28084) / 100) * 100)} feet`;
    if (miles < 0.375) return 'a quarter of a mile';
    if (miles < 0.625) return 'half a mile';
    if (miles < 0.875) return 'three quarters of a mile';
    const rounded = Math.round(miles * 2) / 2;
    return `${rounded} mile${rounded === 1 ? '' : 's'}`;
  }
  if (m < 1000) return `${Math.max(50, Math.round(m / 50) * 50)} metres`;
  const km = Math.round((m / 1000) * 2) / 2;
  return `${km} kilometre${km === 1 ? '' : 's'}`;
}

/** When each turn is announced: far ahead, close, and at it. Further apart on fast roads. */
export function thresholds(speed: number): { far: number; near: number; now: number } {
  return speed > 22 ? { far: 1600, near: 500, now: 110 } : { far: 800, near: 200, now: 45 };
}

function lower(text: string): string {
  return text ? text[0].toLowerCase() + text.slice(1) : text;
}

/**
 * The announcement due for the next turn, if one is, and its key. `done`
 * holds the keys already said, so each is said once; a turn first seen
 * already close skips the far ones.
 */
export function announcement(prepared: Prepared, index: number, distance: number, speed: number,
                             done: Set<string>, units: Units): { key: string; text: string } | null {
  const step = prepared.route.steps[index];
  if (!step || index === 0) return null;
  const limits = thresholds(speed);
  const arriving = step.type === 'arrive';
  const name = prepared.route.end.name;
  const stages: [string, number][] = [['now', limits.now], ['near', limits.near], ['far', limits.far]];
  for (let s = 0; s < stages.length; s += 1) {
    const [stage, limit] = stages[s];
    if (distance > limit) continue;
    const key = `${index}:${stage}`;
    if (done.has(key)) return null;
    // On a short stretch the next announcement is moments away: wait for it
    // rather than saying the same turn twice in a few seconds.
    if (stage === 'far' && distance < limits.near * 1.75) return null;
    if (stage === 'near' && distance < limits.now * 1.5) return null;
    // Saying this one means the further-out ones are past.
    for (const [other] of stages.slice(s)) done.add(`${index}:${other}`);
    if (stage === 'now') {
      return { key, text: arriving ? `You have arrived${name ? ` at ${name}` : ''}.` : `${step.instruction}.` };
    }
    const what = arriving ? `you will arrive${name ? ` at ${name}` : ''}` : lower(step.instruction);
    return { key, text: `In ${spokenDistance(distance, units)}, ${what}.` };
  }
  return null;
}

/** A turn as one symbol for the banner. */
export function arrow(step: NavStep | undefined): string {
  if (!step) return '↑';
  if (step.type === 'arrive') return '⚑';
  if (step.type === 'roundabout' || step.type === 'rotary' || step.type === 'roundabout turn') return '⟳';
  switch (step.modifier) {
    case 'left': return '↰';
    case 'right': return '↱';
    case 'slight left': return '↖';
    case 'slight right': return '↗';
    case 'sharp left': return '↙';
    case 'sharp right': return '↘';
    case 'uturn': return '↶';
    default: return '↑';
  }
}

/** A point `metres` along the path: for the simulated drive used in testing. */
export function pointAlong(prepared: Prepared, metres: number): LatLon {
  const path = prepared.route.geometry;
  if (!path.length) return [0, 0];
  if (metres <= 0) return path[0];
  for (let i = 1; i < path.length; i += 1) {
    if (prepared.cum[i] >= metres) {
      const span = prepared.cum[i] - prepared.cum[i - 1] || 1;
      const t = (metres - prepared.cum[i - 1]) / span;
      return [path[i - 1][0] + (path[i][0] - path[i - 1][0]) * t, path[i - 1][1] + (path[i][1] - path[i - 1][1]) * t];
    }
  }
  return path[path.length - 1];
}
