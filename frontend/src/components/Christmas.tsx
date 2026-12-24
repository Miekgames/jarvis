import { useEffect, useMemo, useRef, useState } from 'react';

import { onFrame } from '../lib/frames';
import { useStore } from '../state/store';

/**
 * Christmas mode on the screen: snow falling across it, a string of twinkling lights along the top, and the
 * Santa hat JARVIS wears (on the core's ring, HudCore.tsx; in the classic look, a small one on its name,
 * StatusRail.tsx). All follow the `christmas` setting (services/christmas.py), so they come back after a restart
 * and go the moment it's turned off.
 *
 * Kept light: one canvas on the shared frame clock (lib/frames.ts), 24 to 110 flakes by screen size, drawn at no
 * more than 1.5 pixels per screen pixel. Not shown while the camera is up. With reduced motion the snow is
 * drawn once and stays still.
 *
 * On New Year's Eve (31 December) fireworks go off over the snow on the same canvas (the tester's idea, 3.0):
 * a burst every two or three seconds, at most three at once, in gold, cyan, green, violet and white -- never red,
 * which is Ultron mode's. None with reduced motion.
 */

export function inSeason(today: Date = new Date()): boolean {
  return today.getMonth() === 11 || (today.getMonth() === 0 && today.getDate() <= 6);
}

/** How many flakes for a screen this size: 24 on a phone, up to 110 on a big monitor. */
export function flakeCount(width: number, height: number): number {
  return Math.max(24, Math.min(110, Math.round((width * height) / 14000)));
}

export function useChristmas(): boolean {
  return useStore((s) => !!(s.settings as Record<string, any>).christmas?.on);
}

function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

export function newYearsEve(today: Date = new Date()): boolean {
  return today.getMonth() === 11 && today.getDate() === 31;
}

export const FIREWORK_COLOURS = ['#ffd35a', '#5ad2ff', '#7dffb0', '#b58cff', '#ffffff'];

export interface Spark { x: number; y: number; vx: number; vy: number; life: number; colour: string }

/** One burst: sparks flying out from (x, y), each living about a second and a half. */
export function burst(x: number, y: number, colour: string, count = 36): Spark[] {
  return Array.from({ length: count }, (_, i) => {
    const angle = (i / count) * Math.PI * 2 + Math.random() * 0.2;
    const speed = 60 + Math.random() * 90;
    return { x, y, vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed, life: 1.2 + Math.random() * 0.6, colour };
  });
}

/** Move the sparks on (they slow and fall) and drop the burnt-out ones. */
export function stepSparks(sparks: Spark[], dt: number): Spark[] {
  const drag = Math.max(0, 1 - 1.4 * dt);
  return sparks.filter((spark) => {
    spark.life -= dt;
    spark.vx *= drag;
    spark.vy = spark.vy * drag + 45 * dt;
    spark.x += spark.vx * dt;
    spark.y += spark.vy * dt;
    return spark.life > 0;
  });
}

interface Flake { x: number; y: number; r: number; speed: number; drift: number; sway: number; phase: number; alpha: number }

function makeFlakes(count: number, width: number, height: number): Flake[] {
  return Array.from({ length: count }, () => {
    const near = Math.random();                       // nearer flakes: bigger, faster, brighter
    return {
      x: Math.random() * width, y: Math.random() * height,
      r: 0.8 + near * 2.4, speed: 18 + near * 52, drift: 6 + Math.random() * 16,
      sway: 0.3 + Math.random() * 0.9, phase: Math.random() * Math.PI * 2, alpha: 0.35 + near * 0.55,
    };
  });
}

export function ChristmasSnow() {
  const on = useChristmas();
  const cameraOn = useStore((s) => s.cameraOn);
  const reducedSetting = useStore((s) => !!s.settings.theme?.reduced_motion);
  const ref = useRef<HTMLCanvasElement>(null);
  const shown = on && !cameraOn;

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!shown || !canvas || !ctx) return undefined;
    const still = reducedSetting || prefersReducedMotion();
    let flakes: Flake[] = [];
    let width = 0;
    let height = 0;
    let ratio = 1;
    let last = 0;
    let sparks: Spark[] = [];
    let nextBurst = 0;
    let eve = newYearsEve();
    let checked = 0;

    const paint = (now: number) => {
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0;
      last = now;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = '#ffffff';
      for (const flake of flakes) {
        if (!still) {
          flake.y += flake.speed * dt;
          flake.x += Math.sin((now / 1000) * flake.sway + flake.phase) * flake.drift * dt;
          if (flake.y - flake.r > height) { flake.y = -flake.r; flake.x = Math.random() * width; }
          if (flake.x < -4) flake.x = width + 4;
          else if (flake.x > width + 4) flake.x = -4;
        }
        ctx.globalAlpha = flake.alpha;
        ctx.beginPath();
        ctx.arc(flake.x, flake.y, flake.r, 0, Math.PI * 2);
        ctx.fill();
      }
      if (!still) {
        if (now - checked > 60000) { eve = newYearsEve(); checked = now; }      // midnight comes while it's up
        if (eve && now >= nextBurst && sparks.length < 36 * 3) {
          const colour = FIREWORK_COLOURS[Math.floor(Math.random() * FIREWORK_COLOURS.length)];
          sparks = sparks.concat(burst(width * (0.15 + Math.random() * 0.7), height * (0.12 + Math.random() * 0.33), colour));
          nextBurst = now + 1800 + Math.random() * 1400;
        }
        if (sparks.length) {
          sparks = stepSparks(sparks, dt);
          for (const spark of sparks) {
            ctx.globalAlpha = Math.min(1, spark.life);
            ctx.fillStyle = spark.colour;
            ctx.beginPath();
            ctx.arc(spark.x, spark.y, 1.6, 0, Math.PI * 2);
            ctx.fill();
          }
          ctx.fillStyle = '#ffffff';
        }
      }
      ctx.globalAlpha = 1;
    };

    const fit = () => {
      ratio = Math.min(1.5, window.devicePixelRatio || 1);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      flakes = makeFlakes(flakeCount(width, height), width, height);
      if (still) paint(0);
    };
    fit();
    window.addEventListener('resize', fit);
    const stop = still ? null : onFrame(paint);
    return () => {
      stop?.();
      window.removeEventListener('resize', fit);
    };
  }, [shown, reducedSetting]);

  if (!shown) return null;
  return <canvas ref={ref} className="snow" aria-hidden="true" data-flakes="snow"
                 data-fireworks={newYearsEve() ? 'on' : 'off'} />;
}

