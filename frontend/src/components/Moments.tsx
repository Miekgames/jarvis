import { useEffect, useRef, useState, type CSSProperties } from 'react';

import type { Moment } from '../lib/moments';
import { AT, calm, PACE, untilOpening } from '../lib/opening';
import { corePlace, stageMode } from '../lib/stage';
import { useStore } from '../state/store';

const LASTS: Record<Moment | 'opening', number> = {
  opening: 1500 * PACE, heard: 800, sent: 1250, remembered: 1300, timer: 2000, failed: 700,
};
const MOTES = 14;

/**
 * The opening wave, and the small animations round the core when something happens (lib/moments.ts).
 *
 * Transforms and opacity only, one at a time, gone within two seconds, and nothing at all with Reduce motion.
 * The rings start where the core is: in the middle, or in its corner while a job or a board has the screen.
 */
export function Moments() {
  const [shown, setShown] = useState<{ kind: Moment | 'opening'; at: number } | null>(null);
  const works = useStore((s) => s.works);
  const chipped = useStore((s) => s.chipped);
  const board = useStore((s) => s.board);
  const cameraOn = useStore((s) => s.cameraOn);
  const place = corePlace(stageMode(works.filter((w) => !chipped.includes(w.id)), board, Date.now()), cameraOn);
  const waiting = useRef(0);

  useEffect(() => {
    const show = (kind: Moment | 'opening') => { if (!calm()) setShown({ kind, at: Date.now() }); };
    const open = () => {
      window.clearTimeout(waiting.current);
      waiting.current = window.setTimeout(() => {
        show('opening');
        window.dispatchEvent(new CustomEvent('jarvis:wave'));        // the particles ride it too (ParticleStage)
      }, untilOpening(AT.wave));
    };
    const on = (event: Event) => show((event as CustomEvent<Moment>).detail);
    const heard = () => show('heard');
    // The opening may have begun a moment before this was on the page.
    if (untilOpening(AT.wave) > 0) open();
    window.addEventListener('jarvis:opening', open);
    window.addEventListener('jarvis:moment', on);
    window.addEventListener('jarvis:wakeword', heard);
    return () => {
      window.clearTimeout(waiting.current);
      window.removeEventListener('jarvis:opening', open);
      window.removeEventListener('jarvis:moment', on);
      window.removeEventListener('jarvis:wakeword', heard);
    };
  }, []);

  useEffect(() => {
    if (!shown) return;
    const root = document.documentElement;
    const name = `moment-${shown.kind}`;         // the core itself joins in for some of them (global.css)
    root.classList.add(name);
    const timer = window.setTimeout(() => setShown(null), LASTS[shown.kind]);
    return () => { window.clearTimeout(timer); root.classList.remove(name); };
  }, [shown]);

  if (!shown) return null;
  return (
    <div className={`moment moment--${shown.kind} moment--${place}`} key={shown.at} aria-hidden="true">
      {['opening', 'heard', 'timer', 'sent'].includes(shown.kind) && <><i className="moment__ring" /><i className="moment__ring" /><i className="moment__ring" /></>}
      {shown.kind === 'sent' && (
        <span className="moment__flight">
          <i className="moment__trail" />
          <svg viewBox="0 0 24 24" width="30" height="30"><path d="M2 12 22 3l-5.5 18-4.2-7.3z M22 3 12.3 13.7" /></svg>
        </span>
      )}
      {shown.kind === 'remembered' && Array.from({ length: MOTES }, (_, i) => (
        <i className="moment__mote" key={i} style={{ '--turn': `${(360 / MOTES) * i}deg`, '--late': `${(i % 5) * 60}ms` } as CSSProperties} />
      ))}
    </div>
  );
}
