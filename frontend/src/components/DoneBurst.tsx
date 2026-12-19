import { useEffect, useRef, useState } from 'react';

import { useStore } from '../state/store';

/**
 * 2.2: the small celebration when a job finishes -- a ring that opens out from
 * the core and a check mark that fades, about a second, then gone.
 *
 * Fired by the 'jarvis:done' window event: a task or goal finished, or a reply
 * that got something done (made, set, sent) or finished a job of several steps.
 * CSS only (transform and opacity), so it costs next to nothing on a slow PC;
 * nothing at all with Settings → Reduce motion or the system's reduced motion.
 * At most one every two and a half seconds, so a burst of work isn't a light show.
 */
export function DoneBurst() {
  const reduced = useStore((s) => !!s.settings.theme?.reduced_motion);
  const [shown, setShown] = useState(0);
  const last = useRef(0);

  useEffect(() => {
    const onDone = () => {
      if (reduced || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
      const now = Date.now();
      if (now - last.current < 2500) return;
      last.current = now;
      setShown(now);
    };
    // A message that went out has an animation of its own (Moments.tsx): not both at once.
    const onMoment = () => { last.current = Date.now(); };
    window.addEventListener('jarvis:done', onDone);
    window.addEventListener('jarvis:moment', onMoment);
    return () => {
      window.removeEventListener('jarvis:done', onDone);
      window.removeEventListener('jarvis:moment', onMoment);
    };
  }, [reduced]);

  useEffect(() => {
    if (!shown) return;
    const timer = window.setTimeout(() => setShown(0), 1300);
    return () => window.clearTimeout(timer);
  }, [shown]);

  if (!shown) return null;
  return (
    <div className="done-burst" key={shown} aria-hidden="true">
      <span className="done-burst__ring" />
      <span className="done-burst__ring done-burst__ring--late" />
      <svg className="done-burst__check" viewBox="0 0 24 24" width="34" height="34">
        <path d="M5 12.5l4.2 4.2L19 7" fill="none" stroke="currentColor" strokeWidth="2.2"
              strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </div>
  );
}