/** How many bulbs on a string this wide: one every 40 or so pixels, 10 to 48. */
export function lightCount(width: number): number {
  return Math.max(10, Math.min(48, Math.round(width / 40)));
}

const BULB_COLOURS = ['#ff4b4b', '#3ee07a', '#ffc93c', '#4aa8ff', '#ff7ad9'];

interface Bulb { x: number; y: number; angle: number; colour: string; delay: number; length: number }

/** A string of lights hanging in loops along the top edge: where each bulb hangs, and the wire. */
export function stringOfLights(width: number): { wire: string; bulbs: Bulb[] } {
  const count = lightCount(width);
  const loops = Math.max(3, Math.round(count / 4));
  const span = width / loops;
  const top = 3;
  const sag = 16;
  let wire = `M 0 ${top}`;
  for (let i = 0; i < loops; i += 1) {
    wire += ` Q ${(i + 0.5) * span} ${top + sag * 2} ${(i + 1) * span} ${top}`;
  }
  const bulbs: Bulb[] = Array.from({ length: count }, (_, i) => {
    const along = (i + 0.5) / count * loops;              // which loop, and how far along it
    const loop = Math.floor(along);
    const t = along - loop;
    const x = (loop + t) * span;
    const y = top + 4 * sag * t * (1 - t);                // the loop's height there: deepest (top + sag) in its middle
    const slope = (4 * sag * (1 - 2 * t)) / span;
    return { x, y, angle: (Math.atan(slope) * 180) / Math.PI,
             colour: BULB_COLOURS[i % BULB_COLOURS.length], delay: ((i * 37) % 23) / 10, length: 1.6 + ((i * 13) % 9) / 5 };
  });
  return { wire, bulbs };
}

/**
 * Christmas lights: a string of coloured bulbs in loops along the top of the screen, each twinkling at its own
 * pace. The twinkle is an endless style-sheet animation, so it runs on the shared frame clock with the rest
 * (lib/frames.ts, paceAnimations). With reduced motion the bulbs glow steadily. Not shown while the camera is up.
 */
export function ChristmasLights() {
  const on = useChristmas();
  const cameraOn = useStore((s) => s.cameraOn);
  const [width, setWidth] = useState(() => (typeof window === 'undefined' ? 1280 : window.innerWidth));

  useEffect(() => {
    if (!on) return undefined;
    const fit = () => setWidth(window.innerWidth);
    fit();
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  }, [on]);

  const lights = useMemo(() => stringOfLights(width), [width]);
  if (!on || cameraOn) return null;
  return (
    <svg className="xmas-lights" viewBox={`0 0 ${width} 34`} preserveAspectRatio="none" aria-hidden="true">
      <path className="xmas-lights__wire" d={lights.wire} />
      {lights.bulbs.map((bulb, i) => (
        <g key={i} transform={`translate(${bulb.x.toFixed(1)} ${bulb.y.toFixed(1)}) rotate(${bulb.angle.toFixed(1)})`}>
          <rect className="xmas-lights__cap" x="-2" y="-1" width="4" height="4" rx="1" />
          <circle className="xmas-lights__glow" cx="0" cy="8" r="8" fill={bulb.colour}
                  style={{ animationDelay: `${bulb.delay}s`, animationDuration: `${bulb.length}s` }} />
          <ellipse className="xmas-lights__bulb" cx="0" cy="7.5" rx="3" ry="4.6" fill={bulb.colour}
                   style={{ animationDelay: `${bulb.delay}s`, animationDuration: `${bulb.length}s` }} />
        </g>
      ))}
    </svg>
  );
}

/** The hat's shape, 120 wide and 100 tall, the middle of its brim at (60, 84). */
export function HatShape() {
  return (
    <g className="santa-hat">
      <path className="santa-hat__cone" d="M14 80 C 26 44, 52 14, 94 12 C 102 12, 106 20, 100 25 C 84 38, 90 58, 106 80 Z" />
      <path className="santa-hat__shade" d="M70 22 C 84 18, 96 18, 100 25 C 86 36, 90 58, 106 80 L 92 80 C 80 60, 74 40, 70 22 Z" />
      <rect className="santa-hat__fur" x="4" y="72" width="112" height="22" rx="11" />
      <circle className="santa-hat__fur" cx="99" cy="16" r="11" />
    </g>
  );
}

/** The small hat on JARVIS's name in the classic look (there's no core to wear it). */
export function ClassicHat() {
  const on = useChristmas();
  if (!on) return null;
  return (
    <svg className="classic-hat" viewBox="0 0 120 100" aria-hidden="true">
      <g className="santa-hat__drop"><HatShape /></g>
    </svg>
  );
}
