import { useEffect, useRef, useState } from 'react';

import { onFrame } from '../lib/frames';
import { HOLIDAY_NAMES, LOOKS, pieceCount, themeNow, type Holiday, type ThemeLook } from '../lib/holidays';
import { useStore } from '../state/store';

/**
 * 3.0 (the owner's list 78): the holiday themes. Beyond Christmas mode (which keeps its own snow and lights), the
 * screen dresses up by itself on the day: embers and bats for Halloween week, confetti and sparks for New Year,
 * pink hearts for Valentine's (red is only for Ultron mode), shamrocks, Easter eggs, Fourth of July sparks,
 * Thanksgiving leaves and birthday balloons. Light, behind everything, off while the camera is on, still when
 * reduced motion is asked for. "Turn off holiday themes" stops it; "show me the Halloween theme" previews one.
 */

interface Piece { x: number; y: number; size: number; speed: number; drift: number; sway: number; phase: number;
  spin: number; turn: number; colour: string; alpha: number; look: ThemeLook }

function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

function makePieces(look: ThemeLook, width: number, height: number): Piece[] {
  const looks = look.also ? [look, look.also] : [look];
  return looks.flatMap((one) => Array.from({ length: pieceCount(one, width, height) }, (_, i) => {
    const near = Math.random();
    const big = one.shape === 'balloon' ? 14 + near * 10 : one.shape === 'bat' ? 9 + near * 7 : one.shape === 'ember' || one.shape === 'spark' ? 1.2 + near * 2 : 4 + near * 5;
    return {
      x: Math.random() * width, y: Math.random() * height, size: big,
      speed: (one.shape === 'balloon' ? 18 : one.shape === 'bat' ? 30 : 14) + near * 30,
      drift: 6 + Math.random() * 18, sway: 0.3 + Math.random() * 0.9, phase: Math.random() * Math.PI * 2,
      spin: Math.random() * Math.PI * 2, turn: (Math.random() - 0.5) * 2,
      colour: one.colours[i % one.colours.length], alpha: one.shape === 'bat' ? 0.55 : 0.35 + near * 0.5, look: one,
    };
  }));
}

function heart(ctx: CanvasRenderingContext2D, s: number) {
  ctx.beginPath();
  ctx.moveTo(0, s * 0.35);
  ctx.bezierCurveTo(-s, -s * 0.35, -s * 0.45, -s, 0, -s * 0.45);
  ctx.bezierCurveTo(s * 0.45, -s, s, -s * 0.35, 0, s * 0.35);
  ctx.fill();
}

