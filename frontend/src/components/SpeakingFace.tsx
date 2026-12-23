import { useEffect, useRef } from 'react';
import { useStore } from '../state/store';
import { TAU, faceShape, mouthFollow, type Pt } from '../lib/face';
import { onFrame } from '../lib/frames';

export { faceShown } from '../lib/face';

/** 3.0 (the owner's list 59): the speaking face. A face made of particles that sits inside the core in place of
 *  the hexagon. Its mouth opens with the loudness of JARVIS's own voice as it plays (the same real level that
 *  moves the particles), its eyes blink, widen a little while it listens and look up while it thinks.
 *  "show your face" keeps it there; "show your face when you talk" brings it only while JARVIS is speaking;
 *  "hide your face" puts the hexagon back. Nothing here is recorded or sent anywhere. */

export function SpeakingFace({ shown }: { shown: boolean }) {
  const ref = useRef<HTMLCanvasElement | null>(null);
  const shownRef = useRef(shown);
  shownRef.current = shown;

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    let open = 0;
    let fade = 0;
    let blinkAt = performance.now() + 2500;
    let dots: Pt[] = [];
    // A few loose motes inside the head, so it reads as a cloud of particles rather than a line drawing.
    const motes: { x: number; y: number; p: number }[] = Array.from({ length: 46 }, (_, i) => {
      const a = (i * 2.399) % TAU, r = Math.sqrt((i + 0.5) / 46) * 0.5;
      return { x: Math.cos(a) * r, y: 0.02 + Math.sin(a) * r * 1.3, p: i * 1.7 };
    });

    const frame = (now: number) => {
      const s = useStore.getState();
      fade += ((shownRef.current ? 1 : 0) - fade) * 0.12;
      const size = canvas.clientWidth;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      if (canvas.width !== Math.round(size * dpr)) { canvas.width = Math.round(size * dpr); canvas.height = Math.round(size * dpr); }
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      if (fade < 0.02) return;

      const speaking = s.state === 'speaking';
      open = mouthFollow(open, speaking ? s.amplitude : 0);
      let eye = s.state === 'listening' ? 1.3 : 1;
      if (now > blinkAt) {
        const t = (now - blinkAt) / 150;
        eye *= t < 1 ? 1 - t * 0.9 : t < 2 ? 0.1 + (t - 1) * 0.9 : 1;
        if (t >= 2) blinkAt = now + 2600 + Math.random() * 3400;
      }
      const thinking = s.state === 'thinking' || s.state === 'working';
      const look: Pt = thinking ? [-0.03 + Math.sin(now / 900) * 0.02, -0.025] : [0, 0];
      const brow = s.state === 'listening' ? 0.03 : thinking ? 0.015 : 0;
      const { pts, bright } = faceShape(open, eye, look, brow);
      if (dots.length !== pts.length) dots = pts.map((p) => [p[0], p[1]] as Pt);

      const red = document.documentElement.classList.contains('ultron');
      const rgb = red ? '255, 90, 90' : '150, 225, 255';
      const half = canvas.width / 2;
      const scale = half * 0.92;
      ctx.globalCompositeOperation = 'lighter';
      pts.forEach((target, i) => {
        const d = dots[i];
        d[0] += (target[0] - d[0]) * 0.35;
        d[1] += (target[1] - d[1]) * 0.35;
        const wobble = reduced ? 0 : 0.006;
        const x = half + (d[0] + Math.sin(now / 700 + i) * wobble) * scale;
        const y = half + (d[1] + Math.cos(now / 800 + i * 1.3) * wobble) * scale;
        const strong = i < bright;
        ctx.fillStyle = `rgba(${rgb}, ${(strong ? 0.95 : 0.5) * fade})`;
        ctx.beginPath();
        ctx.arc(x, y, (strong ? 1.7 : 1.3) * dpr, 0, TAU);
        ctx.fill();
      });
      motes.forEach((m) => {
        const x = half + (m.x + (reduced ? 0 : Math.sin(now / 1500 + m.p) * 0.03)) * scale;
        const y = half + (m.y + (reduced ? 0 : Math.cos(now / 1700 + m.p) * 0.03)) * scale;
        ctx.fillStyle = `rgba(${rgb}, ${0.22 * fade})`;
        ctx.beginPath();
        ctx.arc(x, y, 1 * dpr, 0, TAU);
        ctx.fill();
      });
      ctx.globalCompositeOperation = 'source-over';
    };
    return onFrame(frame);
  }, []);

  return <canvas ref={ref} className="core__face" aria-hidden="true" />;
}
