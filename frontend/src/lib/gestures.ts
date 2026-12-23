/**
 * 3.0 camera mode's gestures (idea 5): what a hand on the camera is doing, and when that counts.
 *
 *   point   -- the index finger out, the other three curled: held still for POINT_MS, it's the same as tapping the
 *              feed just past the fingertip (JARVIS outlines the thing and says what it is)
 *   thumbs  -- a thumbs up, the four fingers curled: held for THUMBS_MS, "look up what I'm pointing at" (the last
 *              thing pointed at, tapped or talked about; with none, JARVIS says how)
 *   open    -- an open hand, all five out: held for OPEN_MS, clears the outlines and the side panel
 *
 * A gesture fires once; the hand has to change (or go) before the same one can fire again, and nothing fires for
 * COOL_MS after one did. Nothing here is sent anywhere: it's the owner's hand, so it's the owner asking.
 *
 * Plain numbers in and out (MediaPipe's 21 hand points, 0..1 of the picture), so it can be checked without a camera.
 */
import type { Landmark, Pt } from './desk';

export type Pose = 'point' | 'thumbs' | 'open' | 'none';

export const POINT_MS = 900;
export const THUMBS_MS = 700;
export const OPEN_MS = 900;
export const COOL_MS = 2500;
export const STILL = 0.06;          // a point stays on one spot: it may wander this much (share of the picture)
export const GESTURES_KEY = 'jarvis.camera-gestures';

const dist = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y);
const FINGERS: [number, number][] = [[8, 6], [12, 10], [16, 14], [20, 18]];   // tip, middle joint: index..little

/** Whether a finger is out (its tip well past its middle joint, seen from the wrist) or curled (tip back in). */
function finger(hand: Landmark[], tip: number, joint: number): 'out' | 'curled' | 'between' {
  const ratio = dist(hand[0], hand[tip]) / Math.max(1e-4, dist(hand[0], hand[joint]));
  if (ratio > 1.15) return 'out';
  if (ratio < 1.0) return 'curled';
  return 'between';
}

/** What the hand is doing. */
export function poseOf(hand: Landmark[] | null): Pose {
  if (!hand || hand.length < 21) return 'none';
  const size = dist(hand[0], hand[9]);
  if (!(size > 1e-4)) return 'none';
  const [index, middle, ring, little] = FINGERS.map(([tip, joint]) => finger(hand, tip, joint));
  const thumbOut = dist(hand[4], hand[5]) > 0.55 * size && dist(hand[4], hand[0]) > dist(hand[3], hand[0]);
  if (index === 'out' && middle === 'out' && ring === 'out' && little === 'out' && thumbOut) return 'open';
  if (index === 'out' && middle === 'curled' && ring === 'curled' && little === 'curled') return 'point';
  const up = hand[4].y < hand[3].y && hand[4].y < hand[5].y - 0.25 * size;          // the thumb is the highest point
  if (thumbOut && up && index === 'curled' && middle === 'curled' && ring === 'curled' && little === 'curled') return 'thumbs';
  return 'none';
}

/** Where a point is aimed, in the picture (0..1): a little past the fingertip, along the finger. */
export function aimOf(hand: Landmark[]): Pt {
  const tip = hand[8];
  const knuckle = hand[5];
  const clamp = (v: number) => Math.min(1, Math.max(0, v));
  return { x: clamp(tip.x + (tip.x - knuckle.x) * 0.6), y: clamp(tip.y + (tip.y - knuckle.y) * 0.6) };
}

export interface GestureState {
  pose: Pose;
  since: number;         // when this pose began
  at: Pt | null;         // where a point is aimed
  anchor: Pt | null;     // where the point began (it must stay near)
  fired: Pose | 'none';  // what fired during this pose (so holding on doesn't fire again)
  cool: number;          // nothing fires before this
  firedNow: Pose | 'none';
  held: number;          // 0..1, how far through the hold the pose is (for the ring on screen)
}

export const GESTURE_START: GestureState = {
  pose: 'none', since: 0, at: null, anchor: null, fired: 'none', cool: 0, firedNow: 'none', held: 0,
};

const HOLD: Record<Pose, number> = { point: POINT_MS, thumbs: THUMBS_MS, open: OPEN_MS, none: Infinity };

/** One look: the next state; `firedNow` is the gesture that counts on this look, if any. */
export function gestureStep(s: GestureState, hand: Landmark[] | null, now: number): GestureState {
  const pose = poseOf(hand);
  const at = pose === 'point' && hand ? aimOf(hand) : null;
  let next: GestureState = { ...s, pose, at, firedNow: 'none' };
  const moved = pose === 'point' && s.pose === 'point' && s.anchor && at && dist(s.anchor, at) > STILL;
  if (pose !== s.pose || moved) {
    next = { ...next, since: now, anchor: at, fired: 'none', held: 0 };
    return next;
  }
  if (pose === 'none') return { ...next, held: 0 };
  const held = Math.min(1, (now - s.since) / HOLD[pose]);
  next.held = held;
  if (held >= 1 && s.fired !== pose && now >= s.cool) {
    return { ...next, fired: pose, firedNow: pose, cool: now + COOL_MS };
  }
  return next;
}

/** Gestures are on unless switched off on this screen; a phone (a touch screen) taps instead. */
export function gesturesWanted(): boolean {
  if (typeof window === 'undefined') return false;
  if ((window as any).JarvisNative || window.matchMedia?.('(pointer: coarse)').matches) return false;
  try {
    return window.localStorage.getItem(GESTURES_KEY) !== '0';
  } catch {
    return true;
  }
}

export function rememberGestures(on: boolean): void {
  try {
    window.localStorage.setItem(GESTURES_KEY, on ? '1' : '0');
  } catch {
    /* private browsing: back to on after a reload */
  }
}
