/**
 * 3.0 the virtual desk: how a hand becomes a choice (components/VirtualDesk.tsx shows it).
 *
 * A pinch (thumb tip to index tip) held for HOLD_MS opens the circle menu round the pinch. The menu follows
 * nothing after that: the hand moves, and the cursor (the pinch point) picks the choice it rests on for
 * DWELL_MS. It closes when the hand goes away, moves far off, is pinched again in the middle, or nothing is
 * picked for IDLE_MS. After a pick it waits for the pinch to be let go, so one pinch is one choice.
 *
 * Plain numbers in and out, so it can be checked without a camera.
 */
export interface Pt { x: number; y: number }
export interface Landmark { x: number; y: number; z?: number }

export const PINCH_ON = 0.33;       // thumb tip to index tip, as a share of the hand's size (wrist to middle knuckle)
export const PINCH_OFF = 0.5;       // let go above this (a gap, so a wobbly pinch doesn't flicker)
export const HOLD_MS = 180;
export const DWELL_MS = 450;
export const IDLE_MS = 6000;
export const LOST_MS = 1200;
export const COOL_MS = 700;
export const MARGIN = 0.15;         // the camera's edges are hard to reach: its middle is stretched to the screen

export type Phase = 'idle' | 'pinching' | 'open' | 'cooling';

export interface DeskState {
  phase: Phase;
  pinched: boolean;
  released: boolean;   // let go since the menu opened (a second pinch in the middle closes it)
  since: number;       // when the phase began
  center: Pt | null;   // the menu's middle, on the screen
  cursor: Pt | null;   // the pinch point, on the screen
  hover: number;       // the choice the cursor is on, or -1
  hoverSince: number;
  seen: number;        // when a hand was last seen
  picked: number;      // the choice picked on this step, else -1
}

export const START: DeskState = {
  phase: 'idle', pinched: false, released: false, since: 0, center: null, cursor: null,
  hover: -1, hoverSince: 0, seen: 0, picked: -1,
};

export interface DeskInput {
  hand: Landmark[] | null;
  now: number;
  w: number;           // the screen's size
  h: number;
  n: number;           // how many choices
  radius: number;      // the ring's radius, on the screen
}

const dist = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y);

/** How pinched a hand is (0 = touching, about 1 = open), and where the pinch is, mirrored like a mirror. */
export function pinchOf(hand: Landmark[] | null): { ratio: number; at: Pt } | null {
  if (!hand || hand.length < 21) return null;
  const size = dist(hand[0], hand[9]);
  if (!(size > 1e-4)) return null;
  return {
    ratio: dist(hand[4], hand[8]) / size,
    at: { x: 1 - (hand[4].x + hand[8].x) / 2, y: (hand[4].y + hand[8].y) / 2 },
  };
}

/** A point in the camera's picture (0..1) on the screen: its middle part stretched to fill it. */
export function toScreen(p: Pt, w: number, h: number, margin = MARGIN): Pt {
  const s = (v: number) => Math.min(1, Math.max(0, (v - margin) / (1 - 2 * margin)));
  return { x: s(p.x) * w, y: s(p.y) * h };
}

/** Where each choice sits round the middle: the first at the top, then clockwise. */
export function layout(n: number, radius: number): Pt[] {
  return Array.from({ length: n }, (_, i) => {
    const angle = (-90 + (360 / Math.max(n, 1)) * i) * (Math.PI / 180);
    return { x: Math.round(Math.cos(angle) * radius), y: Math.round(Math.sin(angle) * radius) };
  });
}

/** The choice the cursor is on: by direction, once it's out of the middle and not far past the ring. */
export function itemAt(center: Pt, cursor: Pt, n: number, radius: number): number {
  const d = dist(center, cursor);
  if (n <= 0 || d < radius * 0.45 || d > radius * 1.9) return -1;
  const angle = (Math.atan2(cursor.y - center.y, cursor.x - center.x) * 180) / Math.PI + 90;   // 0 = up
  const slice = 360 / n;
  return Math.floor((((angle + slice / 2) % 360) + 360) % 360 / slice) % n;
}

/** The menu's middle: where the pinch was, kept far enough in for the whole ring to be on the screen. */
export function placed(at: Pt, w: number, h: number, radius: number): Pt {
  const room = radius + 48;
  const keep = (v: number, size: number) => (size <= room * 2 ? size / 2 : Math.min(size - room, Math.max(room, v)));
  return { x: keep(at.x, w), y: keep(at.y, h) };
}

const closed = (s: DeskState, now: number): DeskState =>
  ({ ...s, phase: 'idle', since: now, center: null, hover: -1, hoverSince: now, released: false });

/** One look at the camera: the next state. */
export function step(s: DeskState, input: DeskInput): DeskState {
  const { now, w, h, n, radius } = input;
  const pinch = pinchOf(input.hand);
  const out: DeskState = { ...s, picked: -1 };
  if (pinch) {
    out.seen = now;
    out.pinched = s.pinched ? pinch.ratio < PINCH_OFF : pinch.ratio < PINCH_ON;
    out.cursor = toScreen(pinch.at, w, h);
  } else {
    out.pinched = false;
  }

  switch (s.phase) {
    case 'idle':
      if (pinch && out.pinched && n > 0) return { ...out, phase: 'pinching', since: now };
      return out;

    case 'pinching':
      if (!pinch || !out.pinched) return { ...out, phase: 'idle', since: now };
      if (now - s.since >= HOLD_MS && out.cursor) {
        return { ...out, phase: 'open', since: now, center: placed(out.cursor, w, h, radius), hover: -1,
                 hoverSince: now, released: false };
      }
      return out;

    case 'open': {
      if (!pinch || !out.cursor || !s.center) return now - s.seen > LOST_MS ? closed(out, now) : out;
      const hover = itemAt(s.center, out.cursor, n, radius);
      const hoverSince = hover === s.hover ? s.hoverSince : now;
      const released = s.released || !out.pinched;
      if (hover >= 0 && now - hoverSince >= DWELL_MS) {
        return { ...out, phase: 'cooling', since: now, hover, hoverSince, picked: hover, released };
      }
      if (dist(out.cursor, s.center) > radius * 2.6) return closed(out, now);
      if (s.released && out.pinched && !s.pinched && hover < 0) return closed(out, now);
      if (hover < 0 && now - Math.max(s.since, hoverSince) > IDLE_MS) return closed(out, now);
      return { ...out, hover, hoverSince, released };
    }

    case 'cooling':
      if (now - s.since >= COOL_MS && !out.pinched) return closed(out, now);
      return out;
  }
  return out;
}

// -- this screen ------------------------------------------------------------------------------------------------
export const DESK_KEY = 'jarvis.desk';

/** Whether this screen is one the desk is for: a PC with a camera to ask for (not a phone or the iPhone app). */
export function deskCan(): boolean {
  if (typeof window === 'undefined') return false;
  if ((window as any).JarvisNative) return false;
  if (window.matchMedia?.('(pointer: coarse)').matches) return false;
  return !!navigator.mediaDevices?.getUserMedia;
}

/** On here (remembered, so a reload comes back watching with the sign up). */
export function deskWanted(): boolean {
  try {
    return deskCan() && window.localStorage.getItem(DESK_KEY) === '1';
  } catch {
    return false;
  }
}

export function rememberDesk(on: boolean): void {
  try {
    if (on) window.localStorage.setItem(DESK_KEY, '1');
    else window.localStorage.removeItem(DESK_KEY);
  } catch {
    /* private browsing: it just won't come back after a reload */
  }
}

export interface DeskItem { label: string; say: string }
