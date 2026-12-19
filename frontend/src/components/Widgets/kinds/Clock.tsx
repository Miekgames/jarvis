import type { KindProps } from '.';
import { useTick } from '../hooks';

/** The time, big, with the date under it. */
export function ClockWidget(_props: KindProps) {
  const now = new Date(useTick(true));
  return (
    <div className="w-clock">
      <div className="w-clock__time">
        {now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })}
        <span className="w-clock__sec">{String(now.getSeconds()).padStart(2, '0')}</span>
      </div>
      <div className="w-clock__date">{now.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' })}</div>
    </div>
  );
}
