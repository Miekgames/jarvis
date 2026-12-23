import { useEffect, useRef, useState } from 'react';

import { onFrame } from '../lib/frames';
import { HatShape, useChristmas } from './Christmas';
import { SpeakingFace, faceShown } from './SpeakingFace';
import { HoloSphere } from './HoloSphere';
import { homeLook } from '../lib/holo';
import { MoodFader, withVoice } from '../lib/mood';
import { PACE } from '../lib/opening';
import { corePlace, stageMode } from '../lib/stage';
import { useStore } from '../state/store';

/**
 * The assistant core: JARVIS's own mark (a hexagon round a point, as on its icon) inside layered rings --
 * a thick glowing ring, a dial ring with tick marks, a faint inner circle, its name along the bottom arc --
 * framed by four corner brackets, with a few particles drifting round the outside.
 *
 * It sits in the middle while idle and shrinks to the bottom-right corner while JARVIS works, shows results
 * or has the camera up. It assembles itself when the screen wakes (the rings fly in tilted, a laser line cuts
 * through them, then they lie flat and lock) and comes apart the same way when it goes to sleep.
 *
 * Kept light: one loop on the shared clock (lib/frames.ts), no React render per frame, and it only changes what the
 * GPU can do cheaply -- each ring is drawn once and turned as a whole layer, and the breathing and the voice
 * move opacity. The particles are a few dots on a small canvas. Speed, glow and breathing follow the
 * time-of-day mood (lib/mood.ts) and, while it speaks, the voice. With reduced motion it stands still.
 */

const WAKE_MS = 1700 * PACE;
const DISMISS_MS = 900;
const PARTICLES = 22;
/** Louder than this is its voice, not silence. */
const SPEAKING = 0.02;

/** Degrees a second at normal speed, per ring (negative turns the other way). */
const SPIN = { dial: 4, thick: -11, thin: 17, mark: -2.5 };
type Ring = keyof typeof SPIN;

/** How the state speeds things up. */
const STATE_SPIN: Record<string, number> = { listening: 1.7, thinking: 2.3, working: 1.8, speaking: 1.2 };

const STATE_WORD: Record<string, string> = {
  idle: 'STANDING BY', listening: 'LISTENING', thinking: 'THINKING', speaking: 'SPEAKING', working: 'WORKING',
  error: 'FAULT', offline: 'OFFLINE', sleep: 'ASLEEP',
};

// The thick ring's gaps: 2 * pi * 130 = 816.8 round.
const THICK_DASH = '210 10 120 10 300 10 150 6.8';

function hexagon(r: number, cx = 200, cy = 200): string {
  return Array.from({ length: 6 }, (_, i) => {
    const a = (Math.PI / 3) * i - Math.PI / 2;
    return `${(cx + r * Math.cos(a)).toFixed(1)},${(cy + r * Math.sin(a)).toFixed(1)}`;
  }).join(' ');
}

function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

const PARTICLE_SPECS = Array.from({ length: PARTICLES }, (_, i) => ({
  angle: (i / PARTICLES) * Math.PI * 2 + (i % 3) * 0.37,
  radius: 176 + ((i * 37) % 23),
  speed: (0.05 + ((i * 13) % 7) / 60) * (i % 2 ? 1 : -0.6),
  size: 0.9 + ((i * 7) % 5) / 4,
}));

