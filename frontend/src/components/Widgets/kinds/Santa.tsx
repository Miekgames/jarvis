import { useEffect, useState } from 'react';

import type { KindProps } from '.';

/** Google's own Santa Tracker. Before Christmas Eve this page shows Santa's Village; on the 24th, Santa on the map. */
const TRACKER = 'https://santatracker.google.com/tracker.html';

/** The Santa tracker, at Christmas only (backend/services/widgets.py, SEASONS): Google's page in a frame. The frame
 *  runs Google's page and opens its links in a new tab; it can't move or reach this page, and isn't told its address. */
export function SantaWidget(_props: KindProps) {
  const [online, setOnline] = useState(() => navigator.onLine);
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
  if (!online) return <p className="w-empty">The Santa tracker needs the internet.</p>;
  return (
    <div className="w-santa">
      <iframe src={TRACKER} title="Google's Santa Tracker" referrerPolicy="no-referrer"
              sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox" />
    </div>
  );
}
