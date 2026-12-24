/**
 * 3.0 the virtual desk: how a hand becomes a choice (components/VirtualDesk.tsx shows it).
 *
 * A closed hand (every finger folded in) held for HOLD_MS opens the circle menu round the hand. 3.0 (the owner,
 * 2026-12-23: "instead of pinching, you close your hand"): it was a pinch, thumb tip to index tip, which the
 * tracker often misread. The menu follows nothing after that: the hand moves, and the cursor (the middle of the
 * palm, which stays put whatever the fingers do) picks the choice it rests on for DWELL_MS. It closes when the
 * hand goes away, moves far off, is closed again in the middle, or nothing is picked for IDLE_MS. After a pick it
 * waits for the hand to open, so one close is one choice.
 *
 * The hand is a cursor too (the owner, 2026-12-23: "i move my hand to the camera button and i close my hand
 * instead of opening the menu it clicks the button. thats just an example though, it can be more"): when the hand
 * closes over something that clicks (the screen says what's under the cursor, as `target`), held for PRESS_MS, it
 * clicks that instead of opening the menu. Only a hand that has just closed presses or opens anything: a hand
 * dragged across the screen already closed does neither, and moving off the button before PRESS_MS lets it go.
 *
 * Plain numbers in and out, so it can be checked without a camera.
 */
export interface Pt { x: number; y: number }
export interface Landmark { x: number; y: number; z?: number }

// How far out a finger reaches: its tip's distance from the wrist over its middle joint's (about 1.4 straight,
// under 1 curled in). A hand is closed when its most open finger is under CLOSE_ON, and open again above
// CLOSE_OFF (a gap, so a loose fist doesn't flicker).
export const CLOSE_ON = 1.05;
export const CLOSE_OFF = 1.2;
export const HOLD_MS = 180;
export const PRESS_MS = 300;       // a hand closed over a button this long clicks it
export const DWELL_MS = 450;
export const IDLE_MS = 6000;
export const LOST_MS = 1200;
export const COOL_MS = 700;
export const MARGIN = 0.15;         // the camera's edges are hard to reach: its middle is stretched to the screen

export type Phase = 'idle' | 'closing' | 'pressing' | 'open' | 'cooling';

export interface DeskState {
  phase: Phase;
  gripped: boolean;    // the hand is closed
  released: boolean;   // opened since the menu opened (closing it again in the middle shuts the menu)
  since: number;       // when the phase began
  center: Pt | null;   // the menu's middle, on the screen
  cursor: Pt | null;   // the middle of the palm, on the screen
  hover: number;       // the choice the cursor is on, or -1
  hoverSince: number;
  seen: number;        // when a hand was last seen
  picked: number;      // the choice picked on this step, else -1
  target: string | null;   // the button being pressed
  click: string | null;    // the button clicked on this step
}

export const START: DeskState = {
  phase: 'idle', gripped: false, released: false, since: 0, center: null, cursor: null,
  hover: -1, hoverSince: 0, seen: 0, picked: -1, target: null, click: null,
};

export interface DeskInput {
  hand: Landmark[] | null;
  world?: Landmark[] | null;   // the tracker's 3D hand (real size), for how closed it is
  now: number;
  w: number;           // the screen's size
  h: number;
  n: number;           // how many choices
  radius: number;      // the ring's radius, on the screen
  target?: string | null;   // what clicks under the cursor right now, as the screen names it (null: nothing)
}

const dist = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y);

const dist3 = (a: Landmark, b: Landmark) => Math.hypot(a.x - b.x, a.y - b.y, (a.z ?? 0) - (b.z ?? 0));
const FINGERS: [number, number][] = [[8, 6], [12, 10], [16, 14], [20, 18]];   // tip, middle joint: index..little
const PALM = [0, 5, 9, 13, 17];                                               // the wrist and the four knuckles

/** How open a hand is (its most open finger's reach: under 1 with every finger folded in, about 1.4 with one
 *  straight; `least` is its least open finger's, so all four out is an open hand), and where the middle of its palm
 *  is, mirrored like a mirror. `world` (the 3D hand) judges the shape when it's there, so fingers pointed at the
 *  camera still count as out. */
export function gripOf(hand: Landmark[] | null, world?: Landmark[] | null):
  { open: number; least: number; at: Pt } | null {
  if (!hand || hand.length < 21) return null;
  const shape = world && world.length >= 21 ? world : hand;
  if (!(dist3(shape[0], shape[9]) > 1e-6) || !(dist(hand[0], hand[9]) > 1e-4)) return null;
  const reach = FINGERS.map(([tip, joint]) =>
    dist3(shape[0], shape[tip]) / Math.max(1e-6, dist3(shape[0], shape[joint])));
  const mean = (key: 'x' | 'y') => PALM.reduce((sum, i) => sum + hand[i][key], 0) / PALM.length;
  return { open: Math.max(...reach), least: Math.min(...reach), at: { x: 1 - mean('x'), y: mean('y') } };
}

/** A point in the camera's picture (0..1) on the screen: its middle part stretched to fill it. */
/** Where the cursor is on the screen for this hand (the middle of the palm), or null with no hand. */
export function cursorOf(hand: Landmark[] | null, w: number, h: number): Pt | null {
  const grip = gripOf(hand);
  return grip ? toScreen(grip.at, w, h) : null;
}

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

