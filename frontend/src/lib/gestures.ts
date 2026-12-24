/**
 * 3.0 camera mode's gestures (idea 5): what a hand on the camera is doing, and when that counts.
 *
 *   point   -- the index finger out, the other three folded in: held still for POINT_MS, it's the same as tapping the
 *              feed just past the fingertip (JARVIS outlines the thing and says what it is)
 *   thumbs  -- a thumbs up, the four fingers folded in: held for THUMBS_MS, "look up what I'm pointing at" (the last
 *              thing pointed at, tapped or talked about; with none, JARVIS says how)
 *   open    -- an open hand, all five out: held for OPEN_MS, clears the outlines and the side panel
 *
 * A gesture fires once; the hand has to change (or go) before the same one can fire again, and nothing fires for
 * COOL_MS after one did. Nothing here is sent anywhere: it's the owner's hand, so it's the owner asking.
 *
 * Made easier to hold (the owner, 2026-12-23: "the hand tracking didnt really detect my hand that well"): the hand's
 * shape is judged from the tracker's 3D hand when it gives one, so a finger pointed towards the camera still counts
 * as out; fingers only half curled count as folded; and a pose that drops out for under GRACE_MS (a missed look, a
 * finger read wrong) carries on rather than starting its hold again. With two hands in view, the one making a
 * gesture is followed (pickHand).
 *
 * Plain numbers in and out (MediaPipe's 21 hand points, 0..1 of the picture), so it can be checked without a camera.
 */
import type { Landmark, Pt } from './desk';

export type Pose = 'point' | 'thumbs' | 'open' | 'none';

export const POINT_MS = 900;
export const THUMBS_MS = 700;
export const OPEN_MS = 900;
export const COOL_MS = 2500;
export const GRACE_MS = 300;        // a pose may drop out this long without its hold starting again
export const STILL = 0.08;          // a point stays on one spot: it may wander this much (share of the picture)
export const GESTURES_KEY = 'jarvis.camera-gestures';

const dist = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y);
/** In 3D when the points have depth (the tracker's real-size hand), else across the picture. */
const dist3 = (a: Landmark, b: Landmark) => Math.hypot(a.x - b.x, a.y - b.y, (a.z ?? 0) - (b.z ?? 0));
const FINGERS: [number, number][] = [[8, 6], [12, 10], [16, 14], [20, 18]];   // tip, middle joint: index..little

/** Whether a finger is out (its tip well past its middle joint, seen from the wrist) or curled (tip back in). */
function finger(hand: Landmark[], tip: number, joint: number): 'out' | 'curled' | 'between' {
  const ratio = dist3(hand[0], hand[tip]) / Math.max(1e-6, dist3(hand[0], hand[joint]));
  if (ratio > 1.15) return 'out';
  if (ratio < 1.0) return 'curled';
  return 'between';
}

/** What the hand is doing. `world` is the tracker's 3D hand (the same 21 points, real size), used for its shape when
 *  it's there; `hand` (the picture) says which way is up. */
export function poseOf(hand: Landmark[] | null, world?: Landmark[] | null): Pose {
  if (!hand || hand.length < 21) return 'none';
  const shape = world && world.length >= 21 ? world : hand;
  const size = dist3(shape[0], shape[9]);
  const across = dist(hand[0], hand[9]);
  if (!(size > 1e-6) || !(across > 1e-4)) return 'none';
  const [index, middle, ring, little] = FINGERS.map(([tip, joint]) => finger(shape, tip, joint));
  const folded = [middle, ring, little].every((f) => f !== 'out');             // curled, or near enough
  const thumbOut = dist3(shape[4], shape[5]) > 0.55 * size && dist3(shape[4], shape[0]) > dist3(shape[3], shape[0]);
  if (index === 'out' && middle === 'out' && ring === 'out' && little === 'out' && thumbOut) return 'open';
  if (index === 'out' && folded) return 'point';
  const up = hand[4].y < hand[3].y && hand[4].y < hand[5].y - 0.25 * across;        // the thumb is the highest point
  if (thumbOut && up && index !== 'out' && folded) return 'thumbs';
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
  seen: boolean;         // a hand is in the picture (so the screen can say it's found one)
  odd: Pose;             // a different pose seen during this one, and since when (under GRACE_MS it's a blip)
  oddSince: number;
}

export const GESTURE_START: GestureState = {
  pose: 'none', since: 0, at: null, anchor: null, fired: 'none', cool: 0, firedNow: 'none', held: 0,
  seen: false, odd: 'none', oddSince: 0,
};

const HOLD: Record<Pose, number> = { point: POINT_MS, thumbs: THUMBS_MS, open: OPEN_MS, none: Infinity };

/** One look: the next state; `firedNow` is the gesture that counts on this look, if any. */
export function gestureStep(s: GestureState, hand: Landmark[] | null, now: number,
                            world?: Landmark[] | null): GestureState {
  const looks = poseOf(hand, world);
  let pose = looks;
  let odd: Pose = 'none';
  let oddSince = 0;
  if (looks !== s.pose && s.pose !== 'none') {
    odd = looks;
    oddSince = s.odd === looks ? s.oddSince : now;
    if (now - oddSince < GRACE_MS) pose = s.pose;                   // a blip: the pose being held carries on
  }
  const blip = pose !== looks;
  const at = pose !== 'point' ? null : blip ? s.at : hand ? aimOf(hand) : null;
  let next: GestureState = { ...s, pose, at, odd, oddSince, seen: !!hand && hand.length >= 21, firedNow: 'none' };
  const moved = !blip && pose === 'point' && s.pose === 'point' && s.anchor && at && dist(s.anchor, at) > STILL;
  if (pose !== s.pose || moved) {
    next = { ...next, since: now, anchor: at, fired: 'none', held: 0 };
    return next;
  }
  if (pose === 'none') return { ...next, held: 0 };
  const held = Math.min(1, (now - s.since) / HOLD[pose]);
  next.held = held;
  if (held >= 1 && !blip && s.fired !== pose && now >= s.cool) {
    return { ...next, fired: pose, firedNow: pose, cool: now + COOL_MS };
  }
  return next;
}

/** With two hands in the picture, the one to follow: one making a pose (the pose being held first), else the first. */
export function pickHand(hands?: Landmark[][], worlds?: Landmark[][], holding: Pose = 'none'): number {
  if (!hands?.length) return -1;
  let best = 0;
  let score = -1;
  hands.forEach((hand, i) => {
    const pose = poseOf(hand, worlds?.[i]);
    const mark = pose === 'none' ? 0 : pose === holding ? 2 : 1;
    if (mark > score) {
      best = i;
      score = mark;
    }
  });
  return best;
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
