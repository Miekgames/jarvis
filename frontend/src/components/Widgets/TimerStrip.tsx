import { useEffect, useState } from 'react';

import { moment } from '../../lib/moments';
import { corePlace, stageMode } from '../../lib/stage';
import { secondsNow, timerText } from '../../lib/widgets';
import { useStore } from '../../state/store';
import { useWidgets } from '../../state/widgets';
import { useSmall, useTick } from './hooks';

/**
 * The timers that are running, just above the core: the name and the time left, a tap to pause or carry on, and
 * the cross to cancel. Nothing is there while none are running, or while a Timers widget is already showing them.
 */
export function TimerStrip() {
  const timers = useWidgets((s) => s.timers);
  const inWidget = useWidgets((s) => s.onScreen.includes('timers'));
  const loadTimers = useWidgets((s) => s.loadTimers);
  const connected = useStore((s) => s.connected);
  const board = useStore((s) => s.board);
  const works = useStore((s) => s.works);
  const chipped = useStore((s) => s.chipped);
  const cameraOn = useStore((s) => s.cameraOn);
  const atOnce = useSmall() ? 1 : 3;
  const [all, setAll] = useState(false);

  // The widget shows the same ones, so they're loaded here whoever draws them.
  useEffect(() => { void loadTimers(); }, [loadTimers, connected]);
  useEffect(() => {
    const back = () => { if (document.visibilityState === 'visible') void loadTimers(); };
    document.addEventListener('visibilitychange', back);
    return () => document.removeEventListener('visibilitychange', back);
  }, [loadTimers]);
  useTimersEnding();

  if (!timers.length || inWidget || cameraOn) return null;
  const place = corePlace(stageMode(works.filter((w) => !chipped.includes(w.id)), board, Date.now()), cameraOn);
  return (
    <div className={`timer-strip timer-strip--${place} ${all ? 'timer-strip--all' : ''}`} role="group" aria-label="Running timers">
      {(all ? timers : timers.slice(0, atOnce)).map((timer) => <TimerPill key={timer.id} id={timer.id} />)}
      {timers.length > atOnce && (
        <button className="timer-strip__more" onClick={() => setAll(!all)} aria-expanded={all}>
          {all ? 'fewer' : `+${timers.length - atOnce}`}
        </button>
      )}
    </div>
  );
}

/** Asks the PC again the moment a timer reaches zero, so it leaves the screen when it's done. */
function useTimersEnding(): void {
  const timers = useWidgets((s) => s.timers);
  const at = useWidgets((s) => s.timersAt);
  const loadTimers = useWidgets((s) => s.loadTimers);
  useEffect(() => {
    const ends = timers.filter((t) => t.kind === 'timer' && !t.paused).map((t) => t.seconds * 1000 - (Date.now() - at));
    if (!ends.length) return;
    const soonest = Math.min(...ends);
    // The small animation, at zero -- not for one that ended a while ago, while this page was asleep.
    const ring = soonest > 0 ? window.setTimeout(() => { if (!document.hidden) moment('timer'); }, soonest) : 0;
    const timer = window.setTimeout(() => void loadTimers(), Math.max(0, soonest) + 900);
    return () => { window.clearTimeout(ring); window.clearTimeout(timer); };
  }, [timers, at, loadTimers]);
}

export function TimerPill({ id }: { id: string }) {
  const timer = useWidgets((s) => s.timers.find((t) => t.id === id));
  const at = useWidgets((s) => s.timersAt);
  const act = useWidgets((s) => s.timer);
  const now = useTick(!!timer && !timer.paused, 250);
  if (!timer) return null;
  const left = timerText(secondsNow(timer, now - at) + (timer.kind === 'timer' && !timer.paused ? 0.999 : 0));
  return (
    <span className={`timer-pill ${timer.paused ? 'timer-pill--paused' : ''}`}>
      <button className="timer-pill__main" onClick={() => void act(timer.id, timer.paused ? 'resume' : 'pause')}
              aria-label={`${timer.label}, ${left}${timer.paused ? ', paused. Carry on' : '. Pause'}`}
              title={timer.paused ? 'Carry on' : 'Pause'}>
        <span className="timer-pill__icon" aria-hidden="true">{timer.paused ? '▶' : '❚❚'}</span>
        <span className="timer-pill__name">{timer.label}</span>
        <span className="timer-pill__time">{left}</span>
      </button>
      <button className="timer-pill__x" onClick={() => void act(timer.id, 'cancel')}
              aria-label={`Cancel the ${timer.label}`} title="Cancel">×</button>
    </span>
  );
}
