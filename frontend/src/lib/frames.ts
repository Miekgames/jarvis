/**
 * One clock for everything that moves on the screen.
 *
 * The browser offers a frame for every refresh of the monitor, so on a 165 Hz screen the particles, the core
 * and the background effects were all drawn 165 times a second, for something that drifts. 2.4.1: they share
 * this clock, which runs at 55 to 110 a second whatever the monitor does (a 60 Hz screen: all 60, as before).
 * It skips whole refreshes, always the same number, so the movement stays even.
 *
 * `paceAnimations` puts the style sheet's endless animations (the falling digits, the scan band, the pulsing
 * dots) on the same clock. Left to themselves they make the browser put the whole screen together again at
 * every refresh. Short ones, like a panel sliding in, are left alone.
 */

export type Draw = (now: number) => void;

/** Never slower than this, unless the computer can't keep up. */
const SMOOTH_FPS = 55;
/** How many refreshes to look at before deciding how fast the monitor is. */
const LOOK_AT = 40;

/** Draw on every how-many-th refresh, for a monitor of this speed. */
export function everyNth(hz: number): number {
  return Number.isFinite(hz) ? Math.max(1, Math.floor(hz / SMOOTH_FPS + 0.1)) : 1;
}

/** The monitor's speed, from the gaps between refreshes. A busy moment makes some gaps longer, never shorter,
 *  so it's the short ones that tell. */
export function refreshRate(gaps: number[]): number {
  const real = gaps.filter((gap) => gap > 1).sort((a, b) => a - b);
  return real.length ? 1000 / real[Math.floor(real.length * 0.2)] : 60;
}

const drawing = new Set<Draw>();
let frame = 0;
let last = 0;
let nth = 1;
let count = 0;
let gaps: number[] = [];

function tick(now: number) {
  frame = drawing.size ? requestAnimationFrame(tick) : 0;
  if (last) gaps.push(now - last);
  last = now;
  if (gaps.length >= LOOK_AT) {
    nth = everyNth(refreshRate(gaps));
    gaps = [];
  }
  count += 1;
  if (count % nth) return;
  for (const draw of [...drawing]) {
    if (!drawing.has(draw)) continue;      // stopped by one drawn just before it
    try {
      draw(now);
    } catch (error) {                      // one that fails doesn't stop the others
      drawing.delete(draw);
      console.error('[frames] stopped drawing:', error);
    }
  }
}

/** Call `draw` on every frame of the shared clock, until the returned function is called. */
export function onFrame(draw: Draw): () => void {
  drawing.add(draw);
  if (!frame) {
    last = 0;                              // the time nothing was moving isn't a gap
    frame = requestAnimationFrame(tick);
  }
  return () => { drawing.delete(draw); };
}

// ---------------------------------------------------------------------------
interface Paced { animation: Animation; offset: number }

/** Put the endless CSS animations on the shared clock. Returns how to stop. */
export function paceAnimations(root: Document = document): () => void {
  const paced = new Map<Animation, Paced>();
  let stop: (() => void) | null = null;

  const draw = (now: number) => {
    for (const [animation, { offset }] of paced) {
      // 'idle': its element is gone, or no longer has it. 'running': something else started it again.
      if (animation.playState !== 'paused') { paced.delete(animation); continue; }
      animation.currentTime = now - offset;
    }
    if (!paced.size) { stop?.(); stop = null; }
  };

  const take = (animation: Animation) => {
    if (paced.has(animation) || animation.playState !== 'running') return;
    if (animation.effect?.getTiming().iterations !== Infinity) return;
    const at = Number(animation.currentTime ?? 0);
    animation.pause();
    paced.set(animation, { animation, offset: performance.now() - at });
    if (!stop) stop = onFrame(draw);
  };

  const started = (event: Event) => {
    const target = event.target as Element | null;
    target?.getAnimations?.({ subtree: true }).forEach(take);
  };
  if (typeof root.getAnimations !== 'function') return () => undefined;
  root.addEventListener('animationstart', started);
  root.getAnimations().forEach(take);
  return () => {
    root.removeEventListener('animationstart', started);
    stop?.();
    paced.forEach(({ animation }) => { if (animation.playState === 'paused') animation.play(); });
    paced.clear();
  };
}