function draw(ctx: CanvasRenderingContext2D, piece: Piece, now: number) {
  const s = piece.size;
  ctx.save();
  ctx.translate(piece.x, piece.y);
  ctx.globalAlpha = piece.alpha;
  ctx.fillStyle = piece.colour;
  ctx.strokeStyle = piece.colour;
  switch (piece.look.shape) {
    case 'ember':
    case 'spark': {
      const glow = piece.look.shape === 'spark' ? 0.6 + 0.4 * Math.sin(now / 160 + piece.phase) : 1;
      ctx.globalAlpha = piece.alpha * glow;
      ctx.beginPath();
      ctx.arc(0, 0, s, 0, Math.PI * 2);
      ctx.fill();
      break;
    }
    case 'confetti':
      ctx.rotate(piece.spin);
      ctx.scale(1, Math.abs(Math.sin(now / 400 + piece.phase)) + 0.15);
      ctx.fillRect(-s / 2, -s / 4, s, s / 2);
      break;
    case 'heart':
      ctx.rotate(Math.sin(now / 900 + piece.phase) * 0.3);
      heart(ctx, s);
      break;
    case 'shamrock':
      ctx.rotate(piece.spin);
      for (let leaf = 0; leaf < 3; leaf += 1) {
        ctx.save();
        ctx.rotate((leaf * Math.PI * 2) / 3);
        ctx.translate(0, -s * 0.45);
        heart(ctx, s * 0.55);
        ctx.restore();
      }
      ctx.fillRect(-s * 0.06, 0, s * 0.12, s * 0.8);
      break;
    case 'egg':
      ctx.rotate(Math.sin(now / 1100 + piece.phase) * 0.35);
      ctx.beginPath();
      ctx.ellipse(0, 0, s * 0.7, s, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = piece.alpha * 0.5;
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(-s * 0.7, -s * 0.12, s * 1.4, s * 0.16);
      break;
    case 'leaf':
      ctx.rotate(piece.spin);
      ctx.beginPath();
      ctx.ellipse(0, 0, s * 0.45, s, 0, 0, Math.PI * 2);
      ctx.fill();
      break;
    case 'bat': {
      const flap = Math.sin(now / 90 + piece.phase);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.quadraticCurveTo(-s * 0.6, -s * (0.3 + flap * 0.4), -s, s * 0.1);
      ctx.quadraticCurveTo(-s * 0.5, 0, 0, s * 0.25);
      ctx.quadraticCurveTo(s * 0.5, 0, s, s * 0.1);
      ctx.quadraticCurveTo(s * 0.6, -s * (0.3 + flap * 0.4), 0, 0);
      ctx.fill();
      break;
    }
    case 'balloon':
      ctx.rotate(Math.sin(now / 1400 + piece.phase) * 0.12);
      ctx.beginPath();
      ctx.ellipse(0, 0, s * 0.75, s, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = piece.alpha * 0.6;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, s);
      ctx.quadraticCurveTo(s * 0.3, s * 1.6, 0, s * 2.4);
      ctx.stroke();
      break;
    default:
      break;
  }
  ctx.restore();
}

export function useHolidayTheme(): Holiday | null {
  const settings = useStore((s) => s.settings as Record<string, unknown>);
  const [tick, setTick] = useState(0);
  useEffect(() => {                                   // a new day, or a preview ending, needs no reload
    const timer = window.setInterval(() => setTick((t) => t + 1), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  void tick;
  return themeNow(settings);
}

export function HolidayTheme() {
  const theme = useHolidayTheme();
  const cameraOn = useStore((s) => s.cameraOn);
  const reducedSetting = useStore((s) => !!s.settings.theme?.reduced_motion);
  const ref = useRef<HTMLCanvasElement>(null);
  const shown = !!theme && !cameraOn;

  useEffect(() => {
    if (theme) document.documentElement.dataset.holiday = theme;
    else delete document.documentElement.dataset.holiday;
    return () => { delete document.documentElement.dataset.holiday; };
  }, [theme]);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!shown || !theme || !canvas || !ctx) return undefined;
    const look = LOOKS[theme];
    const still = reducedSetting || prefersReducedMotion();
    let pieces: Piece[] = [];
    let width = 0;
    let height = 0;
    let ratio = 1;
    let last = 0;

    const paint = (now: number) => {
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0;
      last = now;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, width, height);
      for (const piece of pieces) {
        if (!still) {
          const way = piece.look.rise ? -1 : 1;
          piece.y += way * piece.speed * dt;
          piece.x += Math.sin((now / 1000) * piece.sway + piece.phase) * piece.drift * dt
            + (piece.look.shape === 'bat' ? piece.speed * 0.8 * dt : 0);
          piece.spin += piece.turn * dt;
          const off = piece.size * 3;
          if (way > 0 && piece.y - off > height) { piece.y = -off; piece.x = Math.random() * width; }
          if (way < 0 && piece.y + off < 0) { piece.y = height + off; piece.x = Math.random() * width; }
          if (piece.x < -off) piece.x = width + off;
          else if (piece.x > width + off) piece.x = -off;
        }
        draw(ctx, piece, now);
      }
      ctx.globalAlpha = 1;
    };

    const fit = () => {
      ratio = Math.min(1.5, window.devicePixelRatio || 1);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      pieces = makePieces(look, width, height);
      if (still) paint(0);
    };
    fit();
    window.addEventListener('resize', fit);
    const stop = still ? null : onFrame(paint);
    return () => {
      stop?.();
      window.removeEventListener('resize', fit);
    };
  }, [shown, theme, reducedSetting]);

  if (!shown || !theme) return null;
  return <canvas ref={ref} className="holiday" aria-label={`${HOLIDAY_NAMES[theme]} theme`} role="img" data-holiday={theme} />;
}
