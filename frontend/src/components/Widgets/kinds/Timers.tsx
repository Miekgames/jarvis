import type { KindProps } from '.';
import { useWidgets } from '../../../state/widgets';
import { TimerPill } from '../TimerStrip';

/** The timers and stopwatches that are running, to pause or cancel. */
export function TimersWidget(_props: KindProps) {
  const timers = useWidgets((s) => s.timers);
  if (!timers.length) return <p className="w-empty">No timers running. Say “set a timer for 10 minutes”.</p>;
  return <div className="w-list">{timers.map((timer) => <TimerPill key={timer.id} id={timer.id} />)}</div>;
}
