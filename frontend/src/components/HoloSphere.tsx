import { useEffect, useRef } from 'react';

import { onFrame } from '../lib/frames';
import { ballRadius, spherePoints, spinSpeed, turn } from '../lib/holo';
import { useStore } from '../state/store';

/** 3.0 (the owner's list 60): the hologram home look. Inside the core's rings (they stay, as on every look), a
 *  sphere of light dots floats over a glowing ring. The sphere sits in the middle of the background's thin circles,
 *  just inside the second one (the owner's choice, 2026-12-23: no tiles under it). It turns faster while JARVIS thinks and swells with its voice.
 *  "switch to the hologram home screen" turns it on; "back to the rings" turns it off. */

const TAU = Math.PI * 2;

/** The background swirl's size (its rings are measured on it), read when the window changes, not every frame. */
function swirlSize(): [number, number] {
  const field = document.querySelector<HTMLCanvasElement>('.field-canvas');
  if (!field) return [0, 0];
  const style = getComputedStyle(field);
  if (style.visibility === 'hidden' || style.display === 'none') return [0, 0];
  const box = field.getBoundingClientRect();
  return [box.width, box.height];
}

export function HoloSphere() {
  const ref = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return undefined;
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    const dots = spherePoints(380);
    let spin = 0;
    let swell = 0;
    let last = performance.now();
    let swirl = swirlSize();
    const measure = () => { swirl = swirlSize(); };
    window.addEventListener('resize', measure);
    const settle = window.setTimeout(measure, 1500);        // the swirl may start after the core
    const stop = onFrame((time) => {
      const s = useStore.getState();
      const dt = Math.min(0.1, (time - last) / 1000);
      last = time;
      if (!reduced) spin += spinSpeed(s.state) * dt;
      const level = s.state === 'speaking' ? Math.min(1, Math.max(0, s.amplitude)) : 0;
      swell += (level - swell) * 0.3;

      const w = canvas.clientWidth;
      if (!w) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      if (canvas.width !== Math.round(w * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(w * dpr); }
      const size = canvas.width;
      const k = size / w;
      ctx.clearRect(0, 0, size, size);
      const red = document.documentElement.classList.contains('ultron');
      const rgb = red ? '255, 90, 90' : '120, 215, 255';
      // The ball: in the middle, where the background's circles are centred, just inside the second one.
      const base = ballRadius(swirl[0], swirl[1], w) * k;
      const cx = size / 2, cy = size / 2, R = base * (1 + swell * 0.06);
      // The glowing ring it floats over, just below it.
      const ringY = Math.min(size * 0.9, cy + base * 1.2), ringRx = base * 1.3, ringRy = base * 0.26;

      // The beam from the ring up to the sphere.
      const beam = ctx.createLinearGradient(0, ringY, 0, cy);
      beam.addColorStop(0, `rgba(${rgb}, 0.2)`);
      beam.addColorStop(1, `rgba(${rgb}, 0)`);
      ctx.fillStyle = beam;
      ctx.beginPath();
      ctx.moveTo(cx - ringRx * 0.82, ringY);
      ctx.lineTo(cx - R * 0.55, cy + R * 0.2);
      ctx.lineTo(cx + R * 0.55, cy + R * 0.2);
      ctx.lineTo(cx + ringRx * 0.82, ringY);
      ctx.closePath();
      ctx.fill();

      // The ring: two glowing ellipses and dots running round them.
      ctx.save();
      ctx.shadowColor = `rgba(${rgb}, 0.9)`;
      ctx.shadowBlur = 14 * dpr;
      ctx.strokeStyle = `rgba(${rgb}, 0.85)`;
      ctx.lineWidth = 2.2 * dpr;
      ctx.beginPath();
      ctx.ellipse(cx, ringY, ringRx, ringRy, 0, 0, TAU);
      ctx.stroke();
      ctx.lineWidth = 1 * dpr;
      ctx.strokeStyle = `rgba(${rgb}, 0.4)`;
      ctx.beginPath();
      ctx.ellipse(cx, ringY + ringRy * 0.35, ringRx * 0.78, ringRy * 0.72, 0, 0, TAU);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = `rgba(${rgb}, 0.9)`;
      for (let i = 0; i < 24; i += 1) {
        const a = (i / 24) * TAU + spin * 0.6;
        const front = Math.sin(a) > 0;
        ctx.globalAlpha = front ? 0.95 : 0.35;
        ctx.beginPath();
        ctx.arc(cx + Math.cos(a) * ringRx, ringY + Math.sin(a) * ringRy, (front ? 1.6 : 1.1) * dpr, 0, TAU);
        ctx.fill();
      }
      ctx.globalAlpha = 1;

      // The sphere: a soft glow, then the dots, back ones faint and small.
      const glow = ctx.createRadialGradient(cx, cy, R * 0.2, cx, cy, R * 1.35);
      glow.addColorStop(0, `rgba(${rgb}, ${0.16 + swell * 0.1})`);
      glow.addColorStop(1, `rgba(${rgb}, 0)`);
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.35, 0, TAU);
      ctx.fill();
      ctx.globalCompositeOperation = 'lighter';
      const bright = s.state === 'listening' ? 1 : 0.85;
      for (const d of turn(dots, spin, 0.38)) {
        ctx.fillStyle = `rgba(${rgb}, ${(0.12 + d.depth * 0.8) * bright})`;
        ctx.beginPath();
        ctx.arc(cx + d.x * R, cy + d.y * R, (0.6 + d.depth * 1.3) * dpr, 0, TAU);
        ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';
    });
    return () => {
      stop();
      window.removeEventListener('resize', measure);
      window.clearTimeout(settle);
    };
  }, []);

  return <canvas ref={ref} className="core__holo" aria-hidden="true" />;
}