/** The menu's middle: where the hand was, kept far enough in for the whole ring to be on the screen. */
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
  const grip = gripOf(input.hand, input.world);
  const out: DeskState = { ...s, picked: -1, click: null };
  if (grip) {
    out.seen = now;
    out.gripped = s.gripped ? grip.open < CLOSE_OFF : grip.open < CLOSE_ON;
    out.cursor = toScreen(grip.at, w, h);
  } else {
    out.gripped = false;
  }

  switch (s.phase) {
    case 'idle': {
      const fresh = !!grip && out.gripped && !s.gripped;           // just closed, not dragged in closed
      if (fresh && input.target) return { ...out, phase: 'pressing', since: now, target: input.target };
      if (fresh && n > 0) return { ...out, phase: 'closing', since: now };
      return out;
    }

    case 'pressing':
      if (!grip || !out.gripped || input.target !== s.target) return { ...out, phase: 'idle', since: now, target: null };
      if (now - s.since >= PRESS_MS) return { ...out, phase: 'cooling', since: now, target: null, click: s.target };
      return out;

    case 'closing':
      if (!grip || !out.gripped) return { ...out, phase: 'idle', since: now };
      if (now - s.since >= HOLD_MS && out.cursor) {
        return { ...out, phase: 'open', since: now, center: placed(out.cursor, w, h, radius), hover: -1,
                 hoverSince: now, released: false };
      }
      return out;

    case 'open': {
      if (!grip || !out.cursor || !s.center) return now - s.seen > LOST_MS ? closed(out, now) : out;
      const hover = itemAt(s.center, out.cursor, n, radius);
      const hoverSince = hover === s.hover ? s.hoverSince : now;
      const released = s.released || !out.gripped;
      if (hover >= 0 && now - hoverSince >= DWELL_MS) {
        return { ...out, phase: 'cooling', since: now, hover, hoverSince, picked: hover, released };
      }
      if (dist(out.cursor, s.center) > radius * 2.6) return closed(out, now);
      if (s.released && out.gripped && !s.gripped && hover < 0) return closed(out, now);
      if (hover < 0 && now - Math.max(s.since, hoverSince) > IDLE_MS) return closed(out, now);
      return { ...out, hover, hoverSince, released };
    }

    case 'cooling':
      if (now - s.since >= COOL_MS && !out.gripped) return closed(out, now);
      return out;
  }
  return out;
}

// -- 3.0 the hand as the mouse, in every app ------------------------------------------------------------------------
// The owner, 2026-12-23: "then we need to work on connecting it to all the apps i use day to day". With it on, the
// hand moves the PC's real pointer over every screen and app, and closing it clicks (services/desk.py does the
// moving, for the PC's own screen only). Hands on the keyboard mustn't take the mouse, so it starts only after an
// open hand (every finger out) is held up for ENGAGE_MS, and stops when the hand's gone for LET_GO_MS -- or, on the
// PC, as soon as the real mouse is moved by hand. While the hand closes the pointer holds still, so the click lands
// where it was aimed.
export const ENGAGE_MS = 400;
export const LET_GO_MS = 700;
export const SMOOTH = 0.45;        // each look the pointer goes this share of the way to the hand (the rest is shake)

export type MousePhase = 'waiting' | 'arming' | 'following' | 'pressing';
export interface MouseState { phase: MousePhase; since: number; at: Pt | null; seen: number; gripped: boolean }
export const MOUSE_START: MouseState = { phase: 'waiting', since: 0, at: null, seen: 0, gripped: false };
export interface MouseStep { state: MouseState; move: Pt | null; click: Pt | null; engage: boolean }

/** One look for the hand mouse. Points are 0..1 of all the PC's screens together (the camera's middle stretched). */
export function mouseStep(s: MouseState, hand: Landmark[] | null, now: number, world?: Landmark[] | null): MouseStep {
  const grip = gripOf(hand, world);
  if (!grip) {
    const gone = now - s.seen;
    const over = (s.phase === 'arming' && gone > 250) || (s.phase !== 'waiting' && gone > LET_GO_MS);
    return { state: over ? { ...MOUSE_START, seen: s.seen } : s, move: null, click: null, engage: false };
  }
  const gripped = s.gripped ? grip.open < CLOSE_OFF : grip.open < CLOSE_ON;
  const openHand = grip.least >= CLOSE_OFF;
  const place = toScreen(grip.at, 1, 1);
  const state: MouseState = { ...s, seen: now, gripped };
  const step: MouseStep = { state, move: null, click: null, engage: false };
  switch (s.phase) {
    case 'waiting':
      if (openHand) {
        state.phase = 'arming';
        state.since = now;
      }
      break;
    case 'arming':
      if (!openHand) state.phase = 'waiting';
      else if (now - s.since >= ENGAGE_MS) {
        state.phase = 'following';
        state.since = now;
        state.at = place;
        step.move = place;
        step.engage = true;
      }
      break;
    case 'following':
      if (gripped && !s.gripped) {                                   // closing: hold still, the aim stays
        state.phase = 'pressing';
        state.since = now;
      } else if (!gripped) {
        const at = s.at ? { x: s.at.x + (place.x - s.at.x) * SMOOTH, y: s.at.y + (place.y - s.at.y) * SMOOTH } : place;
        state.at = at;
        step.move = at;
      }
      break;
    case 'pressing':
      if (!gripped) state.phase = 'following';                      // opened again before PRESS_MS: no click
      else if (now - s.since >= PRESS_MS) {
        state.phase = 'following';                                  // it waits for the hand to open to move on
        step.click = s.at;
      }
      break;
  }
  return step;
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