export function HudCore() {
  const sleeping = useStore((s) => s.sleeping);
  const bootOver = useStore((s) => s.bootOver);
  const state = useStore((s) => s.state);
  const mood = useStore((s) => s.mood);
  const moodKnown = useStore((s) => s.moodKnown);
  const cameraOn = useStore((s) => s.cameraOn);
  const works = useStore((s) => s.works);
  const chipped = useStore((s) => s.chipped);
  const board = useStore((s) => s.board);
  const name = useStore((s) => s.settings.personality?.name as string | undefined);
  const faceMode = useStore((s) => s.settings.speaking_face);
  const look = homeLook(useStore((s) => s.settings.home_look));
  const reducedSetting = useStore((s) => !!s.settings.theme?.reduced_motion);
  const reduced = reducedSetting || prefersReducedMotion();
  const christmas = useChristmas();

  const [phase, setPhase] = useState<'wake' | 'live' | 'dismiss' | 'gone'>(sleeping || !bootOver ? 'gone' : 'wake');
  const mode = stageMode(works.filter((w) => !chipped.includes(w.id)), board, Date.now());
  const place = corePlace(mode, cameraOn);

  // Wake once the start-up screen has gone, and on waking; come apart on sleep.
  useEffect(() => {
    if (!bootOver) return;
    if (sleeping) {
      setPhase((p) => (p === 'gone' ? 'gone' : 'dismiss'));
      const timer = window.setTimeout(() => setPhase('gone'), reduced ? 0 : DISMISS_MS);
      return () => window.clearTimeout(timer);
    }
    setPhase('wake');
    const timer = window.setTimeout(() => setPhase('live'), reduced ? 0 : WAKE_MS);
    return () => window.clearTimeout(timer);
  }, [sleeping, reduced, bootOver]);

  // "Wake up, Jarvis" while it's already on screen: it assembles again (lib/opening.ts).
  useEffect(() => {
    let timer = 0;
    const again = () => {
      setPhase('gone');
      window.requestAnimationFrame(() => setPhase('wake'));
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setPhase('live'), WAKE_MS);
    };
    window.addEventListener('jarvis:open-again', again);
    return () => { window.clearTimeout(timer); window.removeEventListener('jarvis:open-again', again); };
  }, []);

  const rootRef = useRef<HTMLDivElement>(null);
  const backRef = useRef<HTMLDivElement>(null);
  const bloomRef = useRef<HTMLDivElement>(null);
  const lidRef = useRef<HTMLDivElement>(null);
  const hotRef = useRef<HTMLDivElement>(null);
  const spinRefs = {
    dial: useRef<HTMLDivElement>(null), thick: useRef<HTMLDivElement>(null),
    thin: useRef<HTMLDivElement>(null), mark: useRef<HTMLDivElement>(null),
  };
  const dotsRef = useRef<HTMLCanvasElement>(null);
  const fader = useRef(new MoodFader());
  const live = useRef({ amplitude: 0, state: 'idle', idle: true });
  // With reduced motion the loop draws once and stops: this draws it once more when something has changed.
  const redraw = useRef<() => void>(() => undefined);
  // Kept across restarts of the loop, so a change of mood or state never makes the rings jump.
  const angles = useRef<Record<Ring, number>>({ dial: 0, thick: 0, thin: 0, mark: 0 });
  const orbit = useRef(PARTICLE_SPECS.map((p) => p.angle));

  // The first mood the PC reports is taken as it is; later changes fade in over a minute.
  useEffect(() => { if (moodKnown) fader.current.set(mood); }, [mood, moodKnown]);
  // The voice and the state, read by the loop without re-rendering it.
  useEffect(() => useStore.subscribe((s) => {
    const was = live.current.amplitude > SPEAKING;
    const changed = live.current.state !== s.state;
    live.current.amplitude = s.amplitude;
    live.current.state = s.state;
    if (changed || was !== s.amplitude > SPEAKING) redraw.current();
  }), []);
  useEffect(() => {
    live.current.idle = place === 'center';
    redraw.current();
  }, [place]);

  // Size, and the corner's scale, follow the window.
  useEffect(() => {
    const fit = () => {
      const vw = window.innerWidth;
      const size = Math.min(window.innerHeight * 0.52, vw * 0.52, 520);
      const root = document.documentElement;
      root.style.setProperty('--core-size', `${Math.round(size)}px`);
      // In the corner it sits beside the chat bar when there's room (so it never covers the board or the
      // working card), otherwise just above it.
      const bar = Math.min(720, vw - 48);
      const rail = vw > 640 ? 40 : 0;
      const room = vw - rail - (vw + bar) / 2 - 16;
      const small = room >= 84 ? Math.min(124, room) : 104;
      const cx = rail + 10 + small / 2;
      const cy = room >= 84 ? Math.max(91, small / 2 + 22) : 154 + small / 2 + 10;
      root.style.setProperty('--core-small', String(Math.min(1, small / size)));
      root.style.setProperty('--core-cx', `${Math.round(cx)}px`);
      root.style.setProperty('--core-cy', `${Math.round(cy)}px`);
      const canvas = dotsRef.current;
      if (canvas) {
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        canvas.width = Math.round(size * dpr);
        canvas.height = Math.round(size * dpr);
      }
      redraw.current();
    };
    fit();
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  }, [phase === 'gone']);  // eslint-disable-line react-hooks/exhaustive-deps

  // The loop.
  useEffect(() => {
    if (phase === 'gone') return;
    let last = performance.now();
    let stop: (() => void) | null = null;
    let frames = 0;
    let dotColour = '';
    const paint = (now: number) => {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const speaking = live.current.amplitude > SPEAKING;
      // Reduced motion: a steady glow while it speaks, not one that jumps with each word.
      const look = withVoice(fader.current.look(), reduced ? (speaking ? 0.5 : 0) : live.current.amplitude);
      const stateSpin = STATE_SPIN[live.current.state] ?? 1;
      const breath = reduced ? 0.5 : 0.5 + 0.5 * Math.sin((now / 1000) * ((2 * Math.PI) / Math.max(1, look.breathS)));
      if (!reduced) {
        for (const key of Object.keys(SPIN) as Ring[]) {
          angles.current[key] = (angles.current[key] + SPIN[key] * look.spin * stateSpin * dt) % 360;
          const el = spinRefs[key].current;
          if (el) el.style.transform = `rotate(${angles.current[key].toFixed(2)}deg)`;
        }
        const canvas = dotsRef.current;
        // In the corner the dots are faded out: nothing to draw until it's back in the middle.
        const ctx = live.current.idle ? canvas?.getContext('2d') : null;
        if (canvas && ctx) {
          const k = canvas.width / 400;
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          // The dots' colour is the theme's (it changes with Ultron mode): looked up now and then, not every frame.
          if (frames % 90 === 0) dotColour = getComputedStyle(canvas).color;
          frames += 1;
          ctx.fillStyle = dotColour;
          for (let i = 0; i < PARTICLE_SPECS.length; i += 1) {
            const p = PARTICLE_SPECS[i];
            orbit.current[i] += p.speed * look.particles * dt;
            const r = p.radius + Math.sin(now / 1700 + i) * 3;
            ctx.globalAlpha = 0.35 + 0.4 * ((Math.sin(now / 900 + i * 1.7) + 1) / 2);
            ctx.beginPath();
            ctx.arc((200 + r * Math.cos(orbit.current[i])) * k, (200 + r * Math.sin(orbit.current[i])) * k,
                    p.size * k, 0, Math.PI * 2);
            ctx.fill();
          }
          ctx.globalAlpha = 1;
        }
      }
      const glow = Math.min(1.6, look.glow * (0.7 + 0.3 * breath));
      if (bloomRef.current) bloomRef.current.style.opacity = Math.min(1, glow * 0.75).toFixed(3);
      if (hotRef.current) hotRef.current.style.opacity = Math.min(1, 0.25 + glow * 0.55).toFixed(3);
      if (lidRef.current) lidRef.current.style.opacity = (live.current.idle && !speaking ? look.droop : 0).toFixed(3);
      if (backRef.current) backRef.current.style.opacity = (0.45 + 0.4 * breath * Math.min(1.2, look.glow)).toFixed(3);
      if (reduced && !fader.current.fading()) { stop?.(); stop = null; }
    };
    const go = () => { if (!stop) stop = onFrame(paint); };
    go();
    redraw.current = go;
    return () => {
      stop?.();
      redraw.current = () => undefined;
    };
  }, [phase, reduced, mood]);  // eslint-disable-line react-hooks/exhaustive-deps

  if (phase === 'gone') return null;
  const word = STATE_WORD[state] ?? String(state).toUpperCase();
  const label = `${(name || 'JARVIS').toUpperCase().split('').join('.')} · ${word}`;

  return (
    <>
      <div ref={backRef} className="core-backdrop" aria-hidden="true" />
      <div ref={rootRef}
           className={`core core--${place} core--${phase} core--${state} ${reduced ? 'core--still' : ''}${faceShown(faceMode, state) ? ' core--face' : ''}${look === 'hologram' ? ' core--holo' : ''}`}
           role="img" aria-label={`${name || 'JARVIS'}: ${word.toLowerCase()}`}>
        <div ref={bloomRef} className="core__bloom" />
        <div className="core__layer core__layer--dial">
          <div ref={spinRefs.dial} className="core__spin">
            <svg viewBox="0 0 400 400">
              <circle cx="200" cy="200" r="168" className="core__dial" />
              {Array.from({ length: 120 }, (_, i) => {
                const a = (i / 120) * Math.PI * 2;
                const long = i % 10 === 0;
                const r1 = long ? 157 : 163;
                return (
                  <line key={i} className={long ? 'core__tick core__tick--long' : 'core__tick'}
                        x1={(200 + r1 * Math.cos(a)).toFixed(2)} y1={(200 + r1 * Math.sin(a)).toFixed(2)}
                        x2={(200 + 168 * Math.cos(a)).toFixed(2)} y2={(200 + 168 * Math.sin(a)).toFixed(2)} />
                );
              })}
            </svg>
          </div>
        </div>
        <div className="core__layer core__layer--thick">
          <div ref={spinRefs.thick} className="core__spin">
            <svg viewBox="0 0 400 400">
              <circle cx="200" cy="200" r="130" className="core__thick" strokeDasharray={THICK_DASH} />
            </svg>
            <div ref={hotRef} className="core__hot">
              <svg viewBox="0 0 400 400">
                <circle cx="200" cy="200" r="130" className="core__thick-hot" strokeDasharray={THICK_DASH} />
              </svg>
            </div>
          </div>
        </div>
        <div className="core__layer core__layer--thin">
          <div ref={spinRefs.thin} className="core__spin">
            <svg viewBox="0 0 400 400">
              <circle cx="200" cy="200" r="110" className="core__thin" />
            </svg>
          </div>
          <svg viewBox="0 0 400 400" className="core__fixed">
            <circle cx="200" cy="200" r="92" className="core__inner" />
          </svg>
        </div>
        <div className="core__layer core__layer--mark">
          <div ref={spinRefs.mark} className="core__spin">
            <svg viewBox="0 0 400 400">
              <polygon points={hexagon(44)} className="core__hex" />
              <polygon points={hexagon(30)} className="core__hex core__hex--inner" />
            </svg>
          </div>
          <svg viewBox="0 0 400 400" className="core__fixed">
            <circle cx="200" cy="200" r="12" className="core__point" />
            <defs>
              <path id="core-arc" d="M 49.3 226.6 A 153 153 0 0 0 350.7 226.6" />
            </defs>
            <text className="core__arc-text">
              <textPath href="#core-arc" startOffset="50%" textAnchor="middle">{label}</textPath>
            </text>
          </svg>
        </div>
        {look === 'hologram' ? <HoloSphere /> : null}
        {faceMode === 'on' || faceMode === 'talking' ? <SpeakingFace shown={faceShown(faceMode, state)} /> : null}
        <canvas ref={dotsRef} className="core__particles" aria-hidden="true" />
        <svg className="core__brackets" viewBox="0 0 400 400" aria-hidden="true">
          <path d="M 14 46 L 14 14 L 46 14" />
          <path d="M 354 14 L 386 14 L 386 46" />
          <path d="M 386 354 L 386 386 L 354 386" />
          <path d="M 46 386 L 14 386 L 14 354" />
        </svg>
        {christmas && (
          // Christmas mode: a Santa hat sitting tilted on the top left of the dial ring (it doesn't turn with it).
          <svg className="core__hat" viewBox="0 0 400 400" aria-hidden="true">
            <g transform="translate(136 61) rotate(-25) translate(-60 -84)">
              <g className="santa-hat__drop"><HatShape /></g>
            </g>
          </svg>
        )}
        <div ref={lidRef} className="core__lid" />
        <div className="core__laser" />
      </div>
    </>
  );
}
