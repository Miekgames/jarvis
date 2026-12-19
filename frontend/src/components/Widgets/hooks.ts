import { useEffect, useState } from 'react';

import { SMALL_UNDER } from '../../lib/widgets';
import { useStore } from '../../state/store';

/** Runs `load` now, on `event`, whenever the page comes back into view or reconnects, and every `everyMs` if given. */
export function useFresh(load: () => void | Promise<void>, events: string[] = [], everyMs = 0): void {
  const connected = useStore((s) => s.connected);
  useEffect(() => { void load(); }, [load, connected]);
  const names = events.join(' ');
  useEffect(() => {
    const again = () => void load();
    const back = () => { if (document.visibilityState === 'visible') void load(); };
    const list = names ? names.split(' ') : [];
    list.forEach((name) => window.addEventListener(name, again));
    if (everyMs) document.addEventListener('visibilitychange', back);
    const timer = everyMs ? window.setInterval(back, everyMs) : 0;
    return () => {
      list.forEach((name) => window.removeEventListener(name, again));
      document.removeEventListener('visibilitychange', back);
      if (timer) window.clearInterval(timer);
    };
  }, [load, names, everyMs]);
}

/** The time, every `everyMs` while `active`. */
export function useTick(active: boolean, everyMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    let timer = 0;
    // In step with the clock, so a minute turns over when the minute does.
    const next = () => { timer = window.setTimeout(() => { setNow(Date.now()); next(); }, everyMs - (Date.now() % everyMs) + 5); };
    next();
    return () => window.clearTimeout(timer);
  }, [active, everyMs]);
  return now;
}

/** Whether this window has the phone's layout (lib/widgets.ts SMALL_UNDER). */
export function useSmall(): boolean {
  const [small, setSmall] = useState(() => window.innerWidth < SMALL_UNDER);
  useEffect(() => {
    const look = () => setSmall(window.innerWidth < SMALL_UNDER);
    look();
    window.addEventListener('resize', look);
    return () => window.removeEventListener('resize', look);
  }, []);
  return small;
}
