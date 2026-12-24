import { useEffect, useRef, useState } from 'react';

import type { KindProps } from '.';
import { useTick } from '../hooks';

/** Google's own Santa Tracker. Before Christmas Eve this page shows Santa's Village; on the 24th, Santa on the map. */
const TRACKER = 'https://santatracker.google.com/tracker.html';

/* While Santa is out (24 and 25 December), only the clear part of Google's map is shown (the owner, 24 Dec 2026:
 * "the thing that says where santas going next is blocking the tracker"). Google's map is about 720px tall at any
 * size, with its cards (live feed, gifts, next stop, the next city's photos) and the cookie notice along the bottom
 * from about 490px down; on a narrow page the city card pops up over the map at each stop, on a wide one it sits off
 * to the side. So the page is drawn PAGE_W or more wide and PAGE_H tall, and only its top CLEAR px, scaled to the
 * widget's height, are seen: the middle of the map with Santa on it, nothing over him. (Measured 24 Dec 2026. "Where's
 * Santa?" says the next stop.) The rest of December the village is shown whole, as Google draws it. */
const CLEAR = 488;
const PAGE_W = 1000;
const PAGE_H = 760;

/** Where the frame goes so the box shows the middle of Google's clear map, filling the box. */
export function santaFit(boxW: number, boxH: number): { scale: number; width: number; left: number } {
  const scale = Math.max(0.1, boxH / CLEAR);
  const width = Math.max(PAGE_W, boxW / scale);
  return { scale, width, left: (boxW - width * scale) / 2 };
}

/** Santa's out on Christmas Eve and comes home on Christmas morning. */
export function santaOut(now: Date): boolean {
  return now.getMonth() === 11 && (now.getDate() === 24 || now.getDate() === 25);
}

/** The Santa tracker, at Christmas only (backend/services/widgets.py, SEASONS): Google's page in a frame. The frame
 *  runs Google's page and opens its links in a new tab; it can't move or reach this page, and isn't told its address. */
export function SantaWidget(_props: KindProps) {
  const [online, setOnline] = useState(() => navigator.onLine);
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  useTick(true, 60_000);                                    // the day can change while it's up
  const out = santaOut(new Date());
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    return () => {
      window.removeEventListener('online', on);
      window.removeEventListener('offline', off);
    };
  }, []);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      const w = Math.round(el.clientWidth);
      const h = Math.round(el.clientHeight);
      setSize((was) => (was && was.w === w && was.h === h ? was : w && h ? { w, h } : null));
    };
    measure();
    const sizes = new ResizeObserver(measure);
    sizes.observe(el);
    return () => sizes.disconnect();
  }, [online]);
  if (!online) return <p className="w-empty">The Santa tracker needs the internet.</p>;
  const fit = out && size ? santaFit(size.w, size.h) : null;
  return (
    <div className={`w-santa${fit ? ' w-santa--map' : ''}`} ref={box}>
      <iframe src={TRACKER} title="Google's Santa Tracker" referrerPolicy="no-referrer"
              sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"
              style={fit ? { width: `${fit.width}px`, height: `${PAGE_H}px`, left: `${fit.left}px`,
                             transform: `scale(${fit.scale})` } : undefined} />
    </div>
  );
}
